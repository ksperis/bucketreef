# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from sqlalchemy.orm import Session

from app.db import S3Account, StorageEndpoint
from app.core.domain_enums import StorageProvider
from app.models.s3_account import S3Account as S3AccountSchema, S3AccountUpdate
from app.services.app_settings_service import load_app_settings_for_db
from app.services.feature_policy_service import (
    apply_resource_feature_overrides,
    validate_subject_feature_overrides,
)
from app.services.mappers.s3_account import s3_account_from_db
from app.services.personal_key_service import PersonalKeyService, capture_personal_keys, stage_personal_key_revocations
from app.services.portal_role_sync import (
    PortalRoleMap,
    acquire_portal_role_write_transaction,
    capture_effective_portal_roles,
    finish_portal_role_changes,
    persist_portal_role_changes,
)
from app.services.rgw_endpoint_clients import AdminRgwEndpointConfiguration, require_unchanged_admin_rgw_endpoints
from app.services.rgw_update_compensation import compensate_failed_rgw_update
from app.services.s3_account_associations_service import S3AccountAssociationsService
from app.services.s3_account_metrics_service import S3AccountMetricsService
from app.services.s3_account_repository import S3AccountRepository
from app.services.s3_account_rgw_context_service import S3AccountRgwContextService
from app.services.s3_account_rgw_settings_service import (
    ACCOUNT_LIMIT_FIELDS,
    ACCOUNT_QUOTA_FIELDS,
    S3AccountRgwSettingsService,
)
from app.services.s3_execution_context import S3ExecutionContext
from app.services.tags_service import TagsService
from app.utils.storage_endpoint_features import resolve_feature_flags


class S3AccountUpdateService:
    """Apply account metadata, quota, association, and Portal-role updates."""

    def __init__(
        self,
        db: Session,
        *,
        repository: S3AccountRepository | None = None,
        rgw_context: S3AccountRgwContextService | None = None,
        rgw_settings: S3AccountRgwSettingsService | None = None,
        metrics: S3AccountMetricsService | None = None,
        associations: S3AccountAssociationsService | None = None,
        tags: TagsService | None = None,
    ) -> None:
        self.db = db
        self.repository = repository or S3AccountRepository(db)
        self.rgw_context = rgw_context or S3AccountRgwContextService(db)
        self.rgw_settings = rgw_settings or S3AccountRgwSettingsService(self.rgw_context)
        self.metrics = metrics or S3AccountMetricsService()
        self.associations = associations or S3AccountAssociationsService(db)
        self.tags = tags or TagsService(db)

    def update_account(
        self,
        account_id: int,
        payload: S3AccountUpdate,
    ) -> S3AccountSchema:
        account = self.repository.get(account_id)
        self.repository.ensure_not_pending_deletion(account_id)
        original_identity = (account.storage_endpoint_id, account.rgw_account_id)
        settings_fields: dict[StorageEndpoint, set[str]] = {}
        limit_fields = ACCOUNT_LIMIT_FIELDS & payload.model_fields_set
        if limit_fields:
            endpoint = self.rgw_context.resolve_storage_endpoint(account.storage_endpoint_id)
            settings_fields[endpoint] = set(limit_fields)
        quota_endpoint = self._quota_endpoint(account, payload)
        if quota_endpoint is not None:
            settings_fields.setdefault(quota_endpoint, set()).update(ACCOUNT_QUOTA_FIELDS & payload.model_fields_set)
        endpoint_configurations = [AdminRgwEndpointConfiguration.capture(endpoint) for endpoint in settings_fields]
        if settings_fields:
            self._validate_fields(account, payload)
            # Detach the remote inputs before ending the database read transaction.
            for endpoint in settings_fields:
                self.db.expunge(endpoint)
            self.db.rollback()
        # Capture every requested rollback value before attempting either mutation.
        snapshots = [
            self.rgw_settings.capture(original_identity[1], endpoint, fields)
            for endpoint, fields in settings_fields.items()
        ]
        with compensate_failed_rgw_update(self.db, subject="account", resource_id=account_id) as register:
            for snapshot in snapshots:
                self.rgw_settings.apply_update(snapshot, payload, register)
            retire, portal_roles_before, portal_roles_after = self._persist_update(
                account, payload, expected_identity=original_identity,
                endpoint_configurations=endpoint_configurations,
            )
        finish_portal_role_changes(self.db, before=portal_roles_before, after=portal_roles_after)
        PersonalKeyService(self.db).finish(retire)
        self.db.refresh(account)
        return self._serialize_updated_account(account)

    def _persist_update(
        self,
        account: S3Account,
        payload: S3AccountUpdate,
        *,
        expected_identity: tuple[int, str],
        endpoint_configurations: list[AdminRgwEndpointConfiguration],
    ) -> tuple[list[int], PortalRoleMap, PortalRoleMap]:
        acquire_portal_role_write_transaction(self.db)
        self.db.refresh(account, with_for_update={"of": S3Account})
        self.repository.ensure_not_pending_deletion(account.id)
        if (account.storage_endpoint_id, account.rgw_account_id) != expected_identity:
            raise ValueError("S3 account identity changed during update; retry the operation")
        require_unchanged_admin_rgw_endpoints(self.db, endpoint_configurations)
        affected_portal_user_ids = self.associations.affected_portal_user_ids(
            account,
            payload,
        )
        portal_roles_before = capture_effective_portal_roles(
            self.db,
            user_ids=affected_portal_user_ids,
            account_ids=[account.id],
        )
        self._apply_fields(account, payload)
        before = capture_personal_keys(
            self.db, resource=("account", account.id),
        ) if payload.user_links is not None or payload.group_links is not None else set()
        self._apply_associations(account, payload)
        self.db.flush()
        retire = stage_personal_key_revocations(self.db, before)
        portal_roles_after = persist_portal_role_changes(
            self.db,
            before=portal_roles_before,
            user_ids=affected_portal_user_ids,
            account_ids=[account.id],
        )
        return retire, portal_roles_before, portal_roles_after

    def _validate_fields(self, account: S3Account, payload: S3AccountUpdate) -> int:
        app_settings = load_app_settings_for_db(self.db)
        validate_subject_feature_overrides(payload, app_settings, account)
        target_endpoint_id = account.storage_endpoint_id
        if payload.storage_endpoint_id is not None:
            endpoint = self.rgw_context.resolve_storage_endpoint(
                payload.storage_endpoint_id,
                require_ceph=True,
            )
            target_endpoint_id = endpoint.id
        target_name = payload.name if payload.name else account.name
        if target_name != account.name or target_endpoint_id != account.storage_endpoint_id:
            self.repository.ensure_name_available(
                storage_endpoint_id=target_endpoint_id,
                rgw_tenant=account.rgw_tenant,
                name=target_name,
                exclude_account_id=account.id,
            )
        return target_endpoint_id

    def _apply_fields(self, account: S3Account, payload: S3AccountUpdate) -> None:
        target_endpoint_id = self._validate_fields(account, payload)
        if payload.name:
            account.name = payload.name
        if "description" in payload.model_fields_set:
            account.description = payload.description
        if "email" in payload.model_fields_set:
            account.email = payload.email
        if payload.storage_endpoint_id is not None:
            account.storage_endpoint_id = target_endpoint_id
        if payload.tags is not None:
            self.tags.replace_account_tags(account, payload.tags)
        apply_resource_feature_overrides(payload, account)

    def _quota_endpoint(self, account: S3Account, payload: S3AccountUpdate) -> StorageEndpoint | None:
        if not ACCOUNT_QUOTA_FIELDS & payload.model_fields_set:
            return None
        quota_requested = (
            payload.quota_max_size_bytes is not None
            or payload.quota_max_objects is not None
        )
        endpoint = self.rgw_context.resolve_storage_endpoint(
            payload.storage_endpoint_id if payload.storage_endpoint_id is not None else account.storage_endpoint_id,
            require_ceph=payload.storage_endpoint_id is not None,
        )
        if quota_requested or (
            endpoint.provider == StorageProvider.CEPH.value
            and resolve_feature_flags(endpoint).admin_enabled
        ):
            return endpoint
        return None

    def _apply_associations(self, account: S3Account, payload: S3AccountUpdate) -> None:
        if payload.user_links is not None:
            self.associations.set_user_links(account, payload.user_links)
        if payload.group_links is not None:
            self.associations.set_group_links(account, payload.group_links)

    def _serialize_updated_account(self, account: S3Account) -> S3AccountSchema:
        user_links = self.associations.load_user_links([account.id]).get(
            account.id,
            [],
        )
        group_links = self.associations.load_group_links([account.id]).get(
            account.id,
            [],
        )
        endpoint = self.rgw_context.resolve_storage_endpoint(account.storage_endpoint_id)
        admin = self.rgw_context.admin_for_account(account, allow_missing=True)
        context = S3ExecutionContext.from_account(account)
        max_buckets = max_users = max_roles = max_groups = None
        if admin is None:
            quota_max_size_bytes, quota_max_objects = self.metrics.get_quota_bytes(context)
        else:
            (
                quota_max_size_bytes,
                quota_max_objects,
                max_buckets,
                max_users,
                max_roles,
                max_groups,
            ) = self.metrics.get_limits(context, admin)

        return s3_account_from_db(
            account,
            quota_max_size_bytes=quota_max_size_bytes,
            quota_max_objects=quota_max_objects,
            max_buckets=max_buckets,
            max_users=max_users,
            max_roles=max_roles,
            max_groups=max_groups,
            user_links=user_links,
            group_links=group_links,
            storage_endpoint=endpoint,
            storage_endpoint_capabilities=self.rgw_context.endpoint_capabilities(endpoint),
            tags=self.tags.get_tags(account),
        )

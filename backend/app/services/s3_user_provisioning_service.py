# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from dataclasses import dataclass
import logging

from sqlalchemy.orm import Session

from app.core.db_transactions import rollback_safely, run_replayable_db_unit
from app.core.domain_errors import CompensationFailureError
from app.db import S3User, StorageEndpoint
from app.models.s3_user import S3UserCreate
from app.services.app_settings_service import load_app_settings_for_db
from app.services.feature_policy_service import validate_manager_overrides
from app.services.managed_resource_naming import managed_s3_user_uid
from app.services.rgw_admin import RGWAdminClient, RGWAdminError
from app.services.rgw_user_key_parser import RgwUserKeyParser
from app.services.s3_execution_context import S3ExecutionContext
from app.services.s3_user_metrics_service import S3UserMetricsService
from app.services.s3_user_repository import S3UserRepository
from app.services.s3_user_rgw_context_service import S3UserRgwContextService
from app.services.s3_user_rgw_settings_service import S3UserRgwSettingsService
from app.services.storage_endpoint_admin_permissions import require_endpoint_permissions
from app.services.storage_allocation_guards import require_unallocated_rgw_identity
from app.services.storage_allocation_quota_service import AllocatedProvisioningCheckpoint, AllocationQuotaTarget
from app.services.tags_service import TagsService
from app.utils.rgw_payloads import split_rgw_tenant_uid


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class S3UserProvisioningResult:
    s3_user: S3User
    endpoint: StorageEndpoint
    quota_max_size_bytes: int | None
    quota_max_objects: int | None


class S3UserProvisioningService:
    """Create BucketReef-managed RGW users and persist their credentials."""

    def __init__(
        self,
        db: Session,
        *,
        repository: S3UserRepository | None = None,
        rgw_context: S3UserRgwContextService | None = None,
        rgw_settings: S3UserRgwSettingsService | None = None,
        metrics: S3UserMetricsService | None = None,
        tags: TagsService | None = None,
    ) -> None:
        self.db = db
        self.repository = repository or S3UserRepository(db)
        self.rgw_context = rgw_context or S3UserRgwContextService(db)
        self.rgw_settings = rgw_settings or S3UserRgwSettingsService(self.rgw_context)
        self.metrics = metrics or S3UserMetricsService()
        self.tags = tags or TagsService(db)

    def create_user(
        self, payload: S3UserCreate, *, allocation_checkpoint: AllocatedProvisioningCheckpoint | None = None,
    ) -> S3UserProvisioningResult:
        uid, tenant, endpoint, admin = self._prepare_creation(payload, allocated=allocation_checkpoint is not None)

        remote_created = False
        try:
            if allocation_checkpoint is not None:
                allocation_checkpoint.verify_backend(AllocationQuotaTarget(endpoint, "s3_user", uid, tenant))
                allocation_checkpoint.begin_creation()
            response = self._create_remote_user(
                admin,
                payload,
                uid=uid,
                tenant=tenant,
            )
            remote_created = True
            access_key, secret_key = self._resolve_remote_user_credentials(
                admin,
                response,
                uid=uid,
                tenant=tenant,
            )
            if allocation_checkpoint is None:
                self._apply_initial_quota(
                    payload, endpoint, admin=admin, uid=uid, tenant=tenant,
                    access_key=access_key, secret_key=secret_key,
                )
                publish = None
            else:
                publish = allocation_checkpoint.apply_initial_quota(
                    AllocationQuotaTarget(endpoint, "s3_user", uid, tenant),
                    payload.quota_max_objects,
                )

            endpoint_id = int(endpoint.id)

            def persist_once(write_db: Session) -> int:
                s3_user = self._persist_created_user(
                    payload,
                    endpoint_id=endpoint_id,
                    uid=uid,
                    tenant=tenant,
                    access_key=access_key,
                    secret_key=secret_key,
                    db=write_db,
                )
                s3_user_id = int(s3_user.id)
                if publish is not None:
                    publish(write_db, s3_user_id)
                return s3_user_id

            s3_user_id = run_replayable_db_unit(self.db, persist_once)
        except Exception as exc:
            if allocation_checkpoint is not None:
                self.db.rollback()
                raise
            self._rollback_failed_creation(
                exc,
                admin=admin,
                uid=uid,
                tenant=tenant,
                remote_created=remote_created,
            )
            raise

        # Creation is durable. Response construction must never compensate it.
        quota_max_size_bytes, quota_max_objects = self.metrics.get_quota_bytes_with_admin(
            uid,
            tenant,
            admin,
        )
        s3_user = self.db.get(S3User, s3_user_id, populate_existing=True)
        if s3_user is None:  # pragma: no cover - defensive consistency check
            raise RuntimeError("S3 user could not be reloaded after creation")
        return S3UserProvisioningResult(
            s3_user=s3_user,
            endpoint=s3_user.storage_endpoint,
            quota_max_size_bytes=quota_max_size_bytes,
            quota_max_objects=quota_max_objects,
        )

    def _prepare_creation(
        self,
        payload: S3UserCreate,
        *,
        allocated: bool = False,
    ) -> tuple[str, str, StorageEndpoint, RGWAdminClient]:
        app_settings = load_app_settings_for_db(self.db)
        validate_manager_overrides(payload, app_settings.manager.feature_policies)
        uid, tenant = split_rgw_tenant_uid(
            (payload.uid or "").strip() or managed_s3_user_uid(),
            payload.rgw_tenant,
        )
        if tenant and not app_settings.general.allow_managed_rgw_tenant_creation:
            raise ValueError("Managed RGW tenant creation is disabled")
        if not allocated:
            require_unallocated_rgw_identity(self.db, "s3_user", uid, tenant)

        endpoint = self.rgw_context.resolve_storage_endpoint(payload.storage_endpoint_id)
        if self.repository.find_identity(
            uid=uid,
            tenant=tenant,
            storage_endpoint_id=endpoint.id,
        ):
            raise ValueError("An S3 user with this UID already exists in this tenant")
        self.db.expunge(endpoint)
        self.db.rollback()
        admin = self.rgw_context.admin_for_endpoint(endpoint)
        require_endpoint_permissions(endpoint, "users_write", client=admin)
        return uid, tenant, endpoint, admin

    def _persist_created_user(
        self,
        payload: S3UserCreate,
        *,
        endpoint_id: int,
        uid: str,
        tenant: str,
        access_key: str,
        secret_key: str,
        db: Session | None = None,
    ) -> S3User:
        write_db = db or self.db
        s3_user = S3User(
            name=payload.name,
            description=payload.description,
            rgw_user_uid=uid,
            rgw_tenant=tenant,
            email=payload.email,
            rgw_access_key=access_key,
            rgw_secret_key=secret_key,
            storage_endpoint_id=endpoint_id,
        )
        write_db.add(s3_user)
        write_db.flush()
        tags_service = self.tags if write_db is self.db else TagsService(write_db)
        tags_service.replace_s3_user_tags(s3_user, payload.tags)
        return s3_user

    def _apply_initial_quota(
        self,
        payload: S3UserCreate,
        endpoint: StorageEndpoint,
        *,
        admin: RGWAdminClient,
        uid: str,
        tenant: str,
        access_key: str,
        secret_key: str,
    ) -> None:
        if payload.quota_max_size_bytes is not None or payload.quota_max_objects is not None:
            context = S3ExecutionContext(
                context_id=f"s3u-pending-{uid}",
                context_kind="s3_user",
                name=payload.name,
                access_key=access_key,
                secret_key=secret_key,
                rgw_user_uid=uid,
                rgw_tenant=tenant,
                email=payload.email,
                storage_endpoint_id=endpoint.id,
                storage_endpoint=endpoint,
            )
            self.rgw_settings.set_initial_quota(
                context,
                payload.quota_max_size_bytes,
                payload.quota_max_objects,
                admin=admin,
            )

    def _rollback_failed_creation(
        self,
        exc: Exception,
        *,
        admin: RGWAdminClient,
        uid: str,
        tenant: str,
        remote_created: bool,
    ) -> None:
        rollback_error = rollback_safely(self.db)
        if rollback_error is not None:  # pragma: no cover - defensive database failure
            logger.error(
                "Unable to roll back failed S3 user creation transaction: %s",
                rollback_error,
            )
        remote_rollback_failed = False
        if remote_created:
            remote_rollback_failed = self._delete_created_remote_user(
                admin,
                uid=uid,
                tenant=tenant,
            )
        if rollback_error is not None or remote_rollback_failed:
            raise CompensationFailureError(
                "Unable to create S3 user. Local or RGW rollback also failed."
            ) from exc

    @staticmethod
    def _create_remote_user(
        admin: RGWAdminClient,
        payload: S3UserCreate,
        *,
        uid: str,
        tenant: str,
    ) -> dict:
        try:
            response = admin.create_user(
                uid=uid,
                display_name=payload.name,
                email=payload.email or "",
                **({"tenant": tenant} if tenant else {}),
            )
        except RGWAdminError as exc:
            raise ValueError(f"RGW user creation failed: {exc}") from exc
        if isinstance(response, dict) and response.get("conflict"):
            raise ValueError("An RGW user with this UID already exists in this tenant")
        return response

    @staticmethod
    def _resolve_remote_user_credentials(
        admin: RGWAdminClient,
        response: dict,
        *,
        uid: str,
        tenant: str,
    ) -> tuple[str, str]:
        access_key, secret_key = RgwUserKeyParser.select_complete_credentials(
            admin.extract_keys(response)
        )
        if not access_key or not secret_key:
            try:
                key_response = admin.create_access_key(uid, tenant=tenant or None)
            except RGWAdminError as exc:
                raise ValueError(f"Unable to obtain RGW access keys: {exc}") from exc
            access_key, secret_key = RgwUserKeyParser.select_complete_credentials(
                admin.extract_keys(key_response)
            )
        if not access_key or not secret_key:
            raise ValueError("RGW did not return access credentials for the new user")
        return access_key, secret_key

    @staticmethod
    def _delete_created_remote_user(
        admin: RGWAdminClient,
        *,
        uid: str,
        tenant: str,
    ) -> bool:
        try:
            admin.delete_user(uid, tenant=tenant or None)
        except Exception as exc:  # pragma: no cover - defensive remote failure
            logger.error(
                "Unable to remove RGW user %s after failed creation: %s",
                uid,
                exc,
            )
            return True
        return False

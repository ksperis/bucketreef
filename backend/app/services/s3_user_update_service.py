# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.db_transactions import run_replayable_db_unit
from app.db import S3User
from app.models.s3_user import S3User as S3UserSchema, S3UserUpdate
from app.services.app_settings_service import load_app_settings_for_db
from app.services.feature_policy_service import (
    apply_resource_feature_overrides,
    validate_subject_feature_overrides,
)
from app.services.s3_execution_context import S3ExecutionContext
from app.services.personal_key_service import PersonalKeyService, capture_personal_keys, stage_personal_key_revocations
from app.services.rgw_endpoint_clients import AdminRgwEndpointConfiguration, require_unchanged_admin_rgw_endpoints
from app.services.storage_allocation_guards import hold_rgw_identity_mutation, require_unallocated_rgw_identity
from app.services.rgw_update_compensation import compensate_failed_rgw_update
from app.services.s3_user_associations_service import S3UserAssociationsService
from app.services.s3_user_query_service import S3UserQueryService
from app.services.s3_user_repository import S3UserRepository
from app.services.s3_user_rgw_context_service import S3UserRgwContextService
from app.services.s3_user_rgw_settings_service import S3UserRgwSettingsService
from app.services.tags_service import TagsService


class S3UserUpdateService:
    """Apply managed S3 user metadata, policy, association, tag, and quota updates."""

    def __init__(
        self,
        db: Session,
        *,
        repository: S3UserRepository | None = None,
        associations: S3UserAssociationsService | None = None,
        tags: TagsService | None = None,
        query: S3UserQueryService | None = None,
    ) -> None:
        self.db = db
        self.repository = repository or S3UserRepository(db)
        self.associations = associations or S3UserAssociationsService(db)
        self.tags = tags or TagsService(db)
        self.query = query or S3UserQueryService(
            db,
            repository=self.repository,
            associations=self.associations,
            tags=self.tags,
        )
        self.rgw_settings = S3UserRgwSettingsService(S3UserRgwContextService(db))

    def update_user(self, user_id: int, payload: S3UserUpdate) -> S3UserSchema:
        s3_user = self.repository.get(user_id)
        if {"quota_max_size_bytes", "quota_max_objects"} & payload.model_fields_set:
            with hold_rgw_identity_mutation(self.db, "s3_user", s3_user.rgw_user_uid, s3_user.rgw_tenant, legacy=True):
                return self._update_user(s3_user, payload)
        return self._update_user(s3_user, payload)

    def _update_user(self, s3_user: S3User, payload: S3UserUpdate) -> S3UserSchema:
        user_id = s3_user.id
        self.repository.ensure_not_pending_deletion(user_id)
        self._validate_update(s3_user, payload)

        remote_requested = self.rgw_settings.requested(payload)
        settings_context = S3ExecutionContext.from_s3_user(s3_user) if remote_requested else None
        expected_identity = self._identity(s3_user) if remote_requested else None
        endpoint_configurations: list[AdminRgwEndpointConfiguration] = []
        if settings_context is not None:
            # Keep endpoint configuration available without reopening the read transaction.
            if settings_context.storage_endpoint is not None:
                endpoint_configurations.append(AdminRgwEndpointConfiguration.capture(settings_context.storage_endpoint))
                self.db.expunge(settings_context.storage_endpoint)
            settings_context.source_s3_user = None
            self.db.rollback()
        settings_before = self.rgw_settings.capture(settings_context, payload) if settings_context is not None else None
        with compensate_failed_rgw_update(self.db, subject="user", resource_id=user_id) as register:
            if settings_before is not None:
                self.rgw_settings.apply_update(settings_before, payload, register)

            def persist_local_update_once(write_db: Session) -> list[int]:
                write_service = S3UserUpdateService(write_db)
                write_user = write_service.repository.get(user_id)
                if remote_requested:
                    write_db.refresh(write_user, with_for_update={"of": S3User})
                write_service.repository.ensure_not_pending_deletion(user_id)
                if expected_identity is not None and self._identity(write_user) != expected_identity:
                    raise ValueError("S3 user identity changed during update; retry the operation")
                require_unchanged_admin_rgw_endpoints(write_db, endpoint_configurations)
                write_service._validate_update(write_user, payload)
                before = capture_personal_keys(
                    write_db, resource=("s3_user", user_id),
                ) if payload.user_links is not None or payload.group_links is not None else set()
                write_service._apply_local_updates(write_user, payload)
                write_db.flush()
                return stage_personal_key_revocations(write_db, before)

            retire = run_replayable_db_unit(self.db, persist_local_update_once)

        PersonalKeyService(self.db).finish(retire)
        return self.query.get_user(user_id, include_quota=True)

    @staticmethod
    def _identity(user: S3User) -> tuple:
        return user.storage_endpoint_id, user.rgw_user_uid, user.rgw_tenant, user.rgw_access_key

    def _validate_update(self, s3_user: S3User, payload: S3UserUpdate) -> None:
        if {"quota_max_size_bytes", "quota_max_objects"} & payload.model_fields_set:
            require_unallocated_rgw_identity(self.db, "s3_user", s3_user.rgw_user_uid, s3_user.rgw_tenant)
        app_settings = load_app_settings_for_db(self.db)
        validate_subject_feature_overrides(payload, app_settings, s3_user)

    def _apply_local_updates(self, s3_user: S3User, payload: S3UserUpdate) -> None:
        if "name" in payload.model_fields_set:
            s3_user.name = payload.name
        if "description" in payload.model_fields_set:
            s3_user.description = payload.description
        if "email" in payload.model_fields_set:
            s3_user.email = payload.email
        self.associations.replace_links(
            s3_user,
            user_links=payload.user_links,
            group_links=payload.group_links,
        )
        if payload.tags is not None:
            self.tags.replace_s3_user_tags(s3_user, payload.tags)
        apply_resource_feature_overrides(payload, s3_user)

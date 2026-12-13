# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.core.db_transactions import rollback_safely, run_replayable_db_unit
from app.core.domain_errors import CompensationFailureError
from app.db import S3User
from app.models.s3_user import S3User as S3UserSchema, S3UserUpdate
from app.services.app_settings_service import load_app_settings_for_db
from app.services.feature_policy_service import (
    apply_resource_feature_overrides,
    validate_subject_feature_overrides,
)
from app.services.s3_execution_context import S3ExecutionContext
from app.services.personal_key_service import PersonalKeyService, capture_personal_keys, stage_personal_key_revocations
from app.services.s3_user_associations_service import S3UserAssociationsService
from app.services.s3_user_limits_service import S3UserLimitsService, S3UserLimitsSnapshot
from app.services.s3_user_query_service import S3UserQueryService
from app.services.s3_user_quota_service import S3UserQuotaService, S3UserQuotaSnapshot
from app.services.s3_user_repository import S3UserRepository
from app.services.s3_user_rgw_context_service import S3UserRgwContextService
from app.services.tags_service import TagsService


logger = logging.getLogger(__name__)


class S3UserUpdateService:
    """Apply managed S3 user metadata, policy, association, tag, and quota updates."""

    def __init__(
        self,
        db: Session,
        *,
        repository: S3UserRepository | None = None,
        quota: S3UserQuotaService | None = None,
        associations: S3UserAssociationsService | None = None,
        tags: TagsService | None = None,
        query: S3UserQueryService | None = None,
        limits: S3UserLimitsService | None = None,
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
        rgw_context = S3UserRgwContextService(db)
        if quota is None:
            quota = S3UserQuotaService(rgw_context)
        self.quota = quota
        self.limits = limits or S3UserLimitsService(rgw_context)

    def update_user(self, user_id: int, payload: S3UserUpdate) -> S3UserSchema:
        s3_user = self.repository.get(user_id)
        self.repository.ensure_not_pending_deletion(user_id)
        self._validate_update(s3_user, payload)

        quota_requested = bool(
            {"quota_max_size_bytes", "quota_max_objects"} & payload.model_fields_set
        )
        limits_requested = self.limits.requested(payload)
        remote_requested = quota_requested or limits_requested
        quota_context = S3ExecutionContext.from_s3_user(s3_user) if remote_requested else None
        expected_identity = self._identity(s3_user) if remote_requested else None
        if quota_context is not None:
            # Keep endpoint configuration available without reopening the read transaction.
            if quota_context.storage_endpoint is not None:
                self.db.expunge(quota_context.storage_endpoint)
            quota_context.source_s3_user = None
            self.db.rollback()
        quota_before = (
            self.quota.capture(quota_context)
            if quota_requested and quota_context is not None
            else None
        )
        limits_before = self.limits.capture(quota_context) if limits_requested and quota_context is not None else None
        quota_update_attempted = False
        limits_update_attempted = False

        try:
            if quota_before is not None:
                quota_update_attempted = True
                self.quota.update_captured(
                    quota_before,
                    payload.quota_max_size_bytes,
                    payload.quota_max_objects,
                    fields=payload.model_fields_set,
                )
            if limits_before is not None:
                limits_update_attempted = True
                self.limits.update(limits_before, payload)

            def persist_local_update_once(write_db: Session) -> list[int]:
                write_service = S3UserUpdateService(write_db)
                write_user = write_service.repository.get(user_id)
                write_service.repository.ensure_not_pending_deletion(user_id)
                if expected_identity is not None and self._identity(write_user) != expected_identity:
                    raise ValueError("S3 user identity changed during update; retry the operation")
                write_service._validate_update(write_user, payload)
                before = capture_personal_keys(
                    write_db, resource=("s3_user", user_id),
                ) if payload.user_links is not None or payload.group_links is not None else set()
                write_service._apply_local_updates(write_user, payload)
                write_db.flush()
                return stage_personal_key_revocations(write_db, before)

            retire = run_replayable_db_unit(self.db, persist_local_update_once)
        except Exception as exc:
            self._rollback_failed_update(
                exc,
                quota_before=quota_before,
                quota_update_attempted=quota_update_attempted,
                limits_before=limits_before,
                limits_update_attempted=limits_update_attempted,
            )
            raise

        PersonalKeyService(self.db).finish(retire)
        persisted_user = self.repository.get(user_id)
        return self._serialize_updated_user(persisted_user)

    @staticmethod
    def _identity(user: S3User) -> tuple:
        return user.storage_endpoint_id, user.rgw_user_uid, user.rgw_tenant, user.rgw_access_key

    def _validate_update(self, s3_user: S3User, payload: S3UserUpdate) -> None:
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

    def _rollback_failed_update(
        self,
        exc: Exception,
        *,
        quota_before: S3UserQuotaSnapshot | None,
        quota_update_attempted: bool,
        limits_before: S3UserLimitsSnapshot | None,
        limits_update_attempted: bool,
    ) -> None:
        rollback_error = rollback_safely(self.db)
        if rollback_error is not None:  # pragma: no cover - defensive database failure
            logger.error("Unable to roll back failed S3 user update: %s", rollback_error)

        limits_rollback_failed = False
        if limits_update_attempted and limits_before is not None:
            try:
                self.limits.restore(limits_before)
            except Exception as rollback_exc:  # pragma: no cover - defensive remote failure
                logger.error(
                    "Unable to restore RGW limits after failed S3 user update for %s: %s",
                    limits_before.uid,
                    rollback_exc,
                )
                limits_rollback_failed = True

        quota_rollback_failed = False
        if quota_update_attempted and quota_before is not None:
            try:
                self.quota.restore(quota_before)
            except Exception as rollback_exc:  # pragma: no cover - defensive remote failure
                logger.error(
                    "Unable to restore RGW quota after failed S3 user update for %s: %s",
                    quota_before.uid,
                    rollback_exc,
                )
                quota_rollback_failed = True

        if rollback_error is not None or limits_rollback_failed or quota_rollback_failed:
            raise CompensationFailureError(
                "Unable to update S3 user. Local or RGW rollback also failed."
            ) from exc

    def _serialize_updated_user(self, s3_user: S3User) -> S3UserSchema:
        user_links_map, group_links_map = self.associations.load_links([s3_user.id])
        return self.query.serialize_user(
            s3_user,
            user_links_map,
            group_links_map,
            include_limits=True,
        )

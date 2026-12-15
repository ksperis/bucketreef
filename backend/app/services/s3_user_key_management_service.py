# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.db_transactions import has_pending_db_changes
from app.db import User
from app.models.access_key_metadata import AccessKeyMetadataInput
from app.models.s3_user import S3User as S3UserSchema, S3UserAccessKey, S3UserGeneratedKey
from app.services.access_key_metadata_service import AccessKeyMetadataService, persist_created_key_metadata
from app.services.durable_key_rotation_service import DurableKeyRotationService
from app.services.rgw_admin import RGWAdminClient, RGWAdminError
from app.services.s3_execution_context import S3ExecutionContext
from app.services.s3_user_access_key_service import S3UserAccessKeyService
from app.services.s3_user_associations_service import S3UserAssociationsService
from app.services.s3_user_query_service import S3UserQueryService
from app.services.s3_user_repository import S3UserRepository
from app.services.s3_user_rgw_context_service import S3UserRgwContextService


class S3UserKeyManagementService:
    """Coordinate S3 user key operations around the persisted RGW identity."""

    def __init__(
        self,
        db: Session,
        *,
        repository: S3UserRepository | None = None,
        rgw_context: S3UserRgwContextService | None = None,
        access_keys: S3UserAccessKeyService | None = None,
        associations: S3UserAssociationsService | None = None,
        query: S3UserQueryService | None = None,
    ) -> None:
        self.db = db
        self.repository = repository or S3UserRepository(db)
        self.rgw_context = rgw_context or S3UserRgwContextService(db)
        self.access_keys = access_keys or S3UserAccessKeyService()
        self.associations = associations or S3UserAssociationsService(db)
        self.query = query or S3UserQueryService(
            db,
            rgw_context=self.rgw_context,
            repository=self.repository,
            associations=self.associations,
        )

    def rotate_keys(
        self,
        user_id: int,
        *,
        actor: User | None = None,
    ) -> S3UserSchema:
        s3_user = self.repository.get(user_id)
        self.repository.ensure_not_pending_deletion(user_id)
        context = S3ExecutionContext.from_s3_user(s3_user)
        endpoint = self.rgw_context.endpoint_for_context(context)
        try:
            DurableKeyRotationService(self.db, actor=actor).rotate(
                endpoint,
                "s3_user",
                s3_user.id,
            )
        except RGWAdminError as exc:
            raise ValueError(
                "Rotation is pending; check RGW connectivity and retry."
            ) from exc

        return self.query.get_rotated_user(user_id)

    def _prepare_key_operation(
        self, user_id: int, *, mutation: bool,
    ) -> tuple[S3ExecutionContext, RGWAdminClient]:
        if has_pending_db_changes(self.db):
            raise RuntimeError("S3 user key operations require a clean caller session")
        s3_user = self.repository.get(user_id)
        if mutation:
            self.repository.ensure_not_pending_deletion(user_id)
        context = S3ExecutionContext.from_s3_user(s3_user)
        admin = self.rgw_context.admin_for_context(context)
        # Key operations use only the captured UID, tenant and interface key.
        context.secret_key = None
        context.storage_endpoint = None
        context.source_s3_user = None
        self.db.rollback()
        return context, admin

    def list_keys(self, user_id: int) -> list[S3UserAccessKey]:
        context, admin = self._prepare_key_operation(user_id, mutation=False)
        return self.access_keys.list_keys(context, admin)

    def create_access_key_entry(
        self, user_id: int, *, metadata: AccessKeyMetadataInput | None = None,
    ) -> S3UserGeneratedKey:
        context, admin = self._prepare_key_operation(user_id, mutation=True)
        key = self.access_keys.create_key(context, admin)
        if metadata is not None and metadata.model_fields_set:
            metadata_service = AccessKeyMetadataService(self.db)
            persist_created_key_metadata(
                key,
                persist=lambda access_key: metadata_service.set_s3_user_metadata(user_id, access_key, metadata),
                cleanup=lambda access_key: self.access_keys.delete_key(context, admin, access_key, missing_ok=True),
            )
        return key

    def set_key_status(
        self,
        user_id: int,
        access_key: str,
        active: bool,
    ) -> S3UserAccessKey:
        context, admin = self._prepare_key_operation(user_id, mutation=True)
        return self.access_keys.set_key_status(context, admin, access_key, active)

    def delete_key(self, user_id: int, access_key: str) -> None:
        context, admin = self._prepare_key_operation(user_id, mutation=True)
        self.access_keys.delete_key(context, admin, access_key)

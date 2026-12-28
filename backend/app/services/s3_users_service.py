# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from sqlalchemy.orm import Session

from app.services.mappers.s3_user import s3_user_from_db
from app.services.s3_user_associations_service import S3UserAssociationsService
from app.services.s3_user_deletion_service import S3UserDeletionService
from app.services.s3_user_import_service import S3UserImportService
from app.services.storage_allocation_guards import hold_rgw_identity_mutation, require_unallocated_rgw_identity
from app.services.s3_user_metrics_service import S3UserMetricsService
from app.services.s3_user_provisioning_service import S3UserProvisioningService
from app.services.s3_user_query_service import S3UserQueryService
from app.services.s3_user_repository import S3UserRepository
from app.services.s3_user_rgw_context_service import S3UserRgwContextService
from app.services.s3_user_rgw_settings_service import S3UserRgwSettingsService
from app.services.tags_service import TagsService
from app.models.s3_user import (
    S3User as S3UserSchema,
    S3UserCreate,
    S3UserImport,
)


class S3UsersService:
    def __init__(self, db: Session) -> None:
        self.associations = S3UserAssociationsService(db)
        self.metrics = S3UserMetricsService()
        self.rgw_context = S3UserRgwContextService(db)
        self.rgw_settings = S3UserRgwSettingsService(self.rgw_context)
        self.repository = S3UserRepository(db)
        self.tags = TagsService(db)
        self.provisioning = S3UserProvisioningService(
            db,
            repository=self.repository,
            rgw_context=self.rgw_context,
            rgw_settings=self.rgw_settings,
            metrics=self.metrics,
            tags=self.tags,
        )
        self.importer = S3UserImportService(
            db,
            repository=self.repository,
            rgw_context=self.rgw_context,
            metrics=self.metrics,
        )
        self.deletion = S3UserDeletionService(
            db,
            self.metrics,
            rgw_context=self.rgw_context,
        )
        self.query = S3UserQueryService(
            db,
            rgw_context=self.rgw_context,
            metrics=self.metrics,
            repository=self.repository,
            associations=self.associations,
            tags=self.tags,
        )

    def create_user(self, payload: S3UserCreate) -> S3UserSchema:
        provisioned = self.provisioning.create_user(payload)
        s3_user = provisioned.s3_user
        return s3_user_from_db(
            s3_user,
            user_links=[],
            group_links=[],
            quota_max_size_bytes=provisioned.quota_max_size_bytes,
            quota_max_objects=provisioned.quota_max_objects,
            storage_endpoint=provisioned.endpoint,
            tags=self.tags.get_tags(s3_user),
        )

    def import_users(self, items: list[S3UserImport]) -> list[S3UserSchema]:
        return [
            s3_user_from_db(
                imported.s3_user,
                user_links=[],
                group_links=[],
                quota_max_size_bytes=imported.quota_max_size_bytes,
                quota_max_objects=imported.quota_max_objects,
                storage_endpoint=imported.endpoint,
                tags=[],
            )
            for imported in self.importer.import_users(items)
        ]

    def delete_user(self, user_id: int, delete_rgw: bool = False) -> None:
        s3_user = self.query.get_user_record(user_id)
        db = self.provisioning.db
        with hold_rgw_identity_mutation(db, "s3_user", s3_user.rgw_user_uid, s3_user.rgw_tenant, legacy=True):
            require_unallocated_rgw_identity(db, "s3_user", s3_user.rgw_user_uid, s3_user.rgw_tenant)
            self.deletion.delete_user(s3_user, delete_rgw=delete_rgw)

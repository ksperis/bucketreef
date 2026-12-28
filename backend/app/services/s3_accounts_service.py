# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from sqlalchemy.orm import Session

from app.models.s3_account import (
    S3Account as S3AccountSchema,
    S3AccountCreate,
)
from app.services.mappers.s3_account import s3_account_from_db
from app.services.rgw_account_topics_resolver import RgwAccountTopicsResolver
from app.services.rgw_account_root_service import RgwAccountRootService
from app.services.s3_account_associations_service import S3AccountAssociationsService
from app.services.s3_account_deletion_service import S3AccountDeletionService
from app.services.s3_account_metrics_service import S3AccountMetricsService
from app.services.s3_account_provisioning_service import S3AccountProvisioningService
from app.services.s3_account_query_service import S3AccountQueryService
from app.services.s3_account_rgw_settings_service import S3AccountRgwSettingsService
from app.services.s3_account_repository import S3AccountRepository
from app.services.s3_account_rgw_context_service import S3AccountRgwContextService
from app.services.s3_account_rgw_users_service import S3AccountRgwUsersService
from app.services.tags_service import TagsService
from app.services.storage_allocation_guards import hold_rgw_identity_mutation, require_unallocated_rgw_identity


class S3AccountsService:
    def __init__(self, db: Session) -> None:
        self.tags = TagsService(db)
        self.account_topics = RgwAccountTopicsResolver()
        self.account_roots = RgwAccountRootService()
        self.rgw_users = S3AccountRgwUsersService(self.account_roots)
        self.associations = S3AccountAssociationsService(db)
        self.metrics = S3AccountMetricsService()
        self.rgw_context = S3AccountRgwContextService(db)
        self.rgw_settings = S3AccountRgwSettingsService(self.rgw_context)
        self.repository = S3AccountRepository(db)
        self.query = S3AccountQueryService(
            db,
            repository=self.repository,
            rgw_context=self.rgw_context,
            metrics=self.metrics,
            associations=self.associations,
            rgw_users=self.rgw_users,
            account_topics=self.account_topics,
            tags=self.tags,
        )
        self.provisioning = S3AccountProvisioningService(
            db,
            repository=self.repository,
            rgw_context=self.rgw_context,
            account_roots=self.account_roots,
            rgw_settings=self.rgw_settings,
            metrics=self.metrics,
            tags=self.tags,
        )
        self.deletion = S3AccountDeletionService(
            db,
            metrics=self.metrics,
            rgw_users=self.rgw_users,
            account_topics=self.account_topics,
            account_roots=self.account_roots,
        )

    def ensure_provisioned_account(self, payload: S3AccountCreate, rgw_account_id: str) -> S3AccountSchema:
        account = self.provisioning.ensure_provisioned_account(payload, rgw_account_id)
        return self.query.get_account_detail(account.id, include_usage=False)

    def create_account_with_manager(self, payload: S3AccountCreate) -> S3AccountSchema:
        provisioned = self.provisioning.create_account_with_manager(payload)
        account = provisioned.account
        endpoint = provisioned.endpoint
        return s3_account_from_db(
            account,
            quota_max_size_bytes=provisioned.quota_max_size_bytes,
            quota_max_objects=provisioned.quota_max_objects,
            user_links=[],
            group_links=[],
            storage_endpoint=endpoint,
            storage_endpoint_capabilities=self.rgw_context.endpoint_capabilities(endpoint),
            tags=self.tags.get_tags(account),
        )

    def delete_account(self, account_id: int, delete_rgw: bool = False) -> None:
        account = self.repository.get(account_id)
        db = self.rgw_context.db
        with hold_rgw_identity_mutation(db, "account", account.rgw_account_id, legacy=True):
            require_unallocated_rgw_identity(db, "account", account.rgw_account_id)
            admin = None
            endpoint = None
            if delete_rgw:
                admin = self.rgw_context.admin_for_account(account, allow_missing=False)
                endpoint = self.rgw_context.resolve_storage_endpoint(account.storage_endpoint_id)
            self.deletion.delete_account(account, delete_rgw=delete_rgw, admin=admin, endpoint=endpoint)

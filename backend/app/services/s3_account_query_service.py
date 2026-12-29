# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.db_transactions import has_pending_db_changes
from app.db import S3Account, S3AccountTag
from app.models.s3_account import (
    AccountGroupLink,
    AccountUserLink,
    PaginatedS3AccountsResponse,
    S3Account as S3AccountSchema,
    S3AccountListingRequest,
    S3AccountSortBy,
)
from app.models.admin_listing import AdminSortDir
from app.services.mappers.s3_account import s3_account_from_db
from app.services.organization_scope import (
    allocation_organization_scopes,
    native_resource_in_scope,
)
from app.services.rgw_account_root_service import RgwAccountRootService
from app.services.rgw_admin import RGWAdminClient, RGWAdminError
from app.services.rgw_account_topics_resolver import RgwAccountTopicsResolver
from app.services.s3_account_associations_service import S3AccountAssociationsService
from app.services.s3_account_metrics_service import S3AccountMetricsService
from app.services.s3_account_repository import S3AccountRepository
from app.services.s3_account_rgw_context_service import S3AccountRgwContextService
from app.services.s3_account_rgw_users_service import S3AccountRgwUsersService
from app.services.s3_execution_context import S3ExecutionContext
from app.services.sqlalchemy_pagination import paginate_scalars
from app.services.storage_association_search import storage_association_search_filters
from app.services.tags_service import TagsService
from app.utils.name_ordering import name_order_by
from app.utils.quota_stats import extract_rgw_account_quota_limits
from app.utils.sql_search import text_search_predicate


logger = logging.getLogger(__name__)
_QuotaMode = Literal["none", "quota", "limits"]


@dataclass(frozen=True, repr=False)
class _AccountReadSnapshot:
    response: S3AccountSchema
    context: S3ExecutionContext
    admin: RGWAdminClient | None
    runtime: RGWAdminClient | None


class S3AccountQueryService:
    """Read, search, and serialize S3 accounts."""

    def __init__(
        self,
        db: Session,
        *,
        repository: S3AccountRepository | None = None,
        rgw_context: S3AccountRgwContextService | None = None,
        metrics: S3AccountMetricsService | None = None,
        associations: S3AccountAssociationsService | None = None,
        rgw_users: S3AccountRgwUsersService | None = None,
        account_topics: RgwAccountTopicsResolver | None = None,
        tags: TagsService | None = None,
    ) -> None:
        self.db = db
        self.repository = repository or S3AccountRepository(db)
        self.rgw_context = rgw_context or S3AccountRgwContextService(db)
        self.metrics = metrics or S3AccountMetricsService()
        self.associations = associations or S3AccountAssociationsService(db)
        self.rgw_users = rgw_users or S3AccountRgwUsersService(RgwAccountRootService())
        self.account_topics = account_topics or RgwAccountTopicsResolver()
        self.tags = tags or TagsService(db)

    def list_accounts(
        self,
        include_usage_stats: bool = True,
        include_quota: bool = True,
        include_rgw_details: bool = True,
    ) -> list[S3AccountSchema]:
        self._require_clean_session()
        db_accounts = self.db.scalars(
            select(S3Account)
            .options(selectinload(S3Account.tag_links).joinedload(S3AccountTag.tag_definition))
            .order_by(*name_order_by(S3Account))
        ).all()
        return self._serialize_accounts(
            db_accounts,
            include_usage_stats=include_usage_stats,
            quota_mode="quota" if include_quota else "none",
            include_rgw_details=include_rgw_details,
        )

    def _require_clean_session(self) -> None:
        if has_pending_db_changes(self.db):
            raise RuntimeError("Account serialization requires a clean caller session")

    def _serialize_accounts(
        self,
        db_accounts: list[S3Account],
        *,
        include_usage_stats: bool,
        quota_mode: _QuotaMode,
        include_rgw_details: bool,
    ) -> list[S3AccountSchema]:
        account_ids = [account.id for account in db_accounts]
        user_links_by_account = self.associations.load_user_links(account_ids)
        group_links_by_account = self.associations.load_group_links(account_ids)
        organization_scopes = allocation_organization_scopes(
            self.db,
            [
                account.storage_allocation_id
                for account in db_accounts
                if account.storage_allocation_id is not None
            ],
        )
        snapshots = [
            self._prepare_account(
                account,
                include_usage_stats=include_usage_stats,
                quota_mode=quota_mode,
                include_rgw_details=include_rgw_details,
                user_links=user_links_by_account.get(account.id, []),
                group_links=group_links_by_account.get(account.id, []),
                organization_scope=(
                    organization_scopes.get(
                        (account.storage_allocation_id, account.storage_endpoint_id)
                    )
                    if account.storage_allocation_id is not None
                    else None
                ),
            )
            for account in db_accounts
        ]
        self._require_clean_session()
        # All local fields and client configuration have been captured; the
        # remaining calls use only scalar context fields and prepared clients.
        self.db.rollback()
        return [
            self._hydrate_account(
                snapshot,
                include_usage_stats=include_usage_stats,
                quota_mode=quota_mode,
                include_rgw_details=include_rgw_details,
            )
            for snapshot in snapshots
        ]

    def _prepare_account(
        self,
        account: S3Account,
        *,
        include_usage_stats: bool,
        quota_mode: _QuotaMode,
        include_rgw_details: bool,
        user_links: list[AccountUserLink],
        group_links: list[AccountGroupLink],
        organization_scope: tuple[int, str] | None = None,
    ) -> _AccountReadSnapshot:
        endpoint = self.rgw_context.resolve_storage_endpoint(account.storage_endpoint_id)
        context = S3ExecutionContext.from_account(account)
        context.storage_endpoint = endpoint
        admin = None
        if quota_mode != "none" or include_rgw_details:
            admin = self.rgw_context.admin_for_account(account, allow_missing=True)
        runtime = None
        if include_usage_stats or (quota_mode == "limits" and admin is None):
            runtime = self.metrics.runtime_client(context, allow_missing=True)
        context.storage_endpoint = None
        context.source_account = None
        organization_id, organization_name = organization_scope or (None, None)
        response = s3_account_from_db(
            account,
            user_links=user_links,
            group_links=group_links,
            storage_endpoint=endpoint,
            storage_endpoint_capabilities=self.rgw_context.endpoint_capabilities(endpoint),
            tags=self.tags.get_tags(account),
            organization_id=organization_id,
            organization_name=organization_name,
        )
        return _AccountReadSnapshot(response, context, admin, runtime)

    def _hydrate_account(
        self,
        snapshot: _AccountReadSnapshot,
        *,
        include_usage_stats: bool,
        quota_mode: _QuotaMode,
        include_rgw_details: bool,
    ) -> S3AccountSchema:
        response, context, admin, runtime = snapshot.response, snapshot.context, snapshot.admin, snapshot.runtime
        used_bytes = used_objects = bucket_count = None
        quota_max_size_bytes = quota_max_objects = None
        max_buckets = max_users = max_roles = max_groups = None
        rgw_user_count = rgw_user_uids = rgw_topic_count = rgw_topics = None
        if include_usage_stats and runtime is not None:
            used_bytes, used_objects, bucket_count = self.metrics.get_usage_with_admin(context, runtime)
        read_users = (
            include_rgw_details
            and bool(response.rgw_account_id)
            and response.storage_endpoint_capabilities.get("account", False)
        )
        if admin is not None and (quota_mode == "limits" or read_users):
            try:
                account_info = admin.get_account(
                    response.rgw_account_id, allow_not_found=True, allow_not_implemented=True,
                )
            except RGWAdminError as exc:
                logger.warning("Unable to fetch account info for %s: %s", response.rgw_account_id, exc)
            else:
                if quota_mode == "limits":
                    (
                        quota_max_size_bytes, quota_max_objects,
                        max_buckets, max_users, max_roles, max_groups,
                    ) = self.metrics.limits_from_account_info(account_info)
                elif quota_mode == "quota":
                    quota_max_size_bytes, quota_max_objects = extract_rgw_account_quota_limits(account_info)
                if read_users and admin.account_api_supported is not False:
                    rgw_user_count, rgw_user_uids = self.rgw_users.from_account_info(
                        response.rgw_account_id, account_info, root_uid=context.rgw_user_uid,
                    )
        elif quota_mode == "limits" and runtime is not None:
            quota_max_size_bytes, quota_max_objects = self.metrics.get_quota_bytes_with_admin(
                context.rgw_account_id, runtime,
            )
        elif quota_mode == "quota" and admin is not None:
            quota_max_size_bytes, quota_max_objects = self.metrics.get_quota_bytes_with_admin(
                context.rgw_account_id, admin,
            )
        if include_rgw_details and admin is not None:
            rgw_topic_count, rgw_topics = self.account_topics.resolve(
                response.rgw_account_id,
                admin,
                response.storage_endpoint_id,
            )
        return S3AccountSchema.model_validate({
            **response.model_dump(),
            "quota_max_size_bytes": quota_max_size_bytes,
            "quota_max_objects": quota_max_objects,
            "max_buckets": max_buckets,
            "max_users": max_users,
            "max_roles": max_roles,
            "max_groups": max_groups,
            "used_bytes": used_bytes,
            "used_objects": used_objects,
            "bucket_count": bucket_count,
            "rgw_user_count": rgw_user_count,
            "rgw_user_uids": rgw_user_uids,
            "rgw_topic_count": rgw_topic_count,
            "rgw_topics": rgw_topics,
        })

    @staticmethod
    def _apply_account_search(query, search_value: str, *, exact: bool):
        if not search_value:
            return query
        return query.where(
            or_(
                text_search_predicate(S3Account.name, search_value, exact=exact),
                text_search_predicate(S3Account.rgw_account_id, search_value, exact=exact),
                text_search_predicate(S3Account.description, search_value, exact=exact),
                *storage_association_search_filters(S3Account, search_value, exact=exact),
            )
        )

    @staticmethod
    def _account_order_columns(
        sort_by: S3AccountSortBy,
        sort_dir: AdminSortDir,
    ) -> list[Any]:
        descending = sort_dir == "desc"
        if sort_by == "rgw_account_id":
            account_id_order = func.lower(S3Account.rgw_account_id)
            return [
                account_id_order.desc() if descending else account_id_order.asc(),
                S3Account.id.desc() if descending else S3Account.id.asc(),
            ]
        return list(name_order_by(S3Account, descending=descending))

    def list_accounts_page(
        self,
        request: S3AccountListingRequest,
    ) -> PaginatedS3AccountsResponse:
        self._require_clean_session()
        search_value = request.search.strip() if isinstance(request.search, str) else ""
        query = self._apply_account_search(
            select(S3Account).options(selectinload(S3Account.tag_links).joinedload(S3AccountTag.tag_definition)),
            search_value,
            exact=request.search_exact,
        )
        if request.organization_id is not None:
            query = query.where(native_resource_in_scope(S3Account, request.organization_id, active_only=False))
        db_accounts, total, has_next = paginate_scalars(
            self.db,
            query,
            order_by=self._account_order_columns(request.sort_by, request.sort_dir),
            page=request.page,
            page_size=request.page_size,
        )
        accounts = self._serialize_accounts(
            db_accounts,
            include_usage_stats=False,
            quota_mode="quota" if request.include_quota else "none",
            include_rgw_details=request.include_rgw_details,
        )
        return PaginatedS3AccountsResponse(
            items=accounts,
            total=total,
            page=request.page,
            page_size=request.page_size,
            has_next=has_next,
        )

    def get_account_detail(
        self,
        account_id: int,
        include_usage: bool = False,
        *,
        include_rgw_details: bool = True,
    ) -> S3AccountSchema:
        self._require_clean_session()
        return self._serialize_accounts(
            [self.repository.get(account_id)],
            include_usage_stats=include_usage,
            quota_mode="limits",
            include_rgw_details=include_rgw_details,
        )[0]

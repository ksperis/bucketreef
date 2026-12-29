# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.db_transactions import has_pending_db_changes
from app.db import S3User as S3UserModel
from app.db import S3UserTag
from app.models.s3_user import (
    PaginatedS3UsersResponse,
    S3User as S3UserSchema,
    S3UserGroupLink,
    S3UserListingRequest,
    S3UserSortBy,
    S3UserUserLink,
)
from app.models.admin_listing import AdminSortDir
from app.services.mappers.s3_user import s3_user_from_db
from app.services.rgw_admin import RGWAdminClient
from app.services.s3_client_options import resolve_s3_client_options
from app.services.s3_execution_context import S3ExecutionContext
from app.services.s3_user_associations_service import S3UserAssociationsService
from app.services.s3_user_metrics_service import S3UserMetricsService
from app.services.s3_user_repository import S3UserRepository
from app.services.s3_user_rgw_context_service import S3UserRgwContextService
from app.services.sqlalchemy_pagination import paginate_scalars
from app.services.organization_scope import (
    allocation_organization_scopes,
    native_resource_in_scope,
)
from app.services.storage_association_search import storage_association_search_filters
from app.services.tags_service import TagsService
from app.utils.name_ordering import name_order_by
from app.utils.sql_search import text_search_predicate


_QuotaMode = Literal["none", "quota", "limits", "limits_only", "admin_quota"]


@dataclass(frozen=True, repr=False)
class _UserReadSnapshot:
    response: S3UserSchema
    context: S3ExecutionContext
    admin: RGWAdminClient | None


class S3UserQueryService:
    """Read, search, and serialize managed S3 users."""

    def __init__(
        self,
        db: Session,
        *,
        rgw_context: S3UserRgwContextService | None = None,
        metrics: S3UserMetricsService | None = None,
        repository: S3UserRepository | None = None,
        associations: S3UserAssociationsService | None = None,
        tags: TagsService | None = None,
    ) -> None:
        self.db = db
        self.rgw_context = rgw_context or S3UserRgwContextService(db)
        self.metrics = metrics or S3UserMetricsService()
        self.repository = repository or S3UserRepository(db)
        self.associations = associations or S3UserAssociationsService(db)
        self.tags = tags or TagsService(db)

    def get_user_record(self, user_id: int) -> S3UserModel:
        return self.repository.get(user_id)

    def _require_clean_session(self) -> None:
        if has_pending_db_changes(self.db):
            raise RuntimeError("S3 user serialization requires a clean caller session")

    def _serialize_users(
        self,
        rows: list[S3UserModel],
        *,
        quota_mode: _QuotaMode,
        include_buckets: bool = False,
    ) -> list[S3UserSchema]:
        user_links_map, group_links_map = self.associations.load_links([row.id for row in rows])
        organization_scopes = allocation_organization_scopes(
            self.db,
            [
                row.storage_allocation_id
                for row in rows
                if row.storage_allocation_id is not None
            ],
        )
        snapshots = [
            self._prepare_user(
                row,
                user_links=user_links_map.get(row.id, []),
                group_links=group_links_map.get(row.id, []),
                quota_mode=quota_mode,
                include_buckets=include_buckets,
                organization_scope=(
                    organization_scopes.get((row.storage_allocation_id, row.storage_endpoint_id))
                    if row.storage_allocation_id is not None
                    else None
                ),
            )
            for row in rows
        ]
        self._require_clean_session()
        self.db.rollback()
        return [
            self._hydrate_user(snapshot, quota_mode=quota_mode, include_buckets=include_buckets)
            for snapshot in snapshots
        ]

    def _prepare_user(
        self,
        row: S3UserModel,
        *,
        user_links: list[S3UserUserLink],
        group_links: list[S3UserGroupLink],
        quota_mode: _QuotaMode,
        include_buckets: bool,
        organization_scope: tuple[int, str] | None = None,
    ) -> _UserReadSnapshot:
        context = S3ExecutionContext.from_s3_user(row)
        endpoint = self.rgw_context.endpoint_for_context(context)
        admin = None
        if quota_mode == "admin_quota":
            admin = self.rgw_context.admin_for_context(context)
        elif quota_mode != "none":
            admin = self.metrics.runtime_client(context, allow_missing=True)
        if include_buckets:
            (
                context.session_endpoint,
                context.session_region,
                context.session_force_path_style,
                context.session_verify_tls,
            ) = resolve_s3_client_options(context)
        else:
            context.access_key = context.secret_key = None
        context.storage_endpoint = None
        context.source_s3_user = None
        organization_id, organization_name = organization_scope or (None, None)
        response = s3_user_from_db(
            row,
            user_links=user_links,
            group_links=group_links,
            storage_endpoint=endpoint,
            tags=self.tags.get_tags(row),
            organization_id=organization_id,
            organization_name=organization_name,
        )
        return _UserReadSnapshot(response, context, admin)

    def _hydrate_user(
        self,
        snapshot: _UserReadSnapshot,
        *,
        quota_mode: _QuotaMode,
        include_buckets: bool,
    ) -> S3UserSchema:
        response, context, admin = snapshot.response, snapshot.context, snapshot.admin
        bucket_count = self.metrics.get_interface_bucket_count(context) if include_buckets else None
        quota_max_size_bytes = quota_max_objects = max_buckets = None
        if admin is not None:
            if quota_mode in ("limits", "limits_only"):
                quota_max_size_bytes, quota_max_objects, max_buckets = self.metrics.get_limits(context, admin)
                if quota_mode == "limits_only":
                    quota_max_size_bytes = quota_max_objects = None
            elif quota_mode in ("quota", "admin_quota"):
                quota_max_size_bytes, quota_max_objects = self.metrics.get_quota_bytes_with_admin(
                    context.rgw_user_uid, context.rgw_tenant, admin,
                )
        return S3UserSchema.model_validate({
            **response.model_dump(),
            "quota_max_size_bytes": quota_max_size_bytes,
            "quota_max_objects": quota_max_objects,
            "max_buckets": max_buckets,
            "bucket_count": bucket_count,
        })

    def list_users(self, include_quota: bool = False) -> list[S3UserSchema]:
        self._require_clean_session()
        rows = self.db.scalars(
            select(S3UserModel)
            .options(selectinload(S3UserModel.tag_links).joinedload(S3UserTag.tag_definition))
            .order_by(*name_order_by(S3UserModel))
        ).all()
        return self._serialize_users(rows, quota_mode="quota" if include_quota else "none")

    @staticmethod
    def _apply_user_search(query, search_value: str, *, exact: bool):
        if not search_value:
            return query
        return query.where(
            or_(
                text_search_predicate(S3UserModel.name, search_value, exact=exact),
                text_search_predicate(S3UserModel.rgw_user_uid, search_value, exact=exact),
                text_search_predicate(S3UserModel.email, search_value, exact=exact),
                text_search_predicate(S3UserModel.description, search_value, exact=exact),
                *storage_association_search_filters(S3UserModel, search_value, exact=exact),
            )
        )

    @staticmethod
    def _user_order_columns(
        sort_by: S3UserSortBy,
        sort_dir: AdminSortDir,
    ) -> list[Any]:
        sort_map = {
            "name": S3UserModel.name,
            "uid": S3UserModel.rgw_user_uid,
            "email": S3UserModel.email,
            "created_at": S3UserModel.created_at,
        }
        descending = sort_dir == "desc"
        if sort_by == "name":
            return list(name_order_by(S3UserModel, descending=descending))
        sort_column = sort_map[sort_by]
        direction = sort_column.desc if descending else sort_column.asc
        id_direction = S3UserModel.id.desc if descending else S3UserModel.id.asc
        return [direction(), id_direction()]

    def list_users_page(
        self,
        request: S3UserListingRequest,
    ) -> PaginatedS3UsersResponse:
        self._require_clean_session()
        search_value = request.search.strip() if isinstance(request.search, str) else ""
        query = self._apply_user_search(
            select(S3UserModel).options(selectinload(S3UserModel.tag_links).joinedload(S3UserTag.tag_definition)),
            search_value,
            exact=request.search_exact,
        )
        if request.organization_id is not None:
            query = query.where(native_resource_in_scope(S3UserModel, request.organization_id, active_only=False))
        rows, total, has_next = paginate_scalars(
            self.db,
            query,
            order_by=self._user_order_columns(request.sort_by, request.sort_dir),
            page=request.page,
            page_size=request.page_size,
        )
        items = self._serialize_users(rows, quota_mode="quota" if request.include_quota else "none")
        return PaginatedS3UsersResponse(
            items=items,
            total=total,
            page=request.page,
            page_size=request.page_size,
            has_next=has_next,
        )

    def get_user(
        self,
        user_id: int,
        include_buckets: bool = False,
        include_quota: bool = False,
    ) -> S3UserSchema:
        self._require_clean_session()
        return self._serialize_users(
            [self.get_user_record(user_id)],
            quota_mode="limits" if include_quota else "limits_only",
            include_buckets=include_buckets,
        )[0]

    def get_rotated_user(self, user_id: int) -> S3UserSchema:
        self._require_clean_session()
        return self._serialize_users(
            [self.get_user_record(user_id)], quota_mode="admin_quota",
        )[0]

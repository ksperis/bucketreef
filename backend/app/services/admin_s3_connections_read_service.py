# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from typing import Optional

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, contains_eager, selectinload

from app.db import (
    S3Connection,
    S3ConnectionTag,
    StorageEndpoint,
    UiGroup,
    UiGroupS3Connection,
    User,
    UserS3Connection,
)
from app.models.s3_connection_admin import (
    PaginatedS3ConnectionsResponse,
    S3ConnectionAdminItem,
    S3ConnectionAdminListingRequest,
    S3ConnectionGroupDetail,
    S3ConnectionUserDetail,
)
from app.models.user import UserAvatar
from app.services.s3_connection_query_service import S3ConnectionQueryService
from app.services.sqlalchemy_pagination import paginate_scalars
from app.services.storage_association_search import storage_association_search_filters
from app.services.tags_service import TagsService
from app.services.asset_service import AssetService
from app.utils.name_ordering import name_order_by
from app.utils.s3_connection_capabilities import validate_s3_connection_capabilities
from app.utils.s3_connection_endpoint import resolve_connection_details
from app.utils.sql_search import text_search_predicate


class AdminS3ConnectionsReadService:
    """Build Admin-safe shared-connection list and detail payloads."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.tags = TagsService(db)
        self.user_avatars = AssetService(db)
        self.group_avatars = AssetService(db)

    def _linked_user_details_by_connection(
        self,
        connection_ids: list[int],
    ) -> dict[int, list[S3ConnectionUserDetail]]:
        if not connection_ids:
            return {}
        rows = self.db.execute(
            select(UserS3Connection, User)
            .join(User, User.id == UserS3Connection.user_id)
            .where(UserS3Connection.s3_connection_id.in_(connection_ids))
            .order_by(
                UserS3Connection.s3_connection_id.asc(),
                User.email.asc(),
                User.id.asc(),
            )
        ).all()
        details: dict[int, list[S3ConnectionUserDetail]] = {}
        avatar_by_user = self.user_avatars.user_avatar_descriptors([user for _, user in rows])
        for link, user in rows:
            details.setdefault(int(link.s3_connection_id), []).append(
                S3ConnectionUserDetail(
                    id=int(user.id),
                    email=user.email,
                    full_name=user.full_name,
                    avatar=avatar_by_user[int(user.id)],
                    manager_access=link.manager_access,
                    browser_access=link.browser_access,
                )
            )
        return details

    def _linked_group_details_by_connection(
        self,
        connection_ids: list[int],
    ) -> dict[int, list[S3ConnectionGroupDetail]]:
        if not connection_ids:
            return {}
        rows = self.db.execute(
            select(UiGroupS3Connection, UiGroup)
            .join(UiGroup, UiGroup.id == UiGroupS3Connection.group_id)
            .where(UiGroupS3Connection.s3_connection_id.in_(connection_ids))
            .order_by(
                UiGroupS3Connection.s3_connection_id.asc(),
                UiGroup.name.asc(),
                UiGroup.id.asc(),
            )
        ).all()
        details: dict[int, list[S3ConnectionGroupDetail]] = {}
        avatar_by_group = self.group_avatars.group_avatar_descriptors([group for _, group in rows])
        for link, group in rows:
            details.setdefault(int(link.s3_connection_id), []).append(
                S3ConnectionGroupDetail(
                    id=int(group.id),
                    name=group.name,
                    description=group.description,
                    avatar=avatar_by_group[int(group.id)],
                    manager_access=link.manager_access,
                    browser_access=link.browser_access,
                )
            )
        return details

    def _to_admin_item(
        self,
        conn: S3Connection,
        *,
        created_by_user: Optional[User],
        user_details: list[S3ConnectionUserDetail],
        group_details: list[S3ConnectionGroupDetail],
        created_by_avatar: Optional[UserAvatar] = None,
    ) -> S3ConnectionAdminItem:
        details = resolve_connection_details(conn)
        capabilities = validate_s3_connection_capabilities(conn.capabilities)
        creator_avatar = (
            created_by_avatar
            if created_by_avatar is not None
            else (
                self.user_avatars.user_avatar_descriptor(created_by_user)
                if created_by_user
                else None
            )
        )
        return S3ConnectionAdminItem(
            id=conn.id,
            name=conn.name,
            storage_endpoint_id=conn.storage_endpoint_id,
            endpoint_url=details.endpoint_url or "",
            is_active=conn.is_active,
            execution_status="remediation_required" if conn.remediation_required else "ready",
            remediation_reason=conn.remediation_reason,
            rgw_user_uid=conn.rgw_user_uid,
            rgw_tenant=conn.rgw_tenant,
            rgw_account_id=conn.rgw_account_id,
            provider_hint=details.provider,
            region=details.region,
            force_path_style=details.force_path_style,
            verify_tls=details.verify_tls,
            feature_overrides=dict(conn.feature_overrides or {}),
            created_by_user_id=conn.created_by_user_id,
            created_by_email=created_by_user.email if created_by_user else None,
            created_by_full_name=created_by_user.full_name if created_by_user else None,
            created_by_avatar=creator_avatar,
            user_count=len(user_details),
            user_details=user_details,
            group_details=group_details,
            tags=self.tags.get_tags(conn),
            last_used_at=conn.last_used_at,
            created_at=conn.created_at,
            updated_at=conn.updated_at,
            capabilities=capabilities,
        )

    def _select(self, *, search: Optional[str], search_exact: bool):
        statement = (
            select(S3Connection)
            .options(
                selectinload(S3Connection.tag_links).joinedload(S3ConnectionTag.tag_definition),
                selectinload(S3Connection.created_by),
                contains_eager(S3Connection.storage_endpoint).lazyload("*"),
            )
            .outerjoin(User, User.id == S3Connection.created_by_user_id)
            .outerjoin(StorageEndpoint, StorageEndpoint.id == S3Connection.storage_endpoint_id)
            .where(*S3ConnectionQueryService.admin_shared_predicates())
        )
        search_value = (search or "").strip()
        if not search_value:
            return statement

        return statement.where(
            or_(
                text_search_predicate(S3Connection.name, search_value, exact=search_exact),
                text_search_predicate(StorageEndpoint.endpoint_url, search_value, exact=search_exact),
                text_search_predicate(S3Connection.custom_endpoint_url, search_value, exact=search_exact),
                text_search_predicate(User.email, search_value, exact=search_exact),
                *storage_association_search_filters(S3Connection, search_value, exact=search_exact),
            )
        )

    @staticmethod
    def _order_columns(request: S3ConnectionAdminListingRequest):
        sort_map = {
            "name": S3Connection.name,
            "endpoint": StorageEndpoint.endpoint_url,
            "owner": User.email,
            "last_used_at": S3Connection.last_used_at,
            "created_at": S3Connection.created_at,
        }
        descending = request.sort_dir == "desc"
        if request.sort_by == "name":
            return name_order_by(S3Connection, descending=descending)

        sort_field = sort_map[request.sort_by]
        if descending:
            return sort_field.desc(), S3Connection.id.desc()
        return sort_field.asc(), S3Connection.id.asc()

    def _items(self, rows: list[S3Connection]) -> list[S3ConnectionAdminItem]:
        connection_ids = [conn.id for conn in rows]
        users_by_connection = self._linked_user_details_by_connection(connection_ids)
        groups_by_connection = self._linked_group_details_by_connection(connection_ids)
        avatar_by_creator = self.user_avatars.user_avatar_descriptors(
            [conn.created_by for conn in rows if conn.created_by is not None]
        )
        return [
            self._to_admin_item(
                conn,
                created_by_user=conn.created_by,
                created_by_avatar=(
                    avatar_by_creator.get(int(conn.created_by.id))
                    if conn.created_by is not None
                    else None
                ),
                user_details=users_by_connection.get(conn.id, []),
                group_details=groups_by_connection.get(conn.id, []),
            )
            for conn in rows
        ]

    def list(
        self,
        request: S3ConnectionAdminListingRequest,
    ) -> PaginatedS3ConnectionsResponse:
        statement = self._select(
            search=request.search,
            search_exact=request.search_exact,
        )
        rows, total, has_next = paginate_scalars(
            self.db,
            statement,
            order_by=self._order_columns(request),
            page=request.page,
            page_size=request.page_size,
        )
        return PaginatedS3ConnectionsResponse(
            items=self._items(rows),
            total=total,
            page=request.page,
            page_size=request.page_size,
            has_next=has_next,
        )

    def item(
        self,
        conn: S3Connection,
        *,
        created_by_user: User | None = None,
        include_links: bool = True,
    ) -> S3ConnectionAdminItem:
        creator = created_by_user if created_by_user is not None else conn.created_by
        if include_links:
            user_details = self._linked_user_details_by_connection([conn.id]).get(conn.id, [])
            group_details = self._linked_group_details_by_connection([conn.id]).get(conn.id, [])
        else:
            user_details = []
            group_details = []
        return self._to_admin_item(
            conn,
            created_by_user=creator,
            user_details=user_details,
            group_details=group_details,
        )

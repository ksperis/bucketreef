# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from sqlalchemy.sql import Select

from app.db import UiGroup, User, UserUiGroup
from app.db.openstack import OpenStackCloud, cloud_groups
from app.models.admin_listing import AdminOptionListingRequest
from app.models.ui_group import (
    PaginatedUiGroupSummariesResponse,
    PaginatedUiGroupsResponse,
    UiGroupAvatar,
    UiGroupListingRequest,
    UiGroupOut,
    UiGroupSummary,
)
from app.models.user import UiPrincipalStorageAssociationsOut, UserAvatar, UserSummary
from app.services.organization_scope import organization_names_by_id
from app.services.ui_principal_access import read_principal_access
from app.services.ui_principal_storage_projection import load_principal_storage_associations
from app.services.ui_principal_storage_search import principal_storage_search_filters
from app.services.sqlalchemy_pagination import paginate_scalars
from app.services.asset_service import AssetService
from app.utils.name_ordering import name_order_by


@dataclass(frozen=True)
class _UiGroupOutputPreload:
    storage_by_group: dict[int, UiPrincipalStorageAssociationsOut]
    members_by_group: dict[int, list[UserSummary]]
    organization_names: dict[int, str]
    group_avatars: dict[int, UiGroupAvatar]
    member_avatars: dict[int, UserAvatar]


class UiGroupQueryService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_group(self, group_id: int) -> Optional[UiGroup]:
        return self.db.get(UiGroup, group_id)

    def list_group_options_page(
        self,
        request: AdminOptionListingRequest,
    ) -> PaginatedUiGroupSummariesResponse:
        search_value = request.search.strip() if isinstance(request.search, str) else ""
        statement = select(UiGroup)
        if search_value:
            statement = statement.where(UiGroup.name.ilike(f"%{search_value}%"))
        rows, total, has_next = paginate_scalars(
            self.db,
            statement,
            order_by=name_order_by(UiGroup),
            page=request.page,
            page_size=request.page_size,
        )
        avatar_service = AssetService(self.db)
        group_avatars = avatar_service.group_avatar_descriptors(list(rows))
        items = [
            UiGroupSummary(
                id=row.id,
                name=row.name,
                system_key=row.system_key,
                description=row.description,
                avatar=group_avatars[int(row.id)],
            )
            for row in rows
        ]
        return PaginatedUiGroupSummariesResponse(
            items=items,
            total=total,
            page=request.page,
            page_size=request.page_size,
            has_next=has_next,
        )

    @staticmethod
    def _apply_group_search(
        statement: Select[tuple[UiGroup]], search_value: str
    ) -> Select[tuple[UiGroup]]:
        if not search_value:
            return statement
        pattern = f"%{search_value}%"
        cloud_match = (
            select(1)
            .select_from(cloud_groups)
            .join(OpenStackCloud, cloud_groups.c.cloud_id == OpenStackCloud.id)
            .where(
                cloud_groups.c.group_id == UiGroup.id,
                OpenStackCloud.name.ilike(pattern),
            )
            .exists()
        )
        return statement.where(
            or_(
                UiGroup.name.ilike(pattern),
                UiGroup.description.ilike(pattern),
                UiGroup.user_links.any(UserUiGroup.user.has(User.email.ilike(pattern))),
                *principal_storage_search_filters(UiGroup, pattern),
                cloud_match,
            )
        )

    @staticmethod
    def _group_order_columns(request: UiGroupListingRequest):
        descending = request.sort_dir == "desc"
        if request.sort_by == "name":
            return name_order_by(UiGroup, descending=descending)
        sort_column = (
            UiGroup.created_at
            if request.sort_by == "created_at"
            else UiGroup.updated_at
        )
        direction = sort_column.desc if descending else sort_column.asc
        id_direction = UiGroup.id.desc if descending else UiGroup.id.asc
        return direction(), id_direction()

    def list_groups_page(
        self,
        request: UiGroupListingRequest,
    ) -> PaginatedUiGroupsResponse:
        search_value = request.search.strip() if isinstance(request.search, str) else ""
        statement = self._apply_group_search(select(UiGroup), search_value)
        if request.organization_id is not None:
            statement = statement.where(UiGroup.organization_id == request.organization_id)
        rows, total, has_next = paginate_scalars(
            self.db,
            statement,
            order_by=self._group_order_columns(request),
            page=request.page,
            page_size=request.page_size,
        )
        preload = self._preload_group_output(list(rows))
        return PaginatedUiGroupsResponse(
            items=[self.group_to_out(group, preloaded=preload) for group in rows],
            total=total,
            page=request.page,
            page_size=request.page_size,
            has_next=has_next,
        )

    def _preload_group_output(self, groups: list[UiGroup]) -> _UiGroupOutputPreload:
        group_ids = [int(group.id) for group in groups]
        members_by_group: dict[int, list[UserSummary]] = {
            group_id: [] for group_id in group_ids
        }
        storage_by_group = load_principal_storage_associations(self.db, UiGroup, group_ids)
        organization_names = organization_names_by_id(
            self.db, [group.organization_id for group in groups]
        )
        avatar_service = AssetService(self.db)
        group_avatars = avatar_service.group_avatar_descriptors(groups)
        member_rows: list[tuple[int, User]] = []
        if group_ids:
            user_rows = self.db.execute(
                select(UserUiGroup.group_id, User)
                .join(User, UserUiGroup.user_id == User.id)
                .where(UserUiGroup.group_id.in_(group_ids))
                .order_by(UserUiGroup.group_id, User.email)
            ).all()
            member_rows = [(int(group_id), user) for group_id, user in user_rows]
        member_avatars = avatar_service.user_avatar_descriptors(
            [user for _, user in member_rows]
        )
        for group_id, user in member_rows:
            members_by_group[group_id].append(
                UserSummary(
                    id=user.id,
                    email=user.email,
                    full_name=user.full_name,
                    avatar=member_avatars.get(int(user.id)),
                    role=user.role,
                )
            )
        return _UiGroupOutputPreload(
            storage_by_group,
            members_by_group,
            organization_names,
            group_avatars,
            member_avatars,
        )

    def group_to_out(
        self,
        group: UiGroup,
        *,
        preloaded: _UiGroupOutputPreload | None = None,
    ) -> UiGroupOut:
        group_id = int(group.id)
        preload = preloaded or self._preload_group_output([group])
        return UiGroupOut(
            id=group.id,
            name=group.name,
            system_key=group.system_key,
            description=group.description,
            organization_id=group.organization_id,
            organization_name=(
                preload.organization_names[group.organization_id]
                if group.organization_id is not None
                else None
            ),
            avatar=preload.group_avatars[group_id],
            **read_principal_access(group),
            **dict(preload.storage_by_group[group_id]),
            user_details=preload.members_by_group[group_id],
            created_at=group.created_at,
            updated_at=group.updated_at,
        )

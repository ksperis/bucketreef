# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.db import (
    S3Account,
    S3Connection,
    S3User,
    UiGroup,
    UiGroupS3Account,
    UiGroupS3Connection,
    UiGroupS3User,
    User,
    UserUiGroup,
)
from app.db.openstack import OpenStackCloud, cloud_groups
from app.models.admin_listing import AdminOptionListingRequest
from app.models.ui_group import (
    PaginatedUiGroupSummariesResponse,
    PaginatedUiGroupsResponse,
    UiGroupListingRequest,
    UiGroupOut,
    UiGroupSummary,
)
from app.models.user import UiPrincipalStorageAssociationsOut, UserSummary
from app.services.ui_principal_access import read_principal_access
from app.services.ui_principal_storage_projection import load_principal_storage_associations
from app.services.sqlalchemy_pagination import paginate_scalars
from app.services.ui_group_avatar_service import UiGroupAvatarService
from app.services.user_avatar_service import UserAvatarService
from app.utils.name_ordering import name_order_by


@dataclass(frozen=True)
class _UiGroupOutputPreload:
    storage_by_group: dict[int, UiPrincipalStorageAssociationsOut]
    members_by_group: dict[int, list[UserSummary]]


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
        avatar_service = UiGroupAvatarService(self.db)
        items = [
            UiGroupSummary(
                id=row.id,
                name=row.name,
                system_key=row.system_key,
                description=row.description,
                avatar=avatar_service.descriptor(row),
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
    def _apply_group_search(statement, search_value: str):
        if not search_value:
            return statement
        member = aliased(User)
        account = aliased(S3Account)
        s3_user = aliased(S3User)
        connection = aliased(S3Connection)
        openstack_cloud = aliased(OpenStackCloud)
        pattern = f"%{search_value}%"
        return (
            statement.outerjoin(UserUiGroup, UiGroup.id == UserUiGroup.group_id)
            .outerjoin(member, UserUiGroup.user_id == member.id)
            .outerjoin(UiGroupS3Account, UiGroup.id == UiGroupS3Account.group_id)
            .outerjoin(account, UiGroupS3Account.account_id == account.id)
            .outerjoin(UiGroupS3User, UiGroup.id == UiGroupS3User.group_id)
            .outerjoin(s3_user, UiGroupS3User.s3_user_id == s3_user.id)
            .outerjoin(
                UiGroupS3Connection,
                UiGroup.id == UiGroupS3Connection.group_id,
            )
            .outerjoin(
                connection,
                and_(
                    UiGroupS3Connection.s3_connection_id == connection.id,
                    connection.is_shared.is_(True),
                ),
            )
            .outerjoin(cloud_groups, UiGroup.id == cloud_groups.c.group_id)
            .outerjoin(
                openstack_cloud,
                cloud_groups.c.cloud_id == openstack_cloud.id,
            )
            .where(
                or_(
                    UiGroup.name.ilike(pattern),
                    func.coalesce(UiGroup.description, "").ilike(pattern),
                    func.coalesce(member.email, "").ilike(pattern),
                    func.coalesce(account.name, "").ilike(pattern),
                    func.coalesce(account.rgw_account_id, "").ilike(pattern),
                    func.coalesce(s3_user.name, "").ilike(pattern),
                    func.coalesce(s3_user.rgw_user_uid, "").ilike(pattern),
                    func.coalesce(connection.name, "").ilike(pattern),
                    func.coalesce(openstack_cloud.name, "").ilike(pattern),
                )
            )
            .distinct()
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
        rows, total, has_next = paginate_scalars(
            self.db,
            statement,
            order_by=self._group_order_columns(request),
            page=request.page,
            page_size=request.page_size,
        )
        preload = self._preload_group_output([int(group.id) for group in rows])
        return PaginatedUiGroupsResponse(
            items=[self.group_to_out(group, preloaded=preload) for group in rows],
            total=total,
            page=request.page,
            page_size=request.page_size,
            has_next=has_next,
        )

    def _preload_group_output(self, group_ids: list[int]) -> _UiGroupOutputPreload:
        members_by_group: dict[int, list[UserSummary]] = {
            group_id: [] for group_id in group_ids
        }
        storage_by_group = load_principal_storage_associations(self.db, UiGroup, group_ids)
        if group_ids:
            avatar_service = UserAvatarService(self.db)
            user_rows = self.db.execute(
                select(UserUiGroup.group_id, User)
                .join(User, UserUiGroup.user_id == User.id)
                .where(UserUiGroup.group_id.in_(group_ids))
                .order_by(UserUiGroup.group_id, User.email)
            ).all()
            for group_id, user in user_rows:
                members_by_group[group_id].append(
                    UserSummary(
                        id=user.id,
                        email=user.email,
                        full_name=user.full_name,
                        avatar=avatar_service.descriptor(user),
                        role=user.role,
                    )
                )
        return _UiGroupOutputPreload(storage_by_group, members_by_group)

    def group_to_out(
        self,
        group: UiGroup,
        *,
        preloaded: _UiGroupOutputPreload | None = None,
    ) -> UiGroupOut:
        group_id = int(group.id)
        preload = preloaded or self._preload_group_output([group_id])
        return UiGroupOut(
            id=group.id,
            name=group.name,
            system_key=group.system_key,
            description=group.description,
            avatar=UiGroupAvatarService(self.db).descriptor(group),
            **read_principal_access(group),
            **dict(preload.storage_by_group[group_id]),
            user_details=preload.members_by_group[group_id],
            created_at=group.created_at,
            updated_at=group.updated_at,
        )

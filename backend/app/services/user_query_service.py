# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session
from sqlalchemy.sql import Select

from app.core.domain_errors import UiUserNotFoundError
from app.db import UiGroup, User, UserUiGroup
from app.models.admin_listing import AdminOptionListingRequest, AdminSortDir
from app.models.user import (
    AdminUserListingRequest,
    AdminUserSortBy,
    PaginatedUserSummariesResponse,
    PaginatedUsersResponse,
    UserSummary,
)
from app.services.sqlalchemy_pagination import paginate_scalars
from app.services.ui_principal_storage_search import principal_storage_search_filters
from app.services.asset_service import AssetService
from app.services.user_output_service import UserOutputService
from app.utils.normalize import normalize_optional_email


class UserQueryService:
    """Read and project UI users for Admin listings."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_by_email(self, email: str) -> User | None:
        return self.db.scalar(select(User).where(User.email == email).limit(1))

    def get_by_email_case_insensitive(self, email: str) -> User | None:
        normalized = normalize_optional_email(email)
        if not normalized:
            return None
        return self.db.scalar(
            select(User).where(func.lower(User.email) == normalized).limit(1)
        )

    def get_by_id(self, user_id: int) -> User | None:
        return self.db.get(User, user_id)

    def require_by_id(self, user_id: int) -> User:
        user = self.get_by_id(user_id)
        if user is None:
            raise UiUserNotFoundError("User not found")
        return user

    def list_users(self) -> list[User]:
        return list(self.db.scalars(select(User)).all())

    def list_user_options_page(
        self,
        request: AdminOptionListingRequest,
    ) -> PaginatedUserSummariesResponse:
        search_value = request.search.strip() if isinstance(request.search, str) else ""
        statement = select(User)
        if search_value:
            pattern = f"%{search_value}%"
            statement = statement.where(
                or_(
                    User.email.ilike(pattern),
                    func.coalesce(User.full_name, "").ilike(pattern),
                )
            )
        rows, total, has_next = paginate_scalars(
            self.db,
            statement,
            order_by=(func.lower(User.email).asc(), User.id.asc()),
            page=request.page,
            page_size=request.page_size,
        )
        avatar_service = AssetService(self.db)
        avatar_by_user = avatar_service.user_avatar_descriptors(list(rows))
        items = [
            UserSummary(
                id=row.id,
                email=row.email,
                full_name=row.full_name,
                avatar=avatar_by_user[int(row.id)],
                role=row.role,
            )
            for row in rows
        ]
        return PaginatedUserSummariesResponse(
            items=items,
            total=total,
            page=request.page,
            page_size=request.page_size,
            has_next=has_next,
        )

    @staticmethod
    def _apply_search(
        statement: Select[tuple[User]],
        search_value: str,
    ) -> Select[tuple[User]]:
        if not search_value:
            return statement

        pattern = f"%{search_value}%"
        return statement.where(
            or_(
                User.email.ilike(pattern),
                User.full_name.ilike(pattern),
                User.role.ilike(pattern),
                *principal_storage_search_filters(User, pattern),
                User.ui_group_links.any(UserUiGroup.group.has(UiGroup.name.ilike(pattern))),
            )
        )

    @staticmethod
    def _order_columns(
        sort_field: AdminUserSortBy,
        sort_direction: AdminSortDir,
    ) -> list[Any]:
        name_sort = func.lower(
            func.coalesce(
                func.nullif(func.trim(User.full_name), ""),
                User.email,
            )
        )
        sort_map = {
            "name": name_sort,
            "role": User.role,
            "accounts": User.email,
            "last_login_at": User.last_login_at,
        }
        order_column = sort_map[sort_field]
        uses_email_sort = sort_field == "accounts"
        if sort_direction == "desc":
            order_column = order_column.desc()
        if sort_field == "last_login_at":
            order_column = order_column.nulls_last()

        order_columns = [order_column]
        if not uses_email_sort:
            order_columns.append(
                User.email.desc() if sort_direction == "desc" else User.email.asc()
            )
        order_columns.append(User.id.asc())
        return order_columns

    def list_users_page(
        self,
        request: AdminUserListingRequest,
    ) -> PaginatedUsersResponse:
        search_value = request.search.strip() if isinstance(request.search, str) else ""
        statement = self._apply_search(select(User), search_value)
        if request.organization_id is not None:
            statement = statement.where(User.organization_id == request.organization_id)
        rows, total, has_next = paginate_scalars(
            self.db,
            statement,
            order_by=self._order_columns(request.sort_by, request.sort_dir),
            page=request.page,
            page_size=request.page_size,
        )
        output_service = UserOutputService(self.db)
        preloaded = output_service.preload(rows, include_invitation=True)
        items = [
            output_service.to_out(user, preloaded=preloaded)
            for user in rows
        ]
        return PaginatedUsersResponse(
            items=items,
            total=total,
            page=request.page,
            page_size=request.page_size,
            has_next=has_next,
        )

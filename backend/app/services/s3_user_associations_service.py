# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import S3User, UiGroup, UiGroupS3User, User, UserS3User
from app.core.domain_enums import UserRole, is_admin_ui_role
from app.models.s3_user import S3UserGroupLink, S3UserGroupLinkInput, S3UserUserLink, S3UserUserLinkInput
from app.services.association_sync import sync_workspace_association_links
from app.services.organization_scope import native_resource_organization_id, require_same_organization
from app.services.association_validation import (
    ensure_association_ids_exist,
    load_association_users,
)
from app.services.asset_service import AssetService


class S3UserAssociationsService:
    """Load, validate, and synchronize an S3 user's UI associations."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def replace_links(
        self,
        s3_user: S3User,
        *,
        user_links: list[S3UserUserLink] | None,
        group_links: list[S3UserGroupLink] | None,
    ) -> None:
        desired_users = (
            None
            if user_links is None
            else {
                int(link.user_id): link
                for link in user_links
            }
        )
        desired_groups = (
            None
            if group_links is None
            else {
                int(link.group_id): link
                for link in group_links
            }
        )

        users_by_id = self._load_desired_users(desired_users)
        if desired_users or desired_groups:
            scope = native_resource_organization_id(self.db, s3_user)
            for user in users_by_id.values():
                require_same_organization(user.organization_id, scope)
        if desired_groups:
            ensure_association_ids_exist(
                self.db,
                UiGroup.id,
                desired_groups,
                entity_label="UI groups",
                scope=UiGroup.organization_id == scope,
            )

        if desired_users is not None:
            self._replace_user_links(s3_user, desired_users, users_by_id)
        if desired_groups is not None:
            self._replace_group_links(s3_user, desired_groups)

    def _load_desired_users(
        self,
        desired: dict[int, S3UserUserLinkInput] | None,
    ) -> dict[int, User]:
        return load_association_users(self.db, desired or ())

    def _replace_user_links(
        self,
        s3_user: S3User,
        desired: dict[int, S3UserUserLinkInput],
        users_by_id: dict[int, User],
    ) -> None:
        def promote_user_for_new_link(user_id: int) -> None:
            user = users_by_id[user_id]
            if (
                user.role != UserRole.UI_USER.value
                and not is_admin_ui_role(user.role)
            ):
                user.role = UserRole.UI_USER.value
                self.db.add(user)

        sync_workspace_association_links(
            self.db,
            owner_column=UserS3User.s3_user_id,
            owner_id=s3_user.id,
            target_column=UserS3User.user_id,
            desired_by_id=desired,
            on_create=promote_user_for_new_link,
        )

    def _replace_group_links(
        self,
        s3_user: S3User,
        desired: dict[int, S3UserGroupLinkInput],
    ) -> None:
        sync_workspace_association_links(
            self.db,
            owner_column=UiGroupS3User.s3_user_id,
            owner_id=s3_user.id,
            target_column=UiGroupS3User.group_id,
            desired_by_id=desired,
        )

    def load_links(
        self,
        s3_user_ids: list[int],
    ) -> tuple[
        dict[int, list[S3UserUserLink]],
        dict[int, list[S3UserGroupLink]],
    ]:
        return (
            self._load_user_links(s3_user_ids),
            self._load_group_links(s3_user_ids),
        )

    def _load_user_links(
        self,
        s3_user_ids: list[int],
    ) -> dict[int, list[S3UserUserLink]]:
        if not s3_user_ids:
            return {}
        rows = self.db.execute(
            select(
                UserS3User.s3_user_id,
                User,
                UserS3User.allow_manager_browser_data_access, UserS3User.manager_access, UserS3User.browser_mode,
            )
            .join(User, User.id == UserS3User.user_id)
            .where(UserS3User.s3_user_id.in_(s3_user_ids))
            .order_by(UserS3User.s3_user_id.asc(), User.email.asc(), User.id.asc())
        ).all()
        links_by_s3_user: dict[int, list[S3UserUserLink]] = {}
        avatar_service = AssetService(self.db)
        avatar_by_user = avatar_service.user_avatar_descriptors([user for _, user, *_ in rows])
        for s3_user_id, user, allow_browser, manager_access, browser_mode in rows:
            normalized_s3_user_id = int(s3_user_id)
            links_by_s3_user.setdefault(normalized_s3_user_id, []).append(
                S3UserUserLink(
                    user_id=int(user.id),
                    user_email=user.email,
                    user_full_name=user.full_name,
                    user_avatar=avatar_by_user[int(user.id)],
                    allow_manager_browser_data_access=allow_browser,
                    manager_access=manager_access,
                    browser_mode=browser_mode,
                )
            )
        return links_by_s3_user

    def _load_group_links(
        self,
        s3_user_ids: list[int],
    ) -> dict[int, list[S3UserGroupLink]]:
        if not s3_user_ids:
            return {}
        rows = self.db.execute(
            select(
                UiGroupS3User.s3_user_id,
                UiGroup,
                UiGroupS3User.allow_manager_browser_data_access, UiGroupS3User.manager_access, UiGroupS3User.browser_mode,
            )
            .join(UiGroup, UiGroup.id == UiGroupS3User.group_id)
            .where(UiGroupS3User.s3_user_id.in_(s3_user_ids))
            .order_by(
                UiGroupS3User.s3_user_id.asc(),
                UiGroup.name.asc(),
                UiGroup.id.asc(),
            )
        ).all()
        links_by_s3_user: dict[int, list[S3UserGroupLink]] = {}
        avatar_service = AssetService(self.db)
        avatar_by_group = avatar_service.group_avatar_descriptors([group for _, group, *_ in rows])
        for s3_user_id, group, allow_browser, manager_access, browser_mode in rows:
            normalized_s3_user_id = int(s3_user_id)
            links_by_s3_user.setdefault(normalized_s3_user_id, []).append(
                S3UserGroupLink(
                    group_id=int(group.id),
                    group_name=group.name,
                    group_description=group.description,
                    group_avatar=avatar_by_group[int(group.id)],
                    allow_manager_browser_data_access=allow_browser,
                    manager_access=manager_access,
                    browser_mode=browser_mode,
                )
            )
        return links_by_s3_user

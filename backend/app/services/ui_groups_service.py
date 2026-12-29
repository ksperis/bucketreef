# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.domain_errors import UiGroupNotFoundError
from app.db import (
    S3Account,
    S3User,
    UiGroup,
    UiGroupS3Account,
    UiGroupS3Connection,
    UiGroupS3User,
    User,
    UserUiGroup,
)
from app.db.openstack import cloud_groups
from app.db.ui_group import ALL_USERS_SYSTEM_KEY
from app.models.ui_group import (
    UiGroupCreate,
    UiGroupUpdate,
)
from app.models.user import (
    AccountMembership,
    S3UserMembership,
)
from app.services.s3_connection_associations_service import sync_connection_access
from app.services.association_sync import (
    sync_simple_association_links,
    sync_workspace_association_links,
)
from app.services.association_validation import (
    ensure_association_ids_exist,
    ensure_shared_s3_connections,
    normalize_association_ids,
)
from app.services.openstack_associations_service import sync_openstack_cloud_links
from app.services.personal_key_service import PersonalKeyService, capture_personal_keys, stage_personal_key_revocations
from app.services.portal_role_sync import (
    acquire_portal_role_write_transaction,
    capture_effective_portal_roles,
    commit_portal_role_changes,
)
from app.services.organization_scope import native_resource_in_scope
from app.services.asset_service import OWNER_UI_GROUP, AssetService, delete_owner_assets
from app.services.ui_group_query_service import UiGroupQueryService
from app.services.ui_principal_access import principal_access_column_values
from app.utils.normalize import normalize_optional_string
from app.utils.time import utcnow


class UiGroupsService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.queries = UiGroupQueryService(db)

    def _existing_portal_scope(self, group: UiGroup) -> tuple[set[int], set[int]]:
        user_query = (
            select(User.id).where(User.is_active.is_(True))
            if group.system_key == ALL_USERS_SYSTEM_KEY
            else select(UserUiGroup.user_id).where(UserUiGroup.group_id == group.id)
        )
        user_ids = set(self.db.scalars(user_query))
        account_ids = set(
            self.db.scalars(
                select(UiGroupS3Account.account_id).where(UiGroupS3Account.group_id == group.id)
            ).all()
        )
        return user_ids, account_ids

    def create_group(
        self, payload: UiGroupCreate, *, organization_id: int | None = None,
        authorize: Callable[[UiGroup | None], None] | None = None,
    ) -> UiGroup:
        acquire_portal_role_write_transaction(self.db)
        if authorize is not None:
            authorize(None)
        name = self._available_name(payload.name, organization_id=organization_id)
        affected_user_ids = {int(user_id) for user_id in payload.user_ids}
        affected_account_ids = {int(link.account_id) for link in payload.account_links}
        portal_roles_before = capture_effective_portal_roles(
            self.db,
            user_ids=affected_user_ids,
            account_ids=affected_account_ids,
        )
        now = utcnow()
        group = UiGroup(
            name=name,
            organization_id=organization_id,
            description=normalize_optional_string(payload.description),
            **principal_access_column_values(payload),
            created_at=now,
            updated_at=now,
        )
        self.db.add(group)
        self.db.flush()
        AssetService(self.db).set_group_avatar_choice(group, payload.avatar_source, payload.avatar_icon)
        self._set_user_links(group, payload.user_ids)
        self._set_account_links(group, payload.account_links)
        self._set_s3_user_links(group, payload.s3_user_links)
        self._set_s3_connection_links(group, payload.s3_connection_ids, payload.browser_s3_connection_ids)
        if payload.openstack_cloud_ids:
            self._set_openstack_cloud_links(group, payload.openstack_cloud_ids)
        self.db.flush()
        commit_portal_role_changes(
            self.db,
            before=portal_roles_before,
            user_ids=affected_user_ids,
            account_ids=affected_account_ids,
        )
        self.db.refresh(group)
        return group

    def update_group(
        self, group_id: int, payload: UiGroupUpdate, *, authorize: Callable[[UiGroup], None] | None = None,
    ) -> UiGroup:
        group = self.get_group(group_id)
        acquire_portal_role_write_transaction(self.db)
        if authorize is not None:
            authorize(group)
        affected_user_ids, affected_account_ids = self._updated_portal_scope(group, payload)
        portal_roles_before = capture_effective_portal_roles(
            self.db,
            user_ids=affected_user_ids,
            account_ids=affected_account_ids,
        )
        # A suspended user can still own a key through the implicit All users grant.
        owners = None if group.system_key == ALL_USERS_SYSTEM_KEY else affected_user_ids
        before = capture_personal_keys(self.db, owner_ids=owners) if (
            payload.model_fields_set & {"user_ids", "account_links", "s3_user_links"}
        ) else set()
        self._apply_group_update(group, payload)
        group.updated_at = utcnow()
        self.db.add(group)
        self.db.flush()
        retire = stage_personal_key_revocations(self.db, before)
        commit_portal_role_changes(
            self.db,
            before=portal_roles_before,
            user_ids=affected_user_ids,
            account_ids=affected_account_ids,
        )
        PersonalKeyService(self.db).finish(retire)
        self.db.refresh(group)
        return group

    def _updated_portal_scope(
        self,
        group: UiGroup,
        payload: UiGroupUpdate,
    ) -> tuple[set[int], set[int]]:
        existing_user_ids, existing_account_ids = self._existing_portal_scope(group)
        affected_user_ids = existing_user_ids | {
            int(user_id) for user_id in (payload.user_ids or [])
        }
        affected_account_ids = existing_account_ids | {
            int(link.account_id) for link in (payload.account_links or [])
        }
        return affected_user_ids, affected_account_ids

    def _apply_group_update(self, group: UiGroup, payload: UiGroupUpdate) -> None:
        self._apply_group_field_update(group, payload)
        self._sync_group_associations(group, payload)

    def _apply_group_field_update(self, group: UiGroup, payload: UiGroupUpdate) -> None:
        fields = payload.model_fields_set
        if "name" in fields:
            if group.system_key and payload.name.strip() != group.name:
                raise ValueError("System groups cannot be renamed")
            group.name = self._available_name(payload.name, organization_id=group.organization_id, exclude_id=group.id)
        if "description" in fields:
            group.description = normalize_optional_string(payload.description)
        if "avatar_source" in fields or "avatar_icon" in fields:
            avatar_service = AssetService(self.db)
            current_source, current_icon = avatar_service.group_avatar_choice(group)
            avatar_source = payload.avatar_source if "avatar_source" in fields else current_source
            avatar_icon = payload.avatar_icon if "avatar_icon" in fields else current_icon
            avatar_service.set_group_avatar_choice(group, avatar_source, avatar_icon)
        for column, value in principal_access_column_values(payload).items():
            setattr(group, column, value)

    def _sync_group_associations(self, group: UiGroup, payload: UiGroupUpdate) -> None:
        if payload.user_ids is not None:
            if group.system_key:
                raise ValueError("System groups use implicit membership")
            self._set_user_links(group, payload.user_ids)
        if payload.account_links is not None:
            self._set_account_links(group, payload.account_links)
        if payload.s3_user_links is not None:
            self._set_s3_user_links(group, payload.s3_user_links)
        if payload.s3_connection_ids is not None or payload.browser_s3_connection_ids is not None:
            self._set_s3_connection_links(group, payload.s3_connection_ids, payload.browser_s3_connection_ids)
        if payload.openstack_cloud_ids is not None:
            self._set_openstack_cloud_links(group, payload.openstack_cloud_ids)

    def delete_group(self, group_id: int, *, authorize: Callable[[UiGroup], None] | None = None) -> None:
        group = self.get_group(group_id)
        acquire_portal_role_write_transaction(self.db)
        if authorize is not None:
            authorize(group)
        if group.system_key:
            raise ValueError("System groups cannot be deleted")
        affected_user_ids, affected_account_ids = self._existing_portal_scope(group)
        portal_roles_before = capture_effective_portal_roles(
            self.db,
            user_ids=affected_user_ids,
            account_ids=affected_account_ids,
        )
        before = capture_personal_keys(self.db, owner_ids=affected_user_ids)
        delete_owner_assets(self.db, OWNER_UI_GROUP, group.id)
        self.db.delete(group)
        self.db.flush()
        retire = stage_personal_key_revocations(self.db, before)
        commit_portal_role_changes(
            self.db,
            before=portal_roles_before,
            user_ids=affected_user_ids,
            account_ids=affected_account_ids,
            sync_promotions=False,
        )
        PersonalKeyService(self.db).finish(retire)

    def get_group(self, group_id: int) -> UiGroup:
        group = self.queries.get_group(group_id)
        if group is None:
            raise UiGroupNotFoundError("UI group not found")
        return group

    def _set_user_links(self, group: UiGroup, target_ids: list[int]) -> None:
        cleaned_ids = normalize_association_ids(target_ids)
        ensure_association_ids_exist(
            self.db,
            User.id,
            cleaned_ids,
            entity_label="Users",
            scope=User.organization_id == group.organization_id,
        )
        changed_user_ids = sync_simple_association_links(
            self.db,
            owner_column=UserUiGroup.group_id,
            owner_id=group.id,
            target_column=UserUiGroup.user_id,
            desired_ids=cleaned_ids,
        )
        if changed_user_ids:
            affected_cloud_ids = {
                int(cloud_id)
                for cloud_id in self.db.scalars(
                    select(cloud_groups.c.cloud_id).where(
                        cloud_groups.c.group_id == group.id
                    )
                ).all()
            }
        else:
            affected_cloud_ids = set()
        if affected_cloud_ids:
            from app.services.openstack_service import OpenStackService

            OpenStackService(self.db).invalidate_user_access(
                {int(user_id) for user_id in changed_user_ids},
                affected_cloud_ids,
            )

    def _set_account_links(self, group: UiGroup, links: list[AccountMembership]) -> None:
        cleaned = {int(link.account_id): link for link in links}
        ensure_association_ids_exist(
            self.db,
            S3Account.id,
            cleaned,
            entity_label="S3 accounts",
            scope=native_resource_in_scope(S3Account, group.organization_id, active_only=False),
        )

        sync_workspace_association_links(
            self.db,
            owner_column=UiGroupS3Account.group_id,
            owner_id=group.id,
            target_column=UiGroupS3Account.account_id,
            desired_by_id=cleaned,
        )

    def _set_s3_user_links(self, group: UiGroup, links: list[S3UserMembership]) -> None:
        cleaned = {int(link.s3_user_id): link for link in links}
        cleaned_ids = sorted(cleaned)
        ensure_association_ids_exist(
            self.db,
            S3User.id,
            cleaned_ids,
            entity_label="S3 users",
            scope=native_resource_in_scope(S3User, group.organization_id, active_only=False),
        )
        sync_workspace_association_links(
            self.db,
            owner_column=UiGroupS3User.group_id,
            owner_id=group.id,
            target_column=UiGroupS3User.s3_user_id,
            desired_by_id=cleaned,
        )

    def _set_s3_connection_links(
        self, group: UiGroup, target_ids: list[int] | None, browser_ids: list[int] | None = None,
    ) -> None:
        desired_ids = set(target_ids or ()) | set(browser_ids or ())
        if desired_ids and group.organization_id is not None:
            raise ValueError("Shared connections are outside the organization scope.")
        ensure_shared_s3_connections(self.db, desired_ids)
        sync_connection_access(
            self.db,
            owner_column=UiGroupS3Connection.group_id,
            owner_id=group.id,
            target_column=UiGroupS3Connection.s3_connection_id,
            manager_ids=target_ids,
            browser_ids=browser_ids,
        )

    def _set_openstack_cloud_links(self, group: UiGroup, target_ids: list[int]) -> None:
        sync_openstack_cloud_links(self.db, group, target_ids)

    def _normalize_name(self, value: str) -> str:
        name = str(value or "").strip()
        if not name:
            raise ValueError("UI group name is required")
        return name

    def _available_name(self, value: str, *, organization_id: int | None, exclude_id: Optional[int] = None) -> str:
        name = self._normalize_name(value)
        statement = select(UiGroup.id).where(
            UiGroup.organization_id == organization_id, func.lower(UiGroup.name) == name.lower(),
        )
        if exclude_id is not None:
            statement = statement.where(UiGroup.id != exclude_id)
        if self.db.scalar(statement.limit(1)) is not None:
            raise ValueError("UI group already exists")
        return name

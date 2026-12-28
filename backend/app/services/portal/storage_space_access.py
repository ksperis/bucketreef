# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import copy
import logging
from collections.abc import Iterator
from typing import TYPE_CHECKING, cast, Optional, TypeGuard

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.db import (
    AccountIAMUser,
    PortalStorageSpaceGrant,
    PortalStorageSpaceMetadata,
    S3Account,
    UiGroupS3Account,
    User,
    UserS3Account,
    UserUiGroup,
)
from app.core.domain_enums import PortalAccountRole
from app.models.portal_storage_spaces import (
    PortalStorageSpaceAccountMemberRole,
    PortalStorageSpaceRole,
    PortalStorageSpaceShareScope,
    PortalStorageSpaceVisibility,
)
from app.services.portal.exceptions import PortalOperationError
from app.services.rgw_iam import RGWIAMService
from app.utils.account_roles import PORTAL_BROWSER_DATA_ROLE, PORTAL_DATA_ROLE_VALUES, portal_data_role_rank

if TYPE_CHECKING:
    from app.services.access_context_contracts import AccountAccess


logger = logging.getLogger(__name__)


class PortalStorageSpaceAccessMixin:
    def _metadata_visibility(
        self,
        metadata: PortalStorageSpaceMetadata | None,
    ) -> PortalStorageSpaceVisibility:
        if metadata is None:
            return "private"
        return cast(PortalStorageSpaceVisibility, metadata.visibility)

    def _metadata_share_scope(
        self,
        metadata: PortalStorageSpaceMetadata | None,
    ) -> PortalStorageSpaceShareScope:
        if metadata is None:
            return "restricted"
        return cast(PortalStorageSpaceShareScope, metadata.share_scope)

    def _metadata_account_member_role(
        self,
        metadata: PortalStorageSpaceMetadata | None,
    ) -> Optional[PortalStorageSpaceAccountMemberRole]:
        if metadata is None:
            return None
        return cast(Optional[PortalStorageSpaceAccountMemberRole], metadata.account_member_role)

    def _storage_space_role_is_valid(
        self,
        role: Optional[str],
    ) -> TypeGuard[PortalStorageSpaceRole]:
        return role in {"Viewer", "Editor", "Owner", "Manager"}

    def _best_storage_space_role(self, *roles: Optional[str]) -> Optional[PortalStorageSpaceRole]:
        best: Optional[PortalStorageSpaceRole] = None
        for role in roles:
            if not self._storage_space_role_is_valid(role):
                continue
            if best is None or self._role_precedence(role) > self._role_precedence(best):
                best = role
        return best

    def _portal_account_member_map(
        self,
        account: S3Account,
    ) -> dict[int, tuple[User, str, set[str]]]:
        from app.db import UiGroup
        from app.db.ui_group import ALL_USERS_SYSTEM_KEY
        from app.services.organization_scope import native_resource_in_scope

        rows_by_user: dict[int, tuple[User, str, set[str]]] = {}

        def merge(
            user: User,
            portal_role: str | None,
            browser_mode: str | None,
            source: str,
        ) -> None:
            data_role = portal_role or (PORTAL_BROWSER_DATA_ROLE if browser_mode == "portal" else None)
            if not user.is_active or data_role not in PORTAL_DATA_ROLE_VALUES:
                return
            current = rows_by_user.get(user.id)
            effective_portal_role = max(data_role, current[1], key=portal_data_role_rank) if current else data_role
            sources = set(current[2]) if current else set()
            sources.add(source)
            rows_by_user[user.id] = (user, effective_portal_role, sources)

        direct_rows = self.db.execute(
            select(User, UserS3Account.portal_role, UserS3Account.browser_mode)
            .join(UserS3Account, UserS3Account.user_id == User.id)
            .join(S3Account, S3Account.id == UserS3Account.account_id)
            .where(S3Account.id == account.id, native_resource_in_scope(S3Account, User.organization_id))
        ).all()
        for user, portal_role, browser_mode in direct_rows:
            merge(user, portal_role, browser_mode, "direct")

        group_rows = self.db.execute(
            select(User, UiGroupS3Account.portal_role, UiGroupS3Account.browser_mode)
            .join(UserUiGroup, UserUiGroup.user_id == User.id)
            .join(UiGroupS3Account, UiGroupS3Account.group_id == UserUiGroup.group_id)
            .join(UiGroup, UiGroup.id == UserUiGroup.group_id)
            .join(S3Account, S3Account.id == UiGroupS3Account.account_id)
            .where(
                S3Account.id == account.id,
                UiGroup.organization_id.is_not_distinct_from(User.organization_id),
                native_resource_in_scope(S3Account, User.organization_id),
            )
        ).all()
        for user, portal_role, browser_mode in group_rows:
            merge(user, portal_role, browser_mode, "group")

        all_users_link = self.db.scalar(select(UiGroupS3Account)
            .join(UiGroup, UiGroupS3Account.group_id == UiGroup.id)
            .join(S3Account, S3Account.id == UiGroupS3Account.account_id)
            .where(
                UiGroup.system_key == ALL_USERS_SYSTEM_KEY, UiGroup.organization_id.is_(None),
                S3Account.id == account.id, S3Account.storage_allocation_id.is_(None),
            ))
        if all_users_link is not None and (all_users_link.portal_role or all_users_link.browser_mode == "portal"):
            for user in self.db.scalars(select(User).where(
                User.is_active.is_(True), User.role.in_(("ui_user", "ui_admin", "ui_superadmin")),
                User.organization_id.is_(None),
            )):
                merge(user, all_users_link.portal_role, all_users_link.browser_mode, "group")

        return rows_by_user

    def _storage_space_effective_role(
        self,
        user: User,
        access: "AccountAccess",
        metadata: PortalStorageSpaceMetadata | None,
        role: Optional[PortalStorageSpaceRole],
        *,
        include_archived: bool = False,
    ) -> Optional[PortalStorageSpaceRole]:
        if metadata is None:
            return None
        if metadata.archived_at and not include_archived:
            return None
        if metadata.owner_user_id == user.id:
            return "Owner"
        if access.portal_role == PortalAccountRole.PORTAL_MANAGER.value:
            return "Manager"
        if metadata.archived_at:
            return role if include_archived and role in {"Owner", "Manager"} else None
        if self._metadata_visibility(metadata) != "shared":
            return None
        return role

    def _storage_space_roles_by_bucket(
        self,
        target: User,
        account: S3Account,
        portal_role: str | None,
        *,
        include_archived: bool = False,
    ) -> dict[str, PortalStorageSpaceRole]:
        return {
            metadata.bucket_name: role
            for metadata, role in self._storage_spaces_with_roles(
                target, account, portal_role, include_archived=include_archived
            )
        }

    def _storage_spaces_with_roles(
        self,
        target: User,
        account: S3Account,
        portal_role: str | None,
        *,
        include_archived: bool,
        load_owner: bool = False,
        bucket_name: str | None = None,
    ) -> Iterator[tuple[PortalStorageSpaceMetadata, PortalStorageSpaceRole]]:
        if portal_role not in PORTAL_DATA_ROLE_VALUES:
            return
        statement = (
            select(PortalStorageSpaceMetadata, PortalStorageSpaceGrant.role)
            .outerjoin(
                PortalStorageSpaceGrant,
                (PortalStorageSpaceGrant.storage_space_metadata_id == PortalStorageSpaceMetadata.id)
                & (PortalStorageSpaceGrant.user_id == target.id),
            )
            .where(PortalStorageSpaceMetadata.account_id == account.id)
        )
        if bucket_name is not None:
            statement = statement.where(PortalStorageSpaceMetadata.bucket_name == bucket_name)
        if load_owner:
            statement = statement.options(joinedload(PortalStorageSpaceMetadata.owner_user))
        for metadata, grant_role in self.db.execute(statement).all():
            if metadata.archived_at and not include_archived:
                continue
            if portal_role == PortalAccountRole.PORTAL_MANAGER.value:
                yield metadata, "Manager"
                continue
            if metadata.owner_user_id == target.id:
                yield metadata, "Owner"
                continue
            if self._metadata_visibility(metadata) != "shared":
                continue
            role = self._best_storage_space_role(
                self._metadata_account_member_role(metadata),
                grant_role,
            )
            if role:
                yield metadata, role

    def _user_s3_account_portal_role(
        self,
        user_id: int,
        account_id: int,
    ) -> Optional[str]:
        account = self.db.scalar(
            select(S3Account).where(S3Account.id == account_id)
        )
        if account is None:
            return None
        row = self._portal_account_member_map(account).get(user_id)
        return row[1] if row else None

    def list_existing_user_bucket_access(
        self,
        target: User,
        account: S3Account,
        portal_role: str,
        *,
        include_archived: bool = False,
    ) -> list[str]:
        """Read bucket permissions without provisioning IAM user/key side effects."""
        return sorted(
            self.list_existing_user_storage_space_access(
                target,
                account,
                portal_role,
                include_archived=include_archived,
            ).keys()
        )

    def list_existing_user_storage_space_access(
        self,
        target: User,
        account: S3Account,
        portal_role: str,
        *,
        include_archived: bool = False,
    ) -> dict[str, PortalStorageSpaceRole]:
        """Read active Storage Space permissions from DB without IAM side effects."""
        return self._storage_space_roles_by_bucket(
            target,
            account,
            portal_role,
            include_archived=include_archived,
        )

    def _sync_user_storage_space_policy_projection(
        self,
        iam_service: RGWIAMService,
        iam_username: Optional[str],
        access_by_bucket: dict[str, PortalStorageSpaceRole],
        account: Optional[S3Account] = None,
    ) -> None:
        if not iam_username:
            raise PortalOperationError("IAM username missing for this portal user")
        policy = iam_service.get_user_inline_policy(iam_username, self._bucket_access_policy_name) or {}
        statements = policy.get("Statement") or []
        if not isinstance(statements, list):
            statements = [statements]
        managed_sids = {self._bucket_access_sid, *self._storage_space_share_sids()}
        next_statements = [
            copy.deepcopy(stmt)
            for stmt in statements
            if isinstance(stmt, dict) and stmt.get("Sid") not in managed_sids
        ]
        for role in ("Viewer", "Editor", "Owner"):
            resources: list[str] = []
            for bucket_name, bucket_role in sorted(access_by_bucket.items()):
                if bucket_role != role:
                    continue
                resources.extend(self._bucket_arns(bucket_name, account))
            if resources:
                next_statements.append(
                    {
                        "Sid": self._storage_space_share_sid(role),
                        "Effect": "Allow",
                        "Action": self._storage_space_role_actions(role),
                        "Resource": resources,
                    }
                )
        if next_statements:
            iam_service.put_user_inline_policy(
                iam_username,
                self._bucket_access_policy_name,
                {
                    "Version": policy.get("Version") or "2012-10-17",
                    "Statement": next_statements,
                },
            )
            return
        iam_service.delete_user_inline_policy(iam_username, self._bucket_access_policy_name)

    def _sync_user_storage_space_projection(
        self,
        user: User,
        account: S3Account,
        portal_role: str,
        iam_service: RGWIAMService,
        iam_username: Optional[str],
    ) -> None:
        access_by_bucket = (
            {}
            if portal_role == PortalAccountRole.PORTAL_MANAGER.value
            else self._storage_space_roles_by_bucket(user, account, portal_role)
        )
        self._sync_user_storage_space_policy_projection(
            iam_service,
            iam_username,
            access_by_bucket,
            account,
        )

    def _storage_space_participant_user_ids(self, metadata: PortalStorageSpaceMetadata) -> set[int]:
        user_ids: set[int] = set()
        if metadata.owner_user_id is not None:
            user_ids.add(metadata.owner_user_id)
        grant_user_ids = self.db.scalars(
            select(PortalStorageSpaceGrant.user_id).where(
                PortalStorageSpaceGrant.storage_space_metadata_id == metadata.id
            )
        ).all()
        user_ids.update(user_id for user_id in grant_user_ids if user_id is not None)
        account = self.db.scalar(
            select(S3Account).where(S3Account.id == metadata.account_id)
        )
        if account is not None:
            member_map = self._portal_account_member_map(account)
            user_ids.update(
                user_id
                for user_id, (_target, role, _sources) in member_map.items()
                if role == PortalAccountRole.PORTAL_MANAGER.value
            )
            if self._metadata_account_member_role(metadata):
                user_ids.update(member_map)
        return user_ids

    def _sync_storage_space_participant_projections(
        self,
        account: S3Account,
        metadata: PortalStorageSpaceMetadata,
        *,
        extra_user_ids: Optional[set[int]] = None,
    ) -> None:
        participant_user_ids = self._storage_space_participant_user_ids(metadata)
        if extra_user_ids:
            participant_user_ids.update(extra_user_ids)
        self._sync_storage_space_user_projections(account, participant_user_ids)

    def _sync_storage_space_user_projections(
        self,
        account: S3Account,
        user_ids: set[int],
    ) -> None:
        if not user_ids:
            return
        rows = self.db.execute(
            select(User, AccountIAMUser.iam_username)
            .outerjoin(
                AccountIAMUser,
                (AccountIAMUser.user_id == User.id) & (AccountIAMUser.account_id == account.id),
            )
            .where(User.id.in_(user_ids))
        ).all()
        member_roles = {user_id: row[1] for user_id, row in self._portal_account_member_map(account).items()}
        rows = [(target, member_roles.get(target.id), iam_username) for target, iam_username in rows if iam_username]
        if not rows:
            return
        iam_service = self._get_iam_service(account)
        for target, portal_role, iam_username in rows:
            if portal_role not in PORTAL_DATA_ROLE_VALUES:
                continue
            self._sync_user_group_membership(
                iam_service,
                iam_username,
                portal_role,
                account=account,
            )
            self._sync_user_storage_space_projection(target, account, portal_role, iam_service, iam_username)

    def _sync_storage_space_access_projection(
        self,
        account: S3Account,
        metadata: PortalStorageSpaceMetadata,
        *,
        extra_user_ids: Optional[set[int]] = None,
        sync_participants: bool = True,
        sync_bucket_policy: bool = True,
    ) -> None:
        if sync_participants:
            self._sync_storage_space_participant_projections(
                account,
                metadata,
                extra_user_ids=extra_user_ids,
            )
        if sync_bucket_policy:
            self._sync_storage_space_bucket_policy(account, metadata.bucket_name, metadata)

    def _restore_storage_space_access_projection(
        self,
        account: S3Account,
        metadata: PortalStorageSpaceMetadata,
        *,
        extra_user_ids: Optional[set[int]] = None,
        sync_participants: bool = True,
        sync_bucket_policy: bool = True,
    ) -> bool:
        try:
            self._sync_storage_space_access_projection(
                account,
                metadata,
                extra_user_ids=extra_user_ids,
                sync_participants=sync_participants,
                sync_bucket_policy=sync_bucket_policy,
            )
        except Exception as exc:  # pragma: no cover - defensive remote failure
            logger.error(
                "Unable to restore Storage Space access projection for %s: %s",
                metadata.bucket_name,
                exc,
            )
            return True
        return False

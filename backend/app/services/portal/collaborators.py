# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import func, select

from app.core.domain_enums import PortalAccountRole, TrendWindow
from app.db import (
    PortalExternalAccessCredential,
    PortalStorageSpaceGrant,
    PortalStorageSpaceMetadata,
    S3Account,
    UiGroupS3Account,
    User,
    UserS3Account,
    UserUiGroup,
)
from app.models.portal_storage_spaces import (
    PortalStorageSpaceCollaboratorPreview,
    PortalStorageSpaceGrantRole,
    PortalStorageSpaceRole,
)
from app.models.portal_sharing import (
    PortalCollaborator,
    PortalCollaboratorAccessReview,
    PortalCollaboratorStorageSpaceAccess,
    PortalCollaboratorSummary,
    PortalCollaboratorTrend,
    PortalCollaboratorsResponse,
)
from app.models.user import UserAvatar
from app.services.portal.exceptions import PortalForbiddenError, PortalNotFoundError
from app.services.asset_service import AssetService
from app.utils.account_roles import PORTAL_STORAGE_SPACE_COLLABORATOR_ROLES
from app.utils.time import utcnow

if TYPE_CHECKING:
    from app.services.access_context_contracts import AccountAccess


COLLABORATOR_TREND_WINDOWS: tuple[tuple[TrendWindow, str, int], ...] = (
    ("month", "last 30 days", 28),
    ("week", "last week", 6),
    ("day", "yesterday", 1),
)
STORAGE_SPACE_COLLABORATOR_PREVIEW_LIMIT = 5


class PortalCollaboratorsMixin:
    def _storage_space_preview_users(
        self,
        metadata_rows: list[PortalStorageSpaceMetadata],
        member_map: dict[int, tuple[User, str, set[str]]],
    ) -> dict[int, User]:
        users_by_id = {user_id: member[0] for user_id, member in member_map.items()}
        owner_user_ids = {
            metadata.owner_user_id
            for metadata in metadata_rows
            if metadata.owner_user_id is not None
        }
        missing_owner_ids = owner_user_ids - set(users_by_id)
        if missing_owner_ids:
            users_by_id.update(
                {
                    target.id: target
                    for target in self.db.scalars(
                        select(User).where(User.id.in_(missing_owner_ids))
                    ).all()
                }
            )
        return users_by_id

    def _storage_space_preview_grants(
        self,
        metadata_rows: list[PortalStorageSpaceMetadata],
        users_by_id: dict[int, User],
    ) -> dict[int, list[tuple[User, PortalStorageSpaceGrantRole]]]:
        metadata_ids = [metadata.id for metadata in metadata_rows if metadata.id is not None]
        if not metadata_ids:
            return {}
        grants_by_metadata_id: dict[int, list[tuple[User, PortalStorageSpaceGrantRole]]] = {}
        rows = self.db.execute(
            select(
                PortalStorageSpaceGrant.storage_space_metadata_id,
                PortalStorageSpaceGrant.role,
                User,
            )
            .join(User, User.id == PortalStorageSpaceGrant.user_id)
            .where(PortalStorageSpaceGrant.storage_space_metadata_id.in_(metadata_ids))
        ).all()
        for metadata_id, role, target in rows:
            if role not in {"Viewer", "Editor"}:
                continue
            users_by_id[target.id] = target
            grants_by_metadata_id.setdefault(metadata_id, []).append((target, role))
        return grants_by_metadata_id

    def _storage_space_preview_roles(
        self,
        metadata: PortalStorageSpaceMetadata,
        member_map: dict[int, tuple[User, str, set[str]]],
        users_by_id: dict[int, User],
        grants_by_metadata_id: dict[int, list[tuple[User, PortalStorageSpaceGrantRole]]],
    ) -> dict[int, PortalStorageSpaceRole]:
        roles_by_user_id: dict[int, PortalStorageSpaceRole] = {}
        visibility = self._metadata_visibility(metadata)
        if visibility == "private" and metadata.owner_user_id in users_by_id:
            roles_by_user_id[metadata.owner_user_id] = "Owner"
            return roles_by_user_id
        if visibility != "shared":
            return roles_by_user_id
        if self._metadata_share_scope(metadata) == "account":
            default_role = self._metadata_account_member_role(metadata) or "Editor"
            for user_id, (_target, portal_role, _sources) in member_map.items():
                if portal_role not in PORTAL_STORAGE_SPACE_COLLABORATOR_ROLES:
                    continue
                roles_by_user_id[user_id] = self._best_storage_space_role(
                    roles_by_user_id.get(user_id),
                    default_role,
                ) or default_role
            return roles_by_user_id
        if metadata.id is None:
            return roles_by_user_id
        for target, grant_role in grants_by_metadata_id.get(metadata.id, []):
            roles_by_user_id[target.id] = self._best_storage_space_role(
                roles_by_user_id.get(target.id),
                grant_role,
            ) or grant_role
        return roles_by_user_id

    def _storage_space_collaborator_previews(
        self,
        account: S3Account,
        metadata_rows: list[PortalStorageSpaceMetadata],
    ) -> dict[str, tuple[list[PortalStorageSpaceCollaboratorPreview], int]]:
        if not metadata_rows:
            return {}
        member_map = self._portal_account_member_map(account)
        users_by_id = self._storage_space_preview_users(metadata_rows, member_map)
        grants_by_metadata_id = self._storage_space_preview_grants(
            metadata_rows,
            users_by_id,
        )

        avatar_by_user = AssetService(self.db).user_avatar_descriptors(
            list(users_by_id.values())
        )
        result: dict[str, tuple[list[PortalStorageSpaceCollaboratorPreview], int]] = {}
        for metadata in metadata_rows:
            roles_by_user_id = self._storage_space_preview_roles(
                metadata,
                member_map,
                users_by_id,
                grants_by_metadata_id,
            )

            previews = [
                PortalStorageSpaceCollaboratorPreview(
                    user_id=user_id,
                    email=target.email,
                    display_name=target.full_name,
                    role=role,
                    avatar=avatar_by_user[int(target.id)],
                )
                for user_id, role in roles_by_user_id.items()
                if (target := users_by_id.get(user_id)) is not None
            ]
            previews.sort(key=lambda item: ((item.display_name or item.email).lower(), item.email.lower()))
            result[metadata.bucket_name] = (
                previews[:STORAGE_SPACE_COLLABORATOR_PREVIEW_LIMIT],
                len(previews),
            )
        return result

    def _portal_access_source(self, sources: set[str]) -> str:
        if sources == {"direct"}:
            return "direct"
        if sources == {"group"}:
            return "group"
        return "direct_and_group"

    def _portal_collaborator_source_dates(
        self,
        account: S3Account,
        user_ids: set[int],
    ) -> dict[int, dict[str, datetime]]:
        dates_by_user: dict[int, dict[str, datetime]] = {user_id: {} for user_id in user_ids}
        if not user_ids:
            return dates_by_user

        direct_rows = self.db.execute(
            select(UserS3Account.user_id, UserS3Account.created_at).where(
                UserS3Account.account_id == account.id,
                UserS3Account.user_id.in_(user_ids),
            )
        ).all()
        for user_id, created_at in direct_rows:
            if created_at is not None:
                dates_by_user.setdefault(user_id, {})["direct"] = created_at

        group_rows = self.db.execute(
            select(User.id, UserUiGroup.created_at, UiGroupS3Account.created_at)
            .join(UserUiGroup, UserUiGroup.user_id == User.id)
            .join(UiGroupS3Account, UiGroupS3Account.group_id == UserUiGroup.group_id)
            .where(
                User.id.in_(user_ids),
                UiGroupS3Account.account_id == account.id,
            )
        ).all()
        for user_id, group_member_at, group_account_at in group_rows:
            source_dates = [value for value in (group_member_at, group_account_at) if value is not None]
            if not source_dates:
                continue
            effective_at = max(source_dates)
            current = dates_by_user.setdefault(user_id, {}).get("group")
            if current is None or effective_at < current:
                dates_by_user[user_id]["group"] = effective_at

        return dates_by_user

    def _portal_collaborator_member_since(
        self,
        target: User,
        sources: set[str],
        source_dates: dict[str, datetime] | None,
    ) -> datetime | None:
        dated_sources = [source_dates[source] for source in sources if source_dates and source in source_dates]
        if dated_sources:
            return min(dated_sources)
        return target.created_at

    def _portal_collaborator_trend(self, collaborators: list[PortalCollaborator]) -> PortalCollaboratorTrend | None:
        if not collaborators:
            return None
        today = utcnow().date()
        for window, label, min_age_days in COLLABORATOR_TREND_WINDOWS:
            cutoff = today - timedelta(days=min_age_days)
            baseline_count = sum(
                1
                for collaborator in collaborators
                if collaborator.member_since is not None and collaborator.member_since.date() <= cutoff
            )
            if baseline_count > 0 or window == "day":
                return PortalCollaboratorTrend(
                    label=label,
                    collaborator_count=baseline_count,
                )
        return None

    def _portal_external_access_key_count(self, user: User, access: "AccountAccess") -> int:
        visible_bucket_names = {
            space.internal_bucket_name or space.id
            for space in self.list_storage_spaces(user, access)
            if space.internal_bucket_name or space.id
        }
        if not visible_bucket_names:
            return 0
        return int(
            self.db.scalar(
                select(func.count())
                .select_from(PortalExternalAccessCredential)
                .where(
                    PortalExternalAccessCredential.account_id == access.account.id,
                    PortalExternalAccessCredential.bucket_name.in_(visible_bucket_names),
                    PortalExternalAccessCredential.status == "Active",
                    PortalExternalAccessCredential.revoked_at.is_(None),
                )
            )
            or 0
        )

    def _portal_collaborator(
        self,
        target: User,
        portal_role: str,
        sources: set[str],
        source_dates: dict[str, datetime] | None,
        *,
        can_review_access: bool,
        avatar: UserAvatar | None = None,
    ) -> PortalCollaborator:
        return PortalCollaborator(
            user_id=target.id,
            email=target.email,
            display_name=target.full_name,
            portal_role=portal_role if portal_role in {PortalAccountRole.PORTAL_USER.value, PortalAccountRole.PORTAL_MANAGER.value} else None,
            access_source=self._portal_access_source(sources),
            member_since=self._portal_collaborator_member_since(
                target,
                sources,
                source_dates,
            ),
            avatar=(
                avatar
                if avatar is not None
                else AssetService(self.db).user_avatar_descriptor(target)
            ),
            can_review_access=can_review_access,
        )

    def _portal_collaborator_space_access(
        self,
        metadata: PortalStorageSpaceMetadata,
        grant_role: str | None,
        *,
        target_user_id: int,
        portal_role: str,
        can_manage_portal_users: bool,
    ) -> PortalCollaboratorStorageSpaceAccess | None:
        role: PortalStorageSpaceRole | None = None
        source = None
        if metadata.owner_user_id == target_user_id:
            role, source = "Owner", "owner"
        elif portal_role == PortalAccountRole.PORTAL_MANAGER.value:
            role, source = "Manager", "project_manager"
        elif (
            self._metadata_visibility(metadata) == "shared"
            and self._metadata_share_scope(metadata) == "account"
        ):
            role = self._metadata_account_member_role(metadata) or "Editor"
            source = "team"
        elif (
            self._metadata_visibility(metadata) == "shared"
            and self._metadata_share_scope(metadata) == "restricted"
            and grant_role in {"Viewer", "Editor"}
        ):
            role, source = grant_role, "direct"
        if role is None or source is None:
            return None
        return PortalCollaboratorStorageSpaceAccess(
            storage_space_id=metadata.bucket_name,
            storage_space_name=self._display_storage_space_name(metadata.bucket_name, metadata),
            role=role,
            source=source,
            can_revoke=source == "direct" and can_manage_portal_users,
        )

    def _portal_collaborator_space_accesses(
        self,
        access: "AccountAccess",
        target_user_id: int,
        portal_role: str,
    ) -> list[PortalCollaboratorStorageSpaceAccess]:
        rows = self.db.execute(
            select(PortalStorageSpaceMetadata, PortalStorageSpaceGrant.role)
            .outerjoin(
                PortalStorageSpaceGrant,
                (PortalStorageSpaceGrant.storage_space_metadata_id == PortalStorageSpaceMetadata.id)
                & (PortalStorageSpaceGrant.user_id == target_user_id),
            )
            .where(
                PortalStorageSpaceMetadata.account_id == access.account.id,
                PortalStorageSpaceMetadata.archived_at.is_(None),
            )
        ).all()
        space_accesses = [
            item
            for metadata, grant_role in rows
            if (
                item := self._portal_collaborator_space_access(
                    metadata,
                    grant_role,
                    target_user_id=target_user_id,
                    portal_role=portal_role,
                    can_manage_portal_users=access.capabilities.can_manage_portal_users,
                )
            )
            is not None
        ]
        space_accesses.sort(key=lambda item: (item.storage_space_name.lower(), item.storage_space_id.lower()))
        return space_accesses

    def _portal_collaborator_review_actions(
        self,
        user: User,
        access: "AccountAccess",
        target_user_id: int,
        portal_role: str,
        sources: set[str],
    ) -> tuple[bool, bool]:
        direct_only = self._portal_access_source(sources) == "direct"
        can_manage = access.capabilities.can_manage_portal_users
        can_request_project_removal = (
            can_manage
            and portal_role == PortalAccountRole.PORTAL_USER.value
            and direct_only
        )
        if not can_manage or target_user_id == user.id or not direct_only:
            return can_request_project_removal, False
        direct_membership = self.db.scalar(
            select(UserS3Account).where(
                UserS3Account.user_id == target_user_id,
                UserS3Account.account_id == access.account.id,
            )
        )
        can_request_role_change = bool(
            direct_membership is not None
            and direct_membership.portal_role in {
                PortalAccountRole.PORTAL_USER.value,
                PortalAccountRole.PORTAL_MANAGER.value,
            }
        )
        return can_request_project_removal, can_request_role_change

    def list_portal_collaborators(
        self,
        user: User,
        access: "AccountAccess",
    ) -> PortalCollaboratorsResponse:
        member_map = self._portal_account_member_map(access.account)
        source_dates = self._portal_collaborator_source_dates(access.account, set(member_map))
        avatar_by_user = AssetService(self.db).user_avatar_descriptors(
            [target for target, _, _ in member_map.values()]
        )
        collaborators = [
            self._portal_collaborator(
                target,
                portal_role,
                sources,
                source_dates.get(user_id),
                can_review_access=access.capabilities.can_manage_portal_users or user.id == user_id,
                avatar=avatar_by_user[int(target.id)],
            )
            for user_id, (target, portal_role, sources) in member_map.items()
        ]
        collaborators = sorted(collaborators, key=lambda item: item.email.lower())
        return PortalCollaboratorsResponse(
            summary=PortalCollaboratorSummary(
                collaborator_count=len(collaborators),
                external_access_key_count=self._portal_external_access_key_count(user, access),
                trend=self._portal_collaborator_trend(collaborators),
            ),
            collaborators=collaborators,
        )

    def get_portal_collaborator_access_review(
        self,
        user: User,
        access: "AccountAccess",
        target_user_id: int,
    ) -> PortalCollaboratorAccessReview:
        member_map = self._portal_account_member_map(access.account)
        member = member_map.get(target_user_id)
        if member is None:
            raise PortalNotFoundError("Portal collaborator not found.")
        if user.id != target_user_id and not access.capabilities.can_manage_portal_users:
            raise PortalForbiddenError("Reviewing this collaborator is not allowed.")

        target, portal_role, sources = member
        source_dates = self._portal_collaborator_source_dates(access.account, {target_user_id})
        collaborator = self._portal_collaborator(
            target,
            portal_role,
            sources,
            source_dates.get(target_user_id),
            can_review_access=True,
        )
        space_accesses = self._portal_collaborator_space_accesses(
            access,
            target_user_id,
            portal_role,
        )
        can_request_project_removal, can_request_role_change = self._portal_collaborator_review_actions(
            user,
            access,
            target_user_id,
            portal_role,
            sources,
        )
        return PortalCollaboratorAccessReview(
            collaborator=collaborator,
            can_request_project_removal=can_request_project_removal,
            can_request_role_change=can_request_role_change,
            space_accesses=space_accesses,
        )

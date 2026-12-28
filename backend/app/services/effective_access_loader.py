# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Database loader for effective-access resolution."""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import literal, select, union_all
from sqlalchemy.orm import Session, joinedload

from app.db import (
    S3Account,
    S3Connection,
    S3User,
    UiGroup,
    UiGroupS3Account,
    UiGroupS3Connection,
    UiGroupS3User,
    User,
    UserS3Account,
    UserS3Connection,
    UserS3User,
    UserUiGroup,
)
from app.core.domain_enums import ManagerAccountRole
from app.db.s3_connection import private_connection_inventory_predicates
from app.db.ui_group import ALL_USERS_SYSTEM_KEY
from app.services.access_context_contracts import EffectiveAccountGroupRole, EffectiveAccountLink
from app.services.effective_access_contracts import BrowserGrant, BrowserResource, EffectiveAccessSource
from app.services.organization_scope import native_resource_in_scope
from app.utils.account_roles import (
    ManagerAccountRoleValue,
    PortalAccountRoleValue,
    max_portal_account_role,
)


@dataclass
class _AccountRoleAccumulator:
    account_id: int
    direct_manager_role: ManagerAccountRoleValue | None = None
    direct_portal_role: PortalAccountRoleValue | None = None
    direct_allow_manager_browser_data_access: bool = False
    group_roles: list[
        tuple[
            int,
            str,
            ManagerAccountRoleValue | None,
            PortalAccountRoleValue | None,
            bool,
        ]
    ] = field(default_factory=list)

    def build(self) -> EffectiveAccountLink:
        manager_role = (
            ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value
            if self.direct_manager_role is not None
            or any(source[2] is not None for source in self.group_roles)
            else None
        )
        portal_role = max_portal_account_role(
            self.direct_portal_role,
            *(source[3] for source in self.group_roles),
        )
        if manager_role is None and portal_role is None:
            raise ValueError("Account association has no role")
        return EffectiveAccountLink(
            account_id=self.account_id,
            manager_role=manager_role,
            portal_role=portal_role,
            direct_manager_role=self.direct_manager_role,
            direct_portal_role=self.direct_portal_role,
            direct_determines_effective_manager_role=(
                self.direct_manager_role is not None
                and self.direct_manager_role == manager_role
            ),
            direct_determines_effective_portal_role=(
                self.direct_portal_role is not None
                and self.direct_portal_role == portal_role
            ),
            direct_allow_manager_browser_data_access=(
                self.direct_allow_manager_browser_data_access
            ),
            group_sources=tuple(
                EffectiveAccountGroupRole(
                    group_id=group_id,
                    group_name=group_name,
                    manager_role=group_manager_role,
                    portal_role=group_portal_role,
                    determines_effective_manager_role=(
                        group_manager_role is not None
                        and group_manager_role == manager_role
                    ),
                    determines_effective_portal_role=(
                        group_portal_role is not None
                        and group_portal_role == portal_role
                    ),
                    allow_manager_browser_data_access=allow_manager_browser_data_access,
                )
                for (
                    group_id,
                    group_name,
                    group_manager_role,
                    group_portal_role,
                    allow_manager_browser_data_access,
                ) in sorted(
                    self.group_roles,
                    key=lambda source: (source[1].lower(), source[0]),
                )
            ),
        )


@dataclass(frozen=True)
class _GroupMembershipIndex:
    groups_by_user: dict[int, list[UiGroup]]
    user_ids_by_group: dict[int, list[int]]
    group_names: dict[int, str]

    @property
    def group_ids(self) -> list[int]:
        return list(self.group_names)


_GrantSourcesByUser = dict[int, dict[int, list[EffectiveAccessSource]]]


@dataclass
class _S3UserGrantIndex:
    sources_by_user: _GrantSourcesByUser
    browser_sources_by_user: _GrantSourcesByUser


@dataclass(frozen=True)
class LoadedEffectiveAccess:
    groups: _GroupMembershipIndex
    account_accumulators: dict[int, dict[int, _AccountRoleAccumulator]]
    s3_user_grants: _S3UserGrantIndex
    connection_sources_by_user: _GrantSourcesByUser
    owned_private_user_ids: set[int]
    browser_grants: dict[int, dict[BrowserResource, list[BrowserGrant]]]


@dataclass(frozen=True)
class LoadedEffectiveAccessResources:
    accounts_by_id: dict[int, S3Account]
    s3_users_by_id: dict[int, S3User]


class EffectiveAccessLoader:
    """Load persisted grants needed by effective-access policy resolution."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def load(self, users: list[User]) -> LoadedEffectiveAccess:
        user_ids = [int(user.id) for user in users]
        groups = self._load_group_memberships(users)
        account_accumulators = self._load_account_roles(user_ids, groups)
        s3_user_grants, connection_sources = self._load_manager_resource_grants(user_ids, groups)
        return LoadedEffectiveAccess(
            groups=groups,
            account_accumulators=account_accumulators,
            s3_user_grants=s3_user_grants,
            connection_sources_by_user=connection_sources,
            owned_private_user_ids=self._load_owned_private_user_ids(user_ids),
            browser_grants=self._load_browser_grants(user_ids, groups),
        )

    def load_related_resources(
        self,
        loaded: LoadedEffectiveAccess,
    ) -> LoadedEffectiveAccessResources:
        account_ids = {
            account_id
            for accumulators in loaded.account_accumulators.values()
            for account_id in accumulators
        }
        account_ids.update(
            resource_id
            for grants in loaded.browser_grants.values()
            for kind, resource_id in grants
            if kind == "account"
        )
        accounts_by_id = (
            {
                int(account.id): account
                for account in self.db.scalars(
                    select(S3Account)
                    .options(joinedload(S3Account.storage_endpoint))
                    .where(S3Account.id.in_(account_ids))
                ).all()
            }
            if account_ids
            else {}
        )

        s3_user_ids = {
            s3_user_id
            for sources in loaded.s3_user_grants.sources_by_user.values()
            for s3_user_id in sources
        }
        s3_user_ids.update(
            resource_id
            for grants in loaded.browser_grants.values()
            for kind, resource_id in grants
            if kind == "s3_user"
        )
        s3_users_by_id = (
            {
                int(s3_user.id): s3_user
                for s3_user in self.db.scalars(
                    select(S3User).where(S3User.id.in_(s3_user_ids))
                ).all()
            }
            if s3_user_ids
            else {}
        )
        return LoadedEffectiveAccessResources(
            accounts_by_id=accounts_by_id,
            s3_users_by_id=s3_users_by_id,
        )

    def persisted_browser_grants(self, users: list[User]) -> dict[int, dict[BrowserResource, list[BrowserGrant]]]:
        """Include suspended and lower-priority grants when deciding key ownership."""
        groups = self._load_group_memberships(users, include_inactive=True)
        return self._load_browser_grants([user.id for user in users], groups, active_only=False)

    def _load_browser_grants(
        self, user_ids: list[int], groups: _GroupMembershipIndex, *, active_only: bool = True,
    ) -> dict[int, dict[BrowserResource, list[BrowserGrant]]]:
        grants: dict[int, dict[BrowserResource, list[BrowserGrant]]] = {
            user_id: {} for user_id in user_ids
        }
        direct = EffectiveAccessSource(kind="direct")
        for user_id, kind, resource_id, mode in self.db.execute(union_all(
            select(UserS3Account.user_id, literal("account"), UserS3Account.account_id, UserS3Account.browser_mode)
            .join(User, User.id == UserS3Account.user_id)
            .join(S3Account, S3Account.id == UserS3Account.account_id)
            .where(
                UserS3Account.user_id.in_(user_ids), UserS3Account.browser_mode.is_not(None),
                native_resource_in_scope(S3Account, User.organization_id, active_only=active_only),
            ),
            select(UserS3User.user_id, literal("s3_user"), UserS3User.s3_user_id, UserS3User.browser_mode)
            .join(User, User.id == UserS3User.user_id)
            .join(S3User, S3User.id == UserS3User.s3_user_id)
            .where(
                UserS3User.user_id.in_(user_ids), UserS3User.browser_mode.is_not(None),
                native_resource_in_scope(S3User, User.organization_id, active_only=active_only),
            ),
            select(UserS3Connection.user_id, literal("connection"), UserS3Connection.s3_connection_id, literal("connection"))
            .join(User, User.id == UserS3Connection.user_id)
            .join(S3Connection, UserS3Connection.s3_connection_id == S3Connection.id)
            .where(
                UserS3Connection.user_id.in_(user_ids), UserS3Connection.browser_access.is_(True),
                S3Connection.is_shared.is_(True), User.organization_id.is_(None),
            ),
        )):
            grants[user_id].setdefault((kind, resource_id), []).append(BrowserGrant(mode, direct))
        if groups.group_ids:
            for group_id, kind, resource_id, mode in self.db.execute(union_all(
                select(UiGroupS3Account.group_id, literal("account"), UiGroupS3Account.account_id, UiGroupS3Account.browser_mode)
                .join(UiGroup, UiGroup.id == UiGroupS3Account.group_id)
                .join(S3Account, S3Account.id == UiGroupS3Account.account_id)
                .where(
                    UiGroupS3Account.group_id.in_(groups.group_ids), UiGroupS3Account.browser_mode.is_not(None),
                    native_resource_in_scope(S3Account, UiGroup.organization_id, active_only=active_only),
                ),
                select(UiGroupS3User.group_id, literal("s3_user"), UiGroupS3User.s3_user_id, UiGroupS3User.browser_mode)
                .join(UiGroup, UiGroup.id == UiGroupS3User.group_id)
                .join(S3User, S3User.id == UiGroupS3User.s3_user_id)
                .where(
                    UiGroupS3User.group_id.in_(groups.group_ids), UiGroupS3User.browser_mode.is_not(None),
                    native_resource_in_scope(S3User, UiGroup.organization_id, active_only=active_only),
                ),
                select(UiGroupS3Connection.group_id, literal("connection"), UiGroupS3Connection.s3_connection_id, literal("connection"))
                .join(UiGroup, UiGroup.id == UiGroupS3Connection.group_id)
                .join(S3Connection, UiGroupS3Connection.s3_connection_id == S3Connection.id)
                .where(
                    UiGroupS3Connection.group_id.in_(groups.group_ids), UiGroupS3Connection.browser_access.is_(True),
                    S3Connection.is_shared.is_(True), UiGroup.organization_id.is_(None),
                ),
            )):
                source = EffectiveAccessSource(kind="group", group_id=group_id, group_name=groups.group_names[group_id])
                for user_id in groups.user_ids_by_group[group_id]:
                    grants[user_id].setdefault((kind, resource_id), []).append(BrowserGrant(mode, source))
        return grants

    def _load_group_memberships(self, users: list[User], *, include_inactive: bool = False) -> _GroupMembershipIndex:
        user_ids = [int(user.id) for user in users]
        groups_by_user: dict[int, list[UiGroup]] = {user_id: [] for user_id in user_ids}
        user_ids_by_group: dict[int, list[int]] = {}
        group_names: dict[int, str] = {}
        rows = self.db.execute(
            select(UserUiGroup, UiGroup)
            .join(UiGroup, UiGroup.id == UserUiGroup.group_id)
            .join(User, User.id == UserUiGroup.user_id)
            .where(
                UserUiGroup.user_id.in_(user_ids),
                UiGroup.organization_id.is_not_distinct_from(User.organization_id),
            )
            .order_by(UserUiGroup.user_id.asc(), UiGroup.name.asc(), UiGroup.id.asc())
        ).all()
        for membership, group in rows:
            user_id = int(membership.user_id)
            group_id = int(group.id)
            groups_by_user[user_id].append(group)
            user_ids_by_group.setdefault(group_id, []).append(user_id)
            group_names[group_id] = str(group.name)

        all_users_group = self.db.scalar(
            select(UiGroup).where(UiGroup.system_key == ALL_USERS_SYSTEM_KEY, UiGroup.organization_id.is_(None)).limit(1)
        )
        if all_users_group is not None:
            group_id = int(all_users_group.id)
            eligible_user_ids = [
                int(user.id)
                for user in users
                if (include_inactive or user.is_active)
                and user.role in {"ui_user", "ui_admin", "ui_superadmin"}
                and user.organization_id is None
            ]
            for user_id in eligible_user_ids:
                if all(int(group.id) != group_id for group in groups_by_user[user_id]):
                    groups_by_user[user_id].append(all_users_group)
            if eligible_user_ids:
                user_ids_by_group[group_id] = eligible_user_ids
                group_names[group_id] = str(all_users_group.name)
        return _GroupMembershipIndex(
            groups_by_user=groups_by_user,
            user_ids_by_group=user_ids_by_group,
            group_names=group_names,
        )

    def _load_account_roles(
        self,
        user_ids: list[int],
        groups: _GroupMembershipIndex,
    ) -> dict[int, dict[int, _AccountRoleAccumulator]]:
        accumulators: dict[int, dict[int, _AccountRoleAccumulator]] = {
            user_id: {} for user_id in user_ids
        }
        direct_rows = self.db.scalars(
            select(UserS3Account)
            .join(User, User.id == UserS3Account.user_id)
            .join(S3Account, S3Account.id == UserS3Account.account_id)
            .where(
                UserS3Account.user_id.in_(user_ids),
                UserS3Account.manager_role.is_not(None) | UserS3Account.portal_role.is_not(None),
                native_resource_in_scope(S3Account, User.organization_id),
            )
        ).all()
        for link in direct_rows:
            user_id = int(link.user_id)
            account_id = int(link.account_id)
            accumulator = accumulators[user_id].setdefault(
                account_id,
                _AccountRoleAccumulator(account_id=account_id),
            )
            accumulator.direct_manager_role = link.manager_role
            accumulator.direct_portal_role = link.portal_role
            accumulator.direct_allow_manager_browser_data_access = (
                link.allow_manager_browser_data_access
            )

        if not groups.group_ids:
            return accumulators

        group_rows = self.db.scalars(
            select(UiGroupS3Account)
            .join(UiGroup, UiGroup.id == UiGroupS3Account.group_id)
            .join(S3Account, S3Account.id == UiGroupS3Account.account_id)
            .where(
                UiGroupS3Account.group_id.in_(groups.group_ids),
                UiGroupS3Account.manager_role.is_not(None) | UiGroupS3Account.portal_role.is_not(None),
                native_resource_in_scope(S3Account, UiGroup.organization_id),
            )
        ).all()
        for link in group_rows:
            group_id = int(link.group_id)
            for user_id in groups.user_ids_by_group.get(group_id, []):
                account_id = int(link.account_id)
                accumulator = accumulators[user_id].setdefault(
                    account_id,
                    _AccountRoleAccumulator(account_id=account_id),
                )
                accumulator.group_roles.append(
                    (
                        group_id,
                        groups.group_names[group_id],
                        link.manager_role,
                        link.portal_role,
                        link.allow_manager_browser_data_access,
                    )
                )
        return accumulators

    def _load_manager_resource_grants(
        self,
        user_ids: list[int],
        groups: _GroupMembershipIndex,
    ) -> tuple[_S3UserGrantIndex, _GrantSourcesByUser]:
        grants = _S3UserGrantIndex(
            sources_by_user={user_id: {} for user_id in user_ids},
            browser_sources_by_user={user_id: {} for user_id in user_ids},
        )
        connection_sources: _GrantSourcesByUser = {user_id: {} for user_id in user_ids}

        def add_grant(
            user_id: int,
            kind: str,
            resource_id: int,
            browser_allowed: bool,
            source: EffectiveAccessSource,
        ) -> None:
            if kind == "s3_user":
                grants.sources_by_user[user_id].setdefault(resource_id, []).append(source)
                if browser_allowed:
                    grants.browser_sources_by_user[user_id].setdefault(resource_id, []).append(source)
            else:
                connection_sources[user_id].setdefault(resource_id, []).append(source)

        direct = EffectiveAccessSource(kind="direct")
        for user_id, kind, resource_id, browser_allowed in self.db.execute(union_all(
            select(
                UserS3User.user_id, literal("s3_user"), UserS3User.s3_user_id,
                UserS3User.allow_manager_browser_data_access,
            )
            .join(User, User.id == UserS3User.user_id)
            .join(S3User, S3User.id == UserS3User.s3_user_id)
            .where(
                UserS3User.user_id.in_(user_ids), UserS3User.manager_access.is_(True),
                native_resource_in_scope(S3User, User.organization_id),
            ),
            select(
                UserS3Connection.user_id, literal("connection"), UserS3Connection.s3_connection_id,
                literal(False),
            )
            .join(User, User.id == UserS3Connection.user_id)
            .join(S3Connection, UserS3Connection.s3_connection_id == S3Connection.id)
            .where(
                UserS3Connection.user_id.in_(user_ids),
                UserS3Connection.manager_access.is_(True),
                S3Connection.is_shared.is_(True),
                User.organization_id.is_(None),
            ),
        )):
            add_grant(user_id, kind, resource_id, browser_allowed, direct)

        if groups.group_ids:
            for group_id, kind, resource_id, browser_allowed in self.db.execute(union_all(
                select(
                    UiGroupS3User.group_id, literal("s3_user"), UiGroupS3User.s3_user_id,
                    UiGroupS3User.allow_manager_browser_data_access,
                )
                .join(UiGroup, UiGroup.id == UiGroupS3User.group_id)
                .join(S3User, S3User.id == UiGroupS3User.s3_user_id)
                .where(
                    UiGroupS3User.group_id.in_(groups.group_ids), UiGroupS3User.manager_access.is_(True),
                    native_resource_in_scope(S3User, UiGroup.organization_id),
                ),
                select(
                    UiGroupS3Connection.group_id, literal("connection"), UiGroupS3Connection.s3_connection_id,
                    literal(False),
                )
                .join(UiGroup, UiGroup.id == UiGroupS3Connection.group_id)
                .join(S3Connection, UiGroupS3Connection.s3_connection_id == S3Connection.id)
                .where(
                    UiGroupS3Connection.group_id.in_(groups.group_ids),
                    UiGroupS3Connection.manager_access.is_(True),
                    S3Connection.is_shared.is_(True),
                    UiGroup.organization_id.is_(None),
                ),
            )):
                source = EffectiveAccessSource(
                    kind="group", group_id=group_id, group_name=groups.group_names[group_id],
                )
                for user_id in groups.user_ids_by_group[group_id]:
                    add_grant(user_id, kind, resource_id, browser_allowed, source)
        return grants, connection_sources

    def _load_owned_private_user_ids(self, user_ids: list[int]) -> set[int]:
        return {
            int(user_id)
            for user_id in self.db.scalars(
                select(S3Connection.created_by_user_id)
                .where(
                    S3Connection.created_by_user_id.in_(user_ids),
                    *private_connection_inventory_predicates(),
                )
                .distinct()
            ).all()
        }

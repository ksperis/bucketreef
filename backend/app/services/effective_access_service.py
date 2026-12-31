# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Central authorization policy for UI-user storage execution contexts."""

from __future__ import annotations

from app.models.feature_policy import FeaturePolicy, ManagerFeaturePolicies, resolve_feature_policy
from app.services import app_settings_service

from dataclasses import dataclass, replace
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.config import get_settings
from app.core.domain_enums import BrowserAccessMode, ManagerAccountRole, StorageProvider, is_admin_ui_role
from app.core.runtime_surfaces import runtime_surface_enabled
from app.db import (
    ManagedPrivateAccess, Organization, S3Account, S3Connection, S3ConnectionTag, S3User,
    StorageEndpoint, StorageEndpointTag, UiGroup, UiGroupOrganizationAdminGrant, User,
    UserOrganizationAdminGrant, UserUiGroup,
)
from app.models.app_settings import GeneralSettings
from app.models.user import EffectiveUserAccess, ManagerToolAccess
from app.services.access_context_contracts import BucketMigrationAccessScope, EffectiveAccountLink
from app.services.association_names import (
    load_s3_account_names,
    load_s3_user_names,
    load_shared_s3_connection_names,
)
from app.services.effective_access_contracts import (
    BROWSER_MODE_PRIORITY,
    BrowserAccessDecision, BrowserGrant, BrowserResource, EffectiveAccessSource, ResolvedUserAccess,
)
from app.services.effective_access_loader import EffectiveAccessLoader
from app.services.feature_policy_service import manager_browser_automatic_access_state
from app.services.manager_tool_access import MANAGER_TOOL_COLUMNS, MANAGER_TOOL_ROLES
from app.services.mappers.effective_access import effective_user_access_from_resolved
from app.utils.storage_endpoint_features import resolve_feature_flags
from app.utils.time import utcnow


def standalone_browser_enabled(general: GeneralSettings) -> bool:
    return general.browser_enabled and general.browser_root_enabled and runtime_surface_enabled(get_settings(), "browser")


@dataclass(frozen=True)
class _ResolvedFeatureAccess:
    can_access_ceph_admin: bool
    can_access_storage_ops: bool
    can_create_manual_private_connections: bool
    allow_multisite_endpoint_switching: bool
    manager_tool_access: ManagerToolAccess
    browser_advanced_features_enabled: bool


class EffectiveAccessService:
    """Single source for role aggregation and executable UI-user contexts."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.loader = EffectiveAccessLoader(db)

    def resolve_user(self, user: User) -> ResolvedUserAccess:
        return self.resolve_users([user])[int(user.id)]

    def organization_admin_ids(self, user: User) -> set[int]:
        """Resolve delegated administration without conferring a storage grant."""
        if not user.is_active:
            return set()
        return self.configured_organization_admin_ids(user)

    def configured_organization_admin_ids(self, user: User) -> set[int]:
        """Resolve administration grants even before an invited user can sign in."""
        if user.role not in MANAGER_TOOL_ROLES:
            return set()
        if not app_settings_service.load_app_settings_for_db(self.db).general.organizations_enabled:
            return set()
        direct = select(UserOrganizationAdminGrant.organization_id).where(
            UserOrganizationAdminGrant.user_id == user.id,
        )
        if user.organization_id is not None:
            direct = direct.where(UserOrganizationAdminGrant.organization_id == user.organization_id)
            inherited = (
                select(UiGroupOrganizationAdminGrant.organization_id)
                .join(UiGroup, UiGroup.id == UiGroupOrganizationAdminGrant.group_id)
                .join(UserUiGroup, UserUiGroup.group_id == UiGroup.id)
                .where(
                    UserUiGroup.user_id == user.id,
                    UiGroup.system_key.is_(None),
                    UiGroup.organization_id == user.organization_id,
                    UiGroupOrganizationAdminGrant.organization_id == user.organization_id,
                )
            )
            direct = direct.union(inherited)
        return set(self.db.scalars(
            select(Organization.id).where(Organization.is_active.is_(True), Organization.id.in_(direct))
        ))

    @staticmethod
    def _ordered_sources(
        sources: list[EffectiveAccessSource],
    ) -> tuple[EffectiveAccessSource, ...]:
        deduplicated = {
            (source.kind, source.group_id): source
            for source in sources
        }
        return tuple(
            sorted(
                deduplicated.values(),
                key=lambda source: (
                    {
                        "direct": 0,
                        "group": 1,
                        "resource": 2,
                        "platform": 3,
                    }.get(source.kind, 4),
                    (source.group_name or "").lower(),
                    source.group_id or 0,
                ),
            )
        )

    @classmethod
    def _flag_sources(
        cls,
        user: User,
        groups: list[UiGroup],
        field_name: str,
    ) -> tuple[EffectiveAccessSource, ...]:
        sources: list[EffectiveAccessSource] = []
        if bool(getattr(user, field_name)):
            sources.append(EffectiveAccessSource(kind="direct"))
        sources.extend(
            EffectiveAccessSource(
                kind="group",
                group_id=int(group.id),
                group_name=str(group.name),
            )
            for group in groups
            if bool(getattr(group, field_name))
        )
        return cls._ordered_sources(sources)

    def _build_feature_sources(
        self,
        user: User,
        groups: list[UiGroup],
        features: _ResolvedFeatureAccess,
        policies: ManagerFeaturePolicies,
    ) -> dict[str, tuple[EffectiveAccessSource, ...]]:
        sources: dict[str, tuple[EffectiveAccessSource, ...]] = {}
        feature_fields = {
            "ceph_admin": (features.can_access_ceph_admin, "can_access_ceph_admin"),
            "storage_ops": (features.can_access_storage_ops, "can_access_storage_ops"),
            "private_connection_create": (
                features.can_create_manual_private_connections,
                "can_create_manual_private_connections",
            ),
            "multisite_endpoint_switching": (
                features.allow_multisite_endpoint_switching,
                "allow_multisite_endpoint_switching",
            ),
            "browser_advanced_features": (
                features.browser_advanced_features_enabled,
                "browser_advanced_features_enabled",
            ),
        }
        for right_code, (enabled, field_name) in feature_fields.items():
            if enabled:
                sources[right_code] = self._flag_sources(user, groups, field_name)
        for tool, field_name in MANAGER_TOOL_COLUMNS.items():
            if bool(getattr(features.manager_tool_access, tool)):
                right_code = f"manager_{tool}"
                sources[right_code] = self._flag_sources(user, groups, field_name)
                if getattr(policies, tool) == FeaturePolicy.DEFAULT_ON:
                    sources[right_code] = (
                        EffectiveAccessSource(kind="platform"),
                        *sources[right_code],
                    )
        return sources

    def resolve_users(self, users: list[User]) -> dict[int, ResolvedUserAccess]:
        """Resolve direct and inherited access for many UI users without N+1 queries."""

        user_by_id = {int(user.id): user for user in users}
        user_ids = list(user_by_id)
        if not user_ids:
            return {}

        loaded = self.loader.load(list(user_by_id.values()))
        groups = loaded.groups
        account_accumulators = loaded.account_accumulators
        s3_user_grants = loaded.s3_user_grants
        connection_sources_by_user = loaded.connection_sources_by_user
        owned_private_user_ids = loaded.owned_private_user_ids
        resources = self.loader.load_related_resources(loaded)
        accounts_by_id = resources.accounts_by_id
        s3_users_by_id = resources.s3_users_by_id

        settings = app_settings_service.load_app_settings_for_db(self.db)
        policies = settings.manager.feature_policies
        resolved_by_user: dict[int, ResolvedUserAccess] = {}
        for user_id, user in user_by_id.items():
            user_groups = groups.groups_by_user[user_id]
            features = self._resolve_feature_access(user, user_groups, policies)
            feature_sources = self._build_feature_sources(
                user,
                user_groups,
                features,
                policies,
            )

            account_links: list[EffectiveAccountLink] = []
            account_browser_sources: dict[int, tuple[EffectiveAccessSource, ...]] = {}
            for accumulator in account_accumulators[user_id].values():
                link = accumulator.build()
                browser_sources: list[EffectiveAccessSource] = []
                admin_role = ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value
                if (
                    link.direct_manager_role == admin_role
                    and link.direct_allow_manager_browser_data_access
                ):
                    browser_sources.append(EffectiveAccessSource(kind="direct"))
                browser_sources.extend(
                    EffectiveAccessSource(
                        kind="group",
                        group_id=source.group_id,
                        group_name=source.group_name,
                    )
                    for source in link.group_sources
                    if source.manager_role == admin_role
                    and source.allow_manager_browser_data_access
                )
                account = accounts_by_id.get(link.account_id)
                if account is not None:
                    automatic_state = manager_browser_automatic_access_state(
                        policies,
                        account,
                    )
                    link = replace(
                        link,
                        manager_browser_automatic_allowed=automatic_state.enabled,
                        manager_browser_automatic_source=(
                            automatic_state.source if automatic_state.enabled else None
                        ),
                    )
                    if link.manager_role == admin_role and automatic_state.enabled:
                        browser_sources.append(
                            EffectiveAccessSource(kind=automatic_state.source)
                        )
                if browser_sources:
                    account_browser_sources[link.account_id] = self._ordered_sources(
                        browser_sources
                    )
                account_links.append(link)
            account_links.sort(key=lambda link: link.account_id)

            s3_user_browser_sources: dict[int, tuple[EffectiveAccessSource, ...]] = {}
            for s3_user_id in sorted(s3_user_grants.sources_by_user[user_id]):
                browser_sources = list(
                    s3_user_grants.browser_sources_by_user[user_id].get(s3_user_id, [])
                )
                s3_user = s3_users_by_id.get(s3_user_id)
                if s3_user is not None:
                    automatic_state = manager_browser_automatic_access_state(
                        policies,
                        s3_user,
                    )
                    if automatic_state.enabled:
                        browser_sources.append(
                            EffectiveAccessSource(kind=automatic_state.source)
                        )
                if browser_sources:
                    s3_user_browser_sources[s3_user_id] = self._ordered_sources(
                        browser_sources
                    )
            resolved_by_user[user_id] = ResolvedUserAccess(
                group_ids=[int(group.id) for group in user_groups],
                account_links=account_links,
                can_access_ceph_admin=features.can_access_ceph_admin,
                can_access_storage_ops=features.can_access_storage_ops,
                can_create_manual_private_connections=features.can_create_manual_private_connections,
                allow_multisite_endpoint_switching=features.allow_multisite_endpoint_switching,
                has_owned_private_connections=user.organization_id is None and user_id in owned_private_user_ids,
                manager_tool_access=features.manager_tool_access,
                browser_advanced_features_enabled=features.browser_advanced_features_enabled,
                feature_sources=feature_sources,
                account_browser_sources=account_browser_sources,
                s3_user_sources={
                    s3_user_id: self._ordered_sources(sources)
                    for s3_user_id, sources in s3_user_grants.sources_by_user[user_id].items()
                },
                s3_user_browser_sources=s3_user_browser_sources,
                s3_connection_sources={
                    connection_id: self._ordered_sources(sources)
                    for connection_id, sources in connection_sources_by_user[user_id].items()
                },
                browser_access={
                    resource: self._browser_decision(
                        user, settings.general, resource, grants, accounts_by_id, s3_users_by_id,
                    )
                    for resource, grants in loaded.browser_grants[user_id].items()
                },
            )
        return resolved_by_user

    def _browser_decision(
        self,
        user: User,
        general: GeneralSettings,
        resource: BrowserResource,
        grants: list[BrowserGrant],
        accounts: dict[int, S3Account],
        s3_users: dict[int, S3User],
    ) -> BrowserAccessDecision:
        kind, resource_id = resource
        available: set[BrowserAccessMode] = set()
        blocked: dict[BrowserAccessMode, str] = {}
        for grant in grants:
            mode = grant.mode
            if not user.is_active or not standalone_browser_enabled(general):
                reason = "browser_disabled"
            elif mode in {"account_root", "shared_key"} and not general.allow_shared_identity_access:
                reason = "shared_identity_disabled"
            elif mode == "portal" and not (general.portal_enabled and general.browser_portal_enabled):
                reason = "portal_disabled"
            elif mode == "portal" and (
                resource_id not in accounts or not self.portal_account_is_compatible(accounts[resource_id])
            ):
                reason = "portal_ineligible"
            elif kind == "account" and mode != "portal" and (
                not general.managed_rgw_accounts_enabled or resource_id not in accounts
            ):
                reason = "resource_unavailable"
            elif kind == "s3_user" and (not general.managed_rgw_users_enabled or resource_id not in s3_users):
                reason = "resource_unavailable"
            elif kind == "connection" and not general.shared_s3_connections_enabled:
                reason = "shared_connections_disabled"
            else:
                available.add(mode)
                continue
            blocked[mode] = reason
        return BrowserAccessDecision(
            tuple(grants), max(available, key=BROWSER_MODE_PRIORITY.__getitem__, default=None),
            {mode: reason for mode, reason in blocked.items() if mode not in available},
        )

    def _resolve_feature_access(
        self,
        user: User,
        groups: list[UiGroup],
        policies: ManagerFeaturePolicies,
    ) -> _ResolvedFeatureAccess:
        role_supports_tools = user.role in MANAGER_TOOL_ROLES
        is_global = user.organization_id is None
        can_access_ceph_admin = (
            self._user_or_group_flag(user, groups, "can_access_ceph_admin")
        ) and is_global and is_admin_ui_role(user.role)
        can_access_storage_ops = (
            self._user_or_group_flag(user, groups, "can_access_storage_ops")
        ) and is_global and role_supports_tools
        manager_tool_access = ManagerToolAccess(
            **{
                output_name: role_supports_tools
                and (is_global or output_name not in {"bucket_compare", "bucket_migration"})
                and resolve_feature_policy(getattr(policies, output_name),
                    True if self._user_or_group_flag(user, groups, user_field) else None).enabled
                for output_name, user_field in MANAGER_TOOL_COLUMNS.items()
            }
        )
        browser_advanced = self._user_or_group_flag(
            user,
            groups,
            "browser_advanced_features_enabled",
        )
        can_create_manual_private_connections = is_global and role_supports_tools and (
            self._user_or_group_flag(
                user,
                groups,
                "can_create_manual_private_connections",
            )
        )
        allow_multisite_endpoint_switching = is_global and role_supports_tools and self._user_or_group_flag(
            user,
            groups,
            "allow_multisite_endpoint_switching",
        )
        return _ResolvedFeatureAccess(
            can_access_ceph_admin=can_access_ceph_admin,
            can_access_storage_ops=can_access_storage_ops,
            can_create_manual_private_connections=(
                can_create_manual_private_connections
            ),
            allow_multisite_endpoint_switching=allow_multisite_endpoint_switching,
            manager_tool_access=manager_tool_access,
            browser_advanced_features_enabled=browser_advanced,
        )

    @staticmethod
    def _user_or_group_flag(
        user: User,
        groups: list[UiGroup],
        field_name: str,
    ) -> bool:
        return bool(getattr(user, field_name)) or any(
            bool(getattr(group, field_name)) for group in groups
        )

    def list_workspace_connections(
        self,
        user: User,
        *,
        workspace: str,
        resolved: ResolvedUserAccess | None = None,
        include_tags: bool = False,
        connection_id: int | None = None,
    ) -> list[S3Connection]:
        if workspace not in {"manager", "browser"}:
            raise ValueError("Unsupported workspace")
        if user.organization_id is not None:
            return []
        general = app_settings_service.load_app_settings_for_db(self.db).general
        if workspace == "browser" and not standalone_browser_enabled(general):
            return []
        if (
            workspace == "manager"
            and not general.private_s3_connections_enabled
            and not general.shared_s3_connections_enabled
        ):
            return []
        effective = resolved or self.resolve_user(user)
        now = utcnow()
        statement = select(S3Connection).where(
            S3Connection.is_active.is_(True),
            (S3Connection.expires_at.is_(None)) | (S3Connection.expires_at > now),
        )
        if connection_id is not None:
            statement = statement.where(S3Connection.id == connection_id)
        if include_tags:
            statement = statement.options(
                selectinload(S3Connection.tag_links).joinedload(S3ConnectionTag.tag_definition),
                joinedload(S3Connection.storage_endpoint)
                .selectinload(StorageEndpoint.tag_links)
                .joinedload(StorageEndpointTag.tag_definition),
            )
        if workspace == "browser":
            allowed = []
            if general.private_s3_connections_enabled:
                allowed.append(and_(
                    S3Connection.is_shared.is_(False),
                    S3Connection.created_by_user_id == user.id,
                    S3Connection.access_browser.is_(True),
                    ~S3Connection.managed_private_access.has(ManagedPrivateAccess.source_context_type.in_(("account", "s3_user"))),
                ))
            shared_ids = [
                resource_id for (kind, resource_id), decision in effective.browser_access.items()
                if kind == "connection" and decision.mode == "connection"
            ]
            if shared_ids:
                allowed.append(and_(S3Connection.is_shared.is_(True), S3Connection.id.in_(shared_ids)))
            if not allowed:
                return []
            return self.db.scalars(statement.where(S3Connection.remediation_required.is_(False), or_(*allowed))).all()
        allowed_connections = []
        if general.private_s3_connections_enabled:
            allowed_connections.append(
                and_(
                    S3Connection.is_shared.is_(False),
                    S3Connection.created_by_user_id == user.id,
                )
            )
        if general.shared_s3_connections_enabled:
            allowed_connections.append(
                and_(
                    S3Connection.is_shared.is_(True),
                    S3Connection.id.in_(effective.s3_connection_ids),
                )
            )
        return self.db.scalars(
            statement.where(
                S3Connection.access_manager.is_(True),
                S3Connection.remediation_required.is_(False),
                or_(*allowed_connections),
            )
        ).all()

    def build_bucket_migration_scope(
        self,
        user: User,
        *,
        resolved: ResolvedUserAccess | None = None,
        auth_session_id: str | None = None,
    ) -> BucketMigrationAccessScope:
        if user.organization_id is not None:
            return BucketMigrationAccessScope(
                user=user, allowed_context_ids=set(), auth_session_id=auth_session_id, admin_account_context_ids=set(),
            )
        effective = resolved if resolved is not None else self.resolve_user(user)
        general = app_settings_service.load_app_settings_for_db(self.db).general
        admin_account_context_ids = {
            str(link.account_id)
            for link in effective.account_links
            if general.managed_rgw_accounts_enabled and self.manager_account_allowed(link)
        }
        allowed_context_ids = set(admin_account_context_ids)
        if general.managed_rgw_users_enabled:
            allowed_context_ids.update(
                f"s3u-{s3_user_id}" for s3_user_id in effective.s3_user_ids
            )
        allowed_context_ids.update(
            f"conn-{connection.id}"
            for connection in self.list_workspace_connections(user, workspace="manager", resolved=effective)
        )
        if auth_session_id:
            from app.services.openstack_service import OpenStackService
            contexts = OpenStackService(self.db).catalogue(user, auth_session_id, cleanup_expired=False)
            allowed_context_ids.update(item.id for item in contexts)
        return BucketMigrationAccessScope(
            user=user,
            allowed_context_ids=allowed_context_ids,
            auth_session_id=auth_session_id,
            admin_account_context_ids=admin_account_context_ids,
        )

    def connection_is_allowed(
        self,
        user: User,
        connection: S3Connection,
        *,
        workspace: str,
        resolved: ResolvedUserAccess | None = None,
    ) -> bool:
        return bool(
            self.list_workspace_connections(
                user,
                workspace=workspace,
                resolved=resolved,
                connection_id=connection.id,
            )
        )

    def manager_browser_connection_is_allowed(
        self,
        user: User,
        connection: S3Connection,
    ) -> bool:
        if user.organization_id is not None or not app_settings_service.load_app_settings_for_db(
            self.db
        ).general.private_s3_connections_enabled:
            return False
        now = utcnow()
        return bool(
            not connection.is_shared
            and connection.created_by_user_id == user.id
            and connection.is_active
            and (connection.expires_at is None or connection.expires_at > now)
            and not connection.remediation_required
            and connection.access_manager
            and connection.access_browser
        )

    @staticmethod
    def portal_account_is_compatible(account: S3Account) -> bool:
        endpoint = account.storage_endpoint
        return bool(
            endpoint is not None and endpoint.provider == StorageProvider.CEPH.value
            and resolve_feature_flags(endpoint).iam_enabled
        )

    def list_portal_accounts(
        self,
        user: User,
        *,
        resolved: ResolvedUserAccess | None = None,
    ) -> list[S3Account]:
        effective = resolved or self.resolve_user(user)
        account_ids = [
            link.account_id
            for link in effective.account_links
            if link.portal_role is not None
        ]
        if not account_ids:
            return []
        accounts = self.db.scalars(
            select(S3Account)
            .options(joinedload(S3Account.storage_endpoint))
            .where(S3Account.id.in_(account_ids))
        ).all()
        return [account for account in accounts if self.portal_account_is_compatible(account)]

    @staticmethod
    def manager_account_allowed(link: EffectiveAccountLink) -> bool:
        return link.manager_role == ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value

    def to_users_effective_access(self, users: list[User]) -> dict[int, EffectiveUserAccess]:
        """Project effective access and associated names for all requested users."""
        resolved_by_user = self.resolve_users(users)

        def browser_resource_ids(kind: str) -> list[int]:
            return sorted(
                resource_id
                for resolved in resolved_by_user.values()
                for (resource_kind, resource_id) in resolved.browser_access
                if resource_kind == kind
            )

        s3_user_names = load_s3_user_names(
            self.db,
            [
                *(
                    s3_user_id
                    for resolved in resolved_by_user.values()
                    for s3_user_id in resolved.s3_user_ids
                ),
                *browser_resource_ids("s3_user"),
            ],
        )
        shared_connection_names = load_shared_s3_connection_names(
            self.db,
            [
                *(
                    connection_id
                    for resolved in resolved_by_user.values()
                    for connection_id in resolved.s3_connection_ids
                ),
                *browser_resource_ids("connection"),
            ],
        )
        account_names = load_s3_account_names(
            self.db,
            [
                *(
                    link.account_id
                    for resolved in resolved_by_user.values()
                    for link in resolved.account_links
                ),
                *browser_resource_ids("account"),
            ],
        )
        return {
            user_id: effective_user_access_from_resolved(
                resolved,
                s3_user_names=s3_user_names,
                shared_connection_names=shared_connection_names,
                account_names=account_names,
            )
            for user_id, resolved in resolved_by_user.items()
        }

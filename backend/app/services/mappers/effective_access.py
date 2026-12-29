# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

from app.models.user import (
    EffectiveAccountGroupSource,
    EffectiveAccountMembership,
    EffectiveBrowserAccountLink,
    EffectiveBrowserS3Connection,
    EffectiveBrowserS3User,
    EffectiveAccountRoleProvenance,
    EffectiveUserAccess,
    LinkedS3Connection,
    LinkedS3User,
    ManagerToolAccess,
)
from app.services.manager_tool_access import MANAGER_TOOL_COLUMNS
from app.services.access_context_contracts import EffectiveAccountGroupRole, EffectiveAccountLink
from app.services.effective_access_contracts import BROWSER_MODE_PRIORITY, ResolvedUserAccess


def _has_group_feature_source(resolved: ResolvedUserAccess, right_code: str) -> bool:
    return any(
        source.kind == "group"
        for source in resolved.feature_sources.get(right_code, ())
    )


def _group_manager_tool_access(resolved: ResolvedUserAccess) -> ManagerToolAccess:
    return ManagerToolAccess(
        **{
            tool: _has_group_feature_source(resolved, f"manager_{tool}")
            for tool in MANAGER_TOOL_COLUMNS
        }
    )


def _effective_account_group_source(
    source: EffectiveAccountGroupRole,
) -> EffectiveAccountGroupSource:
    return EffectiveAccountGroupSource(
        group_id=source.group_id,
        group_name=source.group_name,
        manager_role=source.manager_role,
        portal_role=source.portal_role,
        determines_effective_manager_role=source.determines_effective_manager_role,
        determines_effective_portal_role=source.determines_effective_portal_role,
        allow_manager_browser_data_access=source.allow_manager_browser_data_access,
    )


def _effective_account_membership(link: EffectiveAccountLink) -> EffectiveAccountMembership:
    return EffectiveAccountMembership(
        account_id=link.account_id,
        manager_role=link.manager_role,
        portal_role=link.portal_role,
        allow_manager_browser_data_access=link.manager_browser_allowed,
        provenance=EffectiveAccountRoleProvenance(
            direct_manager_role=link.direct_manager_role,
            direct_portal_role=link.direct_portal_role,
            direct_determines_effective_manager_role=link.direct_determines_effective_manager_role,
            direct_determines_effective_portal_role=link.direct_determines_effective_portal_role,
            direct_allow_manager_browser_data_access=link.direct_allow_manager_browser_data_access,
            groups=[
                _effective_account_group_source(source)
                for source in link.group_sources
            ],
        ),
    )


def _effective_browser_resource_ids(
    resolved: ResolvedUserAccess,
    kind: str,
) -> list[int]:
    return sorted(
        resource_id
        for (resource_kind, resource_id) in resolved.browser_access
        if resource_kind == kind
    )


def _browser_grant_mode(resolved: ResolvedUserAccess, resource: tuple[str, int]) -> str:
    decision = resolved.browser_access[resource]
    return max(
        (grant.mode for grant in decision.grants),
        key=BROWSER_MODE_PRIORITY.__getitem__,
    )


def _effective_browser_access(
    resolved: ResolvedUserAccess,
    *,
    account_names: dict[int, str],
    s3_user_names: dict[int, str],
    shared_connection_names: dict[int, str],
) -> tuple[
    list[EffectiveBrowserAccountLink],
    list[EffectiveBrowserS3User],
    list[EffectiveBrowserS3Connection],
]:
    """Summarize persisted Browser grants (direct and group) for listing projections.

    Feature gates never hide these persisted grants: listing visibility stays
    independent from the standalone Browser workspace toggles.
    """
    account_links = [
        EffectiveBrowserAccountLink(
            account_id=account_id,
            name=account_names.get(account_id) or f"Account #{account_id}",
            browser_mode=_browser_grant_mode(resolved, ("account", account_id)),
        )
        for account_id in _effective_browser_resource_ids(resolved, "account")
    ]
    s3_user_details = [
        EffectiveBrowserS3User(
            id=s3_user_id,
            name=s3_user_names.get(s3_user_id) or f"S3 User #{s3_user_id}",
            browser_mode=_browser_grant_mode(resolved, ("s3_user", s3_user_id)),
        )
        for s3_user_id in _effective_browser_resource_ids(resolved, "s3_user")
    ]
    s3_connection_details = [
        EffectiveBrowserS3Connection(
            id=connection_id,
            name=shared_connection_names.get(connection_id) or f"Connection #{connection_id}",
        )
        for connection_id in _effective_browser_resource_ids(resolved, "connection")
    ]
    return account_links, s3_user_details, s3_connection_details


def effective_user_access_from_resolved(
    resolved: ResolvedUserAccess,
    *,
    s3_user_names: dict[int, str],
    shared_connection_names: dict[int, str],
    account_names: dict[int, str],
) -> EffectiveUserAccess:
    browser_account_links, browser_s3_user_details, browser_s3_connection_details = (
        _effective_browser_access(
            resolved,
            account_names=account_names,
            s3_user_names=s3_user_names,
            shared_connection_names=shared_connection_names,
        )
    )
    return EffectiveUserAccess(
        can_access_ceph_admin=resolved.can_access_ceph_admin,
        can_access_storage_ops=resolved.can_access_storage_ops,
        can_create_manual_private_connections=resolved.can_create_manual_private_connections,
        allow_multisite_endpoint_switching=resolved.allow_multisite_endpoint_switching,
        group_can_access_ceph_admin=_has_group_feature_source(
            resolved,
            "ceph_admin",
        ),
        group_can_access_storage_ops=_has_group_feature_source(
            resolved,
            "storage_ops",
        ),
        group_can_create_manual_private_connections=_has_group_feature_source(
            resolved,
            "private_connection_create",
        ),
        group_allow_multisite_endpoint_switching=_has_group_feature_source(
            resolved,
            "multisite_endpoint_switching",
        ),
        group_browser_advanced_features_enabled=_has_group_feature_source(
            resolved,
            "browser_advanced_features",
        ),
        has_owned_private_connections=resolved.has_owned_private_connections,
        manager_tool_access=resolved.manager_tool_access,
        group_manager_tool_access=_group_manager_tool_access(resolved),
        browser_advanced_features_enabled=resolved.browser_advanced_features_enabled,
        account_links=[
            _effective_account_membership(link)
            for link in resolved.account_links
        ],
        s3_user_details=[
            LinkedS3User(
                id=s3_id,
                name=s3_user_names.get(s3_id) or f"S3 User #{s3_id}",
            )
            for s3_id in resolved.s3_user_ids
        ],
        s3_connection_details=[
            LinkedS3Connection(
                id=connection_id,
                name=shared_connection_names.get(connection_id)
                or f"Connection #{connection_id}",
            )
            for connection_id in resolved.s3_connection_ids
        ],
        browser_account_links=browser_account_links,
        browser_s3_user_details=browser_s3_user_details,
        browser_s3_connection_details=browser_s3_connection_details,
    )

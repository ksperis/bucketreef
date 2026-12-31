# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

from app.models.user import (
    EffectiveAccountAssociation,
    EffectiveAccountGroupSource,
    EffectiveAccountMembership,
    EffectiveAccountRoleProvenance,
    EffectiveS3ConnectionAssociation,
    EffectiveS3UserAssociation,
    EffectiveUserAccess,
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


def _browser_resource_ids(resolved: ResolvedUserAccess, kind: str) -> list[int]:
    return sorted(
        resource_id
        for (resource_kind, resource_id) in resolved.browser_access
        if resource_kind == kind
    )


def _browser_grant_mode(resolved: ResolvedUserAccess, resource: tuple[str, int]) -> str | None:
    decision = resolved.browser_access.get(resource)
    if decision is None or not decision.grants:
        return None
    return max(
        (grant.mode for grant in decision.grants),
        key=BROWSER_MODE_PRIORITY.__getitem__,
    )


def _effective_account_associations(
    resolved: ResolvedUserAccess,
    *,
    account_names: dict[int, str],
) -> list[EffectiveAccountAssociation]:
    """One canonical entry per account ID: membership axes merged with the
    persisted Browser grants, name resolved server-side."""
    membership_by_account = {link.account_id: link for link in resolved.account_links}
    account_ids = sorted(
        set(membership_by_account) | set(_browser_resource_ids(resolved, "account"))
    )
    associations = []
    for account_id in account_ids:
        membership = membership_by_account.get(account_id)
        associations.append(
            EffectiveAccountAssociation(
                account_id=account_id,
                name=account_names.get(account_id) or f"Account #{account_id}",
                manager_role=membership.manager_role if membership else None,
                portal_role=membership.portal_role if membership else None,
                allow_manager_browser_data_access=membership.manager_browser_allowed
                if membership
                else False,
                browser_mode=_browser_grant_mode(resolved, ("account", account_id)),
            )
        )
    return associations


def _effective_s3_user_associations(
    resolved: ResolvedUserAccess,
    *,
    s3_user_names: dict[int, str],
) -> list[EffectiveS3UserAssociation]:
    manager_access_ids = set(resolved.s3_user_ids)
    s3_user_ids = sorted(
        manager_access_ids | set(_browser_resource_ids(resolved, "s3_user"))
    )
    return [
        EffectiveS3UserAssociation(
            id=s3_user_id,
            name=s3_user_names.get(s3_user_id) or f"S3 User #{s3_user_id}",
            manager_access=s3_user_id in manager_access_ids,
            allow_manager_browser_data_access=s3_user_id in resolved.s3_user_browser_sources,
            browser_mode=_browser_grant_mode(resolved, ("s3_user", s3_user_id)),
        )
        for s3_user_id in s3_user_ids
    ]


def _effective_s3_connection_associations(
    resolved: ResolvedUserAccess,
    *,
    shared_connection_names: dict[int, str],
) -> list[EffectiveS3ConnectionAssociation]:
    manager_access_ids = set(resolved.s3_connection_ids)
    connection_ids = sorted(
        manager_access_ids | set(_browser_resource_ids(resolved, "connection"))
    )
    return [
        EffectiveS3ConnectionAssociation(
            id=connection_id,
            name=shared_connection_names.get(connection_id) or f"Connection #{connection_id}",
            manager_access=connection_id in manager_access_ids,
            browser_access=("connection", connection_id) in resolved.browser_access,
        )
        for connection_id in connection_ids
    ]


def effective_user_access_from_resolved(
    resolved: ResolvedUserAccess,
    *,
    s3_user_names: dict[int, str],
    shared_connection_names: dict[int, str],
    account_names: dict[int, str],
) -> EffectiveUserAccess:
    """Project the canonical association read model for listing views.

    Feature gates never hide the persisted Browser grants summarized here:
    listing visibility stays independent from the standalone Browser workspace
    toggles, while authorization decisions stay in EffectiveAccessService.
    """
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
        account_associations=_effective_account_associations(
            resolved,
            account_names=account_names,
        ),
        s3_user_associations=_effective_s3_user_associations(
            resolved,
            s3_user_names=s3_user_names,
        ),
        s3_connection_associations=_effective_s3_connection_associations(
            resolved,
            shared_connection_names=shared_connection_names,
        ),
    )

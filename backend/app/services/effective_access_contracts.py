# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Internal contracts shared by effective-access services and projections."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

from app.core.domain_enums import BrowserAccessMode, EffectiveAccessSourceKind
from app.services.access_context_contracts import EffectiveAccountLink
from app.models.user import ManagerToolAccess
from app.utils.account_roles import PORTAL_BROWSER_DATA_ROLE


@dataclass(frozen=True)
class EffectiveAccessSource:
    """Origin of an effective UI grant used for read-only access auditing."""

    kind: EffectiveAccessSourceKind
    group_id: int | None = None
    group_name: str | None = None


BrowserResourceKind = Literal["account", "s3_user", "connection"]
BrowserResource = tuple[BrowserResourceKind, int]

# Descending mode priority used to summarize persisted Browser grants, shared by
# workspace mode selection and effective-access projections.
BROWSER_MODE_PRIORITY: dict[str, int] = {
    "portal": 1,
    "personal_iam": 2,
    "account_root": 3,
    "personal_key": 1,
    "shared_key": 2,
    "connection": 1,
}


@dataclass(frozen=True)
class BrowserGrant:
    mode: BrowserAccessMode
    source: EffectiveAccessSource


NATIVE_PERSONAL_BROWSER_MODES: dict[str, Literal["personal_iam", "personal_key"]] = {
    "account": "personal_iam",
    "s3_user": "personal_key",
}


def has_native_personal_browser_grant(kind: str, grants: Iterable[BrowserGrant]) -> bool:
    mode = NATIVE_PERSONAL_BROWSER_MODES.get(kind)
    return mode is not None and any(grant.mode == mode for grant in grants)


@dataclass(frozen=True)
class BrowserAccessDecision:
    grants: tuple[BrowserGrant, ...]
    mode: BrowserAccessMode | None
    blocked_modes: dict[BrowserAccessMode, str] = field(default_factory=dict)


@dataclass
class ResolvedUserAccess:
    group_ids: list[int]
    account_links: list[EffectiveAccountLink]
    s3_user_sources: dict[int, tuple[EffectiveAccessSource, ...]]
    s3_user_browser_sources: dict[int, tuple[EffectiveAccessSource, ...]]
    s3_connection_sources: dict[int, tuple[EffectiveAccessSource, ...]]
    can_access_ceph_admin: bool
    can_access_storage_ops: bool
    can_create_manual_private_connections: bool
    allow_multisite_endpoint_switching: bool
    has_owned_private_connections: bool
    manager_tool_access: ManagerToolAccess
    browser_advanced_features_enabled: bool
    feature_sources: dict[str, tuple[EffectiveAccessSource, ...]] = field(default_factory=dict)
    account_browser_sources: dict[int, tuple[EffectiveAccessSource, ...]] = field(default_factory=dict)
    browser_access: dict[BrowserResource, BrowserAccessDecision] = field(default_factory=dict)

    @property
    def s3_user_ids(self) -> list[int]:
        return sorted(self.s3_user_sources)

    @property
    def manager_browser_s3_user_ids(self) -> list[int]:
        return sorted(self.s3_user_browser_sources)

    @property
    def s3_connection_ids(self) -> list[int]:
        return sorted(self.s3_connection_sources)

    def browser_mode(self, kind: BrowserResourceKind, resource_id: int) -> BrowserAccessMode | None:
        decision = self.browser_access.get((kind, resource_id))
        return decision.mode if decision else None

    def has_browser_portal_grant(self, account_id: int) -> bool:
        decision = self.browser_access.get(("account", account_id))
        return bool(decision and any(grant.mode == "portal" for grant in decision.grants))

    def portal_data_role(self, account_id: int) -> str | None:
        link = self.account_link_for(account_id)
        if link and link.portal_role:
            return link.portal_role
        if self.has_browser_portal_grant(account_id):
            return PORTAL_BROWSER_DATA_ROLE
        return None

    def account_link_for(self, account_id: int) -> EffectiveAccountLink | None:
        return next((link for link in self.account_links if link.account_id == account_id), None)

    def has_s3_user(self, s3_user_id: int) -> bool:
        return s3_user_id in self.s3_user_sources

    def can_browse_s3_user(self, s3_user_id: int) -> bool:
        return s3_user_id in self.s3_user_browser_sources

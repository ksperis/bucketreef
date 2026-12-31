# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from app.services.access_context_contracts import EffectiveAccountGroupRole, EffectiveAccountLink
from app.models.user import ManagerToolAccess
from app.services.effective_access_contracts import (
    BrowserAccessDecision,
    BrowserGrant,
    EffectiveAccessSource,
    ResolvedUserAccess,
)
from app.services.mappers.effective_access import effective_user_access_from_resolved


def test_resolved_user_access_checks_grant_membership_without_changing_grants() -> None:
    direct = (EffectiveAccessSource(kind="direct"),)
    resolved = ResolvedUserAccess(
        group_ids=[],
        account_links=[],
        s3_user_sources={8: direct, 7: direct, 6: direct},
        s3_user_browser_sources={7: direct, 6: direct},
        s3_connection_sources={12: direct, 11: direct},
        can_access_ceph_admin=False,
        can_access_storage_ops=False,
        can_create_manual_private_connections=False,
        allow_multisite_endpoint_switching=False,
        has_owned_private_connections=False,
        manager_tool_access=ManagerToolAccess(),
        browser_advanced_features_enabled=False,
    )

    assert resolved.s3_user_ids == [6, 7, 8]
    assert resolved.manager_browser_s3_user_ids == [6, 7]
    assert resolved.s3_connection_ids == [11, 12]
    assert resolved.has_s3_user(7) is True
    assert resolved.has_s3_user(9) is False
    assert resolved.can_browse_s3_user(7) is True
    assert resolved.can_browse_s3_user(8) is False


def test_effective_access_mapper_preserves_group_provenance_and_name_fallbacks() -> None:
    direct = (EffectiveAccessSource(kind="direct"),)
    inherited = (EffectiveAccessSource(kind="group", group_id=4, group_name="Operators"),)
    group_source = EffectiveAccountGroupRole(
        group_id=4,
        group_name="Operators",
        manager_role="account_administrator",
        determines_effective_manager_role=True,
        allow_manager_browser_data_access=True,
    )
    resolved = ResolvedUserAccess(
        group_ids=[4],
        account_links=[
            EffectiveAccountLink(
                account_id=42,
                manager_role="account_administrator",
                portal_role="portal_user",
                direct_portal_role="portal_user",
                direct_determines_effective_portal_role=True,
                group_sources=(group_source,),
            )
        ],
        s3_user_sources={8: inherited, 7: direct},
        s3_user_browser_sources={7: direct},
        s3_connection_sources={12: inherited, 11: direct},
        can_access_ceph_admin=True,
        can_access_storage_ops=True,
        can_create_manual_private_connections=False,
        allow_multisite_endpoint_switching=False,
        has_owned_private_connections=True,
        manager_tool_access=ManagerToolAccess(
            bucket_compare=True,
            bucket_migration=True,
        ),
        browser_advanced_features_enabled=True,
        feature_sources={
            "ceph_admin": (
                EffectiveAccessSource(kind="direct"),
                EffectiveAccessSource(kind="group", group_id=4, group_name="Operators"),
            ),
            "storage_ops": (
                EffectiveAccessSource(kind="group", group_id=4, group_name="Operators"),
            ),
            "private_connection_create": (EffectiveAccessSource(kind="direct"),),
            "multisite_endpoint_switching": (
                EffectiveAccessSource(kind="group", group_id=4, group_name="Operators"),
            ),
            "browser_advanced_features": (
                EffectiveAccessSource(kind="group", group_id=4, group_name="Operators"),
            ),
            "manager_bucket_compare": (EffectiveAccessSource(kind="direct"),),
            "manager_bucket_migration": (
                EffectiveAccessSource(kind="group", group_id=4, group_name="Operators"),
            ),
        },
    )

    mapped = effective_user_access_from_resolved(
        resolved,
        s3_user_names={7: "billing", 8: ""},
        shared_connection_names={11: "shared", 12: ""},
        account_names={42: "main-account"},
    )

    assert mapped.group_can_access_ceph_admin is True
    assert mapped.group_can_access_storage_ops is True
    assert mapped.group_can_create_manual_private_connections is False
    assert mapped.group_allow_multisite_endpoint_switching is True
    assert mapped.group_browser_advanced_features_enabled is True
    assert mapped.group_manager_tool_access == ManagerToolAccess(bucket_migration=True)
    assert mapped.account_links[0].model_dump() == {
        "manager_role": "account_administrator",
        "portal_role": "portal_user",
        "allow_manager_browser_data_access": True,
        "account_id": 42,
        "provenance": {
            "direct_manager_role": None,
            "direct_portal_role": "portal_user",
            "direct_determines_effective_manager_role": False,
            "direct_determines_effective_portal_role": True,
            "direct_allow_manager_browser_data_access": False,
            "groups": [
                {
                    "group_id": 4,
                    "group_name": "Operators",
                    "manager_role": "account_administrator",
                    "portal_role": None,
                    "determines_effective_manager_role": True,
                    "determines_effective_portal_role": False,
                    "allow_manager_browser_data_access": True,
                }
            ],
        },
    }
    assert [item.model_dump() for item in mapped.account_associations] == [
        {
            "account_id": 42,
            "name": "main-account",
            "manager_role": "account_administrator",
            "portal_role": "portal_user",
            "allow_manager_browser_data_access": True,
            "browser_mode": None,
        },
    ]
    assert [item.model_dump() for item in mapped.s3_user_associations] == [
        {
            "id": 7,
            "name": "billing",
            "manager_access": True,
            "allow_manager_browser_data_access": True,
            "browser_mode": None,
        },
        {
            "id": 8,
            "name": "S3 User #8",
            "manager_access": True,
            "allow_manager_browser_data_access": False,
            "browser_mode": None,
        },
    ]
    assert [item.model_dump() for item in mapped.s3_connection_associations] == [
        {"id": 11, "name": "shared", "manager_access": True, "browser_access": False},
        {"id": 12, "name": "Connection #12", "manager_access": True, "browser_access": False},
    ]


def test_effective_access_mapper_projects_browser_axis_without_manager_grants() -> None:
    direct = (EffectiveAccessSource(kind="direct"),)
    resolved = ResolvedUserAccess(
        group_ids=[],
        account_links=[],
        s3_user_sources={},
        s3_user_browser_sources={},
        s3_connection_sources={},
        can_access_ceph_admin=False,
        can_access_storage_ops=False,
        can_create_manual_private_connections=False,
        allow_multisite_endpoint_switching=False,
        has_owned_private_connections=False,
        manager_tool_access=ManagerToolAccess(),
        browser_advanced_features_enabled=False,
        browser_access={
            ("account", 42): BrowserAccessDecision(
                grants=(BrowserGrant("personal_iam", direct),),
                mode=None,
            ),
            ("s3_user", 8): BrowserAccessDecision(
                grants=(BrowserGrant("shared_key", direct),),
                mode=None,
            ),
            ("connection", 12): BrowserAccessDecision(
                grants=(BrowserGrant("connection", direct),),
                mode=None,
            ),
        },
    )

    mapped = effective_user_access_from_resolved(
        resolved,
        s3_user_names={8: "billing"},
        shared_connection_names={12: ""},
        account_names={42: "browser-account", 43: ""},
    )

    # The canonical projections merge both axes: Manager grants stay empty and
    # every entry carries its Browser mode with the resolved name.
    assert mapped.account_links == []
    assert [item.model_dump() for item in mapped.account_associations] == [
        {
            "account_id": 42,
            "name": "browser-account",
            "manager_role": None,
            "portal_role": None,
            "allow_manager_browser_data_access": False,
            "browser_mode": "personal_iam",
        },
    ]
    assert [item.model_dump() for item in mapped.s3_user_associations] == [
        {
            "id": 8,
            "name": "billing",
            "manager_access": False,
            "allow_manager_browser_data_access": False,
            "browser_mode": "shared_key",
        },
    ]
    assert [item.model_dump() for item in mapped.s3_connection_associations] == [
        {"id": 12, "name": "Connection #12", "manager_access": False, "browser_access": True},
    ]


def test_effective_access_mapper_browser_mode_uses_highest_persisted_priority() -> None:
    direct = (EffectiveAccessSource(kind="direct"),)
    group_source = EffectiveAccessSource(kind="group", group_id=4, group_name="Operators")
    resolved = ResolvedUserAccess(
        group_ids=[4],
        account_links=[],
        s3_user_sources={},
        s3_user_browser_sources={},
        s3_connection_sources={},
        can_access_ceph_admin=False,
        can_access_storage_ops=False,
        can_create_manual_private_connections=False,
        allow_multisite_endpoint_switching=False,
        has_owned_private_connections=False,
        manager_tool_access=ManagerToolAccess(),
        browser_advanced_features_enabled=False,
        browser_access={
            ("account", 42): BrowserAccessDecision(
                grants=(
                    BrowserGrant("portal", group_source),
                    BrowserGrant("account_root", direct),
                    BrowserGrant("personal_iam", direct),
                ),
                mode="account_root",
            ),
        },
    )

    mapped = effective_user_access_from_resolved(
        resolved,
        s3_user_names={},
        shared_connection_names={},
        account_names={42: "browser-account"},
    )

    # The projection summarizes every persisted grant and keeps the highest
    # priority mode even when workspace gates blocked the effective selection.
    assert [item.model_dump() for item in mapped.account_associations] == [
        {
            "account_id": 42,
            "name": "browser-account",
            "manager_role": None,
            "portal_role": None,
            "allow_manager_browser_data_access": False,
            "browser_mode": "account_root",
        },
    ]


def test_effective_access_mapper_merges_membership_and_browser_axes_per_account() -> None:
    direct = (EffectiveAccessSource(kind="direct"),)
    resolved = ResolvedUserAccess(
        group_ids=[],
        account_links=[
            EffectiveAccountLink(
                account_id=42,
                manager_role="account_administrator",
                portal_role="portal_user",
                direct_manager_role="account_administrator",
                direct_allow_manager_browser_data_access=True,
            )
        ],
        s3_user_sources={},
        s3_user_browser_sources={},
        s3_connection_sources={},
        can_access_ceph_admin=False,
        can_access_storage_ops=False,
        can_create_manual_private_connections=False,
        allow_multisite_endpoint_switching=False,
        has_owned_private_connections=False,
        manager_tool_access=ManagerToolAccess(),
        browser_advanced_features_enabled=False,
        browser_access={
            ("account", 42): BrowserAccessDecision(
                grants=(BrowserGrant("personal_iam", direct),),
                mode=None,
            ),
            ("account", 43): BrowserAccessDecision(
                grants=(BrowserGrant("portal", direct),),
                mode=None,
            ),
        },
    )

    mapped = effective_user_access_from_resolved(
        resolved,
        s3_user_names={},
        shared_connection_names={},
        account_names={42: "main-account", 43: "browser-only-account"},
    )

    # One entry per account ID: the membership axes merge with the persisted
    # Browser mode, and a Browser-only account keeps null membership axes.
    # Entries stay sorted by account ID for a stable listing.
    assert [item.model_dump() for item in mapped.account_associations] == [
        {
            "account_id": 42,
            "name": "main-account",
            "manager_role": "account_administrator",
            "portal_role": "portal_user",
            "allow_manager_browser_data_access": True,
            "browser_mode": "personal_iam",
        },
        {
            "account_id": 43,
            "name": "browser-only-account",
            "manager_role": None,
            "portal_role": None,
            "allow_manager_browser_data_access": False,
            "browser_mode": "portal",
        },
    ]

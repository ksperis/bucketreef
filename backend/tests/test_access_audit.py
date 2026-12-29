# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

import json

import pytest
from sqlalchemy import event

from app.db import (
    S3Connection,
    S3User,
    UiGroup,
    UiGroupS3Account,
    UiGroupS3Connection,
    UiGroupS3User,
    User,
    AppSetting,
    UserS3Account,
    UserS3Connection,
    UserS3User,
    UserUiGroup,
)
from app.core.domain_enums import ManagerAccountRole, UserRole
from app.models.access_audit import (
    AccessAuditFilters,
    AccessAuditGrantSource,
    AccessAuditPrincipal,
    AccessAuditRight,
    AccessAuditRow,
    AccessAuditTarget,
)
from app.models.app_settings import AppSettings
from app.models.feature_policy import FeaturePolicy
from app.services.access_audit_service import AccessAuditService
from app.services.effective_access_service import EffectiveAccessService
from tests.s3_account_factory import make_s3_account
from tests.s3_connection_factory import custom_endpoint_fields


def test_access_audit_models_require_complete_canonical_payloads() -> None:
    assert set(AccessAuditGrantSource.model_json_schema()["required"]) == {
        "kind",
        "group_id",
        "group_name",
    }
    assert set(AccessAuditRight.model_json_schema()["required"]) == {"code", "sources"}
    assert set(AccessAuditPrincipal.model_json_schema()["required"]) == {
        "id",
        "email",
        "full_name",
        "role",
        "is_active",
    }
    assert set(AccessAuditTarget.model_json_schema()["required"]) == {"id", "name", "identifier"}
    assert set(AccessAuditRow.model_json_schema()["required"]) == {
        "key",
        "principal",
        "scope",
        "target",
        "rights",
    }


def _seed_access_graph(db_session):
    settings = AppSettings()
    settings.manager.feature_policies.bucket_migration = "targeted"
    app_settings = db_session.get(AppSetting, "default")
    assert app_settings is not None
    app_settings.payload = settings.model_dump(mode="json")

    user = User(
        email="alice@example.test",
        full_name="Alice Example",
        hashed_password="x",
        is_active=False,
        role=UserRole.UI_USER.value,
        can_access_storage_ops=True,
        can_access_manager_bucket_compare=True,
    )
    group = UiGroup(
        name="Storage Operators",
        can_access_ceph_admin=True,
        can_access_storage_ops=True,
        can_access_manager_bucket_migration=True,
        browser_advanced_features_enabled=True,
    )
    db_session.add_all([user, group])
    db_session.flush()
    db_session.add(UserUiGroup(user_id=user.id, group_id=group.id))

    account = make_s3_account(db_session, name="Research")
    db_session.add(account)
    db_session.flush()
    rgw_user = S3User(
        name="research-user",
        rgw_user_uid="research-user",
        rgw_access_key="rgw-ak",
        rgw_secret_key="rgw-sk",
        storage_endpoint_id=account.storage_endpoint_id,
    )
    shared = S3Connection(
        created_by_user_id=user.id,
        name="shared-main",
        is_shared=True,
        access_manager=True,
        access_key_id="shared-ak",
        secret_access_key="shared-sk",
        **custom_endpoint_fields("https://s3.example.test"),
    )
    private = S3Connection(
        created_by_user_id=user.id,
        name="private-main",
        is_shared=False,
        access_manager=True,
        access_key_id="private-ak",
        secret_access_key="private-sk",
        **custom_endpoint_fields("https://private.example.test"),
    )
    db_session.add_all([rgw_user, shared, private])
    db_session.flush()

    db_session.add_all([
        UserS3Account(
            user_id=user.id,
            account_id=account.id,
            manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
            portal_role="portal_user",
            allow_manager_browser_data_access=True,
        ),
        UiGroupS3Account(
            group_id=group.id,
            account_id=account.id,
            manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
            portal_role="portal_manager",
            allow_manager_browser_data_access=True,
        ),
        UserS3User(user_id=user.id, s3_user_id=rgw_user.id, allow_manager_browser_data_access=True),
        UiGroupS3User(group_id=group.id, s3_user_id=rgw_user.id, allow_manager_browser_data_access=True),
        UserS3Connection(user_id=user.id, s3_connection_id=shared.id),
        UiGroupS3Connection(group_id=group.id, s3_connection_id=shared.id),
        # Private connection identifiers must never enter the Admin audit inventory.
        UiGroupS3Connection(group_id=group.id, s3_connection_id=private.id),
    ])
    db_session.commit()
    return user, group, account, rgw_user, shared, private


def _row(rows, scope):
    return next(row for row in rows if row.scope == scope)


def _right(row, code):
    return next(right for right in row.rights if right.code == code)


def _filter_row() -> AccessAuditRow:
    return AccessAuditRow(
        key="row-1",
        principal=AccessAuditPrincipal(
            id=7,
            email="alice@example.test",
            full_name="Alice Example",
            role="ui_user",
            is_active=True,
        ),
        scope="rgw_account",
        target=AccessAuditTarget(id=11, name="Research", identifier="RGW-RESEARCH"),
        rights=[
            AccessAuditRight(
                code="portal_manager",
                sources=[
                    AccessAuditGrantSource(kind="direct", group_id=None, group_name=None),
                    AccessAuditGrantSource(kind="group", group_id=23, group_name="Storage Operators"),
                ],
            )
        ],
    )


@pytest.mark.parametrize(
    ("filters", "matched"),
    [
        (AccessAuditFilters(scope="rgw_account"), True),
        (AccessAuditFilters(scope="rgw_user"), False),
        (AccessAuditFilters(user_id=7), True),
        (AccessAuditFilters(user_id=8), False),
        (AccessAuditFilters(group_id=23), True),
        (AccessAuditFilters(group_id=24), False),
        (AccessAuditFilters(target_id=11), True),
        (AccessAuditFilters(target_id=12), False),
        (AccessAuditFilters(right="portal_manager"), True),
        (AccessAuditFilters(right="storage_ops"), False),
        (AccessAuditFilters(source="group"), True),
        (AccessAuditFilters(source="platform"), False),
        (AccessAuditFilters(search="storage operators"), True),
        (AccessAuditFilters(search="rgw-research"), True),
        (AccessAuditFilters(search="missing"), False),
    ],
)
def test_access_audit_filter_matching_isolated_dimensions(filters, matched):
    assert AccessAuditService._matches_filters(_filter_row(), filters) is matched


def test_access_audit_aggregates_direct_and_group_rights_with_provenance(db_session):
    user, group, account, rgw_user, shared, private = _seed_access_graph(db_session)

    rows = AccessAuditService(db_session).list_rows(AccessAuditFilters(user_id=user.id))

    assert {row.scope for row in rows} == {"platform", "rgw_account", "rgw_user", "s3_connection"}
    assert all(row.principal.is_active is False for row in rows)

    platform = _row(rows, "platform")
    platform_codes = {right.code for right in platform.rights}
    assert "ceph_admin" not in platform_codes  # UI User role masks the inherited flag.
    assert {"storage_ops", "manager_bucket_compare", "manager_bucket_migration", "browser_advanced_features"} <= platform_codes
    storage_sources = _right(platform, "storage_ops").sources
    assert [(source.kind, source.group_name) for source in storage_sources] == [
        ("direct", None),
        ("group", group.name),
    ]

    account_row = _row(rows, "rgw_account")
    assert account_row.target.id == account.id
    assert account_row.target.identifier == account.rgw_account_id
    assert [source.kind for source in _right(account_row, "account_administrator").sources] == ["direct", "group"]
    assert [(source.kind, source.group_name) for source in _right(account_row, "portal_manager").sources] == [
        ("group", group.name)
    ]
    assert [(source.kind, source.group_name) for source in _right(account_row, "manager_browser_data_access").sources] == [
        ("direct", None),
        ("group", group.name)
    ]

    rgw_row = _row(rows, "rgw_user")
    assert rgw_row.target.id == rgw_user.id
    assert [source.kind for source in _right(rgw_row, "rgw_user_access").sources] == ["direct", "group"]
    assert [(source.kind, source.group_name) for source in _right(rgw_row, "manager_browser_data_access").sources] == [
        ("direct", None),
        ("group", group.name)
    ]

    connection_row = _row(rows, "s3_connection")
    assert connection_row.target.id == shared.id
    assert [source.kind for source in _right(connection_row, "shared_connection_access").sources] == ["direct", "group"]
    assert all(row.target.id != private.id for row in rows)


def test_bulk_effective_access_resolution_keeps_per_user_grant_sources(db_session):
    user, group, account, rgw_user, shared, _ = _seed_access_graph(db_session)
    second_user = User(
        email="bob@example.test",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_USER.value,
    )
    db_session.add(second_user)
    db_session.flush()
    db_session.add(UserUiGroup(user_id=second_user.id, group_id=group.id))

    app_setting = db_session.get(AppSetting, "default")
    assert app_setting is not None
    settings = AppSettings.model_validate(app_setting.payload)
    settings.manager.feature_policies.manager_browser_data_access = FeaturePolicy.DEFAULT_ON
    app_setting.payload = settings.model_dump(mode="json")
    db_session.add(app_setting)
    db_session.commit()

    manager_resource_queries = []

    def capture_manager_resource_queries(conn, cursor, statement, parameters, context, executemany):
        sql = statement.lower()
        if "manager_access is" in sql and (
            "user_s3_users" in sql or "user_s3_connections" in sql
            or "ui_group_s3_users" in sql or "ui_group_s3_connections" in sql
        ):
            manager_resource_queries.append(sql)

    event.listen(db_session.bind, "before_cursor_execute", capture_manager_resource_queries)
    try:
        resolved = EffectiveAccessService(db_session).resolve_users([user, second_user])
    finally:
        event.remove(db_session.bind, "before_cursor_execute", capture_manager_resource_queries)

    assert len(manager_resource_queries) == 2
    assert all(table in manager_resource_queries[0] for table in ("user_s3_users", "user_s3_connections"))
    assert all(table in manager_resource_queries[1] for table in ("ui_group_s3_users", "ui_group_s3_connections"))

    assert [source.kind for source in resolved[user.id].account_browser_sources[account.id]] == [
        "direct",
        "group",
        "platform",
    ]
    assert [source.kind for source in resolved[second_user.id].account_browser_sources[account.id]] == [
        "group",
        "platform",
    ]
    assert [source.kind for source in resolved[user.id].s3_user_browser_sources[rgw_user.id]] == [
        "direct",
        "group",
        "platform",
    ]
    assert [source.kind for source in resolved[second_user.id].s3_user_browser_sources[rgw_user.id]] == [
        "group",
        "platform",
    ]
    assert resolved[user.id].s3_connection_ids == [shared.id]
    assert resolved[second_user.id].s3_connection_ids == [shared.id]


def test_manager_resource_ids_follow_grant_sources_without_including_browser_only_links(db_session):
    user, group, _, rgw_user, shared, private = _seed_access_graph(db_session)
    user.is_active = True
    app_setting = db_session.get(AppSetting, "default")
    settings = AppSettings.model_validate(app_setting.payload)
    settings.general.managed_rgw_users_enabled = True
    settings.general.shared_s3_connections_enabled = True
    settings.general.browser_enabled = True
    settings.general.browser_root_enabled = True
    app_setting.payload = settings.model_dump(mode="json")
    direct_rgw = db_session.query(UserS3User).filter_by(user_id=user.id, s3_user_id=rgw_user.id).one()
    group_rgw = db_session.query(UiGroupS3User).filter_by(group_id=group.id, s3_user_id=rgw_user.id).one()
    direct_conn = db_session.query(UserS3Connection).filter_by(user_id=user.id, s3_connection_id=shared.id).one()
    group_conn = db_session.query(UiGroupS3Connection).filter_by(group_id=group.id, s3_connection_id=shared.id).one()
    other = User(email="unlinked@example.test", hashed_password="x", is_active=True, role=UserRole.UI_USER.value)
    db_session.add(other)
    db_session.commit()
    service = EffectiveAccessService(db_session)

    def assert_manager_sources(expected):
        results = service.resolve_users([user, other])
        resolved = results[user.id]
        assert resolved.s3_user_ids == ([rgw_user.id] if expected else [])
        assert resolved.s3_connection_ids == ([shared.id] if expected else [])
        assert [source.kind for source in resolved.s3_user_sources.get(rgw_user.id, ())] == expected
        assert [source.kind for source in resolved.s3_connection_sources.get(shared.id, ())] == expected
        assert private.id not in resolved.s3_connection_sources
        assert results[other.id].s3_user_ids == results[other.id].s3_connection_ids == []
        assert results[other.id].s3_user_sources == results[other.id].s3_connection_sources == {}
        return resolved

    assert_manager_sources(["direct", "group"])
    direct_rgw.manager_access = False
    direct_rgw.allow_manager_browser_data_access = False
    direct_rgw.browser_mode = "personal_key"
    direct_conn.manager_access = False
    direct_conn.browser_access = True
    db_session.commit()
    assert_manager_sources(["group"])

    group_rgw.manager_access = False
    group_rgw.allow_manager_browser_data_access = False
    group_rgw.browser_mode = "personal_key"
    group_conn.manager_access = False
    group_conn.browser_access = True
    db_session.commit()
    resolved = assert_manager_sources([])
    assert resolved.manager_browser_s3_user_ids == []
    assert resolved.browser_mode("s3_user", rgw_user.id) == "personal_key"
    assert resolved.browser_mode("connection", shared.id) == "connection"
    assert [grant.source.kind for grant in resolved.browser_access[("s3_user", rgw_user.id)].grants] == ["direct", "group"]
    assert [grant.source.kind for grant in resolved.browser_access[("connection", shared.id)].grants] == ["direct", "group"]


def test_access_audit_reflects_manager_browser_global_policy(db_session):
    user, _, account, rgw_user, _, _ = _seed_access_graph(db_session)
    app_settings = db_session.get(AppSetting, "default")
    assert app_settings is not None
    settings = AppSettings.model_validate(app_settings.payload)

    settings.manager.feature_policies.manager_browser_data_access = FeaturePolicy.DEFAULT_ON
    app_settings.payload = settings.model_dump(mode="json")
    db_session.add(app_settings)
    db_session.commit()

    rows = AccessAuditService(db_session).list_rows(AccessAuditFilters(user_id=user.id))
    resolved = EffectiveAccessService(db_session).resolve_user(user)
    assert [
        source.kind
        for source in resolved.account_browser_sources[int(account.id)]
    ] == ["direct", "group", "platform"]
    account_row = next(row for row in rows if row.scope == "rgw_account" and row.target.id == account.id)
    rgw_row = next(row for row in rows if row.scope == "rgw_user" and row.target.id == rgw_user.id)
    assert [source.kind for source in _right(account_row, "manager_browser_data_access").sources] == [
        "direct",
        "group",
        "platform",
    ]
    assert [source.kind for source in _right(rgw_row, "manager_browser_data_access").sources] == [
        "direct",
        "group",
        "platform",
    ]

    settings.manager.feature_policies.manager_browser_data_access = FeaturePolicy.DISABLED
    app_settings.payload = settings.model_dump(mode="json")
    db_session.add(app_settings)
    db_session.commit()

    rows = AccessAuditService(db_session).list_rows(AccessAuditFilters(user_id=user.id))
    resolved = EffectiveAccessService(db_session).resolve_user(user)
    assert [
        source.kind
        for source in resolved.account_browser_sources[int(account.id)]
    ] == ["direct", "group"]
    account_row = next(row for row in rows if row.scope == "rgw_account" and row.target.id == account.id)
    rgw_row = next(row for row in rows if row.scope == "rgw_user" and row.target.id == rgw_user.id)
    assert [source.kind for source in _right(account_row, "manager_browser_data_access").sources] == [
        "direct",
        "group",
    ]
    assert [source.kind for source in _right(rgw_row, "manager_browser_data_access").sources] == [
        "direct",
        "group",
    ]

    settings.manager.feature_policies.manager_browser_data_access = FeaturePolicy.TARGETED
    app_settings.payload = settings.model_dump(mode="json")
    account.feature_overrides = {
        **(account.feature_overrides or {}),
        "manager_browser_data_access": True,
    }
    rgw_user.feature_overrides = {
        **(rgw_user.feature_overrides or {}),
        "manager_browser_data_access": True,
    }
    db_session.add_all([app_settings, account, rgw_user])
    db_session.commit()

    rows = AccessAuditService(db_session).list_rows(AccessAuditFilters(user_id=user.id))
    resolved = EffectiveAccessService(db_session).resolve_user(user)
    assert [
        source.kind
        for source in resolved.account_browser_sources[int(account.id)]
    ] == ["direct", "group", "resource"]
    account_row = next(row for row in rows if row.scope == "rgw_account" and row.target.id == account.id)
    rgw_row = next(row for row in rows if row.scope == "rgw_user" and row.target.id == rgw_user.id)
    assert [source.kind for source in _right(account_row, "manager_browser_data_access").sources] == [
        "direct",
        "group",
        "resource",
    ]
    assert [source.kind for source in _right(rgw_row, "manager_browser_data_access").sources] == [
        "direct",
        "group",
        "resource",
    ]


def test_access_audit_filters_and_csv_share_the_same_inventory(db_session):
    user, group, account, _, _, _ = _seed_access_graph(db_session)
    service = AccessAuditService(db_session)
    filters = AccessAuditFilters(
        user_id=user.id,
        scope="rgw_account",
        target_id=account.id,
        right="portal_manager",
        source="group",
    )

    rows = service.list_rows(filters)
    assert len(rows) == 1
    assert rows[0].target.id == account.id
    assert any(right.code == "portal_manager" for right in rows[0].rights)

    filename, payload = service.export_csv(filters)
    assert filename == "access-audit.csv"
    assert "alice@example.test" in payload
    assert "portal manager" in payload.lower()
    assert group.name in payload
    assert "false" in payload


def test_access_audit_filters_by_exact_group_provenance(db_session):
    user, group, _, _, _, _ = _seed_access_graph(db_session)
    rows = AccessAuditService(db_session).list_rows(AccessAuditFilters(group_id=group.id))

    assert {row.scope for row in rows} == {"platform", "rgw_account", "rgw_user", "s3_connection"}
    assert {row.principal.id for row in rows} == {user.id}
    assert all(
        any(
            source.kind == "group" and source.group_id == group.id
            for right in row.rights
            for source in right.sources
        )
        for row in rows
    )


def test_access_audit_route_supports_resource_filters_and_export(client, db_session):
    user, group, _, rgw_user, _, _ = _seed_access_graph(db_session)

    response = client.get(
        "/api/admin/access-audit",
        params={"scope": "rgw_user", "target_id": rgw_user.id, "page_size": 10},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["principal"]["id"] == user.id
    assert body["items"][0]["target"]["id"] == rgw_user.id

    group_response = client.get(
        "/api/admin/access-audit",
        params={"group_id": group.id, "page_size": 10},
    )
    assert group_response.status_code == 200
    group_body = group_response.json()
    assert group_body["total"] == 4
    assert all(item["principal"]["id"] == user.id for item in group_body["items"])

    exported = client.get(
        "/api/admin/access-audit/export.csv",
        params={"group_id": group.id},
    )
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("text/csv")
    assert "attachment" in exported.headers["content-disposition"]
    assert group.name in exported.text


@pytest.mark.parametrize(
    ("path", "params"),
    [
        ("/api/admin/access-audit", {"page_size": 201}),
        ("/api/admin/access-audit", {"user_id": 0}),
        ("/api/admin/access-audit/export.csv", {"group_id": 0}),
    ],
)
def test_access_audit_routes_reject_out_of_range_query_values(client, path, params):
    response = client.get(path, params=params)

    assert response.status_code == 422

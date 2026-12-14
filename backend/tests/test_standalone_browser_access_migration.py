# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Verify the settings and credential provenance conversion with database fixtures."""

import importlib.util
import os
from pathlib import Path
from uuid import uuid4

from alembic.migration import MigrationContext
from alembic.operations import Operations
import pytest
import sqlalchemy as sa


def _migration(revision="0276_standalone_browser_access"):
    path = Path(__file__).parents[1] / "alembic" / "versions" / f"{revision}.py"
    spec = importlib.util.spec_from_file_location(revision, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(params=["sqlite", "postgresql"])
def previous_database(tmp_path, request):
    schema = None
    if request.param == "postgresql":
        url = os.getenv("BUCKETREEF_TEST_POSTGRES_URL")
        if not url:
            pytest.skip("BUCKETREEF_TEST_POSTGRES_URL is not set for an isolated PostgreSQL database")
        schema = "browser_access_test_" + uuid4().hex
    else:
        url = f"sqlite:///{tmp_path / 'previous.db'}"
    engine = sa.create_engine(url)
    if schema:
        @sa.event.listens_for(engine, "begin")
        def use_isolated_schema(connection):
            connection.exec_driver_sql(f"CREATE SCHEMA IF NOT EXISTS {schema}")
            connection.exec_driver_sql(f"SET LOCAL search_path TO {schema}")
    try:
        yield engine
    finally:
        if schema:
            with engine.begin() as connection:
                connection.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
        engine.dispose()


def test_personal_key_migration_preserves_existing_keys(previous_database, monkeypatch):
    revision = _migration("0282_personal_key_state")
    meta = sa.MetaData()
    managed = sa.Table(
        "managed_private_accesses", meta,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("access_key_id", sa.String),
    )
    with previous_database.begin() as bind:
        meta.create_all(bind)
        bind.execute(managed.insert().values(id=1, access_key_id="EXISTING"))
        monkeypatch.setattr(revision, "op", Operations(MigrationContext.configure(bind)))
        revision.upgrade()
        assert bind.execute(sa.text("SELECT access_key_id, key_state FROM managed_private_accesses")).one() == (
            "EXISTING", None,
        )
        revision.downgrade()
        assert bind.execute(sa.select(managed)).one() == (1, "EXISTING")
        assert "key_state" not in {col["name"] for col in sa.inspect(bind).get_columns(managed.name)}


@pytest.mark.parametrize(
    ("policy", "expected"),
    [("disabled", set()), ("targeted", {1}), ("default_on", {1, 3})],
)
def test_offline_browser_migration_converts_effective_settings_and_native_self_service(previous_database, monkeypatch, policy, expected):
    revision = _migration()
    meta = sa.MetaData()

    def table(name, *columns):
        return sa.Table(name, meta, *columns)

    col = sa.Column
    accounts = table("s3_accounts", col("id", sa.Integer, primary_key=True), col("portal_settings_override", sa.JSON))
    settings = table("app_settings", col("key", sa.String, primary_key=True), col("payload", sa.JSON))
    favorites = table("browser_favorites", col("user_id", sa.Integer), col("context", sa.String))
    requests = table("portal_admin_requests", col("id", sa.Integer, primary_key=True), col("request_type", sa.String),
                     col("status", sa.String), col("payload", sa.JSON), col("error_message", sa.String), col("updated_at", sa.DateTime))
    managed = table("managed_private_accesses", col("id", sa.Integer, primary_key=True),
                    col("owner_user_id", sa.Integer), col("source_context_id", sa.Integer),
                    col("source_context_type", sa.String), col("s3_connection_id", sa.Integer), col("state", sa.String))
    connections = table("s3_connections", col("id", sa.Integer, primary_key=True), col("created_by_user_id", sa.Integer),
                        col("is_shared", sa.Boolean), col("access_browser", sa.Boolean), col("is_active", sa.Boolean),
                        col("remediation_required", sa.Boolean), col("expires_at", sa.DateTime))
    table("key_rotation_intents", col("id", sa.Integer, primary_key=True), col("key_type", sa.String),
          sa.CheckConstraint("key_type IN ('account')", name="ck_key_rotation_intent_type"))
    account_links = [
        table(name, col("id", sa.Integer, primary_key=True), col("account_id", sa.Integer), col("manager_role", sa.String),
              col("portal_role", sa.String),
              sa.CheckConstraint("manager_role IS NOT NULL OR portal_role IS NOT NULL", name=f"ck_{name}_has_role"))
        for name in revision.ACCOUNT_LINKS
    ]
    for name in revision.USER_LINKS:
        table(name, col("id", sa.Integer, primary_key=True), col("allow_manager_browser_data_access", sa.Boolean))
    for name in revision.CONNECTION_LINKS:
        table(name, col("id", sa.Integer, primary_key=True))
    with previous_database.begin() as bind:
        meta.create_all(bind)
        bind.execute(settings.insert(), {"key": "default", "payload": {
            "general": {"browser_root_enabled": False, "portal_enabled": False},
            "portal": {"feature_policies": {"browser_access": policy, "cost_estimation": "targeted"}},
        }})
        bind.execute(accounts.insert(), [
            {"id": 1, "portal_settings_override": {"browser_access_enabled": True, "cost_estimation_enabled": True}},
            {"id": 2, "portal_settings_override": {"browser_access_enabled": False}},
            {"id": 3, "portal_settings_override": None},
        ])
        for links in account_links:
            bind.execute(links.insert(), [
                {"account_id": i, "manager_role": None, "portal_role": "portal_user"} for i in (1, 2, 3)
            ])
            bind.execute(links.insert(), {"account_id": 1, "manager_role": "account_administrator", "portal_role": None})
        bind.execute(requests.insert(), {"id": 1, "request_type": "portal_setting_change", "status": "pending",
                                         "payload": {"setting": "browser_access_enabled", "mode": "inherit"}})
        for access_id, kind, browser, active, status in (
            (10, "account", True, True, "active"),
            (11, "s3_user", False, True, "active"),
            (12, "account", True, False, "active"),
            (13, "s3_user", True, True, "cleanup_pending"),
            (14, "connection", True, True, "active"),
        ):
            bind.execute(connections.insert(), {"id": access_id, "created_by_user_id": 3, "is_shared": False,
                                               "access_browser": browser, "is_active": active, "remediation_required": False})
            bind.execute(managed.insert(), {"id": access_id, "s3_connection_id": access_id, "owner_user_id": 3,
                                           "source_context_id": access_id + 20, "source_context_type": kind, "state": status})
        bind.execute(favorites.insert(), [{"user_id": 3, "context": "conn-10"}, {"user_id": 4, "context": "conn-10"}])
        monkeypatch.setattr(revision, "op", Operations(MigrationContext.configure(bind)))
        revision.upgrade()

        payload = bind.scalar(sa.select(settings.c.payload))
        assert payload["general"] == {
            "browser_root_enabled": False, "portal_enabled": False, "allow_shared_identity_access": False,
        }
        assert payload["portal"]["feature_policies"] == {"cost_estimation": "targeted"}
        assert bind.scalar(sa.select(accounts.c.portal_settings_override).where(accounts.c.id == 1)) == {"cost_estimation_enabled": True}
        assert bind.scalar(sa.select(requests.c.status)) == "failed"
        for name in revision.ACCOUNT_LINKS:
            updated = sa.Table(name, sa.MetaData(), autoload_with=bind)
            assert set(bind.scalars(sa.select(updated.c.account_id).where(updated.c.browser_mode == "portal"))) == expected
            assert bind.scalar(sa.select(updated.c.browser_mode).where(updated.c.manager_role.is_not(None))) is None
        migrated = sa.Table(managed.name, sa.MetaData(), autoload_with=bind)
        assert set(bind.scalars(sa.select(migrated.c.id).where(migrated.c.browser_self_service.is_(True)))) == {10}
        assert list(bind.scalars(sa.select(favorites.c.context).order_by(favorites.c.user_id))) == ["conn-10", "conn-10"]
        rotation = sa.Table("key_rotation_intents", sa.MetaData(), autoload_with=bind)
        bind.execute(rotation.insert(), {"key_type": "managed_private_access"})


def test_manager_browser_grant_requires_manager_role(previous_database, monkeypatch):
    revision = _migration("0277_account_browser_role_check")
    metadata = sa.MetaData()
    links = [
        sa.Table(
            name,
            metadata,
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("manager_role", sa.String),
            sa.Column("portal_role", sa.String),
            sa.Column("browser_mode", sa.String),
            sa.Column("allow_manager_browser_data_access", sa.Boolean, nullable=False),
            sa.CheckConstraint(
                "allow_manager_browser_data_access IS FALSE OR manager_role = 'account_administrator'",
                name=f"ck_{name}_manager_browser_role",
            ),
            sa.CheckConstraint(
                "manager_role IS NOT NULL OR portal_role IS NOT NULL OR browser_mode IS NOT NULL",
                name=f"ck_{name}_has_role",
            ),
        )
        for name in ("user_s3_accounts", "ui_group_s3_accounts")
    ]
    records = [
        dict(id=1, manager_role=None, portal_role="portal_user", browser_mode=None,
             allow_manager_browser_data_access=True),
        dict(id=2, manager_role=None, portal_role=None, browser_mode="personal_iam",
             allow_manager_browser_data_access=True),
        dict(id=3, manager_role="account_administrator", portal_role="portal_user", browser_mode="portal",
             allow_manager_browser_data_access=True),
        dict(id=4, manager_role="account_administrator", portal_role=None, browser_mode=None,
             allow_manager_browser_data_access=False),
    ]
    with previous_database.begin() as bind:
        metadata.create_all(bind)
        for table in links:
            bind.execute(table.insert(), records)

        monkeypatch.setattr(revision, "op", Operations(MigrationContext.configure(bind)))
        revision.upgrade()

        expected = [dict(record) for record in records]
        for record in expected[:2]:
            record["allow_manager_browser_data_access"] = False
        for table in links:
            assert list(bind.execute(sa.select(table).order_by(table.c.id)).mappings()) == expected
            with pytest.raises(sa.exc.IntegrityError), bind.begin_nested():
                bind.execute(table.update().where(table.c.id == 1).values(allow_manager_browser_data_access=True))
            with pytest.raises(sa.exc.IntegrityError), bind.begin_nested():
                bind.execute(table.update().where(table.c.id == 3).values(manager_role=None))
            with pytest.raises(sa.exc.IntegrityError), bind.begin_nested():
                bind.execute(table.insert(), dict(records[1], id=5))


def test_direct_user_grants_require_eligible_roles(previous_database, monkeypatch):
    from app.db import User

    revision = _migration("0278_user_access_role_checks")
    manager_columns = (
        "can_access_storage_ops",
        "can_create_manual_private_connections",
        "can_provision_managed_private_connections",
        "allow_multisite_endpoint_switching",
        "can_access_manager_bucket_compare",
        "can_access_manager_bucket_integrity_check",
        "can_access_manager_bucket_migration",
        "can_access_manager_feature_rules",
        "can_access_manager_bucket_purge",
    )
    direct_columns = ("can_access_ceph_admin", *manager_columns)
    browser_column = "browser_advanced_features_enabled"
    roles = ("ui_none", "ui_user", "ui_admin", "ui_superadmin")
    metadata = sa.MetaData()
    users = sa.Table(
        "users", metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("role", sa.String, nullable=False),
        *(sa.Column(column, sa.Boolean, nullable=False) for column in (*direct_columns, browser_column)),
    )
    with previous_database.begin() as bind:
        metadata.create_all(bind)
        bind.execute(users.insert(), [
            dict(id=index, role=role, **dict.fromkeys((*direct_columns, browser_column), True))
            for index, role in enumerate(roles, start=1)
        ])
        monkeypatch.setattr(revision, "op", Operations(MigrationContext.configure(bind)))
        revision.upgrade()

        expected = [
            dict(id=index, role=role, can_access_ceph_admin=role in ("ui_admin", "ui_superadmin"),
                 **dict.fromkeys(manager_columns, role != "ui_none"), **{browser_column: True})
            for index, role in enumerate(roles, start=1)
        ]
        assert list(bind.execute(sa.select(users).order_by(users.c.id)).mappings()) == expected
        names = {"ck_users_ceph_admin_role", "ck_users_manager_access_role"}
        assert {check["name"] for check in sa.inspect(bind).get_check_constraints("users")} == names
        assert names <= {constraint.name for constraint in User.__table__.constraints}

        for column in direct_columns:
            with pytest.raises(sa.exc.IntegrityError), bind.begin_nested():
                bind.execute(users.update().where(users.c.id == 1).values({column: True}))
        with pytest.raises(sa.exc.IntegrityError), bind.begin_nested():
            bind.execute(users.update().where(users.c.id == 2).values(can_access_ceph_admin=True))
        with pytest.raises(sa.exc.IntegrityError), bind.begin_nested():
            bind.execute(users.update().where(users.c.id == 2).values(role="ui_none"))
        with pytest.raises(sa.exc.IntegrityError), bind.begin_nested():
            bind.execute(users.update().where(users.c.id == 3).values(role="ui_user"))

        revision.downgrade()
        assert not sa.inspect(bind).get_check_constraints("users")
        assert list(bind.execute(sa.select(users).order_by(users.c.id)).mappings()) == expected


def test_remove_manager_private_provisioning_preserves_credentials_and_grants(previous_database, monkeypatch):
    revision = _migration("0286_remove_manager_private_provisioning")
    meta = sa.MetaData()
    col = sa.Column
    permission = revision._PERMISSION
    override = revision._OVERRIDE
    policy = revision._POLICY
    manager_columns = (*revision._MANAGER_COLUMNS, permission)
    users = sa.Table(
        "users", meta, col("id", sa.Integer, primary_key=True),
        col("role", sa.String, nullable=False),
        *(col(name, sa.Boolean, nullable=False, server_default=sa.false()) for name in manager_columns),
        sa.CheckConstraint(revision._manager_check(manager_columns), name="ck_users_manager_access_role"),
    )
    groups = sa.Table("ui_groups", meta, col("id", sa.Integer, primary_key=True), col("system_key", sa.String),
                      col(permission, sa.Boolean, nullable=False))
    memberships = sa.Table("user_ui_groups", meta, col("user_id", sa.Integer), col("group_id", sa.Integer))
    s3_users = sa.Table("s3_users", meta, col("id", sa.Integer, primary_key=True),
                        col(override, sa.Boolean))
    connections = sa.Table(
        "s3_connections", meta, col("id", sa.Integer, primary_key=True),
        col("created_by_user_id", sa.Integer, sa.ForeignKey("users.id")),
        col("access_browser", sa.Boolean), col("access_manager", sa.Boolean),
        col("access_key_id", sa.String), col("secret_access_key", sa.String),
        col("server_managed", sa.Boolean), col("is_shared", sa.Boolean),
        col("is_active", sa.Boolean), col("remediation_required", sa.Boolean),
    )
    managed = sa.Table(
        "managed_private_accesses", meta, col("id", sa.Integer, primary_key=True),
        col("owner_user_id", sa.Integer, sa.ForeignKey("users.id")),
        col("source_context_type", sa.String), col("source_context_id", sa.Integer),
        col("s3_connection_id", sa.Integer, sa.ForeignKey("s3_connections.id")),
        col("browser_self_service", sa.Boolean, nullable=False),
        col("access_key_id", sa.String), col("iam_inline_policy_names", sa.JSON),
        col("state", sa.String), col("key_state", sa.String),
        col("created_access_key", sa.Boolean),
    )
    settings = sa.Table("app_settings", meta, col("key", sa.String, primary_key=True), col("payload", sa.JSON))
    favorites = sa.Table("browser_favorites", meta, col("id", sa.Integer, primary_key=True),
                         col("user_id", sa.Integer), col("context", sa.String))
    intents = sa.Table("key_rotation_intents", meta, col("id", sa.Integer, primary_key=True),
                       col("key_type", sa.String), col("target_id", sa.Integer))
    connection_links = sa.Table(
        "user_s3_connections", meta, col("id", sa.Integer, primary_key=True),
        col("user_id", sa.Integer, sa.ForeignKey("users.id")),
        col("s3_connection_id", sa.Integer, sa.ForeignKey("s3_connections.id")),
        col("manager_access", sa.Boolean), col("browser_access", sa.Boolean),
    )
    grants = [
        sa.Table(name, meta, col("id", sa.Integer, primary_key=True),
                 col("account_id" if name.endswith("accounts") else "s3_user_id", sa.Integer),
                 col("group_id" if name.startswith("ui_group") else "user_id", sa.Integer),
                 col("browser_mode", sa.String))
        for name in ("user_s3_accounts", "ui_group_s3_accounts", "user_s3_users", "ui_group_s3_users")
    ]
    with previous_database.begin() as bind:
        meta.create_all(bind)
        bind.execute(users.insert().values(id=1, role="ui_admin", **{permission: True,
                                                                      "can_access_storage_ops": True}))
        bind.execute(users.insert().values(id=2, role="ui_admin"))
        bind.execute(groups.insert(), [dict(id=1, system_key=None, **{permission: True}),
                                      dict(id=2, system_key="all_users", **{permission: True})])
        bind.execute(memberships.insert().values(user_id=1, group_id=1))
        bind.execute(s3_users.insert().values(id=1, **{override: True}))
        # Connection-sourced cases cover both workspaces, chained sources,
        # a retained dependent, and inconsistent or unfinished provisioning.
        connection_sources = {
            3: 4, 11: 10, 19: 101, 20: 102, 21: 103, 22: 21,
            23: 104, 24: 105, 25: 106, 26: 107, 27: 28, 28: 27,
            29: 108, 30: 109, 31: 110, 32: 11,
        }
        ordinary = {4, *range(101, 111)}
        connection_ids = [*range(1, 33), *range(101, 111)]
        bind.execute(connections.insert(), [
            dict(id=i, created_by_user_id=1, access_browser=i not in {20, 23},
                 access_manager=i not in {6, 19, 23}, access_key_id=f"AK-{i}",
                 secret_access_key=f"SECRET-{i}", server_managed=i not in ordinary,
                 is_shared=False, is_active=i not in {14, 24}, remediation_required=i in {15, 26})
            for i in connection_ids
        ])
        bind.execute(managed.insert(), [
            dict(id=i, owner_user_id=2 if i in {12, 29} else 1, source_context_type=kind,
                 source_context_id=connection_sources.get(i, i),
                 s3_connection_id=i, browser_self_service=kind != "connection",
                 access_key_id="MISMATCH" if i in {13, 25} else f"AK-{i}", iam_inline_policy_names=["customized"],
                 state="active", key_state="revoking" if i in {2, 30} else None, created_access_key=i != 31)
            for i, kind in enumerate(("account", "s3_user", "connection", None, "account", "s3_user",
                                      "account", "s3_user", "account", "account", "connection", "account",
                                      "account", "account", "account", "account", "account", "s3_user",
                                      *("connection",) * 14), 1)
            if kind is not None
        ])
        bind.execute(grants[0].insert().values(id=1, user_id=1, account_id=1, browser_mode="personal_iam"))
        bind.execute(grants[0].insert().values(id=2, user_id=2, account_id=16, browser_mode="personal_iam"))
        bind.execute(grants[1].insert().values(id=1, group_id=2, account_id=7, browser_mode="personal_iam"))
        bind.execute(grants[1].insert().values(id=2, group_id=1, account_id=17, browser_mode="personal_iam"))
        bind.execute(grants[3].insert().values(id=1, group_id=1, s3_user_id=8, browser_mode="personal_key"))
        bind.execute(grants[3].insert().values(id=2, group_id=2, s3_user_id=18, browser_mode="personal_key"))
        bind.execute(intents.insert(), [dict(id=1, key_type="managed_private_access", target_id=9),
                                        dict(id=2, key_type="managed_private_access", target_id=22)])
        bind.execute(connection_links.insert(), [
            dict(id=i, user_id=1, s3_connection_id=i, manager_access=i not in {6, 19}, browser_access=i != 20)
            for i in (3, 5, 6, 10, 11, 16, 19, 20, 21, 22, 32)
        ])
        bind.execute(favorites.insert(), [
            dict(id=i, user_id=1, context=f"conn-{i}") for i in connection_ids
        ] + [dict(id=200, user_id=2, context="conn-1"),
             dict(id=201, user_id=1, context="1"),
             dict(id=202, user_id=1, context="s3u-8")])
        original_connections = bind.execute(sa.select(connections).order_by(connections.c.id)).all()
        original_links = bind.execute(sa.select(connection_links)).all()
        original_grants = [bind.execute(sa.select(table)).all() for table in grants]
        managed_columns = [c for c in managed.c if c.name != "browser_self_service"]
        original_managed = bind.execute(sa.select(*managed_columns).order_by(managed.c.id)).all()
        payload = {"manager": {"feature_policies": {policy: "targeted", "bucket_compare": "default_on"}},
                   "general": {"browser_root_enabled": True}}
        bind.execute(settings.insert().values(key="default", payload=payload))
        monkeypatch.setattr(revision, "op", Operations(MigrationContext.configure(bind)))
        revision.upgrade()
        converted = {3, 5, 6, 10, 11, 16, 19, 20, 32}
        retained = [row for row in original_managed if row.id not in converted]
        cleared = {row.s3_connection_id for row in retained if row.source_context_type in {"account", "s3_user"}}
        expected_connections = [
            (row.id, row.created_by_user_id, row.access_browser and row.id not in cleared,
             row.access_manager and row.id not in cleared, row.access_key_id, row.secret_access_key,
             row.server_managed and row.id not in converted, row.is_shared, row.is_active, row.remediation_required)
            for row in original_connections
        ]
        assert bind.execute(sa.select(connections).order_by(connections.c.id)).all() == expected_connections
        assert bind.execute(sa.select(*managed_columns).order_by(managed.c.id)).all() == retained
        assert bind.execute(sa.select(connection_links)).all() == original_links
        native_contexts = {1: "1", 7: "7", 8: "s3u-8", 17: "17", 18: "s3u-18"}
        assert bind.execute(sa.select(favorites).order_by(favorites.c.id)).all() == [
            (i, 1, native_contexts.get(i, f"conn-{i}")) for i in connection_ids
        ] + [(200, 2, "conn-1"), (201, 1, "1"), (202, 1, "s3u-8")]
        for table, expected in zip(grants, original_grants):
            assert bind.execute(sa.select(table)).all() == expected
        assert bind.execute(sa.select(intents).order_by(intents.c.id)).all() == [
            (1, "managed_private_access", 9), (2, "managed_private_access", 22),
        ]
        assert bind.execute(sa.select(settings.c.payload)).scalar_one() == {
            "manager": {"feature_policies": {"bucket_compare": "default_on"}},
            "general": {"browser_root_enabled": True},
        }
        for table, field in ((users, permission), (groups, permission), (s3_users, override),
                             (managed, "browser_self_service")):
            assert field not in {c["name"] for c in sa.inspect(bind).get_columns(table.name)}
        assert bind.execute(sa.select(users.c.can_access_storage_ops).where(users.c.id == 1)).scalar_one() is True
        revision.downgrade()
        assert bind.execute(sa.select(users.c[permission])).scalars().all() == [False, False]
        assert bind.execute(sa.select(groups.c[permission])).scalars().all() == [False, False]
        assert bind.execute(sa.select(s3_users.c[override])).scalar_one() is None
        assert bind.execute(sa.select(managed.c.browser_self_service)).scalars().all() == [False] * len(retained)
        assert bind.execute(sa.select(settings.c.payload)).scalar_one()["manager"]["feature_policies"][policy] == "disabled"
        assert bind.execute(sa.select(connections).order_by(connections.c.id)).all() == expected_connections
        assert bind.execute(sa.select(*managed_columns).order_by(managed.c.id)).all() == retained
        assert bind.execute(sa.select(connection_links)).all() == original_links

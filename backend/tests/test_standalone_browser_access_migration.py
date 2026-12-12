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
        assert list(bind.scalars(sa.select(favorites.c.context).order_by(favorites.c.user_id))) == ["30", "conn-10"]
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

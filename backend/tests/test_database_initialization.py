# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from collections.abc import Iterator
import json

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
import pytest
import sqlalchemy as sa
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.core.database import configure_sqlite_connection
from app.core.sqlite import begin_sqlite_transaction
from app.db import (
    AppSetting, Base, Organization, S3Account, S3User, StorageAllocation, StorageEndpoint,
    UiGroup, UiGroupS3User, User, UserOrganizationAdminGrant, UserS3Account, UserUiGroup,
)
from app.models.app_settings import AppSettings
from app.services import app_settings_service, database_initialization
from app.utils.time import utcnow


@pytest.fixture
def sqlite_database(tmp_path) -> Iterator[Engine]:
    database_path = tmp_path / "database-initialization.sqlite"
    database_url = f"sqlite:///{database_path}"
    engine = sa.create_engine(database_url)
    sa.event.listen(engine, "connect", configure_sqlite_connection)
    sa.event.listen(engine, "begin", begin_sqlite_transaction)
    try:
        yield engine
    finally:
        engine.dispose()


def _database_url(engine: Engine) -> str:
    return engine.url.render_as_string(hide_password=False)


def _alembic_head(engine: Engine) -> str:
    head = ScriptDirectory.from_config(
        database_initialization._alembic_config(_database_url(engine))
    ).get_current_head()
    assert head is not None
    return head


def _database_revision(connection) -> str | None:
    return connection.scalar(sa.text("SELECT version_num FROM alembic_version"))


def test_organization_migration_preserves_existing_principals_resources_and_grants(
    sqlite_database: Engine,
) -> None:
    config = database_initialization._alembic_config(_database_url(sqlite_database))
    database_initialization.command.upgrade(config, "0292_access_key_expiration_state")
    settings = AppSettings().model_dump(mode="json")
    settings["general"].pop("organizations_enabled")
    settings["general"]["portal_enabled"] = True
    # Seed through the 0292-era table shape: app_settings gained its
    # optimistic-concurrency revision column only in 0305_app_settings_revision.
    legacy_app_settings = sa.table(
        "app_settings",
        sa.column("key", sa.String()),
        sa.column("payload", sa.JSON()),
        sa.column("created_at", sa.TIMESTAMP(timezone=True)),
        sa.column("updated_at", sa.TIMESTAMP(timezone=True)),
    )
    seeded_at = utcnow()
    with sqlite_database.begin() as conn:
        conn.execute(sa.insert(legacy_app_settings).values(
            key="default", payload=settings, created_at=seeded_at, updated_at=seeded_at,
        ))
        conn.execute(sa.insert(User.__table__).values(id=1, email="legacy@example.test", role="ui_user"))
        conn.execute(sa.insert(UiGroup.__table__).values(id=2, name="Legacy group"))
        conn.execute(sa.insert(UserUiGroup.__table__).values(user_id=1, group_id=2))
        conn.execute(
            sa.insert(StorageEndpoint.__table__).values(id=3, name="Ceph", endpoint_url="https://rgw.example.test")
        )
        conn.execute(sa.insert(S3Account.__table__).values(
            id=4, name="Legacy account", rgw_account_id="RGW00000000000000001",
            rgw_user_uid="legacy-root", storage_endpoint_id=3,
        ))
        conn.execute(sa.insert(S3User.__table__).values(
            id=5, name="Legacy RGW user", rgw_user_uid="legacy-user", storage_endpoint_id=3,
            rgw_access_key="test-key", rgw_secret_key="test-secret",
        ))
        conn.execute(sa.insert(UserS3Account.__table__).values(
            user_id=1, account_id=4, manager_role="account_administrator", portal_role="portal_user",
        ))
        conn.execute(sa.insert(UiGroupS3User.__table__).values(group_id=2, s3_user_id=5, browser_mode="personal_key"))

    database_initialization._initialize_or_upgrade_schema(sqlite_database)

    with sqlite_database.begin() as conn:
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
        assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []
        assert conn.execute(sa.select(User.id, User.organization_id)).one() == (1, None)
        assert conn.execute(sa.select(UiGroup.id, UiGroup.organization_id).where(UiGroup.id == 2)).one() == (2, None)
        assert conn.execute(sa.select(S3Account.id, S3Account.storage_allocation_id)).one() == (4, None)
        assert conn.execute(sa.select(S3User.id, S3User.storage_allocation_id)).one() == (5, None)
        assert conn.execute(sa.select(UserUiGroup.user_id, UserUiGroup.group_id)).one() == (1, 2)
        assert conn.execute(sa.select(UserS3Account.manager_role, UserS3Account.portal_role)).one() == (
            "account_administrator", "portal_user",
        )
        assert conn.scalar(sa.select(UiGroupS3User.browser_mode)) == "personal_key"
        assert conn.scalar(sa.select(sa.func.count()).select_from(Organization)) == 0
        payload = conn.scalar(sa.select(AppSetting.payload).where(AppSetting.key == "default"))
        assert payload["general"] == {**settings["general"], "organizations_enabled": False}

        conn.execute(sa.insert(Organization.__table__).values(id=7, name="Organization"))
        conn.execute(sa.insert(StorageAllocation.__table__).values(
            id=8, organization_id=7, storage_endpoint_id=3, capacity_bytes=2**40,
            scope_kind="zone", scope_key="legacy-zone",
        ))
        conn.execute(sa.update(S3Account).where(S3Account.id == 4).values(
            storage_allocation_id=8, allocated_quota_bytes=2**39,
        ))
        grant = sa.insert(UserOrganizationAdminGrant.__table__).values(organization_id=7, user_id=1)
        conn.execute(grant)

        for invalid_write in (
            grant,
            sa.update(User).where(User.id == 1).values(organization_id=999),
            sa.update(StorageAllocation).where(StorageAllocation.id == 8).values(capacity_bytes=0),
            sa.delete(StorageAllocation).where(StorageAllocation.id == 8),
            sa.delete(Organization).where(Organization.id == 7),
        ):
            with pytest.raises(sa.exc.IntegrityError), conn.begin_nested():
                conn.execute(invalid_write)

    with pytest.raises(RuntimeError, match="Cannot downgrade while storage resources are allocated"):
        database_initialization.command.downgrade(config, "0292_access_key_expiration_state")


def test_empty_database_runs_migrations_then_regular_upgrade(
    sqlite_database: Engine,
    monkeypatch,
) -> None:
    original_upgrade = database_initialization.command.upgrade
    upgrade_targets: list[str] = []

    def track_upgrade(config, target: str) -> None:
        upgrade_targets.append(target)
        original_upgrade(config, target)

    monkeypatch.setattr(database_initialization.command, "upgrade", track_upgrade)

    database_initialization._initialize_or_upgrade_schema(sqlite_database)

    assert upgrade_targets == ["head"]
    with sqlite_database.connect() as connection:
        table_names = set(sa.inspect(connection).get_table_names())
        assert set(Base.metadata.tables).issubset(table_names)
        assert _database_revision(connection) == _alembic_head(sqlite_database)
        all_users = connection.execute(
            sa.text(
                """
                SELECT name, system_key, description
                FROM ui_groups
                WHERE system_key = 'all_users'
                """
            )
        ).mappings().one()
        assert all_users == {
            "name": "All users",
            "system_key": "all_users",
            "description": "Built-in group containing every active BucketReef UI user.",
        }
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        assert compare_metadata(context, Base.metadata) == []

    database_initialization._initialize_or_upgrade_schema(sqlite_database)

    assert upgrade_targets == ["head", "head"]
    with sqlite_database.connect() as connection:
        assert _database_revision(connection) == _alembic_head(sqlite_database)


def test_startup_bootstraps_app_settings_once(
    sqlite_database: Engine,
    monkeypatch,
    tmp_path,
) -> None:
    settings_path = tmp_path / "app_settings.json"
    bootstrap = AppSettings()
    bootstrap.general.browser_enabled = False
    settings_path.write_text(bootstrap.model_dump_json(indent=2), encoding="utf-8")
    monkeypatch.setattr(app_settings_service, "_settings_path", lambda: settings_path)

    class _StorageEndpoints:
        def __init__(self, _db) -> None:
            pass

        def deployment_manages_endpoints(self) -> bool:
            return True

        def ensure_default_endpoint(self) -> None:
            raise AssertionError("default endpoint should not be created")

        def reconcile_persisted_identities(self) -> None:
            pass

    monkeypatch.setattr(database_initialization, "StorageEndpointsService", _StorageEndpoints)
    session_factory = sessionmaker(bind=sqlite_database)

    database_initialization._init_db_locked(sqlite_database, session_factory)

    with session_factory() as db:
        row = db.get(AppSetting, app_settings_service.APP_SETTINGS_DB_KEY)
        assert row is not None
        assert row.payload["general"]["browser_enabled"] is False

    bootstrap.general.browser_enabled = True
    settings_path.write_text(bootstrap.model_dump_json(indent=2), encoding="utf-8")
    database_initialization._init_db_locked(sqlite_database, session_factory)

    with session_factory() as db:
        row = db.get(AppSetting, app_settings_service.APP_SETTINGS_DB_KEY)
        assert row is not None
        assert row.payload["general"]["browser_enabled"] is False


def test_non_empty_unversioned_database_is_rejected(sqlite_database: Engine) -> None:
    with sqlite_database.begin() as connection:
        connection.execute(sa.text("CREATE TABLE unmanaged_data (id INTEGER PRIMARY KEY)"))

    with pytest.raises(RuntimeError, match="not empty and has no alembic_version table"):
        database_initialization._initialize_or_upgrade_schema(sqlite_database)

    with sqlite_database.connect() as connection:
        assert "alembic_version" not in sa.inspect(connection).get_table_names()


def test_versioned_database_upgrades_from_initial_revision(sqlite_database: Engine) -> None:
    database_initialization.command.upgrade(
        database_initialization._alembic_config(_database_url(sqlite_database)),
        "0001_initial_schema",
    )
    with sqlite_database.connect() as connection:
        assert _database_revision(connection) == "0001_initial_schema"

    database_initialization._initialize_or_upgrade_schema(sqlite_database)

    with sqlite_database.connect() as connection:
        assert _database_revision(connection) == _alembic_head(sqlite_database)
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        assert compare_metadata(context, Base.metadata) == []


def test_versioned_database_upgrades_from_0118_and_preserves_data(sqlite_database: Engine) -> None:
    database_initialization.command.upgrade(
        database_initialization._alembic_config(_database_url(sqlite_database)),
        "0118_canonical_storage_endpoint_urls",
    )
    now = utcnow()
    with sqlite_database.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO app_settings (key, payload_json, created_at, updated_at) "
                "VALUES (:key, :payload_json, :created_at, :updated_at)"
            ),
            {
                "key": "bootstrap-test",
                "payload_json": '{"preserved":true}',
                "created_at": now,
                "updated_at": now,
            },
        )

    database_initialization._initialize_or_upgrade_schema(sqlite_database)

    with sqlite_database.connect() as connection:
        assert _database_revision(connection) == _alembic_head(sqlite_database)
        assert "first_admin_bootstrap" in sa.inspect(connection).get_table_names()
        payload = connection.scalar(
            sa.select(AppSetting.payload).where(AppSetting.key == "bootstrap-test")
        )
        assert payload["preserved"] is True
        assert payload["general"]["require_passkey_for_admins"] is True


def test_versioned_sqlite_upgrade_preserves_referencing_rows_with_foreign_keys_enabled(
    sqlite_database: Engine,
) -> None:
    database_initialization.command.upgrade(
        database_initialization._alembic_config(_database_url(sqlite_database)),
        "0125_guided_onboarding",
    )
    with sqlite_database.begin() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys = ON")
        connection.exec_driver_sql(
            """
            INSERT INTO storage_endpoints (
                id,
                name,
                endpoint_url,
                provider,
                force_path_style,
                verify_tls,
                is_default,
                is_editable,
                created_at,
                updated_at
            )
            VALUES (
                1,
                'migration-endpoint',
                'https://s3.example.test',
                'ceph',
                0,
                1,
                1,
                1,
                CURRENT_TIMESTAMP,
                CURRENT_TIMESTAMP
            )
            """
        )
        connection.exec_driver_sql(
            """
            INSERT INTO s3_users (
                id,
                name,
                rgw_user_uid,
                rgw_access_key,
                rgw_secret_key,
                created_at,
                updated_at,
                storage_endpoint_id
            )
            VALUES (
                1,
                'migration-user',
                'migration-user',
                'access-key',
                'encrypted-placeholder',
                CURRENT_TIMESTAMP,
                CURRENT_TIMESTAMP,
                1
            )
            """
        )
        connection.exec_driver_sql(
            """
            INSERT INTO s3_accounts (
                id,
                name,
                rgw_account_id,
                rgw_user_uid,
                created_at,
                updated_at,
                storage_endpoint_id
            )
            VALUES (
                1,
                'migration-account',
                ' RGW00000000000000001 ',
                ' migration-account-root ',
                CURRENT_TIMESTAMP,
                CURRENT_TIMESTAMP,
                1
            )
            """
        )
        connection.exec_driver_sql(
            """
            CREATE TABLE migration_s3_user_refs (
                id INTEGER PRIMARY KEY,
                s3_user_id INTEGER NOT NULL REFERENCES s3_users(id)
            )
            """
        )
        connection.exec_driver_sql(
            "INSERT INTO migration_s3_user_refs (id, s3_user_id) VALUES (1, 1)"
        )
        connection.exec_driver_sql(
            """
            CREATE TABLE migration_s3_account_refs (
                id INTEGER PRIMARY KEY,
                s3_account_id INTEGER NOT NULL REFERENCES s3_accounts(id)
            )
            """
        )
        connection.exec_driver_sql(
            "INSERT INTO migration_s3_account_refs (id, s3_account_id) VALUES (1, 1)"
        )

    database_initialization._initialize_or_upgrade_schema(sqlite_database)

    with sqlite_database.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
        assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []
        assert connection.scalar(
            sa.text("SELECT s3_user_id FROM migration_s3_user_refs WHERE id = 1")
        ) == 1
        assert connection.scalar(
            sa.text("SELECT s3_account_id FROM migration_s3_account_refs WHERE id = 1")
        ) == 1
        account_identity = connection.execute(
            sa.text(
                "SELECT rgw_account_id, rgw_user_uid FROM s3_accounts WHERE id = 1"
            )
        ).one()
        assert account_identity == ("RGW00000000000000001", "migration-account-root")
        assert _database_revision(connection) == _alembic_head(sqlite_database)

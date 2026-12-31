# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from contextlib import contextmanager
import os
import uuid

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
import pytest
import sqlalchemy as sa

from app.db import Base
from app.services import database_initialization
from tests.recent_data_migrations import (
    ASSETS_REVISION,
    OVERRIDES_REVISION,
    RESERVATIONS_REVISION,
    SEED_REVISION,
    assert_allocations_migrated,
    assert_allocations_restored,
    assert_feature_overrides_backfilled,
    assert_ui_assets_backfilled,
    assert_ui_assets_preserved_at_head,
    assert_ui_assets_restored,
    break_allocation_reservation,
    repair_allocation_reservation,
    seed_allocation_operations,
    seed_recent_data_rows,
    seed_ui_asset_sources,
)


def _postgresql_url() -> str:
    url = os.getenv("POSTGRES_TEST_DATABASE_URL", "").strip()
    if not url:
        pytest.skip("POSTGRES_TEST_DATABASE_URL is required for PostgreSQL integration tests")
    if not url.startswith(("postgresql://", "postgresql+psycopg2://")):
        pytest.fail("POSTGRES_TEST_DATABASE_URL must target PostgreSQL")
    return url


@contextmanager
def _scoped_schema(prefix: str):
    """One isolated schema per test, dropped with every seeded object."""
    database_url = _postgresql_url()
    admin_engine = sa.create_engine(database_url, pool_pre_ping=True)
    schema_name = f"bucketreef_{prefix}_{uuid.uuid4().hex}"
    scoped_engine = None
    try:
        with admin_engine.begin() as connection:
            connection.execute(sa.text(f'CREATE SCHEMA "{schema_name}"'))
        scoped_engine = sa.create_engine(
            database_url,
            connect_args={"options": f"-csearch_path={schema_name}"},
            pool_pre_ping=True,
        )
        config = database_initialization._alembic_config(database_url)
        config.attributes["configure_logger"] = False
        yield scoped_engine, config
    finally:
        if scoped_engine is not None:
            scoped_engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(sa.text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
        admin_engine.dispose()


def _upgrade(scoped_engine, config, revision: str) -> None:
    with scoped_engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, revision)


def _downgrade(scoped_engine, config, revision: str) -> None:
    with scoped_engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, revision)


def _version(scoped_engine) -> str:
    with scoped_engine.connect() as connection:
        return connection.scalar(sa.text("SELECT version_num FROM alembic_version"))


def test_postgresql_recent_data_migrations_preserve_seeded_rows() -> None:
    with _scoped_schema("data_migrations") as (engine, config):
        _upgrade(engine, config, SEED_REVISION)
        with engine.begin() as connection:
            seed_recent_data_rows(connection)

        _upgrade(engine, config, ASSETS_REVISION)
        with engine.connect() as connection:
            assert_ui_assets_backfilled(connection)

        _upgrade(engine, config, OVERRIDES_REVISION)
        with engine.connect() as connection:
            assert_feature_overrides_backfilled(connection)

        # An ambiguous reservation blocks 0302 and pins the schema version.
        with engine.begin() as connection:
            break_allocation_reservation(connection)
        with pytest.raises(RuntimeError, match="inconsistent reservation"):
            _upgrade(engine, config, RESERVATIONS_REVISION)
        assert _version(engine) == OVERRIDES_REVISION
        with engine.begin() as connection:
            repair_allocation_reservation(connection)

        _upgrade(engine, config, "head")
        expected_head = ScriptDirectory.from_config(config).get_current_head()
        assert _version(engine) == expected_head
        with engine.connect() as connection:
            assert_allocations_migrated(connection)
            assert_ui_assets_preserved_at_head(connection)
            context = MigrationContext.configure(connection, opts={"compare_type": True})
            assert compare_metadata(context, Base.metadata) == []


def test_postgresql_ui_asset_migration_downgrades_and_reupgrades() -> None:
    with _scoped_schema("ui_assets_round_trip") as (engine, config):
        _upgrade(engine, config, SEED_REVISION)
        with engine.begin() as connection:
            seed_ui_asset_sources(connection)

        _upgrade(engine, config, ASSETS_REVISION)
        with engine.connect() as connection:
            assert_ui_assets_backfilled(connection)

        _downgrade(engine, config, SEED_REVISION)
        with engine.connect() as connection:
            assert_ui_assets_restored(connection)

        _upgrade(engine, config, ASSETS_REVISION)
        with engine.connect() as connection:
            assert_ui_assets_backfilled(connection)


def test_postgresql_allocation_migrations_downgrade_and_reupgrade() -> None:
    with _scoped_schema("allocation_round_trip") as (engine, config):
        _upgrade(engine, config, SEED_REVISION)
        with engine.begin() as connection:
            seed_allocation_operations(connection)

        _upgrade(engine, config, "head")
        with engine.connect() as connection:
            assert_allocations_migrated(connection)

        _downgrade(engine, config, OVERRIDES_REVISION)
        with engine.connect() as connection:
            assert_allocations_restored(connection)

        _upgrade(engine, config, "head")
        with engine.connect() as connection:
            assert_allocations_migrated(connection)
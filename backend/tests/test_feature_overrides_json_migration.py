# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from tests.recent_data_migrations import (
    FEATURE_OVERRIDES_SEED,
    assert_feature_overrides_backfilled,
    assert_feature_overrides_restored,
)


def _load_migration():
    path = Path(__file__).resolve().parents[1] / "alembic/versions/0301_feature_overrides_json.py"
    spec = importlib.util.spec_from_file_location("feature_overrides_json_migration", path)
    assert spec and spec.loader
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def test_feature_overrides_json_migration_backfills_entries_and_round_trips():
    # Isolated exercise of the migration logic on synthetic tables; the
    # seeded rows and the payload expectations are shared with the full-chain
    # PostgreSQL qualification so both dialects assert the same business data.
    migration = _load_migration()
    engine = sa.create_engine("sqlite://")
    metadata = sa.MetaData()
    tables = {
        table_name: sa.Table(
            table_name,
            metadata,
            sa.Column("id", sa.Integer(), primary_key=True),
            *[sa.Column(column, sa.Boolean(), nullable=True) for column in columns],
        )
        for table_name, columns in migration.FEATURE_COLUMNS.items()
    }
    metadata.create_all(engine)

    with engine.begin() as connection:
        for table_name, rows in FEATURE_OVERRIDES_SEED.items():
            for row_id, flags in rows.items():
                connection.execute(tables[table_name].insert().values(id=row_id, **flags))

        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()

        for table_name in tables:
            columns = {
                column["name"]
                for column in sa.inspect(connection).get_columns(table_name)
            }
            assert "feature_overrides" in columns
            assert columns.isdisjoint(migration.FEATURE_COLUMNS[table_name])
        # sqlite3 reads Boolean columns as ints; the shared assertions still
        # require real JSON booleans for the `is True`/`is False` policy checks.
        assert_feature_overrides_backfilled(connection)

        migration.downgrade()

        for table_name in tables:
            columns = {
                column["name"]
                for column in sa.inspect(connection).get_columns(table_name)
            }
            assert "feature_overrides" not in columns
            assert set(migration.FEATURE_COLUMNS[table_name]).issubset(columns)
        assert_feature_overrides_restored(connection)
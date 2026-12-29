# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

from datetime import datetime
from importlib import util
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
import pytest
import sqlalchemy as sa


_PREVIOUS_REVISION = "0297_allocation_scopes"


def _load_migration():
    migration_path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0298_drop_healthcheck_dimensions.py"
    )
    spec = util.spec_from_file_location(
        "migration_0298_drop_healthcheck_dimensions",
        migration_path,
    )
    assert spec and spec.loader
    migration = util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _alembic_config(database_url: str) -> Config:
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    config.attributes["configure_logger"] = False
    config.attributes["database_url_override"] = database_url
    return config


def _column_names(connection, table_name: str) -> set[str]:
    return {
        column["name"]
        for column in sa.inspect(connection).get_columns(table_name)
    }


def _index_names(connection, table_name: str) -> set[str]:
    return {
        index["name"]
        for index in sa.inspect(connection).get_indexes(table_name)
    }


def _insert_legacy_rows(bind, *, duplicate_rollup_bucket: bool = False) -> None:
    metadata = sa.MetaData()

    def insert(table, **values):
        bind.execute(sa.Table(table, metadata, autoload_with=bind).insert().values(**values))

    insert(
        "endpoint_health_latest",
        id=1,
        storage_endpoint_id=901,
        check_mode="http",
        check_type="availability",
        scope="endpoint",
        checked_at=datetime(2026, 12, 29, 10, 0),
        status="up",
        latency_ms=42,
        updated_at=datetime(2026, 12, 29, 10, 0),
    )
    insert(
        "endpoint_health_status_segments",
        id=1,
        storage_endpoint_id=901,
        check_mode="http",
        check_type="availability",
        scope="endpoint",
        status="down",
        started_at=datetime(2026, 12, 29, 9, 0),
        ended_at=datetime(2026, 12, 29, 9, 30),
        latency_sample_count=3,
        updated_at=datetime(2026, 12, 29, 9, 30),
    )
    rollup_values = dict(
        storage_endpoint_id=901,
        check_mode="http",
        check_type="availability",
        scope="endpoint",
        bucket_start=datetime(2026, 12, 29, 10, 0),
        up_count=58,
        degraded_count=1,
        down_count=1,
        unknown_count=0,
        latency_avg_ms=50,
        latency_sample_count=60,
        updated_at=datetime(2026, 12, 29, 10, 5),
    )
    insert("endpoint_health_rollups", id=1, resolution_seconds=300, **rollup_values)
    if duplicate_rollup_bucket:
        insert(
            "endpoint_health_rollups",
            id=2,
            resolution_seconds=600,
            **{**rollup_values, "up_count": 1, "degraded_count": 0, "down_count": 0,
               "unknown_count": 0, "latency_avg_ms": None, "latency_sample_count": 1},
        )


def test_migration_drops_dimension_columns_and_restores_them(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'drop-healthcheck-dimensions.sqlite'}"
    command.upgrade(_alembic_config(database_url), _PREVIOUS_REVISION)
    engine = sa.create_engine(database_url)

    migration = _load_migration()
    with engine.begin() as connection:
        _insert_legacy_rows(connection)
        original_op = migration.op
        migration.op = Operations(MigrationContext.configure(connection))
        try:
            migration.upgrade()

            latest_columns = _column_names(connection, "endpoint_health_latest")
            assert "check_type" not in latest_columns
            assert "scope" not in latest_columns
            segments_columns = _column_names(connection, "endpoint_health_status_segments")
            assert "check_type" not in segments_columns
            assert "scope" not in segments_columns
            rollups_columns = _column_names(connection, "endpoint_health_rollups")
            assert "check_type" not in rollups_columns
            assert "scope" not in rollups_columns
            assert "resolution_seconds" not in rollups_columns

            latest_indexes = _index_names(connection, "endpoint_health_latest")
            assert "ix_endpoint_health_latest_endpoint_checked" in latest_indexes
            assert "ix_endpoint_health_latest_endpoint_type_scope_checked" not in latest_indexes
            segments_indexes = _index_names(connection, "endpoint_health_status_segments")
            assert "ix_endpoint_health_segments_endpoint_started" in segments_indexes
            assert "ix_endpoint_health_segments_endpoint_ended" in segments_indexes
            assert (
                "ix_endpoint_health_segments_endpoint_type_scope_started"
                not in segments_indexes
            )
            rollups_indexes = _index_names(connection, "endpoint_health_rollups")
            assert "ix_endpoint_health_rollups_endpoint_bucket" in rollups_indexes
            assert (
                "ix_endpoint_health_rollups_endpoint_type_scope_res_bucket"
                not in rollups_indexes
            )

            latest = connection.execute(
                sa.text(
                    "SELECT storage_endpoint_id, check_mode, status, latency_ms "
                    "FROM endpoint_health_latest WHERE id = 1"
                )
            ).one()
            assert tuple(latest) == (901, "http", "up", 42)
            rollup = connection.execute(
                sa.text(
                    "SELECT storage_endpoint_id, check_mode, bucket_start, up_count "
                    "FROM endpoint_health_rollups WHERE id = 1"
                )
            ).one()
            assert rollup[0] == 901
            assert rollup[1] == "http"
            assert str(rollup[2]).startswith("2026-12-29 10:00:00")
            assert rollup[3] == 58

            migration.downgrade()

            assert "check_type" in _column_names(connection, "endpoint_health_latest")
            assert "scope" in _column_names(connection, "endpoint_health_latest")
            assert "resolution_seconds" in _column_names(connection, "endpoint_health_rollups")
            restored_rollup = connection.execute(
                sa.text(
                    "SELECT check_type, scope, resolution_seconds, up_count "
                    "FROM endpoint_health_rollups WHERE id = 1"
                )
            ).one()
            assert tuple(restored_rollup) == ("availability", "endpoint", 300, 58)
            restored_latest_indexes = _index_names(connection, "endpoint_health_latest")
            assert (
                "ix_endpoint_health_latest_endpoint_type_scope_checked"
                in restored_latest_indexes
            )
            assert "ix_endpoint_health_latest_endpoint_checked" not in restored_latest_indexes
        finally:
            migration.op = original_op


def test_migration_refuses_duplicate_rollup_buckets(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'drop-healthcheck-duplicates.sqlite'}"
    command.upgrade(_alembic_config(database_url), _PREVIOUS_REVISION)
    engine = sa.create_engine(database_url)

    migration = _load_migration()
    with engine.begin() as connection:
        _insert_legacy_rows(connection, duplicate_rollup_bucket=True)
        original_op = migration.op
        migration.op = Operations(MigrationContext.configure(connection))
        try:
            with pytest.raises(RuntimeError, match="duplicated"):
                migration.upgrade()
        finally:
            migration.op = original_op
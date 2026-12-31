# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Qualify the 0312 bucket usage snapshot widening on PostgreSQL.

The scan volumes are raw byte counts: a single scan above 2 GiB used to
reach the 32-bit INTEGER ceiling PostgreSQL enforced on the volume and
version-counter columns. This test proves, against a real PostgreSQL
schema, that the legacy snapshots survive the widening, that a scan
larger than 2 GiB persists and reads back through calculate_and_persist
with a correct aggregate projection, and that rolling the revision back
refuses to truncate out-of-range volumes.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import os
import uuid

from alembic import command
from alembic.script import ScriptDirectory
import pytest
import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker

from app.services.bucket_usage_stats_service import (
    BucketUsageStatsResolvedTarget,
    BucketUsageStatsService,
)
from tests.execution_context_factory import make_s3_execution_context


LEGACY_REVISION = "0311_drop_constraint_duplicate_indexes"
GIB = 1024**3
LARGE_BYTES = 3 * GIB  # 3 GiB: beyond the old 32-bit INTEGER ceiling
LEGACY_MAX_INT = 2**31 - 1

WIDENED_COLUMNS = (
    "object_version_count",
    "current_version_count",
    "noncurrent_version_count",
    "delete_marker_count",
    "total_bytes",
    "current_bytes",
    "noncurrent_bytes",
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
        from app.services import database_initialization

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


class _FakePaginator:
    def __init__(self, pages):
        self.pages = pages

    def paginate(self, **kwargs):
        yield from self.pages


class _FakeS3Client:
    def __init__(self, pages):
        self._paginator = _FakePaginator(pages)

    def get_paginator(self, name):
        assert name == "list_object_versions"
        return self._paginator

    def close(self):
        pass


class _FakeUsageStatsService(BucketUsageStatsService):
    def __init__(self, session_factory, client):
        super().__init__(session_factory)
        self._client = client

    def _build_client(self, execution_context, *, bucket_name=None):
        return self._client


def _version_scan_page(total_bytes: int) -> dict:
    return {
        "Versions": [
            {
                "Key": "reports/big-report.pdf",
                "VersionId": "v1",
                "IsLatest": True,
                "Size": total_bytes,
                "StorageClass": "STANDARD",
                "LastModified": datetime(2026, 1, 10, tzinfo=timezone.utc),
            },
        ]
    }


def _legacy_snapshot_row(total_bytes: int) -> str:
    return (
        "INSERT INTO bucket_usage_stats_snapshots ("
        "scope_kind, scope_id, scope_name, bucket_tenant, bucket_name, scan_mode,"
        "object_version_count, current_version_count, noncurrent_version_count,"
        "delete_marker_count, total_bytes, current_bytes, noncurrent_bytes,"
        "data_type_distribution, storage_class_distribution, size_distribution,"
        "age_distribution, warnings, calculated_at, created_at, updated_at"
        ") VALUES ('manager', 'ctx-1', 'Context 1', '', 'legacy-bucket', 'versions',"
        f"2, 1, 1, 0, {total_bytes}, {total_bytes}, 0,"
        "'[]', '[]', '[]', '[]', NULL, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, "
        "CURRENT_TIMESTAMP)"
    )


def test_postgresql_usage_snapshot_64bit_volumes_round_trip() -> None:
    with _scoped_schema("usage_64bit") as (engine, config):
        _upgrade(engine, config, LEGACY_REVISION)
        with engine.begin() as connection:
            connection.execute(sa.text(_legacy_snapshot_row(LEGACY_MAX_INT)))

        _upgrade(engine, config, "head")
        expected_head = ScriptDirectory.from_config(config).get_current_head()
        assert _version(engine) == expected_head

        with engine.connect() as connection:
            # The legacy snapshot survives the widening with its exact values.
            assert connection.execute(
                sa.text(
                    "SELECT total_bytes, current_bytes, noncurrent_bytes,"
                    "object_version_count FROM bucket_usage_stats_snapshots"
                    " WHERE bucket_name = 'legacy-bucket'"
                )
            ).one() == (LEGACY_MAX_INT, LEGACY_MAX_INT, 0, 2)
            column_types = {
                column["name"]: str(column["type"])
                for column in sa.inspect(connection).get_columns("bucket_usage_stats_snapshots")
            }
            assert all(column_types[name] == "BIGINT" for name in WIDENED_COLUMNS)

        # A scan larger than 2 GiB persists and reads back through the service.
        session_factory = sessionmaker(
            bind=engine, autocommit=False, autoflush=False, future=True
        )
        service = _FakeUsageStatsService(
            session_factory, _FakeS3Client([_version_scan_page(LARGE_BYTES)])
        )
        target = BucketUsageStatsResolvedTarget(
            context=make_s3_execution_context(),
            bucket_name="large-bucket",
            scope_kind="manager",
            scope_id="ctx-1",
            scope_name="Context 1",
            context_id="ctx-1",
            context_name="Context 1",
        )
        persisted = service.calculate_and_persist(target)
        assert persisted.total_bytes == LARGE_BYTES
        assert persisted.current_bytes == LARGE_BYTES

        with session_factory() as db:
            latest = service.get_latest(
                db,
                scope_kind="manager",
                scope_id="ctx-1",
                bucket_name="large-bucket",
            )
            assert latest is not None
            assert latest.total_bytes == LARGE_BYTES
            assert latest.current_bytes == LARGE_BYTES

            # The aggregate projection mixes the legacy and the new snapshot
            # without overflowing the widened totals.
            aggregate = service.get_aggregate(
                db,
                scope_kind="manager",
                scope_id="ctx-1",
                bucket_names=["legacy-bucket", "large-bucket"],
            )
            assert aggregate.total_bytes == LEGACY_MAX_INT + LARGE_BYTES
            assert aggregate.current_bytes == LEGACY_MAX_INT + LARGE_BYTES
            assert aggregate.object_version_count == 3
            assert aggregate.buckets_with_snapshot == 2

        # Rolling the revision back must not truncate out-of-range volumes:
        # PostgreSQL refuses the narrowing instead of silently losing data.
        with pytest.raises(sa.exc.DBAPIError):
            _downgrade(engine, config, LEGACY_REVISION)
        assert _version(engine) == expected_head
        with engine.connect() as connection:
            assert connection.scalar(
                sa.text(
                    "SELECT total_bytes FROM bucket_usage_stats_snapshots"
                    " WHERE bucket_name = 'large-bucket'"
                )
            ) == LARGE_BYTES

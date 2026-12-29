# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def _load_migration():
    path = Path(__file__).resolve().parents[1] / "alembic/versions/0301_feature_overrides_json.py"
    spec = importlib.util.spec_from_file_location("feature_overrides_json_migration", path)
    assert spec and spec.loader
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def test_feature_overrides_json_migration_backfills_entries_and_round_trips():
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
        connection.execute(tables["s3_accounts"].insert().values(
            id=1,
            allow_bucket_quota_management=True,
            allow_activity_history=None,
            allow_manager_browser_data_access_for_all_admins=False,
        ))
        connection.execute(tables["s3_users"].insert().values(
            id=2,
            allow_access_key_management=True,
            allow_bucket_usage_stats_collection=False,
            allow_multisite_endpoint_switching=None,
        ))
        connection.execute(tables["s3_connections"].insert().values(id=3))

        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()

        for table_name in tables:
            columns = {
                column["name"]
                for column in sa.inspect(connection).get_columns(table_name)
            }
            assert "feature_overrides" in columns
            assert columns.isdisjoint(migration.FEATURE_COLUMNS[table_name])

        account_overrides = json.loads(connection.execute(sa.text(
            "SELECT feature_overrides FROM s3_accounts WHERE id = 1"
        )).scalar_one())
        assert account_overrides == {
            "bucket_quota_management": True,
            "manager_browser_data_access": False,
        }
        # sqlite3 reads Boolean columns as ints; the stored JSON must still
        # carry real booleans for the `is True`/`is False` policy checks.
        assert account_overrides["bucket_quota_management"] is True
        assert account_overrides["manager_browser_data_access"] is False
        user_overrides = json.loads(connection.execute(sa.text(
            "SELECT feature_overrides FROM s3_users WHERE id = 2"
        )).scalar_one())
        assert user_overrides == {
            "ceph_s3_user_keys": True,
            "bucket_usage_stats_collection": False,
        }
        assert user_overrides["ceph_s3_user_keys"] is True
        assert user_overrides["bucket_usage_stats_collection"] is False
        assert json.loads(connection.execute(sa.text(
            "SELECT feature_overrides FROM s3_connections WHERE id = 3"
        )).scalar_one()) == {}

        migration.downgrade()

        for table_name in tables:
            columns = {
                column["name"]
                for column in sa.inspect(connection).get_columns(table_name)
            }
            assert "feature_overrides" not in columns
            assert set(migration.FEATURE_COLUMNS[table_name]).issubset(columns)

        assert connection.execute(sa.text(
            "SELECT allow_bucket_quota_management, allow_activity_history, "
            "allow_manager_browser_data_access_for_all_admins FROM s3_accounts WHERE id = 1"
        )).one() == (1, None, 0)
        assert connection.execute(sa.text(
            "SELECT allow_access_key_management, allow_multisite_endpoint_switching, "
            "allow_bucket_usage_stats_collection FROM s3_users WHERE id = 2"
        )).one() == (1, None, 0)
        assert connection.execute(sa.text(
            "SELECT allow_activity_history FROM s3_connections WHERE id = 3"
        )).scalar_one() is None
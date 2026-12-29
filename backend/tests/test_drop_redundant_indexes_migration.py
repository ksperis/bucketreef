# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

from importlib import util
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
import sqlalchemy as sa


_PREVIOUS_REVISION = "0298_drop_healthcheck_dimensions"

_DROPPED_INDEXES = {
    "user_notifications": [
        "ix_user_notifications_user_id",
        "ix_user_notifications_s3_account_id",
        "ix_user_notifications_s3_user_id",
        "ix_user_notifications_notification_type",
    ],
    "webhook_deliveries": [
        "ix_webhook_deliveries_event_id",
        "ix_webhook_deliveries_event",
        "ix_webhook_deliveries_endpoint_id",
        "ix_webhook_deliveries_event_type",
        "ix_webhook_deliveries_status",
        "ix_webhook_deliveries_next_attempt_at",
        "ix_webhook_deliveries_created_at",
    ],
    "quota_alert_states": [
        "ix_quota_alert_states_storage_endpoint_id",
        "ix_quota_alert_states_s3_account_id",
        "ix_quota_alert_states_s3_user_id",
    ],
    "cost_usage_daily": ["ix_cost_usage_daily_storage_endpoint_id"],
    "cost_storage_daily": ["ix_cost_storage_daily_storage_endpoint_id"],
}


def _load_migration():
    migration_path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0299_drop_redundant_indexes.py"
    )
    spec = util.spec_from_file_location(
        "migration_0299_drop_redundant_indexes",
        migration_path,
    )
    assert spec and spec.loader
    migration = util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _index_names(connection, table_name: str) -> set[str]:
    return {
        index["name"]
        for index in sa.inspect(connection).get_indexes(table_name)
    }


def test_migration_drops_and_restores_redundant_indexes(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'drop-redundant-indexes.sqlite'}"
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    config.attributes["configure_logger"] = False
    config.attributes["database_url_override"] = database_url
    command.upgrade(config, _PREVIOUS_REVISION)
    engine = sa.create_engine(database_url)

    migration = _load_migration()
    with engine.begin() as connection:
        original_op = migration.op
        migration.op = Operations(MigrationContext.configure(connection))
        try:
            migration.upgrade()

            for table_name, index_names in _DROPPED_INDEXES.items():
                remaining = _index_names(connection, table_name)
                for index_name in index_names:
                    assert index_name not in remaining, f"{index_name} still present"

            # Load-bearing indexes must survive.
            assert "ix_user_notifications_user_created" in _index_names(connection, "user_notifications")
            assert "ix_user_notifications_user_read" in _index_names(connection, "user_notifications")
            assert "ix_user_notifications_subject_account" in _index_names(connection, "user_notifications")
            assert "ix_user_notifications_subject_s3_user" in _index_names(connection, "user_notifications")
            assert "ix_user_notifications_created_at" in _index_names(connection, "user_notifications")
            assert "ix_user_notifications_organization_id" in _index_names(connection, "user_notifications")
            assert "ix_user_notifications_storage_endpoint_id" in _index_names(connection, "user_notifications")
            assert "ix_webhook_deliveries_due" in _index_names(connection, "webhook_deliveries")
            assert "ix_webhook_deliveries_endpoint_created" in _index_names(connection, "webhook_deliveries")
            assert "ix_quota_alert_states_endpoint_account" in _index_names(connection, "quota_alert_states")
            assert "ix_quota_alert_states_endpoint_user" in _index_names(connection, "quota_alert_states")
            assert "ix_cost_usage_daily_day" in _index_names(connection, "cost_usage_daily")
            assert "ix_cost_usage_daily_s3_account_id" in _index_names(connection, "cost_usage_daily")
            assert "ix_cost_usage_daily_s3_user_id" in _index_names(connection, "cost_usage_daily")
            assert "ix_cost_storage_daily_day" in _index_names(connection, "cost_storage_daily")
            assert "ix_cost_storage_daily_s3_account_id" in _index_names(connection, "cost_storage_daily")
            assert "ix_cost_storage_daily_s3_user_id" in _index_names(connection, "cost_storage_daily")

            migration.downgrade()

            for table_name, index_names in _DROPPED_INDEXES.items():
                restored = _index_names(connection, table_name)
                for index_name in index_names:
                    assert index_name in restored, f"{index_name} not restored"
        finally:
            migration.op = original_op
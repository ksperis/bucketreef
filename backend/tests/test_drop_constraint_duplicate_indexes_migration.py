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


_PREVIOUS_REVISION = "0310_ui_assets_owner_referential_integrity"

# Load-bearing structures that must survive the drop.
_KEPT_PREFIX_INDEXES = {
    "ui_group_organization_admin_grants": "ix_ui_group_organization_admin_grants_group_id",
    "user_organization_admin_grants": "ix_user_organization_admin_grants_user_id",
}
_KEPT_UNIQUE_CONSTRAINTS = {
    "cost_endpoint_overrides": "uq_cost_endpoint_overrides_endpoint",
    "managed_private_accesses": "uq_managed_private_access_connection",
}
_KEPT_LOAD_BEARING_INDEXES = {
    "user_notifications": "ix_user_notifications_user_created",
    "webhook_deliveries": "ix_webhook_deliveries_due",
}


def _load_migration():
    migration_path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0311_drop_constraint_duplicate_indexes.py"
    )
    spec = util.spec_from_file_location(
        "migration_0311_drop_constraint_duplicate_indexes",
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


def _explain_details(connection, statement: str) -> str:
    rows = connection.exec_driver_sql(f"EXPLAIN QUERY PLAN {statement}").fetchall()
    return " ".join(str(row[3]) for row in rows)


def test_migration_drops_constraint_duplicates_and_restores_them(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'drop-constraint-duplicates.sqlite'}"
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    config.attributes["configure_logger"] = False
    config.attributes["database_url_override"] = database_url
    command.upgrade(config, _PREVIOUS_REVISION)
    engine = sa.create_engine(database_url)

    migration = _load_migration()
    dropped = migration._PRIMARY_KEY_DUPLICATES + migration._CONSTRAINT_DUPLICATES
    assert len(dropped) == 53
    with engine.begin() as connection:
        original_op = migration.op
        migration.op = Operations(MigrationContext.configure(connection))
        try:
            migration.upgrade()

            for table_name, index_name, _column in dropped:
                assert index_name not in _index_names(connection, table_name), (
                    f"{index_name} still present"
                )

            # Composite primary-key prefixes stay out of this cleanup.
            for table_name, index_name in _KEPT_PREFIX_INDEXES.items():
                assert index_name in _index_names(connection, table_name)
            # The duplicated unique constraints survive with their own indexes.
            for table_name, constraint_name in _KEPT_UNIQUE_CONSTRAINTS.items():
                names = {
                    constraint["name"]
                    for constraint in sa.inspect(connection).get_unique_constraints(table_name)
                }
                assert constraint_name in names
            for table_name, index_name in _KEPT_LOAD_BEARING_INDEXES.items():
                assert index_name in _index_names(connection, table_name)

            # Primary-key reads keep using the key itself.
            assert "rowid" in _explain_details(
                connection, "SELECT id FROM users WHERE id = 1"
            )
            # The managed-connection lookup keeps an index-backed search.
            managed_plan = _explain_details(
                connection,
                "SELECT id FROM managed_private_accesses WHERE s3_connection_id = 1",
            )
            assert "SEARCH managed_private_accesses" in managed_plan
            assert "USING" in managed_plan
            assert "SCAN managed_private_accesses" not in managed_plan
            # The override lookup and FK cascade scan path stay index-backed.
            override_plan = _explain_details(
                connection,
                "SELECT id FROM cost_endpoint_overrides WHERE storage_endpoint_id = 1",
            )
            assert "SEARCH cost_endpoint_overrides" in override_plan
            assert "USING" in override_plan
            assert "SCAN cost_endpoint_overrides" not in override_plan
            # The text primary-key login state lookup stays index-backed.
            state_plan = _explain_details(
                connection, "SELECT state FROM oidc_login_states WHERE state = 'x'"
            )
            assert "SEARCH oidc_login_states" in state_plan
            assert "USING" in state_plan
            assert "SCAN oidc_login_states" not in state_plan

            migration.downgrade()

            for table_name, index_name, _column in dropped:
                assert index_name in _index_names(connection, table_name), (
                    f"{index_name} not restored"
                )
        finally:
            migration.op = original_op
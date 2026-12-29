# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

from importlib import util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def _load_migration():
    path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0297_allocation_scopes.py"
    )
    spec = util.spec_from_file_location("migration_0297_allocation_scopes", path)
    assert spec and spec.loader
    migration = util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _seed_database(connection) -> None:
    metadata = sa.MetaData()
    endpoints = sa.Table(
        "storage_endpoints",
        metadata,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("zone_id", sa.String(), nullable=True),
        sa.Column("realm_id", sa.String(), nullable=True),
    )
    allocations = sa.Table(
        "storage_allocations",
        metadata,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("storage_endpoint_id", sa.Integer(), nullable=False),
        sa.Column("capacity_bytes", sa.BigInteger(), nullable=False),
    )
    metadata.create_all(connection.engine)
    connection.execute(endpoints.insert(), [
        {"id": 1, "zone_id": "zone-a", "realm_id": None},
        {"id": 2, "zone_id": "zone-b", "realm_id": "realm-one"},
    ])
    connection.execute(allocations.insert(), [
        {"id": 1, "organization_id": 10, "storage_endpoint_id": 1, "capacity_bytes": 100},
        {"id": 2, "organization_id": 11, "storage_endpoint_id": 2, "capacity_bytes": 200},
    ])


def test_allocation_scopes_backfill_constraints_and_downgrade(monkeypatch):
    engine = sa.create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        _seed_database(connection)
        migration = _load_migration()
        monkeypatch.setattr(
            migration, "op", Operations(MigrationContext.configure(connection)),
        )

        migration.upgrade()

        columns = {column["name"]: column for column in sa.inspect(connection).get_columns("storage_allocations")}
        assert columns["scope_kind"]["nullable"] is False
        assert columns["scope_key"]["nullable"] is False
        rows = connection.execute(sa.text(
            "SELECT id, scope_kind, scope_key FROM storage_allocations ORDER BY id"
        )).all()
        assert [(row.id, row.scope_kind, row.scope_key) for row in rows] == [
            (1, "zone", "zone-a"), (2, "realm", "realm-one"),
        ]

        with pytest.raises(sa.exc.IntegrityError):
            with connection.begin_nested():
                connection.execute(sa.text(
                    "INSERT INTO storage_allocations "
                    "(id, organization_id, storage_endpoint_id, capacity_bytes, scope_kind, scope_key) "
                    "VALUES (3, 11, 2, 50, 'realm', 'realm-one')"
                ))
        with pytest.raises(sa.exc.IntegrityError):
            with connection.begin_nested():
                connection.execute(sa.text(
                    "INSERT INTO storage_allocations "
                    "(id, organization_id, storage_endpoint_id, capacity_bytes, scope_kind, scope_key) "
                    "VALUES (4, 12, 2, 50, 'other', 'realm-one')"
                ))
        connection.execute(sa.text(
            "INSERT INTO storage_allocations "
            "(id, organization_id, storage_endpoint_id, capacity_bytes, scope_kind, scope_key) "
            "VALUES (5, 12, 1, 50, 'zone', 'zone-a')"
        ))

        migration.downgrade()

        remaining = {column["name"] for column in sa.inspect(connection).get_columns("storage_allocations")}
        assert "scope_kind" not in remaining
        assert "scope_key" not in remaining
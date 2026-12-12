# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from importlib import util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
import pytest
import sqlalchemy as sa


@pytest.fixture
def migration_db(monkeypatch):
    path = Path(__file__).parents[1] / "alembic/versions/0280_portal_quota_request_bytes.py"
    spec = util.spec_from_file_location("migration_0280", path)
    migration = util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite:///:memory:")
    metadata = sa.MetaData()
    requests = sa.Table(
        "portal_admin_requests", metadata,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("request_type", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("result", sa.JSON()),
    )
    with engine.begin() as connection:
        metadata.create_all(connection)
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
        yield migration, connection, requests
    engine.dispose()


def test_migration_preserves_request_history_and_exact_execution_target(migration_db):
    migration, connection, requests = migration_db
    historical_result = {"previous_quota_size_gb": 10, "target_quota_value": 0.1, "target_quota_bytes": 109951162777}
    rows = [
        ("pending", 12.5, "GiB", None),
        ("approved", 0.1, "TiB", historical_result),
        ("rejected", 0.00000001, "MiB", None),
    ]
    for request_id, (status, value, unit, result) in enumerate(rows, 1):
        connection.execute(requests.insert().values(
            id=request_id, request_type="account_quota_change", status=status,
            payload={"direction": "increase", "target_quota_value": value, "target_quota_unit": unit, "reason": "Capacity"},
            result=result,
        ))
    other = {"intent": "add", "target_email": "member@example.test"}
    connection.execute(requests.insert().values(id=4, request_type="portal_user_access", status="pending", payload=other))

    migration.upgrade()

    migrated = connection.execute(sa.select(requests).order_by(requests.c.id)).mappings().all()
    expected_bytes = [12 * 1024**3 + 512 * 1024**2, 109951162777, 0]
    for row, (status, _, unit, result), target in zip(migrated[:3], rows, expected_bytes):
        assert row["status"] == status
        assert row["result"] == result
        assert row["payload"] == {"direction": "increase", "target_quota_bytes": target, "target_quota_unit": unit, "reason": "Capacity"}
    assert migrated[3]["payload"] == other
    with pytest.raises(RuntimeError, match="pre-migration backup"):
        migration.downgrade()


@pytest.mark.parametrize("payload", [
    {}, {"target_quota_value": True, "target_quota_unit": "GiB"},
    {"target_quota_value": -1, "target_quota_unit": "GiB"},
    {"target_quota_value": 1, "target_quota_unit": "GB"},
])
def test_migration_identifies_invalid_legacy_request(migration_db, payload):
    migration, connection, requests = migration_db
    connection.execute(requests.insert().values(id=7, request_type="account_quota_change", status="pending", payload=payload))
    with pytest.raises(RuntimeError, match="Portal request 7"):
        migration.upgrade()

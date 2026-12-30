# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""The allocation endpoint link constraint blocks divergence and is enforced by SQL."""

from __future__ import annotations

import os
from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from app.db import Base, Organization, S3Account, StorageAllocation, StorageEndpoint
from sqlalchemy.orm import Session


_PRE_LINK_REVISION = "0306_canonical_user_emails"

_SEED_ORGANIZATION = (
    "INSERT INTO organizations (id, name, description, is_active, created_at, updated_at) "
    "VALUES (1, 'Research', NULL, 1, '2026-01-01 00:00:00', '2026-01-01 00:00:00')"
)
_SEED_ENDPOINT_A = (
    "INSERT INTO storage_endpoints (id, name, endpoint_url, provider, zone_id, created_at, updated_at, "
    "identity_namespace, features) "
    "VALUES (1, 'RGW a', 'https://a.example.test', 'ceph', 'zone-a', '2026-01-01 00:00:00', "
    "'2026-01-01 00:00:00', 'namespace-a', '{\"features\":{}}')"
)
_SEED_ENDPOINT_B = (
    "INSERT INTO storage_endpoints (id, name, endpoint_url, provider, zone_id, created_at, updated_at, "
    "identity_namespace, features) "
    "VALUES (2, 'RGW b', 'https://b.example.test', 'ceph', 'zone-b', '2026-01-01 00:00:00', "
    "'2026-01-01 00:00:00', 'namespace-b', '{\"features\":{}}')"
)
_SEED_ALLOCATION = (
    "INSERT INTO storage_allocations (id, organization_id, storage_endpoint_id, capacity_bytes, scope_kind, "
    "scope_key, reconciliation_required, created_at, updated_at) "
    "VALUES ({allocation_id}, 1, {endpoint_id}, 1000000, 'zone', 'zone-{zone}', 0, "
    "'2026-01-01 00:00:00', '2026-01-01 00:00:00')"
)
_SEED_ACCOUNT = (
    "INSERT INTO s3_accounts (id, name, rgw_account_id, rgw_user_uid, created_at, storage_endpoint_id, "
    "storage_allocation_id, allocated_quota_bytes) "
    "VALUES ({resource_id}, 'Account {resource_id}', 'RGW{resource_id:017d}', 'root-{resource_id}', "
    "'2026-01-01 00:00:00', {endpoint_id}, {allocation}, {quota})"
)
_SEED_S3_USER = (
    "INSERT INTO s3_users (id, name, rgw_user_uid, rgw_access_key, rgw_secret_key, created_at, "
    "storage_endpoint_id, storage_allocation_id, allocated_quota_bytes) "
    "VALUES ({resource_id}, 'User {resource_id}', 'user-{resource_id}', 'key-{resource_id}', "
    "'secret-{resource_id}', '2026-01-01 00:00:00', {endpoint_id}, {allocation}, {quota})"
)


def _alembic_config(database_url: str) -> Config:
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    config.attributes["configure_logger"] = False
    config.attributes["database_url_override"] = database_url
    return config


def _seed(engine, statements) -> None:
    with engine.begin() as connection:
        for statement in statements:
            connection.execute(sa.text(statement))


def _foreign_keys(engine, table: str) -> dict[tuple[tuple[str, ...], tuple[str, ...]], str]:
    inspector = sa.inspect(engine)
    return {
        (tuple(item["constrained_columns"]), tuple(item["referred_columns"])): str(item["name"])
        for item in inspector.get_foreign_keys(table)
    }


def _unique_constraints(engine, table: str) -> set[tuple[str, ...]]:
    return {tuple(item["column_names"]) for item in sa.inspect(engine).get_unique_constraints(table)}


def test_divergent_allocated_resources_block_the_upgrade(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'divergent.sqlite'}"
    config = _alembic_config(database_url)
    command.upgrade(config, _PRE_LINK_REVISION)
    engine = sa.create_engine(database_url)
    _seed(engine, [
        _SEED_ORGANIZATION, _SEED_ENDPOINT_A, _SEED_ENDPOINT_B,
        _SEED_ALLOCATION.format(allocation_id=1, endpoint_id=1, zone="a"),
        # Clean account on endpoint 1 with allocation 1 (endpoint 1).
        _SEED_ACCOUNT.format(resource_id=1, endpoint_id=1, allocation="1", quota="100"),
        # Divergent account: allocation 1 lives on endpoint 1, not on endpoint 2.
        _SEED_ACCOUNT.format(resource_id=2, endpoint_id=2, allocation="1", quota="100"),
        # Divergent RGW user: allocation 1 lives on endpoint 1, not on endpoint 2.
        _SEED_S3_USER.format(resource_id=3, endpoint_id=2, allocation="1", quota="100"),
    ])

    with pytest.raises(RuntimeError) as excinfo:
        command.upgrade(config, "head")

    message = str(excinfo.value)
    assert "diverge from their allocation endpoint" in message
    assert "account id 2 on endpoint 2 but allocation 1 lives on endpoint 1" in message
    assert "s3_user id 3 on endpoint 2 but allocation 1 lives on endpoint 1" in message
    # Nothing was re-pointed and the version stayed behind the blocked upgrade.
    with engine.connect() as connection:
        assert connection.scalar(sa.text("SELECT version_num FROM alembic_version")) == _PRE_LINK_REVISION
        assert connection.scalar(sa.text("SELECT storage_endpoint_id FROM s3_accounts WHERE id = 2")) == 2
        assert connection.scalar(sa.text("SELECT storage_endpoint_id FROM s3_users WHERE id = 3")) == 2
    engine.dispose()


def test_clean_upgrade_enforces_the_endpoint_link_in_sql(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'clean.sqlite'}"
    config = _alembic_config(database_url)
    command.upgrade(config, _PRE_LINK_REVISION)
    engine = sa.create_engine(database_url)
    _seed(engine, [
        _SEED_ORGANIZATION, _SEED_ENDPOINT_A, _SEED_ENDPOINT_B,
        _SEED_ALLOCATION.format(allocation_id=1, endpoint_id=1, zone="a"),
        _SEED_ALLOCATION.format(allocation_id=2, endpoint_id=2, zone="b"),
        # Allocated accounts and users, each on its allocation's endpoint.
        _SEED_ACCOUNT.format(resource_id=1, endpoint_id=1, allocation="1", quota="100"),
        _SEED_S3_USER.format(resource_id=2, endpoint_id=2, allocation="2", quota="200"),
        # Unmanaged resources keep any endpoint with no allocation.
        _SEED_ACCOUNT.format(resource_id=3, endpoint_id=2, allocation="NULL", quota="NULL"),
        _SEED_S3_USER.format(resource_id=4, endpoint_id=1, allocation="NULL", quota="NULL"),
    ])
    command.upgrade(config, "head")

    account_links = _foreign_keys(engine, "s3_accounts")
    user_links = _foreign_keys(engine, "s3_users")
    assert account_links[(("storage_endpoint_id", "storage_allocation_id"), ("storage_endpoint_id", "id"))] == "fk_s3_accounts_endpoint_allocation"
    assert user_links[(("storage_endpoint_id", "storage_allocation_id"), ("storage_endpoint_id", "id"))] == "fk_s3_users_endpoint_allocation"
    assert ("storage_endpoint_id", "id") in _unique_constraints(engine, "storage_allocations")

    # The link is enforced by SQL on every dialect: a divergent write fails.
    with engine.begin() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys = ON")
        with pytest.raises(sa.exc.IntegrityError):
            connection.execute(sa.text(
                "INSERT INTO s3_accounts (id, name, rgw_account_id, rgw_user_uid, created_at, "
                "storage_endpoint_id, storage_allocation_id, allocated_quota_bytes) "
                "VALUES (10, 'Divergent', 'RGW0000000000000010', 'root-10', '2026-01-01 00:00:00', 2, 1, 100)"
            ))
        with pytest.raises(sa.exc.IntegrityError):
            connection.execute(sa.text("UPDATE s3_accounts SET storage_endpoint_id = 2 WHERE id = 1"))
        with pytest.raises(sa.exc.IntegrityError):
            connection.execute(sa.text("UPDATE storage_allocations SET storage_endpoint_id = 2 WHERE id = 1"))
        # Unmanaged writes and detaches stay unconstrained.
        connection.execute(sa.text(
            "INSERT INTO s3_accounts (id, name, rgw_account_id, rgw_user_uid, created_at, "
            "storage_endpoint_id, storage_allocation_id, allocated_quota_bytes) "
            "VALUES (11, 'Unmanaged', 'RGW0000000000000011', 'root-11', '2026-01-01 00:00:00', 1, NULL, NULL)"
        ))
        connection.execute(sa.text(
            "UPDATE s3_accounts SET storage_allocation_id = NULL, allocated_quota_bytes = NULL WHERE id = 1"
        ))
    engine.dispose()


def test_downgrade_drops_the_endpoint_link(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'downgrade.sqlite'}"
    config = _alembic_config(database_url)
    command.upgrade(config, _PRE_LINK_REVISION)
    engine = sa.create_engine(database_url)
    _seed(engine, [
        _SEED_ORGANIZATION, _SEED_ENDPOINT_A,
        _SEED_ALLOCATION.format(allocation_id=1, endpoint_id=1, zone="a"),
    ])
    command.upgrade(config, "head")
    command.downgrade(config, _PRE_LINK_REVISION)

    assert all(
        constrained != ("storage_endpoint_id", "storage_allocation_id")
        for constrained in _foreign_keys(engine, "s3_accounts")
    )
    assert all(
        constrained != ("storage_endpoint_id", "storage_allocation_id")
        for constrained in _foreign_keys(engine, "s3_users")
    )
    assert ("storage_endpoint_id", "id") not in _unique_constraints(engine, "storage_allocations")
    engine.dispose()


@pytest.fixture
def postgres_endpoint_db():
    url = os.environ.get("POSTGRES_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set POSTGRES_TEST_DATABASE_URL to test the endpoint link on PostgreSQL")
    schema = f"bucketreef_endpoint_link_{uuid4().hex}"
    engine = sa.create_engine(url)
    with engine.begin() as connection:
        connection.execute(sa.text(f'CREATE SCHEMA "{schema}"'))
    scoped = sa.create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    try:
        Base.metadata.create_all(scoped)
        with Session(scoped) as db:
            yield db
    finally:
        scoped.dispose()
        with engine.begin() as connection:
            connection.execute(sa.text(f'DROP SCHEMA "{schema}" CASCADE'))
        engine.dispose()


def test_postgresql_rejects_divergent_endpoint_links(postgres_endpoint_db):
    db = postgres_endpoint_db
    organization = Organization(name="Endpoint link org")
    endpoint_a = StorageEndpoint(
        name="RGW a", endpoint_url="https://a.example.test", zone_id="zone-a",
        features='{"features":{"admin":{"enabled":true}}}',
    )
    endpoint_b = StorageEndpoint(
        name="RGW b", endpoint_url="https://b.example.test", zone_id="zone-b",
        features='{"features":{"admin":{"enabled":true}}}',
    )
    db.add_all([organization, endpoint_a, endpoint_b])
    db.flush()
    allocation = StorageAllocation(
        organization_id=organization.id, storage_endpoint_id=endpoint_a.id,
        capacity_bytes=1000000, scope_kind="zone", scope_key="zone-a",
    )
    db.add(allocation)
    db.flush()
    allocated = S3Account(
        name="Allocated", rgw_account_id="RGW00000000000000020", rgw_user_uid="root-20",
        storage_endpoint_id=endpoint_a.id, storage_allocation_id=allocation.id, allocated_quota_bytes=100,
    )
    unmanaged = S3Account(
        name="Unmanaged", rgw_account_id="RGW00000000000000021", rgw_user_uid="root-21",
        storage_endpoint_id=endpoint_b.id,
    )
    db.add_all([allocated, unmanaged])
    db.commit()

    # The composite link rejects a divergent endpoint on PostgreSQL exactly as
    # on SQLite, while the unmanaged account keeps any endpoint.
    divergent = S3Account(
        name="Divergent", rgw_account_id="RGW00000000000000022", rgw_user_uid="root-22",
        storage_endpoint_id=endpoint_b.id, storage_allocation_id=allocation.id, allocated_quota_bytes=100,
    )
    db.add(divergent)
    with pytest.raises(sa.exc.IntegrityError):
        db.flush()
    db.rollback()

    allocated.storage_endpoint_id = endpoint_b.id
    with pytest.raises(sa.exc.IntegrityError):
        db.flush()
    db.rollback()
    assert allocated.storage_endpoint_id == endpoint_a.id

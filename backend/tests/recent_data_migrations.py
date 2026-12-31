# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Versioned dataset and business assertions for the recent data migrations.

The four recent data transformations must preserve the same business outcome
on both database dialects:

- ``0300_unify_ui_assets``: user, group and storage-space image columns move
  into ``ui_assets`` without losing bytes, content types or timestamps.
- ``0301_feature_overrides_json``: tri-state ``allow_*`` columns become a
  ``feature_overrides`` JSON payload carrying real booleans.
- ``0302_derive_allocation_reservations``: stored reservations must agree
  with the derived ledger state; ambiguous rows block the upgrade.
- ``0303_allocation_operation_origin``: ``org:`` payload fingerprints split
  into the ``delegated`` flag and the bare fingerprint.

This module owns the seeded rows (real values at ``SEED_REVISION``) and the
assertions; each dialect's test only orchestrates the alembic steps. Boolean
seed values bind as Python ``True``/``False`` so PostgreSQL receives real
booleans and SQLite receives 1/0 through the same parameter.
"""
from __future__ import annotations

from datetime import UTC, datetime
import importlib.util
import json
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.db import StorageAllocationOperation
from app.models.organization import AllocationOperationOut


# Pinned schema version the dataset seeds: the revision immediately before the
# first transformation, so every legacy column still exists.
SEED_REVISION = "0299_drop_redundant_indexes"
ASSETS_REVISION = "0300_unify_ui_assets"
OVERRIDES_REVISION = "0301_feature_overrides_json"
RESERVATIONS_REVISION = "0302_derive_allocation_reservations"

USER_PNG = b"\x89PNG\r\n\x1a\nuser-avatar"
SPACE_PNG = b"\x89PNG\r\n\x1a\nspace-icon"

# Fixed source timestamps: the assertions pin the exact day the bytes carried.
_ASSET_USER_TIMESTAMP = datetime(2026, 1, 1, tzinfo=UTC)
_ASSET_GROUP_TIMESTAMP = datetime(2026, 1, 2, tzinfo=UTC)
_ASSET_SPACE_TIMESTAMP = datetime(2026, 1, 3, tzinfo=UTC)

# Storage space owner chain: the space belongs to an S3 account, which needs a
# storage endpoint. Ids stay disjoint from the other seeds so every seeder is
# independently usable and order-independent within one schema.
_ASSET_ENDPOINT_ID = 11
_SPACE_ACCOUNT_ID = 42

_LEGACY_USER_COLUMNS = {
    "avatar_preference",
    "avatar_image",
    "avatar_content_type",
    "avatar_updated_at",
}
_LEGACY_GROUP_COLUMNS = {
    "avatar_source",
    "avatar_icon",
    "avatar_image",
    "avatar_content_type",
    "avatar_updated_at",
}
_LEGACY_ICON_COLUMNS = {
    "icon_source",
    "icon_preset",
    "icon_image",
    "icon_content_type",
    "icon_updated_at",
}

# Tri-state feature overrides: legacy column value -> expected JSON payload.
# Absent key means inherit the platform policy; values must stay real JSON
# booleans for the `is True`/`is False` policy checks of the consumers.
FEATURE_OVERRIDES_SEED = {
    "s3_accounts": {
        1: {
            "allow_bucket_quota_management": True,
            "allow_activity_history": None,
            "allow_manager_browser_data_access_for_all_admins": False,
        },
    },
    "s3_users": {
        2: {
            "allow_access_key_management": True,
            "allow_bucket_usage_stats_collection": False,
            "allow_multisite_endpoint_switching": None,
        },
    },
    "s3_connections": {3: {}},
}
FEATURE_OVERRIDES_EXPECTED = {
    "s3_accounts": {
        1: {"bucket_quota_management": True, "manager_browser_data_access": False},
    },
    "s3_users": {
        2: {"ceph_s3_user_keys": True, "bucket_usage_stats_collection": False},
    },
    "s3_connections": {3: {}},
}

# (action, state, expected_bytes, target_bytes, reserved_bytes) — every row
# agrees with the 0302 derivation (state pending and positive delta, else 0).
ALLOCATION_OPERATIONS = [
    ("attach", "reserved", None, 100, 100),
    ("provision", "applying", None, 200, 200),
    ("quota", "uncertain", 100, 140, 40),
    ("quota", "uncertain", 100, 50, 0),
    ("delete", "applying", 100, None, 0),
    ("quota", "confirmed", 100, 200, 0),
    ("provision", "failed", None, 150, 0),
]
# (legacy request_fingerprint, delegated after 0303, fingerprint after 0303).
ALLOCATION_FINGERPRINTS = [
    (None, False, None),
    ("org:" + "a" * 60, True, "a" * 60),
    ("org:", True, None),
    (None, False, None),
    ("org:", True, None),
    (None, False, None),
    ("b" * 64, False, "b" * 64),
]
EXPECTED_RESERVATIONS = [reserved for _, _, _, _, reserved in ALLOCATION_OPERATIONS]


def _insert(connection, table_name, **values):
    metadata = sa.MetaData()
    table = sa.Table(table_name, metadata, autoload_with=connection)
    connection.execute(table.insert().values(**values))


def seed_ui_asset_sources(connection) -> None:
    """Seed the legacy avatar/icon rows at SEED_REVISION (FK-consistent)."""
    _insert(
        connection, "storage_endpoints", id=_ASSET_ENDPOINT_ID, name="Asset endpoint",
        endpoint_url="https://assets.example.test", provider="ceph",
        identity_namespace="a" * 32, features={},
        created_at=sa.func.current_timestamp(), updated_at=sa.func.current_timestamp(),
    )
    _insert(
        connection, "s3_accounts", id=_SPACE_ACCOUNT_ID, name="Space owner",
        rgw_account_id="RGW-SPACE-OWNER", rgw_user_uid="space-owner",
        storage_endpoint_id=_ASSET_ENDPOINT_ID, created_at=sa.func.current_timestamp(),
    )
    # Uploaded avatar with bytes, then a plain user whose asset backfills auto.
    _insert(
        connection, "users", id=1, email="asset-user@example.com", is_active=True,
        avatar_preference="uploaded", avatar_image=USER_PNG, avatar_content_type="image/png",
        avatar_updated_at=_ASSET_USER_TIMESTAMP,
    )
    _insert(connection, "users", id=2, email="plain-user@example.com", is_active=True)
    _insert(
        connection, "ui_groups", id=901, name="Research Operators",
        created_at=_ASSET_GROUP_TIMESTAMP, updated_at=_ASSET_GROUP_TIMESTAMP,
        avatar_source="preset", avatar_icon="academic", avatar_image=None,
        avatar_content_type=None, avatar_updated_at=_ASSET_GROUP_TIMESTAMP,
    )
    _insert(
        connection, "portal_storage_space_metadata", id=901, account_id=_SPACE_ACCOUNT_ID,
        bucket_name="research-data", visibility="shared", share_scope="restricted",
        created_at=_ASSET_SPACE_TIMESTAMP, updated_at=_ASSET_SPACE_TIMESTAMP,
        icon_source="uploaded", icon_preset="bucket", icon_image=SPACE_PNG,
        icon_content_type="image/png", icon_updated_at=_ASSET_SPACE_TIMESTAMP,
    )


def seed_feature_override_sources(connection) -> None:
    """Seed the tri-state allow_* rows at SEED_REVISION (FK-consistent)."""
    _insert(
        connection, "storage_endpoints", id=21, name="Overrides endpoint",
        endpoint_url="https://overrides.example.test", provider="ceph",
        identity_namespace="b" * 32, features={},
        created_at=sa.func.current_timestamp(), updated_at=sa.func.current_timestamp(),
    )
    _insert(connection, "users", id=3, email="override-owner@example.com", is_active=True)
    flags = FEATURE_OVERRIDES_SEED["s3_accounts"][1]
    _insert(
        connection, "s3_accounts", id=1, name="Override account",
        rgw_account_id="RGW-OVERRIDE", rgw_user_uid="override-account",
        storage_endpoint_id=21, created_at=sa.func.current_timestamp(), **flags,
    )
    flags = FEATURE_OVERRIDES_SEED["s3_users"][2]
    _insert(
        connection, "s3_users", id=2, name="Override user", rgw_user_uid="override-user",
        rgw_access_key="OVERRIDE-AK", rgw_secret_key="OVERRIDE-SK",
        storage_endpoint_id=21, created_at=sa.func.current_timestamp(), **flags,
    )
    _insert(
        connection, "s3_connections", id=3, name="Override connection",
        created_by_user_id=3, storage_endpoint_id=21,
        access_key_id="OVERRIDE-CONN-AK",
        secret_access_key="OVERRIDE-CONN-SK",
        created_at=sa.func.current_timestamp(), updated_at=sa.func.current_timestamp(),
    )


def seed_allocation_operations(connection) -> None:
    """Seed the allocation ledger at SEED_REVISION (FK-consistent)."""
    _insert(
        connection, "storage_endpoints", id=1, name="Ceph",
        endpoint_url="https://ceph.example.test", provider="ceph",
        identity_namespace="c" * 32, features={},
        created_at=sa.func.current_timestamp(), updated_at=sa.func.current_timestamp(),
    )
    _insert(
        connection, "organizations", id=1, name="Allocation test", is_active=True,
        created_at=sa.func.current_timestamp(), updated_at=sa.func.current_timestamp(),
    )
    _insert(
        connection, "storage_allocations", id=1, organization_id=1, storage_endpoint_id=1,
        scope_kind="zone", scope_key="zone-a", capacity_bytes=1000,
        created_at=sa.func.current_timestamp(), updated_at=sa.func.current_timestamp(),
    )
    for index, ((action, state, expected, target, _reserved), (legacy, _, _)) in enumerate(
        zip(ALLOCATION_OPERATIONS, ALLOCATION_FINGERPRINTS, strict=True), 1
    ):
        _insert(
            connection, "storage_allocation_operations",
            id=f"00000000-0000-0000-0000-{index:012d}",
            allocation_id=1, action=action, state=state, expected_bytes=expected,
            target_bytes=target, reserved_bytes=_reserved, request_fingerprint=legacy,
            resource_kind="s3_user", rgw_identifier=f"user-{index}", rgw_tenant="",
            created_at=sa.func.current_timestamp(), updated_at=sa.func.current_timestamp(),
        )


def seed_recent_data_rows(connection) -> None:
    """Seed every recent-transformation source row in one FK-consistent pass."""
    seed_ui_asset_sources(connection)
    seed_feature_override_sources(connection)
    seed_allocation_operations(connection)


def _asset_row(connection, owner_kind, owner_id, asset_kind):
    return connection.execute(
        sa.text(
            "SELECT source, preset, content, content_type, updated_at, created_at "
            "FROM ui_assets "
            "WHERE owner_kind = :owner_kind AND owner_id = :owner_id AND asset_kind = :asset_kind"
        ),
        {"owner_kind": owner_kind, "owner_id": owner_id, "asset_kind": asset_kind},
    ).one_or_none()


def _column_names(connection, table_name):
    return {column["name"] for column in sa.inspect(connection).get_columns(table_name)}


def _check_constraint_names(connection, table_name):
    return {
        constraint["name"]
        for constraint in sa.inspect(connection).get_check_constraints(table_name)
    }


def assert_ui_assets_backfilled(connection) -> None:
    """0300 upgrade: bytes, domains and timestamps survive; legacy columns go."""
    user_asset = _asset_row(connection, "user", 1, "avatar")
    assert user_asset is not None
    assert user_asset.source == "uploaded"
    assert user_asset.preset is None
    assert bytes(user_asset.content) == USER_PNG
    assert user_asset.content_type == "image/png"
    assert str(user_asset.updated_at).startswith("2026-01-01")
    assert str(user_asset.created_at).startswith("2026-01-01")

    plain_asset = _asset_row(connection, "user", 2, "avatar")
    assert plain_asset is not None
    assert plain_asset.source == "auto"
    assert plain_asset.content is None
    assert plain_asset.content_type is None

    group_asset = _asset_row(connection, "ui_group", 901, "avatar")
    assert group_asset is not None
    assert group_asset.source == "preset"
    assert group_asset.preset == "academic"
    assert group_asset.content is None

    space_asset = _asset_row(connection, "storage_space", 901, "icon")
    assert space_asset is not None
    assert space_asset.source == "uploaded"
    assert bytes(space_asset.content) == SPACE_PNG
    assert space_asset.content_type == "image/png"

    assert not (_LEGACY_USER_COLUMNS & _column_names(connection, "users"))
    assert not (_LEGACY_GROUP_COLUMNS & _column_names(connection, "ui_groups"))
    assert not (_LEGACY_ICON_COLUMNS & _column_names(connection, "portal_storage_space_metadata"))

    asset_checks = _check_constraint_names(connection, "ui_assets")
    assert {
        "ck_ui_assets_owner_kind",
        "ck_ui_assets_asset_kind",
        "ck_ui_assets_source",
        "ck_ui_assets_preset",
        "ck_ui_assets_content_type",
    } <= asset_checks
    assert "ck_users_avatar_preference" not in _check_constraint_names(connection, "users")
    icon_checks = _check_constraint_names(connection, "portal_storage_space_metadata")
    assert not {
        "ck_portal_storage_space_metadata_icon_source",
        "ck_portal_storage_space_metadata_icon_preset",
        "ck_portal_storage_space_metadata_icon_content_type",
    } & icon_checks


def assert_ui_assets_restored(connection) -> None:
    """0300 downgrade: legacy columns come back carrying the original values."""
    assert _LEGACY_USER_COLUMNS <= _column_names(connection, "users")
    assert _LEGACY_GROUP_COLUMNS <= _column_names(connection, "ui_groups")
    assert _LEGACY_ICON_COLUMNS <= _column_names(connection, "portal_storage_space_metadata")
    assert "ck_users_avatar_preference" in _check_constraint_names(connection, "users")
    assert {
        "ck_portal_storage_space_metadata_icon_source",
        "ck_portal_storage_space_metadata_icon_preset",
        "ck_portal_storage_space_metadata_icon_content_type",
    } <= _check_constraint_names(connection, "portal_storage_space_metadata")

    restored_user = connection.execute(
        sa.text(
            "SELECT avatar_preference, avatar_image, avatar_content_type, avatar_updated_at "
            "FROM users WHERE id = 1"
        )
    ).one()
    assert restored_user[0] == "uploaded"
    assert bytes(restored_user[1]) == USER_PNG
    assert restored_user[2] == "image/png"
    assert str(restored_user[3]).startswith("2026-01-01")

    restored_group = connection.execute(
        sa.text(
            "SELECT avatar_source, avatar_icon, avatar_image, avatar_content_type "
            "FROM ui_groups WHERE id = 901"
        )
    ).one()
    assert restored_group == ("preset", "academic", None, None)

    restored_space = connection.execute(
        sa.text(
            "SELECT icon_source, icon_preset, icon_image, icon_content_type "
            "FROM portal_storage_space_metadata WHERE id = 901"
        )
    ).one()
    assert restored_space[0] == "uploaded"
    assert restored_space[1] == "bucket"
    assert bytes(restored_space[2]) == SPACE_PNG
    assert restored_space[3] == "image/png"

    inspector = sa.inspect(connection)
    assert "ui_assets" not in inspector.get_table_names()


def assert_ui_assets_preserved_at_head(connection) -> None:
    """0310 replaced owner pairs with concrete keys; the bytes must survive."""
    for column, owner_id, asset_kind, content in (
        ("owner_user_id", 1, "avatar", USER_PNG),
        ("owner_user_id", 2, "avatar", None),
        ("owner_ui_group_id", 901, "avatar", None),
        ("owner_storage_space_id", 901, "icon", SPACE_PNG),
    ):
        row = connection.execute(
            sa.text(
                f"SELECT source, content, content_type FROM ui_assets "
                f"WHERE {column} = :owner_id AND asset_kind = :asset_kind"
            ),
            {"owner_id": owner_id, "asset_kind": asset_kind},
        ).one()
        assert row.content_type == ("image/png" if content is not None else None)
        if content is None:
            assert row.content is None
        else:
            assert bytes(row.content) == content


def _load_json(raw):
    # SQLite hands back the serialized text; PostgreSQL the parsed payload.
    return raw if isinstance(raw, dict) else json.loads(raw)


def _feature_columns():
    """The migration's own column map: the single source for legacy names."""
    path = Path(__file__).resolve().parents[1] / "alembic/versions/0301_feature_overrides_json.py"
    spec = importlib.util.spec_from_file_location("feature_overrides_json_migration", path)
    assert spec and spec.loader
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration.FEATURE_COLUMNS


def assert_feature_overrides_backfilled(connection) -> None:
    """0301 upgrade: real JSON booleans, legacy columns dropped."""
    legacy_columns = _feature_columns()
    for table_name in FEATURE_OVERRIDES_SEED:
        columns = _column_names(connection, table_name)
        assert "feature_overrides" in columns
        assert columns.isdisjoint(legacy_columns[table_name])
        for row_id in FEATURE_OVERRIDES_SEED[table_name]:
            raw = connection.execute(
                sa.text(f"SELECT feature_overrides FROM {table_name} WHERE id = :id"),
                {"id": row_id},
            ).scalar_one()
            overrides = _load_json(raw)
            expected = FEATURE_OVERRIDES_EXPECTED[table_name][row_id]
            assert overrides == expected
            for value in overrides.values():
                # The policy consumers use `is True`/`is False` identity checks.
                assert value is True or value is False


def assert_feature_overrides_restored(connection) -> None:
    """0301 downgrade: tri-state columns return with their original values."""
    legacy_columns = _feature_columns()
    for table_name, rows in FEATURE_OVERRIDES_SEED.items():
        columns = _column_names(connection, table_name)
        assert "feature_overrides" not in columns
        assert set(legacy_columns[table_name]) <= columns
        for row_id, flags in rows.items():
            if not flags:
                continue
            selected = ", ".join(flags)
            row = connection.execute(
                sa.text(f"SELECT {selected} FROM {table_name} WHERE id = :id"),
                {"id": row_id},
            ).one()
            # SQLite reads Boolean columns as ints; compare tri-state values.
            assert tuple(
                None if value is None else bool(value) for value in tuple(row)
            ) == tuple(flags.values())


def break_allocation_reservation(connection) -> None:
    """Make the reserved row disagree with the derived ledger state."""
    connection.execute(sa.text(
        "UPDATE storage_allocation_operations SET reserved_bytes = 101 WHERE state = 'reserved'"
    ))


def repair_allocation_reservation(connection) -> None:
    connection.execute(sa.text(
        "UPDATE storage_allocation_operations SET reserved_bytes = 100 WHERE state = 'reserved'"
    ))


def assert_allocations_migrated(connection) -> None:
    """0302/0303 upgrade: reservations preserved, origin split from payload."""
    assert "reserved_bytes" not in {
        column["name"] for column in sa.inspect(connection).get_columns("storage_allocation_operations")
    }
    with Session(bind=connection) as db:
        records = list(db.scalars(sa.select(StorageAllocationOperation).order_by(StorageAllocationOperation.id)))
        assert [AllocationOperationOut.model_validate(row).reserved_bytes for row in records] == EXPECTED_RESERVATIONS
        assert [(row.delegated, row.request_fingerprint) for row in records] == [
            (delegated, fingerprint) for _, delegated, fingerprint in ALLOCATION_FINGERPRINTS
        ]


def assert_allocations_restored(connection) -> None:
    """0302/0303 downgrade: stored reservations and org: payloads return."""
    rows = connection.execute(sa.text(
        "SELECT action, state, expected_bytes, target_bytes, reserved_bytes, request_fingerprint "
        "FROM storage_allocation_operations ORDER BY id"
    )).all()
    assert rows == [
        (*operation, legacy)
        for operation, (legacy, _, _) in zip(ALLOCATION_OPERATIONS, ALLOCATION_FINGERPRINTS, strict=True)
    ]
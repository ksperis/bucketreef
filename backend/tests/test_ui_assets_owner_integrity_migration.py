# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""UI asset owners become exclusive concrete foreign keys with cascades."""

from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import (
    PortalStorageSpaceMetadata,
    S3Account,
    StorageEndpoint,
    UiAsset,
    UiGroup,
    User,
)


_PRE_INTEGRITY_REVISION = "0309_bucket_migration_historical_archive"
_ASSET_PNG = b"\x89PNG\r\n\x1a\nasset-bytes"
_SEED_TIMESTAMP = "2026-01-01 00:00:00"


def _alembic_config(database_url: str) -> Config:
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    config.attributes["configure_logger"] = False
    config.attributes["database_url_override"] = database_url
    return config


def _fk_engine(database_url: str) -> sa.Engine:
    """Engine with the same SQLite foreign-key enforcement as the app."""
    engine = sa.create_engine(database_url)

    @sa.event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _record):
        dbapi_connection.execute("PRAGMA foreign_keys = ON")

    return engine


def _clear_backfilled_assets(engine) -> None:
    """Drop the default group avatar 0300 backfilled so fixtures stay exact."""
    with engine.begin() as connection:
        connection.execute(sa.text("DELETE FROM ui_assets"))


def _seed_owners(engine) -> dict[str, int]:
    with Session(engine) as db:
        endpoint = StorageEndpoint(name="rgw", endpoint_url="https://rgw.example.test")
        account = S3Account(
            name="acct",
            rgw_account_id="acct-1",
            rgw_user_uid="rgwuser1",
            storage_endpoint=endpoint,
        )
        user = User(email="owner@example.test")
        group = UiGroup(name="owners")
        db.add_all([endpoint, account, user, group])
        db.flush()
        # Private spaces require an owning user (ck_..._private_owner).
        space = PortalStorageSpaceMetadata(
            account_id=account.id,
            bucket_name="space-1",
            owner_user_id=user.id,
        )
        db.add(space)
        db.commit()
        return {
            "user": int(user.id),
            "group": int(group.id),
            "space": int(space.id),
            "account": int(account.id),
        }


def _seed_assets(engine, owners: dict[str, int]) -> None:
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO ui_assets (owner_kind, owner_id, asset_kind, source, preset, "
                "content, content_type, updated_at, created_at) "
                "VALUES (:owner_kind, :owner_id, :asset_kind, 'uploaded', :preset, :content, "
                "'image/png', :updated_at, :created_at)"
            ),
            [
                {
                    "owner_kind": "user",
                    "owner_id": owners["user"],
                    "asset_kind": "avatar",
                    "preset": None,
                    "content": _ASSET_PNG,
                    "updated_at": _SEED_TIMESTAMP,
                    "created_at": _SEED_TIMESTAMP,
                },
                {
                    "owner_kind": "ui_group",
                    "owner_id": owners["group"],
                    "asset_kind": "avatar",
                    "preset": None,
                    "content": None,
                    "updated_at": _SEED_TIMESTAMP,
                    "created_at": _SEED_TIMESTAMP,
                },
                {
                    "owner_kind": "storage_space",
                    "owner_id": owners["space"],
                    "asset_kind": "icon",
                    "preset": "bucket",
                    "content": _ASSET_PNG,
                    "updated_at": _SEED_TIMESTAMP,
                    "created_at": _SEED_TIMESTAMP,
                },
            ],
        )


def _asset_row(engine, owner_column: str, owner_id: int):
    with engine.connect() as connection:
        return connection.execute(
            sa.text(
                f"SELECT asset_kind, source, preset, content, content_type, updated_at, created_at "
                f"FROM ui_assets WHERE {owner_column} = :owner_id"
            ),
            {"owner_id": owner_id},
        ).mappings().one()


def test_head_converts_owners_and_enforces_the_asset_contract(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'integrity.sqlite'}"
    config = _alembic_config(database_url)
    command.upgrade(config, _PRE_INTEGRITY_REVISION)
    engine = _fk_engine(database_url)
    try:
        _clear_backfilled_assets(engine)
        owners = _seed_owners(engine)
        _seed_assets(engine, owners)

        command.upgrade(config, "head")

        columns = {column["name"] for column in sa.inspect(engine).get_columns("ui_assets")}
        assert "owner_kind" not in columns
        assert "owner_id" not in columns
        assert {"owner_user_id", "owner_ui_group_id", "owner_storage_space_id"} <= columns

        constraint_names = {
            item["name"]
            for item in sa.inspect(engine).get_check_constraints("ui_assets")
        } | {item["name"] for item in sa.inspect(engine).get_unique_constraints("ui_assets")}
        foreign_keys = {
            item["name"] for item in sa.inspect(engine).get_foreign_keys("ui_assets")
        }
        assert "ck_ui_assets_owner_single" in constraint_names
        assert "ck_ui_assets_owner_asset_pair" in constraint_names
        assert "uq_ui_assets_owner_user" in constraint_names
        assert "uq_ui_assets_owner_ui_group" in constraint_names
        assert "uq_ui_assets_owner_storage_space" in constraint_names
        assert "ck_ui_assets_owner_kind" not in constraint_names
        assert "uq_ui_assets_owner_asset" not in constraint_names
        assert {
            "fk_ui_assets_owner_user_id",
            "fk_ui_assets_owner_ui_group_id",
            "fk_ui_assets_owner_storage_space_id",
        } <= foreign_keys

        # Identity, image and preferences survive the conversion untouched.
        user_row = _asset_row(engine, "owner_user_id", owners["user"])
        assert user_row["asset_kind"] == "avatar"
        assert user_row["source"] == "uploaded"
        assert bytes(user_row["content"]) == _ASSET_PNG
        assert user_row["content_type"] == "image/png"
        assert user_row["updated_at"] == _SEED_TIMESTAMP
        group_row = _asset_row(engine, "owner_ui_group_id", owners["group"])
        assert group_row["asset_kind"] == "avatar"
        space_row = _asset_row(engine, "owner_storage_space_id", owners["space"])
        assert space_row["asset_kind"] == "icon"
        assert space_row["preset"] == "bucket"

        with Session(engine) as db:
            assets = db.scalars(sa.select(UiAsset)).all()
            assert {row.asset_kind for row in assets} == {"avatar", "icon"}
            user_assets = db.scalars(
                sa.select(UiAsset).where(UiAsset.owner_user_id == owners["user"])
            ).all()
            assert len(user_assets) == 1
            assert user_assets[0].asset_kind == "avatar"

        # The owner pair and one-asset-per-owner contract are enforced.
        with pytest.raises(IntegrityError):
            with engine.begin() as connection:
                connection.execute(
                    sa.text(
                        "INSERT INTO ui_assets (owner_user_id, asset_kind, source, created_at) "
                        "VALUES (424242, 'avatar', 'auto', :created_at)"
                    ),
                    {"created_at": _SEED_TIMESTAMP},
                )
        with pytest.raises(IntegrityError):
            with engine.begin() as connection:
                connection.execute(
                    sa.text(
                        "INSERT INTO ui_assets (owner_user_id, asset_kind, source, created_at) "
                        "VALUES (:owner_id, 'icon', 'auto', :created_at)"
                    ),
                    {"owner_id": owners["user"], "created_at": _SEED_TIMESTAMP},
                )
        with pytest.raises(IntegrityError):
            with engine.begin() as connection:
                connection.execute(
                    sa.text(
                        "INSERT INTO ui_assets (owner_user_id, asset_kind, source, created_at) "
                        "VALUES (:owner_id, 'avatar', 'auto', :created_at)"
                    ),
                    {"owner_id": owners["user"], "created_at": _SEED_TIMESTAMP},
                )
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("owner_kind", "owner_id", "asset_kind"),
    [
        ("user", 4242, "avatar"),
        ("ui_group", 4242, "avatar"),
        ("storage_space", 4242, "icon"),
    ],
)
def test_head_blocks_orphaned_assets(tmp_path, owner_kind, owner_id, asset_kind):
    database_url = f"sqlite:///{tmp_path / 'orphan.sqlite'}"
    config = _alembic_config(database_url)
    command.upgrade(config, _PRE_INTEGRITY_REVISION)
    engine = _fk_engine(database_url)
    try:
        _clear_backfilled_assets(engine)
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "INSERT INTO ui_assets (owner_kind, owner_id, asset_kind, source, created_at) "
                    "VALUES (:owner_kind, :owner_id, :asset_kind, 'auto', :created_at)"
                ),
                {
                    "owner_kind": owner_kind,
                    "owner_id": owner_id,
                    "asset_kind": asset_kind,
                    "created_at": _SEED_TIMESTAMP,
                },
            )
            asset_id = connection.scalar(sa.text("SELECT id FROM ui_assets"))

        with pytest.raises(RuntimeError) as excinfo:
            command.upgrade(config, "head")

        assert "UI assets must be resolved before adding owner referential integrity" in str(
            excinfo.value
        )
        assert f"asset {asset_id} references a missing {owner_kind} {owner_id}" in str(
            excinfo.value
        )
        with engine.connect() as connection:
            assert connection.scalar(sa.text("SELECT version_num FROM alembic_version")) == (
                _PRE_INTEGRITY_REVISION
            )
            blocked_columns = {
                column["name"]
                for column in sa.inspect(connection).get_columns("ui_assets")
            }
            assert "owner_user_id" not in blocked_columns
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("owner_kind", "asset_kind"),
    [
        ("user", "icon"),
        ("ui_group", "icon"),
        ("storage_space", "avatar"),
    ],
)
def test_head_blocks_inconsistently_paired_assets(tmp_path, owner_kind, asset_kind):
    database_url = f"sqlite:///{tmp_path / 'paired.sqlite'}"
    config = _alembic_config(database_url)
    command.upgrade(config, _PRE_INTEGRITY_REVISION)
    engine = _fk_engine(database_url)
    try:
        _clear_backfilled_assets(engine)
        owners = _seed_owners(engine)
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "INSERT INTO ui_assets (owner_kind, owner_id, asset_kind, source, created_at) "
                    "VALUES (:owner_kind, :owner_id, :asset_kind, 'auto', :created_at)"
                ),
                {
                    "owner_kind": owner_kind,
                    "owner_id": owners[
                        {"user": "user", "ui_group": "group", "storage_space": "space"}[owner_kind]
                    ],
                    "asset_kind": asset_kind,
                    "created_at": _SEED_TIMESTAMP,
                },
            )
            asset_id = connection.scalar(sa.text("SELECT id FROM ui_assets"))

        with pytest.raises(RuntimeError) as excinfo:
            command.upgrade(config, "head")

        assert "UI assets must be resolved before adding owner referential integrity" in str(
            excinfo.value
        )
        assert f"asset {asset_id} pairs {owner_kind} with {asset_kind}" in str(excinfo.value)
    finally:
        engine.dispose()


def test_head_cascades_assets_with_every_owner(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'cascade.sqlite'}"
    config = _alembic_config(database_url)
    command.upgrade(config, _PRE_INTEGRITY_REVISION)
    engine = _fk_engine(database_url)
    try:
        _clear_backfilled_assets(engine)
        owners = _seed_owners(engine)
        _seed_assets(engine, owners)
        command.upgrade(config, "head")

        def remaining_assets() -> int:
            with engine.connect() as connection:
                return connection.scalar(sa.text("SELECT COUNT(*) FROM ui_assets"))

        assert remaining_assets() == 3

        # SQL-side deletion cascades through every concrete owner.
        with engine.begin() as connection:
            connection.execute(
                sa.text("DELETE FROM ui_groups WHERE id = :id"), {"id": owners["group"]}
            )
        assert remaining_assets() == 2
        with engine.begin() as connection:
            connection.execute(
                sa.text("DELETE FROM portal_storage_space_metadata WHERE id = :id"),
                {"id": owners["space"]},
            )
        assert remaining_assets() == 1
        with engine.begin() as connection:
            connection.execute(
                sa.text("DELETE FROM s3_accounts WHERE id = :id"), {"id": owners["account"]}
            )
        # The remaining asset belongs to the seeded owner user, whose account
        # deletion never reached: users outlive accounts.
        assert remaining_assets() == 1

        # The ORM deletion path used by the services cascades the same way.
        with Session(engine) as db:
            target = db.get(User, owners["user"])
            assert target is not None
            db.delete(target)
            db.commit()
        with engine.connect() as connection:
            assert connection.scalar(
                sa.text("SELECT COUNT(*) FROM ui_assets WHERE owner_user_id = :id"),
                {"id": owners["user"]},
            ) == 0
        assert remaining_assets() == 0
    finally:
        engine.dispose()


def test_head_sqlite_id_reuse_leaves_no_stale_assets(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'reuse.sqlite'}"
    config = _alembic_config(database_url)
    command.upgrade(config, _PRE_INTEGRITY_REVISION)
    engine = _fk_engine(database_url)
    try:
        _clear_backfilled_assets(engine)
        with Session(engine) as db:
            first = User(email="first@example.test")
            db.add(first)
            db.commit()
            first_id = int(first.id)
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "INSERT INTO ui_assets (owner_kind, owner_id, asset_kind, source, created_at) "
                    "VALUES ('user', :owner_id, 'avatar', 'auto', :created_at)"
                ),
                {"owner_id": first_id, "created_at": _SEED_TIMESTAMP},
            )
        command.upgrade(config, "head")

        with engine.begin() as connection:
            connection.execute(
                sa.text("DELETE FROM users WHERE id = :id"), {"id": first_id}
            )
        with Session(engine) as db:
            reused = User(email="reused@example.test")
            db.add(reused)
            db.commit()
            assert int(reused.id) == first_id
        with engine.connect() as connection:
            assert connection.scalar(
                sa.text("SELECT COUNT(*) FROM ui_assets WHERE owner_user_id = :id"),
                {"id": first_id},
            ) == 0
    finally:
        engine.dispose()


def test_downgrade_restores_the_loose_owner_pair(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'downgrade.sqlite'}"
    config = _alembic_config(database_url)
    command.upgrade(config, _PRE_INTEGRITY_REVISION)
    engine = _fk_engine(database_url)
    try:
        _clear_backfilled_assets(engine)
        owners = _seed_owners(engine)
        _seed_assets(engine, owners)
        command.upgrade(config, "head")
        command.downgrade(config, _PRE_INTEGRITY_REVISION)

        columns = {column["name"] for column in sa.inspect(engine).get_columns("ui_assets")}
        assert "owner_kind" in columns
        assert "owner_id" in columns
        assert "owner_user_id" not in columns
        assert "owner_ui_group_id" not in columns
        assert "owner_storage_space_id" not in columns
        constraint_names = {
            item["name"]
            for item in sa.inspect(engine).get_check_constraints("ui_assets")
        } | {item["name"] for item in sa.inspect(engine).get_unique_constraints("ui_assets")}
        assert "uq_ui_assets_owner_asset" in constraint_names
        assert "ck_ui_assets_owner_kind" in constraint_names
        assert "ck_ui_assets_owner_single" not in constraint_names
        with engine.connect() as connection:
            pairs = dict(
                connection.execute(
                    sa.text("SELECT owner_kind || ':' || owner_id, asset_kind FROM ui_assets ORDER BY id")
                ).all()
            )
        assert pairs == {
            f"user:{owners['user']}": "avatar",
            f"ui_group:{owners['group']}": "avatar",
            f"storage_space:{owners['space']}": "icon",
        }
    finally:
        engine.dispose()
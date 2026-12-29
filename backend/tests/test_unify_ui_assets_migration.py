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


_PREVIOUS_REVISION = "0299_drop_redundant_indexes"

_USER_PNG = b"\x89PNG\r\n\x1a\nuser-avatar"
_GROUP_PNG = b"\x89PNG\r\n\x1a\ngroup-avatar"
_SPACE_PNG = b"\x89PNG\r\n\x1a\nspace-icon"

_LEGACY_USERS_COLUMNS = {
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


def _load_migration():
    migration_path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0300_unify_ui_assets.py"
    )
    spec = util.spec_from_file_location(
        "migration_0300_unify_ui_assets",
        migration_path,
    )
    assert spec and spec.loader
    migration = util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _column_names(connection, table_name: str) -> set[str]:
    return {column["name"] for column in sa.inspect(connection).get_columns(table_name)}


def _check_constraint_names(connection, table_name: str) -> set[str]:
    return {
        constraint["name"]
        for constraint in sa.inspect(connection).get_check_constraints(table_name)
    }


def _asset_row(connection, owner_kind: str, owner_id: int, asset_kind: str):
    return connection.execute(
        sa.text(
            "SELECT source, preset, content, content_type, updated_at, created_at "
            "FROM ui_assets "
            "WHERE owner_kind = :owner_kind AND owner_id = :owner_id AND asset_kind = :asset_kind"
        ),
        {"owner_kind": owner_kind, "owner_id": owner_id, "asset_kind": asset_kind},
    ).one_or_none()


def test_migration_backfills_assets_and_drops_legacy_columns(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'unify-ui-assets.sqlite'}"
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    config.attributes["configure_logger"] = False
    config.attributes["database_url_override"] = database_url
    command.upgrade(config, _PREVIOUS_REVISION)
    engine = sa.create_engine(database_url)

    migration = _load_migration()
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO users (id, email, is_active, avatar_preference, avatar_image, "
                "avatar_content_type, avatar_updated_at) "
                "VALUES (1, 'asset-user@example.com', 1, 'uploaded', :image, 'image/png', "
                "'2026-01-01 00:00:00.000000')"
            ),
            {"image": _USER_PNG},
        )
        connection.execute(
            sa.text(
                "INSERT INTO users (id, email, is_active) "
                "VALUES (2, 'plain-user@example.com', 1)"
            ),
        )
        connection.execute(
            sa.text(
                "INSERT INTO ui_groups (id, name, created_at, updated_at, avatar_source, "
                "avatar_icon, avatar_image, avatar_content_type, avatar_updated_at) "
                "VALUES (901, 'Research Operators', '2026-01-02 00:00:00.000000', "
                "'2026-01-02 00:00:00.000000', 'preset', 'academic', NULL, NULL, "
                "'2026-01-02 00:00:00.000000')"
            ),
        )
        connection.execute(
            sa.text(
                "INSERT INTO portal_storage_space_metadata "
                "(id, account_id, bucket_name, created_at, updated_at, visibility, "
                "share_scope, icon_source, icon_preset, icon_image, icon_content_type, "
                "icon_updated_at) "
                "VALUES (901, 42, 'research-data', '2026-01-03 00:00:00.000000', "
                "'2026-01-03 00:00:00.000000', 'shared', 'restricted', 'uploaded', "
                "'bucket', :image, 'image/png', '2026-01-03 00:00:00.000000')"
            ),
            {"image": _SPACE_PNG},
        )

        original_op = migration.op
        migration.op = Operations(MigrationContext.configure(connection))
        try:
            migration.upgrade()

            user_asset = _asset_row(connection, "user", 1, "avatar")
            assert user_asset is not None
            assert user_asset.source == "uploaded"
            assert user_asset.preset is None
            assert bytes(user_asset.content) == _USER_PNG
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
            assert bytes(space_asset.content) == _SPACE_PNG
            assert space_asset.content_type == "image/png"

            assert not (_LEGACY_USERS_COLUMNS & _column_names(connection, "users"))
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

            migration.downgrade()

            assert _LEGACY_USERS_COLUMNS <= _column_names(connection, "users")
            assert _LEGACY_GROUP_COLUMNS <= _column_names(connection, "ui_groups")
            assert _LEGACY_ICON_COLUMNS <= _column_names(connection, "portal_storage_space_metadata")
            assert "ck_users_avatar_preference" in _check_constraint_names(connection, "users")
            restored_icon_checks = _check_constraint_names(connection, "portal_storage_space_metadata")
            assert {
                "ck_portal_storage_space_metadata_icon_source",
                "ck_portal_storage_space_metadata_icon_preset",
                "ck_portal_storage_space_metadata_icon_content_type",
            } <= restored_icon_checks

            restored_user = connection.execute(
                sa.text(
                    "SELECT avatar_preference, avatar_image, avatar_content_type, avatar_updated_at "
                    "FROM users WHERE id = 1"
                )
            ).one()
            assert restored_user[0] == "uploaded"
            assert bytes(restored_user[1]) == _USER_PNG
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
            assert bytes(restored_space[2]) == _SPACE_PNG
            assert restored_space[3] == "image/png"

            inspector = sa.inspect(connection)
            assert "ui_assets" not in inspector.get_table_names()
        finally:
            migration.op = original_op
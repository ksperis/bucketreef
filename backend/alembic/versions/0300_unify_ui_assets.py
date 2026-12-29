# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Unify user, group and storage space image assets in ui_assets.

Users, UI groups and Portal storage spaces each carried their own avatar or
icon column set (14 columns across three tables) backed by three parallel
services. The new ``ui_assets`` table stores one image per
``(owner_kind, owner_id, asset_kind)`` with the same value domains, so the
legacy columns and their CHECK constraints can be dropped after backfill.

Revision ID: 0300_unify_ui_assets
Revises: 0299_drop_redundant_indexes
Create Date: 2026-12-29
"""

from alembic import op
import sqlalchemy as sa

from app.db.utc_datetime import UTCDateTime


revision = "0300_unify_ui_assets"
down_revision = "0299_drop_redundant_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ui_assets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_kind", sa.String(), nullable=False),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("asset_kind", sa.String(), nullable=False),
        sa.Column("source", sa.String(), nullable=False, server_default="auto"),
        sa.Column("preset", sa.String(), nullable=True),
        sa.Column("content", sa.LargeBinary(), nullable=True),
        sa.Column("content_type", sa.String(), nullable=True),
        sa.Column("updated_at", UTCDateTime(), nullable=True),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.UniqueConstraint("owner_kind", "owner_id", "asset_kind", name="uq_ui_assets_owner_asset"),
        sa.CheckConstraint(
            "owner_kind IN ('user', 'ui_group', 'storage_space')",
            name="ck_ui_assets_owner_kind",
        ),
        sa.CheckConstraint(
            "asset_kind IN ('avatar', 'icon')",
            name="ck_ui_assets_asset_kind",
        ),
        sa.CheckConstraint(
            "source IN ('auto', 'uploaded', 'gravatar', 'initials', 'preset')",
            name="ck_ui_assets_source",
        ),
        sa.CheckConstraint(
            "preset IS NULL OR preset IN ("
            "'users', 'building', 'shield', 'briefcase', 'academic', "
            "'bucket', 'folder', 'archive', 'database', 'media'"
            ")",
            name="ck_ui_assets_preset",
        ),
        sa.CheckConstraint(
            "content_type IS NULL OR content_type IN ('image/jpeg', 'image/png')",
            name="ck_ui_assets_content_type",
        ),
    )

    bind = op.get_bind()
    bind.execute(sa.text(
        "INSERT INTO ui_assets "
        "(owner_kind, owner_id, asset_kind, source, preset, content, content_type, updated_at, created_at) "
        "SELECT 'user', id, 'avatar', avatar_preference, NULL, avatar_image, avatar_content_type, "
        "avatar_updated_at, COALESCE(avatar_updated_at, updated_at) FROM users"
    ))
    bind.execute(sa.text(
        "INSERT INTO ui_assets "
        "(owner_kind, owner_id, asset_kind, source, preset, content, content_type, updated_at, created_at) "
        "SELECT 'ui_group', id, 'avatar', avatar_source, avatar_icon, avatar_image, avatar_content_type, "
        "avatar_updated_at, COALESCE(avatar_updated_at, updated_at) FROM ui_groups"
    ))
    bind.execute(sa.text(
        "INSERT INTO ui_assets "
        "(owner_kind, owner_id, asset_kind, source, preset, content, content_type, updated_at, created_at) "
        "SELECT 'storage_space', id, 'icon', icon_source, icon_preset, icon_image, icon_content_type, "
        "icon_updated_at, COALESCE(icon_updated_at, updated_at) FROM portal_storage_space_metadata"
    ))

    with op.batch_alter_table("users") as batch:
        batch.drop_constraint("ck_users_avatar_preference", type_="check")
        batch.drop_column("avatar_preference")
        batch.drop_column("avatar_image")
        batch.drop_column("avatar_content_type")
        batch.drop_column("avatar_updated_at")

    with op.batch_alter_table("ui_groups") as batch:
        batch.drop_column("avatar_source")
        batch.drop_column("avatar_icon")
        batch.drop_column("avatar_image")
        batch.drop_column("avatar_content_type")
        batch.drop_column("avatar_updated_at")

    with op.batch_alter_table("portal_storage_space_metadata") as batch:
        batch.drop_constraint(
            "ck_portal_storage_space_metadata_icon_source", type_="check"
        )
        batch.drop_constraint(
            "ck_portal_storage_space_metadata_icon_preset", type_="check"
        )
        batch.drop_constraint(
            "ck_portal_storage_space_metadata_icon_content_type", type_="check"
        )
        batch.drop_column("icon_source")
        batch.drop_column("icon_preset")
        batch.drop_column("icon_image")
        batch.drop_column("icon_content_type")
        batch.drop_column("icon_updated_at")


def _restore_columns(table: str, columns: list[sa.Column]) -> None:
    with op.batch_alter_table(table) as batch:
        for column in columns:
            batch.add_column(column)


def downgrade() -> None:
    _restore_columns(
        "users",
        [
            sa.Column("avatar_preference", sa.String(), nullable=False, server_default="auto"),
            sa.Column("avatar_image", sa.LargeBinary(), nullable=True),
            sa.Column("avatar_content_type", sa.String(), nullable=True),
            sa.Column("avatar_updated_at", UTCDateTime(), nullable=True),
        ],
    )
    _restore_columns(
        "ui_groups",
        [
            sa.Column("avatar_source", sa.String(), nullable=False, server_default="initials"),
            sa.Column("avatar_icon", sa.String(), nullable=True),
            sa.Column("avatar_image", sa.LargeBinary(), nullable=True),
            sa.Column("avatar_content_type", sa.String(), nullable=True),
            sa.Column("avatar_updated_at", UTCDateTime(), nullable=True),
        ],
    )
    _restore_columns(
        "portal_storage_space_metadata",
        [
            sa.Column("icon_source", sa.String(), nullable=False, server_default="preset"),
            sa.Column("icon_preset", sa.String(), nullable=False, server_default="bucket"),
            sa.Column("icon_image", sa.LargeBinary(), nullable=True),
            sa.Column("icon_content_type", sa.String(), nullable=True),
            sa.Column("icon_updated_at", UTCDateTime(), nullable=True),
        ],
    )

    bind = op.get_bind()
    bind.execute(sa.text(
        "UPDATE users SET "
        "avatar_preference = COALESCE((SELECT a.source FROM ui_assets a "
        "WHERE a.owner_kind = 'user' AND a.owner_id = users.id AND a.asset_kind = 'avatar'), 'auto'), "
        "avatar_image = (SELECT a.content FROM ui_assets a "
        "WHERE a.owner_kind = 'user' AND a.owner_id = users.id AND a.asset_kind = 'avatar'), "
        "avatar_content_type = (SELECT a.content_type FROM ui_assets a "
        "WHERE a.owner_kind = 'user' AND a.owner_id = users.id AND a.asset_kind = 'avatar'), "
        "avatar_updated_at = (SELECT a.updated_at FROM ui_assets a "
        "WHERE a.owner_kind = 'user' AND a.owner_id = users.id AND a.asset_kind = 'avatar')"
    ))
    bind.execute(sa.text(
        "UPDATE ui_groups SET "
        "avatar_source = COALESCE((SELECT a.source FROM ui_assets a "
        "WHERE a.owner_kind = 'ui_group' AND a.owner_id = ui_groups.id AND a.asset_kind = 'avatar'), 'initials'), "
        "avatar_icon = (SELECT a.preset FROM ui_assets a "
        "WHERE a.owner_kind = 'ui_group' AND a.owner_id = ui_groups.id AND a.asset_kind = 'avatar'), "
        "avatar_image = (SELECT a.content FROM ui_assets a "
        "WHERE a.owner_kind = 'ui_group' AND a.owner_id = ui_groups.id AND a.asset_kind = 'avatar'), "
        "avatar_content_type = (SELECT a.content_type FROM ui_assets a "
        "WHERE a.owner_kind = 'ui_group' AND a.owner_id = ui_groups.id AND a.asset_kind = 'avatar'), "
        "avatar_updated_at = (SELECT a.updated_at FROM ui_assets a "
        "WHERE a.owner_kind = 'ui_group' AND a.owner_id = ui_groups.id AND a.asset_kind = 'avatar')"
    ))
    bind.execute(sa.text(
        "UPDATE portal_storage_space_metadata SET "
        "icon_source = COALESCE((SELECT a.source FROM ui_assets a "
        "WHERE a.owner_kind = 'storage_space' AND a.owner_id = portal_storage_space_metadata.id "
        "AND a.asset_kind = 'icon'), 'preset'), "
        "icon_preset = COALESCE((SELECT a.preset FROM ui_assets a "
        "WHERE a.owner_kind = 'storage_space' AND a.owner_id = portal_storage_space_metadata.id "
        "AND a.asset_kind = 'icon'), 'bucket'), "
        "icon_image = (SELECT a.content FROM ui_assets a "
        "WHERE a.owner_kind = 'storage_space' AND a.owner_id = portal_storage_space_metadata.id "
        "AND a.asset_kind = 'icon'), "
        "icon_content_type = (SELECT a.content_type FROM ui_assets a "
        "WHERE a.owner_kind = 'storage_space' AND a.owner_id = portal_storage_space_metadata.id "
        "AND a.asset_kind = 'icon'), "
        "icon_updated_at = (SELECT a.updated_at FROM ui_assets a "
        "WHERE a.owner_kind = 'storage_space' AND a.owner_id = portal_storage_space_metadata.id "
        "AND a.asset_kind = 'icon')"
    ))

    with op.batch_alter_table("users") as batch:
        batch.create_check_constraint(
            "ck_users_avatar_preference",
            "avatar_preference IN ('auto', 'uploaded', 'gravatar', 'initials')",
        )
    with op.batch_alter_table("portal_storage_space_metadata") as batch:
        batch.create_check_constraint(
            "ck_portal_storage_space_metadata_icon_source",
            "icon_source IN ('preset', 'uploaded')",
        )
        batch.create_check_constraint(
            "ck_portal_storage_space_metadata_icon_preset",
            "icon_preset IN ('bucket', 'folder', 'archive', 'database', 'media')",
        )
        batch.create_check_constraint(
            "ck_portal_storage_space_metadata_icon_content_type",
            "icon_content_type IS NULL OR icon_content_type IN ('image/jpeg', 'image/png')",
        )
    op.drop_table("ui_assets")
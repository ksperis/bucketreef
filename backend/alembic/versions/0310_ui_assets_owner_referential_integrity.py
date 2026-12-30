# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Give ui_assets owners concrete cascading foreign keys.

Replaces the loose ``(owner_kind, owner_id)`` pair with three exclusive
concrete foreign keys and binds each owner kind to its only asset kind.
Orphaned or inconsistently paired rows need an operator decision, never an
automatic rewrite, so the upgrade blocks on them before touching the schema.
"""

from alembic import op
import sqlalchemy as sa

revision = "0310_ui_assets_owner_referential_integrity"
down_revision = "0309_bucket_migration_historical_archive"
branch_labels = None
depends_on = None

# (historical owner_kind, concrete column, owner table, foreign key name)
_OWNERS = (
    ("user", "owner_user_id", "users", "fk_ui_assets_owner_user_id"),
    ("ui_group", "owner_ui_group_id", "ui_groups", "fk_ui_assets_owner_ui_group_id"),
    (
        "storage_space",
        "owner_storage_space_id",
        "portal_storage_space_metadata",
        "fk_ui_assets_owner_storage_space_id",
    ),
)


def _unresolvable_rows(bind) -> list[str]:
    """Inventory asset rows the conversion cannot classify safely."""
    problems: list[str] = []
    for kind, _column, table, _fk in _OWNERS:
        for asset_id, owner_id in bind.execute(
            sa.text(
                f"SELECT id, owner_id FROM ui_assets "
                f"WHERE owner_kind = :kind AND owner_id NOT IN (SELECT id FROM {table}) "
                f"ORDER BY id"
            ),
            {"kind": kind},
        ):
            problems.append(f"asset {asset_id} references a missing {kind} {owner_id}")
    for asset_id, owner_kind, asset_kind in bind.execute(
        sa.text(
            "SELECT id, owner_kind, asset_kind FROM ui_assets "
            "WHERE (owner_kind IN ('user', 'ui_group') AND asset_kind = 'icon') "
            "OR (owner_kind = 'storage_space' AND asset_kind = 'avatar') "
            "ORDER BY id"
        )
    ):
        problems.append(f"asset {asset_id} pairs {owner_kind} with {asset_kind}")
    return problems


def upgrade() -> None:
    connection = op.get_bind()
    # Classify every row before touching the schema: an orphaned or
    # inconsistently paired asset needs an operator decision.
    problems = _unresolvable_rows(connection)
    if problems:
        raise RuntimeError(
            "UI assets must be resolved before adding owner referential integrity: "
            + "; ".join(problems)
        )
    with op.batch_alter_table("ui_assets") as batch:
        for _kind, column, table, fk_name in _OWNERS:
            batch.add_column(
                sa.Column(
                    column,
                    sa.Integer(),
                    sa.ForeignKey(f"{table}.id", name=fk_name, ondelete="CASCADE"),
                    nullable=True,
                )
            )
    for kind, column, _table, _fk in _OWNERS:
        connection.execute(
            sa.text(f"UPDATE ui_assets SET {column} = owner_id WHERE owner_kind = :kind"),
            {"kind": kind},
        )
    with op.batch_alter_table("ui_assets") as batch:
        batch.drop_constraint("uq_ui_assets_owner_asset", type_="unique")
        batch.drop_constraint("ck_ui_assets_owner_kind", type_="check")
        batch.create_check_constraint(
            "ck_ui_assets_owner_single",
            "(CASE WHEN owner_user_id IS NOT NULL THEN 1 ELSE 0 END"
            " + CASE WHEN owner_ui_group_id IS NOT NULL THEN 1 ELSE 0 END"
            " + CASE WHEN owner_storage_space_id IS NOT NULL THEN 1 ELSE 0 END) = 1",
        )
        batch.create_check_constraint(
            "ck_ui_assets_owner_asset_pair",
            "((owner_user_id IS NOT NULL OR owner_ui_group_id IS NOT NULL)"
            " AND asset_kind = 'avatar')"
            " OR (owner_storage_space_id IS NOT NULL AND asset_kind = 'icon')",
        )
        batch.create_unique_constraint("uq_ui_assets_owner_user", ["owner_user_id"])
        batch.create_unique_constraint("uq_ui_assets_owner_ui_group", ["owner_ui_group_id"])
        batch.create_unique_constraint(
            "uq_ui_assets_owner_storage_space", ["owner_storage_space_id"]
        )
        batch.drop_column("owner_kind")
        batch.drop_column("owner_id")


def downgrade() -> None:
    connection = op.get_bind()
    with op.batch_alter_table("ui_assets") as batch:
        batch.add_column(sa.Column("owner_kind", sa.String(), nullable=True))
        batch.add_column(sa.Column("owner_id", sa.Integer(), nullable=True))
    for kind, column, _table, _fk in _OWNERS:
        connection.execute(
            sa.text(
                f"UPDATE ui_assets SET owner_kind = :kind, owner_id = {column} "
                f"WHERE {column} IS NOT NULL"
            ),
            {"kind": kind},
        )
    with op.batch_alter_table("ui_assets") as batch:
        batch.drop_constraint("ck_ui_assets_owner_single", type_="check")
        batch.drop_constraint("ck_ui_assets_owner_asset_pair", type_="check")
        batch.drop_constraint("uq_ui_assets_owner_user", type_="unique")
        batch.drop_constraint("uq_ui_assets_owner_ui_group", type_="unique")
        batch.drop_constraint("uq_ui_assets_owner_storage_space", type_="unique")
        batch.drop_column("owner_user_id")
        batch.drop_column("owner_ui_group_id")
        batch.drop_column("owner_storage_space_id")
        batch.alter_column("owner_kind", existing_type=sa.String(), nullable=False)
        batch.alter_column("owner_id", existing_type=sa.Integer(), nullable=False)
        batch.create_unique_constraint(
            "uq_ui_assets_owner_asset", ["owner_kind", "owner_id", "asset_kind"]
        )
        batch.create_check_constraint(
            "ck_ui_assets_owner_kind",
            "owner_kind IN ('user', 'ui_group', 'storage_space')",
        )
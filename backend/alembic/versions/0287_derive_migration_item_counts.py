# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Derive bucket migration counts from the persisted item statuses."""

from alembic import op
import sqlalchemy as sa

revision = "0287_derive_migration_item_counts"
down_revision = "0286_remove_manager_private_provisioning"
branch_labels = None
depends_on = None

_TABLE = "bucket_migrations"
_COUNTS = {
    "total_items": None,
    "completed_items": "completed",
    "failed_items": "failed",
    "canceled_items": "canceled",
    "awaiting_items": "awaiting_cutover",
}


def upgrade() -> None:
    for column in _COUNTS:
        op.drop_column(_TABLE, column)


def downgrade() -> None:
    for column in _COUNTS:
        op.add_column(_TABLE, sa.Column(column, sa.Integer(), nullable=False, server_default="0"))

    migrations = sa.table(
        _TABLE,
        sa.column("id", sa.Integer()),
        *(sa.column(name, sa.Integer()) for name in _COUNTS),
    )
    items = sa.table(
        "bucket_migration_items",
        sa.column("migration_id", sa.Integer()),
        sa.column("status", sa.String()),
    )
    count = sa.select(sa.func.count()).select_from(items).where(items.c.migration_id == migrations.c.id)
    restored = {
        column: (count if status is None else count.where(items.c.status == status)).scalar_subquery()
        for column, status in _COUNTS.items()
    }
    op.execute(migrations.update().values(restored))

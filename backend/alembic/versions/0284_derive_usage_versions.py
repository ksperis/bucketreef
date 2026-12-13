# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Derive the bucket version distribution from the snapshot totals."""

from alembic import op
import sqlalchemy as sa

revision = "0284_derive_usage_versions"
down_revision = "0283_portal_iam_bucket_policy_sync"
branch_labels = None
depends_on = None

_TABLE = "bucket_usage_stats_snapshots"
_COLUMN = "current_noncurrent_distribution"
_BATCH_SIZE = 500


def upgrade() -> None:
    op.drop_column(_TABLE, _COLUMN)


def _distribution(row) -> list[dict]:
    if row.scan_mode == "current_only":
        return []

    return [
        {
            "key": key,
            "label": label,
            "count": count,
            "bytes": max(0, size),
            "ratio_count": count / row.object_version_count if row.object_version_count else 0,
            "ratio_bytes": max(0, size) / row.total_bytes if row.total_bytes else 0,
        }
        for key, label, count, size in (
            ("current", "Current versions", row.current_version_count, row.current_bytes),
            ("noncurrent", "Non-current versions", row.noncurrent_version_count, row.noncurrent_bytes),
        )
    ]


def downgrade() -> None:
    op.add_column(_TABLE, sa.Column(_COLUMN, sa.JSON(), nullable=True))
    snapshots = sa.table(
        _TABLE,
        sa.column("id", sa.Integer()),
        sa.column("scan_mode", sa.String()),
        sa.column("current_version_count", sa.Integer()),
        sa.column("noncurrent_version_count", sa.Integer()),
        sa.column("object_version_count", sa.Integer()),
        sa.column("current_bytes", sa.Integer()),
        sa.column("noncurrent_bytes", sa.Integer()),
        sa.column("total_bytes", sa.Integer()),
        sa.column(_COLUMN, sa.JSON()),
    )
    select_batch = sa.select(
        *[column for column in snapshots.c if column.name != _COLUMN]
    ).order_by(snapshots.c.id).limit(_BATCH_SIZE)
    update_snapshot = (
        snapshots.update()
        .where(snapshots.c.id == sa.bindparam("snapshot_id"))
        .values({_COLUMN: sa.bindparam("distribution")})
    )

    bind = op.get_bind()
    last_id = None
    while True:
        statement = select_batch if last_id is None else select_batch.where(snapshots.c.id > last_id)
        batch = bind.execute(statement).all()
        if not batch:
            break
        bind.execute(
            update_snapshot,
            [{"snapshot_id": row.id, "distribution": _distribution(row)} for row in batch],
        )
        last_id = batch[-1].id

    with op.batch_alter_table(_TABLE) as batch:
        batch.alter_column(_COLUMN, existing_type=sa.JSON(), nullable=False)

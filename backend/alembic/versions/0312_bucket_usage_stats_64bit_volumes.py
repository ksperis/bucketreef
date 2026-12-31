# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Widen bucket usage snapshot volumes and version counters to 64 bits.

Scan volumes are raw byte counts: one 2 GiB scan already exceeds the
32-bit INTEGER ceiling (2**31 - 1) that PostgreSQL enforced on
total_bytes, current_bytes and noncurrent_bytes, so a successful S3
scan could fail at persistence time while SQLite tests never saw the
limit. The version counters share the same overflow threshold (a
bucket holding 2**31 tiny objects overflows every counter), so this
revision widens them together with the volumes. The change is a
lossless type widening: existing snapshots are kept as they are on
both dialects, and a downgrade refuses to silently truncate
out-of-range volumes (PostgreSQL raises; SQLite keeps the values).

Revision ID: 0312_bucket_usage_stats_64bit_volumes
Revises: 0311_drop_constraint_duplicate_indexes
Create Date: 2026-12-31
"""

from alembic import op
import sqlalchemy as sa


revision = "0312_bucket_usage_stats_64bit_volumes"
down_revision = "0311_drop_constraint_duplicate_indexes"
branch_labels = None
depends_on = None

_TABLE = "bucket_usage_stats_snapshots"
# Version counters first, then the byte volumes; every column keeps its
# NOT NULL constraint and its '0' server default through the widening.
_WIDENED_COLUMNS = (
    "object_version_count",
    "current_version_count",
    "noncurrent_version_count",
    "delete_marker_count",
    "total_bytes",
    "current_bytes",
    "noncurrent_bytes",
)


def upgrade() -> None:
    with op.batch_alter_table(_TABLE) as batch_op:
        for column in _WIDENED_COLUMNS:
            batch_op.alter_column(
                column,
                existing_type=sa.Integer(),
                type_=sa.BigInteger(),
                existing_nullable=False,
            )


def downgrade() -> None:
    with op.batch_alter_table(_TABLE) as batch_op:
        for column in _WIDENED_COLUMNS:
            batch_op.alter_column(
                column,
                existing_type=sa.BigInteger(),
                type_=sa.Integer(),
                existing_nullable=False,
            )

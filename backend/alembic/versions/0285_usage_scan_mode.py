# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Use scan mode as the single record of bucket usage coverage."""

from alembic import op
import sqlalchemy as sa

revision = "0285_usage_scan_mode"
down_revision = "0284_derive_usage_versions"
branch_labels = None
depends_on = None

_TABLE = "bucket_usage_stats_snapshots"
_COLUMN = "version_listing_available"


def upgrade() -> None:
    op.drop_column(_TABLE, _COLUMN)


def downgrade() -> None:
    op.add_column(_TABLE, sa.Column(_COLUMN, sa.Boolean(), nullable=False, server_default=sa.true()))
    snapshots = sa.table(_TABLE, sa.column("scan_mode", sa.String()), sa.column(_COLUMN, sa.Boolean()))
    op.execute(
        snapshots.update().where(snapshots.c.scan_mode == "current_only").values({_COLUMN: False})
    )

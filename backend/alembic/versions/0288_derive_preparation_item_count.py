# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Derive migration preparation progress from the saved report."""

from alembic import op
import sqlalchemy as sa

revision = "0288_derive_preparation_item_count"
down_revision = "0287_derive_migration_item_counts"
branch_labels = None
depends_on = None

_TABLE = "bucket_migrations"
_COLUMN = "preparation_completed_items"


def upgrade() -> None:
    # A failed start could publish a diagnostic without item results.
    if op.get_context().dialect.name == "postgresql":
        op.execute(sa.text(
            "UPDATE bucket_migrations "
            "SET precheck_report = jsonb_set(precheck_report::jsonb, '{items}', '[]'::jsonb)::json "
            "WHERE json_typeof(precheck_report) = 'object' AND precheck_report -> 'items' IS NULL"
        ))
    else:
        op.execute(sa.text(
            "UPDATE bucket_migrations "
            "SET precheck_report = json_set(precheck_report, '$.items', json('[]')) "
            "WHERE json_type(precheck_report) = 'object' AND json_type(precheck_report, '$.items') IS NULL"
        ))
    op.drop_column(_TABLE, _COLUMN)


def downgrade() -> None:
    op.add_column(_TABLE, sa.Column(_COLUMN, sa.Integer(), nullable=False, server_default="0"))
    migrations = sa.table(
        _TABLE,
        sa.column("precheck_report", sa.JSON()),
        sa.column(_COLUMN, sa.Integer()),
    )
    report = migrations.c.precheck_report
    if op.get_context().dialect.name == "postgresql":
        items = report["items"]
        item_type = sa.func.json_typeof(items)
    else:
        items = sa.func.json_extract(report, "$.items")
        item_type = sa.func.json_type(report, "$.items")
    count = sa.case((item_type == "array", sa.func.json_array_length(items)), else_=0)
    op.execute(migrations.update().values({_COLUMN: count}))

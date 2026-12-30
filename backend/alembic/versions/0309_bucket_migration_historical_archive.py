# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Archive historical bucket migrations and retire their workflow version."""

from alembic import op
import sqlalchemy as sa

revision = "0309_bucket_migration_historical_archive"
down_revision = "0308_webhook_attempt_reservation"
branch_labels = None
depends_on = None

_FINAL_STATUSES = ("completed", "completed_with_errors", "failed", "canceled")


def _unclassifiable_rows(bind) -> list[str]:
    """Inventory v1 rows the archive conversion cannot classify safely."""
    problems: list[str] = []
    for migration_id, status in bind.execute(
        sa.text(
            "SELECT id, status FROM bucket_migrations "
            "WHERE workflow_version = 1 "
            "AND status NOT IN ('completed', 'completed_with_errors', 'failed', 'canceled') "
            "ORDER BY id"
        )
    ):
        problems.append(
            f"migration {migration_id} is historical but not final (status {status})"
        )
    for migration_id, item_id in bind.execute(
        sa.text(
            "SELECT m.id, i.id FROM bucket_migration_items i "
            "JOIN bucket_migrations m ON m.id = i.migration_id "
            "WHERE m.workflow_version = 1 AND i.target_lock_applied IS TRUE "
            "ORDER BY m.id, i.id"
        )
    ):
        problems.append(
            f"migration {migration_id} item {item_id} still locks its target"
        )
    for migration_id, item_id in bind.execute(
        sa.text(
            "SELECT m.id, i.id FROM bucket_migration_items i "
            "JOIN bucket_migrations m ON m.id = i.migration_id "
            "WHERE m.workflow_version = 1 AND i.read_only_applied IS TRUE "
            "AND m.status != 'completed' "
            "ORDER BY m.id, i.id"
        )
    ):
        problems.append(
            f"migration {migration_id} item {item_id} keeps its source read-only "
            "outside a completed migration"
        )
    for migration_id, item_id in bind.execute(
        sa.text(
            "SELECT m.id, i.id FROM bucket_migration_items i "
            "JOIN bucket_migrations m ON m.id = i.migration_id "
            "WHERE m.workflow_version = 1 AND i.preparation_effects IS NOT NULL "
            "ORDER BY m.id, i.id"
        )
    ):
        problems.append(
            f"migration {migration_id} item {item_id} still carries preparation effects"
        )
    for migration_id, maintenance_status in bind.execute(
        sa.text(
            "SELECT id, maintenance_status FROM bucket_migrations "
            "WHERE workflow_version = 1 AND maintenance_status != 'idle' "
            "ORDER BY id"
        )
    ):
        problems.append(
            f"migration {migration_id} has unfinished maintenance ({maintenance_status})"
        )
    return problems


def upgrade() -> None:
    connection = op.get_bind()
    # Classify every historical row before touching the schema: an unclassifiable
    # v1 state needs an operator decision, never an automatic rewrite. History,
    # protection flags, and compensation journals are preserved as they are.
    problems = _unclassifiable_rows(connection)
    if problems:
        raise RuntimeError(
            "Historical bucket migrations must be resolved before archiving: "
            + "; ".join(problems)
        )
    op.add_column(
        "bucket_migrations",
        sa.Column("archived", sa.Boolean(), nullable=False, server_default="0"),
    )
    connection.execute(
        sa.text("UPDATE bucket_migrations SET archived = TRUE WHERE workflow_version = 1")
    )
    op.drop_column("bucket_migrations", "workflow_version")


def downgrade() -> None:
    connection = op.get_bind()
    op.add_column(
        "bucket_migrations",
        sa.Column(
            "workflow_version", sa.Integer(), nullable=False, server_default="2"
        ),
    )
    connection.execute(
        sa.text("UPDATE bucket_migrations SET workflow_version = 1 WHERE archived")
    )
    op.drop_column("bucket_migrations", "archived")
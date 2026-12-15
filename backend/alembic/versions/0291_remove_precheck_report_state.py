# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Remove duplicate preparation state from current workflow reports."""

from alembic import op
import sqlalchemy as sa

revision = "0291_remove_precheck_report_state"
down_revision = "0290_confirm_migration_probe_creation"
branch_labels = None
depends_on = None

_migrations = sa.table(
    "bucket_migrations",
    sa.column("id", sa.Integer()),
    sa.column("workflow_version", sa.Integer()),
    sa.column("configuration_revision", sa.Integer()),
    sa.column("preparation_status", sa.String()),
    sa.column("preparation_active_checks", sa.Boolean()),
    sa.column("precheck_checked_at", sa.DateTime()),
    sa.column("precheck_report", sa.JSON(none_as_null=True)),
)

_STATE_FIELDS = ("status", "configuration_revision", "active_checks")


def _rewrite_reports(*, restore: bool) -> None:
    bind = op.get_bind()
    table = _migrations
    statement = (
        sa.select(table)
        .where(table.c.workflow_version == 2, table.c.precheck_report.is_not(None))
        .order_by(table.c.id)
    )
    last_id = None
    while True:
        page = statement if last_id is None else statement.where(table.c.id > last_id)
        rows = bind.execute(page.limit(100)).mappings().all()
        if not rows:
            return
        for row in rows:
            saved = row["precheck_report"]
            if not isinstance(saved, dict):
                continue
            report = dict(saved)
            if restore:
                status = row["preparation_status"]
                report["status"] = {
                    "ready": "passed", "blocked": "failed", "stale": "failed",
                }.get(status, "pending")
                if status != "checking":
                    report["configuration_revision"] = row["configuration_revision"]
                    if row["precheck_checked_at"] is not None:
                        report["active_checks"] = row["preparation_active_checks"]
            else:
                for field in _STATE_FIELDS:
                    report.pop(field, None)
            if report != saved:
                bind.execute(table.update().where(table.c.id == row["id"]).values(precheck_report=report))
        last_id = rows[-1]["id"]


def upgrade() -> None:
    _rewrite_reports(restore=False)


def downgrade() -> None:
    _rewrite_reports(restore=True)

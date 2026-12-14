# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Derive preparation counts from the persisted diagnostics."""

from collections.abc import Callable
from typing import Any

from alembic import op
import sqlalchemy as sa

revision = "0289_derive_precheck_diagnostic_counts"
down_revision = "0288_derive_preparation_item_count"
branch_labels = None
depends_on = None

_migrations = sa.table(
    "bucket_migrations",
    sa.column("id", sa.Integer()),
    sa.column("precheck_report", sa.JSON(none_as_null=True)),
)


def _normalize_checks(checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "blocking": check.get("severity") == "error",
            **check,
        }
        for check in checks
    ]


def _remove_counts(saved: dict[str, Any]) -> dict[str, Any]:
    report = dict(saved)
    for key in ("errors", "warnings", "summary"):
        report.pop(key, None)
    report["checks"] = _normalize_checks(saved.get("checks") or [])
    if saved.get("contexts_error") and not any(
        check.get("severity") == "error" and check["blocking"] for check in report["checks"]
    ):
        report["checks"].append({
            "code": "context_resolution_failed",
            "severity": "error",
            "blocking": True,
            "scope": "migration",
            "message": "Unable to resolve migration contexts during preparation.",
            "impact": None,
            "remediation": None,
            "permission": None,
            "context_id": None,
            "bucket": None,
            "details": None,
        })

    items = []
    for saved_item in saved.get("items") or []:
        item = dict(saved_item)
        for key in ("errors", "warnings", "blocking"):
            item.pop(key, None)
        item["checks"] = _normalize_checks(saved_item.get("checks") or [])
        items.append(item)
    report["items"] = items
    return report


def _restore_counts(saved: dict[str, Any]) -> dict[str, Any]:
    items = []
    checks = list(saved["checks"])
    for saved_item in saved["items"]:
        item_checks = saved_item["checks"]
        items.append({
            **saved_item,
            "errors": sum(check.get("severity") == "error" for check in item_checks),
            "warnings": sum(check.get("severity") == "warning" for check in item_checks),
            "blocking": any(check["blocking"] for check in item_checks),
        })
        checks.extend(item_checks)
    errors = sum(check.get("severity") == "error" and bool(check["blocking"]) for check in checks)
    warnings = sum(check.get("severity") == "warning" for check in checks)
    return {
        **saved,
        "items": items,
        "errors": errors,
        "warnings": warnings,
        "summary": {
            "items": len(items),
            "infos": sum(check.get("severity") == "info" for check in checks),
            "errors": errors,
            "blocking_errors": errors,
            "warnings": warnings,
            "strategies": {
                strategy: sum(item.get("strategy") == strategy for item in items)
                for strategy in ("current_only", "version_aware")
            },
        },
    }


def _rewrite_reports(rewrite: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
    bind = op.get_bind()
    table = _migrations
    statement = (
        sa.select(table.c.id, table.c.precheck_report)
        .where(table.c.precheck_report.is_not(None))
        .order_by(table.c.id)
    )
    last_id = None
    while True:
        page = statement if last_id is None else statement.where(table.c.id > last_id)
        rows = bind.execute(page.limit(100)).all()
        if not rows:
            return
        for migration_id, saved in rows:
            if not isinstance(saved, dict):
                continue
            report = rewrite(saved)
            if report != saved:
                bind.execute(table.update().where(table.c.id == migration_id).values(precheck_report=report))
        last_id = rows[-1].id


def upgrade() -> None:
    _rewrite_reports(_remove_counts)


def downgrade() -> None:
    _rewrite_reports(_restore_counts)

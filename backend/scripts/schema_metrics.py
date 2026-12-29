#!/usr/bin/env python3
# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Report SQLAlchemy schema metrics as JSON.

Follows the data-model simplification plan: the metrics are recorded after
each phase as evidence of complexity reduction. Like
``ops/release/schema_baseline.py``, this imports schema declarations only:
no engine, settings or application startup.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def collect_metrics(*, detail: bool = False) -> dict[str, object]:
    sys.path.insert(0, str(ROOT))
    from app.db import Base  # imported after sys.path setup on purpose

    versions_dir = ROOT / "alembic" / "versions"
    migration_files = sorted(p.name for p in versions_dir.glob("*.py"))

    alembic_head: str | None = None
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        config = Config()
        config.set_main_option("script_location", str(ROOT / "alembic"))
        alembic_head = ScriptDirectory.from_config(config).get_current_head()
    except Exception:  # pragma: no cover - metrics must not fail on tooling
        alembic_head = None

    constraint_kinds = {"check": 0, "unique": 0, "foreign_key": 0, "primary_key": 0}
    columns = 0
    indexes = 0
    json_columns = 0
    table_details: list[dict[str, object]] = []
    for table in Base.metadata.sorted_tables:
        table_columns = 0
        for column in table.columns:
            columns += 1
            table_columns += 1
            if str(column.type).startswith("JSON"):
                json_columns += 1
        indexes += len(table.indexes)
        for constraint in table.constraints:
            kind = type(constraint).__name__
            if kind == "CheckConstraint":
                constraint_kinds["check"] += 1
            elif kind == "UniqueConstraint":
                constraint_kinds["unique"] += 1
            elif kind == "ForeignKeyConstraint":
                constraint_kinds["foreign_key"] += 1
            elif kind == "PrimaryKeyConstraint":
                constraint_kinds["primary_key"] += 1
        table_details.append({"table": table.name, "columns": table_columns})

    constraint_total = sum(constraint_kinds.values())
    metrics: dict[str, object] = {
        "tables": len(Base.metadata.sorted_tables),
        "columns": columns,
        "indexes": indexes,
        "constraints": {"total": constraint_total, **constraint_kinds},
        "json_columns": json_columns,
        "alembic": {"migration_files": len(migration_files), "head": alembic_head},
    }
    if detail:
        table_details.sort(key=lambda item: (-item["columns"], item["table"]))
        metrics["tables_detail"] = table_details
    return metrics


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--detail",
        action="store_true",
        help="include a per-table column count listing",
    )
    args = parser.parse_args()
    print(json.dumps(collect_metrics(detail=args.detail), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

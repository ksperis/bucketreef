# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from collections.abc import Mapping
from typing import TypedDict

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import BucketMigrationItem


class MigrationItemCounts(TypedDict):
    total_items: int
    completed_items: int
    failed_items: int
    canceled_items: int
    awaiting_items: int


def migration_item_counts(by_status: Mapping[str, int]) -> MigrationItemCounts:
    return {
        "total_items": sum(by_status.values()),
        "completed_items": by_status.get("completed", 0),
        "failed_items": by_status.get("failed", 0),
        "canceled_items": by_status.get("canceled", 0),
        "awaiting_items": by_status.get("awaiting_cutover", 0),
    }


def load_migration_item_counts(db: Session, migration_ids: list[int]) -> dict[int, MigrationItemCounts]:
    if not migration_ids:
        return {}
    by_migration: dict[int, dict[str, int]] = {migration_id: {} for migration_id in migration_ids}
    item = BucketMigrationItem
    rows = db.execute(
        select(item.migration_id, item.status, func.count())
        .where(item.migration_id.in_(migration_ids))
        .group_by(item.migration_id, item.status)
    )
    for migration_id, status, count in rows:
        by_migration[migration_id][status] = count
    return {migration_id: migration_item_counts(counts) for migration_id, counts in by_migration.items()}

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from typing import Optional

from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload

from app.core.domain_errors import BucketMigrationNotFoundError
from app.db import BucketMigration, BucketMigrationEvent, BucketMigrationItem
from app.utils.normalize import normalize_optional_string
from .item_counts import MigrationItemCounts, load_migration_item_counts


class BucketMigrationQueryMixin:
    def list_migrations(
        self, limit: int = 100, *, context_id: Optional[str] = None
    ) -> list[tuple[BucketMigration, MigrationItemCounts]]:
        if (
            self._authorized_context_ids is not None
            and not self._authorized_context_ids
        ):
            return []
        statement = select(BucketMigration)
        if self._authorized_context_ids is not None:
            statement = statement.where(
                BucketMigration.source_context_id.in_(self._authorized_context_ids),
                BucketMigration.target_context_id.in_(self._authorized_context_ids),
            )
        normalized_context_id = normalize_optional_string(context_id)
        if normalized_context_id:
            if (
                self._authorized_context_ids is not None
                and normalized_context_id not in self._authorized_context_ids
            ):
                return []
            statement = statement.where(
                or_(
                    BucketMigration.source_context_id == normalized_context_id,
                    BucketMigration.target_context_id == normalized_context_id,
                )
            )
        migrations = self.db.scalars(
            statement.order_by(BucketMigration.created_at.desc()).limit(
                max(1, min(int(limit), 500))
            )
        ).all()
        counts = load_migration_item_counts(self.db, [migration.id for migration in migrations])
        return [(migration, counts[migration.id]) for migration in migrations]

    def get_migration(self, migration_id: int, *, include_items: bool = False) -> BucketMigration:
        statement = select(BucketMigration).where(BucketMigration.id == migration_id)
        if self._authorized_context_ids is not None:
            if not self._authorized_context_ids:
                raise BucketMigrationNotFoundError("Migration not found")
            statement = statement.where(
                BucketMigration.source_context_id.in_(self._authorized_context_ids),
                BucketMigration.target_context_id.in_(self._authorized_context_ids),
            )
        if include_items:
            statement = statement.options(selectinload(BucketMigration.items)).execution_options(
                populate_existing=True
            )
        migration = self.db.scalars(statement).first()
        if not migration:
            raise BucketMigrationNotFoundError("Migration not found")
        return migration

    def load_migration_detail_rows(
        self, migration_id: int, *, limit: int
    ) -> tuple[BucketMigration, list[BucketMigrationItem], list[BucketMigrationEvent]]:
        migration = self.get_migration(migration_id, include_items=True)
        safe_limit = max(1, min(int(limit), 1000))
        events = self.db.scalars(
            select(BucketMigrationEvent)
            .where(BucketMigrationEvent.migration_id == migration.id)
            .order_by(
                BucketMigrationEvent.created_at.desc(), BucketMigrationEvent.id.desc()
            )
            .limit(safe_limit)
        ).all()
        return migration, sorted(migration.items, key=lambda item: item.id), list(events)

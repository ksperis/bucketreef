# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Optional

from sqlalchemy import and_, or_, select, update

from app.core.db_transactions import run_replayable_db_unit
from app.db import BucketMigration
from app.utils.normalize import normalize_optional_string
from app.utils.s3_endpoint import normalize_s3_endpoint
from app.utils.time import utcnow

from .workflow import ACTIVE_MAINTENANCE_STATUSES, ACTIVE_STATUSES

logger = logging.getLogger(__name__)


class BucketMigrationSchedulingMixin:
    @staticmethod
    def _preparation_work_condition():
        return and_(
            BucketMigration.status == "draft",
            BucketMigration.preparation_status == "checking",
        )

    @staticmethod
    def _runnable_work_condition():
        return or_(
            BucketMigration.status.in_(ACTIVE_STATUSES),
            BucketMigration.maintenance_status.in_(ACTIVE_MAINTENANCE_STATUSES),
        )

    @staticmethod
    def _available_lease_condition(now):
        return or_(
            BucketMigration.worker_lease_until.is_(None),
            BucketMigration.worker_lease_until <= now,
        )

    def _runnable_candidate_rows(self, *, now):
        return self.db.execute(
            select(
                BucketMigration.id,
                BucketMigration.source_context_id,
                BucketMigration.target_context_id,
            )
            .where(
                self._runnable_work_condition(),
                self._available_lease_condition(now),
            )
            .order_by(BucketMigration.created_at.asc())
            .limit(50)
        ).all()

    def _claim_migration_lease(
        self,
        migration_id: int,
        *,
        worker_id: str,
        lease_seconds: int,
        work_condition,
    ) -> bool:
        def claim_once(write_db) -> bool:
            now = utcnow()
            updated = write_db.execute(
                update(BucketMigration)
                .where(
                    BucketMigration.id == migration_id,
                    work_condition,
                    self._available_lease_condition(now),
                )
                .values(
                    {
                        BucketMigration.worker_lease_owner: worker_id,
                        BucketMigration.worker_lease_until: now + timedelta(seconds=max(15, int(lease_seconds))),
                        BucketMigration.updated_at: now,
                    }
                )
                .execution_options(synchronize_session=False)
            ).rowcount
            return updated == 1

        return run_replayable_db_unit(self.db, claim_once)

    def claim_next_preparation_id(self, *, worker_id: str, lease_seconds: int) -> Optional[int]:
        if not worker_id:
            raise ValueError("worker_id is required to claim a migration lease")
        work_condition = self._preparation_work_condition()
        candidates = self.db.scalars(
            select(BucketMigration.id)
            .where(work_condition, self._available_lease_condition(utcnow()))
            .order_by(BucketMigration.preparation_requested_at, BucketMigration.id)
            .limit(50)
        ).all()
        for migration_id in candidates:
            if self._claim_migration_lease(
                migration_id,
                worker_id=worker_id,
                lease_seconds=lease_seconds,
                work_condition=work_condition,
            ):
                return migration_id
        return None

    def _renew_migration_lease(self, migration_id: int, *, worker_id: str, lease_seconds: int) -> bool:
        def renew_once(write_db) -> bool:
            owner_row = write_db.scalar(
                select(BucketMigration.id)
                .where(BucketMigration.id == migration_id, BucketMigration.worker_lease_owner == worker_id)
                .with_for_update()
            )
            if owner_row is None:
                return False
            # Evaluate the deadline after any wait for a competing write.
            now = utcnow()
            updated = write_db.execute(
                update(BucketMigration)
                .where(
                    BucketMigration.id == migration_id,
                    BucketMigration.worker_lease_owner == worker_id,
                    BucketMigration.worker_lease_until > now,
                    or_(self._runnable_work_condition(), self._preparation_work_condition()),
                )
                .values(
                    worker_lease_until=now + timedelta(seconds=max(15, int(lease_seconds))),
                    updated_at=now,
                )
                .execution_options(synchronize_session=False)
            ).rowcount
            return updated == 1

        return run_replayable_db_unit(self.db, renew_once)

    def _release_migration_lease(self, migration_id: int, *, worker_id: str) -> None:
        def release_once(write_db) -> None:
            now = utcnow()
            write_db.execute(
                update(BucketMigration)
                .where(
                    BucketMigration.id == migration_id,
                    BucketMigration.worker_lease_owner == worker_id,
                    BucketMigration.worker_lease_until > now,
                )
                .values(worker_lease_owner=None, worker_lease_until=None)
                .execution_options(synchronize_session=False)
            )

        run_replayable_db_unit(self.db, release_once)

    def claim_next_runnable_migration_id(
        self, *, worker_id: str, lease_seconds: int
    ) -> Optional[int]:
        if not worker_id:
            raise ValueError("worker_id is required to claim a migration lease")
        now = utcnow()
        limits = self._load_runtime_limits()
        max_active_per_endpoint = limits.max_active_per_endpoint
        endpoint_usage = self._active_endpoint_usage(now=now)
        endpoint_cache: dict[str, str] = {}
        for row in self._runnable_candidate_rows(now=now):
            migration_id = int(row.id)
            endpoint_keys = self._endpoint_keys_for_contexts(
                row.source_context_id,
                row.target_context_id,
                cache=endpoint_cache,
            )
            if any(
                endpoint_usage.get(key, 0) >= max_active_per_endpoint
                for key in endpoint_keys
            ):
                continue
            if self._claim_migration_lease(
                migration_id,
                worker_id=worker_id,
                lease_seconds=lease_seconds,
                work_condition=self._runnable_work_condition(),
            ):
                if self._claimed_migration_within_endpoint_limit(
                    migration_id,
                    endpoint_keys=endpoint_keys,
                    max_active_per_endpoint=max_active_per_endpoint,
                    now=utcnow(),
                    cache=endpoint_cache,
                ):
                    return migration_id
                logger.info(
                    "Bucket migration claim released after endpoint limit recheck: migration=%s worker=%s",
                    migration_id,
                    worker_id,
                )
                self._release_migration_lease(migration_id, worker_id=worker_id)
                endpoint_usage = self._active_endpoint_usage(now=utcnow())
                continue
            self.db.rollback()
        return None

    def _active_endpoint_usage(self, *, now) -> dict[str, int]:
        usage: dict[str, int] = {}
        cache: dict[str, str] = {}
        rows = self.db.execute(
            select(
                BucketMigration.source_context_id,
                BucketMigration.target_context_id,
            ).where(
                self._runnable_work_condition(),
                BucketMigration.worker_lease_until > now,
            )
        ).all()
        for row in rows:
            for key in self._endpoint_keys_for_contexts(
                row.source_context_id,
                row.target_context_id,
                cache=cache,
            ):
                usage[key] = usage.get(key, 0) + 1
        return usage

    def _claimed_migration_within_endpoint_limit(
        self,
        migration_id: int,
        *,
        endpoint_keys: set[str],
        max_active_per_endpoint: int,
        now,
        cache: dict[str, str],
    ) -> bool:
        if not endpoint_keys:
            return True
        rows = self.db.execute(
            select(
                BucketMigration.id,
                BucketMigration.source_context_id,
                BucketMigration.target_context_id,
            )
            .where(
                self._runnable_work_condition(),
                BucketMigration.worker_lease_until > now,
            )
            .order_by(BucketMigration.created_at.asc(), BucketMigration.id.asc())
        ).all()
        ranked_by_endpoint: dict[str, list[int]] = {}
        for row in rows:
            row_keys = self._endpoint_keys_for_contexts(
                row.source_context_id,
                row.target_context_id,
                cache=cache,
            )
            for key in row_keys:
                ranked_by_endpoint.setdefault(key, []).append(int(row.id))
        for key in endpoint_keys:
            ranked_ids = ranked_by_endpoint.get(key, [])
            if migration_id not in ranked_ids:
                return False
            if ranked_ids.index(migration_id) >= max_active_per_endpoint:
                return False
        return True

    def _endpoint_keys_for_contexts(
        self,
        source_context_id: str,
        target_context_id: str,
        *,
        cache: dict[str, str],
    ) -> set[str]:
        source_key = self._context_endpoint_capacity_key(source_context_id, cache=cache)
        target_key = self._context_endpoint_capacity_key(target_context_id, cache=cache)
        keys = {source_key, target_key}
        return {key for key in keys if key}

    def _context_endpoint_capacity_key(
        self,
        context_id: str,
        *,
        cache: dict[str, str],
    ) -> str:
        normalized_context_id = normalize_optional_string(context_id)
        if not normalized_context_id:
            return "context:unknown"
        cached = cache.get(normalized_context_id)
        if cached is not None:
            return cached
        endpoint_key = f"context:{normalized_context_id}"
        try:
            ctx = self._resolve_context(normalized_context_id)
            endpoint = normalize_s3_endpoint(ctx.endpoint)
            if endpoint:
                endpoint_key = f"endpoint:{endpoint}"
        except Exception:
            logger.debug(
                "Unable to resolve endpoint for migration context '%s' while evaluating endpoint limits.",
                normalized_context_id,
                exc_info=True,
            )
        cache[normalized_context_id] = endpoint_key
        return endpoint_key

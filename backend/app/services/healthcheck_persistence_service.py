# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db_transactions import (
    add_and_flush_in_savepoint,
    run_replayable_db_unit,
)
from app.core.sensitive_data import sanitize_persisted_error
from app.db import (
    EndpointHealthCheck,
    EndpointHealthLatest,
    EndpointHealthRollup,
    EndpointHealthStatusSegment,
)
from app.core.domain_enums import HealthCheckStatus
from app.services.healthcheck_common import (
    ROLLUP_BUCKET_SECONDS,
    HealthCheckResult,
    percentile,
)
from app.utils.time import utcnow

logger = logging.getLogger(__name__)
settings = get_settings()


class HealthCheckPersistenceService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def stage_results(self, results: list[HealthCheckResult]) -> None:
        """Stage raw and derived health rows without committing the transaction."""

        for result in results:
            safe_error = (
                sanitize_persisted_error(result.error_message)
                if result.error_message is not None
                else None
            )
            self.db.add(
                EndpointHealthCheck(
                    storage_endpoint_id=result.endpoint_id,
                    checked_at=result.checked_at,
                    http_status=result.http_status,
                    latency_ms=result.latency_ms,
                    check_mode=result.check_mode,
                    status=result.status.value,
                    error_message=safe_error,
                )
            )
        self.db.flush()

        for result in results:
            self._update_latest_entry(result)
            self._update_status_segment(result)
            self._update_rollup_bucket(result)

    def _update_latest_entry(self, result: HealthCheckResult) -> None:
        window_start = result.checked_at - timedelta(days=1)
        # Aggregate the rolling 24 h latency window in SQL instead of
        # materializing every raw row of the window: the average keeps the
        # single Python rounding of the stored values, and the query stays
        # bounded by the (endpoint, mode, checked_at) index.
        aggregates = self.db.execute(
            select(
                func.min(EndpointHealthCheck.latency_ms),
                func.sum(EndpointHealthCheck.latency_ms),
                func.max(EndpointHealthCheck.latency_ms),
                func.count(EndpointHealthCheck.latency_ms),
            ).where(
                EndpointHealthCheck.storage_endpoint_id == result.endpoint_id,
                EndpointHealthCheck.check_mode == result.check_mode,
                EndpointHealthCheck.checked_at >= window_start,
                EndpointHealthCheck.checked_at <= result.checked_at,
                EndpointHealthCheck.latency_ms.is_not(None),
                EndpointHealthCheck.status != HealthCheckStatus.DOWN.value,
            )
        ).one()

        entry_statement = select(EndpointHealthLatest).where(
            EndpointHealthLatest.storage_endpoint_id == result.endpoint_id,
            EndpointHealthLatest.check_mode == result.check_mode,
        )
        entry = self.db.scalars(entry_statement).first()
        created = entry is None
        if created:
            entry = EndpointHealthLatest(
                storage_endpoint_id=result.endpoint_id,
                check_mode=result.check_mode,
            )
        self._apply_latest_entry_values(entry, result, aggregates)
        if created:
            try:
                add_and_flush_in_savepoint(self.db, entry)
                return
            except IntegrityError:
                entry = self.db.scalars(entry_statement).first()
                if entry is None:
                    raise
                self._apply_latest_entry_values(entry, result, aggregates)
        self.db.add(entry)

    @staticmethod
    def _apply_latest_entry_values(
        entry: EndpointHealthLatest,
        result: HealthCheckResult,
        latency_aggregates: tuple,
    ) -> None:
        entry.checked_at = result.checked_at
        entry.status = result.status.value
        entry.latency_ms = result.latency_ms
        entry.http_status = result.http_status
        entry.error_message = (
            sanitize_persisted_error(result.error_message)
            if result.error_message is not None
            else None
        )
        min_latency_ms, latency_total_ms, max_latency_ms, sample_count = latency_aggregates
        entry.min_latency_ms = int(min_latency_ms) if min_latency_ms is not None else None
        entry.avg_latency_ms = (
            int(round(int(latency_total_ms) / int(sample_count)))
            if sample_count
            else None
        )
        entry.max_latency_ms = int(max_latency_ms) if max_latency_ms is not None else None
        entry.updated_at = utcnow()

    def _update_status_segment(self, result: HealthCheckResult) -> None:
        active = self.db.scalars(
            select(EndpointHealthStatusSegment)
            .where(
                EndpointHealthStatusSegment.storage_endpoint_id == result.endpoint_id,
                EndpointHealthStatusSegment.check_mode == result.check_mode,
                EndpointHealthStatusSegment.ended_at.is_(None),
            )
            .order_by(EndpointHealthStatusSegment.started_at.desc())
        ).first()
        latency_value = int(result.latency_ms) if result.latency_ms is not None and result.status != HealthCheckStatus.DOWN else None

        if active and active.status == result.status.value:
            if latency_value is not None:
                sample_count = int(active.latency_sample_count)
                if active.latency_total_ms is not None:
                    # Complete segment: accumulate the exact total so the derived
                    # average is rounded once from the precise sum instead of
                    # drifting from repeatedly re-averaging a stored mean.
                    total = int(active.latency_total_ms) + latency_value
                    active.latency_total_ms = total
                else:
                    # Incomplete segment whose raw samples were partly purged:
                    # the exact cumulative is unknowable, so continue the previous
                    # running average rather than inventing a precise total for a
                    # partial history. The total stays NULL to mark it incomplete.
                    avg = int(active.avg_latency_ms) if active.avg_latency_ms is not None else latency_value
                    total = (avg * sample_count) + latency_value
                sample_count += 1
                active.latency_sample_count = sample_count
                active.avg_latency_ms = int(round(total / sample_count))
                active.min_latency_ms = (
                    latency_value if active.min_latency_ms is None else min(int(active.min_latency_ms), latency_value)
                )
                active.max_latency_ms = (
                    latency_value if active.max_latency_ms is None else max(int(active.max_latency_ms), latency_value)
                )
            active.updated_at = utcnow()
            self.db.add(active)
            return

        if active:
            active.ended_at = result.checked_at
            active.updated_at = utcnow()
            self.db.add(active)

        self.db.add(
            EndpointHealthStatusSegment(
                storage_endpoint_id=result.endpoint_id,
                check_mode=result.check_mode,
                status=result.status.value,
                started_at=result.checked_at,
                ended_at=None,
                min_latency_ms=latency_value,
                avg_latency_ms=latency_value,
                max_latency_ms=latency_value,
                latency_sample_count=(1 if latency_value is not None else 0),
                latency_total_ms=(latency_value if latency_value is not None else 0),
                updated_at=utcnow(),
            )
        )

    @staticmethod
    def _bucket_start(timestamp: datetime, bucket_seconds: int) -> datetime:
        normalized = timestamp.replace(second=0, microsecond=0)
        if bucket_seconds <= 60:
            return normalized
        minutes = bucket_seconds // 60
        floored_minute = (normalized.minute // minutes) * minutes
        return normalized.replace(minute=floored_minute)

    def _update_rollup_bucket(self, result: HealthCheckResult) -> None:
        bucket_seconds = ROLLUP_BUCKET_SECONDS
        bucket_start = self._bucket_start(result.checked_at, bucket_seconds)
        bucket_end = bucket_start + timedelta(seconds=bucket_seconds)
        rows = self.db.execute(
            select(EndpointHealthCheck.status, EndpointHealthCheck.latency_ms).where(
                EndpointHealthCheck.storage_endpoint_id == result.endpoint_id,
                EndpointHealthCheck.check_mode == result.check_mode,
                EndpointHealthCheck.checked_at >= bucket_start,
                EndpointHealthCheck.checked_at < bucket_end,
            )
        ).all()
        counts = {
            HealthCheckStatus.UP.value: 0,
            HealthCheckStatus.DEGRADED.value: 0,
            HealthCheckStatus.DOWN.value: 0,
            HealthCheckStatus.UNKNOWN.value: 0,
        }
        latencies: list[int] = []
        for status, latency in rows:
            status_value = status
            counts[status_value] = counts.get(status_value, 0) + 1
            if latency is not None and status_value != HealthCheckStatus.DOWN.value:
                latencies.append(int(latency))

        entry_statement = select(EndpointHealthRollup).where(
            EndpointHealthRollup.storage_endpoint_id == result.endpoint_id,
            EndpointHealthRollup.check_mode == result.check_mode,
            EndpointHealthRollup.bucket_start == bucket_start,
        )
        entry = self.db.scalars(entry_statement).first()
        created = entry is None
        if created:
            entry = EndpointHealthRollup(
                storage_endpoint_id=result.endpoint_id,
                check_mode=result.check_mode,
                bucket_start=bucket_start,
            )
        self._apply_rollup_values(entry, counts, latencies)
        if created:
            try:
                add_and_flush_in_savepoint(self.db, entry)
                return
            except IntegrityError:
                entry = self.db.scalars(entry_statement).first()
                if entry is None:
                    raise
                self._apply_rollup_values(entry, counts, latencies)
        self.db.add(entry)

    @staticmethod
    def _apply_rollup_values(
        entry: EndpointHealthRollup,
        counts: dict[str, int],
        latencies: list[int],
    ) -> None:
        entry.up_count = counts.get(HealthCheckStatus.UP.value, 0)
        entry.degraded_count = counts.get(HealthCheckStatus.DEGRADED.value, 0)
        entry.down_count = counts.get(HealthCheckStatus.DOWN.value, 0)
        entry.unknown_count = counts.get(HealthCheckStatus.UNKNOWN.value, 0)
        entry.latency_sample_count = len(latencies)
        entry.latency_avg_ms = int(round(sum(latencies) / len(latencies))) if latencies else None
        entry.latency_p95_ms = percentile(latencies, 0.95) if latencies else None
        entry.updated_at = utcnow()

    def prune_history(self) -> None:
        retention_days = settings.healthcheck_retention_days
        if retention_days == 0:
            return
        cutoff = utcnow() - timedelta(days=retention_days)
        deleted_raw, deleted_rollups, deleted_segments = run_replayable_db_unit(
            self.db,
            lambda write_db: HealthCheckPersistenceService(write_db)._prune_history_once(cutoff),
        )
        total_deleted = deleted_raw + deleted_rollups + deleted_segments
        if total_deleted:
            logger.info(
                "Pruned health metrics rows before %s (raw=%s rollups=%s segments=%s)",
                cutoff.isoformat(),
                deleted_raw,
                deleted_rollups,
                deleted_segments,
            )

    def _prune_history_once(self, cutoff: datetime) -> tuple[int, int, int]:
        deleted_raw = self.db.execute(
            delete(EndpointHealthCheck)
            .where(EndpointHealthCheck.checked_at < cutoff)
            .execution_options(synchronize_session=False)
        ).rowcount or 0
        deleted_rollups = self.db.execute(
            delete(EndpointHealthRollup)
            .where(EndpointHealthRollup.bucket_start < cutoff)
            .execution_options(synchronize_session=False)
        ).rowcount or 0
        deleted_segments = self.db.execute(
            delete(EndpointHealthStatusSegment)
            .where(
                EndpointHealthStatusSegment.ended_at.isnot(None),
                EndpointHealthStatusSegment.ended_at < cutoff,
            )
            .execution_options(synchronize_session=False)
        ).rowcount or 0
        return deleted_raw, deleted_rollups, deleted_segments

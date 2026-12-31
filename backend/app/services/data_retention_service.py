# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db_transactions import commit_or_rollback, run_replayable_db_unit
from app.db import (
    CostStorageDaily,
    CostUsageDaily,
    QuotaUsageDaily,
    QuotaUsageHourly,
    UserNotification,
)
from app.utils.time import utcnow


class DataRetentionService:
    def __init__(
        self,
        db: Session,
        *,
        commit_on_success: bool = True,
        reference_now: datetime | None = None,
    ) -> None:
        self.db = db
        self.settings = get_settings()
        self.commit_on_success = commit_on_success
        self.reference_now = reference_now

    def _now(self) -> datetime:
        return self.reference_now or utcnow()

    def _delete_rows(self, model, *filters) -> int:
        result = self.db.execute(
            delete(model)
            .where(*filters)
            .execution_options(synchronize_session=False)
        )
        return int(result.rowcount or 0)

    def _purge_user_notifications_in_transaction(self) -> dict[str, Any]:
        retention_days = self.settings.user_notifications_retention_days
        if retention_days <= 0:
            return {
                "user_notifications": {
                    "retention_days": retention_days,
                    "deleted": 0,
                    "cutoff": None,
                }
            }

        cutoff = self._now() - timedelta(days=retention_days)
        deleted = self._delete_rows(
            UserNotification,
            UserNotification.created_at < cutoff,
        )
        return {
            "user_notifications": {
                "retention_days": retention_days,
                "deleted": int(deleted),
                "cutoff": cutoff.isoformat(),
            }
        }

    def purge_user_notifications(self) -> dict[str, Any]:
        if self.commit_on_success and self.db.get_bind().dialect.name == "sqlite":
            reference_now = self._now()

            def purge_once(write_db: Session) -> dict[str, Any]:
                service = DataRetentionService(
                    write_db,
                    commit_on_success=False,
                    reference_now=reference_now,
                )
                service.settings = self.settings
                return service._purge_user_notifications_in_transaction()

            return run_replayable_db_unit(self.db, purge_once)

        result = self._purge_user_notifications_in_transaction()
        if self.commit_on_success and result["user_notifications"]["deleted"]:
            commit_or_rollback(self.db)
        return result

    def _delete_expired_batch(self, model, time_column, cutoff, *, limit: int) -> int:
        def delete_batch(write_db: Session) -> int:
            expired_ids = (
                select(model.id)
                .where(time_column < cutoff)
                .order_by(time_column)
                .limit(limit)
            )
            result = write_db.execute(
                delete(model)
                .where(model.id.in_(expired_ids))
                .execution_options(synchronize_session=False)
            )
            return int(result.rowcount or 0)

        if not self.commit_on_success:
            return delete_batch(self.db)
        if self.db.get_bind().dialect.name == "sqlite":
            return run_replayable_db_unit(self.db, delete_batch)
        count = delete_batch(self.db)
        if count:
            commit_or_rollback(self.db)
        return count

    def _purge_series(self, model, time_column, cutoff, *, batch_size: int, max_rows: int) -> tuple[int, bool]:
        """Delete expired rows in bounded batches and report whether the pass capped.

        Each batch commits on its own, so an interrupted pass keeps its
        progress. The cutoff stays fixed for the whole pass, which makes the
        next run resume idempotently on the same window.
        """
        if cutoff is None:
            return 0, False
        deleted = 0
        while deleted < max_rows:
            batch_limit = min(batch_size, max_rows - deleted)
            count = self._delete_expired_batch(
                model,
                time_column,
                cutoff,
                limit=batch_limit,
            )
            deleted += count
            if count < batch_limit:
                return deleted, False
        # The per-pass work limit stopped the loop: expired rows may remain
        # and the next scheduled pass resumes from the same cutoff.
        return deleted, True

    def purge_expired_history(self) -> dict[str, Any]:
        """Purge expired quota and cost history in bounded transactional batches."""
        now = self._now()
        hourly_retention_days = int(self.settings.quota_history_hourly_retention_days)
        quota_daily_retention_days = int(self.settings.quota_history_daily_retention_days)
        cost_daily_retention_days = int(self.settings.cost_daily_retention_days)
        batch_size = max(1, int(self.settings.history_purge_batch_size))
        max_rows = max(1, int(self.settings.history_purge_max_rows_per_pass))

        hourly_cutoff = (
            None
            if hourly_retention_days <= 0
            else now - timedelta(days=hourly_retention_days)
        )
        quota_daily_cutoff = (
            None
            if quota_daily_retention_days <= 0
            else now.date() - timedelta(days=quota_daily_retention_days)
        )
        cost_cutoff = (
            None
            if cost_daily_retention_days <= 0
            else now.date() - timedelta(days=cost_daily_retention_days)
        )

        deleted_hourly, hourly_capped = self._purge_series(
            QuotaUsageHourly,
            QuotaUsageHourly.hour_ts,
            hourly_cutoff,
            batch_size=batch_size,
            max_rows=max_rows,
        )
        deleted_daily, quota_daily_capped = self._purge_series(
            QuotaUsageDaily,
            QuotaUsageDaily.day,
            quota_daily_cutoff,
            batch_size=batch_size,
            max_rows=max_rows,
        )
        deleted_usage, usage_capped = self._purge_series(
            CostUsageDaily,
            CostUsageDaily.day,
            cost_cutoff,
            batch_size=batch_size,
            max_rows=max_rows,
        )
        deleted_storage, storage_capped = self._purge_series(
            CostStorageDaily,
            CostStorageDaily.day,
            cost_cutoff,
            batch_size=batch_size,
            max_rows=max_rows,
        )
        return {
            "quota_history": {
                "hourly_retention_days": hourly_retention_days,
                "daily_retention_days": quota_daily_retention_days,
                "deleted_hourly": int(deleted_hourly),
                "deleted_daily": int(deleted_daily),
                "capped": bool(hourly_capped or quota_daily_capped),
            },
            "cost_history": {
                "daily_retention_days": cost_daily_retention_days,
                "deleted_usage_daily": int(deleted_usage),
                "deleted_storage_daily": int(deleted_storage),
                "capped": bool(usage_capped or storage_capped),
            },
        }

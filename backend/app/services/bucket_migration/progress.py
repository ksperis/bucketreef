# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from sqlalchemy import or_, select, update
import logging
from datetime import timedelta
from typing import Any, Optional

from app.core.config import get_settings
from app.core.db_transactions import run_replayable_db_unit
from app.core.sensitive_data import sanitize_error_detail, sanitized_error_log_detail
from app.db import BucketMigration, BucketMigrationEvent, BucketMigrationItem
from app.services.s3_execution_context import S3ExecutionContext
from app.services.manager_managed_buckets import ensure_manager_migration_bucket_allowed
from app.services.webhook_catalog import MIGRATION_EVENT_TYPE
from app.services.webhook_service import WebhookEventPublisher, WebhookQueueError
from app.utils.time import utcnow

from .persistence_safety import (
    bounded_event_metadata,
    DB_ERROR_MESSAGE_MAX_CHARS,
    DB_EVENT_MESSAGE_MAX_CHARS,
    json_dumps,
    sanitize_event_metadata,
    truncate_db_text,
    truncate_optional_db_text,
)
from .execution_runtime import ResolvedContext
from .workflow import ACTIVE_STATUSES, FINAL_STATUSES
logger = logging.getLogger(__name__)
settings = get_settings()


class BucketMigrationProgressMixin:
    def _renew_migration_lease(self, migration_id: int, *, worker_id: str, lease_seconds: int) -> bool:
        now = utcnow()
        lease_duration = max(15, int(lease_seconds))
        lease_until = now + timedelta(seconds=lease_duration)

        def renew_once(write_db) -> bool:
            updated = write_db.execute(
                update(BucketMigration)
                .where(
                    BucketMigration.id == migration_id,
                    BucketMigration.worker_lease_owner == worker_id,
                    or_(BucketMigration.status.in_(ACTIVE_STATUSES), BucketMigration.preparation_status == "checking", BucketMigration.maintenance_status.in_({"queued", "running"})),
                )
                .values(
                    {
                        BucketMigration.worker_lease_until: lease_until,
                        BucketMigration.updated_at: now,
                    }
                )
                .execution_options(synchronize_session=False)
            ).rowcount
            return updated == 1

        return run_replayable_db_unit(self.db, renew_once)

    def _release_migration_lease(self, migration_id: int, *, worker_id: Optional[str] = None) -> None:
        def release_once(write_db) -> None:
            statement = update(BucketMigration).where(BucketMigration.id == migration_id)
            if worker_id:
                statement = statement.where(BucketMigration.worker_lease_owner == worker_id)
            write_db.execute(
                statement.values(
                    {
                        BucketMigration.worker_lease_owner: None,
                        BucketMigration.worker_lease_until: None,
                    }
                ).execution_options(synchronize_session=False)
            )

        run_replayable_db_unit(self.db, release_once)

    def fail_migration_fatal(
        self,
        migration_id: int,
        *,
        error: Exception,
        worker_id: Optional[str] = None,
    ) -> None:
        now = utcnow()
        error_text = sanitized_error_log_detail(error or "unknown fatal error")

        def persist_failure(write_db) -> None:
            with self._using_db_session(
                write_db,
                replay_timestamp=now,
            ):
                migration = write_db.get(
                    BucketMigration,
                    migration_id,
                    populate_existing=True,
                )
                if not migration or (
                    worker_id and migration.worker_lease_owner != worker_id
                ):
                    return

                if migration.maintenance_status in {"queued", "running"}:
                    migration.maintenance_status = "failed"
                    migration.maintenance_error = error_text
                    migration.worker_lease_owner = None
                    migration.worker_lease_until = None
                    migration.updated_at = now
                    return

                if migration.status in FINAL_STATUSES:
                    if worker_id and migration.worker_lease_owner == worker_id:
                        migration.worker_lease_owner = None
                        migration.worker_lease_until = None
                        migration.updated_at = now
                    return

                migration.status = "failed"
                migration.worker_lease_owner = None
                migration.worker_lease_until = None
                migration.error_message = truncate_optional_db_text(
                    f"Fatal migration worker error: {error_text}",
                    max_chars=DB_ERROR_MESSAGE_MAX_CHARS,
                )
                migration.updated_at = now
                for item in migration.items:
                    if item.status == "running":
                        item.status = "failed"
                        if not item.error_message:
                            item.error_message = (
                                "Migration stopped due to fatal worker error."
                            )
                        item.finished_at = now
                        item.updated_at = now

                self._add_event(
                    migration,
                    level="error",
                    message="Migration failed due to fatal worker error.",
                    metadata={"error": error_text},
                )
                self._recompute_counters(migration)

        try:
            run_replayable_db_unit(self.db, persist_failure)
        except Exception:  # noqa: BLE001
            self.db.rollback()
            logger.exception(
                "Unable to persist fatal migration failure state: migration=%s worker=%s",
                migration_id,
                worker_id,
            )

    def _control_state(
        self,
        migration_id: int,
        *,
        worker_id: Optional[str] = None,
        lease_seconds: Optional[int] = None,
    ) -> str:
        migration = self.db.execute(
            select(
                BucketMigration.worker_lease_owner,
                BucketMigration.worker_lease_until,
                BucketMigration.status,
            ).where(BucketMigration.id == migration_id)
        ).one()
        if worker_id:
            if migration.worker_lease_owner != worker_id:
                return "lost_lease"
            effective_lease_seconds = max(15, int(lease_seconds or settings.bucket_migration_worker_lease_seconds))
            lease_until = migration.worker_lease_until
            refresh_window_seconds = max(5, effective_lease_seconds // 3)
            should_refresh = (
                lease_until is None
                or (lease_until - utcnow()).total_seconds() <= refresh_window_seconds
            )
            if should_refresh:
                if not self._renew_migration_lease(migration_id, worker_id=worker_id, lease_seconds=effective_lease_seconds):
                    return "lost_lease"
                migration = self.get_migration(migration_id)
        if migration.status == "cancel_requested":
            return "cancel"
        if migration.status == "pause_requested":
            return "pause"
        return "run"

    def _mark_paused(self, migration: BucketMigration) -> BucketMigration:
        migration_id = int(migration.id)
        paused_at = utcnow()

        def persist_paused(current: BucketMigration) -> None:
            current.status = "paused"
            current.worker_lease_owner = None
            current.worker_lease_until = None
            current.updated_at = paused_at
            for current_item in current.items:
                if current_item.status == "running":
                    current_item.status = "paused"
                    current_item.updated_at = paused_at
            self._add_event(current, level="info", message="Migration paused.")
            self._recompute_counters(current)

        return self._persist_migration_checkpoint(migration_id, persist_paused)

    def _release_target_write_locks(
        self,
        migration: BucketMigration,
        target_ctx: Optional[ResolvedContext],
        *,
        verify_restored: bool = False,
        preserve_awaiting: bool = False,
    ) -> list[str]:
        if not any(
            item.target_lock_applied or item.target_policy_backup is not None
            for item in migration.items
        ):
            return []
        if target_ctx is None:
            return ["target context is not available"]

        errors: list[str] = []
        for item in migration.items:
            if preserve_awaiting and item.status == "awaiting_cutover":
                continue
            if not (
                item.target_lock_applied or item.target_policy_backup is not None
            ):
                continue
            try:
                self._assert_workflow_lease()
                migration_id = int(migration.id)
                item_id = int(item.id)
                ensure_manager_migration_bucket_allowed(self.db, target_ctx.execution_context, item.target_bucket)
                expected_policy = item.target_policy_backup
                if item.target_policy_backup is not None:
                    self._restore_target_write_lock_policy(target_ctx.execution_context, item.target_bucket, item)
                else:
                    self._remove_managed_target_write_lock_statement(item.target_bucket, target_ctx.execution_context)
                if verify_restored:
                    self._verify_restored_bucket_policy(
                        target_ctx.execution_context,
                        item.target_bucket,
                        expected_policy,
                    )
                released_at = utcnow()

                def persist_release(
                    current_migration: BucketMigration,
                    current_item: BucketMigrationItem,
                ) -> None:
                    current_item.target_lock_applied = False
                    current_item.target_policy_backup = None
                    current_item.updated_at = released_at
                    self._add_event(
                        current_migration,
                        item=current_item,
                        level="info",
                        message="Target write-lock policy released.",
                    )

                self._persist_item_checkpoint(
                    migration_id,
                    item_id,
                    persist_release,
                )
            except Exception as exc:  # noqa: BLE001
                self.db.rollback()
                error_detail = sanitized_error_log_detail(exc)
                errors.append(f"{item.target_bucket}: {error_detail}")
                if item.id is not None and migration.id is not None:
                    def persist_failure(
                        current_migration: BucketMigration,
                        current_item: BucketMigrationItem,
                    ) -> None:
                        self._add_event(
                            current_migration,
                            item=current_item,
                            level="warning",
                            message="Unable to release target write-lock policy.",
                            metadata={"error": error_detail},
                        )

                    self._persist_item_checkpoint(
                        int(migration.id),
                        int(item.id),
                        persist_failure,
                    )
        return errors

    def _release_source_read_only_policies(
        self,
        migration: BucketMigration,
        source_ctx: Optional[ResolvedContext],
        *,
        verify_restored: bool = False,
    ) -> list[str]:
        if not any(
            item.read_only_applied or item.source_policy_backup is not None
            for item in migration.items
        ):
            return []
        if source_ctx is None:
            return ["source context is not available"]

        errors: list[str] = []
        for item in migration.items:
            if not (item.read_only_applied or item.source_policy_backup is not None):
                continue
            try:
                self._assert_workflow_lease()
                migration_id = int(migration.id)
                item_id = int(item.id)
                expected_policy = item.source_policy_backup
                self._restore_checked_policy(source_ctx.execution_context, item.source_bucket, expected_policy)
                if verify_restored:
                    self._verify_restored_bucket_policy(
                        source_ctx.execution_context,
                        item.source_bucket,
                        expected_policy,
                    )
                restored_at = utcnow()

                def persist_release(
                    current_migration: BucketMigration,
                    current_item: BucketMigrationItem,
                ) -> None:
                    current_item.read_only_applied = False
                    current_item.source_policy_backup = None
                    current_item.updated_at = restored_at
                    self._add_event(
                        current_migration,
                        item=current_item,
                        level="info",
                        message="Source read-only policy restored.",
                    )

                self._persist_item_checkpoint(
                    migration_id,
                    item_id,
                    persist_release,
                )
            except Exception as exc:  # noqa: BLE001
                self.db.rollback()
                error_detail = sanitized_error_log_detail(exc)
                errors.append(f"{item.source_bucket}: {error_detail}")
                if item.id is not None and migration.id is not None:
                    def persist_failure(
                        current_migration: BucketMigration,
                        current_item: BucketMigrationItem,
                    ) -> None:
                        self._add_event(
                            current_migration,
                            item=current_item,
                            level="warning",
                            message="Unable to restore source read-only policy.",
                            metadata={"error": error_detail},
                        )

                    self._persist_item_checkpoint(
                        int(migration.id),
                        int(item.id),
                        persist_failure,
                    )
        return errors

    def _verify_restored_bucket_policy(
        self,
        execution_context: S3ExecutionContext,
        bucket_name: str,
        expected_policy: Any,
    ) -> None:
        current_policy = self._configuration.get_policy(bucket_name, execution_context)
        expected = expected_policy if isinstance(expected_policy, dict) else None
        current = current_policy if isinstance(current_policy, dict) else None
        if json_dumps(expected) == json_dumps(current):
            return
        expected_state = "present" if isinstance(expected, dict) else "absent"
        current_state = "present" if isinstance(current, dict) else "absent"
        raise RuntimeError(
            f"Policy verification mismatch after restore on bucket '{bucket_name}' "
            f"(expected={expected_state}, current={current_state})"
        )

    def _mark_canceled(
        self,
        migration: BucketMigration,
        *,
        source_ctx: Optional[ResolvedContext] = None,
        target_ctx: Optional[ResolvedContext] = None,
    ) -> BucketMigration:
        source_release_errors = self._release_source_read_only_policies(migration, source_ctx, verify_restored=True)
        target_release_errors = self._release_target_write_locks(migration, target_ctx, verify_restored=True)
        release_errors = source_release_errors + target_release_errors
        migration_id = int(migration.id)
        canceled_at = utcnow()

        def persist_canceled(current: BucketMigration) -> None:
            current.status = "canceled"
            current.worker_lease_owner = None
            current.worker_lease_until = None
            current.updated_at = canceled_at
            for current_item in current.items:
                if current_item.status in {"pending", "running", "paused", "awaiting_cutover"}:
                    current_item.status = "canceled"
                    current_item.finished_at = canceled_at
                    current_item.updated_at = canceled_at
            if release_errors:
                current.error_message = truncate_optional_db_text(
                    f"Migration canceled, but {len(release_errors)} authorization restore error(s): "
                    + " | ".join(release_errors[:3]),
                    max_chars=DB_ERROR_MESSAGE_MAX_CHARS,
                )
            else:
                current.error_message = None
            self._add_event(current, level="info", message="Migration canceled.")
            self._recompute_counters(current)

        return self._persist_migration_checkpoint(migration_id, persist_canceled)

    def _ready_for_cutover(self, migration: BucketMigration) -> bool:
        if migration.mode != "pre_sync":
            return False
        awaiting = sum(item.status == "awaiting_cutover" for item in migration.items)
        if awaiting <= 0:
            return False
        completed = sum(item.status == "completed" for item in migration.items)
        return awaiting + completed == len(migration.items)

    def _mark_awaiting_cutover(self, migration: BucketMigration) -> BucketMigration:
        migration_id = int(migration.id)
        awaiting_at = utcnow()

        def persist_status(current: BucketMigration) -> None:
            self._recompute_counters(current)
            current.status = "awaiting_cutover"
            current.worker_lease_owner = None
            current.worker_lease_until = None
            current.updated_at = awaiting_at
            self._add_event(
                current,
                level="info",
                message="All items pre-synced; waiting for cutover.",
            )

        return self._persist_migration_checkpoint(migration_id, persist_status)

    def _has_pending_migration_items(self, migration: BucketMigration) -> bool:
        return any(
            item.status in {"pending", "running", "paused"}
            for item in migration.items
        )

    def _mark_migration_finished(
        self,
        migration: BucketMigration,
        *,
        target_ctx: Optional[ResolvedContext],
    ) -> BucketMigration:
        release_errors = self._release_target_write_locks(
            migration,
            target_ctx,
            verify_restored=True,
            preserve_awaiting=True,
        )

        migration_id = int(migration.id)
        finished_at = utcnow()

        def persist_status(current: BucketMigration) -> None:
            self._recompute_counters(current)
            current.status = (
                "completed_with_errors" if current.failed_items > 0 else "completed"
            )
            current.worker_lease_owner = None
            current.worker_lease_until = None
            current.updated_at = finished_at
            if release_errors:
                current.status = "completed_with_errors"
                current.error_message = truncate_optional_db_text(
                    f"Migration finished with {len(release_errors)} target lock cleanup error(s): "
                    + " | ".join(release_errors[:3]),
                    max_chars=DB_ERROR_MESSAGE_MAX_CHARS,
                )
            self._add_event(
                current,
                level="info",
                message=f"Migration finished with status '{current.status}'.",
            )

        return self._persist_migration_checkpoint(migration_id, persist_status)

    def _finalize_or_wait_cutover(
        self,
        migration: BucketMigration,
        *,
        source_ctx: Optional[ResolvedContext] = None,
        target_ctx: Optional[ResolvedContext] = None,
    ) -> BucketMigration:
        if migration.status == "cancel_requested":
            return self._mark_canceled(
                migration,
                source_ctx=source_ctx,
                target_ctx=target_ctx,
            )
        if migration.status == "pause_requested":
            return self._mark_paused(migration)

        if self._ready_for_cutover(migration):
            return self._mark_awaiting_cutover(migration)

        if self._has_pending_migration_items(migration):
            migration_id = int(migration.id)
            running_at = utcnow()

            def persist_running(current: BucketMigration) -> None:
                self._recompute_counters(current)
                current.status = "running"
                current.updated_at = running_at

            return self._persist_migration_checkpoint(
                migration_id,
                persist_running,
            )

        return self._mark_migration_finished(migration, target_ctx=target_ctx)

    def _recompute_counters(self, migration: BucketMigration) -> None:
        completed = 0
        failed = 0
        canceled = 0
        awaiting = 0
        for item in migration.items:
            if item.status == "completed":
                completed += 1
            elif item.status == "failed":
                failed += 1
            elif item.status == "canceled":
                canceled += 1
            elif item.status == "awaiting_cutover":
                awaiting += 1
        migration.total_items = len(migration.items)
        migration.completed_items = completed
        migration.failed_items = failed
        migration.canceled_items = canceled
        migration.awaiting_items = awaiting

    def _add_event(
        self,
        migration: BucketMigration,
        *,
        item: Optional[BucketMigrationItem] = None,
        level: str,
        message: str,
        metadata: Optional[dict[str, Any]] = None,
    ) -> None:
        safe_message = truncate_db_text(message, max_chars=DB_EVENT_MESSAGE_MAX_CHARS)
        safe_metadata: Optional[dict[str, Any]] = None
        if metadata is not None:
            normalized_metadata = sanitize_event_metadata(sanitize_error_detail(metadata))
            if isinstance(normalized_metadata, dict):
                safe_metadata = normalized_metadata
            else:
                safe_metadata = {"value": normalized_metadata}
        created_at = getattr(self, "_db_replay_timestamp", None) or utcnow()
        entry = BucketMigrationEvent(
            migration_id=migration.id,
            item_id=item.id if item else None,
            level=level,
            message=safe_message,
            event_metadata=bounded_event_metadata(safe_metadata),
            created_at=created_at,
        )
        self.db.add(entry)
        payload = self._build_migration_webhook_data(
            migration,
            item=item,
            level=level,
            message=safe_message,
            metadata=safe_metadata,
        )
        try:
            WebhookEventPublisher(self.db).publish_event_in_current_transaction(
                event_type=MIGRATION_EVENT_TYPE,
                data=payload,
                occurred_at=created_at,
            )
        except WebhookQueueError as exc:
            logger.warning(
                "Failed to queue webhook for bucket migration event: migration=%s item=%s error=%s",
                migration.id,
                item.id if item else None,
                exc,
            )

    def _build_migration_webhook_data(
        self,
        migration: BucketMigration,
        *,
        item: Optional[BucketMigrationItem],
        level: str,
        message: str,
        metadata: Optional[dict[str, Any]],
    ) -> dict[str, Any]:
        safe_metadata: Optional[dict[str, Any]] = None
        if metadata is not None:
            normalized_metadata = sanitize_event_metadata(metadata)
            if isinstance(normalized_metadata, dict):
                safe_metadata = normalized_metadata
            else:
                safe_metadata = {"value": normalized_metadata}

        payload: dict[str, Any] = {
            "migration": {
                "id": migration.id,
                "status": migration.status,
                "mode": migration.mode,
                "source_context_id": migration.source_context_id,
                "target_context_id": migration.target_context_id,
                "copy_bucket_settings": migration.copy_bucket_settings,
                "strong_integrity_check": migration.strong_integrity_check,
                "lock_target_writes": migration.lock_target_writes,
                "use_same_endpoint_copy": migration.use_same_endpoint_copy,
                "auto_grant_source_read_for_copy": migration.auto_grant_source_read_for_copy,
                "parallelism_max": int(migration.parallelism_max),
                "total_items": int(migration.total_items),
                "completed_items": int(migration.completed_items),
                "failed_items": int(migration.failed_items),
                "canceled_items": int(migration.canceled_items),
                "awaiting_items": int(migration.awaiting_items),
            },
            "event": {
                "level": level,
                "message": message,
                "metadata": safe_metadata,
            },
            "item": None,
        }
        if item is not None:
            payload["item"] = {
                "id": item.id,
                "source_bucket": item.source_bucket,
                "target_bucket": item.target_bucket,
                "status": item.status,
                "step": item.step,
                "objects_copied": int(item.objects_copied),
                "objects_deleted": int(item.objects_deleted),
                "error_message": item.error_message,
            }
        return payload

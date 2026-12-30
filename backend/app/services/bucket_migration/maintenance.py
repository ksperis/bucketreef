# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Explicit recovery and cleanup commands, independent of transfer outcomes."""
from __future__ import annotations

import hashlib
import time
from typing import Callable

from botocore.exceptions import ClientError

from app.core.sensitive_data import sanitized_error_log_detail
from app.models.bucket_migration import BucketMigrationMaintenanceOperation
from app.utils.aws_errors import aws_error_code
from app.utils.time import utcnow
from app.services.browser_service import BrowserService
from app.services.manager_managed_buckets import ensure_manager_migration_bucket_allowed
from app.services.bucket_listing_cache import invalidate_bucket_listing_cache_for_context
from app.services.s3_deletion import purge_bucket_contents
from app.services.bucket_ui_tags_service import BucketUiTagsService
from app.services.rgw_bucket_target import RgwBucketTarget
from app.services.storage_ops_context_resolution import (
    resolve_storage_ops_context_tenant,
)
from .command_state import MigrationCommandState
from .execution_object_models import BucketVersionEntry
from .execution_runtime import MIGRATION_USER_AGENT_MARKER
from .execution_signals import WorkerLeaseLostError
from .persistence_safety import json_dumps
from .workflow import require_action


# Multisite RGW applies version deletions to the bucket index with a delay:
# DeleteBucket can transiently answer BucketNotEmpty right after a purge that
# removed every listed version. Bucket removal is therefore retried within a
# bounded window instead of failing the whole cleanup.
BUCKET_REMOVAL_CONVERGENCE_SECONDS = 90.0
BUCKET_REMOVAL_RETRY_DELAY_SECONDS = 3.0


class BucketMigrationMaintenanceMixin:
    def request_maintenance(
        self,
        migration_id: int,
        *,
        operation: BucketMigrationMaintenanceOperation,
        confirmed: bool,
        requested_by_user_id: int | None = None,
    ):
        if operation not in {"restore_access", "cleanup_source", "cleanup_target"}:
            raise ValueError("Unknown recovery operation")
        migration = self.get_migration(migration_id)
        expected = MigrationCommandState.capture(migration)
        self._select_migration_auth_session(migration)
        operator_id = requested_by_user_id or migration.created_by_user_id
        if not {
            migration.source_context_id,
            migration.target_context_id,
        } <= self._actor_allowed_context_ids(operator_id):
            raise PermissionError("Recovery requires access to both execution contexts")
        require_action(migration, operation)
        if not confirmed:
            raise ValueError("Review the impacts and confirm this operation")
        requested_at = utcnow()

        def mutate(current) -> None:
            current.maintenance_requested_by_user_id = operator_id
            current.maintenance_error = None
            current.worker_lease_owner = None
            current.worker_lease_until = None
            current.updated_at = requested_at
            self._add_event(
                current,
                level="info",
                message=f"Recovery operation queued: {operation}.",
            )

        return self._persist_transition_command(
            expected,
            values={
                "maintenance_status": "queued",
                "maintenance_operation": operation,
            },
            mutate=mutate,
            bind_request_session=True,
        )

    def _restore_migration_access(self, migration, source, target) -> list[str]:
        errors: list[str] = []
        self._recover_preparation_effects(migration)
        errors.extend(
            self._release_source_read_only_policies(
                migration,
                source,
                verify_restored=True,
            )
        )
        errors.extend(
            self._release_target_write_locks(
                migration,
                target,
                verify_restored=True,
            )
        )
        for item in migration.items:
            clear_verification = not item.source_deleted
            clear_cleanup_error = item.source_deleted and not item.target_lock_applied
            if not (clear_verification or clear_cleanup_error):
                continue
            recovered_at = utcnow()

            def persist_item_recovery(_migration, current_item) -> None:
                if clear_verification:
                    current_item.cleanup_verification = None
                if clear_cleanup_error:
                    # Deletion succeeded; only restoration had failed. A successful
                    # recovery resolves that separate outcome.
                    current_item.cleanup_error = None
                current_item.updated_at = recovered_at

            self._persist_item_checkpoint(
                int(migration.id),
                int(item.id),
                persist_item_recovery,
            )
        if migration.status == "draft":
            migration = self._persist_migration_checkpoint(
                int(migration.id),
                lambda current: setattr(current, "preparation_status", "stale"),
            )
        return errors

    @staticmethod
    def _maintenance_item_selected(migration, item) -> bool:
        if migration.maintenance_operation == "cleanup_source":
            return item.status == "completed" and not item.source_deleted
        return item.status == "failed" and item.target_created_by_migration

    def _cleanup_failed_target(self, item, source, target, check: Callable[[], str]) -> None:
        ensure_manager_migration_bucket_allowed(self.db, target.execution_context, item.target_bucket)
        self._precheck_can_list_bucket(source, item.source_bucket)
        if self._item_execution_strategy(item) == "version_aware":
            self._precheck_version_aware_source_access(
                source,
                item.source_bucket,
                item.source_snapshot,
            )
        if not item.target_lock_applied:
            self._apply_target_write_lock_policy(target, item.target_bucket, item)
        self._delete_maintenance_bucket(target, item.target_bucket, check)
        if self._precheck_bucket_exists(target, item.target_bucket) is not False:
            raise RuntimeError("Destination removal could not be verified")
        self._remove_deleted_bucket_ui_tags(target, item.target_bucket)
        cleaned_at = utcnow()

        def persist_cleanup(_migration, current_item) -> None:
            current_item.cleanup_error = None
            current_item.target_created_by_migration = False
            current_item.target_lock_applied = False
            current_item.target_policy_backup = None
            current_item.replication_state = None
            current_item.pre_sync_done = False
            current_item.step = "create_bucket"
            current_item.updated_at = cleaned_at

        self._persist_item_checkpoint(
            int(item.migration_id),
            int(item.id),
            persist_cleanup,
        )

    def _run_cleanup_maintenance(self, migration, source, target, check: Callable[[], str]) -> list[str]:
        errors: list[str] = []
        for item in migration.items:
            if not self._maintenance_item_selected(migration, item):
                continue
            try:
                check()
                if migration.maintenance_operation == "cleanup_source":
                    self._cleanup_verified_source(item, source, target, check)
                else:
                    self._cleanup_failed_target(item, source, target, check)
                item.cleanup_error = None
            except WorkerLeaseLostError:
                raise
            except Exception as exc:
                self.db.rollback()
                cleanup_error = sanitized_error_log_detail(exc)
                errors.append(f"{item.source_bucket}: {cleanup_error}")
            else:
                cleanup_error = None
            self._assert_workflow_lease()
            updated_at = utcnow()

            def persist_result(_migration, current_item) -> None:
                current_item.cleanup_error = cleanup_error
                current_item.updated_at = updated_at

            self._persist_item_checkpoint(
                int(migration.id),
                int(item.id),
                persist_result,
            )
        return errors

    def _finish_maintenance_run(self, migration, errors: list[str]) -> None:
        migration_id = int(migration.id)
        finished_at = utcnow()

        def persist_result(current) -> None:
            current.maintenance_status = "failed" if errors else "completed"
            current.maintenance_error = " | ".join(errors[:5]) if errors else None
            current.worker_lease_owner = None
            current.worker_lease_until = None
            current.updated_at = finished_at
            self._add_event(
                current,
                level="warning" if errors else "info",
                message=(
                    "Recovery operation needs attention."
                    if errors
                    else "Recovery operation completed."
                ),
                metadata={"operation": current.maintenance_operation},
            )

        self._persist_migration_checkpoint(migration_id, persist_result)

    def run_maintenance(
        self, migration_id: int, *, worker_id=None, lease_seconds=60
    ) -> None:
        migration = self.get_migration(migration_id)
        self._bind_workflow_lease(migration_id, worker_id)
        self._assert_migration_creator_access(migration)
        started_at = utcnow()

        def mark_running(current) -> None:
            current.maintenance_status = "running"
            current.updated_at = started_at

        migration = self._persist_migration_checkpoint(migration_id, mark_running)

        def check():
            self._assert_workflow_lease()
            self.db.refresh(migration)
            self._assert_migration_creator_access(migration)
            if (
                self._control_state(
                    migration.id, worker_id=worker_id, lease_seconds=lease_seconds
                )
                == "lost_lease"
            ):
                raise WorkerLeaseLostError("Recovery lease lost")
            return "run"

        errors = []
        try:
            check()
            source = self._resolve_context(migration.source_context_id)
            target = self._resolve_context(migration.target_context_id)
            if migration.maintenance_operation == "restore_access":
                errors.extend(self._restore_migration_access(migration, source, target))
            else:
                errors.extend(
                    self._run_cleanup_maintenance(
                        migration,
                        source,
                        target,
                        check,
                    )
                )
        except WorkerLeaseLostError:
            self.db.rollback()
            raise
        except Exception as exc:
            self.db.rollback()
            errors.append(sanitized_error_log_detail(exc))
        self._finish_maintenance_run(migration, errors)

    def _iter_cleanup_fingerprint_entries(
        self,
        context,
        bucket: str,
        *,
        strategy: str,
        client,
    ):
        if strategy == "version_aware":
            for _key, timeline in self._iter_bucket_version_timelines(
                context,
                bucket,
                client=client,
            ):
                yield from timeline
            return
        yield from self._iter_bucket_objects(context, bucket, client=client)

    def _cleanup_fingerprint_entry_value(
        self,
        client,
        bucket: str,
        entry,
        *,
        check,
    ) -> dict[str, object]:
        marker = isinstance(entry, BucketVersionEntry) and entry.is_delete_marker
        value: dict[str, object] = {"key": entry.key, "delete_marker": marker}
        if marker:
            return value

        version_id = entry.version_id if isinstance(entry, BucketVersionEntry) else None
        identity = {"Bucket": bucket, "Key": entry.key}
        if version_id:
            identity["VersionId"] = version_id
        tags = client.get_object_tagging(**identity).get("TagSet")
        if not isinstance(tags, list) or any(
            not isinstance(tag, dict)
            or not isinstance(tag.get("Key"), str)
            or not isinstance(tag.get("Value"), str)
            for tag in tags
        ):
            raise RuntimeError("Object tags could not be verified")
        value["tags"] = sorted((tag["Key"], tag["Value"]) for tag in tags)
        value["sha256"] = self._stream_object_sha256(
            client,
            bucket,
            entry.key,
            version_id=version_id,
            control_check=check,
        )
        return value

    def _cleanup_fingerprint(
        self, context, bucket: str, *, strategy: str, check
    ) -> str:
        """Hash exact keys, ordered history, markers, tags and streamed SHA-256 content."""
        digest = hashlib.sha256()
        client = self._context_client(context)
        entries = self._iter_cleanup_fingerprint_entries(
            context,
            bucket,
            strategy=strategy,
            client=client,
        )
        for entry in entries:
            check()
            value = self._cleanup_fingerprint_entry_value(
                client,
                bucket,
                entry,
                check=check,
            )
            encoded = json_dumps(value).encode("utf-8")
            digest.update(len(encoded).to_bytes(8, "big"))
            digest.update(encoded)
        check()
        return digest.hexdigest()

    def _delete_maintenance_bucket(self, context, bucket: str, check) -> None:
        ensure_manager_migration_bucket_allowed(self.db, context.execution_context, bucket)
        # The migration client carries the policy's worker marker; generic bucket
        # deletion clients are deliberately denied while cleanup is in progress.
        client = self._context_client(context)
        deadline = time.monotonic() + BUCKET_REMOVAL_CONVERGENCE_SECONDS
        while True:
            check()
            result = purge_bucket_contents(
                client,
                bucket,
                include_versions=True,
                parallelism=1,
                cancel_check=check,
                tolerate_missing_bucket=True,
            )
            if result.failed_count:
                raise RuntimeError(
                    "Bucket cleanup did not remove every object/version. Retry cleanup after correcting permissions."
                )
            check()
            if not result.missing_bucket:
                self._delete_bucket_tolerating_index_lag(client, bucket)
            if self._precheck_bucket_exists(context, bucket) is False:
                break
            if time.monotonic() >= deadline:
                raise RuntimeError("Bucket removal could not be verified")
            check()
            time.sleep(BUCKET_REMOVAL_RETRY_DELAY_SECONDS)
        invalidate_bucket_listing_cache_for_context(context.execution_context)
        BrowserService().invalidate_bucket_list_cache_for_context(context.execution_context)

    @staticmethod
    def _delete_bucket_tolerating_index_lag(client, bucket: str) -> None:
        try:
            client.delete_bucket(Bucket=bucket)
        except ClientError as exc:
            code = aws_error_code(exc, lowercase=True)
            if code in {"bucketnotempty", "nosuchbucket", "notfound"}:
                # BucketNotEmpty: the bucket index has not caught up with the
                # purge yet; the caller retries. NoSuchBucket: already removed.
                return
            raise

    def _remove_deleted_bucket_ui_tags(self, context, bucket: str) -> None:
        endpoint_id = int(context.execution_context.storage_endpoint_id or 0)
        if endpoint_id > 0:
            BucketUiTagsService(self.db).remove_all_namespaces_for_bucket(
                RgwBucketTarget.create(
                    endpoint_id,
                    resolve_storage_ops_context_tenant(context.execution_context),
                    bucket,
                )
            )

    def _cleanup_verified_source(self, item, source, target, check) -> None:
        ensure_manager_migration_bucket_allowed(self.db, source.execution_context, item.source_bucket)
        ensure_manager_migration_bucket_allowed(self.db, target.execution_context, item.target_bucket)
        if not item.target_created_by_migration:
            raise RuntimeError(
                "Destination provenance is missing; source deletion is blocked"
            )
        receipt = self._verify_source_cleanup_contents(item, source, target, check)
        self._delete_verified_source_bucket(item, source, receipt=receipt, check=check)
        self._finalize_verified_source_cleanup(item, target)

    def _verify_source_cleanup_contents(self, item, source, target, check) -> dict | None:
        # Deletion always verifies the complete history, even if the original
        # transfer only needed current objects. Newly enabled versioning cannot
        # hide extra source versions from the cleanup check.
        strategy = "version_aware"
        receipt = item.cleanup_verification
        # Reapply both protections on every attempt, preserving their original backups.
        if not item.target_lock_applied:
            self._apply_target_write_lock_policy(target, item.target_bucket, item)
        else:
            self._configuration.put_policy(
                item.target_bucket,
                target.execution_context,
                self._build_target_write_lock_policy(
                    item.target_bucket,
                    item.target_policy_backup,
                    rgw_tenant=target.execution_context.rgw_tenant,
                ),
            )
        target_hash = self._cleanup_fingerprint(
            target, item.target_bucket, strategy=strategy, check=check
        )
        if receipt:
            if receipt.get("target_sha256") != target_hash:
                raise RuntimeError(
                    "Verified destination changed since deletion began. Source cleanup is blocked."
                )
        else:
            self._apply_read_only_policy(source.execution_context, item.source_bucket, item)
            source_hash = self._cleanup_fingerprint(
                source, item.source_bucket, strategy=strategy, check=check
            )
            if source_hash != target_hash:
                raise RuntimeError(
                    "Fresh SHA-256 verification found different contents, tags or version history. The source is retained."
                )
            verified_at = utcnow()
            verification = {
                "target_sha256": target_hash,
                "verified_at": verified_at.isoformat(),
            }

            def persist_verification(_migration, current_item) -> None:
                current_item.cleanup_verification = verification
                current_item.updated_at = verified_at

            _migration, item = self._persist_item_checkpoint(
                int(item.migration_id),
                int(item.id),
                persist_verification,
            )
        return receipt

    def _build_source_cleanup_policy(self, item, *, rgw_tenant: str | None = None) -> dict:
        policy = self._build_read_only_policy(
            item.source_bucket,
            item.source_policy_backup,
            rgw_tenant=rgw_tenant,
        )
        deny = policy["Statement"][-1]
        deletes = [
            action for action in deny["Action"] if action.startswith("s3:Delete")
        ]
        deny["Action"] = [
            action for action in deny["Action"] if action not in deletes
        ]
        policy["Statement"].append(
            {
                **deny,
                "Sid": "BucketReefCleanupDeleteProtection",
                "Action": deletes,
                "Condition": {
                    "StringNotLike": {
                        "aws:UserAgent": f"*{MIGRATION_USER_AGENT_MARKER}*"
                    }
                },
            }
        )
        return policy

    def _delete_verified_source_bucket(self, item, source, *, receipt, check) -> None:
        ensure_manager_migration_bucket_allowed(self.db, source.execution_context, item.source_bucket)
        check()
        source_exists = self._precheck_bucket_exists(source, item.source_bucket)
        if source_exists is None:
            raise RuntimeError("Source existence could not be verified")
        if source_exists:
            policy = self._build_source_cleanup_policy(
                item,
                rgw_tenant=source.execution_context.rgw_tenant,
            )
            if receipt:
                current_policy = self._configuration.get_policy(
                    item.source_bucket, source.execution_context
                )
                if current_policy != policy:
                    raise RuntimeError(
                        "Source protection changed after deletion began. Restore access and review the remaining source before proceeding."
                    )
            self._configuration.put_policy(item.source_bucket, source.execution_context, policy)
            check()
            self._delete_maintenance_bucket(source, item.source_bucket, check)
        if self._precheck_bucket_exists(source, item.source_bucket) is not False:
            raise RuntimeError("Source removal could not be verified")
        self._remove_deleted_bucket_ui_tags(source, item.source_bucket)

    def _finalize_verified_source_cleanup(self, item, target) -> None:
        migration_id = int(item.migration_id)
        item_id = int(item.id)
        source_deleted_at = utcnow()

        def persist_source_deleted(_migration, current_item) -> None:
            current_item.source_deleted = True
            current_item.read_only_applied = False
            current_item.source_policy_backup = None
            current_item.updated_at = source_deleted_at

        _migration, item = self._persist_item_checkpoint(
            migration_id,
            item_id,
            persist_source_deleted,
        )
        self._restore_checked_policy(
            target.execution_context,
            item.target_bucket,
            item.target_policy_backup,
        )
        target_restored_at = utcnow()

        def persist_target_restored(_migration, current_item) -> None:
            current_item.target_lock_applied = False
            current_item.target_policy_backup = None
            current_item.updated_at = target_restored_at

        self._persist_item_checkpoint(
            migration_id,
            item_id,
            persist_target_restored,
        )

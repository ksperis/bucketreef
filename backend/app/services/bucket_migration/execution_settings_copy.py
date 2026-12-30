# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, TypeVar

from app.core.sensitive_data import sanitized_error_log_detail
from app.db import BucketMigration, BucketMigrationItem
from app.models.bucket import BucketObjectLockUpdate, BucketPublicAccessBlockUpdate
from app.services.s3_client import S3OperationError
from app.services.s3_execution_context import S3ExecutionContext
from app.utils.normalize import normalize_text

from .diagnostics import MigrationSettingsCopyError

if TYPE_CHECKING:
    from .execution_item_runner import BucketMigrationItemRunnerMixin


_SourceSetting = TypeVar("_SourceSetting")
_TargetSetting = TypeVar("_TargetSetting")


@dataclass(frozen=True)
class _SettingCopyOperation:
    name: str
    failure_message: str
    action: Callable[[], None]


class _BucketSettingsCopyRunner:
    def __init__(
        self,
        *,
        service: BucketMigrationItemRunnerMixin,
        source_execution_context: S3ExecutionContext,
        source_bucket: str,
        target_execution_context: S3ExecutionContext,
        target_bucket: str,
        migration: BucketMigration,
        item: BucketMigrationItem,
        strategy: str | None = None,
    ) -> None:
        self.service = service
        self.source_execution_context = source_execution_context
        self.source_bucket = source_bucket
        self.target_execution_context = target_execution_context
        self.target_bucket = target_bucket
        self.migration = migration
        self.item = item
        if (
            migration.id is None
            or item.id is None
            or item.migration_id is None
            or item.migration_id != migration.id
        ):
            raise RuntimeError("Bucket settings copy requires a persisted migration item")
        self.strategy = strategy or service._item_execution_strategy(item)

    def run(self) -> None:
        failures: list[str] = []
        for operation in self._operations():
            self.service._assert_workflow_lease()
            try:
                operation.action()
            except (S3OperationError, ValueError) as exc:
                error_detail = sanitized_error_log_detail(exc)
                failures.append(f"{operation.name}: {error_detail}")
                self._persist_event(
                    level="error",
                    message=operation.failure_message,
                    metadata={"error": error_detail, "setting": operation.name},
                )

        if failures:
            raise MigrationSettingsCopyError(
                "Bucket settings copy failed for supported settings: "
                + "; ".join(failures[:8])
            )
        self._persist_event(
            level="info",
            message="Bucket settings copied.",
        )

    def _persist_event(
        self,
        *,
        level: str,
        message: str,
        metadata: dict[str, str] | None = None,
    ) -> None:
        event_kwargs = {
            "level": level,
            "message": message,
        }
        if metadata is not None:
            event_kwargs["metadata"] = metadata
        def persist_event(current_migration, current_item) -> None:
            self.service._add_event(
                current_migration,
                item=current_item,
                **event_kwargs,
            )

        self.migration, self.item = self.service._persist_item_checkpoint(
            int(self.migration.id),
            int(self.item.id),
            persist_event,
        )

    def _operations(self) -> tuple[_SettingCopyOperation, ...]:
        return (
            _SettingCopyOperation(
                "versioning",
                "Versioning copy failed.",
                self._copy_versioning,
            ),
            _SettingCopyOperation(
                "object_lock",
                "Object lock copy failed.",
                self._copy_object_lock,
            ),
            _SettingCopyOperation(
                "encryption",
                "Default bucket encryption copy failed.",
                self._copy_encryption,
            ),
            _SettingCopyOperation(
                "public_access_block",
                "Public access block copy failed.",
                self._copy_public_access_block,
            ),
            _SettingCopyOperation(
                "lifecycle",
                "Lifecycle copy failed.",
                self._copy_lifecycle,
            ),
            _SettingCopyOperation("cors", "CORS copy failed.", self._copy_cors),
            _SettingCopyOperation(
                "bucket_policy",
                "Policy copy failed.",
                self._copy_policy,
            ),
            _SettingCopyOperation("tags", "Tags copy failed.", self._copy_tags),
            _SettingCopyOperation(
                "access_logging",
                "Access logging copy failed.",
                self._copy_access_logging,
            ),
        )

    def _copy_versioning(self) -> None:
        if self.strategy == "version_aware":
            enabled = True
        else:
            properties = self.service._configuration.get_bucket_properties(
                self.source_bucket,
                self.source_execution_context,
            )
            enabled = normalize_text(properties.versioning_status) == "enabled"
        self.service._configuration.set_versioning(
            self.target_bucket,
            self.target_execution_context,
            enabled=enabled,
        )

    def _copy_object_lock(self) -> None:
        object_lock = self.service._configuration.get_bucket_object_lock(
            self.source_bucket,
            self.source_execution_context,
        )
        if object_lock and (
            object_lock.enabled is not None
            or object_lock.mode is not None
            or object_lock.days is not None
            or object_lock.years is not None
        ):
            self.service._configuration.set_object_lock(
                self.target_bucket,
                self.target_execution_context,
                BucketObjectLockUpdate(
                    enabled=object_lock.enabled,
                    mode=object_lock.mode,
                    days=object_lock.days,
                    years=object_lock.years,
                ),
            )

    def _copy_encryption(self) -> None:
        self._copy_optional_setting(
            read=self.service._configuration.get_bucket_encryption,
            transform=lambda encryption: list(encryption.rules),
            write=self.service._configuration.set_bucket_encryption,
            delete=self.service._configuration.delete_bucket_encryption,
        )

    def _copy_public_access_block(self) -> None:
        public_access_block = self.service._configuration.get_public_access_block(
            self.source_bucket,
            self.source_execution_context,
        )
        self.service._configuration.set_public_access_block(
            self.target_bucket,
            self.target_execution_context,
            BucketPublicAccessBlockUpdate(
                block_public_acls=bool(public_access_block.block_public_acls),
                ignore_public_acls=bool(public_access_block.ignore_public_acls),
                block_public_policy=bool(public_access_block.block_public_policy),
                restrict_public_buckets=bool(public_access_block.restrict_public_buckets),
            ),
        )

    def _copy_lifecycle(self) -> None:
        self._copy_optional_setting(
            read=self.service._configuration.get_lifecycle,
            transform=lambda lifecycle: lifecycle.rules,
            write=self.service._configuration.set_lifecycle,
            delete=self.service._configuration.delete_lifecycle,
        )

    def _copy_cors(self) -> None:
        self._copy_optional_setting(
            read=self.service._configuration.get_bucket_cors,
            transform=lambda cors: cors,
            write=self.service._configuration.set_cors,
            delete=self.service._configuration.delete_cors,
        )

    def _copy_policy(self) -> None:
        self._copy_optional_setting(
            read=self.service._configuration.get_policy,
            transform=lambda policy: policy or {},
            write=self.service._configuration.put_policy,
            delete=self.service._configuration.delete_policy,
        )

    def _copy_tags(self) -> None:
        self._copy_optional_setting(
            read=self.service._configuration.get_bucket_tags,
            transform=lambda tags: [
                {"key": tag.key, "value": tag.value} for tag in tags
            ],
            write=self.service._configuration.set_bucket_tags,
            delete=self.service._configuration.delete_bucket_tags,
        )

    def _copy_optional_setting(
        self,
        *,
        read: Callable[[str, S3ExecutionContext], _SourceSetting],
        transform: Callable[[_SourceSetting], _TargetSetting],
        write: Callable[[str, S3ExecutionContext, _TargetSetting], object],
        delete: Callable[[str, S3ExecutionContext], object],
    ) -> None:
        value = transform(
            read(self.source_bucket, self.source_execution_context)
        )
        if value:
            write(self.target_bucket, self.target_execution_context, value)
            return
        delete(self.target_bucket, self.target_execution_context)

    def _copy_access_logging(self) -> None:
        logging = self.service._configuration.get_bucket_logging(
            self.source_bucket,
            self.source_execution_context,
        )
        if not logging.enabled:
            # Migration destinations are created fresh, so they cannot have
            # logging enabled; the no-op "disable" write is skipped because
            # some RGW releases reject PutBucketLogging outright (upstream
            # Squid 19.2.x answers 405 MethodNotAllowed).
            return
        self.service._configuration.set_bucket_logging(
            self.target_bucket,
            self.target_execution_context,
            logging,
        )

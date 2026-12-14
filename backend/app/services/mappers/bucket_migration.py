# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from collections import Counter
from typing import Any, Optional

from app.services.bucket_migration.item_counts import MigrationItemCounts, migration_item_counts
from app.services.bucket_migration.precheck_reporting import count_diagnostics
from app.services.bucket_migration.workflow import available_actions, preparation_state

from app.db import BucketMigration, BucketMigrationEvent, BucketMigrationItem
from app.models.bucket_migration import (
    BucketMigrationDetail,
    BucketMigrationEventView,
    BucketMigrationItemView,
    BucketMigrationListItem,
    BucketMigrationPrecheckItemView,
    BucketMigrationPrecheckReportView,
    BucketMigrationView,
)


def load_migration_object(value: Any) -> Optional[dict[str, Any]]:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("Persisted bucket migration JSON must be an object")
    return value


def _precheck_report_items(report: dict[str, Any]) -> list[Any]:
    raw_items = report.get("items")
    if not isinstance(raw_items, list):
        raise ValueError("Persisted bucket migration precheck items must be a list")
    return raw_items


def migration_precheck_report_to_view(
    value: Any,
) -> Optional[BucketMigrationPrecheckReportView]:
    report = load_migration_object(value)
    if report is None:
        return None
    migration_counts = count_diagnostics(report["checks"])
    errors = migration_counts.blocking_errors
    warnings = migration_counts.warnings
    items: list[BucketMigrationPrecheckItemView] = []
    for raw_item in _precheck_report_items(report):
        if not isinstance(raw_item, dict):
            raise ValueError("Persisted bucket migration precheck item must be an object")
        checks = raw_item["checks"]
        counts = count_diagnostics(checks)
        errors += counts.blocking_errors
        warnings += counts.warnings
        items.append(
            BucketMigrationPrecheckItemView(
                item_id=raw_item["item_id"],
                source_bucket=raw_item["source_bucket"],
                strategy=raw_item["strategy"],
                state=raw_item["state"],
                blocking=counts.blocking,
                warnings=counts.warnings,
                settings_copied=raw_item["settings_copied"],
                settings_omitted=raw_item["settings_omitted"],
                source_object_count=raw_item.get("source_object_count"),
                checks=checks,
            )
        )
    return BucketMigrationPrecheckReportView(
        errors=errors,
        warnings=warnings,
        checks=report["checks"],
        items=items,
    )


def bucket_migration_item_to_view(item: BucketMigrationItem) -> BucketMigrationItemView:
    return BucketMigrationItemView(
        id=item.id,
        source_bucket=item.source_bucket,
        target_bucket=item.target_bucket,
        status=item.status,
        step=item.step,
        read_only_applied=item.read_only_applied,
        target_lock_applied=item.target_lock_applied,
        target_created_by_migration=item.target_created_by_migration,
        recovery_required=bool(item.preparation_effects),
        source_deleted=item.source_deleted,
        cleanup_error=item.cleanup_error,
        objects_copied=int(item.objects_copied),
        different_count=item.different_count,
        only_source_count=item.only_source_count,
        only_target_count=item.only_target_count,
        diff_sample=load_migration_object(item.diff_sample),
        error_message=item.error_message,
    )


def bucket_migration_event_to_view(entry: BucketMigrationEvent) -> BucketMigrationEventView:
    return BucketMigrationEventView(
        id=entry.id,
        message=entry.message,
        created_at=entry.created_at,
    )


def _bucket_migration_to_view(migration: BucketMigration, counts: MigrationItemCounts) -> BucketMigrationView:
    report = migration_precheck_report_to_view(migration.precheck_report)
    return BucketMigrationView(
        id=migration.id,
        source_context_id=migration.source_context_id,
        target_context_id=migration.target_context_id,
        mode=migration.mode,
        copy_bucket_settings=migration.copy_bucket_settings,
        lock_target_writes=migration.lock_target_writes,
        use_same_endpoint_copy=migration.use_same_endpoint_copy,
        auto_grant_source_read_for_copy=migration.auto_grant_source_read_for_copy,
        status=migration.status,
        precheck_report=report,
        precheck_checked_at=migration.precheck_checked_at,
        configuration_revision=migration.configuration_revision,
        preparation_status=preparation_state(migration),
        preparation_active_checks=migration.preparation_active_checks,
        preparation_completed_items=len(report.items) if report is not None else 0,
        maintenance_operation=migration.maintenance_operation,
        maintenance_status=migration.maintenance_status,
        maintenance_error=migration.maintenance_error,
        available_actions=available_actions(migration),
        **counts,
        error_message=migration.error_message,
        updated_at=migration.updated_at,
    )


def bucket_migration_to_list_item(migration: BucketMigration, counts: MigrationItemCounts) -> BucketMigrationListItem:
    report = load_migration_object(migration.precheck_report)
    return BucketMigrationListItem(
        id=migration.id,
        source_context_id=migration.source_context_id,
        target_context_id=migration.target_context_id,
        status=migration.status,
        precheck_checked_at=migration.precheck_checked_at,
        preparation_status=preparation_state(migration),
        preparation_completed_items=len(_precheck_report_items(report)) if report is not None else 0,
        maintenance_status=migration.maintenance_status,
        **counts,
        updated_at=migration.updated_at,
    )


def bucket_migration_to_detail(
    migration: BucketMigration,
    *,
    items: list[BucketMigrationItem],
    recent_events: list[BucketMigrationEvent],
) -> BucketMigrationDetail:
    base = _bucket_migration_to_view(migration, migration_item_counts(Counter(item.status for item in items)))
    return BucketMigrationDetail(
        **base.model_dump(),
        items=[bucket_migration_item_to_view(item) for item in items],
        recent_events=[bucket_migration_event_to_view(event) for event in recent_events],
    )

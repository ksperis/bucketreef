# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any, Literal

from app.core.sensitive_data import sanitized_error_log_detail, sanitize_error_detail
from app.models.bucket_migration import BucketMigrationDiagnostic


SUPPORTED_BUCKET_SETTINGS = (
    "versioning",
    "object_lock",
    "encryption",
    "public_access_block",
    "lifecycle",
    "cors",
    "tags",
    "access_logging",
    "bucket_policy",
)
UNSUPPORTED_BUCKET_SETTINGS = (
    "acl",
    "website",
    "notifications",
    "replication",
)


@dataclass(frozen=True)
class PrecheckDiagnosticCounts:
    blocking_errors: int
    warnings: int
    blocking: bool


def report_diagnostics(report: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield from report["checks"]
    for item in report["items"]:
        yield from item["checks"]


def create_precheck_report(*, checked_at: Any) -> dict[str, Any]:
    return {
        "status": "pending",
        "checked_at": checked_at.isoformat(),
        "contexts": {},
        "items": [],
        "checks": [],
        "capabilities": {},
        "unsupported_features": [],
    }


def build_diagnostic(
    *,
    code: str,
    severity: Literal["info", "warning", "error"],
    blocking: bool,
    scope: str,
    message: str,
    details: dict[str, Any] | None = None,
    permission: str | None = None,
    context_id: str | None = None,
    bucket: str | None = None,
) -> dict[str, Any]:
    remediation = impact = None
    if blocking:
        remediation = "Review the indicated context permissions or configuration, then run checks again."
        impact = "Copy cannot start until this check is resolved."
    if code == "target_exists" and blocking:
        remediation = "Choose a new destination name."
    if permission:
        remediation = f"Allow {permission} for this execution identity, then run checks again."
    if code == "preparation_interrupted":
        remediation = "Restore access if required, then run checks again."
        impact = None
    return BucketMigrationDiagnostic(
        code=code,
        severity=severity,
        blocking=blocking,
        scope=scope,
        message=sanitized_error_log_detail(message),
        remediation=remediation,
        impact=impact,
        permission=permission,
        context_id=context_id,
        bucket=bucket,
        details=sanitize_error_detail(details) if details else None,
    ).model_dump(mode="json")


def count_diagnostics(entries: Iterable[dict[str, Any]]) -> PrecheckDiagnosticCounts:
    blocking_errors = warnings = 0
    blocking = False
    for entry in entries:
        severity = entry["severity"]
        blocks = bool(entry["blocking"])
        blocking_errors += severity == "error" and blocks
        warnings += severity == "warning"
        blocking |= blocks
    return PrecheckDiagnosticCounts(blocking_errors=blocking_errors, warnings=warnings, blocking=blocking)


def planned_bucket_settings(
    *,
    profile: dict[str, Any] | None,
    strategy: str,
    copy_bucket_settings: bool,
) -> tuple[list[str], list[str]]:
    configured = (profile or {}).get("supported_settings", {})
    availability = (profile or {}).get("feature_availability", {})
    copied = [
        name
        for name in SUPPORTED_BUCKET_SETTINGS
        if copy_bucket_settings
        and configured.get(name)
        and availability.get(name, {}).get("state", "available") == "available"
    ]
    if strategy == "version_aware" and "versioning" not in copied:
        copied.insert(0, "versioning")
    omitted = [
        name
        for name in (*SUPPORTED_BUCKET_SETTINGS, *UNSUPPORTED_BUCKET_SETTINGS)
        if name not in copied
    ]
    return copied, omitted


def build_planned_item_report(
    *,
    item: Any,
    source_object_count: int | None,
    target_object_count: int | None,
    source_profile: dict[str, Any] | None,
    target_profile: dict[str, Any] | None,
    strategy: str,
    checks: list[dict[str, Any]],
    copy_bucket_settings: bool,
    active_checks_enabled: bool,
) -> dict[str, Any]:
    settings_copied, settings_omitted = planned_bucket_settings(
        profile=source_profile,
        strategy=strategy,
        copy_bucket_settings=copy_bucket_settings,
    )
    return {
        "item_id": item.id,
        "source_bucket": item.source_bucket,
        "target_bucket": item.target_bucket,
        "strategy": strategy,
        "state": _planned_item_state(checks, active_checks_enabled=active_checks_enabled),
        "settings_copied": settings_copied,
        "settings_omitted": settings_omitted,
        "source_object_count": source_object_count,
        "target_object_count": target_object_count,
        "source_profile": source_profile,
        "target_profile": target_profile,
        "checks": checks,
    }


def _planned_item_state(
    checks: list[dict[str, Any]],
    *,
    active_checks_enabled: bool,
) -> str:
    only_active_pending = all(
        not entry["blocking"] or entry["code"] == "active_checks_required"
        for entry in checks
    )
    if only_active_pending and not active_checks_enabled:
        return "unverified"
    counts = count_diagnostics(checks)
    if counts.blocking_errors:
        return "blocked"
    if counts.warnings:
        return "warning"
    return "ready"

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Manager protections for Portal-owned bucket resources."""
from __future__ import annotations

from collections import Counter
import json
import re
from typing import Any, Literal

from sqlalchemy.orm import Session

from app.core.domain_errors import ResourceConflictError
from app.db import ManagedPrivateAccess, PortalStorageSpaceMetadata, S3Account
from app.services.bucket_configuration_service import BucketConfigurationService
from app.services.managed_resource_naming import (
    PORTAL_LIFECYCLE_RULE_IDS,
    PORTAL_STORAGE_SPACE_ACCESS_SID,
    PORTAL_STORAGE_SPACE_ARCHIVED_SID,
    PORTAL_STORAGE_SPACE_PRIVATE_SID,
    PORTAL_STORAGE_SPACE_SHARE_SID_PREFIX,
    portal_access_log_bucket_name,
)
from app.services.s3_execution_context import S3ExecutionContext

ManagementSource = Literal["portal", "portal_logs"]
_BOUNDARY_SIDS = {
    PORTAL_STORAGE_SPACE_ACCESS_SID,
    PORTAL_STORAGE_SPACE_ARCHIVED_SID,
    PORTAL_STORAGE_SPACE_PRIVATE_SID,
}


def _account_id(db: Session, context: S3ExecutionContext) -> int | None:
    if context.context_kind in ("account", "portal_account"):
        return context.id
    if context.context_kind != "connection":
        return None
    if context.s3_connection_id is not None:
        source_id = db.query(ManagedPrivateAccess.source_context_id).filter(
            ManagedPrivateAccess.s3_connection_id == context.s3_connection_id,
            ManagedPrivateAccess.source_context_type == "account",
        ).scalar()
        if source_id is not None:
            return source_id
    if context.rgw_account_id and context.storage_endpoint_id is not None:
        return db.query(S3Account.id).filter(
            S3Account.rgw_account_id == context.rgw_account_id,
            S3Account.storage_endpoint_id == context.storage_endpoint_id,
            S3Account.rgw_tenant == (context.rgw_tenant or ""),
        ).scalar()
    return None


def managed_bucket_sources(
    db: Session, context: S3ExecutionContext, bucket_names: set[str]
) -> dict[str, ManagementSource]:
    if not bucket_names:
        return {}
    account_id = _account_id(db, context)
    if account_id is None:
        return {}
    account = db.query(S3Account.id, S3Account.name, S3Account.rgw_account_id).filter(
        S3Account.id == account_id
    ).one_or_none()
    if account is None:
        return {}
    sources: dict[str, ManagementSource] = {
        name: "portal"
        for (name,) in db.query(PortalStorageSpaceMetadata.bucket_name).filter(
            PortalStorageSpaceMetadata.account_id == account_id,
            PortalStorageSpaceMetadata.bucket_name.in_(bucket_names),
        ).all()
    }
    log_bucket = portal_access_log_bucket_name(account.id, account.rgw_account_id, account.name)
    # The account name is part of the digest and may have changed since provisioning.
    # The generated namespace also includes the stable account ID.
    log_pattern = re.compile(rf"bkr-portal-access-logs-{account_id}-[0-9a-f]{{8}}")
    for name in bucket_names:
        if name == log_bucket or log_pattern.fullmatch(name):
            sources[name] = "portal_logs"
    return sources


def ensure_manager_bucket_removal_allowed(
    db: Session, context: S3ExecutionContext, bucket_names: set[str]
) -> None:
    if managed_bucket_sources(db, context, bucket_names):
        raise ResourceConflictError(
            "Portal-managed buckets cannot be deleted or purged from Manager."
        )


def ensure_manager_bucket_quota_allowed(db: Session, context: S3ExecutionContext, bucket_name: str) -> None:
    if managed_bucket_sources(db, context, {bucket_name}).get(bucket_name) == "portal_logs":
        raise ResourceConflictError("This technical bucket configuration is managed by Portal.")


def ensure_manager_migration_bucket_allowed(db: Session, context: S3ExecutionContext, bucket: str) -> None:
    if managed_bucket_sources(db, context, {bucket}):
        raise ValueError(f"Bucket '{bucket}' is managed by Portal. Manager migration cannot modify it.")


def _statements(policy: dict | None) -> list[dict]:
    if not isinstance(policy, dict) or "raw" in policy:
        raise ResourceConflictError("Portal bucket policy must be readable before editing.")
    statements = policy.get("Statement")
    if isinstance(statements, dict):
        statements = [statements]
    if not isinstance(statements, list) or any(not isinstance(item, dict) for item in statements):
        raise ResourceConflictError("Portal bucket policy must contain valid statements.")
    return statements


def _protected_entries(entries: list[dict], key: str, predicate) -> Counter:
    return Counter(
        json.dumps(entry, sort_keys=True, separators=(",", ":"))
        for entry in entries
        if predicate(entry.get(key))
    )


def validate_portal_policy_update(current: dict | None, proposed: dict) -> None:
    previous = _statements(current)
    requested = _statements(proposed)
    boundary = [entry for entry in previous if isinstance(entry.get("Sid"), str) and entry["Sid"] in _BOUNDARY_SIDS]
    if len(boundary) != 1 or boundary[0].get("Effect") != "Deny":
        raise ResourceConflictError("Portal access boundary is missing or invalid. Repair it in Portal first.")
    def reserved(sid: Any) -> bool:
        return isinstance(sid, str) and sid.startswith(PORTAL_STORAGE_SPACE_SHARE_SID_PREFIX)
    if (
        _protected_entries(previous, "Sid", reserved) != _protected_entries(requested, "Sid", reserved)
        or current.get("Version") != proposed.get("Version")
    ):
        raise ResourceConflictError("Portal-managed bucket policy statements must remain unchanged.")


def validate_portal_lifecycle_update(current: list[dict], proposed: list[dict]) -> None:
    def reserved(rule_id: Any) -> bool:
        return isinstance(rule_id, str) and rule_id in PORTAL_LIFECYCLE_RULE_IDS
    if _protected_entries(current, "ID", reserved) != _protected_entries(proposed, "ID", reserved):
        raise ResourceConflictError("Portal-managed lifecycle rules must remain unchanged.")


class ManagerManagedBucketGuard:
    def __init__(self, db: Session, configuration_service: BucketConfigurationService):
        self.db = db
        self.configuration_service = configuration_service

    def validate(
        self, context: S3ExecutionContext, bucket_name: str, area: str,
        *, payload: Any = None, deleting: bool = False,
    ) -> None:
        source = managed_bucket_sources(self.db, context, {bucket_name}).get(bucket_name)
        if source is None:
            return
        if source == "portal_logs" or area in ("versioning", "logging"):
            raise ResourceConflictError("This bucket configuration is managed by Portal.")
        if area == "policy":
            if deleting:
                raise ResourceConflictError("The Portal access boundary cannot be deleted.")
            validate_portal_policy_update(
                self.configuration_service.get_policy(bucket_name, context), payload.policy
            )
        elif area == "lifecycle":
            current = self.configuration_service.get_lifecycle(bucket_name, context).rules
            validate_portal_lifecycle_update(current, [] if deleting else payload.rules)

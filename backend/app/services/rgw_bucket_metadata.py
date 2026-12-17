# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from datetime import datetime, timezone
from typing import Literal

from app.models.bucket_listing import BucketListingSummary
from app.utils.normalize import normalize_optional_scalar, normalize_optional_string
from app.utils.quota_stats import extract_quota_limits
from app.utils.rgw_identifiers import is_rgw_account_id
from app.utils.usage_stats import extract_usage_stats


BucketOwnerKind = Literal["account", "user"]


def split_tenant_uid(value: str) -> tuple[str | None, str]:
    if "$" in value:
        tenant, uid = value.split("$", 1)
        return normalize_optional_string(tenant), uid.strip()
    return None, value.strip()


def owner_kind_from_owner(owner_id: str | None) -> BucketOwnerKind | None:
    if not owner_id:
        return None
    return "account" if is_rgw_account_id(owner_id) else "user"


def extract_bucket_owner_scope(entry: dict) -> tuple[str | None, str | None]:
    if not isinstance(entry, dict):
        return None, None
    tenant = normalize_optional_scalar(entry.get("tenant"))
    owner = normalize_optional_scalar(entry.get("owner"))
    if owner and "$" in owner:
        split_tenant, split_uid = split_tenant_uid(owner)
        if split_tenant:
            tenant = split_tenant
        owner = split_uid or None
    return tenant, owner


def resolve_bucket_owner_identity(entry: dict) -> tuple[str | None, str | None]:
    tenant, owner = extract_bucket_owner_scope(entry)
    if not owner:
        return None, None
    if is_rgw_account_id(owner):
        return owner, None
    if tenant:
        return None, f"{tenant}${owner}"
    return None, owner


def extract_bucket_creation_date(entry: dict) -> datetime | None:
    value = entry.get("creation_time")
    if not isinstance(value, str):
        return None
    try:
        created = datetime.fromisoformat(value)
    except ValueError:
        return None
    return created.astimezone(timezone.utc) if created.tzinfo is not None else None


def build_bucket_summary(entry: dict) -> BucketListingSummary | None:
    if not isinstance(entry, dict):
        return None
    bucket_name, tenant, tenant_metadata_resolved = extract_bucket_identity(entry)
    if not bucket_name:
        return None
    owner = normalize_optional_scalar(entry.get("owner"))
    usage_bytes, objects = extract_usage_stats(entry.get("usage"))
    quota = entry.get("bucket_quota") or entry.get("quota")
    quota_size, quota_objects = extract_quota_limits(
        {"bucket_quota": quota},
        keys=("bucket_quota",),
    )
    return BucketListingSummary(
        name=bucket_name,
        tenant=tenant,
        tenant_metadata_resolved=tenant_metadata_resolved,
        owner=owner,
        used_bytes=usage_bytes,
        object_count=objects,
        quota_max_size_bytes=quota_size,
        quota_max_objects=quota_objects,
    )


def extract_bucket_identity(entry: dict) -> tuple[str | None, str | None, bool]:
    if not isinstance(entry, dict):
        return None, None, False
    name = entry.get("name")
    if not name and isinstance(entry.get("bucket"), str):
        name = entry.get("bucket")
    bucket_name = str(name or "").strip()
    if not bucket_name:
        return None, None, False

    tenant = normalize_optional_scalar(entry.get("tenant"))
    tenant_metadata_resolved = "tenant" in entry and entry.get("tenant") is not None
    if "/" in bucket_name:
        qualified_tenant, unqualified_name = bucket_name.split("/", 1)
        qualified_tenant = qualified_tenant.strip()
        unqualified_name = unqualified_name.strip()
        if qualified_tenant and unqualified_name and (tenant is None or tenant == qualified_tenant):
            bucket_name = unqualified_name
            tenant = tenant or qualified_tenant
            tenant_metadata_resolved = True
    return bucket_name, tenant, tenant_metadata_resolved


def extract_bucket_name(entry: dict) -> str | None:
    bucket_name, _tenant, _tenant_metadata_resolved = extract_bucket_identity(entry)
    return bucket_name

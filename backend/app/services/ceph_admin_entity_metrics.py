# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from datetime import datetime, timezone
from typing import Any

from app.models.ceph_admin import CephAdminEntityMetrics
from app.services.rgw_admin import RGWAdminError
from app.utils.rgw_payloads import extract_bucket_list
from app.utils.usage_stats import summarize_bucket_usage


def read_metric_bucket_entries(payload: Any) -> list[dict]:
    entries = payload.get("buckets") if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        raise RGWAdminError("RGW did not return a bucket list")
    buckets = extract_bucket_list(payload)
    if len(buckets) != len(entries):
        raise RGWAdminError("RGW returned malformed bucket entries")
    return buckets


def build_entity_metrics(entries: list[dict], *, summary: bool = False) -> CephAdminEntityMetrics:
    bucket_usage, total_bytes, total_objects, bucket_count = summarize_bucket_usage(entries)
    if bucket_count != len(entries):
        raise RGWAdminError("RGW returned buckets without names")
    if not bucket_count:
        total_bytes = total_objects = 0
    if any(bucket["used_bytes"] is None for bucket in bucket_usage):
        total_bytes = None
    if any(bucket["object_count"] is None for bucket in bucket_usage):
        total_objects = None
    return CephAdminEntityMetrics(
        total_bytes=total_bytes,
        total_objects=total_objects,
        bucket_count=bucket_count,
        bucket_usage=[] if summary else bucket_usage,
        generated_at=datetime.now(timezone.utc).replace(microsecond=0),
    )

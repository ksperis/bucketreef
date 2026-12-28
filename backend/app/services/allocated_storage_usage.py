# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Use the native owner, not the Account root User, for allocation statistics."""
from app.services.rgw_admin import RGWAdminClient
from app.utils.rgw_payloads import rgw_qualified_uid
from app.utils.usage_stats import extract_usage_stats


def verified_allocated_usage(
    admin: RGWAdminClient, *, account_id: str | None, uid: str | None, tenant: str,
) -> tuple[int, int, int]:
    if account_id:
        payload = admin.get_all_buckets(account_id=account_id, with_stats=True)
        owner = account_id
    elif uid:
        payload = admin.get_all_buckets(uid=uid, tenant=tenant or None, with_stats=True)
        owner = rgw_qualified_uid(uid, tenant)
    else:
        raise ValueError("RGW identity is unavailable.")
    buckets = payload.get("buckets") if isinstance(payload, dict) else payload
    if not isinstance(buckets, list):
        raise ValueError("RGW usage could not be verified.")
    total_bytes = total_objects = 0
    for bucket in buckets:
        if not isinstance(bucket, dict) or bucket.get("owner") != owner:
            raise ValueError("RGW usage could not be verified.")
        usage = bucket.get("usage")
        used, objects = (0, 0) if usage == {} else extract_usage_stats(usage)
        if type(used) is not int or used < 0 or type(objects) is not int or objects < 0:
            raise ValueError("RGW usage could not be verified.")
        total_bytes += used
        total_objects += objects
    return total_bytes, total_objects, len(buckets)

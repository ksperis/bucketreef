# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Optional

from app.services.rgw_admin_transport import RGWAdminOperationResponse
from app.services.rgw_bucket_target import RgwBucketTarget
from app.utils.rgw_identifiers import is_rgw_account_id
from app.utils.rgw_payloads import rgw_qualified_uid


def _bucket_owner_operation_params(
    bucket: RgwBucketTarget,
    *,
    uid: str | None,
    account_id: str | None,
) -> dict[str, str]:
    if bool(uid) == bool(account_id):
        raise ValueError("Exactly one of uid or account_id is required")
    # RGW infers the bucket tenant from uid unless bucket includes a slash.
    # The leading slash selects the default bucket tenant explicitly.
    params = {"bucket": f"{bucket.tenant}/{bucket.name}", "format": "json"}
    if account_id:
        params["account-id"] = account_id
    else:
        params["uid"] = rgw_qualified_uid(uid or "")
    return params


class RGWAdminBucketOperations:
    def get_bucket_info(
        self,
        bucket: str,
        tenant: Optional[str] = None,
        uid: Optional[str] = None,
        stats: bool = True,
        allow_not_found: bool = True,
    ) -> Optional[Dict[str, Any]]:
        # Squid bucket stats derives the tenant from uid and does not strip a
        # tenant/ prefix from the name. Owner-scoped reads must send a bare name.
        identifier = bucket if uid else self._admin_bucket_identifier(bucket, tenant)
        params: Dict[str, Any] = {"bucket": identifier, "format": "json"}
        if uid:
            params["uid"] = rgw_qualified_uid(uid, tenant)
        if stats:
            params["stats"] = "true"
        result = self._request(
            "GET",
            "/admin/bucket",
            params=params,
            allow_not_found=allow_not_found,
        )
        if result.get("not_found"):
            return None
        return result

    @staticmethod
    def _admin_bucket_identifier(
        bucket: str,
        tenant: Optional[str] = None,
    ) -> str:
        if tenant and not bucket.startswith(f"{tenant}/"):
            return f"{tenant}/{bucket}"
        return bucket

    def delete_bucket_operation(
        self,
        bucket: str,
        *,
        tenant: Optional[str] = None,
        purge_objects: bool = False,
        bypass_gc: bool = False,
    ) -> RGWAdminOperationResponse:
        params: Dict[str, Any] = {
            "bucket": self._admin_bucket_identifier(bucket, tenant),
            "format": "json",
        }
        # Ceph Squid resolves a tenant-qualified bucket name correctly for
        # DELETE, while combining that name with a separate tenant parameter
        # can return NoSuchBucket. Keep the tenant in the bucket identifier.
        if purge_objects:
            params["purge-objects"] = "true"
        if bypass_gc:
            params["bypass-gc"] = "true"
        return self._request_operation("DELETE", "/admin/bucket", params=params)

    def unlink_bucket_operation(
        self,
        bucket: RgwBucketTarget,
        *,
        uid: Optional[str] = None,
        account_id: Optional[str] = None,
    ) -> RGWAdminOperationResponse:
        params = _bucket_owner_operation_params(bucket, uid=uid, account_id=account_id)
        return self._request_operation(
            "POST",
            "/admin/bucket",
            params=params,
        )

    def link_bucket_operation(
        self,
        bucket: RgwBucketTarget,
        *,
        uid: Optional[str] = None,
        account_id: Optional[str] = None,
        bucket_id: Optional[str] = None,
    ) -> RGWAdminOperationResponse:
        params = _bucket_owner_operation_params(bucket, uid=uid, account_id=account_id)
        if bucket_id:
            params["bucket-id"] = bucket_id
        return self._request_operation("PUT", "/admin/bucket", params=params)

    def check_bucket_index_operation(
        self,
        bucket: str,
        *,
        tenant: Optional[str] = None,
        check_objects: bool = False,
        fix: bool = False,
    ) -> RGWAdminOperationResponse:
        params: Dict[str, Any] = {
            "bucket": self._admin_bucket_identifier(bucket, tenant),
            "index": "",
            "format": "json",
        }
        if check_objects:
            params["check-objects"] = "true"
        if fix:
            params["fix"] = "true"
        return self._request_operation("GET", "/admin/bucket", params=params)

    @staticmethod
    def _format_usage_timestamp(value: Any) -> str:
        if isinstance(value, datetime):
            normalized = value.astimezone(timezone.utc) if value.tzinfo else value
            return normalized.replace(microsecond=0).strftime("%Y-%m-%d %H:%M:%S")
        return str(value)

    def get_usage(
        self,
        uid: Optional[str] = None,
        start: Optional[Any] = None,
        end: Optional[Any] = None,
        show_entries: bool = True,
        show_summary: bool = True,
        bucket: Optional[str] = None,
        tenant: Optional[str] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {"format": "json"}
        if uid:
            params["uid"] = uid if is_rgw_account_id(uid) else rgw_qualified_uid(uid, tenant)
        if tenant:
            params["tenant"] = tenant
        if bucket:
            params["bucket"] = bucket
        if start:
            params["start"] = self._format_usage_timestamp(start)
        if end:
            params["end"] = self._format_usage_timestamp(end)
        if show_entries:
            params["show-entries"] = "true"
        if show_summary:
            params["show-summary"] = "true"
        return self._request(
            "GET",
            "/admin/usage",
            params=params,
            allow_not_found=True,
        )

    def get_all_buckets(
        self,
        uid: Optional[str] = None,
        with_stats: bool = False,
        tenant: Optional[str] = None,
        *,
        account_id: Optional[str] = None,
    ) -> Dict[str, Any] | list[Any]:
        params: Dict[str, Any] = {"format": "json"}
        if account_id:
            if uid or tenant:
                raise ValueError("An account bucket listing cannot also select a user or tenant.")
            params["account-id"] = account_id
        if uid:
            params["uid"] = rgw_qualified_uid(uid, tenant)
        timeout: Optional[float] = None
        if with_stats:
            params["stats"] = "true"
            timeout = self.bucket_list_stats_timeout_seconds
        return self._request(
            "GET",
            "/admin/bucket",
            params=params,
            timeout=timeout,
        )

    def set_bucket_quota(
        self,
        bucket: str,
        tenant: Optional[str] = None,
        uid: Optional[str] = None,
        max_size_bytes: Optional[int] = None,
        max_objects: Optional[int] = None,
        enabled: bool = True,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "bucket": bucket,
            "quota": "",
            "quota-scope": "bucket",
            "format": "json",
        }
        if uid:
            params["uid"] = rgw_qualified_uid(uid, tenant)
        if max_size_bytes is not None:
            params["max-size-kb"] = int(max_size_bytes // 1024)
        if max_objects is not None:
            params["max-objects"] = int(max_objects)
        if enabled:
            params["enabled"] = "true"
        return self._request(
            "PUT",
            "/admin/bucket",
            params=params,
            data=None,
            allow_not_found=True,
            allow_not_implemented=True,
        )

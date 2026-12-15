# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

from app.db import S3Account, StorageEndpoint
from app.models.s3_account import S3AccountUpdate
from app.services.rgw_admin import RGWAdminClient, RGWAdminError
from app.services.rgw_quota_update import (
    RgwQuotaUpdate,
    execute_rgw_quota_update,
    prepare_rgw_quota_patch,
    prepare_rgw_quota_update,
)
from app.services.s3_account_rgw_context_service import S3AccountRgwContextService
from app.services.storage_endpoint_admin_permissions import require_endpoint_permissions
from app.utils.quota_stats import extract_rgw_account_limit, extract_rgw_account_quota_state
from app.utils.rgw_payloads import extract_rgw_account_ids


ACCOUNT_LIMIT_FIELDS = frozenset({"max_buckets", "max_users", "max_roles", "max_groups"})
ACCOUNT_QUOTA_FIELDS = frozenset({"quota_max_size_bytes", "quota_max_objects"})


@dataclass(frozen=True)
class S3AccountRgwSettingsSnapshot:
    admin: RGWAdminClient
    account_id: str
    limits: dict[str, int]
    quota: RgwQuotaUpdate | None


class S3AccountRgwSettingsService:
    """Capture and apply managed RGW account settings per endpoint."""

    def __init__(self, rgw_context: S3AccountRgwContextService) -> None:
        self.rgw_context = rgw_context

    def set_quota(
        self,
        account: S3Account,
        max_size_bytes: int | None,
        max_objects: int | None,
    ) -> None:
        endpoint = self.rgw_context.resolve_storage_endpoint(account.storage_endpoint_id)
        admin = self._resolve_admin(endpoint)
        self._apply_quota(admin, account.rgw_account_id, prepare_rgw_quota_update(max_size_bytes, max_objects))

    def _resolve_admin(self, endpoint: StorageEndpoint) -> RGWAdminClient:
        admin = self.rgw_context.admin_for_endpoint(endpoint)
        if admin is None:
            raise ValueError("RGW administrative credentials are required")
        require_endpoint_permissions(endpoint, "accounts_write", client=admin)
        return admin

    def capture(
        self, account_id: str, endpoint: StorageEndpoint, fields: set[str],
    ) -> S3AccountRgwSettingsSnapshot:
        admin = self._resolve_admin(endpoint)
        try:
            remote = admin.get_account(account_id, allow_not_found=True, allow_not_implemented=True)
        except RGWAdminError as exc:
            raise ValueError(f"Unable to capture RGW account settings: {exc}") from exc
        if not remote or remote.get("not_found"):
            raise ValueError("RGW account could not be verified")
        if remote.get("not_implemented"):
            raise ValueError("RGW account settings updates are not supported on this endpoint")
        if extract_rgw_account_ids(remote) != {account_id}:
            raise ValueError("RGW account identity does not match settings update")

        limits = {}
        for field in sorted(ACCOUNT_LIMIT_FIELDS & fields):
            previous = extract_rgw_account_limit(remote, field)
            if previous is None:
                raise ValueError(f"Unable to capture RGW account limit {field} for rollback")
            limits[field] = previous
        quota = None
        if ACCOUNT_QUOTA_FIELDS & fields:
            enabled, size, objects = extract_rgw_account_quota_state(remote)
            if enabled is None or size is None or objects is None:
                raise ValueError("Unable to capture complete RGW account quota for rollback")
            quota = RgwQuotaUpdate(size, objects, enabled)
        return S3AccountRgwSettingsSnapshot(admin, account_id, limits, quota)

    def apply_update(
        self, snapshot: S3AccountRgwSettingsSnapshot, payload: S3AccountUpdate,
        register: Callable[[str, Callable[[], None]], None],
    ) -> None:
        if snapshot.limits:
            apply_limits = partial(self._apply_limits, snapshot.admin, snapshot.account_id)
            values = {
                field: 0 if getattr(payload, field) is None else getattr(payload, field)
                for field in snapshot.limits
            }
            register("limits", partial(apply_limits, snapshot.limits))
            apply_limits(values)
        if snapshot.quota is not None:
            apply_quota = partial(self._apply_quota, snapshot.admin, snapshot.account_id)
            updated = prepare_rgw_quota_patch(
                snapshot.quota, payload.quota_max_size_bytes, payload.quota_max_objects,
                fields=payload.model_fields_set,
            )
            register("quota", partial(apply_quota, snapshot.quota))
            apply_quota(updated)

    @staticmethod
    def _apply_limits(admin: RGWAdminClient, account_id: str, values: dict[str, int]) -> None:
        try:
            result = admin.update_account(account_id, **values)
        except RGWAdminError as exc:
            raise ValueError(f"Unable to update RGW account limits: {exc}") from exc
        if result.get("conflict"):
            raise ValueError("RGW account limit update conflicted")
        if result.get("not_found"):
            raise ValueError("RGW account could not be verified")
        if result.get("not_implemented"):
            raise ValueError("RGW account limit updates are not supported on this endpoint")

    @staticmethod
    def _apply_quota(admin: RGWAdminClient, account_id: str, quota: RgwQuotaUpdate) -> None:
        execute_rgw_quota_update(
            lambda: admin.set_account_quota(
                account_id=account_id,
                max_size_bytes=quota.max_size_bytes,
                max_objects=quota.max_objects,
                enabled=quota.enabled,
            ),
            subject="account",
            identifier=account_id,
        )

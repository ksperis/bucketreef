# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from dataclasses import dataclass

from app.db import S3Account, StorageEndpoint
from app.services.rgw_admin import RGWAdminClient, RGWAdminError
from app.services.rgw_quota_update import (
    RgwQuotaUpdate,
    execute_rgw_quota_update,
    prepare_rgw_quota_patch,
    prepare_rgw_quota_update,
)
from app.services.s3_account_rgw_context_service import S3AccountRgwContextService
from app.services.storage_endpoint_admin_permissions import require_endpoint_permissions
from app.utils.quota_stats import extract_rgw_account_quota_state
from app.utils.rgw_payloads import extract_rgw_account_ids


@dataclass(frozen=True)
class S3AccountQuotaSnapshot:
    admin: RGWAdminClient
    account_id: str
    quota: RgwQuotaUpdate


class S3AccountQuotaService:
    """Apply RGW account quota changes through the account Admin Ops context."""

    def __init__(self, rgw_context: S3AccountRgwContextService) -> None:
        self.rgw_context = rgw_context

    def update(
        self,
        account: S3Account,
        max_size_bytes: int | None,
        max_objects: int | None,
    ) -> None:
        endpoint = self.rgw_context.resolve_storage_endpoint(account.storage_endpoint_id)
        admin = self._resolve_admin(endpoint)
        self._apply(admin, account.rgw_account_id, prepare_rgw_quota_update(max_size_bytes, max_objects))

    def _resolve_admin(self, endpoint: StorageEndpoint) -> RGWAdminClient:
        admin = self.rgw_context.admin_for_endpoint(endpoint)
        if admin is None:
            raise ValueError("RGW administrative credentials are required")
        require_endpoint_permissions(endpoint, "accounts_write", client=admin)
        return admin

    def capture(self, account_id: str, endpoint: StorageEndpoint) -> S3AccountQuotaSnapshot:
        admin = self._resolve_admin(endpoint)
        try:
            remote = admin.get_account(account_id, allow_not_found=True, allow_not_implemented=True)
        except RGWAdminError as exc:
            raise ValueError(f"Unable to capture RGW account quota: {exc}") from exc
        if not remote or remote.get("not_found") or remote.get("not_implemented"):
            raise ValueError("RGW account could not be verified for quota update")
        if extract_rgw_account_ids(remote) != {account_id}:
            raise ValueError("RGW account identity does not match quota update")
        enabled, size, objects = extract_rgw_account_quota_state(remote)
        if enabled is None or size is None or objects is None:
            raise ValueError("Unable to capture complete RGW account quota for rollback")
        return S3AccountQuotaSnapshot(admin, account_id, RgwQuotaUpdate(size, objects, enabled))

    def update_captured(
        self, snapshot: S3AccountQuotaSnapshot, max_size_bytes: int | None, max_objects: int | None,
        *, fields: set[str],
    ) -> None:
        self._apply(snapshot.admin, snapshot.account_id, prepare_rgw_quota_patch(
            snapshot.quota, max_size_bytes, max_objects, fields=fields,
        ))

    def restore(self, snapshot: S3AccountQuotaSnapshot) -> None:
        self._apply(snapshot.admin, snapshot.account_id, snapshot.quota)

    @staticmethod
    def _apply(admin: RGWAdminClient, account_id: str, quota: RgwQuotaUpdate) -> None:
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

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from app.services.rgw_quota_update import (
    RgwQuotaUpdate,
    execute_rgw_quota_update,
    prepare_rgw_quota_patch,
    prepare_rgw_quota_update,
)
from app.services.rgw_admin import RGWAdminClient, RGWAdminError
from app.services.s3_execution_context import S3ExecutionContext
from app.services.s3_user_rgw_context_service import S3UserRgwContextService
from app.services.storage_endpoint_admin_permissions import require_endpoint_permissions
from app.utils.quota_stats import extract_rgw_user_quota_state


@dataclass(frozen=True)
class S3UserQuotaSnapshot:
    admin: RGWAdminClient
    uid: str
    tenant: str
    quota: RgwQuotaUpdate


class S3UserQuotaService:
    """Apply RGW user quota changes through the managed user's Admin Ops context."""

    def __init__(self, rgw_context: S3UserRgwContextService) -> None:
        self.rgw_context = rgw_context

    def _resolve_quota_context(
        self,
        context: S3ExecutionContext,
        *,
        admin: RGWAdminClient | None = None,
    ) -> tuple[RGWAdminClient, str, str, dict[str, Any]]:
        endpoint = context.storage_endpoint
        if endpoint is None:
            raise ValueError("storage endpoint is not available for S3 user context")
        rgw_admin = admin or self.rgw_context.admin_for_endpoint(endpoint)
        require_endpoint_permissions(endpoint, "users_write", client=rgw_admin)
        uid, tenant, remote = self.rgw_context.verified_user(context, rgw_admin)
        return rgw_admin, uid, tenant, remote

    def update(
        self,
        context: S3ExecutionContext,
        max_size_bytes: Optional[int],
        max_objects: Optional[int],
        *,
        admin: RGWAdminClient | None = None,
    ) -> None:
        rgw_admin, uid, tenant, _ = self._resolve_quota_context(context, admin=admin)
        quota = prepare_rgw_quota_update(max_size_bytes, max_objects)
        self._apply(
            rgw_admin,
            uid=uid,
            tenant=tenant,
            quota=quota,
        )

    def capture(self, context: S3ExecutionContext) -> S3UserQuotaSnapshot:
        try:
            admin, uid, tenant, remote = self._resolve_quota_context(context)
        except RGWAdminError as exc:
            raise ValueError(f"Unable to capture RGW user quota: {exc}") from exc
        enabled, size, objects = extract_rgw_user_quota_state(remote)
        if enabled is None or size is None or objects is None:
            raise ValueError("Unable to capture complete RGW user quota for rollback")
        return S3UserQuotaSnapshot(admin, uid, tenant, RgwQuotaUpdate(size, objects, enabled))

    def update_captured(
        self, snapshot: S3UserQuotaSnapshot, max_size_bytes: int | None, max_objects: int | None,
        *, fields: set[str],
    ) -> None:
        self._apply(
            snapshot.admin, uid=snapshot.uid, tenant=snapshot.tenant,
            quota=prepare_rgw_quota_patch(snapshot.quota, max_size_bytes, max_objects, fields=fields),
        )

    def restore(self, snapshot: S3UserQuotaSnapshot) -> None:
        self._apply(snapshot.admin, uid=snapshot.uid, tenant=snapshot.tenant, quota=snapshot.quota)

    @staticmethod
    def _apply(
        admin: RGWAdminClient,
        *,
        uid: str,
        tenant: str,
        quota: RgwQuotaUpdate,
    ) -> None:

        def update_remote_quota():
            return admin.set_user_quota(
                uid=uid,
                **({"tenant": tenant} if tenant else {}),
                max_size_bytes=quota.max_size_bytes,
                max_objects=quota.max_objects,
                enabled=quota.enabled,
            )

        execute_rgw_quota_update(
            update_remote_quota,
            subject="user",
            identifier=uid,
        )

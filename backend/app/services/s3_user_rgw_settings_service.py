# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any

from app.models.s3_user import S3UserUpdate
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
from app.utils.quota_stats import extract_rgw_user_limit, extract_rgw_user_quota_state


QUOTA_FIELDS = frozenset({"quota_max_size_bytes", "quota_max_objects"})


@dataclass(frozen=True)
class S3UserRgwSettingsSnapshot:
    admin: RGWAdminClient
    uid: str
    tenant: str
    quota: RgwQuotaUpdate | None
    max_buckets: int | None


class S3UserRgwSettingsService:
    """Capture and apply managed RGW user settings with one verified remote identity."""

    def __init__(self, rgw_context: S3UserRgwContextService) -> None:
        self.rgw_context = rgw_context

    @staticmethod
    def requested(payload: S3UserUpdate) -> bool:
        return bool((QUOTA_FIELDS | {"max_buckets"}) & payload.model_fields_set)

    def _resolve_context(
        self,
        context: S3ExecutionContext,
        *,
        admin: RGWAdminClient | None = None,
    ) -> tuple[RGWAdminClient, str, str, dict[str, Any]]:
        endpoint = self.rgw_context.endpoint_for_context(context)
        rgw_admin = admin or self.rgw_context.admin_for_endpoint(endpoint)
        require_endpoint_permissions(endpoint, "users_write", client=rgw_admin)
        uid, tenant, remote = self.rgw_context.verified_user(context, rgw_admin)
        return rgw_admin, uid, tenant, remote

    def set_initial_quota(
        self,
        context: S3ExecutionContext,
        max_size_bytes: int | None,
        max_objects: int | None,
        *,
        admin: RGWAdminClient | None = None,
    ) -> None:
        rgw_admin, uid, tenant, _ = self._resolve_context(context, admin=admin)
        quota = prepare_rgw_quota_update(max_size_bytes, max_objects)
        self._apply_quota(
            rgw_admin,
            uid=uid,
            tenant=tenant,
            quota=quota,
        )

    def capture(self, context: S3ExecutionContext, payload: S3UserUpdate) -> S3UserRgwSettingsSnapshot:
        try:
            admin, uid, tenant, remote = self._resolve_context(context)
        except RGWAdminError as exc:
            raise ValueError(f"Unable to capture RGW user settings: {exc}") from exc
        quota = None
        max_buckets = None
        if QUOTA_FIELDS & payload.model_fields_set:
            enabled, size, objects = extract_rgw_user_quota_state(remote)
            if enabled is None or size is None or objects is None:
                raise ValueError("Unable to capture complete RGW user quota for rollback")
            quota = RgwQuotaUpdate(size, objects, enabled)
        if "max_buckets" in payload.model_fields_set:
            max_buckets = extract_rgw_user_limit(remote, "max_buckets")
            if max_buckets is None:
                raise ValueError("Unable to capture RGW user limit max_buckets for rollback")
        return S3UserRgwSettingsSnapshot(admin, uid, tenant, quota, max_buckets)

    def apply_update(
        self, snapshot: S3UserRgwSettingsSnapshot, payload: S3UserUpdate,
        register: Callable[[str, Callable[[], None]], None],
    ) -> None:
        if snapshot.quota is not None:
            apply_quota = partial(self._apply_quota, snapshot.admin, uid=snapshot.uid, tenant=snapshot.tenant)
            updated = prepare_rgw_quota_patch(
                snapshot.quota, payload.quota_max_size_bytes, payload.quota_max_objects,
                fields=payload.model_fields_set,
            )
            register("quota", partial(apply_quota, quota=snapshot.quota))
            apply_quota(quota=updated)
        if snapshot.max_buckets is not None:
            register("limits", partial(self._apply_limit, snapshot, snapshot.max_buckets))
            self._apply_limit(snapshot, 0 if payload.max_buckets is None else payload.max_buckets)

    @staticmethod
    def _apply_limit(snapshot: S3UserRgwSettingsSnapshot, max_buckets: int) -> None:
        try:
            result = snapshot.admin.update_user(
                snapshot.uid, tenant=snapshot.tenant or None, max_buckets=max_buckets,
            )
        except RGWAdminError as exc:
            raise ValueError(f"Unable to update RGW user limits: {exc}") from exc
        if result.get("conflict"):
            raise ValueError("RGW user limit update conflicted")
        if result.get("not_found"):
            raise ValueError("RGW user could not be verified")

    @staticmethod
    def _apply_quota(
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

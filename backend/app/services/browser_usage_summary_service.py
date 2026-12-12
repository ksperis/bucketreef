# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from typing import Literal, Optional

from app.models.browser import BrowserUsageSummary
from app.services.s3_account_metrics_service import S3AccountMetricsService
from app.services.s3_execution_context import S3ExecutionContext
from app.services.s3_user_metrics_service import S3UserMetricsService
from app.utils.size_units import size_to_bytes

BrowserUsageSource = Literal["account", "s3_user", "portal", "connection", "openstack_project"]


class BrowserUsageSummaryService:
    @staticmethod
    def _source(context: S3ExecutionContext) -> tuple[BrowserUsageSource, str]:
        if context.context_kind == "openstack_project":
            return "openstack_project", "OpenStack"
        if context.context_kind == "portal_account" or context.portal_browser_role:
            return "portal", "Storage Spaces"
        if context.s3_connection_id is not None:
            return "connection", "Connection"
        if context.s3_user_id is not None:
            return "s3_user", "S3 User"
        return "account", "Account"

    @staticmethod
    def _quota_gib_to_bytes(value: Optional[float]) -> Optional[int]:
        if value is None:
            return None
        try:
            return size_to_bytes(value, "gib")
        except ValueError:
            return None

    @staticmethod
    def _unavailable(*, source: BrowserUsageSource, label: str) -> BrowserUsageSummary:
        return BrowserUsageSummary(
            available=False,
            source=source,
            label=label,
            used_bytes=None,
            object_count=None,
            quota_max_size_bytes=None,
            quota_max_objects=None,
        )

    def _available(
        self,
        *,
        source: BrowserUsageSource,
        label: str,
        used_bytes: Optional[int],
        object_count: Optional[int],
        quota_max_size_gb: Optional[float],
        quota_max_objects: Optional[int],
    ) -> BrowserUsageSummary:
        if used_bytes is None:
            return self._unavailable(source=source, label=label)
        return BrowserUsageSummary(
            available=True,
            source=source,
            label=label,
            used_bytes=used_bytes,
            object_count=object_count,
            quota_max_size_bytes=self._quota_gib_to_bytes(quota_max_size_gb),
            quota_max_objects=quota_max_objects,
        )

    def _for_account(
        self,
        context: S3ExecutionContext,
        *,
        source: BrowserUsageSource,
        label: str,
    ) -> BrowserUsageSummary:
        service = S3AccountMetricsService()
        used_bytes, object_count, _bucket_count = service.get_usage(context)
        if used_bytes is None:
            return self._unavailable(source=source, label=label)
        quota_max_size_gb, quota_max_objects = service.get_quota(context)
        return self._available(
            source=source,
            label=label,
            used_bytes=used_bytes,
            object_count=object_count,
            quota_max_size_gb=quota_max_size_gb,
            quota_max_objects=quota_max_objects,
        )

    def _for_s3_user(
        self,
        context: S3ExecutionContext,
        *,
        source: BrowserUsageSource,
        label: str,
    ) -> BrowserUsageSummary:
        service = S3UserMetricsService()
        used_bytes, object_count, _bucket_count = service.get_usage(context)
        if used_bytes is None:
            return self._unavailable(source=source, label=label)
        quota_max_size_gb, quota_max_objects = service.get_quota(context)
        return self._available(
            source=source,
            label=label,
            used_bytes=used_bytes,
            object_count=object_count,
            quota_max_size_gb=quota_max_size_gb,
            quota_max_objects=quota_max_objects,
        )

    def build(self, context: S3ExecutionContext) -> BrowserUsageSummary:
        if context.context_kind == "openstack_project":
            return self._unavailable(source="openstack_project", label="OpenStack")
        source, label = self._source(context)
        if context.browser_mode is not None and context.portal_browser_role is None:
            return self._unavailable(source=source, label=label)
        if source == "connection":
            return self._unavailable(source=source, label=label)
        if source == "s3_user":
            return self._for_s3_user(context, source=source, label=label)
        return self._for_account(context, source=source, label=label)

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from typing import Literal

from app.models.browser import BrowserUsageSummary
from app.services.s3_account_metrics_service import S3AccountMetricsService
from app.services.s3_execution_context import S3ExecutionContext
from app.services.s3_user_metrics_service import S3UserMetricsService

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

    def build(self, context: S3ExecutionContext) -> BrowserUsageSummary:
        source, label = self._source(context)
        if source in {"connection", "openstack_project"}:
            return self._unavailable(source=source, label=label)
        if context.browser_mode is not None and context.portal_browser_role is None:
            return self._unavailable(source=source, label=label)
        service = S3UserMetricsService() if source == "s3_user" else S3AccountMetricsService()
        used_bytes, object_count, _bucket_count = service.get_usage(context)
        if used_bytes is None:
            return self._unavailable(source=source, label=label)
        quota_max_size_bytes, quota_max_objects = service.get_quota_bytes(context)
        return BrowserUsageSummary(
            available=True,
            source=source,
            label=label,
            used_bytes=used_bytes,
            object_count=object_count,
            quota_max_size_bytes=quota_max_size_bytes,
            quota_max_objects=quota_max_objects,
        )

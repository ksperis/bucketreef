# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from app.db import S3Account
from app.models.browser import BrowserUsageSummary
from app.services.browser_usage_summary_service import BrowserUsageSummaryService
from app.services.s3_execution_context import S3ExecutionContext


def _account_context() -> S3ExecutionContext:
    account = S3Account(name="browser-usage-service")
    account.id = 77
    return S3ExecutionContext.from_account(account)


def test_browser_usage_summary_requires_the_complete_canonical_payload():
    assert set(BrowserUsageSummary.model_json_schema()["required"]) == {
        "available",
        "source",
        "label",
        "used_bytes",
        "object_count",
        "quota_max_size_bytes",
        "quota_max_objects",
    }


def test_browser_usage_summary_preserves_exact_quota_bytes(monkeypatch):
    account = _account_context()

    class FakeS3AccountMetricsService:
        def get_usage(self, received):  # noqa: ANN001
            assert received is account
            return 1024, 5, 1

        def get_quota_bytes(self, received):  # noqa: ANN001
            assert received is account
            return 1024**3 + 1024, 50

    monkeypatch.setattr(
        "app.services.browser_usage_summary_service.S3AccountMetricsService",
        FakeS3AccountMetricsService,
    )

    result = BrowserUsageSummaryService().build(account)

    assert result.available is True
    assert result.quota_max_size_bytes == 1024**3 + 1024
    assert result.quota_max_objects == 50


def test_browser_usage_summary_returns_unavailable_for_incomplete_s3_user_context():
    account = S3ExecutionContext(
        context_id="s3u-0",
        context_kind="s3_user",
        name="invalid-user",
        access_key="access",
        secret_key="secret",
        s3_user_id=0,
    )

    result = BrowserUsageSummaryService().build(account)

    assert result.model_dump() == {
        "available": False,
        "source": "s3_user",
        "label": "S3 User",
        "used_bytes": None,
        "object_count": None,
        "quota_max_size_bytes": None,
        "quota_max_objects": None,
    }


def test_browser_usage_summary_does_not_require_persisted_s3_user_lookup():
    account = S3ExecutionContext(
        context_id="s3u-999999",
        context_kind="s3_user",
        name="missing-user",
        access_key="access",
        secret_key="secret",
        s3_user_id=999999,
    )

    result = BrowserUsageSummaryService().build(account)

    assert result.model_dump() == {
        "available": False,
        "source": "s3_user",
        "label": "S3 User",
        "used_bytes": None,
        "object_count": None,
        "quota_max_size_bytes": None,
        "quota_max_objects": None,
    }

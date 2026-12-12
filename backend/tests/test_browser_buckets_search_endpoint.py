# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import pytest

from app.core.domain_enums import StorageProvider
from app.core.domain_errors import BrowserListingCursorError, BrowserListingScanLimitError
from app.db import S3Account, S3User, StorageEndpoint
from app.main import app
from app.models.browser import (
    BrowserBucket,
    BrowserBucketSearchRequest,
    PaginatedBrowserBucketsResponse,
)
from app.routers import browser as browser_router
from app.routers import dependencies
from app.services import browser_usage_summary_service
from app.services.s3_client import S3OperationError
from app.services.s3_execution_context import S3ExecutionContext
from tests.portal_storage_space_factory import portal_storage_space_summary


def _account() -> S3ExecutionContext:
    account = S3Account(name="browser-search-endpoint-test")
    account.id = 77
    return S3ExecutionContext.from_account(account)


def _s3_user_endpoint(db_session, *, name: str) -> StorageEndpoint:
    endpoint = StorageEndpoint(
        name=name,
        endpoint_url=f"https://{name}.example.test",
        provider=StorageProvider.CEPH.value,
        is_default=True,
    )
    db_session.add(endpoint)
    db_session.flush()
    return endpoint


def test_browser_bucket_search_endpoint_contract(client):
    captured: dict[str, object] = {}

    class FakeService:
        def search_buckets(self, account, query: BrowserBucketSearchRequest):  # noqa: ANN001
            captured["account_id"] = account.id
            captured["search"] = query.search
            captured["exact"] = query.exact
            captured["page"] = query.page
            captured["page_size"] = query.page_size
            return PaginatedBrowserBucketsResponse(
                items=[BrowserBucket(name="alpha"), BrowserBucket(name="alpine")],
                total=5,
                page=2,
                page_size=2,
                has_next=True,
            )

    app.dependency_overrides[dependencies.get_s3_execution_context] = _account
    app.dependency_overrides[browser_router.get_browser_service] = lambda: FakeService()

    response = client.get(
        "/api/browser/buckets/search",
        params={"search": "al", "exact": "true", "page": 2, "page_size": 2, "context_id": "conn-9"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {"name": "alpha"},
            {"name": "alpine"},
        ],
        "total": 5,
        "page": 2,
        "page_size": 2,
        "has_next": True,
    }
    assert captured == {
        "account_id": 77,
        "search": "al",
        "exact": True,
        "page": 2,
        "page_size": 2,
    }


def test_browser_object_listing_maps_cursor_mismatch_to_unprocessable_entity(client):
    class FakeService:
        def list_objects(self, *_args, **_kwargs):  # noqa: ANN002, ANN003
            raise BrowserListingCursorError("Listing filters changed; restart pagination")

    app.dependency_overrides[dependencies.get_s3_execution_context] = _account
    app.dependency_overrides[browser_router.get_browser_service] = lambda: FakeService()

    response = client.get(
        "/api/browser/buckets/my-bucket/objects",
        params={"context_id": "conn-9", "sort_by": "size", "sort_dir": "asc"},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "Listing filters changed; restart pagination"


def test_browser_object_listing_maps_scan_limit_to_bad_gateway(client):
    class FakeService:
        def list_objects(self, *_args, **_kwargs):  # noqa: ANN002, ANN003
            raise BrowserListingScanLimitError("Sorted scan limit reached")

    app.dependency_overrides[dependencies.get_s3_execution_context] = _account
    app.dependency_overrides[browser_router.get_browser_service] = lambda: FakeService()

    response = client.get("/api/browser/buckets/my-bucket/objects")

    assert response.status_code == 502
    assert response.json()["detail"] == "Sorted scan limit reached"


def test_browser_object_listing_propagates_unexpected_runtime_error(client):
    class FakeService:
        def list_objects(self, *_args, **_kwargs):  # noqa: ANN002, ANN003
            raise RuntimeError("unexpected object listing regression")

    app.dependency_overrides[dependencies.get_s3_execution_context] = _account
    app.dependency_overrides[browser_router.get_browser_service] = lambda: FakeService()

    with pytest.raises(RuntimeError, match="unexpected object listing regression"):
        client.get("/api/browser/buckets/my-bucket/objects")


def test_browser_bucket_openapi_excludes_removed_duplicate_collections() -> None:
    paths = app.openapi()["paths"]

    assert set(paths["/api/browser/buckets"]) == {"post"}
    assert "/api/browser/buckets/search" in paths
    assert "/api/browser/buckets/config" not in paths
    assert "/api/browser/buckets/config/{bucket_name}" not in paths

    query_params = {
        parameter["name"]: parameter["schema"]
        for parameter in paths["/api/browser/buckets/search"]["get"].get("parameters", [])
        if parameter.get("in") == "query"
    }
    assert "context_id" in query_params
    assert "account_id" not in query_params
    assert query_params["page"] == {
        "type": "integer",
        "minimum": 1,
        "default": 1,
        "title": "Page",
    }
    assert query_params["page_size"] == {
        "type": "integer",
        "maximum": 200,
        "minimum": 1,
        "default": 50,
        "title": "Page Size",
    }


def test_browser_bucket_search_endpoint_paginates_results(client):
    class FakeService:
        buckets = [
            BrowserBucket(name="alpha"),
            BrowserBucket(name="alpine"),
            BrowserBucket(name="archive"),
            BrowserBucket(name="beta"),
        ]

        def search_buckets(self, account, request: BrowserBucketSearchRequest):  # noqa: ANN001
            query = (request.search or "").strip().lower()
            if request.exact and query:
                filtered = [bucket for bucket in self.buckets if bucket.name.lower() == query]
            elif query:
                filtered = [bucket for bucket in self.buckets if query in bucket.name.lower()]
            else:
                filtered = list(self.buckets)
            start = (request.page - 1) * request.page_size
            end = start + request.page_size
            items = filtered[start:end]
            return PaginatedBrowserBucketsResponse(
                items=items,
                total=len(filtered),
                page=request.page,
                page_size=request.page_size,
                has_next=end < len(filtered),
            )

    app.dependency_overrides[dependencies.get_s3_execution_context] = _account
    app.dependency_overrides[browser_router.get_browser_service] = lambda: FakeService()

    response = client.get("/api/browser/buckets/search", params={"search": "a", "page": 2, "page_size": 2})
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 4
    assert payload["page"] == 2
    assert payload["page_size"] == 2
    assert payload["has_next"] is False
    assert [item["name"] for item in payload["items"]] == ["archive", "beta"]


def test_browser_bucket_search_endpoint_returns_enriched_display_fields(client):
    class FakeService:
        def search_buckets(self, account, query: BrowserBucketSearchRequest):  # noqa: ANN001
            return PaginatedBrowserBucketsResponse(
                items=[
                    BrowserBucket(
                        name="internal-alpha",
                        display_name="Alpha Space",
                        workspace_label="Storage Space",
                        description="Research datasets",
                        used_bytes=4096,
                        object_count=8,
                        quota_max_size_bytes=8192,
                        status="active",
                        role="Owner",
                        internal_bucket_name="internal-alpha",
                    )
                ],
                total=1,
                page=1,
                page_size=50,
                has_next=False,
            )

    app.dependency_overrides[dependencies.get_s3_execution_context] = _account
    app.dependency_overrides[browser_router.get_browser_service] = lambda: FakeService()

    response = client.get("/api/browser/buckets/search", params={"search": "alpha"})
    assert response.status_code == 200
    assert response.json()["items"] == [
        {
            "name": "internal-alpha",
            "display_name": "Alpha Space",
            "workspace_label": "Storage Space",
            "description": "Research datasets",
            "used_bytes": 4096,
            "object_count": 8,
            "quota_max_size_bytes": 8192,
            "status": "active",
            "role": "Owner",
            "internal_bucket_name": "internal-alpha",
        }
    ]


def test_browser_bucket_search_endpoint_maps_service_error(client):
    class FakeService:
        def search_buckets(self, account, query: BrowserBucketSearchRequest):  # noqa: ANN001
            raise S3OperationError("bucket search failed")

    app.dependency_overrides[dependencies.get_s3_execution_context] = _account
    app.dependency_overrides[browser_router.get_browser_service] = lambda: FakeService()

    response = client.get("/api/browser/buckets/search")
    assert response.status_code == 502
    assert "bucket search failed" in response.json()["detail"]


def test_browser_bucket_search_endpoint_propagates_unexpected_runtime_error(client):
    class FakeService:
        def search_buckets(self, account, query: BrowserBucketSearchRequest):  # noqa: ANN001
            raise RuntimeError("unexpected bucket search regression")

    app.dependency_overrides[dependencies.get_s3_execution_context] = _account
    app.dependency_overrides[browser_router.get_browser_service] = lambda: FakeService()

    with pytest.raises(RuntimeError, match="unexpected bucket search regression"):
        client.get("/api/browser/buckets/search")


def test_browser_usage_summary_uses_live_account_usage(client, monkeypatch):
    account = _account()

    class FakeS3AccountMetricsService:
        def get_usage(self, received):  # noqa: ANN001
            assert received is account
            return 50, 2, 2

        def get_quota_bytes(self, received):  # noqa: ANN001
            assert received is account
            return 2 * 1024**3 + 1024, 200

    monkeypatch.setattr(
        browser_usage_summary_service,
        "S3AccountMetricsService",
        FakeS3AccountMetricsService,
    )
    app.dependency_overrides[dependencies.get_s3_execution_context] = lambda: account

    response = client.get("/api/browser/usage-summary")

    assert response.status_code == 200
    assert response.json() == {
        "available": True,
        "source": "account",
        "label": "Account",
        "used_bytes": 50,
        "object_count": 2,
        "quota_max_size_bytes": 2 * 1024**3 + 1024,
        "quota_max_objects": 200,
    }


def test_browser_usage_summary_hides_account_when_live_usage_is_unavailable(client, monkeypatch):
    account = _account()

    class FakeS3AccountMetricsService:
        def get_usage(self, received):  # noqa: ANN001
            assert received is account
            return None, None, None

        def get_quota_bytes(self, received):  # noqa: ANN001
            raise AssertionError("quota should not be fetched when live usage is unavailable")

    monkeypatch.setattr(
        browser_usage_summary_service,
        "S3AccountMetricsService",
        FakeS3AccountMetricsService,
    )
    app.dependency_overrides[dependencies.get_s3_execution_context] = lambda: account

    response = client.get("/api/browser/usage-summary")

    assert response.status_code == 200
    assert response.json() == {
        "available": False,
        "source": "account",
        "label": "Account",
        "used_bytes": None,
        "object_count": None,
        "quota_max_size_bytes": None,
        "quota_max_objects": None,
    }


def test_browser_usage_summary_uses_live_s3_user_usage(client, db_session, monkeypatch):
    endpoint = _s3_user_endpoint(db_session, name="browser-summary-ceph")
    s3_user = S3User(
        name="browser-s3-user-summary",
        rgw_user_uid="browser-summary-user",
        rgw_access_key="access",
        rgw_secret_key="secret",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(s3_user)
    db_session.flush()
    account = S3ExecutionContext.from_s3_user(s3_user)

    class FakeS3UserMetricsService:
        def get_usage(self, received):  # noqa: ANN001
            assert received is account
            assert received.s3_user_id == s3_user.id
            return 40, 4, 1

        def get_quota_bytes(self, received):  # noqa: ANN001
            assert received is account
            return 1024**3 + 2048, 100

    monkeypatch.setattr(
        browser_usage_summary_service,
        "S3UserMetricsService",
        FakeS3UserMetricsService,
    )
    app.dependency_overrides[dependencies.get_s3_execution_context] = lambda: account

    response = client.get("/api/browser/usage-summary")

    assert response.status_code == 200
    assert response.json() == {
        "available": True,
        "source": "s3_user",
        "label": "S3 User",
        "used_bytes": 40,
        "object_count": 4,
        "quota_max_size_bytes": 1024**3 + 2048,
        "quota_max_objects": 100,
    }


def test_browser_usage_summary_hides_s3_user_when_live_usage_is_unavailable(client, db_session, monkeypatch):
    endpoint = _s3_user_endpoint(db_session, name="browser-summary-empty-ceph")
    s3_user = S3User(
        name="browser-s3-user-summary-empty",
        rgw_user_uid="browser-summary-user-empty",
        rgw_access_key="access",
        rgw_secret_key="secret",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(s3_user)
    db_session.flush()
    account = S3ExecutionContext.from_s3_user(s3_user)

    class FakeS3UserMetricsService:
        def get_usage(self, received):  # noqa: ANN001
            assert received is account
            assert received.s3_user_id == s3_user.id
            return None, None, None

        def get_quota_bytes(self, received):  # noqa: ANN001
            raise AssertionError("quota should not be fetched when live usage is unavailable")

    monkeypatch.setattr(
        browser_usage_summary_service,
        "S3UserMetricsService",
        FakeS3UserMetricsService,
    )
    app.dependency_overrides[dependencies.get_s3_execution_context] = lambda: account

    response = client.get("/api/browser/usage-summary")

    assert response.status_code == 200
    assert response.json() == {
        "available": False,
        "source": "s3_user",
        "label": "S3 User",
        "used_bytes": None,
        "object_count": None,
        "quota_max_size_bytes": None,
        "quota_max_objects": None,
    }


def test_browser_usage_summary_uses_live_account_usage_for_portal_context(client, monkeypatch):
    persisted_account = S3Account(name="portal-browser-summary")
    persisted_account.id = 77
    account = S3ExecutionContext.from_account(persisted_account, context_kind="portal_account")
    account.portal_browser_role = "portal_manager"

    class FakeS3AccountMetricsService:
        def get_usage(self, received):  # noqa: ANN001
            assert received is account
            return 900, 90, 4

        def get_quota_bytes(self, received):  # noqa: ANN001
            assert received is account
            return 5 * 1024**3, 500

    monkeypatch.setattr(
        browser_usage_summary_service,
        "S3AccountMetricsService",
        FakeS3AccountMetricsService,
    )
    app.dependency_overrides[dependencies.get_s3_execution_context] = lambda: account

    response = client.get("/api/browser/usage-summary")

    assert response.status_code == 200
    assert response.json() == {
        "available": True,
        "source": "portal",
        "label": "Storage Spaces",
        "used_bytes": 900,
        "object_count": 90,
        "quota_max_size_bytes": 5 * 1024**3,
        "quota_max_objects": 500,
    }


def test_browser_usage_summary_does_not_fallback_to_portal_storage_space_rows(client, monkeypatch):
    persisted_account = S3Account(name="portal-browser-summary")
    persisted_account.id = 77
    account = S3ExecutionContext.from_account(persisted_account, context_kind="portal_account")
    account.portal_browser_role = "portal_manager"
    account.portal_storage_spaces = [
        portal_storage_space_summary(
            id="space-a",
            name="Space A",
            role="Editor",
            used_bytes=900,
            object_count=90,
        ),
    ]

    class FakeS3AccountMetricsService:
        def get_usage(self, received):  # noqa: ANN001
            assert received is account
            return None, None, None

        def get_quota_bytes(self, received):  # noqa: ANN001
            raise AssertionError("quota should not be fetched when live usage is unavailable")

    monkeypatch.setattr(
        browser_usage_summary_service,
        "S3AccountMetricsService",
        FakeS3AccountMetricsService,
    )
    app.dependency_overrides[dependencies.get_s3_execution_context] = lambda: account

    response = client.get("/api/browser/usage-summary")

    assert response.status_code == 200
    assert response.json() == {
        "available": False,
        "source": "portal",
        "label": "Storage Spaces",
        "used_bytes": None,
        "object_count": None,
        "quota_max_size_bytes": None,
        "quota_max_objects": None,
    }


def test_browser_usage_summary_hides_connection_usage_without_bucket_listing(client):
    account = S3ExecutionContext(
        context_id="conn-9",
        context_kind="connection",
        name="browser-connection",
        access_key="access",
        secret_key="secret",
        s3_connection_id=9,
    )

    app.dependency_overrides[dependencies.get_s3_execution_context] = lambda: account

    response = client.get("/api/browser/usage-summary")

    assert response.status_code == 200
    assert response.json() == {
        "available": False,
        "source": "connection",
        "label": "Connection",
        "used_bytes": None,
        "object_count": None,
        "quota_max_size_bytes": None,
        "quota_max_objects": None,
    }

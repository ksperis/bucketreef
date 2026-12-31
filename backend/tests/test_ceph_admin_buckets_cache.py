# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import json
import time
import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from requests.exceptions import Timeout as RequestsTimeout

from app.db import StorageEndpoint
from app.models.bucket import (
    BucketEncryptionConfiguration,
    BucketFeatureStatus,
    BucketLifecycleConfig,
    BucketLoggingConfiguration,
    BucketNotificationConfiguration,
    BucketObjectLock,
    BucketProperties,
    BucketPublicAccessBlock,
    BucketWebsiteConfiguration,
    BucketWebsiteRedirectAllRequestsTo,
)
from app.models.bucket_listing import BucketListingRequest, BucketListingSummary
from app.models.ceph_admin import PaginatedCephAdminBucketsResponse
from app.main import app
from app.routers import dependencies
from app.services import ceph_admin_bucket_listing_cache as bucket_listing_cache
from app.services import ceph_admin_bucket_listing_service as bucket_listing_service
from app.services import ceph_admin_bucket_listing_snapshot as bucket_listing_snapshot
from app.routers.ceph_admin import buckets as buckets_router
from app.routers.ceph_admin import dependencies as ceph_admin_dependencies
from app.services.ceph_admin_context import CephAdminContext
from app.services.listing_progress import ListingCancelled, ListingProgressSnapshot
from app.services import bucket_listing_enrichment
from app.services.bucket_owner_enrichment import (
    BucketOwnerMetadataService,
    invalidate_bucket_owner_metadata_cache,
    owner_identity_key,
)
from app.services.bucket_configuration_service import BucketConfigurationService
from app.services import rgw_bucket_metadata
from app.services.rgw_admin import RGWAdminError
from app.services.s3_client import S3OperationError
from tests.storage_endpoint_features import persisted_endpoint_features


class FakeRGWAdmin:
    def __init__(
        self,
        payload: list[dict],
        *,
        account_listing: list[dict] | None = None,
        account_details: dict[str, dict] | None = None,
        user_details: dict[tuple[str | None, str], dict] | None = None,
    ):
        self._payload = payload
        self._account_listing = account_listing or []
        self._account_details = account_details or {}
        self._user_details = user_details or {}
        self.get_all_buckets_calls = 0
        self.get_bucket_info_calls = 0
        self.list_accounts_calls = 0
        self.get_account_calls = 0
        self.get_user_calls = 0

    def get_all_buckets(self, with_stats: bool = True):
        self.get_all_buckets_calls += 1
        return self._payload

    def list_accounts(self, include_details: bool = False):  # noqa: ARG002
        self.list_accounts_calls += 1
        return list(self._account_listing)

    def get_bucket_info(self, bucket_name: str, stats: bool = True, allow_not_found: bool = False):
        self.get_bucket_info_calls += 1
        for entry in self._payload:
            if entry.get("name") == bucket_name or entry.get("bucket") == bucket_name:
                return entry
        return {"not_found": True} if allow_not_found else None

    def get_account(
        self,
        owner_id: str,
        allow_not_found: bool = True,
        allow_not_implemented: bool = False,
    ):
        self.get_account_calls += 1
        if owner_id in self._account_details:
            return self._account_details[owner_id]
        return {"id": owner_id, "name": f"Owner-{owner_id}"}

    def get_user(self, uid: str, tenant: str | None = None, allow_not_found: bool = True):
        self.get_user_calls += 1
        if (tenant, uid) in self._user_details:
            return self._user_details[(tenant, uid)]
        return {"uid": uid, "display_name": f"User-{uid}"}


def _ceph_admin_context(
    endpoint_id: int,
    rgw_admin,
    *,
    features: dict | None = None,
) -> CephAdminContext:
    resolved_features = features or persisted_endpoint_features(
        "features:\n"
        "  account:\n"
        "    enabled: true\n"
        "  sns:\n"
        "    enabled: true\n"
    )
    endpoint = StorageEndpoint(
        id=endpoint_id,
        name=f"endpoint-{endpoint_id}",
        endpoint_url=f"https://s3-{endpoint_id}.example.test",
        provider="ceph",
        region=None,
        features=resolved_features,
    )
    return CephAdminContext(
        endpoint=endpoint,
        rgw_admin=rgw_admin,
        access_key="AKIA_TEST",
        secret_key="SECRET_TEST",
    )


def test_rgw_bucket_metadata_is_not_reexported_from_listing_enrichment():
    assert not hasattr(bucket_listing_enrichment, "_build_bucket_summary")
    assert not hasattr(bucket_listing_enrichment, "_extract_bucket_name")
    assert not hasattr(bucket_listing_enrichment, "_resolve_bucket_owner_identity")


def test_rgw_bucket_metadata_splits_admin_qualified_bucket_name():
    entry = {
        "bucket": "tenant_a/bucket-a",
        "tenant": "",
        "owner": "tenant_a$user-a",
    }

    summary = rgw_bucket_metadata.build_bucket_summary(entry)

    assert summary is not None
    assert summary.name == "bucket-a"
    assert summary.tenant == "tenant_a"
    assert summary.tenant_metadata_resolved is True
    assert rgw_bucket_metadata.extract_bucket_name(entry) == "bucket-a"


def test_rgw_bucket_metadata_reuses_qualified_owner_parsing():
    assert rgw_bucket_metadata.split_tenant_uid(" tenant-a $ user-a ") == ("tenant-a", "user-a")
    assert rgw_bucket_metadata.split_tenant_uid("   $ user-a ") == (None, "user-a")
    assert owner_identity_key("fallback", "   $ user-a ") == "fallback:user-a"


def test_rgw_bucket_metadata_ignores_disabled_bucket_quota():
    summary = rgw_bucket_metadata.build_bucket_summary(
        {
            "name": "bucket-a",
            "owner": "owner-a",
            "bucket_quota": {
                "enabled": False,
                "max_size": 4096,
                "max_objects": 10,
            },
        }
    )

    assert summary is not None
    assert summary.quota_max_size_bytes is None
    assert summary.quota_max_objects is None


@pytest.fixture(autouse=True)
def clear_buckets_listing_cache():
    bucket_listing_cache.reset_ceph_admin_bucket_listing_caches_for_tests()
    invalidate_bucket_owner_metadata_cache()
    yield
    bucket_listing_cache.reset_ceph_admin_bucket_listing_caches_for_tests()
    invalidate_bucket_owner_metadata_cache()


def _build_ctx(
    endpoint_id: int,
    payload: list[dict],
    *,
    account_listing: list[dict] | None = None,
    account_details: dict[str, dict] | None = None,
    user_details: dict[tuple[str | None, str], dict] | None = None,
):
    rgw_admin = FakeRGWAdmin(
        payload,
        account_listing=account_listing,
        account_details=account_details,
        user_details=user_details,
    )
    ctx = _ceph_admin_context(endpoint_id, rgw_admin)
    return ctx, rgw_admin


def _bucket_listing_request(
    *,
    page: int = 1,
    page_size: int = 25,
    filter: str | None = None,
    advanced_filter: str | None = None,
    sort_by: str = "name",
    sort_dir: str = "asc",
    include: list[str] | None = None,
    with_stats: bool = True,
    ui_tag_ids: list[int] | None = None,
    ui_tag_match: str = "any",
) -> BucketListingRequest:
    return BucketListingRequest(
        page=page,
        page_size=page_size,
        filter=filter,
        advanced_filter=advanced_filter,
        sort_by=sort_by,
        sort_dir=sort_dir,
        include=include or [],
        with_stats=with_stats,
        ui_tag_ids=ui_tag_ids or [],
        ui_tag_match=ui_tag_match,
    )


def _list_buckets(*, ctx, db=None, **listing_options):
    return buckets_router.list_buckets(
        query=_bucket_listing_request(**listing_options),
        ctx=ctx,
        db=db,
    )


async def _stream_buckets(*, request, ctx, db=None, **listing_options):
    return await buckets_router.stream_buckets(
        request=request,
        payload=_bucket_listing_request(**listing_options),
        ctx=ctx,
        db=db,
    )


def test_ceph_admin_bucket_listing_cache_is_reused_across_pages():
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
        {"name": "bucket-c", "owner": "owner-c"},
        {"name": "bucket-d", "owner": "owner-d"},
    ]
    ctx, rgw_admin = _build_ctx(endpoint_id=17, payload=payload)

    first = _list_buckets(
        page=1,
        page_size=2,
        filter=None,
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )
    second = _list_buckets(
        page=2,
        page_size=2,
        filter=None,
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in first.items] == ["bucket-a", "bucket-b"]
    assert [item.name for item in second.items] == ["bucket-c", "bucket-d"]
    assert first.total == second.total == 4
    assert first.has_next is True
    assert second.has_next is False
    assert rgw_admin.get_all_buckets_calls == 1


def test_ceph_admin_bucket_listing_skips_owner_backfill_for_explicit_global_tenant(monkeypatch):
    payload = [{"name": "bucket-a", "tenant": "", "owner": "owner-a"}]
    ctx, rgw_admin = _build_ctx(endpoint_id=18, payload=payload)

    class EmptyBucketUiTagsService:
        def get_tags_for_targets(self, *, domain_kind, actor_user_id, targets):  # noqa: ARG002
            return {target: [] for target in targets}

    response = bucket_listing_service.compute_ceph_admin_bucket_listing(
        request=BucketListingRequest(),
        bucket_ui_tags_service=EmptyBucketUiTagsService(),
        actor_user_id=1,
        ctx=ctx,
    )

    assert [(item.name, item.tenant, item.owner) for item in response.items] == [
        ("bucket-a", None, "owner-a")
    ]
    assert response.items[0].ui_tags == []
    assert "tenant_metadata_resolved" not in response.items[0].model_dump()
    assert rgw_admin.get_all_buckets_calls == 1
    assert rgw_admin.get_bucket_info_calls == 0


def test_ceph_admin_rgw_bucket_payload_cache_coalesces_parallel_misses():
    payload = [{"name": "bucket-a", "owner": "owner-a"}]
    started = threading.Event()
    unblock = threading.Event()

    class BlockingRGWAdmin(FakeRGWAdmin):
        def get_all_buckets(self, with_stats: bool = True):
            self.get_all_buckets_calls += 1
            started.set()
            assert unblock.wait(timeout=1.0)
            return self._payload

    rgw_admin = BlockingRGWAdmin(payload)
    ctx = _ceph_admin_context(177, rgw_admin)
    results = []
    errors: list[Exception] = []

    def worker() -> None:
        try:
            results.append(
                _list_buckets(
                    page=1,
                    page_size=25,
                    filter=None,
                    advanced_filter=None,
                    sort_by="name",
                    sort_dir="asc",
                    include=[],
                    with_stats=False,
                    ctx=ctx,
                )
            )
        except Exception as exc:  # pragma: no cover - defensive capture for thread boundary
            errors.append(exc)

    first = threading.Thread(target=worker)
    second = threading.Thread(target=worker)
    first.start()
    assert started.wait(timeout=1.0)
    second.start()
    time.sleep(0.05)
    unblock.set()
    first.join(timeout=2.0)
    second.join(timeout=2.0)

    assert not errors
    assert rgw_admin.get_all_buckets_calls == 1
    assert len(results) == 2
    assert all(result.items[0].name == "bucket-a" for result in results)


def test_ceph_admin_bucket_listing_snapshot_cache_coalesces_parallel_misses(monkeypatch: pytest.MonkeyPatch):
    payload = [{"name": "bucket-a", "owner": "owner-a"}]
    ctx, rgw_admin = _build_ctx(endpoint_id=178, payload=payload)
    original_build_bucket_summary = rgw_bucket_metadata.build_bucket_summary
    started = threading.Event()
    unblock = threading.Event()
    calls = 0
    calls_lock = threading.Lock()
    results = []
    errors: list[Exception] = []

    def blocking_build_bucket_summary(entry: dict):
        nonlocal calls
        with calls_lock:
            calls += 1
            call_number = calls
        if call_number == 1:
            started.set()
            assert unblock.wait(timeout=1.0)
        return original_build_bucket_summary(entry)

    monkeypatch.setattr(rgw_bucket_metadata, "build_bucket_summary", blocking_build_bucket_summary)

    def worker() -> None:
        try:
            results.append(
                _list_buckets(
                    page=1,
                    page_size=25,
                    filter=None,
                    advanced_filter=None,
                    sort_by="name",
                    sort_dir="asc",
                    include=[],
                    with_stats=False,
                    ctx=ctx,
                )
            )
        except Exception as exc:  # pragma: no cover - defensive capture for thread boundary
            errors.append(exc)

    first = threading.Thread(target=worker)
    second = threading.Thread(target=worker)
    first.start()
    assert started.wait(timeout=1.0)
    second.start()
    time.sleep(0.05)
    with calls_lock:
        assert calls == 1
    unblock.set()
    first.join(timeout=2.0)
    second.join(timeout=2.0)

    assert not errors
    assert rgw_admin.get_all_buckets_calls == 1
    assert len(results) == 2
    assert all(result.items[0].name == "bucket-a" for result in results)
    with calls_lock:
        assert calls == 1


def test_ceph_admin_rgw_bucket_payload_serializes_stats_variants_for_endpoint(monkeypatch):
    payload = [{"name": "bucket-a", "owner": "owner-a"}]
    started = threading.Event()
    unblock = threading.Event()

    class BlockingStatsRGWAdmin(FakeRGWAdmin):
        def __init__(self, payload: list[dict]):
            super().__init__(payload)
            self.requested_modes: list[bool] = []

        def get_all_buckets(self, with_stats: bool = True):
            self.get_all_buckets_calls += 1
            self.requested_modes.append(with_stats)
            if with_stats:
                started.set()
                assert unblock.wait(timeout=1.0)
            return self._payload

    rgw_admin = BlockingStatsRGWAdmin(payload)
    ctx = _ceph_admin_context(179, rgw_admin)
    results = []
    errors: list[Exception] = []

    def worker(with_stats: bool) -> None:
        try:
            results.append(
                _list_buckets(
                    page=1,
                    page_size=25,
                    filter=None,
                    advanced_filter=None,
                    sort_by="name",
                    sort_dir="asc",
                    include=[],
                    with_stats=with_stats,
                    ctx=ctx,
                )
            )
        except Exception as exc:  # pragma: no cover - defensive capture for thread boundary
            errors.append(exc)

    first = threading.Thread(target=worker, args=(True,))
    second = threading.Thread(target=worker, args=(False,))
    first.start()
    assert started.wait(timeout=1.0)
    second.start()
    time.sleep(0.05)
    assert rgw_admin.get_all_buckets_calls == 1
    unblock.set()
    first.join(timeout=2.0)
    second.join(timeout=2.0)

    assert not errors
    assert rgw_admin.get_all_buckets_calls == 1
    assert rgw_admin.requested_modes == [True]
    assert len(results) == 2
    assert all(result.items[0].name == "bucket-a" for result in results)


def test_ceph_admin_bucket_listing_cache_expires_after_ttl(monkeypatch: pytest.MonkeyPatch):
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
    ]
    ctx, rgw_admin = _build_ctx(endpoint_id=33, payload=payload)
    now = 500.0

    monkeypatch.setattr(bucket_listing_cache, "monotonic", lambda: now)

    first = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )
    assert [item.name for item in first.items] == ["bucket-a", "bucket-b"]
    assert rgw_admin.get_all_buckets_calls == 1

    now = 2299.0
    second = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )
    assert [item.name for item in second.items] == ["bucket-a", "bucket-b"]
    assert rgw_admin.get_all_buckets_calls == 1

    now = 2301.0
    third = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )
    assert [item.name for item in third.items] == ["bucket-a", "bucket-b"]
    assert rgw_admin.get_all_buckets_calls == 2


def test_ceph_admin_bucket_query_endpoint_matches_get_for_same_payload(client):
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
        {"name": "bucket-c", "owner": "owner-c"},
    ]
    ctx, _ = _build_ctx(endpoint_id=17, payload=payload)
    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {"field": "name", "op": "in", "value": ["bucket-a", "bucket-c"]},
            ],
        }
    )

    app.dependency_overrides[dependencies.require_ceph_admin_enabled] = lambda: None
    app.dependency_overrides[ceph_admin_dependencies.get_ceph_admin_context] = lambda: ctx
    try:
        get_response = client.get(
            "/api/ceph-admin/endpoints/17/buckets",
            params={"advanced_filter": advanced_filter, "with_stats": "false"},
        )
        post_response = client.post(
            "/api/ceph-admin/endpoints/17/buckets/query",
            json={
                "page": 1,
                "page_size": 25,
                "advanced_filter": advanced_filter,
                "with_stats": False,
            },
        )
        assert get_response.status_code == 200
        assert post_response.status_code == 200
        assert post_response.json() == get_response.json()
    finally:
        app.dependency_overrides.pop(dependencies.require_ceph_admin_enabled, None)
        app.dependency_overrides.pop(ceph_admin_dependencies.get_ceph_admin_context, None)


def test_ceph_admin_get_bucket_versioning_returns_status(client, monkeypatch):
    ctx, _ = _build_ctx(endpoint_id=19, payload=[])
    captured: dict[str, object] = {}

    def fake_get_versioning(self, bucket_name, account):  # noqa: ANN001, ARG001
        captured["bucket_name"] = bucket_name
        captured["account_name"] = account.name
        return "Suspended"

    monkeypatch.setattr(BucketConfigurationService, "get_bucket_versioning_status", fake_get_versioning)

    app.dependency_overrides[dependencies.require_ceph_admin_enabled] = lambda: None
    app.dependency_overrides[ceph_admin_dependencies.get_ceph_admin_context] = lambda: ctx
    try:
        response = client.get("/api/ceph-admin/endpoints/19/buckets/demo-bucket/versioning")
    finally:
        app.dependency_overrides.pop(dependencies.require_ceph_admin_enabled, None)
        app.dependency_overrides.pop(ceph_admin_dependencies.get_ceph_admin_context, None)

    assert response.status_code == 200, response.text
    assert response.json() == {"status": "Suspended", "enabled": False}
    assert captured == {"bucket_name": "demo-bucket", "account_name": "ceph-admin:19"}


def test_ceph_admin_get_cors_uses_dedicated_cors_api(client, monkeypatch):
    ctx, _ = _build_ctx(endpoint_id=20, payload=[])
    calls: dict[str, int] = {"cors": 0}

    def fake_get_cors(self, bucket_name, account):  # noqa: ANN001, ARG001
        calls["cors"] += 1
        assert bucket_name == "demo-bucket"
        return [{"AllowedMethods": ["GET"], "AllowedOrigins": ["*"]}]

    def fail_get_properties(self, bucket_name, account):  # noqa: ANN001, ARG001
        raise AssertionError("get_bucket_properties should not be used for CORS")

    monkeypatch.setattr(BucketConfigurationService, "get_bucket_cors", fake_get_cors)
    monkeypatch.setattr(BucketConfigurationService, "get_bucket_properties", fail_get_properties)

    app.dependency_overrides[dependencies.require_ceph_admin_enabled] = lambda: None
    app.dependency_overrides[ceph_admin_dependencies.get_ceph_admin_context] = lambda: ctx
    try:
        response = client.get("/api/ceph-admin/endpoints/20/buckets/demo-bucket/cors")
    finally:
        app.dependency_overrides.pop(dependencies.require_ceph_admin_enabled, None)
        app.dependency_overrides.pop(ceph_admin_dependencies.get_ceph_admin_context, None)

    assert response.status_code == 200, response.text
    assert response.json() == {"rules": [{"AllowedMethods": ["GET"], "AllowedOrigins": ["*"]}]}
    assert calls == {"cors": 1}


def test_ceph_admin_bucket_query_endpoint_accepts_large_exact_name_list(client):
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
        {"name": "bucket-c", "owner": "owner-c"},
    ]
    ctx, _ = _build_ctx(endpoint_id=18, payload=payload)
    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {
                    "field": "name",
                    "op": "in",
                    "value": ["bucket-a", "bucket-c", *[f"bucket-{index:04d}" for index in range(1200)]],
                },
            ],
        }
    )

    app.dependency_overrides[dependencies.require_ceph_admin_enabled] = lambda: None
    app.dependency_overrides[ceph_admin_dependencies.get_ceph_admin_context] = lambda: ctx
    try:
        response = client.post(
            "/api/ceph-admin/endpoints/18/buckets/query",
            json={
                "page": 1,
                "page_size": 25,
                "advanced_filter": advanced_filter,
                "with_stats": False,
            },
        )
        assert response.status_code == 200
        payload = response.json()
        assert [item["name"] for item in payload["items"]] == ["bucket-a", "bucket-c"]
    finally:
        app.dependency_overrides.pop(dependencies.require_ceph_admin_enabled, None)
        app.dependency_overrides.pop(ceph_admin_dependencies.get_ceph_admin_context, None)


def test_ceph_admin_bucket_listing_name_contains_does_not_apply_exact_prefilter():
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "archive", "owner": "owner-b"},
    ]
    ctx, rgw_admin = _build_ctx(endpoint_id=19, payload=payload)
    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [{"field": "name", "op": "contains", "value": "bucket"}],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == ["bucket-a"]
    assert rgw_admin.get_all_buckets_calls == 1


def test_ceph_admin_bucket_listing_any_mixed_rule_does_not_apply_exact_name_prefilter():
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
        {"name": "bucket-c", "owner": "owner-c"},
    ]
    ctx, rgw_admin = _build_ctx(endpoint_id=20, payload=payload)
    advanced_filter = json.dumps(
        {
            "match": "any",
            "rules": [
                {"field": "name", "op": "eq", "value": "bucket-a"},
                {"field": "owner", "op": "eq", "value": "owner-b"},
            ],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == ["bucket-a", "bucket-b"]
    assert rgw_admin.get_all_buckets_calls == 1


def test_ceph_admin_bucket_listing_cache_can_be_invalidated_per_endpoint():
    payload = [{"name": "bucket-a", "owner": "owner-a"}, {"name": "bucket-b", "owner": "owner-b"}]
    ctx, rgw_admin = _build_ctx(endpoint_id=42, payload=payload)

    _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )
    bucket_listing_cache.invalidate_bucket_listing_cache(ctx.endpoint.id)
    _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert rgw_admin.get_all_buckets_calls == 2


def test_ceph_admin_bucket_listing_cache_refresh_endpoint_invalidates_endpoint_cache(client):
    payload = [{"name": "bucket-a", "owner": "owner-a"}, {"name": "bucket-b", "owner": "owner-b"}]
    ctx, rgw_admin = _build_ctx(endpoint_id=43, payload=payload)

    app.dependency_overrides[dependencies.require_ceph_admin_enabled] = lambda: None
    app.dependency_overrides[ceph_admin_dependencies.get_ceph_admin_context] = lambda: ctx
    try:
        first = client.get("/api/ceph-admin/endpoints/43/buckets", params={"with_stats": "false"})
        second = client.get("/api/ceph-admin/endpoints/43/buckets", params={"with_stats": "false"})
        assert first.status_code == 200, first.text
        assert second.status_code == 200, second.text
        assert rgw_admin.get_all_buckets_calls == 1

        refresh = client.post("/api/ceph-admin/endpoints/43/buckets/cache/refresh")
        assert refresh.status_code == 200, refresh.text
        assert refresh.json() == {"refreshed": True, "endpoint_id": 43}

        after_refresh = client.get("/api/ceph-admin/endpoints/43/buckets", params={"with_stats": "false"})
        assert after_refresh.status_code == 200, after_refresh.text
        assert rgw_admin.get_all_buckets_calls == 2
    finally:
        app.dependency_overrides.pop(dependencies.require_ceph_admin_enabled, None)
        app.dependency_overrides.pop(ceph_admin_dependencies.get_ceph_admin_context, None)


def test_ceph_admin_bucket_listing_force_refresh_reloads_the_endpoint_listing(client):
    payload = [{"name": "bucket-a", "owner": "owner-a"}, {"name": "bucket-b", "owner": "owner-b"}]
    ctx, rgw_admin = _build_ctx(endpoint_id=44, payload=payload)

    app.dependency_overrides[dependencies.require_ceph_admin_enabled] = lambda: None
    app.dependency_overrides[ceph_admin_dependencies.get_ceph_admin_context] = lambda: ctx
    try:
        first = client.get("/api/ceph-admin/endpoints/44/buckets", params={"with_stats": "false"})
        second = client.get("/api/ceph-admin/endpoints/44/buckets", params={"with_stats": "false"})
        assert first.status_code == 200, first.text
        assert second.status_code == 200, second.text
        assert rgw_admin.get_all_buckets_calls == 1

        fresh = client.get(
            "/api/ceph-admin/endpoints/44/buckets",
            params={"with_stats": "false", "force_refresh": "true"},
        )
        assert fresh.status_code == 200, fresh.text
        assert rgw_admin.get_all_buckets_calls == 2

        after_fresh = client.get("/api/ceph-admin/endpoints/44/buckets", params={"with_stats": "false"})
        assert after_fresh.status_code == 200, after_fresh.text
        assert rgw_admin.get_all_buckets_calls == 2
    finally:
        app.dependency_overrides.pop(dependencies.require_ceph_admin_enabled, None)
        app.dependency_overrides.pop(ceph_admin_dependencies.get_ceph_admin_context, None)


def test_ceph_admin_bucket_listing_cache_does_not_leak_owner_name_mutations():
    payload = [
        {"name": "bucket-a", "owner": "RGW00000000000000001"},
        {"name": "bucket-b", "owner": "RGW00000000000000002"},
    ]
    ctx, rgw_admin = _build_ctx(endpoint_id=73, payload=payload)

    with_owner_name = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=["owner_name"],
        with_stats=False,
        ctx=ctx,
    )
    without_owner_name = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert all(item.owner_name for item in with_owner_name.items)
    assert all(item.owner_name is None for item in without_owner_name.items)
    assert rgw_admin.get_all_buckets_calls == 1


def test_ceph_admin_bucket_listing_cache_does_not_leak_lifecycle_column_details(monkeypatch: pytest.MonkeyPatch):
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
    ]
    ctx, rgw_admin = _build_ctx(endpoint_id=74, payload=payload)

    lifecycle_by_bucket = {
        "bucket-a": [{"ID": "exp-a", "Expiration": {"Days": 7}, "Transitions": [{"Days": 30, "StorageClass": "GLACIER"}]}],
        "bucket-b": [{"ID": "exp-b", "Expiration": {"Days": 14}}],
    }

    def fake_get_lifecycle(self, name: str, account):
        return BucketLifecycleConfig(rules=lifecycle_by_bucket.get(name, []))

    monkeypatch.setattr(BucketConfigurationService, "get_lifecycle", fake_get_lifecycle)

    with_details = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=["lifecycle_expiration_days", "lifecycle_transition_days"],
        with_stats=False,
        ctx=ctx,
    )
    without_details = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert with_details.items[0].column_details == {
        "lifecycle_expiration_days": [7],
        "lifecycle_transition_days": [30],
    }
    assert with_details.items[1].column_details == {
        "lifecycle_expiration_days": [14],
        "lifecycle_transition_days": [],
    }
    assert all(item.column_details is None for item in without_details.items)
    assert rgw_admin.get_all_buckets_calls == 1


def test_ceph_admin_bucket_listing_cache_is_reused_for_quick_filter_changes():
    payload = [
        {"name": "alpha-bucket", "owner": "owner-a"},
        {"name": "beta-bucket", "owner": "owner-b"},
        {"name": "gamma-bucket", "owner": "owner-c"},
    ]
    ctx, rgw_admin = _build_ctx(endpoint_id=91, payload=payload)

    first = _list_buckets(
        page=1,
        page_size=25,
        filter="a",
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )
    second = _list_buckets(
        page=1,
        page_size=25,
        filter="al",
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in first.items] == ["alpha-bucket", "beta-bucket", "gamma-bucket"]
    assert [item.name for item in second.items] == ["alpha-bucket"]
    assert first.total == 3
    assert second.total == 1
    assert first.has_next is False
    assert second.has_next is False
    assert rgw_admin.get_all_buckets_calls == 1


def test_ceph_admin_bucket_listing_name_filter_uses_single_bulk_rgw_call():
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
        {"name": "bucket-c", "owner": "owner-c"},
    ]
    ctx, rgw_admin = _build_ctx(endpoint_id=109, payload=payload)

    first_filter = json.dumps(
        {
            "match": "any",
            "rules": [{"field": "name", "op": "in", "value": ["bucket-a", "bucket-c"]}],
        }
    )
    second_filter = json.dumps(
        {
            "match": "any",
            "rules": [{"field": "name", "op": "in", "value": ["bucket-b"]}],
        }
    )

    first = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=first_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )
    second = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=second_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in first.items] == ["bucket-a", "bucket-c"]
    assert [item.name for item in second.items] == ["bucket-b"]
    assert rgw_admin.get_all_buckets_calls == 1
    assert rgw_admin.get_bucket_info_calls == 0


def test_ceph_admin_bucket_listing_owner_filter_requires_top_level_owner():
    payload = [
        {"bucket": "bucket-a", "owner": "RGW00000000000000001"},
        {"bucket": "bucket-b", "owner": "RGW00000000000000002"},
    ]
    ctx, rgw_admin = _build_ctx(endpoint_id=151, payload=payload)

    owner_filter = json.dumps(
        {
            "match": "all",
            "rules": [{"field": "owner", "op": "contains", "value": "RGW00000000000000001"}],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=owner_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == ["bucket-a"]
    assert response.items[0].owner == "RGW00000000000000001"
    assert rgw_admin.get_all_buckets_calls == 1
    assert rgw_admin.get_bucket_info_calls == 0


def test_ceph_admin_bucket_listing_any_mixed_filter_prefers_bulk_field_rules(monkeypatch: pytest.MonkeyPatch):
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
        {"name": "bucket-c", "owner": "owner-c"},
    ]
    ctx, _ = _build_ctx(endpoint_id=161, payload=payload)
    captured: dict[str, object] = {}

    def fake_enrich(
        buckets: list[BucketListingSummary],
        requested: set[str],
        include_tags: bool,
        service,
        execution_context,
        **_progress,
    ) -> list[BucketListingSummary]:
        captured["names"] = [bucket.name for bucket in buckets]
        captured["requested"] = requested
        captured["include_tags"] = include_tags
        enriched: list[BucketListingSummary] = []
        for bucket in buckets:
            base = bucket.model_dump()
            if bucket.name == "bucket-b":
                base["features"] = {"versioning": BucketFeatureStatus(state="Enabled", tone="active")}
            else:
                base["features"] = {"versioning": BucketFeatureStatus(state="Disabled", tone="inactive")}
            enriched.append(BucketListingSummary(**base))
        return enriched

    monkeypatch.setattr(bucket_listing_snapshot, "enrich_buckets", fake_enrich)

    mixed_filter = json.dumps(
        {
            "match": "any",
            "rules": [
                {"field": "owner", "op": "contains", "value": "owner-a"},
                {"feature": "versioning", "state": "enabled"},
            ],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=mixed_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert captured["names"] == ["bucket-b", "bucket-c"]
    assert captured["requested"] == {"versioning"}
    assert captured["include_tags"] is False
    assert [item.name for item in response.items] == ["bucket-a", "bucket-b"]
    assert all(item.features is None for item in response.items)


def test_ceph_admin_bucket_listing_notifications_include_and_filter(monkeypatch: pytest.MonkeyPatch):
    payload = [
        {"name": "bucket-configured", "owner": "owner-a"},
        {"name": "bucket-empty", "owner": "owner-b"},
    ]
    ctx, _ = _build_ctx(endpoint_id=166, payload=payload)

    def fake_get_notifications(self, bucket_name, *_args, **_kwargs):  # noqa: ANN001, ARG001
        if bucket_name == "bucket-configured":
            return BucketNotificationConfiguration(
                configuration={
                    "TopicConfigurations": [
                        {
                            "Id": "topic-1",
                            "TopicArn": "arn:aws:sns:us-east-1:123456789012:bucket-events",
                            "Events": ["s3:ObjectCreated:*"],
                        }
                    ]
                }
            )
        return BucketNotificationConfiguration(configuration={"TopicConfigurations": [], "QueueConfigurations": [{}]})

    monkeypatch.setattr(BucketConfigurationService, "get_bucket_notifications", fake_get_notifications)

    included = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=["notifications"],
        with_stats=False,
        ctx=ctx,
    )

    assert included.items[0].features is not None
    assert included.items[0].features["notifications"].state == "Configured"
    assert included.items[0].features["notifications"].tone == "active"
    assert included.items[1].features is not None
    assert included.items[1].features["notifications"].state == "Not set"
    assert included.items[1].features["notifications"].tone == "inactive"

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {"feature": "notifications", "state": "enabled"},
            ],
        }
    )

    filtered = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in filtered.items] == ["bucket-configured"]


def test_ceph_admin_bucket_listing_notification_detail_filters_and_topic_column(monkeypatch: pytest.MonkeyPatch):
    payload = [
        {"name": "bucket-alpha", "owner": "owner-a"},
        {"name": "bucket-beta", "owner": "owner-b"},
        {"name": "bucket-gamma", "owner": "owner-c"},
    ]
    ctx, _ = _build_ctx(endpoint_id=167, payload=payload)

    notification_configs = {
        "bucket-alpha": {
            "TopicConfigurations": [
                {
                    "Id": "images-created",
                    "TopicArn": "arn:aws:sns:us-east-1:123456789012:images-topic",
                    "Events": ["s3:ObjectCreated:*"],
                    "Filter": {
                        "Key": {
                            "FilterRules": [
                                {"Name": "prefix", "Value": "images/"},
                                {"Name": "suffix", "Value": ".jpg"},
                            ]
                        }
                    },
                }
            ],
            "QueueConfigurations": [
                {
                    "Id": "queue-logs",
                    "QueueArn": "arn:aws:sqs:us-east-1:123456789012:audit-queue",
                    "Events": ["s3:ObjectRemoved:*"],
                }
            ],
            "EventBridgeConfiguration": {},
        },
        "bucket-beta": {
            "TopicConfigurations": [
                {
                    "Id": "images-removed",
                    "TopicArn": "arn:aws:sns:us-east-1:123456789012:images-topic",
                    "Events": ["s3:ObjectRemoved:*"],
                    "Filter": {
                        "Key": {
                            "FilterRules": [
                                {"Name": "prefix", "Value": "images/"},
                                {"Name": "suffix", "Value": ".jpg"},
                            ]
                        }
                    },
                }
            ]
        },
        "bucket-gamma": {
            "TopicConfigurations": [
                {
                    "Id": "logs-created",
                    "TopicName": "audit-topic",
                    "TopicArn": "arn:aws:sns:us-east-1:123456789012:topic-fallback",
                    "Events": ["s3:ObjectCreated:*"],
                    "Filter": {"Key": {"FilterRules": [{"Name": "prefix", "Value": "logs/"}]}},
                }
            ]
        },
    }

    def fake_get_notifications(self, bucket_name, *_args, **_kwargs):  # noqa: ANN001, ARG001
        return BucketNotificationConfiguration(configuration=notification_configs.get(bucket_name, {}))

    monkeypatch.setattr(BucketConfigurationService, "get_bucket_notifications", fake_get_notifications)

    included = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=["notification_topic_names"],
        with_stats=False,
        ctx=ctx,
    )

    assert included.items[0].column_details == {"notification_topic_names": ["images-topic"]}
    assert included.items[1].column_details == {"notification_topic_names": ["images-topic"]}
    assert included.items[2].column_details == {"notification_topic_names": ["audit-topic"]}

    def filter_names(rules: list[dict]) -> list[str]:
        response = _list_buckets(
            page=1,
            page_size=25,
            filter=None,
            advanced_filter=json.dumps({"match": "all", "rules": rules}),
            sort_by="name",
            sort_dir="asc",
            include=[],
            with_stats=False,
            ctx=ctx,
        )
        return [item.name for item in response.items]

    assert filter_names([{"feature": "notifications", "param": "notification_topic_name", "op": "contains", "value": "images-topic"}]) == [
        "bucket-alpha",
        "bucket-beta",
    ]
    assert filter_names([{"feature": "notifications", "param": "notification_event", "op": "has", "value": "s3:ObjectCreated:*"}]) == [
        "bucket-alpha",
        "bucket-gamma",
    ]
    assert filter_names([{"feature": "notifications", "param": "notification_filter_prefix", "op": "has", "value": "logs/"}]) == [
        "bucket-gamma"
    ]
    assert filter_names([{"feature": "notifications", "param": "notification_filter_suffix", "op": "has", "value": ".jpg"}]) == [
        "bucket-alpha",
        "bucket-beta",
    ]
    assert filter_names([{"feature": "notifications", "param": "notification_rule_type", "op": "has", "value": "queue"}]) == [
        "bucket-alpha"
    ]
    assert filter_names([{"feature": "notifications", "param": "notification_eventbridge_present", "op": "eq", "value": True}]) == [
        "bucket-alpha"
    ]
    assert filter_names(
        [
            {"feature": "notifications", "param": "notification_topic_name", "op": "contains", "value": "images-topic"},
            {"feature": "notifications", "param": "notification_event", "op": "has", "value": "s3:ObjectCreated:*"},
            {"feature": "notifications", "param": "notification_filter_prefix", "op": "has", "value": "images/"},
            {"feature": "notifications", "param": "notification_filter_suffix", "op": "has", "value": ".jpg"},
        ]
    ) == ["bucket-alpha"]


def test_ceph_admin_bucket_listing_tag_filter_matches_s3_tags(monkeypatch: pytest.MonkeyPatch):
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
    ]
    ctx, _ = _build_ctx(endpoint_id=171, payload=payload)

    def fake_enrich(
        buckets: list[BucketListingSummary],
        requested: set[str],
        include_tags: bool,
        service,
        execution_context,
        **_progress,
    ) -> list[BucketListingSummary]:
        assert requested == set()
        assert include_tags is True
        enriched: list[BucketListingSummary] = []
        for bucket in buckets:
            base = bucket.model_dump()
            if bucket.name == "bucket-a":
                base["tags"] = [{"key": "env", "value": "prod"}]
            else:
                base["tags"] = [{"key": "env", "value": "dev"}]
            enriched.append(BucketListingSummary(**base))
        return enriched

    monkeypatch.setattr(bucket_listing_snapshot, "enrich_buckets", fake_enrich)

    tag_filter = json.dumps(
        {
            "match": "all",
            "rules": [{"field": "tag", "op": "contains", "value": "env=prod"}],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=tag_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == ["bucket-a"]


def test_ceph_admin_bucket_listing_any_tag_filter_prefers_bulk_field_rules(monkeypatch: pytest.MonkeyPatch):
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
        {"name": "bucket-c", "owner": "owner-c"},
    ]
    ctx, _ = _build_ctx(endpoint_id=172, payload=payload)
    captured: dict[str, object] = {}

    def fake_enrich(
        buckets: list[BucketListingSummary],
        requested: set[str],
        include_tags: bool,
        service,
        execution_context,
        **_progress,
    ) -> list[BucketListingSummary]:
        captured["names"] = [bucket.name for bucket in buckets]
        captured["requested"] = requested
        captured["include_tags"] = include_tags
        enriched: list[BucketListingSummary] = []
        for bucket in buckets:
            base = bucket.model_dump()
            base["tags"] = [{"key": "env", "value": "prod"}] if bucket.name == "bucket-c" else [{"key": "env", "value": "dev"}]
            enriched.append(BucketListingSummary(**base))
        return enriched

    monkeypatch.setattr(bucket_listing_snapshot, "enrich_buckets", fake_enrich)

    mixed_filter = json.dumps(
        {
            "match": "any",
            "rules": [
                {"field": "owner", "op": "contains", "value": "owner-a"},
                {"field": "tag", "op": "contains", "value": "env=prod"},
            ],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=mixed_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert captured["names"] == ["bucket-b", "bucket-c"]
    assert captured["requested"] == set()
    assert captured["include_tags"] is True
    assert [item.name for item in response.items] == ["bucket-a", "bucket-c"]
    assert all(item.tags is None for item in response.items)


def test_ceph_admin_bucket_listing_owner_name_lookup_deduplicates_same_owner():
    payload = [
        {"name": "bucket-a", "owner": "RGW00000000000000001"},
        {"name": "bucket-b", "owner": "RGW00000000000000001"},
        {"name": "bucket-c", "owner": "RGW00000000000000001"},
    ]
    ctx, rgw_admin = _build_ctx(endpoint_id=173, payload=payload)

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=["owner_name"],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.owner_name for item in response.items] == ["Owner-RGW00000000000000001"] * 3
    assert rgw_admin.get_bucket_info_calls == 0
    assert rgw_admin.get_account_calls == 1


@pytest.mark.parametrize("owner_kind", ["account", "user"])
@pytest.mark.parametrize("invalidate_all", [False, True])
@pytest.mark.parametrize("old_finishes_first", [False, True])
def test_owner_metadata_cache_invalidation_detaches_pending_detail_load(
    owner_kind,
    invalidate_all,
    old_finishes_first,
):
    started = [threading.Event(), threading.Event()]
    release = [threading.Event(), threading.Event()]
    calls: list[int] = []
    calls_lock = threading.Lock()

    class BlockingOwnerRGWAdmin:
        def _load(self):
            with calls_lock:
                generation = len(calls)
                calls.append(generation)
            started[generation].set()
            assert release[generation].wait(timeout=5)
            if owner_kind == "account":
                return {"id": "RGW00000000000000001", "name": f"generation-{generation}"}
            return {"uid": "user-a", "display_name": f"generation-{generation}"}

        def get_account(self, *args, **kwargs):  # noqa: ARG002
            return self._load()

        def get_user(self, *args, **kwargs):  # noqa: ARG002
            return self._load()

    service = BucketOwnerMetadataService(
        endpoint_id=17,
        rgw_admin=BlockingOwnerRGWAdmin(),
    )

    def read_detail():
        if owner_kind == "account":
            payload = service._get_account_detail("RGW00000000000000001")
            return payload["name"]
        payload = service._get_user_detail("user-a", tenant=None)
        return payload["display_name"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        old = pool.submit(read_detail)
        try:
            assert started[0].wait(timeout=2)
            invalidate_bucket_owner_metadata_cache(None if invalidate_all else 17)
            fresh = pool.submit(read_detail)
            assert started[1].wait(timeout=2)
            if old_finishes_first:
                release[0].set()
                assert old.result(timeout=2) == "generation-0"
            release[1].set()
            assert fresh.result(timeout=2) == "generation-1"
            if not old_finishes_first:
                release[0].set()
                assert old.result(timeout=2) == "generation-0"
            assert read_detail() == "generation-1"
        finally:
            for event in release:
                event.set()

    assert calls == [0, 1]


def test_ceph_admin_bucket_listing_owner_name_skips_account_lookup_when_feature_disabled():
    class FeatureDisabledAdmin(FakeRGWAdmin):
        def __init__(self, payload: list[dict]):
            super().__init__(payload)

        def get_account(
            self,
            owner_id: str,
            allow_not_found: bool = True,
            allow_not_implemented: bool = False,
        ):
            self.get_account_calls += 1
            return {"id": owner_id, "name": f"Owner-{owner_id}"}

        def get_user(
            self,
            uid: str,
            tenant: str | None = None,
            allow_not_found: bool = True,
        ):
            self.get_user_calls += 1
            return {"uid": uid, "display_name": f"Display-{uid}"}

    payload = [
        {"name": "bucket-a", "owner": "user-alpha"},
        {"name": "bucket-b", "owner": "user-beta"},
    ]
    rgw_admin = FeatureDisabledAdmin(payload)
    ctx = _ceph_admin_context(
        174,
        rgw_admin,
        features=persisted_endpoint_features("features:\n  account:\n    enabled: false\n"),
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=["owner_name"],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.owner_name for item in response.items] == ["Display-user-alpha", "Display-user-beta"]
    assert rgw_admin.get_account_calls == 0
    assert rgw_admin.get_user_calls == 2


def test_ceph_admin_bucket_listing_owner_name_reads_nested_user_payload():
    class UserOnlyAdmin(FakeRGWAdmin):
        def get_account(
            self,
            owner_id: str,
            allow_not_found: bool = True,
            allow_not_implemented: bool = False,
        ):
            self.get_account_calls += 1
            return {"not_found": True}

    payload = [{"name": "bucket-a", "owner": "user-alpha"}]
    rgw_admin = UserOnlyAdmin(
        payload,
        user_details={
            (None, "user-alpha"): {
                "user": {
                    "uid": "user-alpha",
                    "display_name": "Nested User Alpha",
                }
            }
        },
    )
    ctx = _ceph_admin_context(175, rgw_admin)

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=["owner_name"],
        with_stats=False,
        ctx=ctx,
    )

    assert response.items[0].owner_name == "Nested User Alpha"


def test_bucket_owner_metadata_service_reads_nested_user_display_name():
    rgw_admin = FakeRGWAdmin(
        [],
        user_details={
            (None, "user-alpha"): {
                "user": {
                    "uid": "user-alpha",
                    "display_name": "Nested User Alpha",
                }
            }
        },
    )
    bucket = BucketListingSummary(name="bucket-a", tenant=None, owner="user-alpha")

    BucketOwnerMetadataService(endpoint_id=176, rgw_admin=rgw_admin).enrich_buckets(
        [bucket],
        include_name=True,
    )

    assert bucket.owner_name == "Nested User Alpha"


def test_ceph_admin_bucket_listing_owner_name_filter_accounts_only_limits_rgw_calls():
    payload = [
        {"name": "bucket-account", "owner": "RGW00000000000000001"},
        {"name": "bucket-user", "owner": "user-alpha"},
    ]
    ctx, rgw_admin = _build_ctx(endpoint_id=181, payload=payload)

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {"field": "owner_name", "op": "contains", "value": "owner-rgw00000000000000001"},
                {"field": "owner_kind", "op": "eq", "value": "account"},
            ],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == ["bucket-account"]
    assert rgw_admin.get_bucket_info_calls == 0
    assert rgw_admin.get_account_calls == 1
    assert rgw_admin.get_user_calls == 0


def test_ceph_admin_bucket_listing_owner_name_filter_users_only_limits_rgw_calls():
    payload = [
        {"name": "bucket-account", "owner": "RGW00000000000000001"},
        {"name": "bucket-user", "owner": "user-alpha"},
    ]
    ctx, rgw_admin = _build_ctx(endpoint_id=182, payload=payload)

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {"field": "owner_name", "op": "contains", "value": "user-user-alpha"},
                {"field": "owner_kind", "op": "eq", "value": "user"},
            ],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == ["bucket-user"]
    assert rgw_admin.get_account_calls == 0
    assert rgw_admin.get_user_calls == 1


def test_ceph_admin_bucket_listing_owner_name_filter_is_strict_for_user_display_name():
    payload = [
        {"name": "bucket-user", "owner": "user-alpha"},
        {"name": "bucket-other", "owner": "user-beta"},
    ]
    ctx, _ = _build_ctx(endpoint_id=183, payload=payload)

    class NoDisplayNameAdmin(FakeRGWAdmin):
        def get_account(
            self,
            owner_id: str,
            allow_not_found: bool = True,
            allow_not_implemented: bool = False,
        ):
            return None

        def get_user(self, uid: str, tenant: str | None = None, allow_not_found: bool = True):
            return {"user": {"uid": uid}}

    ctx = replace(ctx, rgw_admin=NoDisplayNameAdmin(payload))

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [{"field": "owner_name", "op": "contains", "value": "user-alpha"}],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == []


def test_ceph_admin_bucket_listing_owner_name_filter_is_strict_for_account_name():
    payload = [
        {"name": "bucket-account", "owner": "RGW00000000000000001"},
        {"name": "bucket-other", "owner": "RGW00000000000000002"},
    ]
    ctx, _ = _build_ctx(endpoint_id=184, payload=payload)

    class IdOnlyAccountAdmin(FakeRGWAdmin):
        def get_account(
            self,
            owner_id: str,
            allow_not_found: bool = True,
            allow_not_implemented: bool = False,
        ):
            return {"id": owner_id}

        def get_user(self, uid: str, tenant: str | None = None, allow_not_found: bool = True):
            return None

    ctx = replace(ctx, rgw_admin=IdOnlyAccountAdmin(payload))

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [{"field": "owner_name", "op": "contains", "value": "rgw00000000000000001"}],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == []


def test_ceph_admin_bucket_listing_owner_name_filter_is_strict_for_account_name_field():
    payload = [
        {"name": "bucket-account", "owner": "RGW00000000000000001"},
        {"name": "bucket-other", "owner": "RGW00000000000000002"},
    ]
    ctx, _ = _build_ctx(endpoint_id=185, payload=payload)

    class AccountNameOnlyAdmin(FakeRGWAdmin):
        def get_account(
            self,
            owner_id: str,
            allow_not_found: bool = True,
            allow_not_implemented: bool = False,
        ):
            return {"id": owner_id, "account_name": f"Owner-{owner_id}"}

        def get_user(self, uid: str, tenant: str | None = None, allow_not_found: bool = True):
            return None

    ctx = replace(ctx, rgw_admin=AccountNameOnlyAdmin(payload))

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [{"field": "owner_name", "op": "contains", "value": "owner-rgw00000000000000001"}],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == []


def test_ceph_admin_bucket_listing_owner_name_reads_nested_account_name():
    payload = [
        {"name": "bucket-account", "owner": "RGW00000000000000001"},
        {"name": "bucket-other", "owner": "RGW00000000000000002"},
    ]
    ctx, _ = _build_ctx(endpoint_id=186, payload=payload)

    class NestedAccountAdmin(FakeRGWAdmin):
        def get_account(
            self,
            owner_id: str,
            allow_not_found: bool = True,
            allow_not_implemented: bool = False,
        ):
            return {
                "name": "Wrong wrapper name",
                "account": {
                    "id": owner_id,
                    "name": f"Owner-{owner_id}",
                },
            }

        def get_user(self, uid: str, tenant: str | None = None, allow_not_found: bool = True):
            return None

    ctx = replace(ctx, rgw_admin=NestedAccountAdmin(payload))
    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {
                    "field": "owner_name",
                    "op": "contains",
                    "value": "owner-rgw00000000000000001",
                }
            ],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == ["bucket-account"]


def test_ceph_admin_bucket_listing_owner_name_filter_loads_owner_metadata_when_bulk_without_stats():
    class NamesOnlyWithoutStatsAdmin:
        def __init__(self):
            self.calls: list[bool] = []
            self.info_calls: list[tuple[str, bool]] = []

        def get_all_buckets(self, with_stats: bool = True):
            self.calls.append(with_stats)
            return ["bucket-a", "bucket-b"]

        def get_bucket_info(self, bucket_name: str, stats: bool = True, allow_not_found: bool = False):
            self.info_calls.append((bucket_name, stats))
            owners = {
                "bucket-a": "user-alpha",
                "bucket-b": "user-beta",
            }
            return {"name": bucket_name, "owner": owners.get(bucket_name)}

        def get_account(
            self,
            owner_id: str,
            allow_not_found: bool = True,
            allow_not_implemented: bool = False,
        ):
            return None

        def get_user(self, uid: str, tenant: str | None = None, allow_not_found: bool = True):
            return {"uid": uid, "display_name": f"Display-{uid}"}

    rgw_admin = NamesOnlyWithoutStatsAdmin()
    ctx = _ceph_admin_context(186, rgw_admin)

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [{"field": "owner_name", "op": "eq", "value": "Display-user-alpha"}],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == ["bucket-a"]
    assert rgw_admin.calls == [False]
    assert rgw_admin.info_calls == [("bucket-a", False), ("bucket-b", False)]


def test_ceph_admin_bucket_listing_falls_back_without_stats_and_backfills_owner(monkeypatch):
    class StatsFallbackAdmin:
        def __init__(self):
            self.calls: list[bool] = []
            self.info_calls: list[tuple[str, bool]] = []

        def get_all_buckets(self, with_stats: bool = True):
            self.calls.append(with_stats)
            if with_stats:
                raise RGWAdminError("stats call failed")
            return ["bucket-a", "bucket-b"]

        def get_bucket_info(self, bucket_name: str, stats: bool = True, allow_not_found: bool = False):
            self.info_calls.append((bucket_name, stats))
            owners = {
                "bucket-a": "owner-a",
                "bucket-b": "owner-b",
            }
            return {"name": bucket_name, "owner": owners.get(bucket_name)}

    rgw_admin = StatsFallbackAdmin()
    ctx = _ceph_admin_context(188, rgw_admin)

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=True,
        ctx=ctx,
    )

    assert response.stats_available is False
    assert response.stats_warning
    assert [(item.name, item.owner) for item in response.items] == [
        ("bucket-a", "owner-a"),
        ("bucket-b", "owner-b"),
    ]
    assert rgw_admin.calls == [True, False]
    assert rgw_admin.info_calls == [("bucket-a", False), ("bucket-b", False)]


def test_ceph_admin_bucket_listing_returns_gateway_timeout_without_fallback(monkeypatch):
    class TimingOutStatsAdmin:
        def __init__(self):
            self.calls: list[bool] = []

        def get_all_buckets(self, with_stats: bool = True):
            self.calls.append(with_stats)
            cause = RequestsTimeout("Read timed out")
            raise RGWAdminError("RGW admin request failed") from cause

    rgw_admin = TimingOutStatsAdmin()
    ctx = _ceph_admin_context(190, rgw_admin)

    with pytest.raises(HTTPException) as exc:
        _list_buckets(
            page=1,
            page_size=25,
            filter=None,
            advanced_filter=None,
            sort_by="name",
            sort_dir="asc",
            include=[],
            with_stats=True,
            ctx=ctx,
        )

    assert exc.value.status_code == 504
    assert exc.value.detail == "RGW admin request failed"
    assert rgw_admin.calls == [True]


def test_ceph_admin_bucket_listing_rejects_stats_sort_when_stats_fetch_fails(monkeypatch):
    class FailingStatsAdmin:
        def get_all_buckets(self, with_stats: bool = True):
            if with_stats:
                raise RGWAdminError("stats call failed")
            return ["bucket-a"]

    rgw_admin = FailingStatsAdmin()
    ctx = _ceph_admin_context(189, rgw_admin)

    with pytest.raises(HTTPException) as exc:
        _list_buckets(
            page=1,
            page_size=25,
            filter=None,
            advanced_filter=None,
            sort_by="used_bytes",
            sort_dir="desc",
            include=[],
            with_stats=True,
            ctx=ctx,
        )

    assert exc.value.status_code == 502
    assert "Bucket stats are unavailable" in str(exc.value.detail)


def test_ceph_admin_bucket_listing_sort_by_usage_treats_missing_values_as_zero(monkeypatch):
    payload = [
        {"name": "bucket-max", "owner": "owner-a", "usage": {"total_bytes": 4096, "total_objects": 7}},
        {"name": "bucket-missing", "owner": "owner-c", "usage": {}},
        {"name": "bucket-zero", "owner": "owner-b", "usage": {"total_bytes": 0, "total_objects": 0}},
    ]
    ctx, rgw_admin = _build_ctx(endpoint_id=187, payload=payload)

    used_desc = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=None,
        sort_by="used_bytes",
        sort_dir="desc",
        include=[],
        with_stats=True,
        ctx=ctx,
    )
    used_asc = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=None,
        sort_by="used_bytes",
        sort_dir="asc",
        include=[],
        with_stats=True,
        ctx=ctx,
    )
    objects_desc = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=None,
        sort_by="object_count",
        sort_dir="desc",
        include=[],
        with_stats=True,
        ctx=ctx,
    )
    objects_asc = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=None,
        sort_by="object_count",
        sort_dir="asc",
        include=[],
        with_stats=True,
        ctx=ctx,
    )

    assert [item.name for item in used_desc.items] == ["bucket-max", "bucket-missing", "bucket-zero"]
    assert [item.name for item in used_asc.items] == ["bucket-missing", "bucket-zero", "bucket-max"]
    assert [item.name for item in objects_desc.items] == ["bucket-max", "bucket-missing", "bucket-zero"]
    assert [item.name for item in objects_asc.items] == ["bucket-missing", "bucket-zero", "bucket-max"]
    assert rgw_admin.get_all_buckets_calls == 1


def test_ceph_admin_bucket_listing_prefers_quota_max_size_bytes_when_both_units_are_present(monkeypatch):
    max_size_bytes = 10 * 1024 * 1024 * 1024
    payload = [
        {
            "name": "bucket-a",
            "owner": "owner-a",
            "bucket_quota": {
                "max_size": max_size_bytes,
                "max_size_kb": max_size_bytes // 1024,
                "max_objects": 1000,
            },
        }
    ]
    ctx, rgw_admin = _build_ctx(endpoint_id=188, payload=payload)

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=True,
        ctx=ctx,
    )

    assert len(response.items) == 1
    assert response.items[0].quota_max_size_bytes == max_size_bytes
    assert response.items[0].quota_max_size_bytes != max_size_bytes * 1024
    assert rgw_admin.get_all_buckets_calls == 1


def test_ceph_admin_bucket_listing_lifecycle_param_filters_use_same_rule_matching(monkeypatch: pytest.MonkeyPatch):
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
        {"name": "bucket-c", "owner": "owner-c"},
    ]
    ctx, _ = _build_ctx(endpoint_id=201, payload=payload)

    lifecycle_by_bucket = {
        "bucket-a": [
            {"ID": "keep-temp", "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 3}},
            {"ID": "archive"},
        ],
        "bucket-b": [
            {"ID": "archive", "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 10}},
        ],
        "bucket-c": [
            {"ID": "keep-temp"},
            {"ID": "archive", "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 10}},
        ],
    }

    def fake_get_lifecycle(self, name: str, account):
        return BucketLifecycleConfig(rules=lifecycle_by_bucket.get(name, []))

    monkeypatch.setattr(BucketConfigurationService, "get_lifecycle", fake_get_lifecycle)

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {"feature": "lifecycle_rules", "param": "lifecycle_rule_id", "op": "eq", "value": "keep-temp"},
                {"feature": "lifecycle_rules", "param": "lifecycle_abort_multipart_days", "op": "gte", "value": 3},
            ],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    # bucket-c does not match because name and abort conditions are on different lifecycle rules.
    assert [item.name for item in response.items] == ["bucket-a"]


def test_ceph_admin_bucket_listing_lifecycle_rule_name_can_be_negated_with_quantifier_none(monkeypatch: pytest.MonkeyPatch):
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
    ]
    ctx, _ = _build_ctx(endpoint_id=202, payload=payload)

    def fake_get_lifecycle(self, name: str, account):
        rules = [{"ID": "archive"}] if name == "bucket-b" else [{"ID": "keep"}]
        return BucketLifecycleConfig(rules=rules)

    monkeypatch.setattr(BucketConfigurationService, "get_lifecycle", fake_get_lifecycle)

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {
                    "feature": "lifecycle_rules",
                    "param": "lifecycle_rule_id",
                    "op": "eq",
                    "value": "archive",
                    "quantifier": "none",
                }
            ],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == ["bucket-a"]


def test_ceph_admin_bucket_listing_lifecycle_rule_status_filters_same_rule(monkeypatch: pytest.MonkeyPatch):
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
        {"name": "bucket-c", "owner": "owner-c"},
        {"name": "bucket-d", "owner": "owner-d"},
    ]
    ctx, _ = _build_ctx(endpoint_id=204, payload=payload)

    lifecycle_by_bucket = {
        "bucket-a": [
            {"ID": "cleanup", "Status": "Disabled", "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7}}
        ],
        "bucket-b": [{"ID": "cleanup", "Status": "Disabled"}],
        "bucket-c": [
            {"ID": "cleanup", "Status": "Enabled", "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7}}
        ],
        "bucket-d": [],
    }

    def fake_get_lifecycle(self, name: str, account):
        return BucketLifecycleConfig(rules=lifecycle_by_bucket.get(name, []))

    monkeypatch.setattr(BucketConfigurationService, "get_lifecycle", fake_get_lifecycle)

    status_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {
                    "feature": "lifecycle_rules",
                    "param": "lifecycle_rule_status",
                    "op": "eq",
                    "value": "Disabled",
                }
            ],
        }
    )
    status_response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=status_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in status_response.items] == ["bucket-a", "bucket-b"]

    combined_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {
                    "feature": "lifecycle_rules",
                    "param": "lifecycle_rule_status",
                    "op": "eq",
                    "value": "Disabled",
                },
                {
                    "feature": "lifecycle_rules",
                    "param": "lifecycle_abort_multipart_days",
                    "op": "gte",
                    "value": 7,
                },
            ],
        }
    )
    combined_response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=combined_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in combined_response.items] == ["bucket-a"]


@pytest.mark.parametrize(
    ("op", "value", "expected"),
    [
        ("has", "transition", ["bucket-b", "bucket-c"]),
        ("has_not", "transition", ["bucket-a"]),
    ],
)
def test_ceph_admin_bucket_listing_lifecycle_rule_type_filters(
    monkeypatch: pytest.MonkeyPatch, op: str, value: str, expected: list[str]
):
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
        {"name": "bucket-c", "owner": "owner-c"},
    ]
    ctx, _ = _build_ctx(endpoint_id=206, payload=payload)

    lifecycle_by_bucket = {
        "bucket-a": [{"ID": "exp", "Expiration": {"Days": 30}, "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7}}],
        "bucket-b": [{"ID": "tr", "Transitions": [{"Days": 30, "StorageClass": "GLACIER"}]}],
        "bucket-c": [{"ID": "nctr", "NoncurrentVersionTransitions": [{"NoncurrentDays": 14, "StorageClass": "GLACIER"}], "Transitions": [{"Days": 60, "StorageClass": "GLACIER"}]}],
    }

    def fake_get_lifecycle(self, name: str, account):
        return BucketLifecycleConfig(rules=lifecycle_by_bucket.get(name, []))

    monkeypatch.setattr(BucketConfigurationService, "get_lifecycle", fake_get_lifecycle)

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {
                    "feature": "lifecycle_rules",
                    "param": "lifecycle_rule_type",
                    "op": op,
                    "value": value,
                }
            ],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == expected


def test_ceph_admin_bucket_listing_lifecycle_rule_type_and_abort_days_must_match_same_rule(monkeypatch: pytest.MonkeyPatch):
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
    ]
    ctx, _ = _build_ctx(endpoint_id=207, payload=payload)

    lifecycle_by_bucket = {
        "bucket-a": [
            {"ID": "exp", "Expiration": {"Days": 30}},
            {"ID": "abort", "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7}},
        ],
        "bucket-b": [
            {"ID": "exp-abort", "Expiration": {"Days": 30}, "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7}},
        ],
    }

    def fake_get_lifecycle(self, name: str, account):
        return BucketLifecycleConfig(rules=lifecycle_by_bucket.get(name, []))

    monkeypatch.setattr(BucketConfigurationService, "get_lifecycle", fake_get_lifecycle)

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {"feature": "lifecycle_rules", "param": "lifecycle_rule_type", "op": "has", "value": "expiration"},
                {"feature": "lifecycle_rules", "param": "lifecycle_abort_multipart_days", "op": "gte", "value": 7},
            ],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == ["bucket-b"]


@pytest.mark.parametrize(
    ("op", "value", "expected"),
    [
        ("eq", 3, ["bucket-a"]),
        ("neq", 3, ["bucket-b"]),
        ("gt", 3, ["bucket-b"]),
        ("gte", 10, ["bucket-b"]),
        ("lt", 10, ["bucket-a"]),
        ("lte", 3, ["bucket-a"]),
    ],
)
def test_ceph_admin_bucket_listing_lifecycle_abort_days_operators(
    monkeypatch: pytest.MonkeyPatch, op: str, value: int, expected: list[str]
):
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
    ]
    ctx, _ = _build_ctx(endpoint_id=203, payload=payload)

    def fake_get_lifecycle(self, name: str, account):
        days = 3 if name == "bucket-a" else 10
        return BucketLifecycleConfig(rules=[{"ID": f"rule-{name}", "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": days}}])

    monkeypatch.setattr(BucketConfigurationService, "get_lifecycle", fake_get_lifecycle)

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {
                    "feature": "lifecycle_rules",
                    "param": "lifecycle_abort_multipart_days",
                    "op": op,
                    "value": value,
                }
            ],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == expected


@pytest.mark.parametrize(
    ("param", "bucket_a_rule", "bucket_b_rule", "value", "expected"),
    [
        (
            "lifecycle_expiration_days",
            {"ID": "rule-a", "Expiration": {"Days": 3}},
            {"ID": "rule-b", "Expiration": {"Days": 10}},
            10,
            ["bucket-b"],
        ),
        (
            "lifecycle_noncurrent_expiration_days",
            {"ID": "rule-a", "NoncurrentVersionExpiration": {"NoncurrentDays": 3}},
            {"ID": "rule-b", "NoncurrentVersionExpiration": {"NoncurrentDays": 10}},
            10,
            ["bucket-b"],
        ),
        (
            "lifecycle_transition_days",
            {"ID": "rule-a", "Transitions": [{"Days": 3, "StorageClass": "GLACIER"}]},
            {"ID": "rule-b", "Transitions": [{"Days": 10, "StorageClass": "GLACIER"}]},
            10,
            ["bucket-b"],
        ),
    ],
)
def test_ceph_admin_bucket_listing_lifecycle_other_days_filters(
    monkeypatch: pytest.MonkeyPatch,
    param: str,
    bucket_a_rule: dict,
    bucket_b_rule: dict,
    value: int,
    expected: list[str],
):
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
    ]
    ctx, _ = _build_ctx(endpoint_id=208, payload=payload)

    def fake_get_lifecycle(self, name: str, account):
        rule = bucket_a_rule if name == "bucket-a" else bucket_b_rule
        return BucketLifecycleConfig(rules=[rule])

    monkeypatch.setattr(BucketConfigurationService, "get_lifecycle", fake_get_lifecycle)

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {
                    "feature": "lifecycle_rules",
                    "param": param,
                    "op": "gte",
                    "value": value,
                }
            ],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == expected


@pytest.mark.parametrize(
    ("op", "value", "expected"),
    [
        ("eq", 3, ["bucket-a"]),
        ("neq", 3, ["bucket-b"]),
        ("gt", 3, ["bucket-b"]),
        ("gte", 10, ["bucket-b"]),
        ("lt", 10, ["bucket-a"]),
        ("lte", 3, ["bucket-a"]),
    ],
)
def test_ceph_admin_bucket_listing_lifecycle_transition_days_operators(
    monkeypatch: pytest.MonkeyPatch, op: str, value: int, expected: list[str]
):
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
    ]
    ctx, _ = _build_ctx(endpoint_id=210, payload=payload)

    def fake_get_lifecycle(self, name: str, account):
        days = 3 if name == "bucket-a" else 10
        return BucketLifecycleConfig(rules=[{"ID": f"rule-{name}", "Transitions": [{"Days": days, "StorageClass": "GLACIER"}]}])

    monkeypatch.setattr(BucketConfigurationService, "get_lifecycle", fake_get_lifecycle)

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {
                    "feature": "lifecycle_rules",
                    "param": "lifecycle_transition_days",
                    "op": op,
                    "value": value,
                }
            ],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == expected


def test_ceph_admin_bucket_listing_lifecycle_transition_days_and_rule_name_must_match_same_rule(
    monkeypatch: pytest.MonkeyPatch,
):
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
    ]
    ctx, _ = _build_ctx(endpoint_id=209, payload=payload)

    lifecycle_by_bucket = {
        "bucket-a": [
            {"ID": "archive", "Expiration": {"Days": 30}},
            {"ID": "cold", "Transitions": [{"Days": 30, "StorageClass": "GLACIER"}]},
        ],
        "bucket-b": [
            {"ID": "archive", "Transitions": [{"Days": 30, "StorageClass": "GLACIER"}]},
        ],
    }

    def fake_get_lifecycle(self, name: str, account):
        return BucketLifecycleConfig(rules=lifecycle_by_bucket.get(name, []))

    monkeypatch.setattr(BucketConfigurationService, "get_lifecycle", fake_get_lifecycle)

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {"feature": "lifecycle_rules", "param": "lifecycle_rule_id", "op": "eq", "value": "archive"},
                {"feature": "lifecycle_rules", "param": "lifecycle_transition_days", "op": "eq", "value": 30},
            ],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == ["bucket-b"]


def test_ceph_admin_bucket_listing_feature_param_filters_exclude_unavailable_buckets_even_in_any_mode(
    monkeypatch: pytest.MonkeyPatch,
):
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "target-owner"},
    ]
    ctx, _ = _build_ctx(endpoint_id=204, payload=payload)

    def fake_get_lifecycle(self, name: str, account):
        if name == "bucket-b":
            raise S3OperationError("lifecycle unavailable")
        return BucketLifecycleConfig(rules=[{"ID": "rule-a", "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 5}}])

    monkeypatch.setattr(BucketConfigurationService, "get_lifecycle", fake_get_lifecycle)

    advanced_filter = json.dumps(
        {
            "match": "any",
            "rules": [
                {"field": "owner", "op": "contains", "value": "target-owner"},
                {"feature": "lifecycle_rules", "param": "lifecycle_abort_multipart_days", "op": "gte", "value": 5},
            ],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == ["bucket-a"]


def test_ceph_admin_bucket_listing_feature_param_filters_cover_non_lifecycle_features(monkeypatch: pytest.MonkeyPatch):
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
    ]
    ctx, _ = _build_ctx(endpoint_id=205, payload=payload)

    def fake_get_bucket_properties(self, name: str, account):
        if name == "bucket-a":
            return BucketProperties(
                object_lock=BucketObjectLock(enabled=True, mode="GOVERNANCE", days=30, years=1),
                public_access_block=BucketPublicAccessBlock(
                    block_public_acls=True,
                    ignore_public_acls=True,
                    block_public_policy=True,
                    restrict_public_buckets=True,
                ),
                lifecycle_rules=[],
                cors_rules=[{"AllowedMethods": ["GET", "HEAD"], "AllowedOrigins": ["https://example.test"]}],
            )
        return BucketProperties(
            object_lock=BucketObjectLock(enabled=False, mode="COMPLIANCE", days=5, years=3),
            public_access_block=BucketPublicAccessBlock(
                block_public_acls=False,
                ignore_public_acls=False,
                block_public_policy=False,
                restrict_public_buckets=False,
            ),
            lifecycle_rules=[],
            cors_rules=[{"AllowedMethods": ["PUT"], "AllowedOrigins": ["https://other.test"]}],
        )

    def fake_get_bucket_logging(self, name: str, account):
        if name == "bucket-a":
            return BucketLoggingConfiguration(enabled=True, target_bucket="audit-bucket", target_prefix="logs/")
        return BucketLoggingConfiguration(enabled=False, target_bucket=None, target_prefix=None)

    def fake_get_bucket_website(self, name: str, account):
        if name == "bucket-a":
            return BucketWebsiteConfiguration(
                index_document="index.html",
                error_document="error.html",
                redirect_all_requests_to=BucketWebsiteRedirectAllRequestsTo(host_name="www.example.test"),
                routing_rules=[{"Condition": {"KeyPrefixEquals": "docs/"}}],
            )
        return BucketWebsiteConfiguration(
            index_document=None,
            error_document=None,
            redirect_all_requests_to=None,
            routing_rules=[],
        )

    def fake_get_policy(self, name: str, account):
        if name == "bucket-a":
            return {
                "Statement": [
                    {"Effect": "Allow", "Action": "s3:GetObject", "Resource": "*"},
                    {"Effect": "Deny", "Action": "s3:DeleteObject", "Resource": "*", "Condition": {"Bool": {"aws:SecureTransport": "false"}}},
                ]
            }
        return {"Statement": [{"Effect": "Allow", "Action": "s3:GetObject", "Resource": "*"}]}

    def fake_get_bucket_encryption(self, name: str, account):
        if name == "bucket-a":
            return BucketEncryptionConfiguration(
                rules=[
                    {
                        "ApplyServerSideEncryptionByDefault": {
                            "SSEAlgorithm": "aws:kms",
                            "KMSMasterKeyID": "arn:aws:kms:region:111:key/audit-key",
                        }
                    }
                ]
            )
        return BucketEncryptionConfiguration(rules=[{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}])

    monkeypatch.setattr(BucketConfigurationService, "get_bucket_properties", fake_get_bucket_properties)
    monkeypatch.setattr(BucketConfigurationService, "get_bucket_logging", fake_get_bucket_logging)
    monkeypatch.setattr(BucketConfigurationService, "get_bucket_website", fake_get_bucket_website)
    monkeypatch.setattr(BucketConfigurationService, "get_policy", fake_get_policy)
    monkeypatch.setattr(BucketConfigurationService, "get_bucket_encryption", fake_get_bucket_encryption)

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {"feature": "object_lock", "param": "object_lock_mode", "op": "eq", "value": "GOVERNANCE"},
                {"feature": "object_lock", "param": "object_lock_retention_days", "op": "gte", "value": 30},
                {"feature": "object_lock", "param": "object_lock_retention_years", "op": "eq", "value": 1},
                {"feature": "block_public_access", "param": "bpa_block_public_acls", "op": "eq", "value": True},
                {"feature": "cors", "param": "cors_allowed_method", "op": "has", "value": "GET"},
                {"feature": "cors", "param": "cors_allowed_origin", "op": "has", "value": "https://example.test"},
                {"feature": "access_logging", "param": "logging_enabled", "op": "eq", "value": True},
                {"feature": "access_logging", "param": "logging_target_bucket", "op": "eq", "value": "audit-bucket"},
                {"feature": "access_logging", "param": "logging_target_prefix", "op": "contains", "value": "logs/"},
                {"feature": "static_website", "param": "website_index_present", "op": "eq", "value": True},
                {"feature": "static_website", "param": "website_index_document", "op": "eq", "value": "index.html"},
                {"feature": "static_website", "param": "website_error_document", "op": "eq", "value": "error.html"},
                {"feature": "static_website", "param": "website_redirect_host_present", "op": "eq", "value": True},
                {"feature": "static_website", "param": "website_redirect_host", "op": "contains", "value": "example.test"},
                {"feature": "static_website", "param": "website_routing_rule_count", "op": "gte", "value": 1},
                {"feature": "bucket_policy", "param": "policy_statement_count", "op": "gte", "value": 2},
                {"feature": "bucket_policy", "param": "policy_has_conditions", "op": "eq", "value": True},
                {"feature": "server_side_encryption", "param": "sse_algorithm", "op": "eq", "value": "aws:kms"},
                {"feature": "server_side_encryption", "param": "sse_kms_key_id", "op": "contains", "value": "audit-key"},
            ],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == ["bucket-a"]


def test_ceph_admin_bucket_listing_cors_combined_filters_match_same_rule(monkeypatch: pytest.MonkeyPatch):
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
    ]
    ctx, _ = _build_ctx(endpoint_id=206, payload=payload)

    def fake_get_bucket_properties(self, name: str, account):
        cors_rules = (
            [
                {"AllowedMethods": ["GET"], "AllowedOrigins": ["https://wrong.test"]},
                {"AllowedMethods": ["PUT"], "AllowedOrigins": ["https://example.test"]},
            ]
            if name == "bucket-a"
            else [{"AllowedMethods": ["GET", "HEAD"], "AllowedOrigins": ["https://example.test"]}]
        )
        return BucketProperties(lifecycle_rules=[], cors_rules=cors_rules)

    monkeypatch.setattr(BucketConfigurationService, "get_bucket_properties", fake_get_bucket_properties)

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {"feature": "cors", "param": "cors_allowed_method", "op": "has", "value": "GET"},
                {"feature": "cors", "param": "cors_allowed_origin", "op": "has", "value": "https://example.test"},
            ],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == ["bucket-b"]


def test_ceph_admin_bucket_listing_sse_combined_filters_match_same_rule(monkeypatch: pytest.MonkeyPatch):
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
    ]
    ctx, _ = _build_ctx(endpoint_id=207, payload=payload)

    def fake_get_bucket_encryption(self, name: str, account):
        rules = (
            [
                {"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "aws:kms", "KMSMasterKeyID": "other-key"}},
                {"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}},
            ]
            if name == "bucket-a"
            else [
                {
                    "ApplyServerSideEncryptionByDefault": {
                        "SSEAlgorithm": "aws:kms",
                        "KMSMasterKeyID": "target-key",
                    }
                }
            ]
        )
        return BucketEncryptionConfiguration(rules=rules)

    monkeypatch.setattr(BucketConfigurationService, "get_bucket_encryption", fake_get_bucket_encryption)

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {"feature": "server_side_encryption", "param": "sse_algorithm", "op": "eq", "value": "aws:kms"},
                {"feature": "server_side_encryption", "param": "sse_kms_key_id", "op": "contains", "value": "target-key"},
            ],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == ["bucket-b"]


def test_ceph_admin_bucket_listing_sse_filter_supports_quantifier_none(monkeypatch: pytest.MonkeyPatch):
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
    ]
    ctx, _ = _build_ctx(endpoint_id=210, payload=payload)

    def fake_get_bucket_encryption(self, name: str, account):  # noqa: ARG001
        algorithm = "aws:kms" if name == "bucket-a" else "AES256"
        return BucketEncryptionConfiguration(
            rules=[{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": algorithm}}]
        )

    monkeypatch.setattr(BucketConfigurationService, "get_bucket_encryption", fake_get_bucket_encryption)

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {
                    "feature": "server_side_encryption",
                    "param": "sse_algorithm",
                    "op": "eq",
                    "value": "aws:kms",
                    "quantifier": "none",
                }
            ],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == ["bucket-b"]


def test_ceph_admin_bucket_listing_includes_audit_feature_column_details(monkeypatch: pytest.MonkeyPatch):
    payload = [{"name": "bucket-a", "owner": "owner-a"}]
    ctx, _ = _build_ctx(endpoint_id=208, payload=payload)

    def fake_get_bucket_properties(self, name: str, account):  # noqa: ARG001
        return BucketProperties(
            object_lock=BucketObjectLock(enabled=True, mode="GOVERNANCE", days=30, years=1),
            public_access_block=BucketPublicAccessBlock(
                block_public_acls=True,
                ignore_public_acls=False,
                block_public_policy=True,
                restrict_public_buckets=False,
            ),
            lifecycle_rules=[],
            cors_rules=[
                {"AllowedMethods": ["GET", "HEAD"], "AllowedOrigins": ["https://example.test"]},
                {"AllowedMethods": ["PUT"], "AllowedOrigins": ["https://upload.test"]},
            ],
        )

    def fake_get_bucket_logging(self, name: str, account):  # noqa: ARG001
        return BucketLoggingConfiguration(enabled=True, target_bucket="audit-bucket", target_prefix="logs/")

    def fake_get_bucket_website(self, name: str, account):  # noqa: ARG001
        return BucketWebsiteConfiguration(
            index_document="index.html",
            error_document="error.html",
            redirect_all_requests_to=BucketWebsiteRedirectAllRequestsTo(host_name="www.example.test"),
            routing_rules=[{"Condition": {"KeyPrefixEquals": "docs/"}}],
        )

    def fake_get_policy(self, name: str, account):  # noqa: ARG001
        return {"Statement": [{"Effect": "Allow"}, {"Effect": "Deny", "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]}

    def fake_get_bucket_encryption(self, name: str, account):  # noqa: ARG001
        return BucketEncryptionConfiguration(
            rules=[
                {
                    "ApplyServerSideEncryptionByDefault": {
                        "SSEAlgorithm": "aws:kms",
                        "KMSMasterKeyID": "arn:aws:kms:region:111:key/audit-key",
                    }
                },
                {"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}},
            ]
        )

    monkeypatch.setattr(BucketConfigurationService, "get_bucket_properties", fake_get_bucket_properties)
    monkeypatch.setattr(BucketConfigurationService, "get_bucket_logging", fake_get_bucket_logging)
    monkeypatch.setattr(BucketConfigurationService, "get_bucket_website", fake_get_bucket_website)
    monkeypatch.setattr(BucketConfigurationService, "get_policy", fake_get_policy)
    monkeypatch.setattr(BucketConfigurationService, "get_bucket_encryption", fake_get_bucket_encryption)

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=[
            "object_lock_mode",
            "object_lock_retention_days",
            "object_lock_retention_years",
            "bpa_block_public_acls",
            "bpa_ignore_public_acls",
            "bpa_block_public_policy",
            "bpa_restrict_public_buckets",
            "cors_allowed_methods",
            "cors_allowed_origins",
            "logging_target_bucket",
            "logging_target_prefix",
            "website_index_document",
            "website_error_document",
            "website_redirect_host",
            "website_routing_rule_count",
            "policy_statement_count",
            "policy_has_conditions",
            "sse_algorithms",
            "sse_kms_key_ids",
        ],
        with_stats=False,
        ctx=ctx,
    )

    assert response.items[0].column_details == {
        "object_lock_mode": "GOVERNANCE",
        "object_lock_retention_days": 30,
        "object_lock_retention_years": 1,
        "bpa_block_public_acls": True,
        "bpa_ignore_public_acls": False,
        "bpa_block_public_policy": True,
        "bpa_restrict_public_buckets": False,
        "cors_allowed_methods": ["GET", "HEAD", "PUT"],
        "cors_allowed_origins": ["https://example.test", "https://upload.test"],
        "logging_target_bucket": "audit-bucket",
        "logging_target_prefix": "logs/",
        "website_index_document": "index.html",
        "website_error_document": "error.html",
        "website_redirect_host": "www.example.test",
        "website_routing_rule_count": 1,
        "policy_statement_count": 2,
        "policy_has_conditions": True,
        "sse_algorithms": ["AES256", "aws:kms"],
        "sse_kms_key_ids": ["arn:aws:kms:region:111:key/audit-key"],
    }


def test_ceph_admin_bucket_listing_advanced_progress_is_monotonic():
    payload = [
        {"name": "bucket-a", "owner": "owner-a"},
        {"name": "bucket-b", "owner": "owner-b"},
        {"name": "bucket-c", "owner": "owner-c"},
    ]
    ctx, _ = _build_ctx(endpoint_id=301, payload=payload)
    snapshots: list[ListingProgressSnapshot] = []
    advanced_filter = json.dumps({"match": "all", "rules": [{"field": "owner", "op": "contains", "value": "owner"}]})

    response = buckets_router._compute_bucket_listing(
        query=_bucket_listing_request(
            advanced_filter=advanced_filter,
            with_stats=False,
        ),
        ctx=ctx,
        progress_callback=snapshots.append,
        cancel_check=None,
    )

    percents = [snapshot.percent for snapshot in snapshots]
    assert response.total == 3
    assert percents
    assert percents == sorted(percents)
    assert all(0 <= percent <= 100 for percent in percents)
    assert percents[-1] == 100


def test_ceph_admin_bucket_listing_scan_reports_item_progress():
    payload = [{"name": f"bucket-{idx:03d}", "owner": "owner-a"} for idx in range(101)]
    ctx, _ = _build_ctx(endpoint_id=3011, payload=payload)
    snapshots: list[ListingProgressSnapshot] = []
    advanced_filter = json.dumps({"match": "all", "rules": [{"field": "owner", "op": "contains", "value": "owner"}]})

    response = buckets_router._compute_bucket_listing(
        query=_bucket_listing_request(
            advanced_filter=advanced_filter,
            with_stats=False,
        ),
        ctx=ctx,
        progress_callback=snapshots.append,
        cancel_check=None,
    )

    scan_snapshots = [snapshot for snapshot in snapshots if snapshot.stage == "scan_entries"]
    assert response.total == 101
    assert any(snapshot.processed == 100 and snapshot.total == 101 for snapshot in scan_snapshots)
    assert scan_snapshots[-1].processed == 101
    assert scan_snapshots[-1].total == 101


def test_ceph_admin_bucket_stream_accepts_the_same_request_as_direct_listing(monkeypatch: pytest.MonkeyPatch):
    # The stream no longer imposes a filter format specific to streaming: it
    # carries the same listing body as the direct reads.
    ctx, _ = _build_ctx(endpoint_id=305, payload=[])
    seen: list[BucketListingRequest] = []

    def fake_compute(
        *,
        query: BucketListingRequest,
        db=None,
        ctx,
        progress_callback=None,
        cancel_check=None,
    ):
        seen.append(query)
        return PaginatedCephAdminBucketsResponse(
            items=[],
            total=0,
            page=query.page,
            page_size=query.page_size,
            has_next=False,
            stats_available=True,
            stats_warning=None,
        )

    monkeypatch.setattr(buckets_router, "_compute_bucket_listing", fake_compute)

    async def _run() -> str:
        request = SimpleNamespace(is_disconnected=lambda: asyncio.sleep(0, result=False))
        response = await _stream_buckets(
            request=request,
            page=2,
            page_size=50,
            filter="archive",
            advanced_filter=None,
            sort_by="name",
            sort_dir="asc",
            include=[],
            with_stats=False,
            ctx=ctx,
        )
        chunks: list[str] = []
        async for chunk in response.body_iterator:
            chunks.append(chunk.decode() if isinstance(chunk, bytes) else chunk)
        return "".join(chunks)

    body = asyncio.run(_run())
    assert "event: result" in body
    assert len(seen) == 1
    assert seen[0].page == 2
    assert seen[0].page_size == 50
    assert seen[0].filter == "archive"
    assert seen[0].advanced_filter is None


def test_ceph_admin_bucket_stream_emits_progress_result_and_done(monkeypatch: pytest.MonkeyPatch):
    payload = [{"name": "bucket-a", "owner": "owner-a"}]
    ctx, _ = _build_ctx(endpoint_id=302, payload=payload)
    emitted_calls = {"compute": 0}

    def fake_compute(
        *,
        query: BucketListingRequest,
        db=None,
        ctx,
        progress_callback=None,
        cancel_check=None,
    ):
        emitted_calls["compute"] += 1
        if progress_callback:
            progress_callback(
                ListingProgressSnapshot(
                    percent=10,
                    stage="prepare",
                    processed=0,
                    total=1,
                    message="Preparing",
                )
            )
            progress_callback(
                ListingProgressSnapshot(
                    percent=65,
                    stage="expensive_filters",
                    processed=1,
                    total=1,
                    message="Filtering",
                )
            )
        return PaginatedCephAdminBucketsResponse(
            items=[BucketListingSummary(name="bucket-a", tenant=None, owner="owner-a")],
            total=1,
            page=query.page,
            page_size=query.page_size,
            has_next=False,
            stats_available=True,
            stats_warning=None,
        )

    monkeypatch.setattr(buckets_router, "_compute_bucket_listing", fake_compute)

    async def _run() -> str:
        request = SimpleNamespace(is_disconnected=lambda: asyncio.sleep(0, result=False))
        response = await _stream_buckets(
            request=request,
            page=1,
            page_size=25,
            filter=None,
            advanced_filter=json.dumps({"match": "all", "rules": [{"field": "name", "op": "contains", "value": "bucket"}]}),
            sort_by="name",
            sort_dir="asc",
            include=[],
            with_stats=False,
            ctx=ctx,
        )
        chunks: list[str] = []
        async for chunk in response.body_iterator:
            chunks.append(chunk.decode() if isinstance(chunk, bytes) else chunk)
        return "".join(chunks)

    body = asyncio.run(_run())
    assert emitted_calls["compute"] == 1
    assert body.count("event: progress") >= 1
    assert "event: result" in body
    assert "event: done" in body
    assert "\"percent\":10" in body
    assert "\"percent\":65" in body


def test_ceph_admin_bucket_stream_hides_unexpected_error_details(monkeypatch: pytest.MonkeyPatch):
    ctx, _ = _build_ctx(endpoint_id=304, payload=[])

    def fake_compute(**kwargs):  # noqa: ARG001
        raise RuntimeError("secret backend failure token=leaked")

    monkeypatch.setattr(buckets_router, "_compute_bucket_listing", fake_compute)

    async def _run() -> str:
        request = SimpleNamespace(is_disconnected=lambda: asyncio.sleep(0, result=False))
        response = await _stream_buckets(
            request=request,
            page=1,
            page_size=25,
            filter=None,
            advanced_filter=json.dumps({"match": "all", "rules": [{"field": "name", "op": "contains", "value": "bucket"}]}),
            sort_by="name",
            sort_dir="asc",
            include=[],
            with_stats=False,
            ctx=ctx,
        )
        chunks: list[str] = []
        async for chunk in response.body_iterator:
            chunks.append(chunk.decode() if isinstance(chunk, bytes) else chunk)
        return "".join(chunks)

    body = asyncio.run(_run())
    assert "event: error" in body
    assert "Bucket streaming search failed" in body
    assert "token=leaked" not in body


def test_ceph_admin_bucket_stream_cancels_work_when_client_disconnects(monkeypatch: pytest.MonkeyPatch):
    payload = [{"name": "bucket-a", "owner": "owner-a"}]
    ctx, _ = _build_ctx(endpoint_id=303, payload=payload)
    cancelled = {"value": False}
    cleanup_finished = threading.Event()

    def fake_compute(
        *,
        query: BucketListingRequest,  # noqa: ARG001
        db=None,
        ctx,
        progress_callback=None,
        cancel_check=None,
    ):
        if progress_callback:
            progress_callback(
                ListingProgressSnapshot(
                    percent=5,
                    stage="prepare",
                    processed=0,
                    total=1,
                    message="Preparing",
                )
            )
        try:
            while True:
                if cancel_check:
                    cancel_check()
                time.sleep(0.01)
        except ListingCancelled:
            cancelled["value"] = True
            time.sleep(0.15)
            cleanup_finished.set()
            raise

    monkeypatch.setattr(buckets_router, "_compute_bucket_listing", fake_compute)

    async def _run() -> None:
        state = {"calls": 0}

        async def is_disconnected() -> bool:
            state["calls"] += 1
            return state["calls"] >= 2

        request = SimpleNamespace(is_disconnected=is_disconnected)
        response = await _stream_buckets(
            request=request,
            page=1,
            page_size=25,
            filter=None,
            advanced_filter=json.dumps({"match": "all", "rules": [{"field": "name", "op": "contains", "value": "bucket"}]}),
            sort_by="name",
            sort_dir="asc",
            include=[],
            with_stats=False,
            ctx=ctx,
        )
        async for _ in response.body_iterator:
            pass

    asyncio.run(_run())
    assert cancelled["value"] is True
    assert cleanup_finished.is_set()


def test_ceph_admin_owner_quota_columns_use_cached_account_listing_across_pages():
    owner_id = "RGW00000000000000001"
    payload = [
        {"name": "bucket-a", "owner": owner_id},
        {"name": "bucket-b", "owner": owner_id},
    ]
    ctx, rgw_admin = _build_ctx(
        endpoint_id=401,
        payload=payload,
        account_listing=[
            {
                "account_id": owner_id,
                "name": "Account One",
                "account_quota": {"enabled": True, "max_size": 1, "max_objects": 1},
                "account": {
                    "account_id": owner_id,
                    "name": "Account One",
                    "account_quota": {
                        "enabled": True,
                        "max_size": 4096,
                        "max_objects": 42,
                    },
                },
            }
        ],
    )

    first = _list_buckets(
        page=1,
        page_size=1,
        filter=None,
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=["owner_quota"],
        with_stats=False,
        ctx=ctx,
    )
    second = _list_buckets(
        page=2,
        page_size=1,
        filter=None,
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=["owner_quota"],
        with_stats=False,
        ctx=ctx,
    )

    assert first.items[0].owner_quota_max_size_bytes == 4096
    assert first.items[0].owner_quota_max_objects == 42
    assert second.items[0].owner_quota_max_size_bytes == 4096
    assert second.items[0].owner_quota_max_objects == 42
    assert rgw_admin.get_bucket_info_calls == 0
    assert rgw_admin.list_accounts_calls == 1
    assert rgw_admin.get_account_calls == 0


def test_ceph_admin_owner_quota_filter_for_user_owner_is_deduplicated_and_cached():
    payload = [
        {"name": "bucket-a", "owner": "user-a", "tenant": "tenant-a"},
        {"name": "bucket-b", "owner": "user-a", "tenant": "tenant-a"},
    ]
    ctx, rgw_admin = _build_ctx(
        endpoint_id=402,
        payload=payload,
        user_details={
            ("tenant-a", "user-a"): {
                "uid": "user-a",
                "tenant": "tenant-a",
                "display_name": "User A",
                "user_quota": {"enabled": True, "max_size": 1, "max_objects": 1},
                "user": {
                    "uid": "tenant-a$user-a",
                    "user_quota": {
                        "enabled": True,
                        "max_size": 8192,
                        "max_objects": 64,
                    },
                },
            }
        },
    )
    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {"field": "owner_quota_max_size_bytes", "op": "gte", "value": 4096},
            ],
        }
    )

    first = _list_buckets(
        page=1,
        page_size=1,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )
    second = _list_buckets(
        page=2,
        page_size=1,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in first.items] == ["bucket-a"]
    assert [item.name for item in second.items] == ["bucket-b"]
    assert rgw_admin.get_user_calls == 1


def test_ceph_admin_bucket_listing_filters_by_owner_suspended_status():
    payload = [
        {"name": "bucket-active", "owner": "user-active"},
        {"name": "bucket-suspended", "owner": "user-suspended"},
    ]
    ctx, rgw_admin = _build_ctx(
        endpoint_id=405,
        payload=payload,
        user_details={
            (None, "user-active"): {"uid": "user-active", "display_name": "Active User", "suspended": False},
            (None, "user-suspended"): {
                "uid": "user-suspended",
                "display_name": "Suspended User",
                "suspended": True,
            },
        },
    )
    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {"field": "owner_suspended", "op": "eq", "value": True},
            ],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=["owner_suspended"],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == ["bucket-suspended"]
    assert response.items[0].owner_suspended is True
    assert rgw_admin.get_user_calls == 2


def test_ceph_admin_bucket_listing_owner_suspended_column_treats_missing_flag_as_active():
    payload = [
        {"name": "bucket-active", "owner": "user-active"},
        {"name": "bucket-suspended", "owner": "user-suspended"},
    ]
    ctx, _ = _build_ctx(
        endpoint_id=406,
        payload=payload,
        user_details={
            (None, "user-active"): {"uid": "user-active", "display_name": "Active User"},
            (None, "user-suspended"): {
                "uid": "user-suspended",
                "display_name": "Suspended User",
                "suspended": "suspended",
            },
        },
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=None,
        sort_by="name",
        sort_dir="asc",
        include=["owner_suspended"],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.owner_suspended for item in response.items] == [False, True]


def test_ceph_admin_owner_quota_usage_percent_filter_uses_global_owner_usage(monkeypatch):
    owner_id = "RGW00000000000000009"
    payload = [
        {"name": "bucket-a", "owner": owner_id, "usage": {"rgw.main": {"size_actual": 30, "num_objects": 3}}},
        {"name": "bucket-b", "owner": owner_id, "usage": {"rgw.main": {"size_actual": 60, "num_objects": 6}}},
    ]
    ctx, rgw_admin = _build_ctx(
        endpoint_id=403,
        payload=payload,
        account_listing=[
            {
                "account_id": owner_id,
                "name": "Account Nine",
                "account_quota": {"enabled": True, "max_size": 100, "max_objects": 10},
            }
        ],
    )
    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {"field": "name", "op": "eq", "value": "bucket-a"},
                {"field": "owner_quota_usage_size_percent", "op": "gte", "value": 80},
            ],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=True,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == ["bucket-a"]
    assert rgw_admin.get_all_buckets_calls == 1
    assert rgw_admin.list_accounts_calls == 1


def test_ceph_admin_bucket_quota_usage_percent_filter_matches_bucket_usage_and_ignores_missing_quota(monkeypatch):
    payload = [
        {
            "name": "bucket-a",
            "owner": "RGW01",
            "usage": {"rgw.main": {"size_actual": 60, "num_objects": 6}},
            "bucket_quota": {"enabled": True, "max_size": 100, "max_objects": 10},
        },
        {
            "name": "bucket-b",
            "owner": "RGW01",
            "usage": {"rgw.main": {"size_actual": 10, "num_objects": 1}},
        },
    ]
    ctx, rgw_admin = _build_ctx(endpoint_id=404, payload=payload)
    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [{"field": "quota_usage_size_percent", "op": "gte", "value": 50}],
        }
    )

    response = _list_buckets(
        page=1,
        page_size=25,
        filter=None,
        advanced_filter=advanced_filter,
        sort_by="name",
        sort_dir="asc",
        include=[],
        with_stats=False,
        ctx=ctx,
    )

    assert [item.name for item in response.items] == ["bucket-a"]
    assert rgw_admin.get_all_buckets_calls == 1

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations
from app.utils.storage_endpoint_features import parse_features_config

import json
from types import SimpleNamespace
import threading
import time

import pytest
from fastapi import HTTPException

from app.db import S3Account, S3Connection, User
from app.core.domain_enums import UserRole
from app.models.bucket import Bucket, BucketEncryptionConfiguration, BucketFeatureStatus, BucketLifecycleConfig, BucketNotificationConfiguration
from app.models.bucket_filter import BucketFilterQuery
from app.models.bucket_listing import BucketListingRequest, BucketListingSummary
from app.models.execution_context import ExecutionContextCapabilities
from app.models.storage_ops import (
    PaginatedStorageOpsBucketsResponse,
    StorageOpsBucketSummary,
    StorageOpsListingCoverage,
)
from app.routers import dependencies
from app.routers.storage_ops import buckets as storage_ops_router
from app.services import storage_ops_bucket_listing_service as storage_ops_listing_service
from app.services import storage_ops_context_bucket_listing as storage_ops_context_listing
from app.services import storage_ops_context_resolution
from app.services import storage_ops_bucket_filtering as storage_ops_filtering
from app.services import storage_ops_context_service
from app.services.bucket_listing_enrichment import _BucketEnricher
from app.services import app_settings_service, effective_access_service
from app.services.connection_identity_service import ConnectionIdentityResolution
from app.services.listing_progress import ListingCancelled, ListingProgressSnapshot
from app.services.s3_client import S3OperationError
from app.services.s3_execution_context import S3ExecutionContext
from app.services.storage_ops_bucket_listing_request import prepare_storage_ops_bucket_listing_request
from app.main import app
from tests.execution_context_factory import make_execution_context
from tests.s3_connection_factory import custom_endpoint_fields


def test_storage_ops_bucket_list_response_requires_complete_canonical_payload():
    assert set(PaginatedStorageOpsBucketsResponse.model_json_schema()["required"]) == {
        "items",
        "total",
        "page",
        "page_size",
        "has_next",
        "stats_available",
        "stats_warning",
        "coverage",
    }


def test_feature_enrichment_preserves_storage_ops_context_fields():
    bucket = StorageOpsBucketSummary(
        name="example-bucket",
        context_id="1",
        context_name="example-account",
        context_kind="account",
        endpoint_id=7,
        endpoint_name="example-endpoint",
        bucket_name="example-bucket",
        bucket_identity='[1,"","example-bucket"]',
    )

    enriched = _BucketEnricher._project_bucket(
        bucket,
        None,
        {"versioning": BucketFeatureStatus(state="Enabled", tone="active")},
        {},
    )

    assert isinstance(enriched, StorageOpsBucketSummary)
    assert enriched.context_id == "1"
    assert enriched.endpoint_name == "example-endpoint"
    assert enriched.bucket_identity == bucket.bucket_identity
    assert enriched.features["versioning"].state == "Enabled"


class _CompositeConfigurationStub:
    @property
    def configuration(self):  # noqa: ANN201
        return self


def _admin_user() -> User:
    return User(
        id=101,
        email="ops-admin@example.com",
        full_name="Ops Admin",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_ADMIN.value,
        can_access_storage_ops=True,
    )


def _source_context(context_id: str, **overrides) -> S3ExecutionContext:
    overrides.setdefault("rgw_tenant", "")
    if context_id.startswith("conn-"):
        identity = {"context_kind": "connection", "s3_connection_id": int(context_id.removeprefix("conn-"))}
    elif context_id.startswith("s3u-"):
        identity = {"context_kind": "s3_user", "s3_user_id": int(context_id.removeprefix("s3u-"))}
    else:
        identity = {"context_kind": "account", "id": int(context_id)}
    return S3ExecutionContext(
        context_id=context_id,
        name=context_id,
        access_key="test-access-key",
        secret_key="test-secret-key",
        **identity,
        **overrides,
    )


def _storage_endpoint(endpoint_id: int, **overrides) -> SimpleNamespace:
    values = {
        "id": endpoint_id,
        "endpoint_url": "https://s3.example.test",
        "region": None,
        "force_path_style": False,
        "verify_tls": True,
        "provider": "ceph",
        'features': parse_features_config(""),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _patch_effective_storage_ops_access(monkeypatch):
    class FakeEffectiveAccessService:
        def __init__(self, db):
            self.db = db

        def resolve_user(self, user):
            return SimpleNamespace(can_access_storage_ops=bool(user.can_access_storage_ops))

    monkeypatch.setattr(effective_access_service, "EffectiveAccessService", FakeEffectiveAccessService)


def test_get_current_storage_ops_admin_rejects_standard_user_without_storage_ops_right(monkeypatch):
    _patch_effective_storage_ops_access(monkeypatch)
    user = User(
        id=7,
        email="user@example.com",
        full_name="User",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_USER.value,
        can_access_storage_ops=False,
    )
    with pytest.raises(HTTPException) as exc:
        dependencies.get_current_storage_ops_admin(user=user)
    assert exc.value.status_code == 403


def test_get_current_storage_ops_admin_rejects_admin_without_storage_ops_right(monkeypatch):
    _patch_effective_storage_ops_access(monkeypatch)
    user = User(
        id=8,
        email="admin-no-storage-ops@example.com",
        full_name="Admin",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_ADMIN.value,
        can_access_storage_ops=False,
    )
    with pytest.raises(HTTPException) as exc:
        dependencies.get_current_storage_ops_admin(user=user)
    assert exc.value.status_code == 403


def test_get_current_storage_ops_admin_accepts_admin_with_storage_ops_right(monkeypatch):
    _patch_effective_storage_ops_access(monkeypatch)
    user = _admin_user()
    assert dependencies.get_current_storage_ops_admin(user=user).id == user.id


def test_get_current_storage_ops_admin_accepts_standard_user_with_storage_ops_right(monkeypatch):
    _patch_effective_storage_ops_access(monkeypatch)
    user = User(
        id=9,
        email="ops-user@example.com",
        full_name="Ops User",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_USER.value,
        can_access_storage_ops=True,
    )
    assert dependencies.get_current_storage_ops_admin(user=user).id == user.id


def test_require_storage_ops_enabled_blocks_when_feature_is_disabled(db_session, monkeypatch):
    settings = app_settings_service.load_default_app_settings()
    settings.general.storage_ops_enabled = False
    monkeypatch.setattr(app_settings_service, "load_app_settings_for_db", lambda _db: settings)
    with pytest.raises(HTTPException) as exc:
        dependencies.require_storage_ops_enabled(db=db_session)
    assert exc.value.status_code == 403


def test_storage_ops_summary_rejects_without_storage_ops_right(client):
    def deny_storage_ops():
        raise HTTPException(status_code=403, detail="Not authorized")

    app.dependency_overrides[dependencies.require_storage_ops_enabled] = lambda: None
    app.dependency_overrides[dependencies.get_current_storage_ops_admin] = deny_storage_ops
    try:
        response = client.get("/api/storage-ops/summary")
        assert response.status_code == 403
    finally:
        app.dependency_overrides.pop(dependencies.require_storage_ops_enabled, None)
        app.dependency_overrides.pop(dependencies.get_current_storage_ops_admin, None)


def test_storage_ops_summary_counts_authorized_accounts_connections_and_endpoints(db_session, client, monkeypatch):
    db_session.add(_admin_user())
    db_session.flush()
    db_session.add_all(
        [
            S3Connection(
                id=2,
                created_by_user_id=101,
                name="Shared connection",
                **custom_endpoint_fields("https://shared-connection.example.test"),
                is_shared=True,
                access_manager=True,
                access_key_id="ak-shared",
                secret_access_key="sk-shared",
            ),
            S3Connection(
                id=3,
                created_by_user_id=101,
                name="Private connection",
                **custom_endpoint_fields("https://private-connection.example.test"),
                is_shared=False,
                access_manager=True,
                access_key_id="ak-private",
                secret_access_key="sk-private",
            ),
        ]
    )
    db_session.commit()

    def fake_list_storage_ops_contexts(user, db):  # noqa: ARG001
        return [
            make_execution_context(
                kind="account",
                id="1",
                display_name="Account A",
                endpoint_id=10,
                endpoint_name="Endpoint One",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=True),
            ),
            make_execution_context(
                kind="account",
                id="1",
                display_name="Account A duplicate",
                endpoint_id=10,
                endpoint_name="Endpoint One",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=True),
            ),
            make_execution_context(
                kind="connection",
                id="conn-2",
                display_name="Shared connection",
                endpoint_id=10,
                endpoint_name="Endpoint One",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=False),
            ),
            make_execution_context(
                kind="connection",
                id="conn-3",
                display_name="Private connection",
                endpoint_id=11,
                endpoint_name="Endpoint Two",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=False),
            ),
            make_execution_context(
                kind="s3_user",
                id="s3u-9",
                display_name="S3 user",
                endpoint_id=12,
                endpoint_name="Endpoint Three",
                capabilities=ExecutionContextCapabilities(can_manage_iam=False, sts_capable=False, admin_api_capable=False),
            ),
        ]

    monkeypatch.setattr(storage_ops_context_service, "list_storage_ops_contexts", fake_list_storage_ops_contexts)
    app.dependency_overrides[dependencies.require_storage_ops_enabled] = lambda: None
    app.dependency_overrides[dependencies.get_current_storage_ops_admin] = _admin_user
    try:
        response = client.get("/api/storage-ops/summary")
        assert response.status_code == 200
        assert response.json() == {
            "total_contexts": 4,
            "total_accounts": 1,
            "total_s3_users": 1,
            "total_connections": 2,
            "total_shared_connections": 1,
            "total_private_connections": 1,
            "total_endpoints": 3,
        }
    finally:
        app.dependency_overrides.pop(dependencies.require_storage_ops_enabled, None)
        app.dependency_overrides.pop(dependencies.get_current_storage_ops_admin, None)


def test_storage_ops_listing_aggregates_contexts_and_exposes_context_fields(client, monkeypatch):
    def fake_list_storage_ops_contexts(user, db):  # noqa: ARG001
        return [
            make_execution_context(
                kind="account",
                id="1",
                display_name="Account A",
                endpoint_id=10,
                endpoint_name="Endpoint One",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=True),
            ),
            make_execution_context(
                kind="connection",
                id="conn-2",
                display_name="Connection B",
                endpoint_id=11,
                endpoint_name="Endpoint Two",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=False),
            ),
            make_execution_context(
                kind="s3_user",
                id="s3u-9",
                display_name="S3 User C",
                endpoint_id=12,
                endpoint_name="Endpoint Three",
                capabilities=ExecutionContextCapabilities(can_manage_iam=False, sts_capable=False, admin_api_capable=False),
            ),
        ]

    def fake_get_s3_execution_context(*, request, context_ref, actor, db):  # noqa: ARG001
        return _source_context(context_ref)

    class FakeBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            if account.context_id == "1":
                return [
                    Bucket(name="alpha", used_bytes=10),
                    Bucket(name="shared", used_bytes=20),
                ]
            if account.context_id == "conn-2":
                return [
                    Bucket(name="beta", used_bytes=30),
                    Bucket(name="shared", used_bytes=40),
                ]
            if account.context_id == "s3u-9":
                return [Bucket(name="gamma", used_bytes=50)]
            return []

    monkeypatch.setattr(storage_ops_router, "list_storage_ops_contexts", fake_list_storage_ops_contexts)
    monkeypatch.setattr(storage_ops_router, "get_s3_execution_context", fake_get_s3_execution_context)

    app.dependency_overrides[dependencies.require_storage_ops_enabled] = lambda: None
    app.dependency_overrides[dependencies.get_current_storage_ops_admin] = _admin_user
    app.dependency_overrides[storage_ops_router.BucketsService] = lambda: FakeBucketsService()
    try:
        response = client.get("/api/storage-ops/buckets")
        assert response.status_code == 200
        payload = response.json()
        assert payload["total"] == 5
        assert payload["has_next"] is False
        encoded_names = {item["name"] for item in payload["items"]}
        assert "1::shared" in encoded_names
        assert "conn-2::shared" in encoded_names
        assert "s3u-9::gamma" in encoded_names
        s3_user_item = next(item for item in payload["items"] if item["name"] == "s3u-9::gamma")
        assert s3_user_item["context_kind"] == "s3_user"
        first = payload["items"][0]
        assert "context_id" in first
        assert "context_name" in first
        assert "context_kind" in first
        assert "endpoint_name" in first
        assert "endpoint_id" in first
        assert "bucket_name" in first
        assert "bucket_identity" in first
        assert first["bucket_identity"] == storage_ops_context_resolution.build_storage_ops_bucket_identity(
            first["endpoint_id"], first["tenant"], first["bucket_name"]
        )
    finally:
        app.dependency_overrides.pop(dependencies.require_storage_ops_enabled, None)
        app.dependency_overrides.pop(dependencies.get_current_storage_ops_admin, None)
        app.dependency_overrides.pop(storage_ops_router.BucketsService, None)


def test_storage_ops_stream_emits_progress_and_result(client, monkeypatch):
    def fake_compute_listing(**kwargs):  # noqa: ARG001
        progress_callback = kwargs.get("progress_callback")
        if progress_callback:
            progress_callback(
                ListingProgressSnapshot(
                    percent=30,
                    stage="context_listing",
                    processed=1,
                    total=2,
                    message="Loading context bucket listings",
                )
            )
        return PaginatedStorageOpsBucketsResponse(
            items=[],
            total=0,
            page=1,
            page_size=25,
            has_next=False,
            stats_available=True,
            stats_warning=None,
            coverage=StorageOpsListingCoverage(
                contexts_total=1,
                contexts_listed=1,
                contexts_failed=0,
                contexts_unresolved=0,
                contexts_without_stats=0,
                complete=True,
            ),
        )

    monkeypatch.setattr(storage_ops_router, "_compute_storage_ops_listing", fake_compute_listing)

    app.dependency_overrides[dependencies.require_storage_ops_enabled] = lambda: None
    app.dependency_overrides[dependencies.get_current_storage_ops_admin] = _admin_user
    try:
        response = client.post(
            "/api/storage-ops/buckets/stream",
            json={"advanced_filter": '{"match":"all","rules":[]}'},
        )
        assert response.status_code == 200
        assert "event: progress" in response.text
        assert "event: result" in response.text
        assert "event: done" in response.text
        assert '"processed":1' in response.text
        assert '"total":2' in response.text
        assert '"contexts_listed":1' in response.text
        assert '"complete":true' in response.text
    finally:
        app.dependency_overrides.pop(dependencies.require_storage_ops_enabled, None)
        app.dependency_overrides.pop(dependencies.get_current_storage_ops_admin, None)


def test_storage_ops_stream_hides_unexpected_error_details(client, monkeypatch):
    def fake_compute_listing(**kwargs):  # noqa: ARG001
        raise RuntimeError("secret backend failure token=leaked")

    monkeypatch.setattr(storage_ops_router, "_compute_storage_ops_listing", fake_compute_listing)

    app.dependency_overrides[dependencies.require_storage_ops_enabled] = lambda: None
    app.dependency_overrides[dependencies.get_current_storage_ops_admin] = _admin_user
    try:
        response = client.post(
            "/api/storage-ops/buckets/stream",
            json={"advanced_filter": '{"match":"all","rules":[]}'},
        )
        assert response.status_code == 200
        assert "event: error" in response.text
        assert "Storage Ops bucket streaming failed" in response.text
        assert "token=leaked" not in response.text
    finally:
        app.dependency_overrides.pop(dependencies.require_storage_ops_enabled, None)
        app.dependency_overrides.pop(dependencies.get_current_storage_ops_admin, None)


def test_storage_ops_listing_reports_context_progress(monkeypatch):
    contexts = [
        make_execution_context(
            kind="account",
            id=str(idx + 1),
            display_name=f"Account {idx}",
            endpoint_name="Endpoint One",
            capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=True),
        )
        for idx in range(101)
    ]

    def fake_list_storage_ops_contexts(user, db):  # noqa: ARG001
        return contexts

    def fake_get_s3_execution_context(*, request, context_ref, actor, db):  # noqa: ARG001
        return _source_context(context_ref)

    class FakeBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            return [Bucket(name=f"{account.context_id}-bucket")]

    monkeypatch.setattr(storage_ops_router, "list_storage_ops_contexts", fake_list_storage_ops_contexts)
    monkeypatch.setattr(storage_ops_router, "get_s3_execution_context", fake_get_s3_execution_context)
    snapshots = []

    response = storage_ops_router._compute_storage_ops_listing(
        request=SimpleNamespace(),
        db=SimpleNamespace(),
        user=_admin_user(),
        service=FakeBucketsService(),
        query=BucketListingRequest(
            advanced_filter=json.dumps(
                {"match": "all", "rules": [{"field": "name", "op": "contains", "value": "bucket"}]}
            ),
            with_stats=False,
        ),
        progress_callback=snapshots.append,
        cancel_check=None,
    )

    context_snapshots = [snapshot for snapshot in snapshots if snapshot.stage == "context_listing"]
    assert response.total == 101
    assert any(snapshot.processed == 100 and snapshot.total == 101 for snapshot in context_snapshots)
    assert context_snapshots[-1].processed == 101
    assert context_snapshots[-1].total == 101
    assert snapshots[-1].percent == 100


def test_storage_ops_query_endpoint_matches_get(client, monkeypatch):
    def fake_list_storage_ops_contexts(user, db):  # noqa: ARG001
        return [
            make_execution_context(
                kind="account",
                id="1",
                display_name="Account A",
                endpoint_name="Endpoint One",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=True),
            ),
            make_execution_context(
                kind="connection",
                id="conn-2",
                display_name="Connection B",
                endpoint_name="Endpoint Two",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=False),
            ),
        ]

    def fake_get_s3_execution_context(*, request, context_ref, actor, db):  # noqa: ARG001
        return _source_context(context_ref)

    class FakeBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            if account.context_id == "1":
                return [Bucket(name="alpha", used_bytes=10), Bucket(name="shared", used_bytes=20)]
            if account.context_id == "conn-2":
                return [Bucket(name="beta", used_bytes=30), Bucket(name="shared", used_bytes=40)]
            return []

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {"field": "name", "op": "in", "value": ["1::alpha", "conn-2::shared"]},
            ],
        }
    )

    monkeypatch.setattr(storage_ops_router, "list_storage_ops_contexts", fake_list_storage_ops_contexts)
    monkeypatch.setattr(storage_ops_router, "get_s3_execution_context", fake_get_s3_execution_context)

    app.dependency_overrides[dependencies.require_storage_ops_enabled] = lambda: None
    app.dependency_overrides[dependencies.get_current_storage_ops_admin] = _admin_user
    app.dependency_overrides[storage_ops_router.BucketsService] = lambda: FakeBucketsService()
    try:
        get_response = client.get(
            "/api/storage-ops/buckets",
            params={"advanced_filter": advanced_filter, "with_stats": "false"},
        )
        post_response = client.post(
            "/api/storage-ops/buckets/query",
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
        app.dependency_overrides.pop(dependencies.require_storage_ops_enabled, None)
        app.dependency_overrides.pop(dependencies.get_current_storage_ops_admin, None)
        app.dependency_overrides.pop(storage_ops_router.BucketsService, None)


def test_storage_ops_listing_fanout_runs_in_parallel(client, monkeypatch):
    def fake_list_storage_ops_contexts(user, db):  # noqa: ARG001
        return [
            make_execution_context(
                kind="account",
                id="1",
                display_name="Account A",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=True),
            ),
            make_execution_context(
                kind="account",
                id="2",
                display_name="Account B",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=True),
            ),
            make_execution_context(
                kind="connection",
                id="conn-3",
                display_name="Connection C",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=False),
            ),
        ]

    def fake_get_s3_execution_context(*, request, context_ref, actor, db):  # noqa: ARG001
        return _source_context(context_ref)

    class FakeBucketsService(_CompositeConfigurationStub):
        def __init__(self) -> None:
            self._lock = threading.Lock()
            self._active = 0
            self.max_active = 0

        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            with self._lock:
                self._active += 1
                self.max_active = max(self.max_active, self._active)
            try:
                # Hold workers briefly to observe actual overlap.
                time.sleep(0.05)
                return [Bucket(name=f"bucket-{account.context_id}", used_bytes=1)]
            finally:
                with self._lock:
                    self._active -= 1

    service = FakeBucketsService()
    monkeypatch.setattr(storage_ops_router, "list_storage_ops_contexts", fake_list_storage_ops_contexts)
    monkeypatch.setattr(storage_ops_router, "get_s3_execution_context", fake_get_s3_execution_context)

    app.dependency_overrides[dependencies.require_storage_ops_enabled] = lambda: None
    app.dependency_overrides[dependencies.get_current_storage_ops_admin] = _admin_user
    app.dependency_overrides[storage_ops_router.BucketsService] = lambda: service
    try:
        response = client.get("/api/storage-ops/buckets")
        assert response.status_code == 200
        assert service.max_active >= 2
    finally:
        app.dependency_overrides.pop(dependencies.require_storage_ops_enabled, None)
        app.dependency_overrides.pop(dependencies.get_current_storage_ops_admin, None)
        app.dependency_overrides.pop(storage_ops_router.BucketsService, None)


def test_storage_ops_listing_fanout_propagates_context_failures(monkeypatch):
    refs = [
        storage_ops_context_resolution.StorageOpsContextRef(
            context_id=context_id,
            context_name=f"Account {context_id}",
            context_kind="account",
            endpoint_id=None,
            endpoint_name=None,
        )
        for context_id in ("1", "2")
    ]

    def list_context_buckets(*, context, service, query, cancel_check=None, force_refresh=False):  # noqa: ARG001
        if context.ref.context_id == "2":
            raise RuntimeError("context listing failed")
        return storage_ops_context_listing.StorageOpsContextListingResult(
            status="ok",
            buckets=[
                StorageOpsBucketSummary(
                    name="bucket-1",
                    context_id="1",
                    context_name="Account 1",
                    context_kind="account",
                    bucket_name="bucket-1",
                )
            ],
            stats_available=True,
        )

    monkeypatch.setattr(
        storage_ops_listing_service,
        "list_storage_ops_context_buckets",
        list_context_buckets,
    )

    with pytest.raises(RuntimeError, match="context listing failed"):
        storage_ops_listing_service.compute_storage_ops_bucket_listing(
            load_context_refs=lambda: refs,
            resolve_context=lambda ref: _source_context(ref.context_id),
            service=SimpleNamespace(),
            request=BucketListingRequest(with_stats=False),
        )


def test_storage_ops_listing_fanout_stops_queued_contexts_when_cancelled(monkeypatch):
    refs = _coverage_context_refs(8)
    lock = threading.Lock()
    started: list[str] = []
    finished: list[str] = []
    cancel_requested = threading.Event()

    def list_context_buckets(*, context, service, query, cancel_check=None, force_refresh=False):  # noqa: ARG001
        context_id = context.ref.context_id
        with lock:
            started.append(context_id)
        if context_id == "1":
            # Let the collector pass its first poll before the stream is gone.
            time.sleep(0.1)
            cancel_requested.set()
        # Slow listings keep the six workers busy past the cancel poll.
        time.sleep(0.3)
        with lock:
            finished.append(context_id)
        return storage_ops_context_listing.StorageOpsContextListingResult(
            status="ok",
            buckets=[],
            stats_available=True,
        )

    def cancel_check():
        if cancel_requested.is_set():
            raise ListingCancelled("stream closed")

    monkeypatch.setattr(
        storage_ops_listing_service,
        "list_storage_ops_context_buckets",
        list_context_buckets,
    )

    with pytest.raises(ListingCancelled):
        storage_ops_listing_service.compute_storage_ops_bucket_listing(
            load_context_refs=lambda: refs,
            resolve_context=lambda ref: _source_context(ref.context_id),
            service=SimpleNamespace(),
            request=BucketListingRequest(with_stats=False),
            cancel_check=cancel_check,
        )

    # The queued contexts never start; the in-flight listings finish and
    # release their own resources once the stream is gone.
    time.sleep(0.5)
    assert set(started) == {"1", "2", "3", "4", "5", "6"}
    assert set(finished) == {"1", "2", "3", "4", "5", "6"}


def test_storage_ops_listing_force_refresh_bypasses_cache_and_owner_metadata(monkeypatch):
    refs = _coverage_context_refs(1)
    captured: dict[str, object] = {}
    owner_invalidations: list[int] = []

    def fake_get_cached_bucket_listing_for_context(**kwargs):
        captured["force_refresh"] = kwargs.get("force_refresh")
        return []

    monkeypatch.setattr(
        storage_ops_context_listing,
        "get_cached_bucket_listing_for_context",
        fake_get_cached_bucket_listing_for_context,
    )
    monkeypatch.setattr(
        storage_ops_context_listing,
        "invalidate_bucket_owner_metadata_cache",
        lambda endpoint_id: owner_invalidations.append(endpoint_id),
    )

    context = _source_context(refs[0].context_id, storage_endpoint_id=7)

    storage_ops_listing_service.compute_storage_ops_bucket_listing(
        load_context_refs=lambda: refs,
        resolve_context=lambda ref: context,
        service=SimpleNamespace(),
        request=BucketListingRequest(with_stats=False, force_refresh=True),
    )

    assert captured["force_refresh"] is True
    assert owner_invalidations == [7]

    storage_ops_listing_service.compute_storage_ops_bucket_listing(
        load_context_refs=lambda: refs,
        resolve_context=lambda ref: context,
        service=SimpleNamespace(),
        request=BucketListingRequest(with_stats=False),
    )

    assert captured["force_refresh"] is False
    assert owner_invalidations == [7]


def _coverage_context_refs(count: int):
    return [
        storage_ops_context_resolution.StorageOpsContextRef(
            context_id=str(index + 1),
            context_name=f"Account {index + 1}",
            context_kind="account",
            endpoint_id=None,
            endpoint_name=None,
        )
        for index in range(count)
    ]


def test_storage_ops_listing_coverage_reports_empty_success_as_complete(monkeypatch):
    refs = _coverage_context_refs(1)

    class EmptyBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            return []

    monkeypatch.setattr(
        storage_ops_context_listing,
        "get_cached_bucket_listing_for_context",
        lambda **kwargs: kwargs["builder"](),
    )

    response = storage_ops_listing_service.compute_storage_ops_bucket_listing(
        load_context_refs=lambda: refs,
        resolve_context=lambda ref: _source_context(ref.context_id),
        service=EmptyBucketsService(),
        request=BucketListingRequest(with_stats=False),
    )

    assert response.total == 0
    assert response.coverage == StorageOpsListingCoverage(
        contexts_total=1,
        contexts_listed=1,
        contexts_failed=0,
        contexts_unresolved=0,
        contexts_without_stats=0,
        complete=True,
    )


def test_storage_ops_listing_coverage_marks_partial_inventory_when_a_context_fails(monkeypatch):
    refs = _coverage_context_refs(2)

    class PartiallyFailingBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            if account.context_id == "2":
                raise S3OperationError("S3 listing unavailable")
            return [Bucket(name="alpha", used_bytes=10, object_count=1)]

    monkeypatch.setattr(
        storage_ops_context_listing,
        "get_cached_bucket_listing_for_context",
        lambda **kwargs: kwargs["builder"](),
    )

    response = storage_ops_listing_service.compute_storage_ops_bucket_listing(
        load_context_refs=lambda: refs,
        resolve_context=lambda ref: _source_context(ref.context_id),
        service=PartiallyFailingBucketsService(),
        request=BucketListingRequest(with_stats=True),
    )

    assert response.total == 1
    assert [item.context_id for item in response.items] == ["1"]
    assert response.coverage == StorageOpsListingCoverage(
        contexts_total=2,
        contexts_listed=1,
        contexts_failed=1,
        contexts_unresolved=0,
        contexts_without_stats=0,
        complete=False,
    )


def test_storage_ops_listing_coverage_marks_total_failure(monkeypatch):
    refs = _coverage_context_refs(2)

    class FailingBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            raise S3OperationError("S3 listing unavailable")

    monkeypatch.setattr(
        storage_ops_context_listing,
        "get_cached_bucket_listing_for_context",
        lambda **kwargs: kwargs["builder"](),
    )

    response = storage_ops_listing_service.compute_storage_ops_bucket_listing(
        load_context_refs=lambda: refs,
        resolve_context=lambda ref: _source_context(ref.context_id),
        service=FailingBucketsService(),
        request=BucketListingRequest(with_stats=True),
    )

    assert response.items == []
    assert response.total == 0
    assert response.coverage == StorageOpsListingCoverage(
        contexts_total=2,
        contexts_listed=0,
        contexts_failed=2,
        contexts_unresolved=0,
        contexts_without_stats=0,
        complete=False,
    )


def test_storage_ops_listing_coverage_counts_unresolved_contexts(monkeypatch):
    refs = _coverage_context_refs(2)

    class EmptyBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            return []

    def resolve_context(ref):
        if ref.context_id == "2":
            return None
        return _source_context(ref.context_id)

    monkeypatch.setattr(
        storage_ops_context_listing,
        "get_cached_bucket_listing_for_context",
        lambda **kwargs: kwargs["builder"](),
    )

    response = storage_ops_listing_service.compute_storage_ops_bucket_listing(
        load_context_refs=lambda: refs,
        resolve_context=resolve_context,
        service=EmptyBucketsService(),
        request=BucketListingRequest(with_stats=False),
    )

    assert response.coverage == StorageOpsListingCoverage(
        contexts_total=2,
        contexts_listed=1,
        contexts_failed=0,
        contexts_unresolved=1,
        contexts_without_stats=0,
        complete=False,
    )


def test_storage_ops_listing_surfaces_incomplete_metrics_without_marking_inventory_partial(monkeypatch):
    refs = _coverage_context_refs(2)

    class MetricsMissingBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            if account.context_id == "2":
                return [Bucket(name="gamma")]
            return [Bucket(name="alpha", used_bytes=10, object_count=1)]

    monkeypatch.setattr(
        storage_ops_context_listing,
        "get_cached_bucket_listing_for_context",
        lambda **kwargs: kwargs["builder"](),
    )

    response = storage_ops_listing_service.compute_storage_ops_bucket_listing(
        load_context_refs=lambda: refs,
        resolve_context=lambda ref: _source_context(ref.context_id),
        service=MetricsMissingBucketsService(),
        request=BucketListingRequest(with_stats=True),
    )

    assert response.stats_available is False
    assert response.stats_warning
    assert response.total == 2
    assert response.coverage == StorageOpsListingCoverage(
        contexts_total=2,
        contexts_listed=2,
        contexts_failed=0,
        contexts_unresolved=0,
        contexts_without_stats=1,
        complete=True,
    )


def test_storage_ops_feature_param_filter_prefilters_base_candidates(monkeypatch):
    captured: dict[str, list[str]] = {}

    def fake_load_feature_param_snapshots(buckets, rules, service, execution_context):  # noqa: ANN001, ARG001
        captured["bucket_names"] = [bucket.name for bucket in buckets]
        return {}, set()

    monkeypatch.setattr(
        storage_ops_filtering,
        "load_bucket_feature_param_snapshots",
        fake_load_feature_param_snapshots,
    )
    monkeypatch.setattr(
        storage_ops_filtering,
        "match_bucket_feature_param_rules",
        lambda rules, match_mode, snapshot: True,
    )

    buckets = [
        StorageOpsBucketSummary(
            name="alpha",
            bucket_name="alpha",
            context_id="1",
            context_name="Account A",
            context_kind="account",
            tenant=None,
            owner=None,
            owner_name=None,
        ),
        StorageOpsBucketSummary(
            name="beta",
            bucket_name="beta",
            context_id="1",
            context_name="Account A",
            context_kind="account",
            tenant=None,
            owner=None,
            owner_name=None,
        ),
    ]
    parsed_filter = BucketFilterQuery.model_validate(
        {
            "match": "all",
            "rules": [
                {"field": "name", "op": "eq", "value": "alpha"},
                {"feature": "lifecycle_rules", "param": "lifecycle_rule_id", "op": "eq", "value": "rule-1"},
            ],
        }
    )
    result = storage_ops_filtering.apply_storage_ops_advanced_filter(
        buckets,
        parsed_filter,
        service=SimpleNamespace(),
        context=_source_context("1"),
    )
    assert [bucket.name for bucket in result] == ["alpha"]
    assert captured["bucket_names"] == ["alpha"]


def test_storage_ops_advanced_filter_parsing_accepts_context_fields():
    parsed = BucketFilterQuery.model_validate(
        {
            "match": "all",
            "rules": [
                {"field": "context_id", "op": "in", "value": ["1", "conn-2"]},
                {"field": "context_name", "op": "contains", "value": "Account"},
                {"field": "context_kind", "op": "eq", "value": "account"},
                {"field": "endpoint_name", "op": "contains", "value": "Primary"},
            ],
        }
    )
    assert parsed.rules is not None
    assert [rule.field for rule in parsed.rules] == ["context_id", "context_name", "context_kind", "endpoint_name"]


def test_storage_ops_bucket_identity_is_endpoint_scoped_and_shared_across_contexts():
    primary_identity = storage_ops_context_resolution.build_storage_ops_bucket_identity(7, None, "shared")
    archive_identity = storage_ops_context_resolution.build_storage_ops_bucket_identity(8, None, "shared")
    assert primary_identity
    assert archive_identity
    assert primary_identity != archive_identity

    buckets = [
        StorageOpsBucketSummary(
            name="account-1::shared",
            bucket_name="shared",
            bucket_identity=primary_identity,
            endpoint_id=7,
            context_id="account-1",
            context_name="Account A",
            context_kind="account",
            tenant=None,
            owner=None,
            owner_name=None,
        ),
        StorageOpsBucketSummary(
            name="conn-2::shared",
            bucket_name="shared",
            bucket_identity=primary_identity,
            endpoint_id=7,
            context_id="conn-2",
            context_name="Connection B",
            context_kind="connection",
            tenant=None,
            owner=None,
            owner_name=None,
        ),
        StorageOpsBucketSummary(
            name="account-9::shared",
            bucket_name="shared",
            bucket_identity=archive_identity,
            endpoint_id=8,
            context_id="account-9",
            context_name="Account C",
            context_kind="account",
            tenant=None,
            owner=None,
            owner_name=None,
        ),
    ]
    parsed_filter = BucketFilterQuery.model_validate(
        {"match": "all", "rules": [{"field": "bucket_identity", "op": "in", "value": [primary_identity]}]}
    )

    result = storage_ops_filtering.apply_storage_ops_advanced_filter(
        buckets,
        parsed_filter,
        service=SimpleNamespace(),
        context=_source_context("1"),
    )

    assert [bucket.context_id for bucket in result] == ["account-1", "conn-2"]


def test_storage_ops_bucket_identity_normalizes_tenant_and_bucket_name():
    identity = storage_ops_context_resolution.build_storage_ops_bucket_identity(
        7,
        " tenant-a ",
        " bucket-a ",
    )

    assert identity == '[7,"tenant-a","bucket-a"]'
    assert storage_ops_context_resolution.build_storage_ops_bucket_identity(7, None, "   ") is None


def test_storage_ops_context_owner_normalizes_direct_rgw_identity():
    context = _source_context(
        "1",
        rgw_account_id=" account-a ",
        rgw_user_uid=" user-a ",
        rgw_tenant=" tenant-a ",
    )

    owner = storage_ops_context_resolution.resolve_storage_ops_context_owner(context)

    assert owner.owner == "account-a"
    assert storage_ops_context_resolution.resolve_storage_ops_context_tenant(context) == "tenant-a"


def test_storage_ops_context_filters_match_context_kind_and_endpoint():
    buckets = [
        StorageOpsBucketSummary(
            name="alpha",
            bucket_name="alpha",
            context_id="1",
            context_name="Account A",
            context_kind="account",
            endpoint_name="Primary Endpoint",
            tenant=None,
            owner=None,
            owner_name=None,
        ),
        StorageOpsBucketSummary(
            name="beta",
            bucket_name="beta",
            context_id="conn-1",
            context_name="Connection B",
            context_kind="connection",
            endpoint_name="Archive Endpoint",
            tenant=None,
            owner=None,
            owner_name=None,
        ),
    ]
    parsed_filter = BucketFilterQuery.model_validate(
        {
            "match": "all",
            "rules": [
                {"field": "context_name", "op": "contains", "value": "account"},
                {"field": "context_kind", "op": "eq", "value": "account"},
                {"field": "endpoint_name", "op": "contains", "value": "primary"},
            ],
        }
    )
    result = storage_ops_filtering.apply_storage_ops_advanced_filter(
        buckets,
        parsed_filter,
        service=SimpleNamespace(),
        context=_source_context("1"),
    )
    assert [bucket.bucket_name for bucket in result] == ["alpha"]


def test_storage_ops_context_filters_match_context_id():
    buckets = [
        StorageOpsBucketSummary(
            name="alpha",
            bucket_name="alpha",
            context_id="1",
            context_name="Account A",
            context_kind="account",
            endpoint_name="Primary Endpoint",
            tenant=None,
            owner=None,
            owner_name=None,
        ),
        StorageOpsBucketSummary(
            name="beta",
            bucket_name="beta",
            context_id="conn-1",
            context_name="Connection B",
            context_kind="connection",
            endpoint_name="Archive Endpoint",
            tenant=None,
            owner=None,
            owner_name=None,
        ),
    ]
    parsed_filter = BucketFilterQuery.model_validate(
        {
            "match": "all",
            "rules": [
                {"field": "context_id", "op": "in", "value": ["conn-1"]},
            ],
        }
    )
    result = storage_ops_filtering.apply_storage_ops_advanced_filter(
        buckets,
        parsed_filter,
        service=SimpleNamespace(),
        context=_source_context("1"),
    )
    assert [bucket.bucket_name for bucket in result] == ["beta"]


def test_storage_ops_lifecycle_rule_status_filter_uses_context_lifecycle_lookup():
    buckets = [
        StorageOpsBucketSummary(
            name="alpha",
            bucket_name="alpha",
            context_id="1",
            context_name="Account A",
            context_kind="account",
            endpoint_name="Primary Endpoint",
            tenant=None,
            owner=None,
            owner_name=None,
        ),
        StorageOpsBucketSummary(
            name="beta",
            bucket_name="beta",
            context_id="1",
            context_name="Account A",
            context_kind="account",
            endpoint_name="Primary Endpoint",
            tenant=None,
            owner=None,
            owner_name=None,
        ),
    ]
    parsed_filter = BucketFilterQuery.model_validate(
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

    class FakeBucketsService(_CompositeConfigurationStub):
        def get_lifecycle(self, name: str, account):  # noqa: ARG002
            rules = (
                [{"ID": "cleanup", "Status": "Disabled"}]
                if name == "alpha"
                else [{"ID": "cleanup", "Status": "Enabled"}]
            )
            return BucketLifecycleConfig(rules=rules)

    result = storage_ops_filtering.apply_storage_ops_advanced_filter(
        buckets,
        parsed_filter,
        service=FakeBucketsService(),
        context=_source_context("1"),
    )
    assert [bucket.bucket_name for bucket in result] == ["alpha"]


def test_storage_ops_sse_detail_filter_uses_context_encryption_lookup():
    buckets = [
        StorageOpsBucketSummary(
            name="alpha",
            bucket_name="alpha",
            context_id="1",
            context_name="Account A",
            context_kind="account",
            endpoint_name="Primary Endpoint",
            tenant=None,
            owner=None,
            owner_name=None,
        ),
        StorageOpsBucketSummary(
            name="beta",
            bucket_name="beta",
            context_id="1",
            context_name="Account A",
            context_kind="account",
            endpoint_name="Primary Endpoint",
            tenant=None,
            owner=None,
            owner_name=None,
        ),
    ]
    parsed_filter = BucketFilterQuery.model_validate(
        {
            "match": "all",
            "rules": [
                {"feature": "server_side_encryption", "param": "sse_algorithm", "op": "eq", "value": "aws:kms"},
                {"feature": "server_side_encryption", "param": "sse_kms_key_id", "op": "contains", "value": "target-key"},
            ],
        }
    )

    class FakeBucketsService(_CompositeConfigurationStub):
        def get_bucket_encryption(self, name: str, account):  # noqa: ARG002
            rules = (
                [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]
                if name == "alpha"
                else [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "aws:kms", "KMSMasterKeyID": "target-key"}}]
            )
            return BucketEncryptionConfiguration(rules=rules)

    result = storage_ops_filtering.apply_storage_ops_advanced_filter(
        buckets,
        parsed_filter,
        service=FakeBucketsService(),
        context=_source_context("1"),
    )
    assert [bucket.bucket_name for bucket in result] == ["beta"]


def test_storage_ops_context_filters_match_s3_user_kind():
    buckets = [
        StorageOpsBucketSummary(
            name="gamma",
            bucket_name="gamma",
            context_id="s3u-9",
            context_name="S3 User C",
            context_kind="s3_user",
            endpoint_name="Primary Endpoint",
            tenant=None,
            owner=None,
            owner_name=None,
        ),
        StorageOpsBucketSummary(
            name="beta",
            bucket_name="beta",
            context_id="conn-1",
            context_name="Connection B",
            context_kind="connection",
            endpoint_name="Archive Endpoint",
            tenant=None,
            owner=None,
            owner_name=None,
        ),
    ]
    parsed_filter = BucketFilterQuery.model_validate(
        {
            "match": "all",
            "rules": [
                {"field": "context_kind", "op": "eq", "value": "s3_user"},
                {"field": "context_name", "op": "contains", "value": "s3 user"},
                {"field": "endpoint_name", "op": "contains", "value": "primary"},
            ],
        }
    )
    result = storage_ops_filtering.apply_storage_ops_advanced_filter(
        buckets,
        parsed_filter,
        service=SimpleNamespace(),
        context=_source_context("1"),
    )
    assert [bucket.bucket_name for bucket in result] == ["gamma"]


def test_storage_ops_list_and_stream_apply_context_advanced_filters(client, monkeypatch):
    def fake_list_storage_ops_contexts(user, db):  # noqa: ARG001
        return [
            make_execution_context(
                kind="account",
                id="1",
                display_name="Account A",
                endpoint_name="Primary Endpoint",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=True),
            ),
            make_execution_context(
                kind="connection",
                id="conn-2",
                display_name="Connection B",
                endpoint_name="Archive Endpoint",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=False),
            ),
        ]

    def fake_get_s3_execution_context(*, request, context_ref, actor, db):  # noqa: ARG001
        return _source_context(context_ref)

    class FakeBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            if account.context_id == "1":
                return [Bucket(name="alpha", used_bytes=10)]
            if account.context_id == "conn-2":
                return [Bucket(name="beta", used_bytes=20)]
            return []

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {"field": "context_name", "op": "contains", "value": "account"},
                {"field": "context_kind", "op": "eq", "value": "account"},
                {"field": "endpoint_name", "op": "contains", "value": "primary"},
            ],
        }
    )

    monkeypatch.setattr(storage_ops_router, "list_storage_ops_contexts", fake_list_storage_ops_contexts)
    monkeypatch.setattr(storage_ops_router, "get_s3_execution_context", fake_get_s3_execution_context)

    app.dependency_overrides[dependencies.require_storage_ops_enabled] = lambda: None
    app.dependency_overrides[dependencies.get_current_storage_ops_admin] = _admin_user
    app.dependency_overrides[storage_ops_router.BucketsService] = lambda: FakeBucketsService()
    try:
        response = client.get("/api/storage-ops/buckets", params={"advanced_filter": advanced_filter})
        assert response.status_code == 200
        payload = response.json()
        assert payload["total"] == 1
        assert [item["name"] for item in payload["items"]] == ["1::alpha"]

        stream_response = client.post(
            "/api/storage-ops/buckets/stream",
            json={"advanced_filter": advanced_filter},
        )
        assert stream_response.status_code == 200
        blocks = stream_response.text.split("\n\n")
        result_event = next((block for block in blocks if block.startswith("event: result")), "")
        assert result_event
        data_line = next((line for line in result_event.splitlines() if line.startswith("data: ")), "")
        assert data_line
        stream_payload = json.loads(data_line.removeprefix("data: "))
        assert stream_payload["total"] == 1
        assert [item["name"] for item in stream_payload["items"]] == ["1::alpha"]
    finally:
        app.dependency_overrides.pop(dependencies.require_storage_ops_enabled, None)
        app.dependency_overrides.pop(dependencies.get_current_storage_ops_admin, None)
        app.dependency_overrides.pop(storage_ops_router.BucketsService, None)


def test_storage_ops_stream_matches_direct_query_beyond_the_former_url_limit(client, monkeypatch):
    def fake_list_storage_ops_contexts(user, db):  # noqa: ARG001
        return [
            make_execution_context(
                kind="account",
                id="1",
                display_name="Account A",
                endpoint_name="Primary Endpoint",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=True),
            ),
        ]

    def fake_get_s3_execution_context(*, request, context_ref, actor, db):  # noqa: ARG001
        return _source_context(context_ref)

    class FakeBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            if account.context_id == "1":
                return [Bucket(name="alpha", used_bytes=10)]
            return []

    # A long multi-rule exact-match search well beyond the former URL-length
    # branch: the direct query and the stream carry the same JSON body and
    # must resolve to the same payload.
    long_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {
                    "field": "name",
                    "op": "in",
                    "value": [f"bucket-{index:04d}" for index in range(600)] + ["alpha"],
                },
                {"field": "context_kind", "op": "eq", "value": "account"},
            ],
        }
    )
    assert len(long_filter) > 4000
    body = {"page": 1, "page_size": 25, "advanced_filter": long_filter}

    monkeypatch.setattr(storage_ops_router, "list_storage_ops_contexts", fake_list_storage_ops_contexts)
    monkeypatch.setattr(storage_ops_router, "get_s3_execution_context", fake_get_s3_execution_context)

    app.dependency_overrides[dependencies.require_storage_ops_enabled] = lambda: None
    app.dependency_overrides[dependencies.get_current_storage_ops_admin] = _admin_user
    app.dependency_overrides[storage_ops_router.BucketsService] = lambda: FakeBucketsService()
    try:
        direct = client.post("/api/storage-ops/buckets/query", json=body)
        stream = client.post("/api/storage-ops/buckets/stream", json=body)
        assert direct.status_code == 200
        assert stream.status_code == 200

        blocks = stream.text.split("\n\n")
        result_event = next((block for block in blocks if block.startswith("event: result")), "")
        assert result_event
        data_line = next((line for line in result_event.splitlines() if line.startswith("data: ")), "")
        assert data_line
        stream_payload = json.loads(data_line.removeprefix("data: "))
        assert stream_payload == direct.json()
        assert stream_payload["total"] == 1
        assert [item["name"] for item in stream_payload["items"]] == ["1::alpha"]
    finally:
        app.dependency_overrides.pop(dependencies.require_storage_ops_enabled, None)
        app.dependency_overrides.pop(dependencies.get_current_storage_ops_admin, None)
        app.dependency_overrides.pop(storage_ops_router.BucketsService, None)


def test_storage_ops_context_prefilter_skips_non_matching_contexts_for_match_all(client, monkeypatch):
    resolved_contexts: list[str] = []

    def fake_list_storage_ops_contexts(user, db):  # noqa: ARG001
        return [
            make_execution_context(
                kind="account",
                id="1",
                display_name="Account A",
                endpoint_name="Primary",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=True),
            ),
            make_execution_context(
                kind="connection",
                id="conn-2",
                display_name="Connection B",
                endpoint_name="Archive",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=False),
            ),
        ]

    def fake_get_s3_execution_context(*, request, context_ref, actor, db):  # noqa: ARG001
        resolved_contexts.append(context_ref)
        return _source_context(context_ref)

    class FakeBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            return [Bucket(name=f"bucket-{account.context_id}", used_bytes=1)]

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {"field": "context_kind", "op": "eq", "value": "account"},
            ],
        }
    )

    monkeypatch.setattr(storage_ops_router, "list_storage_ops_contexts", fake_list_storage_ops_contexts)
    monkeypatch.setattr(storage_ops_router, "get_s3_execution_context", fake_get_s3_execution_context)

    app.dependency_overrides[dependencies.require_storage_ops_enabled] = lambda: None
    app.dependency_overrides[dependencies.get_current_storage_ops_admin] = _admin_user
    app.dependency_overrides[storage_ops_router.BucketsService] = lambda: FakeBucketsService()
    try:
        response = client.get("/api/storage-ops/buckets", params={"advanced_filter": advanced_filter})
        assert response.status_code == 200
        payload = response.json()
        assert payload["total"] == 1
        assert [item["name"] for item in payload["items"]] == ["1::bucket-1"]
        assert resolved_contexts == ["1"]
    finally:
        app.dependency_overrides.pop(dependencies.require_storage_ops_enabled, None)
        app.dependency_overrides.pop(dependencies.get_current_storage_ops_admin, None)
        app.dependency_overrides.pop(storage_ops_router.BucketsService, None)


def test_storage_ops_context_id_prefilter_skips_non_matching_contexts(client, monkeypatch):
    resolved_contexts: list[str] = []

    def fake_list_storage_ops_contexts(user, db):  # noqa: ARG001
        return [
            make_execution_context(
                kind="account",
                id="1",
                display_name="Account A",
                endpoint_name="Primary",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=True),
            ),
            make_execution_context(
                kind="connection",
                id="conn-2",
                display_name="Connection B",
                endpoint_name="Archive",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=False),
            ),
        ]

    def fake_get_s3_execution_context(*, request, context_ref, actor, db):  # noqa: ARG001
        resolved_contexts.append(context_ref)
        return _source_context(context_ref)

    class FakeBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            return [Bucket(name=f"bucket-{account.context_id}", used_bytes=1)]

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {"field": "context_id", "op": "in", "value": ["conn-2"]},
            ],
        }
    )

    monkeypatch.setattr(storage_ops_router, "list_storage_ops_contexts", fake_list_storage_ops_contexts)
    monkeypatch.setattr(storage_ops_router, "get_s3_execution_context", fake_get_s3_execution_context)

    app.dependency_overrides[dependencies.require_storage_ops_enabled] = lambda: None
    app.dependency_overrides[dependencies.get_current_storage_ops_admin] = _admin_user
    app.dependency_overrides[storage_ops_router.BucketsService] = lambda: FakeBucketsService()
    try:
        response = client.get("/api/storage-ops/buckets", params={"advanced_filter": advanced_filter})
        assert response.status_code == 200
        payload = response.json()
        assert payload["total"] == 1
        assert [item["name"] for item in payload["items"]] == ["conn-2::bucket-conn-2"]
        assert resolved_contexts == ["conn-2"]
    finally:
        app.dependency_overrides.pop(dependencies.require_storage_ops_enabled, None)
        app.dependency_overrides.pop(dependencies.get_current_storage_ops_admin, None)
        app.dependency_overrides.pop(storage_ops_router.BucketsService, None)


def test_storage_ops_context_prefilter_applies_context_only_match_any():
    refs = [
        storage_ops_context_resolution.StorageOpsContextRef(
            context_id="1",
            context_name="Account A",
            context_kind="account",
            endpoint_id=7,
            endpoint_name="Primary",
        ),
        storage_ops_context_resolution.StorageOpsContextRef(
            context_id="conn-2",
            context_name="Connection B",
            context_kind="connection",
            endpoint_id=8,
            endpoint_name="Archive",
        ),
        storage_ops_context_resolution.StorageOpsContextRef(
            context_id="s3u-3",
            context_name="User C",
            context_kind="s3_user",
            endpoint_id=7,
            endpoint_name="Primary",
        ),
    ]
    parsed_filter = BucketFilterQuery.model_validate(
        {
            "match": "any",
            "rules": [
                {"field": "context_kind", "op": "eq", "value": "account"},
                {"field": "endpoint_name", "op": "eq", "value": "archive"},
            ],
        }
    )

    filtered = storage_ops_context_resolution.filter_storage_ops_context_refs_by_advanced_filter(
        refs,
        parsed_filter,
    )

    assert [ref.context_id for ref in filtered] == ["1", "conn-2"]


def test_storage_ops_context_prefilter_keeps_other_contexts_for_match_any_mixed_rules(client, monkeypatch):
    resolved_contexts: list[str] = []

    def fake_list_storage_ops_contexts(user, db):  # noqa: ARG001
        return [
            make_execution_context(
                kind="account",
                id="1",
                display_name="Account A",
                endpoint_name="Primary",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=True),
            ),
            make_execution_context(
                kind="connection",
                id="conn-2",
                display_name="Connection B",
                endpoint_name="Archive",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=False),
            ),
        ]

    def fake_get_s3_execution_context(*, request, context_ref, actor, db):  # noqa: ARG001
        resolved_contexts.append(context_ref)
        return _source_context(context_ref)

    class FakeBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            if account.context_id == "1":
                return [Bucket(name="alpha", used_bytes=1)]
            if account.context_id == "conn-2":
                return [Bucket(name="beta", used_bytes=1)]
            return []

    advanced_filter = json.dumps(
        {
            "match": "any",
            "rules": [
                {"field": "context_kind", "op": "eq", "value": "account"},
                {"field": "name", "op": "eq", "value": "beta"},
            ],
        }
    )

    monkeypatch.setattr(storage_ops_router, "list_storage_ops_contexts", fake_list_storage_ops_contexts)
    monkeypatch.setattr(storage_ops_router, "get_s3_execution_context", fake_get_s3_execution_context)

    app.dependency_overrides[dependencies.require_storage_ops_enabled] = lambda: None
    app.dependency_overrides[dependencies.get_current_storage_ops_admin] = _admin_user
    app.dependency_overrides[storage_ops_router.BucketsService] = lambda: FakeBucketsService()
    try:
        response = client.get("/api/storage-ops/buckets", params={"advanced_filter": advanced_filter})
        assert response.status_code == 200
        payload = response.json()
        assert payload["total"] == 2
        assert {item["name"] for item in payload["items"]} == {"1::alpha", "conn-2::beta"}
        assert resolved_contexts == ["1", "conn-2"]
    finally:
        app.dependency_overrides.pop(dependencies.require_storage_ops_enabled, None)
        app.dependency_overrides.pop(dependencies.get_current_storage_ops_admin, None)
        app.dependency_overrides.pop(storage_ops_router.BucketsService, None)


def test_storage_ops_applies_cheap_field_prefilter_before_feature_enrichment(client, monkeypatch):
    enrich_inputs: list[list[str]] = []

    def fake_list_storage_ops_contexts(user, db):  # noqa: ARG001
        return [
            make_execution_context(
                kind="account",
                id="1",
                display_name="Account A",
                endpoint_name="Primary",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=True),
            )
        ]

    def fake_get_s3_execution_context(*, request, context_ref, actor, db):  # noqa: ARG001
        return _source_context(context_ref)

    class FakeBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            return [Bucket(name="alpha", used_bytes=1), Bucket(name="beta", used_bytes=1)]

    def fake_enrich_buckets(buckets, requested_features, include_tags, service, execution_context, cancel_check=None):  # noqa: ANN001, ARG001
        enrich_inputs.append([bucket.name for bucket in buckets])
        enriched: list[BucketListingSummary] = []
        for bucket in buckets:
            tone = "active" if bucket.name == "alpha" else "inactive"
            state = "Enabled" if bucket.name == "alpha" else "Disabled"
            enriched.append(
                type(bucket).model_validate({
                    **bucket.model_dump(),
                    "features": {"versioning": {"state": state, "tone": tone}},
                })
            )
        return enriched

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [
                {"field": "name", "op": "eq", "value": "alpha"},
                {"feature": "versioning", "state": "enabled"},
            ],
        }
    )

    monkeypatch.setattr(storage_ops_router, "list_storage_ops_contexts", fake_list_storage_ops_contexts)
    monkeypatch.setattr(storage_ops_router, "get_s3_execution_context", fake_get_s3_execution_context)
    monkeypatch.setattr(storage_ops_context_listing, "enrich_buckets", fake_enrich_buckets)

    app.dependency_overrides[dependencies.require_storage_ops_enabled] = lambda: None
    app.dependency_overrides[dependencies.get_current_storage_ops_admin] = _admin_user
    app.dependency_overrides[storage_ops_router.BucketsService] = lambda: FakeBucketsService()
    try:
        response = client.get("/api/storage-ops/buckets", params={"advanced_filter": advanced_filter})
        assert response.status_code == 200
        payload = response.json()
        assert payload["total"] == 1
        assert [item["name"] for item in payload["items"]] == ["1::alpha"]
        assert enrich_inputs == [["alpha"]]
    finally:
        app.dependency_overrides.pop(dependencies.require_storage_ops_enabled, None)
        app.dependency_overrides.pop(dependencies.get_current_storage_ops_admin, None)
        app.dependency_overrides.pop(storage_ops_router.BucketsService, None)


@pytest.mark.parametrize(
    ("match", "rules", "expected_fields", "expected_complete"),
    [
        (
            "all",
            [{"field": "name", "op": "eq", "value": "alpha"}],
            ["name"],
            True,
        ),
        (
            "all",
            [
                {"field": "name", "op": "eq", "value": "alpha"},
                {"feature": "versioning", "state": "enabled"},
            ],
            ["name"],
            False,
        ),
        (
            "any",
            [
                {"field": "name", "op": "eq", "value": "alpha"},
                {"feature": "versioning", "state": "enabled"},
            ],
            None,
            False,
        ),
        (
            "any",
            [
                {"field": "name", "op": "eq", "value": "alpha"},
                {"field": "context_kind", "op": "eq", "value": "account"},
            ],
            ["name", "context_kind"],
            True,
        ),
    ],
)
def test_storage_ops_cheap_field_prefilter_plan(
    match,
    rules,
    expected_fields,
    expected_complete,
):
    parsed_filter = BucketFilterQuery.model_validate({"match": match, "rules": rules})

    cheap_filter, complete = storage_ops_filtering.build_storage_ops_cheap_field_prefilter(
        parsed_filter
    )

    assert complete is expected_complete
    if expected_fields is None:
        assert cheap_filter is None
    else:
        assert cheap_filter is not None
        assert [rule.field for rule in cheap_filter.rules] == expected_fields


def test_storage_ops_notifications_feature_filter_uses_enrichment(monkeypatch):
    captured: dict[str, object] = {}
    parsed_filter = BucketFilterQuery.model_validate(
        {
            "match": "all",
            "rules": [
                {"feature": "notifications", "state": "enabled"},
            ],
        }
    )
    account = S3Account(
        name="storage-ops-notifications",
        rgw_tenant="",
        rgw_account_id="RGW00000000000000001",
        rgw_access_key="AKIA_TEST",
        rgw_secret_key="SECRET_TEST",
    )
    context = storage_ops_context_resolution.StorageOpsResolvedContext(
        ref=storage_ops_context_resolution.StorageOpsContextRef(
            context_id="1",
            context_name="Account A",
            context_kind="account",
            endpoint_id=1,
            endpoint_name="Primary",
        ),
        context=account,
    )

    class FakeBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            return [Bucket(name="alpha"), Bucket(name="beta")]

    def fake_enrich_buckets(buckets, requested_features, include_tags, service, execution_context, cancel_check=None):  # noqa: ANN001, ARG001
        captured["requested_features"] = requested_features
        captured["include_tags"] = include_tags
        enriched: list[BucketListingSummary] = []
        for bucket in buckets:
            tone = "active" if bucket.name == "alpha" else "inactive"
            state = "Configured" if bucket.name == "alpha" else "Not set"
            enriched.append(
                BucketListingSummary(
                    name=bucket.name,
                    tenant=bucket.tenant,
                    owner=bucket.owner,
                    owner_name=bucket.owner_name,
                    features={
                        "notifications": {"state": state, "tone": tone},
                    },
                )
            )
        return enriched

    monkeypatch.setattr(storage_ops_context_listing, "enrich_buckets", fake_enrich_buckets)
    monkeypatch.setattr(
        storage_ops_context_listing,
        "get_cached_bucket_listing_for_context",
        lambda **kwargs: kwargs["builder"](),
    )
    query = prepare_storage_ops_bucket_listing_request(
        filter=None,
        advanced_filter=parsed_filter.model_dump_json(),
        include=[],
        with_stats=False,
        sort_by="name",
    )

    result = storage_ops_context_listing.list_storage_ops_context_buckets(
        context=context,
        service=FakeBucketsService(),
        query=query,
    )

    assert captured["requested_features"] == {"notifications"}
    assert captured["include_tags"] is False
    assert [bucket.bucket_name for bucket in result.buckets] == ["alpha"]


def test_storage_ops_context_listing_reports_expected_s3_listing_failures(monkeypatch):
    execution_context = _source_context("1", storage_endpoint_id=1)
    context = storage_ops_context_resolution.StorageOpsResolvedContext(
        ref=storage_ops_context_resolution.StorageOpsContextRef(
            context_id="1",
            context_name="Account A",
            context_kind="account",
            endpoint_id=1,
            endpoint_name="Primary",
        ),
        context=execution_context,
    )

    class FailingBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            raise S3OperationError("S3 listing unavailable")

    monkeypatch.setattr(
        storage_ops_context_listing,
        "get_cached_bucket_listing_for_context",
        lambda **kwargs: kwargs["builder"](),
    )

    failed = storage_ops_context_listing._load_storage_ops_context_buckets(
        context=context,
        service=FailingBucketsService(),
        needs_stats=False,
    )

    assert failed.status == "failed"
    assert failed.buckets == []


def test_storage_ops_context_listing_does_not_mask_unexpected_runtime_errors(monkeypatch):
    execution_context = _source_context("1", storage_endpoint_id=1)
    context = storage_ops_context_resolution.StorageOpsResolvedContext(
        ref=storage_ops_context_resolution.StorageOpsContextRef(
            context_id="1",
            context_name="Account A",
            context_kind="account",
            endpoint_id=1,
            endpoint_name="Primary",
        ),
        context=execution_context,
    )

    class FailingBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            raise RuntimeError("unexpected storage ops listing regression")

    monkeypatch.setattr(
        storage_ops_context_listing,
        "get_cached_bucket_listing_for_context",
        lambda **kwargs: kwargs["builder"](),
    )

    with pytest.raises(RuntimeError, match="unexpected storage ops listing regression"):
        storage_ops_context_listing._load_storage_ops_context_buckets(
            context=context,
            service=FailingBucketsService(),
            needs_stats=False,
        )


def _single_account_resolved_context():
    execution_context = _source_context("1", storage_endpoint_id=1)
    return storage_ops_context_resolution.StorageOpsResolvedContext(
        ref=storage_ops_context_resolution.StorageOpsContextRef(
            context_id="1",
            context_name="Account A",
            context_kind="account",
            endpoint_id=1,
            endpoint_name="Primary",
        ),
        context=execution_context,
    )


def test_storage_ops_context_listing_distinguishes_empty_success_from_failure(monkeypatch):
    class EmptyBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            return []

    monkeypatch.setattr(
        storage_ops_context_listing,
        "get_cached_bucket_listing_for_context",
        lambda **kwargs: kwargs["builder"](),
    )
    query = prepare_storage_ops_bucket_listing_request(
        filter=None,
        advanced_filter=None,
        include=[],
        with_stats=False,
        sort_by="name",
    )

    result = storage_ops_context_listing.list_storage_ops_context_buckets(
        context=_single_account_resolved_context(),
        service=EmptyBucketsService(),
        query=query,
    )

    assert result.status == "ok"
    assert result.buckets == []
    assert result.stats_available is True


def test_storage_ops_context_listing_flags_stats_unavailable_from_listed_rows(monkeypatch):
    class MetricsMissingBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            return [Bucket(name="alpha")]

    class MetricsPresentBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            return [Bucket(name="alpha", used_bytes=5, object_count=1)]

    monkeypatch.setattr(
        storage_ops_context_listing,
        "get_cached_bucket_listing_for_context",
        lambda **kwargs: kwargs["builder"](),
    )
    query = prepare_storage_ops_bucket_listing_request(
        filter=None,
        advanced_filter=None,
        include=[],
        with_stats=True,
        sort_by="name",
    )

    degraded = storage_ops_context_listing.list_storage_ops_context_buckets(
        context=_single_account_resolved_context(),
        service=MetricsMissingBucketsService(),
        query=query,
    )
    healthy = storage_ops_context_listing.list_storage_ops_context_buckets(
        context=_single_account_resolved_context(),
        service=MetricsPresentBucketsService(),
        query=query,
    )

    assert degraded.status == "ok"
    assert degraded.stats_available is False
    assert healthy.status == "ok"
    assert healthy.stats_available is True


def test_storage_ops_notification_param_filter_uses_shared_snapshot_matching(monkeypatch):
    parsed_filter = BucketFilterQuery.model_validate(
        {
            "match": "all",
            "rules": [
                {"feature": "notifications", "param": "notification_topic_name", "op": "contains", "value": "images-topic"},
                {"feature": "notifications", "param": "notification_event", "op": "has", "value": "s3:ObjectCreated:*"},
            ],
        }
    )
    account = S3Account(
        name="storage-ops-notification-params",
        rgw_tenant="",
        rgw_account_id="RGW00000000000000002",
        rgw_access_key="AKIA_TEST",
        rgw_secret_key="SECRET_TEST",
    )
    context = storage_ops_context_resolution.StorageOpsResolvedContext(
        ref=storage_ops_context_resolution.StorageOpsContextRef(
            context_id="1",
            context_name="Account A",
            context_kind="account",
            endpoint_id=1,
            endpoint_name="Primary",
        ),
        context=account,
    )

    class FakeBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            return [Bucket(name="alpha"), Bucket(name="beta")]

        def get_bucket_notifications(self, bucket_name, account):  # noqa: ARG002
            event = "s3:ObjectCreated:*" if bucket_name == "alpha" else "s3:ObjectRemoved:*"
            return BucketNotificationConfiguration(
                configuration={
                    "TopicConfigurations": [
                        {
                            "Id": f"{bucket_name}-topic",
                            "TopicArn": "arn:aws:sns:us-east-1:123456789012:images-topic",
                            "Events": [event],
                        }
                    ]
                }
            )

    monkeypatch.setattr(
        storage_ops_context_listing,
        "get_cached_bucket_listing_for_context",
        lambda **kwargs: kwargs["builder"](),
    )
    query = prepare_storage_ops_bucket_listing_request(
        filter=None,
        advanced_filter=parsed_filter.model_dump_json(),
        include=[],
        with_stats=False,
        sort_by="name",
    )

    result = storage_ops_context_listing.list_storage_ops_context_buckets(
        context=context,
        service=FakeBucketsService(),
        query=query,
    )

    assert [bucket.bucket_name for bucket in result.buckets] == ["alpha"]


def test_storage_ops_owner_quota_and_usage_use_context_principal_and_resolve_connection_once(client, monkeypatch):
    identity_calls: list[int] = []

    def fake_list_storage_ops_contexts(user, db):  # noqa: ARG001
        return [
            make_execution_context(
                kind="account",
                id="1",
                display_name="Account A",
                endpoint_name="Primary",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=True),
            ),
            make_execution_context(
                kind="connection",
                id="conn-2",
                display_name="Connection B",
                endpoint_name="Archive",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=False),
            ),
        ]

    def fake_get_s3_execution_context(*, request, context_ref, actor, db):  # noqa: ARG001
        if context_ref == "1":
            return _source_context(
                "1",
                rgw_account_id="RGW00000000000000011",
                rgw_user_uid="root-11",
                storage_endpoint=_storage_endpoint(11),
            )
        if context_ref == "conn-2":
            return _source_context(
                "conn-2",
                rgw_account_id=None,
                rgw_user_uid=None,
                storage_endpoint=_storage_endpoint(12),
                source_connection=SimpleNamespace(id=22),
            )
        raise AssertionError(f"unexpected context {context_ref}")

    class FakeBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            if account.context_id == "1":
                return [Bucket(name="alpha", used_bytes=40, object_count=4), Bucket(name="beta", used_bytes=60, object_count=6)]
            if account.context_id == "conn-2":
                return [Bucket(name="gamma", used_bytes=20, object_count=2), Bucket(name="delta", used_bytes=30, object_count=3)]
            return []

    def fake_resolve_rgw_identity(self, connection):  # noqa: ANN001
        identity_calls.append(connection.id)
        return ConnectionIdentityResolution(
            rgw_user_uid="user-conn",
            rgw_account_id=None,
            rgw_tenant="tenant-conn",
            metrics_enabled=True,
            usage_enabled=True,
            reason=None,
        )

    def fake_enrich_buckets(
        self,
        buckets,
        *,
        include_name=False,
        include_suspended=False,
        include_quota=False,
        include_usage=False,
        usage_by_key=None,
    ):  # noqa: ANN001, ARG002
        assert include_suspended is False
        if include_usage:
            total_bytes = sum(int(bucket.used_bytes or 0) for bucket in buckets)
            total_objects = sum(int(bucket.object_count or 0) for bucket in buckets)
            for bucket in buckets:
                bucket.owner_used_bytes = total_bytes
                bucket.owner_object_count = total_objects
        for bucket in buckets:
            if include_name:
                bucket.owner_name = f"Owner {bucket.owner}"
            if include_quota:
                bucket.owner_quota_max_size_bytes = 200
                bucket.owner_quota_max_objects = 20
        return buckets

    monkeypatch.setattr(storage_ops_router, "list_storage_ops_contexts", fake_list_storage_ops_contexts)
    monkeypatch.setattr(storage_ops_router, "get_s3_execution_context", fake_get_s3_execution_context)
    monkeypatch.setattr(storage_ops_context_resolution.ConnectionIdentityService, "resolve_rgw_identity", fake_resolve_rgw_identity)
    monkeypatch.setattr(storage_ops_context_listing.BucketOwnerMetadataService, "enrich_buckets", fake_enrich_buckets)

    app.dependency_overrides[dependencies.require_storage_ops_enabled] = lambda: None
    app.dependency_overrides[dependencies.get_current_storage_ops_admin] = _admin_user
    app.dependency_overrides[storage_ops_router.BucketsService] = lambda: FakeBucketsService()
    try:
        response = client.get(
            "/api/storage-ops/buckets",
            params=[
                ("include", "owner_name"),
                ("include", "owner_quota"),
                ("include", "owner_quota_usage"),
            ],
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["total"] == 4
        items = {item["name"]: item for item in payload["items"]}

        assert items["1::alpha"]["owner"] == "RGW00000000000000011"
        assert items["1::alpha"]["owner_name"] == "Owner RGW00000000000000011"
        assert items["1::alpha"]["owner_used_bytes"] == 100
        assert items["1::alpha"]["owner_quota_max_size_bytes"] == 200

        assert items["conn-2::gamma"]["tenant"] == "tenant-conn"
        assert items["conn-2::gamma"]["owner"] == "user-conn"
        assert items["conn-2::gamma"]["owner_name"] == "Owner user-conn"
        assert items["conn-2::gamma"]["owner_used_bytes"] == 50
        assert items["conn-2::gamma"]["owner_quota_max_size_bytes"] == 200

        assert identity_calls == [22]
    finally:
        app.dependency_overrides.pop(dependencies.require_storage_ops_enabled, None)
        app.dependency_overrides.pop(dependencies.get_current_storage_ops_admin, None)
        app.dependency_overrides.pop(storage_ops_router.BucketsService, None)


def test_storage_ops_bucket_quota_usage_percent_filter_forces_stats_and_filters_results(client, monkeypatch):
    stats_flags: list[bool] = []

    def fake_list_storage_ops_contexts(user, db):  # noqa: ARG001
        return [
            make_execution_context(
                kind="account",
                id="1",
                display_name="Account A",
                endpoint_name="Primary",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=True),
            )
        ]

    def fake_get_s3_execution_context(*, request, context_ref, actor, db):  # noqa: ARG001
        return _source_context(context_ref)

    class FakeBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            stats_flags.append(with_stats)
            return [
                Bucket(name="alpha", used_bytes=60, object_count=6, quota_max_size_bytes=100, quota_max_objects=10),
                Bucket(name="beta", used_bytes=10, object_count=1),
            ]

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [{"field": "quota_usage_size_percent", "op": "gte", "value": 50}],
        }
    )

    monkeypatch.setattr(storage_ops_router, "list_storage_ops_contexts", fake_list_storage_ops_contexts)
    monkeypatch.setattr(storage_ops_router, "get_s3_execution_context", fake_get_s3_execution_context)

    app.dependency_overrides[dependencies.require_storage_ops_enabled] = lambda: None
    app.dependency_overrides[dependencies.get_current_storage_ops_admin] = _admin_user
    app.dependency_overrides[storage_ops_router.BucketsService] = lambda: FakeBucketsService()
    try:
        response = client.get(
            "/api/storage-ops/buckets",
            params={"advanced_filter": advanced_filter, "with_stats": "false"},
        )
        assert response.status_code == 200
        payload = response.json()
        assert [item["name"] for item in payload["items"]] == ["1::alpha"]
        assert stats_flags == [True]
    finally:
        app.dependency_overrides.pop(dependencies.require_storage_ops_enabled, None)
        app.dependency_overrides.pop(dependencies.get_current_storage_ops_admin, None)
        app.dependency_overrides.pop(storage_ops_router.BucketsService, None)


def test_storage_ops_bucket_listing_does_not_expose_quota_write_availability(client, monkeypatch):
    def fake_list_storage_ops_contexts(user, db):  # noqa: ARG001
        return [
            make_execution_context(
                kind="account",
                id="1",
                display_name="Account A",
                endpoint_name="Primary",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=True),
            )
        ]

    def fake_get_s3_execution_context(*, request, context_ref, actor, db):  # noqa: ARG001
        return _source_context(
            context_ref,
            storage_endpoint=_storage_endpoint(
                1,
                admin_access_key="admin-ak",
                admin_secret_key="admin-sk",
                features=parse_features_config('{"features":{"admin":{"enabled":true,"endpoint":"https://admin.example.test"}}}'),
            ),
        )

    class FakeBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            return [Bucket(name="alpha")]

    monkeypatch.setattr(storage_ops_router, "list_storage_ops_contexts", fake_list_storage_ops_contexts)
    monkeypatch.setattr(storage_ops_router, "get_s3_execution_context", fake_get_s3_execution_context)

    app.dependency_overrides[dependencies.require_storage_ops_enabled] = lambda: None
    app.dependency_overrides[dependencies.get_current_storage_ops_admin] = _admin_user
    app.dependency_overrides[storage_ops_router.BucketsService] = lambda: FakeBucketsService()
    try:
        response = client.get("/api/storage-ops/buckets")
        assert response.status_code == 200
        payload = response.json()
        assert "bucket_quota_available" not in payload["items"][0]
    finally:
        app.dependency_overrides.pop(dependencies.require_storage_ops_enabled, None)
        app.dependency_overrides.pop(dependencies.get_current_storage_ops_admin, None)
        app.dependency_overrides.pop(storage_ops_router.BucketsService, None)


def test_storage_ops_bucket_quota_update_route_is_removed(client):
    app.dependency_overrides[dependencies.require_storage_ops_enabled] = lambda: None
    try:
        response = client.put(
            "/api/storage-ops/buckets/conn-2%3A%3Ademo-bucket/quota",
            json={"enabled": True, "max_size_bytes": 3 * 1024**3, "max_objects": 3000},
        )
    finally:
        app.dependency_overrides.pop(dependencies.require_storage_ops_enabled, None)

    assert response.status_code in {404, 405}


def test_storage_ops_bucket_listing_filters_by_owner_suspended_status(client, monkeypatch):
    def fake_list_storage_ops_contexts(user, db):  # noqa: ARG001
        return [
            make_execution_context(
                kind="account",
                id="1",
                display_name="Active user",
                endpoint_name="Primary",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=True),
            ),
            make_execution_context(
                kind="account",
                id="2",
                display_name="Suspended user",
                endpoint_name="Primary",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=True),
            ),
        ]

    def fake_get_s3_execution_context(*, request, context_ref, actor, db):  # noqa: ARG001
        return _source_context(
            context_ref,
            rgw_account_id=None,
            rgw_user_uid={"1": "user-active", "2": "user-suspended"}[context_ref],
            storage_endpoint=_storage_endpoint(21),
        )

    class FakeBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            return [Bucket(name=f"bucket-{account.context_id}")]

    def fake_enrich_buckets(
        self,
        buckets,
        *,
        include_name=False,
        include_suspended=False,
        include_quota=False,
        include_usage=False,
        usage_by_key=None,
    ):  # noqa: ANN001, ARG002
        assert include_suspended is True
        for bucket in buckets:
            bucket.owner_suspended = bucket.owner == "user-suspended"
        return buckets

    advanced_filter = json.dumps(
        {
            "match": "all",
            "rules": [{"field": "owner_suspended", "op": "eq", "value": True}],
        }
    )

    monkeypatch.setattr(storage_ops_router, "list_storage_ops_contexts", fake_list_storage_ops_contexts)
    monkeypatch.setattr(storage_ops_router, "get_s3_execution_context", fake_get_s3_execution_context)
    monkeypatch.setattr(storage_ops_context_listing.BucketOwnerMetadataService, "enrich_buckets", fake_enrich_buckets)

    app.dependency_overrides[dependencies.require_storage_ops_enabled] = lambda: None
    app.dependency_overrides[dependencies.get_current_storage_ops_admin] = _admin_user
    app.dependency_overrides[storage_ops_router.BucketsService] = lambda: FakeBucketsService()
    try:
        response = client.get(
            "/api/storage-ops/buckets",
            params={"advanced_filter": advanced_filter, "with_stats": "false"},
        )
        assert response.status_code == 200
        payload = response.json()
        assert [item["name"] for item in payload["items"]] == ["2::bucket-2"]
        assert payload["items"][0]["owner_suspended"] is True
    finally:
        app.dependency_overrides.pop(dependencies.require_storage_ops_enabled, None)
        app.dependency_overrides.pop(dependencies.get_current_storage_ops_admin, None)
        app.dependency_overrides.pop(storage_ops_router.BucketsService, None)


def test_storage_ops_owner_identity_failures_leave_owner_quota_fields_null(client, monkeypatch):
    def fake_list_storage_ops_contexts(user, db):  # noqa: ARG001
        return [
            make_execution_context(
                kind="connection",
                id="conn-3",
                display_name="Connection C",
                endpoint_name="Archive",
                capabilities=ExecutionContextCapabilities(can_manage_iam=True, sts_capable=False, admin_api_capable=False),
            )
        ]

    def fake_get_s3_execution_context(*, request, context_ref, actor, db):  # noqa: ARG001
        return _source_context(
            context_ref,
            rgw_account_id=None,
            rgw_user_uid=None,
            storage_endpoint=_storage_endpoint(13),
            source_connection=SimpleNamespace(id=33),
        )

    class FakeBucketsService(_CompositeConfigurationStub):
        def list_buckets(self, account, include=None, with_stats=True):  # noqa: ARG002
            return [Bucket(name="orphan", used_bytes=7, object_count=1)]

    def fake_resolve_rgw_identity(self, connection):  # noqa: ANN001, ARG002
        return ConnectionIdentityResolution(
            rgw_user_uid=None,
            rgw_account_id=None,
            metrics_enabled=True,
            usage_enabled=True,
            reason="identity unavailable",
        )

    monkeypatch.setattr(storage_ops_router, "list_storage_ops_contexts", fake_list_storage_ops_contexts)
    monkeypatch.setattr(storage_ops_router, "get_s3_execution_context", fake_get_s3_execution_context)
    monkeypatch.setattr(storage_ops_context_resolution.ConnectionIdentityService, "resolve_rgw_identity", fake_resolve_rgw_identity)

    app.dependency_overrides[dependencies.require_storage_ops_enabled] = lambda: None
    app.dependency_overrides[dependencies.get_current_storage_ops_admin] = _admin_user
    app.dependency_overrides[storage_ops_router.BucketsService] = lambda: FakeBucketsService()
    try:
        response = client.get(
            "/api/storage-ops/buckets",
            params=[
                ("include", "owner_name"),
                ("include", "owner_quota"),
                ("include", "owner_quota_usage"),
            ],
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["total"] == 1
        item = payload["items"][0]
        assert item["name"] == "conn-3::orphan"
        assert item["owner"] is None
        assert item["owner_name"] is None
        assert item["owner_quota_max_size_bytes"] is None
        assert item["owner_used_bytes"] is None
    finally:
        app.dependency_overrides.pop(dependencies.require_storage_ops_enabled, None)
        app.dependency_overrides.pop(dependencies.get_current_storage_ops_admin, None)
        app.dependency_overrides.pop(storage_ops_router.BucketsService, None)

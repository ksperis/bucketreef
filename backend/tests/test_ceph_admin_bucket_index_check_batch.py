# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.main import app
from app.models.ceph_admin_bucket_index import (
    CephAdminBucketIndexCheckBatchBucketResult,
    CephAdminBucketIndexCheckBatchProgress,
    CephAdminBucketIndexCheckBatchRequest,
    CephAdminBucketIndexCheckBatchResult,
    CephAdminBucketIndexCheckTarget,
)
from app.routers import dependencies
from app.routers.ceph_admin import bucket_index_ops
from app.services.bucket_index_check_service import BucketIndexCheckCancelled, BucketIndexCheckService
from app.services.rgw_admin import RGWAdminError, RGWAdminOperationResponse


class FakeAdmin:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def check_bucket_index_operation(self, bucket: str, **kwargs):
        self.calls.append((bucket, kwargs))
        if bucket == "bucket-b":
            return RGWAdminOperationResponse(
                status_code=409,
                success=False,
                error_code="IndexError",
                message="index mismatch",
                result={"checked": False},
            )
        return RGWAdminOperationResponse(
            status_code=200,
            success=True,
            error_code=None,
            message="index clean",
            result={"checked": True},
        )


def test_batch_request_deduplicates_tenant_bucket_targets_and_caps_size():
    payload = CephAdminBucketIndexCheckBatchRequest(
        targets=[
            {"name": "bucket-a", "tenant": "tenant_a"},
            {"name": " bucket-a ", "tenant": " tenant_a "},
            {"name": "bucket-a", "tenant": "tenant_b"},
            {"name": "bucket-c", "tenant": "   "},
        ]
    )

    assert [(target.tenant, target.name) for target in payload.targets] == [
        ("tenant_a", "bucket-a"),
        ("tenant_b", "bucket-a"),
        (None, "bucket-c"),
    ]

    with pytest.raises(ValidationError):
        CephAdminBucketIndexCheckBatchRequest(targets=[{"name": f"bucket-{index}"} for index in range(201)])


@pytest.mark.parametrize(
    ("name", "tenant"),
    [
        ("tenant_a:bucket-a", None),
        ("tenant_a/bucket-a", None),
        ("bucket-a", "invalid-tenant"),
    ],
)
def test_batch_request_rejects_invalid_rgw_bucket_targets(name, tenant):
    with pytest.raises(ValidationError):
        CephAdminBucketIndexCheckBatchRequest(targets=[{"name": name, "tenant": tenant}])


@pytest.mark.parametrize(
    "model",
    [
        CephAdminBucketIndexCheckBatchBucketResult,
        CephAdminBucketIndexCheckBatchProgress,
        CephAdminBucketIndexCheckBatchResult,
    ],
)
def test_batch_response_models_require_complete_payloads(model):
    schema = model.model_json_schema()
    assert set(schema["required"]) == set(schema["properties"])


def test_batch_service_is_read_only_and_keeps_partial_results():
    service = BucketIndexCheckService()
    progress = []
    admin = FakeAdmin()

    result = service.run(
        admin,
        [CephAdminBucketIndexCheckTarget(name="bucket-a"), CephAdminBucketIndexCheckTarget(name="bucket-b")],
        parallelism=2,
        progress_callback=progress.append,
    )

    assert result.status == "completed_with_errors"
    assert result.completed_buckets == 2
    assert result.failed_buckets == 1
    assert {item.name: item.status for item in result.buckets} == {
        "bucket-a": "completed",
        "bucket-b": "failed",
    }
    assert all(call == {"tenant": None, "fix": False, "check_objects": False} for _, call in admin.calls)
    assert not hasattr(service, "_audit")
    assert progress[0].stage == "prepare"
    assert progress[-1].completed_buckets == 2


def test_batch_service_reports_failed_when_every_target_fails():
    result = BucketIndexCheckService().run(
        FakeAdmin(),
        [CephAdminBucketIndexCheckTarget(name="bucket-b")],
        parallelism=1,
    )

    assert result.status == "failed"
    assert result.completed_buckets == 1
    assert result.failed_buckets == 1


def test_batch_service_keeps_transport_failures_as_partial_results():
    class TransportFailingAdmin(FakeAdmin):
        def check_bucket_index_operation(self, bucket: str, **kwargs):
            if bucket == "bucket-b":
                raise RGWAdminError("RGW admin request failed: unavailable")
            return super().check_bucket_index_operation(bucket, **kwargs)

    result = BucketIndexCheckService().run(
        TransportFailingAdmin(),
        [CephAdminBucketIndexCheckTarget(name="bucket-a"), CephAdminBucketIndexCheckTarget(name="bucket-b")],
        parallelism=2,
    )

    assert result.status == "completed_with_errors"
    assert result.failed_buckets == 1
    failed = next(item for item in result.buckets if item.name == "bucket-b")
    assert failed.status == "failed"
    assert failed.message == "RGW admin request failed: unavailable"


def test_batch_service_propagates_unexpected_worker_errors():
    class BrokenAdmin(FakeAdmin):
        def check_bucket_index_operation(self, bucket: str, **kwargs):
            raise RuntimeError("broken bucket index worker")

    with pytest.raises(RuntimeError, match="broken bucket index worker"):
        BucketIndexCheckService().run(
            BrokenAdmin(),
            [CephAdminBucketIndexCheckTarget(name="bucket-a")],
            parallelism=1,
        )


def test_batch_service_honors_cooperative_cancellation():
    service = BucketIndexCheckService()

    with pytest.raises(BucketIndexCheckCancelled):
        service.run(
            FakeAdmin(),
            [CephAdminBucketIndexCheckTarget(name="bucket-a")],
            parallelism=1,
            cancel_check=lambda: (_ for _ in ()).throw(BucketIndexCheckCancelled()),
        )


def test_batch_route_builds_stream_runner_and_invalidates_once(client: TestClient, monkeypatch):
    captured: dict[str, object] = {}
    ctx = SimpleNamespace(
        endpoint=SimpleNamespace(id=7, name="Lab"),
        rgw_admin=FakeAdmin(),
        actor=SimpleNamespace(id=1, email="admin@example.test", role="ui_superadmin"),
    )

    class FakeService:
        def __init__(self, *_args, **_kwargs):
            pass

        def run(self, rgw_admin, targets, **kwargs):
            captured["rgw_admin"] = rgw_admin
            captured["targets"] = targets
            captured["kwargs"] = kwargs
            return SimpleNamespace(status="completed")

    def fake_stream(_request, *, run_check, **_kwargs):
        result = run_check(lambda _event: None, lambda: None)
        return JSONResponse({"status": result.status})

    invalidated: list[int] = []
    monkeypatch.setattr(bucket_index_ops, "BucketIndexCheckService", FakeService)
    monkeypatch.setattr(bucket_index_ops, "stream_bucket_index_checks", fake_stream)
    monkeypatch.setattr(bucket_index_ops, "invalidate_bucket_admin_ops_caches", invalidated.append)
    app.dependency_overrides[dependencies.require_ceph_admin_enabled] = lambda: None
    app.dependency_overrides[bucket_index_ops.get_ceph_admin_context] = lambda: ctx

    try:
        response = client.post(
            "/api/ceph-admin/endpoints/7/bucket-index-check/stream",
            json={
                "targets": [
                    {"name": "bucket-a", "tenant": "tenant_a"},
                    {"name": "bucket-a", "tenant": "tenant_a"},
                ],
                "parallelism": 6,
            },
        )
    finally:
        app.dependency_overrides.pop(dependencies.require_ceph_admin_enabled, None)
        app.dependency_overrides.pop(bucket_index_ops.get_ceph_admin_context, None)

    assert response.status_code == 200, response.text
    assert response.json() == {"status": "completed"}
    assert [(target.tenant, target.name) for target in captured["targets"]] == [("tenant_a", "bucket-a")]
    assert set(captured["kwargs"]) == {"parallelism", "progress_callback", "cancel_check"}
    assert captured["kwargs"]["parallelism"] == 6
    assert invalidated == [7]

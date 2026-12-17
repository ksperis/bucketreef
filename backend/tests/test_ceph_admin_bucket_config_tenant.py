# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from fastapi import HTTPException

from app.models.bucket import BucketVersioningUpdate
from app.routers.ceph_admin import bucket_config_common, bucket_config_core
from app.routers.ceph_admin.dependencies import ceph_admin_bucket_target
from app.services.s3_execution_client import s3_execution_bucket_request_kwargs
from app.services.s3_execution_context import S3ExecutionContext


@pytest.mark.parametrize("tenant", [None, "tenant_a"])
def test_bucket_metadata_reads_creation_date_for_the_exact_rgw_target(tenant):
    admin = Mock()
    admin.get_bucket_info.return_value = {
        "bucket": "bucket-a", "tenant": tenant or "",
        "creation_time": "2026-11-05T14:44:20.123456Z", "mtime": "2026-12-01T12:00:00Z",
    }
    ctx = SimpleNamespace(endpoint=SimpleNamespace(id=7), rgw_admin=admin)

    result = bucket_config_core.get_bucket_metadata("bucket-a", tenant=tenant, ctx=ctx)

    assert result.creation_date == datetime(2026, 11, 5, 14, 44, 20, 123456, tzinfo=timezone.utc)
    admin.get_bucket_info.assert_called_once_with("bucket-a", tenant=tenant, stats=False)


def test_bucket_metadata_rejects_another_tenant():
    admin = Mock()
    admin.get_bucket_info.return_value = {"bucket": "bucket-a", "tenant": "tenant_b"}
    ctx = SimpleNamespace(endpoint=SimpleNamespace(id=7), rgw_admin=admin)

    with pytest.raises(HTTPException) as exc_info:
        bucket_config_core.get_bucket_metadata("bucket-a", tenant="tenant_a", ctx=ctx)

    assert exc_info.value.status_code == 502


@pytest.mark.parametrize("creation_time", [None, "invalid", "2026-11-05T14:44:20"])
def test_bucket_metadata_leaves_unusable_dates_unavailable(creation_time):
    admin = Mock()
    admin.get_bucket_info.return_value = {
        "bucket": "bucket-a", "tenant": "", "creation_time": creation_time, "mtime": "2026-12-01T12:00:00Z",
    }
    ctx = SimpleNamespace(endpoint=SimpleNamespace(id=7), rgw_admin=admin)

    assert bucket_config_core.get_bucket_metadata("bucket-a", ctx=ctx).creation_date is None


def test_tenant_bucket_read_uses_explicit_rgw_s3_name(monkeypatch):
    captured: dict[str, object] = {}
    service = object()
    execution_context = object()

    def fake_context(ctx):  # noqa: ANN001
        captured["ctx"] = ctx
        return service, execution_context

    def action(*, service, context, bucket_name):  # noqa: ANN001
        captured["service"] = service
        captured["context"] = context
        captured["bucket_name"] = bucket_name
        return "loaded"

    monkeypatch.setattr(
        bucket_config_common,
        "_ceph_admin_bucket_config_context",
        fake_context,
    )
    ctx = SimpleNamespace(endpoint=SimpleNamespace(id=7))

    result = bucket_config_common._run_bucket_config_read(
        ctx,
        "bucket-a",
        tenant=" tenant_a ",
        action=action,
    )

    assert result == "loaded"
    assert captured == {
        "ctx": ctx,
        "service": service,
        "context": execution_context,
        "bucket_name": "tenant_a:bucket-a",
    }


def test_ceph_admin_context_remains_executor_only(monkeypatch):
    captured: dict[str, object] = {}
    context = object()

    monkeypatch.setattr(bucket_config_common, "BucketConfigurationService", object)

    def fake_build(ctx):  # noqa: ANN001
        captured["ctx"] = ctx
        return context

    monkeypatch.setattr(bucket_config_common, "build_ceph_admin_s3_context", fake_build)
    ctx = SimpleNamespace()

    _service, resolved_context = bucket_config_common._ceph_admin_bucket_config_context(ctx)

    assert resolved_context is context
    assert captured == {"ctx": ctx}


@pytest.mark.parametrize(
    ("tenant", "s3_name", "audit_name"),
    [(" tenant_a ", "tenant_a:bucket-a", "tenant_a/bucket-a"), (None, "bucket-a", "bucket-a")],
)
def test_bucket_config_mutations_audit_the_resolved_target(monkeypatch, tenant, s3_name, audit_name):
    service = SimpleNamespace(set_versioning=Mock(), delete_bucket_tags=Mock())
    context = object()
    ctx = SimpleNamespace(endpoint=SimpleNamespace(id=7))
    audit = Mock()
    invalidate = Mock()
    monkeypatch.setattr(bucket_config_common, "_ceph_admin_bucket_config_context", lambda _ctx: (service, context))
    monkeypatch.setattr(bucket_config_common, "record_ceph_admin_action", audit)
    monkeypatch.setattr(bucket_config_common, "invalidate_bucket_listing_cache", invalidate)

    bucket_config_common._run_bucket_config_update(
        ctx, " bucket-a ", tenant=tenant, config_area="versioning",
        payload=BucketVersioningUpdate(enabled=True),
    )
    bucket_config_common._run_bucket_config_delete(ctx, " bucket-a ", tenant=tenant, config_area="tags")

    service.set_versioning.assert_called_once_with(s3_name, context, enabled=True)
    service.delete_bucket_tags.assert_called_once_with(s3_name, context)
    assert invalidate.call_args_list == [call(7), call(7)]
    assert audit.call_args_list == [
        call(
            ctx, action="bucket_config.versioning.update", entity_type="bucket", entity_id=audit_name,
            metadata={"config_area": "versioning", "operation": "update", "enabled": True},
        ),
        call(
            ctx, action="bucket_config.tags.delete", entity_type="bucket", entity_id=audit_name,
            metadata={"config_area": "tags", "operation": "delete"},
        ),
    ]


def test_invalid_ceph_admin_bucket_tenant_is_rejected():
    ctx = SimpleNamespace(endpoint=SimpleNamespace(id=7))
    with pytest.raises(HTTPException) as exc_info:
        ceph_admin_bucket_target(ctx, "bucket-a", "invalid-tenant")

    assert exc_info.value.status_code == 400


def test_only_explicit_ceph_admin_qualified_bucket_relaxes_botocore_validation():
    ceph_admin = S3ExecutionContext(
        context_id="ceph-admin-7",
        context_kind="ceph_admin",
        name="Lab",
        access_key="access",
        secret_key="secret",
        session_endpoint="https://s3.example.test",
    )
    manager = S3ExecutionContext(
        context_id="account-7",
        context_kind="account",
        name="Manager",
        access_key="access",
        secret_key="secret",
        session_endpoint="https://s3.example.test",
    )

    qualified = s3_execution_bucket_request_kwargs(
        ceph_admin,
        "tenant_a:bucket-a",
        error_message="missing",
    )
    plain_ceph = s3_execution_bucket_request_kwargs(
        ceph_admin,
        "bucket-a",
        error_message="missing",
    )
    qualified_manager = s3_execution_bucket_request_kwargs(
        manager,
        "tenant_a:bucket-a",
        error_message="missing",
    )

    assert qualified["force_path_style"] is True
    assert qualified["allow_rgw_qualified_bucket_names"] is True
    assert "allow_rgw_qualified_bucket_names" not in plain_ceph
    assert "allow_rgw_qualified_bucket_names" not in qualified_manager

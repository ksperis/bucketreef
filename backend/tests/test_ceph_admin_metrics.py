# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.routers.ceph_admin import metrics as metrics_router
from app.routers.ceph_admin.account_profiles import get_rgw_account_metrics
from app.routers.ceph_admin.user_profiles import get_rgw_user_metrics
from app.services.ceph_admin_account_payloads import build_account_detail
from app.services.ceph_admin_user_payloads import build_user_detail
from app.services.traffic_service import TrafficWindow
from tests.storage_endpoint_features import persisted_endpoint_features


class FakeRGWAdmin:
    def __init__(self, *, buckets_payload=None, usage_payload=None):
        self._buckets_payload = buckets_payload or {"buckets": []}
        self._usage_payload = usage_payload or {"entries": []}

    def get_all_buckets(self, with_stats: bool = True):
        return self._buckets_payload

    def get_usage(
        self,
        uid=None,
        tenant=None,
        start=None,
        end=None,
        show_entries: bool = True,
        show_summary: bool = False,
    ):
        return self._usage_payload


def _build_endpoint(*, usage_enabled: bool = True, metrics_enabled: bool = True):
    features_yaml = (
        "features:\n"
        "  usage:\n"
        f"    enabled: {'true' if usage_enabled else 'false'}\n"
        "  metrics:\n"
        f"    enabled: {'true' if metrics_enabled else 'false'}\n"
    )
    endpoint = SimpleNamespace(provider="ceph", region=None, features=persisted_endpoint_features(features_yaml))
    return endpoint


def test_account_overview_reuses_inventory_and_only_counts_owned_buckets():
    account_id = "RGW00000000000000001"
    admin = Mock()
    admin.get_all_buckets.return_value = {"buckets": [
        {"bucket": "owned", "owner": account_id, "usage": {"total_bytes": 2048, "total_objects": 2}},
        {"bucket": "other", "owner": "RGW00000000000000002", "usage": {"total_bytes": 4096}},
    ]}
    ctx = SimpleNamespace(endpoint=SimpleNamespace(id=4807), rgw_admin=admin)
    summary = get_rgw_account_metrics(account_id, ctx=ctx, summary=True)
    again = get_rgw_account_metrics(account_id, ctx=ctx, summary=True)
    assert (summary.bucket_count, summary.total_bytes, summary.total_objects, summary.bucket_usage) == (1, 2048, 2, [])
    assert again.total_bytes == summary.total_bytes
    admin.get_all_buckets.assert_called_once_with(with_stats=True)


def test_account_metrics_reject_unscoped_buckets_without_owners():
    admin = Mock()
    admin.get_all_buckets.return_value = {"buckets": [
        {"bucket": "unscoped", "usage": {"total_bytes": 1024}},
    ]}
    with pytest.raises(HTTPException) as exc_info:
        get_rgw_account_metrics("RGW00000000000000001", ctx=SimpleNamespace(rgw_admin=admin))
    assert exc_info.value.status_code == 502


def test_user_metrics_refuse_changed_account_before_listing_buckets():
    admin = Mock()
    admin.get_user.return_value = {"user_id": "member", "tenant": "lab", "account_id": "RGW00000000000000001"}
    ctx = SimpleNamespace(rgw_admin=admin)
    with pytest.raises(HTTPException) as exc_info:
        get_rgw_user_metrics("member", tenant="lab", ctx=ctx, expected_account_id="")
    assert exc_info.value.status_code == 409
    admin.get_all_buckets.assert_not_called()


@pytest.mark.parametrize(
    ("buckets", "expected_bytes"),
    [
        ([], 0),
        ([{"bucket": "first", "usage": {"total_bytes": 1024}}, {"bucket": "second"}], None),
    ],
)
def test_user_metrics_distinguish_empty_inventory_and_unavailable_usage(buckets, expected_bytes):
    admin = Mock()
    admin.get_all_buckets.return_value = {"buckets": buckets}
    metrics = get_rgw_user_metrics("member", ctx=SimpleNamespace(rgw_admin=admin))
    assert metrics.bucket_count == len(buckets)
    assert metrics.total_bytes == expected_bytes


def test_overview_detail_preserves_zero_quota_and_native_account_root():
    quota = {"enabled": True, "max_size": 0, "max_objects": 0}
    account = build_account_detail({"quota": quota}, account_id_fallback="RGW00000000000000001")
    user = build_user_detail({"user_quota": quota, "type": "root"}, uid_fallback="member", tenant_fallback=None)
    assert account.quota is not None and account.quota.max_size_bytes == 0
    assert user.quota is not None and user.quota.max_size_bytes == 0
    assert user.account_root is True


def test_ceph_admin_cluster_storage_aggregates_bucket_and_owner_usage(monkeypatch: pytest.MonkeyPatch):
    buckets_payload = {
        "buckets": [
            {"bucket": "alpha", "owner": "tenant-a$user-a", "usage": {"total_bytes": 2048, "total_objects": 12}},
            {"bucket": "beta", "owner": "tenant-a$user-a", "usage": {"total_bytes": 1024, "total_objects": 3}},
            {"bucket": "gamma", "owner": "tenant-b$user-b", "usage": {"total_bytes": 4096, "total_objects": 9}},
        ]
    }

    fake_admin = FakeRGWAdmin(buckets_payload=buckets_payload)
    monkeypatch.setattr(metrics_router, "get_supervision_rgw_client", lambda endpoint: fake_admin)

    payload = metrics_router.cluster_storage_metrics(endpoint=_build_endpoint())

    assert payload.total_buckets == 3
    assert payload.storage_totals.bucket_count == 3
    assert payload.storage_totals.owners_with_usage == 2
    assert payload.storage_totals.used_bytes == 7168
    assert payload.storage_totals.object_count == 24
    assert payload.owner_usage[0].owner == "tenant-b$user-b"
    assert payload.owner_usage[0].bucket_count == 1
    assert payload.owner_usage[0].used_bytes == 4096
    assert payload.bucket_usage[0].name == "gamma"


def test_ceph_admin_cluster_storage_preserves_partial_metrics_and_normalization(monkeypatch: pytest.MonkeyPatch):
    fake_admin = FakeRGWAdmin(
        buckets_payload={
            "buckets": [
                {"bucket": " measured ", "owner": " owner-a ", "usage": {"total_bytes": 10}},
                {"name": "objects-only", "owner": "owner-a", "usage": {"total_objects": 2}},
                {"bucket": "unknown", "tenant": " tenant-b "},
                {"bucket": "   ", "owner": "ignored", "usage": {"total_bytes": 999}},
            ]
        }
    )
    monkeypatch.setattr(metrics_router, "get_supervision_rgw_client", lambda endpoint: fake_admin)

    payload = metrics_router.cluster_storage_metrics(endpoint=_build_endpoint())

    assert payload.storage_totals.model_dump() == {
        "used_bytes": 10,
        "object_count": 2,
        "bucket_count": 3,
        "owners_with_usage": 2,
    }
    assert [item.model_dump() for item in payload.bucket_usage] == [
        {"name": "measured", "used_bytes": 10, "object_count": None},
        {"name": "objects-only", "used_bytes": None, "object_count": 2},
        {"name": "unknown", "used_bytes": None, "object_count": None},
    ]
    assert [item.model_dump() for item in payload.owner_usage] == [
        {"owner": "owner-a", "used_bytes": 10, "object_count": 2, "bucket_count": 2},
        {"owner": "tenant-b", "used_bytes": None, "object_count": None, "bucket_count": 1},
    ]


def test_ceph_admin_cluster_traffic_aggregates_usage_entries(monkeypatch: pytest.MonkeyPatch):
    now = datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%d %H:%M:%S")
    usage_payload = {
        "entries": [
            {
                "user": "owner-a",
                "bucket": "alpha",
                "time": now,
                "categories": [{"category": "get_obj", "bytes_sent": 100, "bytes_received": 20, "ops": 3, "successful_ops": 3}],
            },
            {
                "user": "owner-b",
                "bucket": "beta",
                "time": now,
                "categories": [{"category": "put_obj", "bytes_sent": 40, "bytes_received": 60, "ops": 2, "successful_ops": 1}],
            },
        ]
    }

    fake_admin = FakeRGWAdmin(usage_payload=usage_payload)
    monkeypatch.setattr(metrics_router, "get_supervision_rgw_client", lambda endpoint: fake_admin)

    payload = metrics_router.cluster_traffic_metrics(window=TrafficWindow.DAY, endpoint=_build_endpoint())

    assert payload.window == "day"
    assert payload.totals.bytes_out == 140
    assert payload.totals.bytes_in == 80
    assert payload.totals.ops == 5
    assert payload.totals.success_ops == 4
    assert payload.data_points >= 1


def test_ceph_admin_cluster_storage_requires_metrics_feature():
    with pytest.raises(HTTPException) as exc:
        metrics_router.cluster_storage_metrics(endpoint=_build_endpoint(usage_enabled=True, metrics_enabled=False))
    assert exc.value.status_code == 403

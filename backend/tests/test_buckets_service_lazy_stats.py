# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import pytest

from app.db import S3Account, S3Connection, StorageEndpoint
from app.models.bucket import BucketNotificationConfiguration, BucketProperties, BucketQuotaUpdate, BucketTag
from app.services import s3_client
from app.services import buckets_service as buckets_service_module
from app.services.buckets_service import BucketStatsUnavailableError, BucketsService
from app.services.bucket_configuration_service import BucketConfigurationService
from app.services.bucket_quota_service import BucketQuotaOperationError, BucketQuotaService
from app.services.s3_client import S3OperationError
from app.services.s3_execution_context import S3ExecutionContext
from tests.service_identity_helpers import service_identity
from tests.storage_endpoint_features import persisted_endpoint_features


def _context_from_account(account: S3Account) -> S3ExecutionContext:
    return S3ExecutionContext.from_account(
        account,
        access_key=account.rgw_access_key,
        secret_key=account.rgw_secret_key,
    )


def _build_context() -> S3ExecutionContext:
    account = S3Account(
        name="account-lazy-stats",
        rgw_tenant="",
        rgw_account_id="RGW00000000000000001",
        rgw_user_uid="custom-root-01",
        rgw_access_key="AKIA_TEST",
        rgw_secret_key="SECRET_TEST",
    )
    return _context_from_account(account)


def test_bucket_feature_enrichment_is_owned_by_dedicated_module():
    assert not hasattr(buckets_service_module, "account_sns_feature_enabled")
    assert not hasattr(buckets_service_module, "is_bucket_notification_configuration_configured")


def test_bucket_configuration_is_owned_by_dedicated_service():
    configuration_methods = {
        "get_bucket_properties",
        "set_versioning",
        "get_policy",
        "set_lifecycle",
        "set_bucket_replication",
        "set_bucket_notifications",
        "set_bucket_website",
        "set_object_lock",
    }
    assert all(not hasattr(BucketsService, method) for method in configuration_methods)
    assert all(hasattr(BucketConfigurationService, method) for method in configuration_methods)
    assert not hasattr(BucketConfigurationService, "set_bucket_quota")
    assert hasattr(BucketQuotaService, "set_bucket_quota")


def test_live_stats_client_uses_admin_ops_without_monitoring_feature(monkeypatch):
    account = _build_context()
    endpoint = StorageEndpoint(
        name="Ceph admin ops",
        endpoint_url="https://rgw.example.test",
        provider="ceph",
        admin_access_key="ADMIN-AK",
        admin_secret_key="ADMIN-SK",
        features=persisted_endpoint_features("features:\n"
            "  admin:\n"
            "    enabled: true\n"),
    )
    account.storage_endpoint = endpoint
    expected_client = object()
    captured: dict[str, StorageEndpoint] = {}

    def fake_get_endpoint_runtime_rgw_client(resolved_endpoint):
        captured["endpoint"] = resolved_endpoint
        return expected_client

    monkeypatch.setattr(
        buckets_service_module,
        "get_endpoint_runtime_rgw_client",
        fake_get_endpoint_runtime_rgw_client,
    )

    client = BucketsService()._rgw_runtime_for_context(account)

    assert client is expected_client
    assert captured["endpoint"] is endpoint

def test_list_buckets_skips_admin_stats_when_disabled(monkeypatch):
    service = BucketsService()
    account = _build_context()
    monkeypatch.setattr(s3_client, "list_buckets", lambda **kwargs: [{"name": "bucket-a"}])

    calls = {"admin": 0}

    def fake_admin_bucket_list(*args, **kwargs):
        calls["admin"] += 1
        return []

    monkeypatch.setattr(service, "_admin_bucket_list", fake_admin_bucket_list)

    buckets = service.list_buckets(account, with_stats=False)

    assert calls["admin"] == 0
    assert len(buckets) == 1
    assert buckets[0].name == "bucket-a"
    assert buckets[0].used_bytes is None
    assert buckets[0].object_count is None
    assert buckets[0].quota_max_size_bytes is None
    assert buckets[0].quota_max_objects is None


def test_list_buckets_exposes_resolved_tenant(monkeypatch):
    service = BucketsService()
    account = _build_context()
    account.rgw_tenant = "tenant-a"
    monkeypatch.setattr(s3_client, "list_buckets", lambda **kwargs: [{"name": "bucket-a"}])

    buckets = service.list_buckets(account, with_stats=False)

    assert buckets[0].tenant == "tenant-a"


def test_list_buckets_fetches_admin_stats_when_enabled(monkeypatch):
    service = BucketsService()
    account = _build_context()
    monkeypatch.setattr(s3_client, "list_buckets", lambda **kwargs: [{"name": "bucket-a"}])

    calls: list[dict] = []

    class FakeAdmin:
        def get_all_buckets(self, **kwargs):  # noqa: ANN001
            calls.append(kwargs)
            return [
                {
                    "bucket": "bucket-a",
                    "usage": {"rgw.main": {"size_actual": 2048, "num_objects": 5}},
                    "bucket_quota": {"max_size": 4096, "max_objects": 10},
                }
            ]

    monkeypatch.setattr(service, "_rgw_runtime_for_context", lambda *_args: FakeAdmin())

    buckets = service.list_buckets(account, with_stats=True)

    assert calls == [{"uid": "custom-root-01", "with_stats": True}]
    assert len(buckets) == 1
    assert buckets[0].name == "bucket-a"
    assert buckets[0].used_bytes == 2048
    assert buckets[0].object_count == 5
    assert buckets[0].quota_max_size_bytes == 4096
    assert buckets[0].quota_max_objects == 10


def test_list_buckets_uses_persisted_tenant_connection_identity_for_admin_stats(monkeypatch):
    service = BucketsService()
    connection = S3Connection(
        id=21,
        created_by_user_id=1,
        name="tenant-private-access",
        storage_endpoint=StorageEndpoint(
            id=21,
            name="tenant-private-endpoint",
            endpoint_url="https://s3.example.test",
            provider="ceph",
            region="us-east-1",
            force_path_style=True,
            verify_tls=True,
        ),
        access_key_id="AK-CONNECTION",
        secret_access_key="SK-CONNECTION",
        rgw_account_id="RGW00000000000000021",
        rgw_user_uid="account-root",
        rgw_tenant="customer01",
    )
    context = S3ExecutionContext.from_connection(connection)
    monkeypatch.setattr(s3_client, "list_buckets", lambda **kwargs: [{"name": "bucket-a"}])

    calls: list[dict] = []

    class FakeAdmin:
        def get_all_buckets(self, **kwargs):  # noqa: ANN001
            calls.append(kwargs)
            return [
                {
                    "bucket": "bucket-a",
                    "usage": {"rgw.main": {"size_actual": 4096, "num_objects": 7}},
                }
            ]

    monkeypatch.setattr(service, "_rgw_runtime_for_context", lambda *_args: FakeAdmin())

    buckets = service.list_buckets(context, with_stats=True)

    assert calls == [
        {
            "uid": "account-root",
            "with_stats": True,
            "tenant": "customer01",
        }
    ]
    assert len(buckets) == 1
    assert buckets[0].name == "bucket-a"
    assert buckets[0].tenant == "customer01"
    assert buckets[0].used_bytes == 4096
    assert buckets[0].object_count == 7


def test_list_buckets_indexes_admin_stats_by_name_alias(monkeypatch):
    service = BucketsService()
    account = _build_context()
    monkeypatch.setattr(s3_client, "list_buckets", lambda **kwargs: [{"name": "bucket-a"}])
    monkeypatch.setattr(
        service,
        "_admin_bucket_list",
        lambda *args, **kwargs: [
            {
                "name": "bucket-a",
                "usage": {"rgw.main": {"size_actual": 512, "num_objects": 2}},
            }
        ],
    )

    buckets = service.list_buckets(account)

    assert buckets[0].used_bytes == 512
    assert buckets[0].object_count == 2


def test_list_buckets_keeps_s3_results_when_admin_stats_fail(monkeypatch):
    service = BucketsService()
    account = _build_context()
    monkeypatch.setattr(
        s3_client,
        "list_buckets",
        lambda **kwargs: [None, {}, {"name": "bucket-a"}],
    )
    monkeypatch.setattr(
        service,
        "_admin_bucket_list",
        lambda *args, **kwargs: (_ for _ in ()).throw(BucketStatsUnavailableError("admin unavailable")),
    )

    buckets = service.list_buckets(account)

    assert [bucket.name for bucket in buckets] == ["bucket-a"]
    assert buckets[0].used_bytes is None
    assert buckets[0].object_count is None


def test_list_buckets_propagates_unexpected_admin_stats_runtime_errors(monkeypatch):
    service = BucketsService()
    account = _build_context()
    monkeypatch.setattr(s3_client, "list_buckets", lambda **kwargs: [{"name": "bucket-a"}])
    monkeypatch.setattr(
        service,
        "_admin_bucket_list",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("admin stats regression")),
    )

    with pytest.raises(RuntimeError, match="admin stats regression"):
        service.list_buckets(account)


def test_get_bucket_stats_skips_admin_for_bucket_outside_s3_scope(monkeypatch):
    service = BucketsService()
    account = _build_context()
    monkeypatch.setattr(s3_client, "list_buckets", lambda **kwargs: [{"name": "bucket-a"}])
    monkeypatch.setattr(
        service,
        "_rgw_runtime_for_context",
        lambda *_args: (_ for _ in ()).throw(AssertionError("Admin Ops must not be used for an out-of-scope bucket")),
    )

    bucket = service.get_bucket_stats("bucket-b", account, with_stats=True)

    assert bucket.name == "bucket-b"
    assert bucket.used_bytes is None
    assert bucket.object_count is None


def test_get_bucket_stats_uses_single_scoped_admin_lookup(monkeypatch):
    service = BucketsService()
    account = _build_context()
    monkeypatch.setattr(s3_client, "list_buckets", lambda **kwargs: [{"name": "bucket-a"}])

    calls: list[tuple[str, dict]] = []

    class FakeAdmin:
        def get_bucket_info(self, bucket_name, **kwargs):  # noqa: ANN001
            calls.append((bucket_name, kwargs))
            return None

    monkeypatch.setattr(service, "_rgw_runtime_for_context", lambda *_args: FakeAdmin())

    bucket = service.get_bucket_stats("bucket-a", account, with_stats=True)

    assert bucket.name == "bucket-a"
    assert calls == [
        (
            "bucket-a",
            {
                "uid": "custom-root-01",
                "allow_not_found": True,
            },
        )
    ]


def test_get_bucket_stats_propagates_unexpected_admin_runtime_errors(monkeypatch):
    service = BucketsService()
    account = _build_context()
    monkeypatch.setattr(s3_client, "list_buckets", lambda **kwargs: [{"name": "bucket-a"}])

    class BrokenAdmin:
        def get_bucket_info(self, *_args, **_kwargs):
            raise RuntimeError("bucket stats regression")

    monkeypatch.setattr(service, "_rgw_runtime_for_context", lambda *_args: BrokenAdmin())

    with pytest.raises(RuntimeError, match="bucket stats regression"):
        service.get_bucket_stats("bucket-a", account, with_stats=True)


def test_list_buckets_prefers_quota_max_size_bytes_when_both_units_are_present(monkeypatch):
    service = BucketsService()
    account = _build_context()
    monkeypatch.setattr(s3_client, "list_buckets", lambda **kwargs: [{"name": "bucket-a"}])

    max_size_bytes = 10 * 1024 * 1024 * 1024
    max_size_kb = max_size_bytes // 1024

    monkeypatch.setattr(
        service,
        "_admin_bucket_list",
        lambda *args, **kwargs: [
            {
                "bucket": "bucket-a",
                "usage": {"rgw.main": {"size_actual": 2048, "num_objects": 5}},
                "bucket_quota": {
                    "max_size": max_size_bytes,
                    "max_size_kb": max_size_kb,
                    "max_objects": 10,
                },
            }
        ],
    )

    buckets = service.list_buckets(account, with_stats=True)

    assert len(buckets) == 1
    assert buckets[0].quota_max_size_bytes == max_size_bytes
    assert buckets[0].quota_max_size_bytes != max_size_bytes * 1024


def test_list_buckets_ignores_disabled_bucket_quota(monkeypatch):
    service = BucketsService()
    account = _build_context()
    monkeypatch.setattr(s3_client, "list_buckets", lambda **kwargs: [{"name": "bucket-a"}])
    monkeypatch.setattr(
        service,
        "_admin_bucket_list",
        lambda *args, **kwargs: [
            {
                "bucket": "bucket-a",
                "bucket_quota": {
                    "enabled": False,
                    "max_size": 4096,
                    "max_objects": 10,
                },
            }
        ],
    )

    buckets = service.list_buckets(account, with_stats=True)

    assert buckets[0].quota_max_size_bytes is None
    assert buckets[0].quota_max_objects is None


def test_list_buckets_versioning_only_avoids_bundle_properties(monkeypatch):
    service = BucketsService()
    account = _build_context()
    monkeypatch.setattr(s3_client, "list_buckets", lambda **kwargs: [{"name": "bucket-a"}])

    calls = {"versioning": 0}

    monkeypatch.setattr(service, "_admin_bucket_list", lambda *args, **kwargs: [])

    def fake_get_versioning(bucket_name, *_args, **_kwargs):
        assert bucket_name == "bucket-a"
        calls["versioning"] += 1
        return "Enabled"

    monkeypatch.setattr(service.configuration, "get_bucket_versioning_status", fake_get_versioning)
    monkeypatch.setattr(
        service.configuration,
        "get_bucket_properties",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("get_bucket_properties should not be called")),
    )
    monkeypatch.setattr(
        service.configuration,
        "get_lifecycle",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("get_lifecycle should not be called")),
    )
    monkeypatch.setattr(
        service.configuration,
        "get_bucket_cors",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("get_bucket_cors should not be called")),
    )

    buckets = service.list_buckets(account, include={"versioning"}, with_stats=False)

    assert calls["versioning"] == 1
    assert buckets[0].features is not None
    assert buckets[0].features["versioning"].state == "Enabled"


def test_list_buckets_multiple_prop_features_use_bundle_properties(monkeypatch):
    service = BucketsService()
    account = _build_context()
    monkeypatch.setattr(s3_client, "list_buckets", lambda **kwargs: [{"name": "bucket-a"}])
    monkeypatch.setattr(service, "_admin_bucket_list", lambda *args, **kwargs: [])

    calls = {"properties": 0}

    def fake_get_properties(bucket_name, *_args, **_kwargs):
        assert bucket_name == "bucket-a"
        calls["properties"] += 1
        return BucketProperties(
            versioning_status="Enabled",
            object_lock=None,
            public_access_block=None,
            lifecycle_rules=[],
            cors_rules=[],
        )

    monkeypatch.setattr(service.configuration, "get_bucket_properties", fake_get_properties)
    monkeypatch.setattr(
        service.configuration,
        "get_bucket_versioning_status",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("dedicated versioning API should not be called")),
    )
    monkeypatch.setattr(
        service.configuration,
        "get_bucket_cors",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("dedicated cors API should not be called")),
    )

    buckets = service.list_buckets(account, include={"versioning", "cors"}, with_stats=False)

    assert calls["properties"] == 1
    assert buckets[0].features is not None
    assert buckets[0].features["versioning"].state == "Enabled"
    assert buckets[0].features["cors"].state == "Not set"


def test_list_buckets_only_enriches_requested_manager_features(monkeypatch):
    service = BucketsService()
    account = _build_context()
    monkeypatch.setattr(
        s3_client,
        "list_buckets",
        lambda **kwargs: [{"name": "bucket-a"}, {"name": "bucket-b"}],
    )

    def get_tags(bucket_name, _context):
        if bucket_name == "bucket-b":
            raise S3OperationError("GetBucketTagging failed")
        return [BucketTag(key="env", value="test")]

    def unexpected_read(*_args, **_kwargs):
        raise AssertionError("Unrequested configuration must not be fetched")

    monkeypatch.setattr(service.configuration, "get_bucket_tags", get_tags)
    monkeypatch.setattr(service.configuration, "get_policy", lambda *_args: {"Statement": []})
    monkeypatch.setattr(service.configuration, "get_bucket_encryption", unexpected_read)
    monkeypatch.setattr(service.configuration, "get_bucket_website", unexpected_read)
    monkeypatch.setattr(service.configuration, "get_bucket_properties", unexpected_read)

    buckets = service.list_buckets(
        account,
        include={"tags", "bucket_policy", "server_side_encryption", "website_index_document", "unknown"},
        with_stats=False,
    )

    assert [bucket.name for bucket in buckets] == ["bucket-a", "bucket-b"]
    assert buckets[0].tags == [BucketTag(key="env", value="test")]
    assert buckets[1].tags == []
    for bucket in buckets:
        assert set(bucket.features) == {"bucket_policy"}
        assert bucket.features["bucket_policy"].state == "Configured"


def test_list_buckets_notifications_feature_statuses(monkeypatch):
    service = BucketsService()
    account = _build_context()
    monkeypatch.setattr(
        s3_client,
        "list_buckets",
        lambda **kwargs: [{"name": "bucket-configured"}, {"name": "bucket-empty"}, {"name": "bucket-failing"}],
    )
    monkeypatch.setattr(service, "_admin_bucket_list", lambda *args, **kwargs: [])

    def fake_get_notifications(bucket_name, *_args, **_kwargs):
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
        if bucket_name == "bucket-empty":
            return BucketNotificationConfiguration(configuration={"TopicConfigurations": [], "QueueConfigurations": [{}]})
        raise S3OperationError("GetBucketNotificationConfiguration failed")

    monkeypatch.setattr(service.configuration, "get_bucket_notifications", fake_get_notifications)

    buckets = service.list_buckets(account, include={"notifications"}, with_stats=False)
    features = {bucket.name: bucket.features["notifications"] for bucket in buckets if bucket.features}

    assert features["bucket-configured"].state == "Configured"
    assert features["bucket-configured"].tone == "active"
    assert features["bucket-empty"].state == "Not set"
    assert features["bucket-empty"].tone == "inactive"
    assert features["bucket-failing"].state == "Unavailable"
    assert features["bucket-failing"].tone == "unknown"


def test_list_buckets_notifications_propagates_unexpected_runtime_error(monkeypatch):
    service = BucketsService()
    account = _build_context()
    monkeypatch.setattr(s3_client, "list_buckets", lambda **kwargs: [{"name": "bucket-failing"}])
    monkeypatch.setattr(service, "_admin_bucket_list", lambda *args, **kwargs: [])

    def fail_unexpectedly(*_args, **_kwargs):
        raise RuntimeError("unexpected notification enrichment regression")

    monkeypatch.setattr(
        service.configuration,
        "get_bucket_notifications",
        fail_unexpectedly,
    )

    with pytest.raises(RuntimeError, match="unexpected notification enrichment regression"):
        service.list_buckets(account, include={"notifications"}, with_stats=False)


def test_list_buckets_notifications_unavailable_when_sns_disabled(monkeypatch):
    service = BucketsService()
    account = _build_context()
    account.storage_endpoint = StorageEndpoint(
        name="Ceph no SNS",
        endpoint_url="http://127.0.0.1:9000",
        provider="ceph",
        region=None,
        features=persisted_endpoint_features("features:\n  sns:\n    enabled: false\n"),
    )
    monkeypatch.setattr(s3_client, "list_buckets", lambda **kwargs: [{"name": "bucket-a"}])
    monkeypatch.setattr(service, "_admin_bucket_list", lambda *args, **kwargs: [])

    calls = {"notifications": 0}

    def fake_get_notifications(*_args, **_kwargs):
        calls["notifications"] += 1
        raise AssertionError("notifications must not be fetched when SNS is disabled")

    monkeypatch.setattr(service.configuration, "get_bucket_notifications", fake_get_notifications)

    buckets = service.list_buckets(account, include={"notifications"}, with_stats=False)

    assert calls["notifications"] == 0
    assert buckets[0].features is not None
    assert buckets[0].features["notifications"].state == "Unavailable"
    assert buckets[0].features["notifications"].tone == "unknown"


def test_set_bucket_quota_calls_single_scope_without_user_lookup(monkeypatch):
    service = BucketQuotaService()
    account = S3Account(
        name="quota-owner",
        rgw_account_id="RGW00000000000000001",
        rgw_user_uid="quota-root-01",
    )
    context = _context_from_account(account)

    captured: dict = {}

    class FakeRGWAdmin:
        def get_user(self, *args, **kwargs):
            raise AssertionError("set_bucket_quota must not perform fallback user lookups")

        def set_bucket_quota(self, **kwargs):
            captured.update(kwargs)
            return {"ok": True}

    monkeypatch.setattr(service, "_rgw_bucket_quota_admin_for_context", lambda *_: FakeRGWAdmin())

    service.set_bucket_quota(
        "bucket-a",
        context,
        BucketQuotaUpdate(enabled=True, max_size_gb=10, max_size_unit="GiB", max_objects=1000),
    )

    assert captured["bucket"] == "bucket-a"
    assert captured["tenant"] is None
    assert captured["uid"] == "quota-root-01"
    assert captured["max_size_bytes"] == 10 * 1024 * 1024 * 1024
    assert captured["max_objects"] == 1000
    assert captured["enabled"] is True
    assert "account_id" not in captured


def test_set_bucket_quota_uses_injected_rgw_admin_client(monkeypatch):
    service = BucketQuotaService()
    account = S3Account(
        name="quota-owner-account",
        rgw_account_id="RGW00000000000000009",
        rgw_user_uid="quota-root-09",
    )
    context = _context_from_account(account)
    captured: dict = {}

    class FakeRGWAdmin:
        def set_bucket_quota(self, **kwargs):
            captured.update(kwargs)
            return {"ok": True}

    monkeypatch.setattr(
        service,
        "_rgw_bucket_quota_admin_for_context",
        lambda *_: (_ for _ in ()).throw(AssertionError("injected rgw_admin must be used")),
    )

    service.set_bucket_quota(
        "bucket-b",
        context,
        BucketQuotaUpdate(enabled=True, max_size_gb=5, max_size_unit="GiB"),
        rgw_admin=FakeRGWAdmin(),
    )

    assert captured["bucket"] == "bucket-b"
    assert captured["uid"] == "quota-root-09"
    assert captured["tenant"] is None


def test_set_bucket_quota_uses_endpoint_admin_credentials(monkeypatch):
    service = BucketQuotaService()
    account = S3Account(
        name="quota-owner-account",
        rgw_account_id="RGW00000000000000009",
        rgw_user_uid="quota-root-09",
    )
    account.storage_endpoint = StorageEndpoint(
        name="Ceph endpoint",
        endpoint_url="https://s3.example.test",
        provider="ceph",
        admin_access_key="endpoint-admin-ak",
        admin_secret_key="endpoint-admin-sk",
        service_identities=[service_identity("ceph_admin", "ceph-admin-ak", "ceph-admin-sk")],
        features=persisted_endpoint_features('{"features":{"admin":{"enabled":true,"endpoint":"https://admin.example.test"}}}'),
    )
    context = _context_from_account(account)
    captured: dict = {}

    class FakeRGWAdmin:
        def set_bucket_quota(self, **kwargs):
            captured["quota"] = kwargs
            return {"ok": True}

    def fake_get_endpoint_runtime_rgw_client(endpoint):
        captured["client"] = {
            "access_key": endpoint.admin_access_key,
            "secret_key": endpoint.admin_secret_key,
        }
        return FakeRGWAdmin()

    monkeypatch.setattr(
        "app.services.bucket_quota_service.get_endpoint_admin_rgw_client",
        fake_get_endpoint_runtime_rgw_client,
    )

    service.set_bucket_quota(
        "bucket-b",
        context,
        BucketQuotaUpdate(enabled=True, max_size_gb=5, max_size_unit="GiB"),
    )

    assert captured["client"]["access_key"] == "endpoint-admin-ak"
    assert captured["client"]["secret_key"] == "endpoint-admin-sk"
    assert captured["client"]["access_key"] != "ceph-admin-ak"
    assert captured["quota"]["bucket"] == "bucket-b"
    assert captured["quota"]["uid"] == "quota-root-09"


def test_set_bucket_quota_raises_when_rgw_reports_not_found(monkeypatch):
    service = BucketQuotaService()
    account = S3Account(
        name="quota-owner-account",
        rgw_account_id="RGW00000000000000009",
        rgw_user_uid="quota-root-09",
    )
    context = _context_from_account(account)

    class FakeRGWAdmin:
        def set_bucket_quota(self, **kwargs):
            return {"not_found": True}

    monkeypatch.setattr(service, "_rgw_bucket_quota_admin_for_context", lambda *_: FakeRGWAdmin())

    with pytest.raises(BucketQuotaOperationError, match="not found"):
        service.set_bucket_quota(
            "bucket-b",
            context,
            BucketQuotaUpdate(enabled=True, max_size_gb=5, max_size_unit="GiB"),
        )


def test_set_bucket_quota_propagates_unexpected_runtime_failure():
    service = BucketQuotaService()
    account = S3Account(
        name="quota-owner-account",
        rgw_account_id="RGW00000000000000009",
        rgw_user_uid="quota-root-09",
    )
    context = _context_from_account(account)

    class BrokenRGWAdmin:
        def set_bucket_quota(self, **_kwargs):
            raise RuntimeError("unexpected quota client bug")

    with pytest.raises(RuntimeError, match="unexpected quota client bug"):
        service.set_bucket_quota(
            "bucket-b",
            context,
            BucketQuotaUpdate(enabled=True, max_objects=5),
            rgw_admin=BrokenRGWAdmin(),
        )


def test_set_bucket_quota_uses_explicit_disable_state(monkeypatch):
    service = BucketQuotaService()
    account = S3Account(
        name="quota-owner-account",
        rgw_account_id="RGW00000000000000009",
        rgw_user_uid="quota-root-09",
    )
    context = _context_from_account(account)
    captured: dict = {}

    class FakeRGWAdmin:
        def set_bucket_quota(self, **kwargs):
            captured.update(kwargs)
            return {"ok": True}

    service.set_bucket_quota(
        "bucket-b",
        context,
        BucketQuotaUpdate(enabled=False),
        rgw_admin=FakeRGWAdmin(),
    )

    assert captured["enabled"] is False
    assert captured["max_size_bytes"] is None
    assert captured["max_objects"] is None

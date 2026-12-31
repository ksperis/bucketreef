# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.db import (
    QuotaUsageDaily,
    QuotaUsageHourly,
    S3Account,
    S3Connection,
    S3User,
    StorageEndpoint,
    User,
)
from app.core.domain_enums import UserRole
from app.main import app
from app.services.access_context_contracts import AccountCapabilities, ManagerSessionPrincipal
from app.models.app_settings import AppSettings
from app.models.feature_policy import FeaturePolicy
from app.models.session import SessionCapabilities

from app.routers import dependencies
from app.routers.dependencies_internal import feature_gates
from app.routers.manager import stats as manager_stats_router
from app.services.rgw_admin import RGWAdminError
from app.services import app_settings_service, usage_history_service
from app.services.s3_client import S3OperationError
from app.services.s3_execution_context import S3ExecutionContext
from app.services.traffic_service import TrafficWindow
from tests.execution_context_factory import make_s3_execution_context
from tests.service_identity_helpers import service_identity
from tests.storage_endpoint_features import persisted_endpoint_features


def _request(path: str):
    return SimpleNamespace(url=SimpleNamespace(path=path), headers={}, state=SimpleNamespace())


def _ceph_endpoint(name: str) -> StorageEndpoint:
    endpoint = StorageEndpoint(
        name=name,
        endpoint_url=f"https://{name}.example.test",
        provider="ceph",
        service_identities=[
            service_identity("runtime", "RUNTIME-AK", "RUNTIME-SK"),
            service_identity("supervision", "SUP-AK", "SUP-SK"),
        ],
        features=persisted_endpoint_features("features:\n"
            "  admin:\n"
            "    enabled: true\n"
            "  metrics:\n"
            "    enabled: true\n"
            "  usage:\n"
            "    enabled: true\n"),
    )

    return endpoint


def _usage_history_settings(enabled: bool) -> AppSettings:
    settings = AppSettings()
    settings.general.usage_history_enabled = enabled
    return settings


def test_manager_endpoint_health_without_endpoint_returns_complete_empty_payload(
    db_session,
    monkeypatch,
) -> None:
    app_settings = AppSettings()
    app_settings.general.endpoint_status_enabled = True
    monkeypatch.setattr(manager_stats_router, "load_app_settings_for_db", lambda _db: app_settings)
    monkeypatch.setattr(manager_stats_router.settings, "healthcheck_interval_seconds", 45)

    context = S3ExecutionContext(
        context_id="conn-no-endpoint",
        context_kind="connection",
        name="connection without endpoint",
        access_key="access",
        secret_key="secret",
    )

    payload = manager_stats_router.endpoint_health_overview(context=context, db=db_session)

    assert payload.stale_after_seconds == 90
    assert payload.endpoint_count == 0
    assert payload.up_count == 0
    assert payload.degraded_count == 0
    assert payload.down_count == 0
    assert payload.unknown_count == 0
    assert payload.endpoints == []
    assert payload.incidents == []


@pytest.mark.parametrize(
    "dependency",
    [
        dependencies.require_storage_metrics_capable_manager,
        dependencies.require_usage_logs_capable_manager,
    ],
)
@pytest.mark.parametrize(
    "actor",
    [
        User(
            email="rgw-metrics-user@example.com",
            hashed_password="x",
            is_active=True,
            role=UserRole.UI_USER.value,
        ),
        User(
            email="rgw-metrics-root@example.com",
            hashed_password="x",
            is_active=True,
            role=UserRole.UI_ADMIN.value,
        ),
        ManagerSessionPrincipal(
            session_id="rgw-metrics-session",
            access_key="AK",
            secret_key="SK",
            actor_type="s3_key",
            account_id="rgw-metrics",
            account_name="RGW metrics",
            user_uid=None,
            capabilities=SessionCapabilities(can_manage_buckets=True, can_view_traffic=True),
        ),
    ],
)
def test_manager_rgw_metrics_kill_switch_blocks_every_actor(monkeypatch, db_session, dependency, actor):
    settings = AppSettings()
    settings.manager.feature_policies.rgw_usage_metrics = FeaturePolicy.DISABLED
    monkeypatch.setattr(app_settings_service, "load_app_settings_for_db", lambda _db: settings)

    with pytest.raises(HTTPException) as exc:
        dependency(
            context=make_s3_execution_context(
                can_manage_buckets=True,
                context_kind="session" if isinstance(actor, ManagerSessionPrincipal) else "account",
                name="rgw-metrics-disabled",
                rgw_account_id="rgw-metrics-disabled",
                rgw_user_uid="rgw-metrics-disabled-admin",
            ),
            actor=actor,
            db=db_session,
        )

    assert exc.value.status_code == 403
    assert str(exc.value.detail) == "RGW traffic and usage metrics are disabled"


@pytest.mark.parametrize(
    "dependency",
    [
        dependencies.require_storage_metrics_capable_manager,
        dependencies.require_usage_logs_capable_manager,
    ],
)
def test_manager_rgw_metrics_honor_s3_user_override(monkeypatch, db_session, dependency):
    settings = AppSettings()
    settings.manager.feature_policies.rgw_usage_metrics = FeaturePolicy.TARGETED
    monkeypatch.setattr(app_settings_service, "load_app_settings_for_db", lambda _db: settings)
    monkeypatch.setattr(feature_gates, "has_supervision_credentials", lambda _context: True)
    endpoint = _ceph_endpoint("s3-user-metrics-policy")
    s3_user = S3User(
        name="Metrics policy user",
        rgw_user_uid="metrics-policy-user",
        rgw_access_key="AK-S3U-METRICS",
        rgw_secret_key="SK-S3U-METRICS",
        storage_endpoint=endpoint,
        feature_overrides={"rgw_usage_metrics": False},
    )
    actor = User(
        email="s3-user-metrics-policy@example.com",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_ADMIN.value,
    )
    db_session.add_all([endpoint, s3_user, actor])
    db_session.commit()
    context = S3ExecutionContext.from_s3_user(
        s3_user,
        manager_capabilities=AccountCapabilities(can_manage_buckets=True),
    )

    with pytest.raises(HTTPException) as exc:
        dependency(context=context, actor=actor, db=db_session)
    assert exc.value.status_code == 403
    assert str(exc.value.detail) == "RGW traffic and usage metrics are disabled"

    s3_user.feature_overrides = {"rgw_usage_metrics": True}
    db_session.commit()

    assert dependency(context=context, actor=actor, db=db_session) is actor


@pytest.mark.parametrize(
    "dependency",
    [
        dependencies.require_storage_metrics_capable_manager,
        dependencies.require_usage_logs_capable_manager,
    ],
)
def test_manager_rgw_metrics_ignore_bucket_composition_kill_switch(monkeypatch, db_session, dependency):
    settings = AppSettings()
    settings.general.project_feature_policies.bucket_usage_stats = FeaturePolicy.DISABLED
    settings.manager.feature_policies.rgw_usage_metrics = FeaturePolicy.DEFAULT_ON
    monkeypatch.setattr(app_settings_service, "load_app_settings_for_db", lambda _db: settings)
    monkeypatch.setattr(feature_gates, "has_supervision_credentials", lambda account: True)
    actor = User(
        email="rgw-metrics-independent@example.com",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_ADMIN.value,
    )

    assert (
        dependency(
            context=make_s3_execution_context(
                can_manage_buckets=True,
                name="rgw-metrics-enabled",
                rgw_account_id="rgw-metrics-enabled",
                rgw_user_uid="rgw-metrics-enabled-admin",
            ),
            actor=actor,
            db=db_session,
        )
        is actor
    )


def test_manager_stats_overview_uses_persisted_connection_identity_without_gate_mutation(
    db_session,
    monkeypatch,
):
    user = User(
        email="manager-stats-conn@example.com",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_USER.value,
    )
    endpoint = _ceph_endpoint("ceph-stats-overview")
    connection = S3Connection(
        created_by=user,
        name="metrics-connection",
        access_manager=True,
        access_browser=True,
        storage_endpoint=endpoint,
        rgw_account_id="RGW00000000000000011",
        rgw_user_uid="reporting",
        rgw_tenant="rgw_account",
        capabilities={"can_manage_iam": False},
        access_key_id="AK-CONN-STATS",
        secret_access_key="SK-CONN-STATS",
    )
    db_session.add_all([user, endpoint, connection])
    db_session.commit()
    db_session.refresh(user)
    db_session.refresh(connection)

    account = dependencies.get_s3_execution_context(
        request=_request("/api/manager/stats/overview"),
        context_ref=f"conn-{connection.id}",
        actor=user,
        db=db_session,
    )
    assert account.rgw_account_id == "RGW00000000000000011"
    assert account.rgw_user_uid == "reporting"
    assert account.rgw_tenant == "rgw_account"

    monkeypatch.setattr(
        feature_gates.ConnectionIdentityService,
        "resolve_metrics_identity",
        lambda _service, _connection: SimpleNamespace(
            eligible=True,
            reason=None,
            metrics_enabled=True,
            usage_enabled=True,
            rgw_account_id="RGW00000000000000999",
            rgw_user_uid="different-user",
            rgw_tenant="different-tenant",
        ),
    )
    dependencies.require_storage_metrics_capable_manager(context=account, actor=user, db=db_session)
    assert account.rgw_account_id == "RGW00000000000000011"
    assert account.rgw_user_uid == "reporting"
    assert account.rgw_tenant == "rgw_account"

    class _FakeBucketsService:
        def list_buckets(self, target_account):
            assert target_account.rgw_account_id == "RGW00000000000000011"
            assert target_account.rgw_user_uid == "reporting"
            assert target_account.rgw_tenant == "rgw_account"
            return [SimpleNamespace(name="bucket-a", used_bytes=2048, object_count=5)]

    payload = manager_stats_router.account_stats(context=account, bucket_service=_FakeBucketsService(), _={})
    assert payload.total_buckets == 1
    assert payload.total_bytes == 2048
    assert payload.total_objects == 5


def test_manager_metrics_gate_dynamically_populates_connection_without_persisted_identity(
    db_session,
    monkeypatch,
):
    user = User(
        email="manager-stats-dynamic@example.com",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_USER.value,
    )
    endpoint = _ceph_endpoint("ceph-stats-dynamic")
    connection = S3Connection(
        created_by=user,
        name="dynamic-metrics-connection",
        access_manager=True,
        access_browser=True,
        storage_endpoint=endpoint,
        capabilities={"can_manage_iam": False},
        access_key_id="AK-CONN-DYNAMIC",
        secret_access_key="SK-CONN-DYNAMIC",
    )
    db_session.add_all([user, endpoint, connection])
    db_session.commit()
    db_session.refresh(connection)
    context = S3ExecutionContext.from_connection(
        connection,
        manager_capabilities=AccountCapabilities(can_manage_buckets=True),
    )
    assert context.rgw_account_id is None
    assert context.rgw_user_uid is None
    assert context.rgw_tenant is None

    monkeypatch.setattr(
        feature_gates.ConnectionIdentityService,
        "resolve_metrics_identity",
        lambda _service, _connection: SimpleNamespace(
            eligible=True,
            reason=None,
            metrics_enabled=True,
            usage_enabled=True,
            rgw_account_id="RGW00000000000000012",
            rgw_user_uid="dynamic-root",
            rgw_tenant="dynamic_tenant",
        ),
    )

    assert (
        dependencies.require_storage_metrics_capable_manager(
            context=context,
            actor=user,
            db=db_session,
        )
        is user
    )
    assert context.rgw_account_id == "RGW00000000000000012"
    assert context.rgw_user_uid == "dynamic-root"
    assert context.rgw_tenant == "dynamic_tenant"


def test_manager_stats_overview_sanitizes_bucket_error_details():
    account = make_s3_execution_context(
        can_manage_buckets=True,
        name="stats-error-account",
        rgw_account_id="rgw-stats-error",
        rgw_user_uid="rgw-stats-error-admin",
    )

    class _LeakyBucketsService:
        def list_buckets(self, target_account):
            raise S3OperationError(
                "GET https://rgw.internal.local/admin?X-Amz-Signature=abcdef "
                "failed with access_key=AKIAIOSFODNN7EXAMPLE and secret_key=top-secret"
            )

    with pytest.raises(HTTPException) as exc:
        manager_stats_router.account_stats(context=account, bucket_service=_LeakyBucketsService(), _={})

    detail = str(exc.value.detail)
    assert exc.value.status_code == 502
    assert detail.startswith("Unable to fetch buckets:")
    assert "<redacted-url>" in detail
    assert "access_key=<redacted>" in detail
    assert "secret_key=<redacted>" in detail
    assert "rgw.internal.local" not in detail
    assert "AKIAIOSFODNN7EXAMPLE" not in detail
    assert "top-secret" not in detail


def test_manager_stats_overview_does_not_translate_unexpected_value_errors():
    account = make_s3_execution_context(
        can_manage_buckets=True,
        name="stats-error-account",
        rgw_account_id="rgw-stats-error",
        rgw_user_uid="rgw-stats-error-admin",
    )

    class _BrokenBucketsService:
        def list_buckets(self, target_account):
            raise ValueError("unexpected bucket projection error")

    with pytest.raises(ValueError, match="unexpected bucket projection error"):
        manager_stats_router.account_stats(context=account, bucket_service=_BrokenBucketsService(), _={})


def test_manager_stats_overview_does_not_mask_unexpected_runtime_errors():
    account = make_s3_execution_context(
        can_manage_buckets=True,
        name="stats-runtime-error-account",
        rgw_account_id="rgw-stats-runtime-error",
        rgw_user_uid="rgw-stats-runtime-error-admin",
    )

    class _BrokenBucketsService:
        def list_buckets(self, target_account):
            raise RuntimeError("unexpected bucket listing regression")

    with pytest.raises(RuntimeError, match="unexpected bucket listing regression"):
        manager_stats_router.account_stats(context=account, bucket_service=_BrokenBucketsService(), _={})


def test_manager_stats_traffic_allows_connection_with_resolved_identity(db_session, monkeypatch):
    user = User(
        email="manager-stats-conn-traffic@example.com",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_USER.value,
    )
    endpoint = _ceph_endpoint("ceph-stats-traffic")
    connection = S3Connection(
        created_by=user,
        name="traffic-connection",
        access_manager=True,
        access_browser=True,
        storage_endpoint=endpoint,
        rgw_user_uid="traffic",
        rgw_tenant="rgw_account",
        capabilities={"can_manage_iam": False},
        access_key_id="AK-CONN-TRAFFIC",
        secret_access_key="SK-CONN-TRAFFIC",
    )
    db_session.add_all([user, endpoint, connection])
    db_session.commit()
    db_session.refresh(user)
    db_session.refresh(connection)

    account = dependencies.get_s3_execution_context(
        request=_request("/api/manager/stats/traffic"),
        context_ref=f"conn-{connection.id}",
        actor=user,
        db=db_session,
    )
    dependencies.require_usage_logs_capable_manager(context=account, actor=user, db=db_session)
    assert account.rgw_user_uid == "traffic"
    assert account.rgw_tenant == "rgw_account"

    captured = {"uid": None}

    class _FakeTrafficService:
        def __init__(self, target_account):
            captured["uid"] = target_account.rgw_user_uid

        def get_traffic(self, window, bucket=None):
            return {
                "window": window.value,
                "bucket_filter": bucket,
                "series": [],
                "totals": {"bytes_in": 0, "bytes_out": 0, "ops": 0, "success_ops": 0, "success_rate": None},
                "bucket_rankings": [],
                "user_rankings": [],
                "request_breakdown": [],
                "category_breakdown": [],
                "start": "2026-01-01T00:00:00+00:00",
                "end": "2026-01-01T00:00:00+00:00",
                "resolution": "daily",
                "data_points": 0,
            }

    monkeypatch.setattr(manager_stats_router, "TrafficService", _FakeTrafficService)
    payload = manager_stats_router.account_traffic(
        window=TrafficWindow.WEEK,
        bucket=None,
        context=account,
        _={},
    )
    assert captured["uid"] == "traffic"
    assert payload.window == "week"
    assert payload.totals.ops == 0


def test_manager_stats_traffic_sanitizes_rgw_error_details(monkeypatch):
    account = S3Account(
        name="traffic-error-account",
        rgw_account_id="rgw-traffic-error",
        rgw_user_uid="rgw-traffic-error-admin",
        rgw_access_key="ak",
        rgw_secret_key="sk",
    )

    class _LeakyTrafficService:
        def __init__(self, target_account):
            pass

        def get_traffic(self, window, bucket=None):
            raise RGWAdminError(
                "RGW admin error 403 from https://rgw.internal.local/admin "
                "with token=secret-token and signature=abcdef"
            )

    monkeypatch.setattr(manager_stats_router, "TrafficService", _LeakyTrafficService)

    with pytest.raises(HTTPException) as exc:
        manager_stats_router.account_traffic(window=TrafficWindow.WEEK, bucket=None, context=account, _={})

    detail = str(exc.value.detail)
    assert exc.value.status_code == 502
    assert detail.startswith("Unable to fetch traffic logs:")
    assert "<redacted-url>" in detail
    assert "token=<redacted>" in detail
    assert "signature=<redacted>" in detail
    assert "rgw.internal.local" not in detail
    assert "secret-token" not in detail
    assert "abcdef" not in detail


def test_manager_stats_dependency_rejects_connection_without_resolved_identity(db_session, monkeypatch):
    user = User(
        email="manager-stats-conn-no-identity@example.com",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_USER.value,
    )
    endpoint = _ceph_endpoint("ceph-stats-identity-ko")
    connection = S3Connection(
        created_by=user,
        name="identity-ko-connection",
        access_manager=True,
        access_browser=True,
        storage_endpoint=endpoint,
        capabilities={"can_manage_iam": False},
        access_key_id="AK-CONN-NOID",
        secret_access_key="SK-CONN-NOID",
    )
    db_session.add_all([user, endpoint, connection])
    db_session.commit()
    db_session.refresh(user)
    db_session.refresh(connection)

    monkeypatch.setattr(
        "app.services.connection_identity_service.get_rgw_admin_client",
        lambda **kwargs: SimpleNamespace(get_user_by_access_key=lambda *args, **_kw: None),
    )

    account = dependencies.get_s3_execution_context(
        request=_request("/api/manager/stats/overview"),
        context_ref=f"conn-{connection.id}",
        actor=user,
        db=db_session,
    )
    with pytest.raises(HTTPException) as exc:
        dependencies.require_storage_metrics_capable_manager(context=account, actor=user, db=db_session)
    assert exc.value.status_code == 403
    assert "unable to resolve rgw identity" in str(exc.value.detail).lower()


def test_manager_usage_trends_falls_back_per_metric(db_session, monkeypatch):
    monkeypatch.setattr(manager_stats_router, "load_app_settings_for_db", lambda _db: _usage_history_settings(True))
    monkeypatch.setattr(
        manager_stats_router,
        "utcnow",
        lambda: datetime(2026, 6, 9, 12, 0, 0, tzinfo=UTC),
    )
    endpoint = _ceph_endpoint("ceph-usage-trends")
    account = S3Account(
        name="trend-account",
        rgw_account_id="trend-account",
        rgw_user_uid="trend-account-admin",
        rgw_access_key="ak",
        rgw_secret_key="sk",
        storage_endpoint=endpoint,
    )
    db_session.add_all([endpoint, account])
    db_session.commit()
    db_session.refresh(account)

    db_session.add_all(
        [
            QuotaUsageDaily(
                day=date(2026, 5, 10),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                last_used_bytes=100,
                last_used_objects=10,
                bucket_count=None,
                updated_at=datetime(2026, 5, 10, 12, 0, 0, tzinfo=UTC),
            ),
            QuotaUsageDaily(
                day=date(2026, 6, 2),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                last_used_bytes=200,
                last_used_objects=20,
                bucket_count=2,
                updated_at=datetime(2026, 6, 2, 12, 0, 0, tzinfo=UTC),
            ),
            QuotaUsageDaily(
                day=date(2026, 6, 8),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                last_used_bytes=300,
                last_used_objects=30,
                bucket_count=3,
                updated_at=datetime(2026, 6, 8, 12, 0, 0, tzinfo=UTC),
            ),
        ]
    )
    db_session.commit()

    payload = manager_stats_router.account_usage_trends(
        context=S3ExecutionContext.from_account(account), _={}, db=db_session
    )

    assert payload.storage is not None
    assert payload.storage.window == "month"
    assert payload.storage.used_bytes == 100
    assert payload.objects is not None
    assert payload.objects.window == "month"
    assert payload.objects.used_objects == 10
    assert payload.buckets is not None
    assert payload.buckets.window == "week"
    assert payload.buckets.bucket_count == 2


def test_manager_usage_trends_returns_empty_when_history_disabled(db_session, monkeypatch):
    monkeypatch.setattr(manager_stats_router, "load_app_settings_for_db", lambda _db: _usage_history_settings(False))
    endpoint = _ceph_endpoint("ceph-usage-trends-disabled")
    account = S3Account(
        name="trend-disabled-account",
        rgw_account_id="trend-disabled-account",
        rgw_user_uid="trend-disabled-account-admin",
        rgw_access_key="ak",
        rgw_secret_key="sk",
        storage_endpoint=endpoint,
    )
    db_session.add_all([endpoint, account])
    db_session.commit()

    payload = manager_stats_router.account_usage_trends(
        context=S3ExecutionContext.from_account(account), _={}, db=db_session
    )

    assert payload.model_dump(exclude_none=True) == {}


def test_manager_usage_trends_are_scoped_to_s3_user_subject(db_session, monkeypatch):
    monkeypatch.setattr(manager_stats_router, "load_app_settings_for_db", lambda _db: _usage_history_settings(True))
    monkeypatch.setattr(
        manager_stats_router,
        "utcnow",
        lambda: datetime(2026, 6, 9, 12, 0, 0, tzinfo=UTC),
    )
    endpoint = _ceph_endpoint("ceph-usage-trends-user")
    account = S3Account(
        name="account-subject",
        rgw_account_id="account-subject",
        rgw_user_uid="account-subject-admin",
        rgw_access_key="ak",
        rgw_secret_key="sk",
        storage_endpoint=endpoint,
    )
    s3_user = S3User(
        name="legacy-subject",
        rgw_user_uid="legacy-subject",
        rgw_access_key="uak",
        rgw_secret_key="usk",
        storage_endpoint=endpoint,
    )
    db_session.add_all([endpoint, account, s3_user])
    db_session.commit()
    db_session.refresh(s3_user)

    db_session.add_all(
        [
            QuotaUsageDaily(
                day=date(2026, 5, 10),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                last_used_bytes=999,
                last_used_objects=99,
                bucket_count=9,
                updated_at=datetime(2026, 5, 10, 12, 0, 0, tzinfo=UTC),
            ),
            QuotaUsageDaily(
                day=date(2026, 5, 10),
                storage_endpoint_id=endpoint.id,
                s3_user_id=s3_user.id,
                last_used_bytes=111,
                last_used_objects=11,
                bucket_count=1,
                updated_at=datetime(2026, 5, 10, 12, 0, 0, tzinfo=UTC),
            ),
        ]
    )
    db_session.commit()

    legacy_context = S3ExecutionContext.from_s3_user(s3_user)

    payload = manager_stats_router.account_usage_trends(context=legacy_context, _={}, db=db_session)

    assert payload.storage is not None
    assert payload.storage.used_bytes == 111
    assert payload.objects is not None
    assert payload.objects.used_objects == 11
    assert payload.buckets is not None
    assert payload.buckets.bucket_count == 1


def test_manager_usage_trends_return_empty_for_connection_context(db_session, monkeypatch):
    monkeypatch.setattr(manager_stats_router, "load_app_settings_for_db", lambda _db: _usage_history_settings(True))
    account = S3ExecutionContext(
        context_id="conn-1",
        context_kind="connection",
        name="connection-context",
        access_key="access",
        secret_key="secret",
        rgw_user_uid="resolved-user",
        storage_endpoint_id=1,
        s3_connection_id=1,
    )

    payload = manager_stats_router.account_usage_trends(context=account, _={}, db=db_session)

    assert payload.model_dump(exclude_none=True) == {}


def test_manager_usage_history_trends_are_scoped_to_account(db_session, monkeypatch):
    monkeypatch.setattr(manager_stats_router, "load_app_settings_for_db", lambda _db: _usage_history_settings(True))
    monkeypatch.setattr(
        usage_history_service,
        "utcnow",
        lambda: datetime(2026, 6, 9, 12, 0, 0, tzinfo=UTC),
    )
    endpoint = _ceph_endpoint("ceph-history-trends-account")
    account = S3Account(
        name="history-account",
        rgw_account_id="history-account",
        rgw_user_uid="history-account-admin",
        rgw_access_key="ak",
        rgw_secret_key="sk",
        storage_endpoint=endpoint,
    )
    other_account = S3Account(
        name="other-history-account",
        rgw_account_id="other-history-account",
        rgw_user_uid="other-history-account-admin",
        rgw_access_key="bk",
        rgw_secret_key="bs",
        storage_endpoint=endpoint,
    )
    db_session.add_all([endpoint, account, other_account])
    db_session.commit()

    db_session.add_all(
        [
            QuotaUsageHourly(
                hour_ts=datetime(2026, 6, 9, 10, 0, 0, tzinfo=UTC),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                used_bytes=1024,
                used_objects=10,
                bucket_count=1,
                usage_ratio_pct=10.0,
                collected_at=datetime(2026, 6, 9, 10, 5, 0, tzinfo=UTC),
            ),
            QuotaUsageHourly(
                hour_ts=datetime(2026, 6, 9, 11, 0, 0, tzinfo=UTC),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                used_bytes=2048,
                used_objects=20,
                bucket_count=2,
                usage_ratio_pct=20.0,
                collected_at=datetime(2026, 6, 9, 11, 5, 0, tzinfo=UTC),
            ),
            QuotaUsageHourly(
                hour_ts=datetime(2026, 6, 9, 11, 0, 0, tzinfo=UTC),
                storage_endpoint_id=endpoint.id,
                s3_account_id=other_account.id,
                used_bytes=8192,
                used_objects=80,
                bucket_count=8,
                usage_ratio_pct=80.0,
                collected_at=datetime(2026, 6, 9, 11, 10, 0, tzinfo=UTC),
            ),
        ]
    )
    db_session.commit()

    payload = manager_stats_router.account_usage_history_trends(
        window="day", context=S3ExecutionContext.from_account(account), _={}, db=db_session,
    )

    assert payload.available is True
    assert payload.granularity == "hourly"
    assert [point.used_bytes for point in payload.points] == [1024, 2048]
    assert payload.summary.subjects_count == 1
    assert payload.summary.latest_used_objects == 20
    assert payload.summary.max_usage_ratio_pct == 20.0


def test_manager_usage_history_trends_are_scoped_to_s3_user_subject(db_session, monkeypatch):
    monkeypatch.setattr(manager_stats_router, "load_app_settings_for_db", lambda _db: _usage_history_settings(True))
    monkeypatch.setattr(
        usage_history_service,
        "utcnow",
        lambda: datetime(2026, 6, 9, 12, 0, 0, tzinfo=UTC),
    )
    endpoint = _ceph_endpoint("ceph-history-trends-user")
    account = S3Account(
        name="account-subject",
        rgw_account_id="account-subject",
        rgw_user_uid="account-subject-admin",
        rgw_access_key="ak",
        rgw_secret_key="sk",
        storage_endpoint=endpoint,
    )
    s3_user = S3User(
        name="legacy-subject",
        rgw_user_uid="legacy-subject",
        rgw_access_key="uak",
        rgw_secret_key="usk",
        storage_endpoint=endpoint,
    )
    db_session.add_all([endpoint, account, s3_user])
    db_session.commit()
    db_session.refresh(s3_user)

    db_session.add_all(
        [
            QuotaUsageDaily(
                day=date(2026, 6, 8),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                last_used_bytes=999,
                last_used_objects=99,
                bucket_count=9,
                max_ratio_pct=90.0,
                samples_count=1,
                updated_at=datetime(2026, 6, 8, 12, 0, 0, tzinfo=UTC),
            ),
            QuotaUsageDaily(
                day=date(2026, 6, 8),
                storage_endpoint_id=endpoint.id,
                s3_user_id=s3_user.id,
                last_used_bytes=111,
                last_used_objects=11,
                bucket_count=1,
                max_ratio_pct=11.0,
                samples_count=2,
                updated_at=datetime(2026, 6, 8, 12, 5, 0, tzinfo=UTC),
            ),
        ]
    )
    db_session.commit()

    legacy_context = S3ExecutionContext.from_s3_user(s3_user)

    payload = manager_stats_router.account_usage_history_trends(window="month", context=legacy_context, _={}, db=db_session)

    assert payload.available is True
    assert payload.granularity == "daily"
    assert len(payload.points) == 1
    assert payload.points[0].used_bytes == 111
    assert payload.points[0].used_objects == 11
    assert payload.points[0].samples_count == 2
    assert payload.summary.subjects_count == 1


def test_manager_usage_history_trends_return_unavailable_for_connection_context(db_session, monkeypatch):
    monkeypatch.setattr(manager_stats_router, "load_app_settings_for_db", lambda _db: _usage_history_settings(True))
    account = S3ExecutionContext(
        context_id="conn-1",
        context_kind="connection",
        name="connection-context",
        access_key="access",
        secret_key="secret",
        rgw_user_uid="resolved-user",
        storage_endpoint_id=1,
        s3_connection_id=1,
    )

    payload = manager_stats_router.account_usage_history_trends(window="month", context=account, _={}, db=db_session)

    assert payload.available is False
    assert "private connection contexts" in (payload.unavailable_reason or "")
    assert payload.points == []


@pytest.mark.parametrize("registered_account", [False, True])
@pytest.mark.parametrize("route", ["usage-trends", "usage-history-trends"])
def test_manager_usage_trends_resolve_direct_session_history(
    client, db_session, monkeypatch, registered_account, route,
):
    settings = _usage_history_settings(True)
    monkeypatch.setattr(manager_stats_router, "load_app_settings_for_db", lambda _db: settings)
    now = datetime(2026, 6, 9, 12, tzinfo=UTC)
    monkeypatch.setattr(manager_stats_router, "utcnow", lambda: now)
    monkeypatch.setattr(usage_history_service, "utcnow", lambda: now)
    endpoint = _ceph_endpoint("ceph-session-trends")
    account = S3Account(
        name="stored-account",
        rgw_account_id="stored-account",
        rgw_user_uid="stored-account-admin",
        storage_endpoint=endpoint,
    )
    db_session.add_all([endpoint, account])
    db_session.flush()
    db_session.add(
        QuotaUsageDaily(
            day=date(2026, 6, 8),
            storage_endpoint_id=endpoint.id,
            s3_account_id=account.id,
            last_used_bytes=111,
            last_used_objects=11,
            bucket_count=1,
            samples_count=1,
            updated_at=datetime(2026, 6, 8, 12, tzinfo=UTC),
        ),
    )
    db_session.commit()
    actor = ManagerSessionPrincipal(
        session_id="usage-session",
        actor_type="s3_key",
        access_key="session-access-key",
        secret_key="session-secret-key",
        account_id=account.rgw_account_id if registered_account else "external-account",
        account_name="Session account",
        user_uid="session-user",
        capabilities=SessionCapabilities(
            can_manage_buckets=True,
            can_view_traffic=True,
            endpoint_url=endpoint.endpoint_url,
        ),
    )
    app.dependency_overrides[dependencies.get_current_actor] = lambda: actor

    response = client.get(f"/api/manager/stats/{route}")

    assert response.status_code == 200
    payload = response.json()
    if route == "usage-trends":
        if registered_account:
            assert payload["storage"]["used_bytes"] == 111
            assert payload["objects"]["used_objects"] == 11
        else:
            assert payload == {}
    else:
        assert payload["available"] is registered_account
        if registered_account:
            assert [point["used_bytes"] for point in payload["points"]] == [111]
            assert payload["summary"]["subjects_count"] == 1
        else:
            assert payload["points"] == []
            assert payload["unavailable_reason"] == "Usage history trends are unavailable for this context."

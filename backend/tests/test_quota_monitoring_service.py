# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from app.db import (
    QuotaAlertState,
    QuotaUsageDaily,
    QuotaUsageHourly,
    S3Account,
    S3User,
    StorageEndpoint,
    UiGroup,
    UiGroupS3Account,
    UiGroupS3User,
    User,
    UserNotification,
    UserS3Account,
    UserS3User,
    UserUiGroup,
    WebhookDelivery,
)
from app.core.domain_enums import ManagerAccountRole, PortalAccountRole, StorageProvider, UserRole
from app.models.app_settings import AppSettings
from app.models.webhook import WebhookEndpointPayload
from app.services import quota_monitoring_service
from app.services.quota_alert_email_service import QuotaAlertEmailService
from app.services.quota_alert_recipients_service import (
    QuotaAlertRecipientsService,
)
from app.services.quota_monitoring_service import QuotaMonitoringService
from app.services.rgw_admin import RGWAdminError
from app.services.quota_subject import SubjectContext
from app.services.webhook_catalog import QUOTA_THRESHOLD_EVENT_TYPE
from app.services.webhook_service import WebhookQueueError, WebhookService
from tests.db_transaction_test_utils import (
    fail_next_sqlite_statement_with_busy_snapshot,
    fail_next_transaction_commit,
)


class _FakeAdminClient:
    def __init__(self, *, usage_bytes: int, usage_objects: int, quota_bytes: int, quota_objects: int) -> None:
        self.usage_bytes = usage_bytes
        self.usage_objects = usage_objects
        self.quota_bytes = quota_bytes
        self.quota_objects = quota_objects
        self.bucket_calls: list[dict] = []

    def get_all_buckets(self, **kwargs):
        self.bucket_calls.append(kwargs)
        return {
            "buckets": [
                {
                    "name": "bucket-1",
                    "usage": {
                        "total_bytes": self.usage_bytes,
                        "total_objects": self.usage_objects,
                    },
                }
            ]
        }

    def get_account_quota(self, account_id: str):
        return self.quota_bytes, self.quota_objects

    def get_user_quota(self, uid: str):
        return self.quota_bytes, self.quota_objects


class _FakeMailer:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def send(self, *, recipients: list[str], subject: str, body: str) -> None:
        self.calls.append(
            {
                "recipients": list(recipients),
                "subject": subject,
                "body": body,
            }
        )


def _settings(*, quota_alerts_enabled: bool, usage_history_enabled: bool) -> AppSettings:
    settings = AppSettings()
    settings.general.quota_alerts_enabled = quota_alerts_enabled
    settings.general.usage_history_enabled = usage_history_enabled
    settings.quota_notifications.threshold_percent = 85
    settings.quota_notifications.include_subject_contact_email = False
    settings.quota_notifications.smtp_host = "smtp.example.test"
    settings.quota_notifications.smtp_from_email = "alerts@example.test"
    settings.quota_notifications.smtp_port = 587
    settings.quota_notifications.smtp_starttls = False
    settings.quota_notifications.smtp_timeout_seconds = 15
    return settings


def _seed_endpoint(db_session, *, name: str = "quota-endpoint") -> StorageEndpoint:
    endpoint = StorageEndpoint(
        name=name,
        endpoint_url="http://quota-rgw.local",
        provider=StorageProvider.CEPH.value,
        is_default=True,
    )
    db_session.add(endpoint)
    db_session.commit()
    db_session.refresh(endpoint)
    return endpoint


def _seed_account(db_session, endpoint: StorageEndpoint, *, name: str = "quota-account") -> S3Account:
    account = S3Account(
        name=name,
        rgw_account_id="RGW12345678901234567",
        rgw_user_uid="quota-account-admin",
        email="account-contact@example.test",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(account)
    db_session.commit()
    db_session.refresh(account)
    return account


def _seed_s3_user(db_session, endpoint: StorageEndpoint, *, name: str = "quota-s3-user") -> S3User:
    user = S3User(
        name=name,
        rgw_user_uid=f"{name}-uid",
        email="s3-user-contact@example.test",
        rgw_access_key=f"AK-{name}",
        rgw_secret_key=f"SK-{name}",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _seed_user(
    db_session,
    *,
    email: str,
    role: str = UserRole.UI_USER.value,
    is_active: bool = True,
    quota_alerts_enabled: bool = True,
    quota_alerts_global_watch: bool = False,
) -> User:
    user = User(
        email=email,
        hashed_password="x",
        role=role,
        is_active=is_active,
        quota_alerts_enabled=quota_alerts_enabled,
        quota_alerts_global_watch=quota_alerts_global_watch,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def test_quota_external_io_is_outside_transaction_and_busy_retries_only_db(
    db_session,
    monkeypatch,
):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint)
    recipient = _seed_user(db_session, email="busy-quota@example.test")
    db_session.add(
        UserS3Account(
            user_id=recipient.id,
            account_id=account.id,
            manager_role=None,
            portal_role=PortalAccountRole.PORTAL_MANAGER.value,
        )
    )
    db_session.commit()

    class BoundaryAdmin(_FakeAdminClient):
        def __init__(self) -> None:
            super().__init__(
                usage_bytes=90,
                usage_objects=90,
                quota_bytes=100,
                quota_objects=100,
            )
            self.usage_calls = 0
            self.quota_calls = 0

        def get_all_buckets(self, **kwargs):
            assert db_session.in_transaction() is False
            self.usage_calls += 1
            return super().get_all_buckets(**kwargs)

        def get_account_quota(self, account_id: str):
            assert db_session.in_transaction() is False
            self.quota_calls += 1
            return super().get_account_quota(account_id)

    class BoundaryMailer(_FakeMailer):
        def send(self, *, recipients: list[str], subject: str, body: str) -> None:
            assert db_session.in_transaction() is False
            super().send(recipients=recipients, subject=subject, body=body)

    fake_admin = BoundaryAdmin()
    fake_mailer = BoundaryMailer()
    monkeypatch.setattr(
        quota_monitoring_service,
        "load_app_settings_for_db",
        lambda _db: _settings(
            quota_alerts_enabled=True,
            usage_history_enabled=False,
        ),
    )
    monkeypatch.setattr(
        quota_monitoring_service.DataRetentionService,
        "purge_all",
        lambda _self: {},
    )
    monkeypatch.setattr(
        quota_monitoring_service,
        "get_supervision_rgw_client",
        lambda _endpoint: fake_admin,
    )
    monkeypatch.setattr(
        QuotaMonitoringService,
        "_resolve_runtime_client",
        lambda _self, _endpoint, _cache: fake_admin,
    )
    monkeypatch.setattr(
        QuotaAlertEmailService,
        "build_mailer",
        lambda _self, _notification_settings: (fake_mailer, None),
    )
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "INSERT INTO quota_alert_states",
    ) as matching_statements:
        result = QuotaMonitoringService(db_session).run_quota_alerts()

    assert result["alerts_triggered"] == 1
    assert result["alerts_sent"] == 1
    assert fake_admin.usage_calls == 1
    assert fake_admin.quota_calls == 1
    assert len(fake_mailer.calls) == 1
    assert len(matching_statements) == 2


def test_collect_usage_history_skips_when_both_features_disabled(db_session, monkeypatch):
    monkeypatch.setattr(quota_monitoring_service, "load_app_settings_for_db", lambda _db: _settings(quota_alerts_enabled=False, usage_history_enabled=False))
    monkeypatch.setattr(quota_monitoring_service.DataRetentionService, "purge_all", lambda self: {"retention": "ok"})

    service = QuotaMonitoringService(db_session)
    result = service.collect_usage_history()

    assert result["status"] == "skipped"
    assert result["reason"] == "Both quota alerts and usage history collection are disabled for this run."
    assert result["retention"] == {"retention": "ok"}


def test_usage_history_hourly_and_daily_upserts(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    _seed_account(db_session, endpoint)

    fake_admin = _FakeAdminClient(usage_bytes=50, usage_objects=5, quota_bytes=100, quota_objects=10)
    fixed_now = datetime(2026, 1, 10, 10, 5, 0, tzinfo=UTC)

    monkeypatch.setattr(quota_monitoring_service, "utcnow", lambda: fixed_now)
    monkeypatch.setattr(quota_monitoring_service, "load_app_settings_for_db", lambda _db: _settings(quota_alerts_enabled=False, usage_history_enabled=True))
    monkeypatch.setattr(quota_monitoring_service.DataRetentionService, "purge_all", lambda self: {})
    monkeypatch.setattr(quota_monitoring_service, "get_supervision_rgw_client", lambda endpoint: fake_admin)
    monkeypatch.setattr(QuotaMonitoringService, "_resolve_runtime_client", lambda self, endpoint, cache: fake_admin)
    monkeypatch.setattr(
        QuotaAlertRecipientsService,
        "load",
        lambda self: (_ for _ in ()).throw(
            AssertionError("History-only runs must not load alert recipients")
        ),
    )

    service = QuotaMonitoringService(db_session)
    first = service.collect_usage_history()
    second = service.collect_usage_history()

    assert first["history_hourly_upserts"] == 1
    assert first["history_daily_upserts"] == 1
    assert second["history_hourly_upserts"] == 1
    assert second["history_daily_upserts"] == 1

    assert db_session.scalar(sa.select(sa.func.count()).select_from(QuotaUsageHourly)) == 1
    assert db_session.scalar(sa.select(sa.func.count()).select_from(QuotaUsageDaily)) == 1
    daily = db_session.scalar(sa.select(QuotaUsageDaily))
    hourly = db_session.scalar(sa.select(QuotaUsageHourly))
    assert hourly is not None
    assert int(hourly.bucket_count) == 1
    assert daily is not None
    assert daily.samples_count == 2
    assert int(daily.last_used_bytes) == 50
    assert int(daily.bucket_count) == 1


def test_usage_history_rolls_back_when_final_commit_fails(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    _seed_account(db_session, endpoint)
    fake_admin = _FakeAdminClient(
        usage_bytes=50,
        usage_objects=5,
        quota_bytes=100,
        quota_objects=10,
    )
    fixed_now = datetime(2026, 1, 10, 10, 5, 0, tzinfo=UTC)
    monkeypatch.setattr(quota_monitoring_service, "utcnow", lambda: fixed_now)
    monkeypatch.setattr(
        quota_monitoring_service,
        "load_app_settings_for_db",
        lambda _db: _settings(quota_alerts_enabled=False, usage_history_enabled=True),
    )
    monkeypatch.setattr(
        quota_monitoring_service,
        "get_supervision_rgw_client",
        lambda endpoint: fake_admin,
    )
    monkeypatch.setattr(
        QuotaMonitoringService,
        "_resolve_runtime_client",
        lambda self, endpoint, cache: fake_admin,
    )
    monkeypatch.setattr(
        QuotaAlertRecipientsService,
        "load",
        lambda self: (_ for _ in ()).throw(
            AssertionError("History-only runs must not load alert recipients")
        ),
    )
    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            QuotaMonitoringService(db_session).collect_usage_history()

    assert db_session.scalar(sa.select(sa.func.count()).select_from(QuotaUsageHourly)) == 0
    assert db_session.scalar(sa.select(sa.func.count()).select_from(QuotaUsageDaily)) == 0


def test_quota_monitor_mode_does_not_persist_usage_history(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    _seed_account(db_session, endpoint)

    fake_admin = _FakeAdminClient(usage_bytes=90, usage_objects=9, quota_bytes=100, quota_objects=10)

    monkeypatch.setattr(quota_monitoring_service, "load_app_settings_for_db", lambda _db: _settings(quota_alerts_enabled=True, usage_history_enabled=True))
    monkeypatch.setattr(quota_monitoring_service.DataRetentionService, "purge_all", lambda self: {})
    monkeypatch.setattr(quota_monitoring_service, "get_supervision_rgw_client", lambda endpoint: fake_admin)
    monkeypatch.setattr(QuotaMonitoringService, "_resolve_runtime_client", lambda self, endpoint, cache: fake_admin)
    monkeypatch.setattr(
        QuotaAlertEmailService,
        "build_mailer",
        lambda self, notification_settings: (_FakeMailer(), None),
    )

    service = QuotaMonitoringService(db_session)
    result = service.run_quota_alerts()

    assert result["subjects_processed"] == 1
    assert result["history_hourly_upserts"] == 0
    assert result["history_daily_upserts"] == 0
    assert db_session.scalar(sa.select(sa.func.count()).select_from(QuotaUsageHourly)) == 0
    assert db_session.scalar(sa.select(sa.func.count()).select_from(QuotaUsageDaily)) == 0


def test_usage_history_prefers_supervision_client_and_keeps_quota_optional(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint)

    fake_supervision = _FakeAdminClient(usage_bytes=75, usage_objects=7, quota_bytes=0, quota_objects=0)
    fixed_now = datetime(2026, 1, 10, 11, 5, 0, tzinfo=UTC)
    seen: dict[str, int] = {}

    def resolve_supervision(endpoint_arg):
        seen["endpoint_id"] = endpoint_arg.id
        return fake_supervision

    monkeypatch.setattr(quota_monitoring_service, "utcnow", lambda: fixed_now)
    monkeypatch.setattr(quota_monitoring_service, "load_app_settings_for_db", lambda _db: _settings(quota_alerts_enabled=False, usage_history_enabled=True))
    monkeypatch.setattr(quota_monitoring_service.DataRetentionService, "purge_all", lambda self: {})
    monkeypatch.setattr(quota_monitoring_service, "get_supervision_rgw_client", resolve_supervision)
    monkeypatch.setattr(QuotaMonitoringService, "_resolve_runtime_client", lambda self, endpoint, cache: None)

    service = QuotaMonitoringService(db_session)
    result = service.collect_usage_history()

    assert seen["endpoint_id"] == endpoint.id
    assert result["subjects_processed"] == 1
    assert result["history_hourly_upserts"] == 1
    assert result["history_daily_upserts"] == 1
    assert result["errors"] == []
    assert result["warnings"] == [
        {
            "subject_type": "account",
            "subject_id": account.id,
            "warning": "Quota client unavailable for endpoint 'quota-endpoint'.",
        }
    ]
    hourly = db_session.scalar(sa.select(QuotaUsageHourly))
    assert hourly is not None
    assert int(hourly.used_bytes) == 75
    assert int(hourly.used_objects) == 7
    assert int(hourly.bucket_count) == 1
    assert hourly.quota_size_bytes is None
    assert hourly.usage_ratio_pct is None


def test_usage_history_skips_subject_when_supervision_client_is_unavailable(
    db_session,
    monkeypatch,
):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint)

    monkeypatch.setattr(
        quota_monitoring_service,
        "load_app_settings_for_db",
        lambda _db: _settings(quota_alerts_enabled=False, usage_history_enabled=True),
    )
    monkeypatch.setattr(
        quota_monitoring_service.DataRetentionService,
        "purge_all",
        lambda self: {},
    )
    monkeypatch.setattr(
        QuotaMonitoringService,
        "_resolve_usage_client",
        lambda self, endpoint, cache: None,
    )

    result = QuotaMonitoringService(db_session).collect_usage_history()

    assert result["subjects_processed"] == 0
    assert result["errors"] == [
        {
            "subject_type": "account",
            "subject_id": account.id,
            "error": "Usage client unavailable for endpoint 'quota-endpoint'.",
        }
    ]
    assert db_session.scalar(sa.select(sa.func.count()).select_from(QuotaUsageHourly)) == 0


def test_collect_usage_passes_explicit_tenant_to_supervision_client():
    fake_admin = _FakeAdminClient(
        usage_bytes=75,
        usage_objects=7,
        quota_bytes=0,
        quota_objects=0,
    )

    result = QuotaMonitoringService._collect_usage(
        object(),
        fake_admin,
        "tenant-root",
        "team_a",
    )

    assert result == (75, 7, 1)
    assert fake_admin.bucket_calls == [
        {"uid": "tenant-root", "tenant": "team_a", "with_stats": True}
    ]


def test_usage_client_does_not_fallback_to_admin_ops(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session, name="supervision-required")
    admin_calls = 0

    def unexpected_admin(*_args, **_kwargs):
        nonlocal admin_calls
        admin_calls += 1
        return _FakeAdminClient(usage_bytes=1, usage_objects=1, quota_bytes=1, quota_objects=1)

    monkeypatch.setattr(
        quota_monitoring_service,
        "get_supervision_rgw_client",
        lambda _endpoint: (_ for _ in ()).throw(ValueError("supervision missing")),
    )
    monkeypatch.setattr(QuotaMonitoringService, "_resolve_runtime_client", unexpected_admin)

    service = QuotaMonitoringService(db_session)
    assert service._resolve_usage_client(endpoint, {}) is None
    assert admin_calls == 0


def test_quota_client_uses_runtime_and_does_not_fallback_to_admin_ops(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session, name="runtime-required")
    admin_calls = 0

    def unexpected_admin(*_args, **_kwargs):
        nonlocal admin_calls
        admin_calls += 1
        return _FakeAdminClient(usage_bytes=1, usage_objects=1, quota_bytes=1, quota_objects=1)

    monkeypatch.setattr(
        quota_monitoring_service,
        "get_endpoint_runtime_rgw_client",
        lambda _endpoint: (_ for _ in ()).throw(ValueError("runtime missing")),
    )
    monkeypatch.setattr(
        quota_monitoring_service,
        "get_endpoint_admin_rgw_client",
        unexpected_admin,
        raising=False,
    )

    service = QuotaMonitoringService(db_session)
    assert service._resolve_runtime_client(endpoint, {}) is None
    assert admin_calls == 0


@pytest.mark.parametrize(
    "error",
    [
        ValueError("service identity missing"),
        RGWAdminError("RGW admin endpoint missing"),
    ],
)
def test_cached_quota_client_treats_expected_factory_errors_as_unavailable(
    db_session,
    error,
):
    endpoint = _seed_endpoint(db_session, name="expected-client-error")
    cache = {}

    def failing_factory(_endpoint):
        raise error

    assert QuotaMonitoringService._resolve_cached_client(
        endpoint,
        cache,
        failing_factory,
    ) is None
    assert cache == {endpoint.id: None}


def test_cached_quota_client_propagates_unexpected_factory_errors(db_session):
    endpoint = _seed_endpoint(db_session, name="unexpected-client-error")

    def failing_factory(_endpoint):
        raise TypeError("programming error")

    with pytest.raises(TypeError, match="programming error"):
        QuotaMonitoringService._resolve_cached_client(
            endpoint,
            {},
            failing_factory,
        )


def test_usage_collection_failure_does_not_block_remaining_subjects(
    db_session,
    monkeypatch,
):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint)
    s3_user = _seed_s3_user(db_session, endpoint)
    fake_admin = _FakeAdminClient(
        usage_bytes=25,
        usage_objects=2,
        quota_bytes=100,
        quota_objects=10,
    )

    def collect_usage(self, admin, usage_uid, tenant):  # noqa: ARG001
        if usage_uid == account.rgw_user_uid:
            raise RGWAdminError("account usage unavailable")
        assert tenant == s3_user.rgw_tenant
        return 25, 2, 1

    monkeypatch.setattr(
        quota_monitoring_service,
        "load_app_settings_for_db",
        lambda _db: _settings(
            quota_alerts_enabled=False,
            usage_history_enabled=True,
        ),
    )
    monkeypatch.setattr(
        quota_monitoring_service.DataRetentionService,
        "purge_all",
        lambda self: {},
    )
    monkeypatch.setattr(
        QuotaMonitoringService,
        "_resolve_usage_client",
        lambda self, endpoint, cache: fake_admin,
    )
    monkeypatch.setattr(
        QuotaMonitoringService,
        "_resolve_runtime_client",
        lambda self, endpoint, cache: fake_admin,
    )
    monkeypatch.setattr(QuotaMonitoringService, "_collect_usage", collect_usage)

    result = QuotaMonitoringService(db_session).collect_usage_history()

    assert result["subjects_total"] == 2
    assert result["subjects_processed"] == 1
    assert result["history_hourly_upserts"] == 1
    assert result["history_daily_upserts"] == 1
    assert result["errors"] == [
        {
            "subject_type": "account",
            "subject_id": account.id,
            "error": "Usage collection failed: account usage unavailable",
        }
    ]
    assert db_session.scalars(sa.select(QuotaUsageHourly)).one().s3_user_id == s3_user.id


def test_usage_collection_propagates_unexpected_errors(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    _seed_account(db_session, endpoint)
    fake_admin = _FakeAdminClient(
        usage_bytes=25,
        usage_objects=2,
        quota_bytes=100,
        quota_objects=10,
    )

    monkeypatch.setattr(
        quota_monitoring_service,
        "load_app_settings_for_db",
        lambda _db: _settings(
            quota_alerts_enabled=False,
            usage_history_enabled=True,
        ),
    )
    monkeypatch.setattr(
        QuotaMonitoringService,
        "_resolve_usage_client",
        lambda self, endpoint, cache: fake_admin,
    )
    monkeypatch.setattr(
        QuotaMonitoringService,
        "_collect_usage",
        lambda self, admin, usage_uid, tenant: (_ for _ in ()).throw(
            RuntimeError("programming error")
        ),
    )

    with pytest.raises(RuntimeError, match="programming error"):
        QuotaMonitoringService(db_session).collect_usage_history()


def test_quota_collection_failure_keeps_usage_history(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint)
    fake_admin = _FakeAdminClient(
        usage_bytes=25,
        usage_objects=2,
        quota_bytes=100,
        quota_objects=10,
    )

    monkeypatch.setattr(
        quota_monitoring_service,
        "load_app_settings_for_db",
        lambda _db: _settings(
            quota_alerts_enabled=False,
            usage_history_enabled=True,
        ),
    )
    monkeypatch.setattr(
        quota_monitoring_service.DataRetentionService,
        "purge_all",
        lambda self: {},
    )
    monkeypatch.setattr(
        QuotaMonitoringService,
        "_resolve_usage_client",
        lambda self, endpoint, cache: fake_admin,
    )
    monkeypatch.setattr(
        QuotaMonitoringService,
        "_resolve_runtime_client",
        lambda self, endpoint, cache: fake_admin,
    )
    monkeypatch.setattr(
        QuotaMonitoringService,
        "_collect_quota",
        lambda self, client, subject: (_ for _ in ()).throw(
            RGWAdminError("account quota unavailable")
        ),
    )

    result = QuotaMonitoringService(db_session).collect_usage_history()

    assert result["subjects_processed"] == 1
    assert result["history_hourly_upserts"] == 1
    assert result["history_daily_upserts"] == 1
    assert result["warnings"] == [
        {
            "subject_type": "account",
            "subject_id": account.id,
            "warning": "Quota collection failed: account quota unavailable",
        }
    ]


def test_quota_collection_propagates_unexpected_errors(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    _seed_account(db_session, endpoint)
    fake_admin = _FakeAdminClient(
        usage_bytes=25,
        usage_objects=2,
        quota_bytes=100,
        quota_objects=10,
    )

    monkeypatch.setattr(
        quota_monitoring_service,
        "load_app_settings_for_db",
        lambda _db: _settings(
            quota_alerts_enabled=False,
            usage_history_enabled=True,
        ),
    )
    monkeypatch.setattr(
        QuotaMonitoringService,
        "_resolve_usage_client",
        lambda self, endpoint, cache: fake_admin,
    )
    monkeypatch.setattr(
        QuotaMonitoringService,
        "_resolve_runtime_client",
        lambda self, endpoint, cache: fake_admin,
    )
    monkeypatch.setattr(
        QuotaMonitoringService,
        "_collect_quota",
        lambda self, client, subject: (_ for _ in ()).throw(
            RuntimeError("programming error")
        ),
    )

    with pytest.raises(RuntimeError, match="programming error"):
        QuotaMonitoringService(db_session).collect_usage_history()


def test_alert_crossing_first_run_no_duplicate_and_reset(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint)
    monkeypatch.setattr("app.services.webhook_service.validate_webhook_target_url", lambda *_args, **_kwargs: None)
    webhook = WebhookService(db_session).create_endpoint(
        WebhookEndpointPayload(
            name="quota-events",
            url="https://hooks.example.test/quota",
            enabled=True,
            event_types=[QUOTA_THRESHOLD_EVENT_TYPE],
        )
    )

    recipient = _seed_user(db_session, email="account-admin@example.test")
    db_session.add(
        UserS3Account(
            user_id=recipient.id,
            account_id=account.id,
            manager_role=None,
            portal_role=PortalAccountRole.PORTAL_MANAGER.value,
        )
    )
    db_session.commit()

    fake_admin = _FakeAdminClient(usage_bytes=90, usage_objects=90, quota_bytes=100, quota_objects=100)
    fake_mailer = _FakeMailer()
    fixed_now = datetime(2026, 1, 11, 9, 0, 0, tzinfo=UTC)

    monkeypatch.setattr(quota_monitoring_service, "utcnow", lambda: fixed_now)
    monkeypatch.setattr(quota_monitoring_service, "load_app_settings_for_db", lambda _db: _settings(quota_alerts_enabled=True, usage_history_enabled=False))
    monkeypatch.setattr(quota_monitoring_service.DataRetentionService, "purge_all", lambda self: {})
    monkeypatch.setattr(quota_monitoring_service, "get_supervision_rgw_client", lambda endpoint: fake_admin)
    monkeypatch.setattr(QuotaMonitoringService, "_resolve_runtime_client", lambda self, endpoint, cache: fake_admin)
    monkeypatch.setattr(
        QuotaAlertEmailService,
        "build_mailer",
        lambda self, notification_settings: (fake_mailer, None),
    )

    service = QuotaMonitoringService(db_session)

    first = service.run_quota_alerts()  # first run above threshold => immediate alert
    assert first["alerts_triggered"] == 1
    assert first["alerts_sent"] == 1
    assert first["notifications_created"] == 1
    assert db_session.scalar(sa.select(sa.func.count()).select_from(UserNotification)) == 1

    second = service.run_quota_alerts()  # still threshold => no duplicate
    assert second["alerts_triggered"] == 0
    assert second["alerts_sent"] == 0
    assert second["notifications_created"] == 0
    assert db_session.scalar(sa.select(sa.func.count()).select_from(UserNotification)) == 1

    fake_admin.usage_bytes = 100
    fake_admin.usage_objects = 100
    third = service.run_quota_alerts()  # threshold -> full => alert
    assert third["alerts_triggered"] == 1
    assert third["alerts_sent"] == 1
    assert third["notifications_created"] == 1
    assert db_session.scalar(sa.select(sa.func.count()).select_from(UserNotification)) == 2

    fake_admin.usage_bytes = 40
    fake_admin.usage_objects = 40
    fourth = service.run_quota_alerts()  # reset below threshold => no alert
    assert fourth["alerts_triggered"] == 0
    assert fourth["alerts_sent"] == 0
    assert fourth["notifications_created"] == 0

    fake_admin.usage_bytes = 90
    fake_admin.usage_objects = 90
    fifth = service.run_quota_alerts()  # back above threshold after reset => alert again
    assert fifth["alerts_triggered"] == 1
    assert fifth["alerts_sent"] == 1
    assert fifth["notifications_created"] == 1
    assert db_session.scalar(sa.select(sa.func.count()).select_from(UserNotification)) == 3

    assert len(fake_mailer.calls) == 3
    assert fake_mailer.calls[0]["recipients"] == ["account-admin@example.test"]

    state = db_session.scalar(sa.select(QuotaAlertState))
    assert state is not None
    assert state.last_level == "threshold"
    deliveries = db_session.scalars(
        sa.select(WebhookDelivery).where(WebhookDelivery.endpoint_id == webhook.id)
    ).all()
    assert len(deliveries) == 3
    assert {delivery.event_type for delivery in deliveries} == {QUOTA_THRESHOLD_EVENT_TYPE}


def test_quota_read_failure_preserves_last_reliable_alert_level(db_session, monkeypatch):
    # A transient quota read failure is not a business measurement: it must
    # keep the last reliable level instead of demoting it to normal, so the
    # next successful measurement at the same ratio does not re-alert.
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint)
    recipient = _seed_user(db_session, email="quota-flaky-admin@example.test")
    db_session.add(
        UserS3Account(
            user_id=recipient.id,
            account_id=account.id,
            manager_role=None,
            portal_role=PortalAccountRole.PORTAL_MANAGER.value,
        )
    )
    db_session.commit()

    class FlakyQuotaClient(_FakeAdminClient):
        quota_error: RGWAdminError | None = None

        def get_account_quota(self, account_id: str):
            if self.quota_error is not None:
                raise self.quota_error
            return super().get_account_quota(account_id)

    fake_admin = FlakyQuotaClient(
        usage_bytes=90,
        usage_objects=90,
        quota_bytes=100,
        quota_objects=100,
    )
    fake_mailer = _FakeMailer()
    base = datetime(2026, 1, 11, 9, 0, 0, tzinfo=UTC)
    clock = {"calls": 0}

    def fake_utcnow():
        value = base + timedelta(minutes=clock["calls"])
        clock["calls"] += 1
        return value

    monkeypatch.setattr(quota_monitoring_service, "utcnow", fake_utcnow)
    monkeypatch.setattr(
        quota_monitoring_service,
        "load_app_settings_for_db",
        lambda _db: _settings(quota_alerts_enabled=True, usage_history_enabled=False),
    )
    monkeypatch.setattr(quota_monitoring_service.DataRetentionService, "purge_all", lambda self: {})
    monkeypatch.setattr(
        quota_monitoring_service,
        "get_supervision_rgw_client",
        lambda endpoint: fake_admin,
    )
    monkeypatch.setattr(
        QuotaMonitoringService,
        "_resolve_runtime_client",
        lambda self, endpoint, cache: fake_admin,
    )
    monkeypatch.setattr(
        QuotaAlertEmailService,
        "build_mailer",
        lambda self, notification_settings: (fake_mailer, None),
    )

    service = QuotaMonitoringService(db_session)

    first = service.run_quota_alerts()
    assert first["alerts_triggered"] == 1
    state = db_session.scalar(sa.select(QuotaAlertState))
    assert state.last_level == "threshold"
    updated_after_first = state.updated_at

    fake_admin.quota_error = RGWAdminError("quota endpoint unreadable")
    second = service.run_quota_alerts()
    assert second["alerts_triggered"] == 0
    assert second["warnings"] == [
        {
            "subject_type": "account",
            "subject_id": account.id,
            "warning": "Quota collection failed: quota endpoint unreadable",
        }
    ]
    # The failed read left the alert state row untouched.
    assert state.last_level == "threshold"
    assert state.updated_at == updated_after_first

    fake_admin.quota_error = None
    third = service.run_quota_alerts()
    # The bug would re-alert here: previous_level demoted to normal by the
    # failed read, then the same 90 % ratio re-escalating.
    assert third["alerts_triggered"] == 0
    assert third["notifications_created"] == 0
    assert state.last_level == "threshold"
    assert db_session.scalar(sa.select(sa.func.count()).select_from(UserNotification)) == 1


def test_quota_confirmed_absent_then_restored_drives_real_transitions(db_session, monkeypatch):
    # A quota confirmed absent by RGW is a real measurement: it moves the
    # level to normal, and restoring an over-threshold quota alerts again.
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint)
    recipient = _seed_user(db_session, email="quota-absent-admin@example.test")
    db_session.add(
        UserS3Account(
            user_id=recipient.id,
            account_id=account.id,
            manager_role=None,
            portal_role=PortalAccountRole.PORTAL_MANAGER.value,
        )
    )
    db_session.commit()

    fake_admin = _FakeAdminClient(
        usage_bytes=90,
        usage_objects=90,
        quota_bytes=100,
        quota_objects=100,
    )
    fake_mailer = _FakeMailer()
    monkeypatch.setattr(
        quota_monitoring_service,
        "utcnow",
        lambda: datetime(2026, 1, 11, 9, 0, 0, tzinfo=UTC),
    )
    monkeypatch.setattr(
        quota_monitoring_service,
        "load_app_settings_for_db",
        lambda _db: _settings(quota_alerts_enabled=True, usage_history_enabled=False),
    )
    monkeypatch.setattr(quota_monitoring_service.DataRetentionService, "purge_all", lambda self: {})
    monkeypatch.setattr(
        quota_monitoring_service,
        "get_supervision_rgw_client",
        lambda endpoint: fake_admin,
    )
    monkeypatch.setattr(
        QuotaMonitoringService,
        "_resolve_runtime_client",
        lambda self, endpoint, cache: fake_admin,
    )
    monkeypatch.setattr(
        QuotaAlertEmailService,
        "build_mailer",
        lambda self, notification_settings: (fake_mailer, None),
    )

    service = QuotaMonitoringService(db_session)

    first = service.run_quota_alerts()
    assert first["alerts_triggered"] == 1

    fake_admin.quota_bytes = None
    fake_admin.quota_objects = None
    second = service.run_quota_alerts()
    assert second["alerts_triggered"] == 0
    assert second["warnings"] == []
    state = db_session.scalar(sa.select(QuotaAlertState))
    assert state.last_level == "normal"

    fake_admin.quota_bytes = 100
    fake_admin.quota_objects = 100
    third = service.run_quota_alerts()
    assert third["alerts_triggered"] == 1
    assert state.last_level == "threshold"
    assert db_session.scalar(sa.select(sa.func.count()).select_from(UserNotification)) == 2


def test_quota_objects_only_limit_crosses_threshold(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    _seed_account(db_session, endpoint)
    fake_admin = _FakeAdminClient(
        usage_bytes=0,
        usage_objects=9,
        quota_bytes=0,
        quota_objects=10,
    )
    fake_mailer = _FakeMailer()
    monkeypatch.setattr(
        quota_monitoring_service,
        "utcnow",
        lambda: datetime(2026, 1, 11, 9, 0, 0, tzinfo=UTC),
    )
    monkeypatch.setattr(
        quota_monitoring_service,
        "load_app_settings_for_db",
        lambda _db: _settings(quota_alerts_enabled=True, usage_history_enabled=False),
    )
    monkeypatch.setattr(quota_monitoring_service.DataRetentionService, "purge_all", lambda self: {})
    monkeypatch.setattr(
        quota_monitoring_service,
        "get_supervision_rgw_client",
        lambda endpoint: fake_admin,
    )
    monkeypatch.setattr(
        QuotaMonitoringService,
        "_resolve_runtime_client",
        lambda self, endpoint, cache: fake_admin,
    )
    monkeypatch.setattr(
        QuotaAlertEmailService,
        "build_mailer",
        lambda self, notification_settings: (fake_mailer, None),
    )

    result = QuotaMonitoringService(db_session).run_quota_alerts()

    assert result["alerts_triggered"] == 1
    state = db_session.scalar(sa.select(QuotaAlertState))
    assert state.last_level == "threshold"


def test_recipient_resolution_for_account_s3_user_and_global_watch(db_session):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint)
    s3_user = _seed_s3_user(db_session, endpoint)

    account_admin = _seed_user(db_session, email="account-admin@example.test")
    account_root = _seed_user(db_session, email="account-root@example.test")
    account_portal_manager = _seed_user(db_session, email="account-portal-manager@example.test")
    account_member = _seed_user(db_session, email="account-member@example.test")
    account_disabled = _seed_user(db_session, email="account-disabled@example.test", quota_alerts_enabled=False)
    s3_user_member = _seed_user(db_session, email="s3-user-member@example.test")
    group_portal_manager = _seed_user(db_session, email="group-portal-manager@example.test")
    group_s3_user_member = _seed_user(db_session, email="group-s3-user@example.test")

    _seed_user(
        db_session,
        email="global-admin@example.test",
        role=UserRole.UI_ADMIN.value,
        quota_alerts_global_watch=True,
    )
    _seed_user(
        db_session,
        email="global-admin-no-mail@example.test",
        role=UserRole.UI_ADMIN.value,
        quota_alerts_enabled=False,
        quota_alerts_global_watch=True,
    )
    _seed_user(
        db_session,
        email="global-user-ignored@example.test",
        role=UserRole.UI_USER.value,
        quota_alerts_global_watch=True,
    )
    _seed_user(
        db_session,
        email="global-inactive@example.test",
        role=UserRole.UI_SUPERADMIN.value,
        is_active=False,
        quota_alerts_global_watch=True,
    )

    account_group = UiGroup(name="quota-account-notification-group")
    s3_user_group = UiGroup(name="quota-s3-user-notification-group")
    db_session.add_all([account_group, s3_user_group])
    db_session.commit()
    db_session.refresh(account_group)
    db_session.refresh(s3_user_group)

    db_session.add_all(
        [
            UserS3Account(
                user_id=account_admin.id,
                account_id=account.id,
                manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
                portal_role=None,
            ),
            UserS3Account(
                user_id=account_root.id,
                account_id=account.id,
                manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
                portal_role=None,
            ),
            UserS3Account(
                user_id=account_portal_manager.id,
                account_id=account.id,
                manager_role=None,
                portal_role=PortalAccountRole.PORTAL_MANAGER.value,
            ),
            UserS3Account(
                user_id=account_disabled.id,
                account_id=account.id,
                manager_role=None,
                portal_role=PortalAccountRole.PORTAL_MANAGER.value,
            ),
            UserS3User(
                user_id=s3_user_member.id,
                s3_user_id=s3_user.id,
            ),
            UserUiGroup(
                user_id=group_portal_manager.id,
                group_id=account_group.id,
            ),
            UserUiGroup(
                user_id=group_s3_user_member.id,
                group_id=s3_user_group.id,
            ),
            UiGroupS3Account(
                group_id=account_group.id,
                account_id=account.id,
                manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
                portal_role=PortalAccountRole.PORTAL_MANAGER.value,
            ),
            UiGroupS3User(
                group_id=s3_user_group.id,
                s3_user_id=s3_user.id,
            ),
        ]
    )
    db_session.commit()

    service = QuotaAlertRecipientsService(db_session)
    recipient_index = service.load()

    account_subject = SubjectContext(
        subject_type="account",
        subject_id=account.id,
        endpoint_id=endpoint.id,
        endpoint_name=endpoint.name,
        subject_name=account.name,
        subject_identifier=account.rgw_account_id,
        usage_uid=account.rgw_user_uid,
        quota_account_id=account.rgw_account_id,
        quota_user_uid=None,
        contact_email=account.email,
    )
    account_resolved = service.email_recipients(
        subject=account_subject,
        index=recipient_index,
        include_subject_contact=True,
    )

    assert set(account_resolved) == {
        "account-admin@example.test",
        "account-root@example.test",
        "account-portal-manager@example.test",
        "group-portal-manager@example.test",
        "global-admin@example.test",
        "account-contact@example.test",
    }

    s3_user_subject = SubjectContext(
        subject_type="s3_user",
        subject_id=s3_user.id,
        endpoint_id=endpoint.id,
        endpoint_name=endpoint.name,
        subject_name=s3_user.name,
        subject_identifier=s3_user.rgw_user_uid,
        usage_uid=s3_user.rgw_user_uid,
        quota_account_id=None,
        quota_user_uid=s3_user.rgw_user_uid,
        contact_email=s3_user.email,
    )
    s3_user_resolved = service.email_recipients(
        subject=s3_user_subject,
        index=recipient_index,
        include_subject_contact=False,
    )
    assert set(s3_user_resolved) == {
        "s3-user-member@example.test",
        "group-s3-user@example.test",
        "global-admin@example.test",
    }

    assert set(
        service.notification_user_ids(
            subject=account_subject,
            index=recipient_index,
        )
    ) == {
        account_admin.id,
        account_root.id,
        account_portal_manager.id,
        account_disabled.id,
        group_portal_manager.id,
        db_session.scalars(sa.select(User).where(User.email == "global-admin@example.test")).one().id,
        db_session.scalars(sa.select(User).where(User.email == "global-admin-no-mail@example.test")).one().id,
    }

    assert set(
        service.notification_user_ids(
            subject=s3_user_subject,
            index=recipient_index,
        )
    ) == {
        s3_user_member.id,
        group_s3_user_member.id,
        db_session.scalars(sa.select(User).where(User.email == "global-admin@example.test")).one().id,
        db_session.scalars(sa.select(User).where(User.email == "global-admin-no-mail@example.test")).one().id,
    }


def test_smtp_incomplete_is_non_blocking(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint)

    recipient = _seed_user(db_session, email="quota-recipient@example.test")
    db_session.add(
        UserS3Account(
            user_id=recipient.id,
            account_id=account.id,
            manager_role=None,
            portal_role=PortalAccountRole.PORTAL_MANAGER.value,
        )
    )
    db_session.commit()

    settings = _settings(quota_alerts_enabled=True, usage_history_enabled=False)
    settings.quota_notifications.smtp_host = None
    settings.quota_notifications.smtp_from_email = None

    fake_admin = _FakeAdminClient(usage_bytes=90, usage_objects=90, quota_bytes=100, quota_objects=100)

    monkeypatch.setattr(quota_monitoring_service, "load_app_settings_for_db", lambda _db: settings)
    monkeypatch.setattr(quota_monitoring_service.DataRetentionService, "purge_all", lambda self: {})
    monkeypatch.setattr(quota_monitoring_service, "get_supervision_rgw_client", lambda endpoint: fake_admin)
    monkeypatch.setattr(QuotaMonitoringService, "_resolve_runtime_client", lambda self, endpoint, cache: fake_admin)

    service = QuotaMonitoringService(db_session)
    result = service.run_quota_alerts()

    assert result["alerts_triggered"] == 1
    assert result["alerts_sent"] == 0
    assert result["email_errors"] == 1
    assert any("SMTP not configured" in warning for warning in result["warnings"])


def test_webhook_failure_is_non_blocking_for_other_alert_channels(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint)
    recipient = _seed_user(db_session, email="quota-recipient@example.test")
    db_session.add(
        UserS3Account(
            user_id=recipient.id,
            account_id=account.id,
            manager_role=None,
            portal_role=PortalAccountRole.PORTAL_MANAGER.value,
        )
    )
    db_session.commit()

    fake_admin = _FakeAdminClient(
        usage_bytes=90,
        usage_objects=90,
        quota_bytes=100,
        quota_objects=100,
    )
    fake_mailer = _FakeMailer()

    monkeypatch.setattr(
        quota_monitoring_service,
        "load_app_settings_for_db",
        lambda _db: _settings(quota_alerts_enabled=True, usage_history_enabled=False),
    )
    monkeypatch.setattr(
        quota_monitoring_service.DataRetentionService,
        "purge_all",
        lambda self: {},
    )
    monkeypatch.setattr(
        quota_monitoring_service,
        "get_supervision_rgw_client",
        lambda endpoint: fake_admin,
    )
    monkeypatch.setattr(
        QuotaMonitoringService,
        "_resolve_runtime_client",
        lambda self, endpoint, cache: fake_admin,
    )
    monkeypatch.setattr(
        QuotaAlertEmailService,
        "build_mailer",
        lambda self, notification_settings: (fake_mailer, None),
    )

    def fail_webhook(*args, **kwargs):
        raise WebhookQueueError("queue failed")

    monkeypatch.setattr(
        quota_monitoring_service.WebhookEventPublisher,
        "publish_event_in_current_transaction",
        fail_webhook,
    )

    result = QuotaMonitoringService(db_session).run_quota_alerts()

    assert result["alerts_triggered"] == 1
    assert result["notifications_created"] == 1
    assert result["alerts_sent"] == 1
    assert result["email_errors"] == 0
    assert len(fake_mailer.calls) == 1


def test_quota_webhook_does_not_mask_unexpected_publisher_failure(
    db_session,
    monkeypatch,
):
    def fail_webhook(*_args, **_kwargs):
        raise RuntimeError("unexpected publisher regression")

    monkeypatch.setattr(
        quota_monitoring_service.WebhookEventPublisher,
        "publish_event_in_current_transaction",
        fail_webhook,
    )

    with pytest.raises(RuntimeError, match="unexpected publisher regression"):
        QuotaMonitoringService(db_session)._publish_quota_webhook(
            SimpleNamespace(subject_type="account", subject_id=1, endpoint_id=2),
            SimpleNamespace(previous_level="ok"),
            SimpleNamespace(
                payload={"usage": 90},
                title="Quota threshold",
                message="Quota threshold reached",
                severity="warning",
            ),
            SimpleNamespace(now=datetime(2026, 1, 12, 8, 0, 0, tzinfo=UTC)),
            write_db=db_session,
        )


def test_quota_history_constraints_prevent_duplicate_subject_rows(db_session):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint)
    now = datetime(2026, 1, 12, 8, 0, 0, tzinfo=UTC)

    db_session.add(
        QuotaUsageHourly(
            hour_ts=now,
            storage_endpoint_id=endpoint.id,
            s3_account_id=account.id,
            s3_user_id=None,
            used_bytes=1,
            used_objects=1,
            usage_ratio_pct=1.0,
            collected_at=now,
        )
    )
    db_session.commit()

    db_session.add(
        QuotaUsageHourly(
            hour_ts=now,
            storage_endpoint_id=endpoint.id,
            s3_account_id=account.id,
            s3_user_id=None,
            used_bytes=2,
            used_objects=2,
            usage_ratio_pct=2.0,
            collected_at=now,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    db_session.add(
        QuotaUsageHourly(
            hour_ts=now,
            storage_endpoint_id=endpoint.id,
            s3_account_id=None,
            s3_user_id=None,
            used_bytes=0,
            used_objects=0,
            usage_ratio_pct=None,
            collected_at=now,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

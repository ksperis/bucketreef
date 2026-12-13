# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from app.db import AuditLog, QuotaUsageDaily, QuotaUsageHourly, S3Account, S3User, StorageEndpoint
from app.core.domain_enums import StorageProvider
from app.models.app_settings import AppSettings
from app.routers.admin import usage_history as usage_history_router
from app.services import usage_history_service
from app.services.quota_monitoring_service import QuotaMonitoringService


def _settings(*, usage_history_enabled: bool) -> AppSettings:
    settings = AppSettings()
    settings.general.usage_history_enabled = usage_history_enabled
    settings.general.quota_alerts_enabled = True
    return settings


def _seed_endpoint(db_session) -> StorageEndpoint:
    endpoint = StorageEndpoint(
        name="Ceph main",
        endpoint_url="https://rgw.example.test",
        provider=StorageProvider.CEPH.value,
        is_default=True,
    )
    db_session.add(endpoint)
    db_session.commit()
    return endpoint


def test_list_usage_history_daily_records(client: TestClient, db_session, monkeypatch):
    monkeypatch.setattr(usage_history_router, "load_app_settings_for_db", lambda _db: _settings(usage_history_enabled=True))
    endpoint = _seed_endpoint(db_session)
    account = S3Account(
        name="Tenant A",
        rgw_account_id="tenant-a",
        rgw_user_uid="tenant-a-admin",
        rgw_access_key="ak",
        rgw_secret_key="sk",
        storage_endpoint_id=endpoint.id,
    )
    s3_user = S3User(
        name="S3 User",
        rgw_user_uid="s3-user",
        rgw_access_key="uak",
        rgw_secret_key="usk",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add_all([account, s3_user])
    db_session.commit()
    db_session.add_all(
        [
            QuotaUsageDaily(
                day=date(2026, 6, 7),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                last_used_bytes=2048,
                last_used_objects=5,
                bucket_count=3,
                max_ratio_pct=50.0,
                samples_count=2,
                updated_at=datetime(2026, 6, 7, 12, 0, 0, tzinfo=UTC),
            ),
            QuotaUsageDaily(
                day=date(2026, 6, 7),
                storage_endpoint_id=endpoint.id,
                s3_user_id=s3_user.id,
                last_used_bytes=1024,
                last_used_objects=3,
                bucket_count=1,
                max_ratio_pct=25.0,
                samples_count=1,
                updated_at=datetime(2026, 6, 7, 12, 5, 0, tzinfo=UTC),
            ),
        ]
    )
    db_session.commit()

    response = client.get(
        "/api/admin/usage-history",
        params={"granularity": "daily", "subject_type": "account", "start": "2026-06-07", "end": "2026-06-07"},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["total"] == 1
    assert payload["summary"]["subjects_count"] == 1
    assert payload["summary"]["max_usage_ratio_pct"] == 50.0
    assert payload["items"][0]["subject_name"] == "Tenant A"
    assert payload["items"][0]["subject_identifier"] == "tenant-a"
    assert payload["items"][0]["used_bytes"] == 2048
    assert payload["items"][0]["bucket_count"] == 3
    assert payload["items"][0]["samples_count"] == 2


def test_list_usage_history_requires_enabled_feature(client: TestClient, monkeypatch):
    monkeypatch.setattr(usage_history_router, "load_app_settings_for_db", lambda _db: _settings(usage_history_enabled=False))

    response = client.get("/api/admin/usage-history")

    assert response.status_code == 403
    assert response.json()["detail"] == "Usage history is disabled"


@pytest.mark.parametrize(
    "params",
    [
        {"sort_by": "unknown"},
        {"sort_dir": "sideways"},
        {"subject_type": "unknown"},
        {"granularity": "weekly"},
        {"start": "not-a-date"},
        {"start": "2026-02-29"},
        {"start": "20260607"},
        {"end": "2026-06-07T00:00:00Z"},
        {"granularity": "hourly", "end": "2026-06-07T00:00:00"},
        {"granularity": "hourly", "start": "2026-06-07 trailing text"},
    ],
)
def test_list_usage_history_rejects_invalid_listing_contract(client: TestClient, params):
    response = client.get("/api/admin/usage-history", params=params)

    assert response.status_code == 422, response.text


def test_usage_history_trends_aggregate_endpoint_subjects(client: TestClient, db_session, monkeypatch):
    monkeypatch.setattr(usage_history_router, "load_app_settings_for_db", lambda _db: _settings(usage_history_enabled=True))
    monkeypatch.setattr(
        usage_history_service,
        "utcnow",
        lambda: datetime(2026, 6, 9, 12, 0, 0, tzinfo=UTC),
    )
    endpoint = _seed_endpoint(db_session)
    other_endpoint = StorageEndpoint(
        name="Ceph other",
        endpoint_url="https://rgw-other.example.test",
        provider=StorageProvider.CEPH.value,
    )
    account = S3Account(
        name="Tenant A",
        rgw_account_id="tenant-a",
        rgw_user_uid="tenant-a-admin",
        rgw_access_key="ak",
        rgw_secret_key="sk",
        storage_endpoint_id=endpoint.id,
    )
    other_account = S3Account(
        name="Tenant B",
        rgw_account_id="tenant-b",
        rgw_user_uid="tenant-b-admin",
        rgw_access_key="bk",
        rgw_secret_key="bs",
        storage_endpoint=other_endpoint,
    )
    s3_user = S3User(
        name="S3 User",
        rgw_user_uid="s3-user",
        rgw_access_key="uak",
        rgw_secret_key="usk",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add_all([other_endpoint, account, other_account, s3_user])
    db_session.commit()
    db_session.add_all(
        [
            QuotaUsageDaily(
                day=date(2026, 6, 8),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                last_used_bytes=2048,
                last_used_objects=5,
                bucket_count=3,
                max_ratio_pct=50.0,
                samples_count=2,
                updated_at=datetime(2026, 6, 8, 12, 0, 0, tzinfo=UTC),
            ),
            QuotaUsageDaily(
                day=date(2026, 6, 8),
                storage_endpoint_id=endpoint.id,
                s3_user_id=s3_user.id,
                last_used_bytes=1024,
                last_used_objects=3,
                bucket_count=1,
                max_ratio_pct=25.0,
                samples_count=1,
                updated_at=datetime(2026, 6, 8, 12, 5, 0, tzinfo=UTC),
            ),
            QuotaUsageDaily(
                day=date(2026, 6, 8),
                storage_endpoint_id=other_endpoint.id,
                s3_account_id=other_account.id,
                last_used_bytes=8192,
                last_used_objects=9,
                bucket_count=4,
                max_ratio_pct=80.0,
                samples_count=1,
                updated_at=datetime(2026, 6, 8, 12, 10, 0, tzinfo=UTC),
            ),
        ]
    )
    db_session.commit()

    response = client.get(
        "/api/admin/usage-history/trends",
        params={"window": "month", "endpoint_id": endpoint.id},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["window"] == "month"
    assert payload["granularity"] == "daily"
    assert payload["available"] is True
    assert payload["summary"]["subjects_count"] == 2
    assert payload["summary"]["latest_used_bytes"] == 3072
    assert payload["summary"]["max_usage_ratio_pct"] == 50.0
    assert payload["points"] == [
        {
            "period_start": "2026-06-08",
            "used_bytes": 3072,
            "used_objects": 8,
            "bucket_count": 4,
            "max_usage_ratio_pct": 50.0,
            "subjects_count": 2,
            "samples_count": 3,
            "collected_at": "2026-06-08T12:05:00+00:00",
        }
    ]


def test_usage_history_trends_aggregate_hourly_records(client: TestClient, db_session, monkeypatch):
    monkeypatch.setattr(usage_history_router, "load_app_settings_for_db", lambda _db: _settings(usage_history_enabled=True))
    monkeypatch.setattr(
        usage_history_service,
        "utcnow",
        lambda: datetime(2026, 6, 9, 12, 0, 0, tzinfo=UTC),
    )
    endpoint = _seed_endpoint(db_session)
    s3_user = S3User(
        name="S3 User",
        rgw_user_uid="s3-user",
        rgw_access_key="uak",
        rgw_secret_key="usk",
        storage_endpoint_id=endpoint.id,
    )
    other_s3_user = S3User(
        name="Other S3 User",
        rgw_user_uid="other-s3-user",
        rgw_access_key="oak",
        rgw_secret_key="osk",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add_all([s3_user, other_s3_user])
    db_session.commit()
    db_session.add_all(
        [
            QuotaUsageHourly(
                hour_ts=datetime(2026, 6, 9, 10, 0, 0, tzinfo=UTC),
                storage_endpoint_id=endpoint.id,
                s3_user_id=other_s3_user.id,
                used_bytes=512,
                used_objects=2,
                bucket_count=1,
                usage_ratio_pct=20.0,
                collected_at=datetime(2026, 6, 9, 10, 15, 0, tzinfo=UTC),
            ),
            QuotaUsageHourly(
                hour_ts=datetime(2026, 6, 9, 10, 0, 0, tzinfo=UTC),
                storage_endpoint_id=endpoint.id,
                s3_user_id=s3_user.id,
                used_bytes=256,
                used_objects=1,
                bucket_count=1,
                usage_ratio_pct=10.0,
                collected_at=datetime(2026, 6, 9, 10, 30, 0, tzinfo=UTC),
            ),
        ]
    )
    db_session.commit()

    response = client.get(
        "/api/admin/usage-history/trends",
        params={"window": "day", "subject_type": "s3_user"},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["granularity"] == "hourly"
    assert payload["summary"]["total_records"] == 2
    assert payload["summary"]["subjects_count"] == 2
    assert payload["summary"]["latest_used_bytes"] == 768
    assert payload["points"] == [
        {
            "period_start": "2026-06-09T10:00:00+00:00",
            "used_bytes": 768,
            "used_objects": 3,
            "bucket_count": 2,
            "max_usage_ratio_pct": 20.0,
            "subjects_count": 2,
            "samples_count": 2,
            "collected_at": "2026-06-09T10:30:00+00:00",
        }
    ]


def test_usage_history_trends_require_enabled_feature(client: TestClient, monkeypatch):
    monkeypatch.setattr(usage_history_router, "load_app_settings_for_db", lambda _db: _settings(usage_history_enabled=False))

    response = client.get("/api/admin/usage-history/trends")

    assert response.status_code == 403
    assert response.json()["detail"] == "Usage history is disabled"


def test_collect_usage_history_runs_without_quota_alerts_or_audit_rows(client: TestClient, db_session, monkeypatch):
    monkeypatch.setattr(usage_history_router, "load_app_settings_for_db", lambda _db: _settings(usage_history_enabled=True))
    calls: list[str] = []

    def fake_collect_usage_history(self):
        calls.append("usage-history")
        return {
            "started_at": "2026-10-23T08:00:00+00:00",
            "finished_at": "2026-10-23T08:00:01+00:00",
            "subjects_total": 1,
            "subjects_processed": 1,
            "history_hourly_upserts": 1,
            "history_daily_upserts": 1,
            "alerts_triggered": 0,
            "alerts_sent": 0,
            "notifications_created": 0,
            "email_errors": 0,
            "errors": [],
            "warnings": [],
            "status": None,
            "reason": None,
            "retention": {
                "quota_history": {
                    "hourly_retention_days": 30,
                    "daily_retention_days": 365,
                    "deleted_hourly": 0,
                    "deleted_daily": 0,
                },
                "cost_history": {
                    "daily_retention_days": 365,
                    "deleted_usage_daily": 0,
                    "deleted_storage_daily": 0,
                },
            },
        }

    monkeypatch.setattr(
        QuotaMonitoringService,
        "collect_usage_history",
        fake_collect_usage_history,
    )

    response = client.post("/api/admin/usage-history/collect")

    assert response.status_code == 200, response.text
    assert calls == ["usage-history"]
    payload = response.json()
    assert payload == {
        "subjects_processed": 1,
        "history_hourly_upserts": 1,
        "history_daily_upserts": 1,
        "errors": [],
        "warnings": [],
        "status": None,
        "reason": None,
    }
    assert db_session.scalar(
        sa.select(sa.func.count()).select_from(AuditLog).where(AuditLog.action == "collect_usage_history")
    ) == 0


def test_list_usage_history_hourly_records_include_quota(client: TestClient, db_session, monkeypatch):
    monkeypatch.setattr(usage_history_router, "load_app_settings_for_db", lambda _db: _settings(usage_history_enabled=True))
    endpoint = _seed_endpoint(db_session)
    s3_user = S3User(
        name="S3 User",
        rgw_user_uid="s3-user",
        rgw_access_key="uak",
        rgw_secret_key="usk",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(s3_user)
    db_session.commit()
    db_session.add_all(
        QuotaUsageHourly(
            hour_ts=hour,
            storage_endpoint_id=endpoint.id,
            s3_user_id=s3_user.id,
            used_bytes=4096,
            used_objects=7,
            bucket_count=2,
            quota_size_bytes=8192,
            quota_objects=10,
            usage_ratio_pct=70.0,
            collected_at=hour,
        )
        for hour in (
            datetime(2026, 6, 7, 23, tzinfo=UTC),
            datetime(2026, 6, 8, 0, tzinfo=UTC),
            datetime(2026, 6, 8, 23, tzinfo=UTC),
            datetime(2026, 6, 9, 0, tzinfo=UTC),
        )
    )
    db_session.commit()

    response = client.get(
        "/api/admin/usage-history",
        params={"granularity": "hourly", "subject_type": "s3_user", "start": "2026-06-08", "end": "2026-06-08"},
    )

    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert [item["period_start"] for item in items] == [
        "2026-06-08T23:00:00+00:00",
        "2026-06-08T00:00:00+00:00",
    ]
    item = items[0]
    assert item["subject_name"] == "S3 User"
    assert item["subject_identifier"] == "s3-user"
    assert item["bucket_count"] == 2
    assert item["quota_size_bytes"] == 8192
    assert item["usage_ratio_pct"] == 70.0

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from app.routers import dependencies
from app.services.data_retention_service import DataRetentionService
from app.services.operation_lease_service import (
    HISTORY_RETENTION_PURGE_OPERATION,
    OperationLeaseService,
)
from tests.operation_lease_test_utils import active_operation_lease_owner


def test_history_retention_requires_internal_token(client, monkeypatch):
    monkeypatch.setattr(dependencies.settings, "internal_cron_token", "expected-token")

    response = client.post(
        "/api/internal/history/purge",
        headers={"X-Internal-Token": "wrong-token"},
    )

    assert response.status_code == 401


def test_history_retention_runs_bounded_purge_under_lease(client, db_session, monkeypatch):
    monkeypatch.setattr(dependencies.settings, "internal_cron_token", "expected-token")
    calls: list[str] = []

    def fake_purge(self):
        calls.append("purge")
        return {
            "quota_history": {
                "hourly_retention_days": 30,
                "daily_retention_days": 365,
                "deleted_hourly": 12,
                "deleted_daily": 3,
                "capped": True,
            },
            "cost_history": {
                "daily_retention_days": 365,
                "deleted_usage_daily": 4,
                "deleted_storage_daily": 2,
                "capped": False,
            },
        }

    monkeypatch.setattr(DataRetentionService, "purge_expired_history", fake_purge)

    response = client.post(
        "/api/internal/history/purge",
        headers={"X-Internal-Token": "expected-token"},
    )

    assert response.status_code == 200, response.text
    assert calls == ["purge"]
    assert response.json() == {
        "status": "completed",
        "quota_history": {
            "hourly_retention_days": 30,
            "daily_retention_days": 365,
            "deleted_hourly": 12,
            "deleted_daily": 3,
            "capped": True,
        },
        "cost_history": {
            "daily_retention_days": 365,
            "deleted_usage_daily": 4,
            "deleted_storage_daily": 2,
            "capped": False,
        },
    }
    assert active_operation_lease_owner(db_session, HISTORY_RETENTION_PURGE_OPERATION) is None


def test_history_retention_skips_when_already_running(client, db_session, monkeypatch):
    monkeypatch.setattr(dependencies.settings, "internal_cron_token", "expected-token")
    lease = OperationLeaseService(db_session).acquire(
        HISTORY_RETENTION_PURGE_OPERATION,
        ttl_seconds=600,
        owner="other-worker",
    )
    assert lease is not None

    response = client.post(
        "/api/internal/history/purge",
        headers={"X-Internal-Token": "expected-token"},
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "status": "skipped",
        "reason": "already_running",
        "operation": HISTORY_RETENTION_PURGE_OPERATION,
    }
    OperationLeaseService(db_session).release(lease)

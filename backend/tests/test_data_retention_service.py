# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from tests.db_transaction_test_utils import (
    fail_next_sqlite_statement_with_busy_snapshot,
    fail_next_transaction_commit,
)
from app.utils.time import utcnow

from app.db import (
    CostStorageDaily,
    CostUsageDaily,
    QuotaUsageDaily,
    QuotaUsageHourly,
    S3Account,
    StorageEndpoint,
    User,
    UserNotification,
)
from app.core.domain_enums import StorageProvider, UserRole
from app.services.data_retention_service import DataRetentionService


def _seed_endpoint_and_account(db_session) -> tuple[StorageEndpoint, S3Account]:
    endpoint = StorageEndpoint(
        name="retention-endpoint",
        endpoint_url="http://retention-rgw.local",
        provider=StorageProvider.CEPH.value,
        is_default=True,
    )
    db_session.add(endpoint)
    db_session.commit()
    db_session.refresh(endpoint)

    account = S3Account(
        name="retention-account",
        rgw_account_id="RGW12345678901234567",
        rgw_user_uid="rgw12345678901234567-admin",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(account)
    db_session.commit()
    db_session.refresh(account)
    return endpoint, account


def _retention_settings(
    *,
    hourly_days: int = 30,
    quota_daily_days: int = 365,
    cost_daily_days: int = 365,
    batch_size: int = 1000,
    max_rows_per_pass: int = 50000,
):
    return SimpleNamespace(
        quota_history_hourly_retention_days=hourly_days,
        quota_history_daily_retention_days=quota_daily_days,
        cost_daily_retention_days=cost_daily_days,
        history_purge_batch_size=batch_size,
        history_purge_max_rows_per_pass=max_rows_per_pass,
    )


def test_purge_expired_history_removes_old_quota_and_cost_rows(db_session):
    endpoint, account = _seed_endpoint_and_account(db_session)
    now = utcnow()
    current_hour = now.replace(minute=0, second=0, microsecond=0)
    old_hour = current_hour - timedelta(days=45)

    db_session.add_all(
        [
            QuotaUsageHourly(
                hour_ts=old_hour,
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                s3_user_id=None,
                used_bytes=100,
                used_objects=10,
                usage_ratio_pct=10.0,
                collected_at=now,
            ),
            QuotaUsageHourly(
                hour_ts=current_hour,
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                s3_user_id=None,
                used_bytes=10,
                used_objects=1,
                usage_ratio_pct=1.0,
                collected_at=now,
            ),
        ]
    )

    db_session.add_all(
        [
            QuotaUsageDaily(
                day=now.date() - timedelta(days=400),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                s3_user_id=None,
                last_used_bytes=100,
                last_used_objects=10,
                max_ratio_pct=20.0,
                samples_count=1,
                updated_at=now,
            ),
            QuotaUsageDaily(
                day=now.date(),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                s3_user_id=None,
                last_used_bytes=110,
                last_used_objects=11,
                max_ratio_pct=22.0,
                samples_count=1,
                updated_at=now,
            ),
            CostUsageDaily(
                day=now.date() - timedelta(days=400),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                bytes_in=1,
                bytes_out=2,
                ops_total=3,
                source="rgw_admin_usage",
                collected_at=now,
            ),
            CostUsageDaily(
                day=now.date(),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                bytes_in=11,
                bytes_out=22,
                ops_total=33,
                source="rgw_admin_usage",
                collected_at=now,
            ),
            CostStorageDaily(
                day=now.date() - timedelta(days=400),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                total_bytes=100,
                total_objects=5,
                source="rgw_admin_bucket_stats",
                collected_at=now,
            ),
            CostStorageDaily(
                day=now.date(),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                total_bytes=200,
                total_objects=8,
                source="rgw_admin_bucket_stats",
                collected_at=now,
            ),
        ]
    )
    db_session.commit()

    service = DataRetentionService(db_session)
    service.settings = _retention_settings()

    first = service.purge_expired_history()
    assert first["quota_history"]["deleted_hourly"] == 1
    assert first["quota_history"]["deleted_daily"] == 1
    assert first["cost_history"]["deleted_usage_daily"] == 1
    assert first["cost_history"]["deleted_storage_daily"] == 1
    assert first["quota_history"]["capped"] is False
    assert first["cost_history"]["capped"] is False

    assert db_session.scalar(select(func.count()).select_from(QuotaUsageHourly)) == 1
    assert db_session.scalar(select(func.count()).select_from(QuotaUsageDaily)) == 1
    assert db_session.scalar(select(func.count()).select_from(CostUsageDaily)) == 1
    assert db_session.scalar(select(func.count()).select_from(CostStorageDaily)) == 1

    second = service.purge_expired_history()
    assert second["quota_history"]["deleted_hourly"] == 0
    assert second["quota_history"]["deleted_daily"] == 0
    assert second["cost_history"]["deleted_usage_daily"] == 0
    assert second["cost_history"]["deleted_storage_daily"] == 0
    assert second["quota_history"]["capped"] is False
    assert second["cost_history"]["capped"] is False


def test_purge_expired_history_stops_at_the_per_pass_limit_and_resumes(db_session):
    endpoint, account = _seed_endpoint_and_account(db_session)
    now = utcnow()
    current_hour = now.replace(minute=0, second=0, microsecond=0)

    db_session.add_all(
        [
            QuotaUsageHourly(
                hour_ts=current_hour - timedelta(days=45 + offset),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                s3_user_id=None,
                used_bytes=1,
                used_objects=1,
                usage_ratio_pct=1.0,
                collected_at=now,
            )
            for offset in range(5)
        ]
    )
    db_session.add(
        QuotaUsageHourly(
            hour_ts=current_hour,
            storage_endpoint_id=endpoint.id,
            s3_account_id=account.id,
            s3_user_id=None,
            used_bytes=10,
            used_objects=1,
            usage_ratio_pct=1.0,
            collected_at=now,
        )
    )
    db_session.commit()

    service = DataRetentionService(db_session, reference_now=now)
    service.settings = _retention_settings(
        quota_daily_days=0,
        cost_daily_days=0,
        batch_size=2,
        max_rows_per_pass=4,
    )

    first = service.purge_expired_history()
    assert first["quota_history"]["deleted_hourly"] == 4
    assert first["quota_history"]["capped"] is True
    assert db_session.scalar(select(func.count()).select_from(QuotaUsageHourly)) == 2

    second = service.purge_expired_history()
    assert second["quota_history"]["deleted_hourly"] == 1
    assert second["quota_history"]["capped"] is False

    remaining = db_session.scalars(select(QuotaUsageHourly)).all()
    assert [row.hour_ts for row in remaining] == [current_hour]


def test_purge_expired_history_keeps_per_table_windows(db_session):
    endpoint, account = _seed_endpoint_and_account(db_session)
    now = utcnow()
    old_hour = now.replace(minute=0, second=0, microsecond=0) - timedelta(days=45)
    old_day = now.date() - timedelta(days=400)

    db_session.add_all(
        [
            QuotaUsageHourly(
                hour_ts=old_hour,
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                s3_user_id=None,
                used_bytes=1,
                used_objects=1,
                usage_ratio_pct=1.0,
                collected_at=now,
            ),
            QuotaUsageDaily(
                day=old_day,
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                s3_user_id=None,
                last_used_bytes=1,
                last_used_objects=1,
                max_ratio_pct=1.0,
                samples_count=1,
                updated_at=now,
            ),
            CostUsageDaily(
                day=old_day,
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                bytes_in=1,
                bytes_out=1,
                ops_total=1,
                source="rgw_admin_usage",
                collected_at=now,
            ),
            CostStorageDaily(
                day=old_day,
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                total_bytes=1,
                total_objects=1,
                source="rgw_admin_bucket_stats",
                collected_at=now,
            ),
        ]
    )
    db_session.commit()

    service = DataRetentionService(db_session, reference_now=now)
    # Hourly retention disabled: only that window keeps its rows.
    service.settings = _retention_settings(hourly_days=0)

    result = service.purge_expired_history()

    assert result["quota_history"]["hourly_retention_days"] == 0
    assert result["quota_history"]["deleted_hourly"] == 0
    assert result["quota_history"]["deleted_daily"] == 1
    assert result["cost_history"]["deleted_usage_daily"] == 1
    assert result["cost_history"]["deleted_storage_daily"] == 1
    assert result["quota_history"]["capped"] is False
    assert result["cost_history"]["capped"] is False
    assert db_session.scalar(select(func.count()).select_from(QuotaUsageHourly)) == 1
    assert db_session.scalar(select(func.count()).select_from(QuotaUsageDaily)) == 0
    assert db_session.scalar(select(func.count()).select_from(CostUsageDaily)) == 0
    assert db_session.scalar(select(func.count()).select_from(CostStorageDaily)) == 0


def test_purge_expired_history_with_zero_retention_disables_purge(db_session):
    endpoint, account = _seed_endpoint_and_account(db_session)
    now = utcnow()

    db_session.add_all(
        [
            QuotaUsageHourly(
                hour_ts=now.replace(minute=0, second=0, microsecond=0) - timedelta(days=400),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                s3_user_id=None,
                used_bytes=1,
                used_objects=1,
                usage_ratio_pct=1.0,
                collected_at=now,
            ),
            QuotaUsageDaily(
                day=now.date() - timedelta(days=400),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                s3_user_id=None,
                last_used_bytes=1,
                last_used_objects=1,
                max_ratio_pct=1.0,
                samples_count=1,
                updated_at=now,
            ),
            CostUsageDaily(
                day=now.date() - timedelta(days=400),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                bytes_in=1,
                bytes_out=1,
                ops_total=1,
                source="rgw_admin_usage",
                collected_at=now,
            ),
            CostStorageDaily(
                day=now.date() - timedelta(days=400),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                total_bytes=1,
                total_objects=1,
                source="rgw_admin_bucket_stats",
                collected_at=now,
            ),
        ]
    )
    db_session.commit()

    service = DataRetentionService(db_session)
    service.settings = _retention_settings(
        hourly_days=0,
        quota_daily_days=0,
        cost_daily_days=0,
    )

    result = service.purge_expired_history()
    assert result["quota_history"]["deleted_hourly"] == 0
    assert result["quota_history"]["deleted_daily"] == 0
    assert result["cost_history"]["deleted_usage_daily"] == 0
    assert result["cost_history"]["deleted_storage_daily"] == 0
    assert result["quota_history"]["capped"] is False
    assert result["cost_history"]["capped"] is False

    assert db_session.scalar(select(func.count()).select_from(QuotaUsageHourly)) == 1
    assert db_session.scalar(select(func.count()).select_from(QuotaUsageDaily)) == 1
    assert db_session.scalar(select(func.count()).select_from(CostUsageDaily)) == 1
    assert db_session.scalar(select(func.count()).select_from(CostStorageDaily)) == 1


def test_purge_expired_history_commits_batches_and_resumes_after_commit_failure(db_session):
    endpoint, account = _seed_endpoint_and_account(db_session)
    now = utcnow()
    current_hour = now.replace(minute=0, second=0, microsecond=0)

    db_session.add_all(
        [
            QuotaUsageHourly(
                hour_ts=current_hour - timedelta(days=45 + offset),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                s3_user_id=None,
                used_bytes=1,
                used_objects=1,
                usage_ratio_pct=1.0,
                collected_at=now,
            )
            for offset in range(3)
        ]
    )
    db_session.commit()

    service = DataRetentionService(db_session, reference_now=now)
    service.settings = _retention_settings(
        quota_daily_days=0,
        cost_daily_days=0,
        batch_size=1,
        max_rows_per_pass=10,
    )
    with fail_next_transaction_commit(db_session, occurrence=2):
        with pytest.raises(RuntimeError, match="commit failed"):
            service.purge_expired_history()

    # The first batch committed before the failure; the remaining batches
    # were never committed and the next pass resumes on the same cutoff.
    assert db_session.scalar(select(func.count()).select_from(QuotaUsageHourly)) == 2

    result = service.purge_expired_history()
    assert result["quota_history"]["deleted_hourly"] == 2
    assert result["quota_history"]["capped"] is False
    assert db_session.scalar(select(func.count()).select_from(QuotaUsageHourly)) == 0


def test_purge_expired_history_retries_busy_snapshot_from_fresh_sqlite_transaction(db_session):
    endpoint, account = _seed_endpoint_and_account(db_session)
    now = utcnow()
    db_session.add(
        QuotaUsageHourly(
            hour_ts=now.replace(minute=0, second=0, microsecond=0) - timedelta(days=45),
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

    service = DataRetentionService(db_session, reference_now=now)
    service.settings = _retention_settings(quota_daily_days=0, cost_daily_days=0)

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "DELETE FROM quota_usage_hourly",
    ) as matching_statements:
        result = service.purge_expired_history()

    assert len(matching_statements) == 2
    assert result["quota_history"]["deleted_hourly"] == 1
    assert db_session.scalar(select(func.count()).select_from(QuotaUsageHourly)) == 0


def test_purge_user_notifications_removes_read_and_unread_rows_after_cutoff(
    db_session,
):
    now = utcnow()
    user = User(
        email="notification-retention@example.test",
        hashed_password="x",
        role=UserRole.UI_USER.value,
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    db_session.add_all(
        [
            UserNotification(
                user_id=user.id,
                notification_type="test",
                severity="info",
                title="Old unread",
                message="Old unread notification",
                event_key="retention:old-unread",
                payload={},
                created_at=now - timedelta(days=91),
            ),
            UserNotification(
                user_id=user.id,
                notification_type="test",
                severity="info",
                title="Old read",
                message="Old read notification",
                event_key="retention:old-read",
                payload={},
                created_at=now - timedelta(days=91),
                read_at=now - timedelta(days=90),
            ),
            UserNotification(
                user_id=user.id,
                notification_type="test",
                severity="info",
                title="Recent",
                message="Recent notification",
                event_key="retention:recent",
                payload={},
                created_at=now - timedelta(days=89),
            ),
        ]
    )
    db_session.commit()

    service = DataRetentionService(db_session)
    service.settings = SimpleNamespace(user_notifications_retention_days=90)

    result = service.purge_user_notifications()

    assert result["user_notifications"]["retention_days"] == 90
    assert result["user_notifications"]["deleted"] == 2
    assert [row.event_key for row in db_session.scalars(select(UserNotification)).all()] == [
        "retention:recent"
    ]

    second = service.purge_user_notifications()
    assert second["user_notifications"]["deleted"] == 0


def test_purge_user_notifications_zero_retention_preserves_rows(db_session):
    user = User(
        email="notification-retention-disabled@example.test",
        hashed_password="x",
        role=UserRole.UI_USER.value,
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    db_session.add(
        UserNotification(
            user_id=user.id,
            notification_type="test",
            severity="info",
            title="Preserved",
            message="Preserved notification",
            event_key="retention:disabled",
            payload={},
            created_at=utcnow() - timedelta(days=500),
        )
    )
    db_session.commit()

    service = DataRetentionService(db_session)
    service.settings = SimpleNamespace(user_notifications_retention_days=0)

    result = service.purge_user_notifications()

    assert result["user_notifications"] == {
        "retention_days": 0,
        "deleted": 0,
        "cutoff": None,
    }
    assert db_session.scalar(select(func.count()).select_from(UserNotification)) == 1


def test_purge_user_notifications_rolls_back_when_commit_fails(db_session):
    user = User(
        email="notification-retention-rollback@example.test",
        hashed_password="x",
        role=UserRole.UI_USER.value,
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    db_session.add(
        UserNotification(
            user_id=user.id,
            notification_type="test",
            severity="info",
            title="Preserved on failure",
            message="Preserved notification",
            event_key="retention:rollback",
            payload={},
            created_at=utcnow() - timedelta(days=91),
        )
    )
    db_session.commit()

    service = DataRetentionService(db_session)
    service.settings = SimpleNamespace(user_notifications_retention_days=90)
    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            service.purge_user_notifications()

    assert db_session.scalar(select(func.count()).select_from(UserNotification)) == 1


def test_purge_user_notifications_retries_busy_snapshot(db_session):
    now = utcnow()
    user = User(
        email="notification-retention-retry@example.test",
        hashed_password="x",
        role=UserRole.UI_USER.value,
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    db_session.add(
        UserNotification(
            user_id=user.id,
            notification_type="test",
            severity="info",
            title="Retry purge",
            message="Retry purge notification",
            event_key="retention:retry",
            payload={},
            created_at=now - timedelta(days=91),
        )
    )
    db_session.commit()

    service = DataRetentionService(db_session, reference_now=now)
    service.settings = SimpleNamespace(user_notifications_retention_days=90)

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "DELETE FROM user_notifications",
    ) as matching_statements:
        result = service.purge_user_notifications()

    assert len(matching_statements) == 2
    assert result["user_notifications"]["deleted"] == 1
    assert db_session.scalar(select(func.count()).select_from(UserNotification)) == 0

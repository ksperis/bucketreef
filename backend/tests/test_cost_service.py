# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from types import SimpleNamespace

from fastapi import HTTPException

from app.utils.time import utcnow
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import event, func, select

from app.core.domain_errors import CostSubjectNotFoundError
from app.db import CostEndpointOverride, CostModel, CostStorageDaily, CostUsageDaily, S3Account, S3User, StorageEndpoint, User
from app.services.access_context_contracts import AccountAccess, AccountCapabilities

from app.models.app_settings import AppSettings
from app.models.cost import CostEndpointCollectionError, CostSubjectListingRequest
from app.main import app
from app.routers.manager.cost import manager_cost_me
from app.routers.portal_cost import portal_cost_me
from app.services import admin_cost_service
from app.services.admin_cost_service import AdminCostService
from app.services.cost_collection_service import CostCollector
from app.services.cost_calculations import parse_cost_month, validate_ops_breakdown
from app.services.rgw_admin import RGWAdminError
from app.services.cost_service import CostService
from app.services.s3_execution_context import S3ExecutionContext
from tests.db_transaction_test_utils import (
    fail_next_sqlite_statement_with_busy_snapshot,
    fail_next_transaction_commit,
)
from tests.storage_endpoint_features import persisted_endpoint_features


def _seed_endpoint(db_session) -> StorageEndpoint:
    endpoint = StorageEndpoint(
        name="ceph-prod",
        endpoint_url="http://rgw.local",
        provider="ceph",
        is_default=True,
    )
    db_session.add(endpoint)
    db_session.commit()
    return endpoint


def _seed_account(db_session, endpoint_id: int) -> S3Account:
    account = S3Account(
        name="acme",
        rgw_account_id="RGW12345678901234567",
        rgw_user_uid="rgw12345678901234567-admin",
        storage_endpoint_id=endpoint_id,
    )
    db_session.add(account)
    db_session.commit()
    return account


def _seed_s3_user(db_session, endpoint_id: int) -> S3User:
    user = S3User(
        name="cost-user",
        rgw_user_uid="cost-user",
        rgw_access_key="COST-AK",
        rgw_secret_key="COST-SK",
        storage_endpoint_id=endpoint_id,
        feature_overrides={"cost_estimation": True},
    )
    db_session.add(user)
    db_session.commit()
    return user


def _enabled_cost_settings() -> AppSettings:
    settings = AppSettings()
    settings.general.cost_enabled = True
    return settings


def test_cost_collection_keeps_rgw_outside_transaction_and_retries_only_upsert(
    db_session,
    monkeypatch,
):
    endpoint = StorageEndpoint(
        name="cost-boundary",
        endpoint_url="https://cost-boundary.example.test",
        provider="ceph",
        features=persisted_endpoint_features(
            "features:\n"
            "  admin:\n"
            "    enabled: true\n"
            "  usage:\n"
            "    enabled: true\n"
        ),
        is_default=True,
    )
    db_session.add(endpoint)
    db_session.commit()
    account = _seed_account(db_session, endpoint.id)
    account_id = int(account.id)

    class BoundaryAdmin:
        def __init__(self) -> None:
            self.usage_calls = 0
            self.bucket_calls = 0

        def get_usage(self, **_kwargs):
            assert db_session.in_transaction() is False
            self.usage_calls += 1
            return []

        def get_all_buckets(self, **_kwargs):
            assert db_session.in_transaction() is False
            self.bucket_calls += 1
            return [{"bucket": "bucket-1", "usage": {}}]

    fake_admin = BoundaryAdmin()
    monkeypatch.setattr(
        "app.services.app_settings_service.load_app_settings_for_db",
        lambda _db: _enabled_cost_settings(),
    )
    monkeypatch.setattr(
        "app.services.cost_collection_service.get_supervision_rgw_client",
        lambda _endpoint: fake_admin,
    )
    monkeypatch.setattr(
        "app.services.cost_collection_service.DataRetentionService.purge_all",
        lambda _self: {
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
    )
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "INSERT INTO cost_usage_daily",
    ) as matching_statements:
        result = CostCollector(db_session).collect_daily(date(2026, 9, 25))

    assert result.usage_records == 1
    assert result.storage_records == 1
    assert fake_admin.usage_calls == 1
    assert fake_admin.bucket_calls == 1
    assert len(matching_statements) == 2
    db_session.rollback()
    assert db_session.scalar(
        select(func.count()).select_from(CostUsageDaily).where(
            CostUsageDaily.s3_account_id == account_id
        )
    ) == 1
    assert db_session.scalar(
        select(func.count()).select_from(CostStorageDaily).where(
            CostStorageDaily.s3_account_id == account_id
        )
    ) == 1


def _assert_cost_disabled_error(exc: HTTPException) -> None:
    assert exc.status_code == 403
    assert exc.detail == {
        "code": "cost_disabled",
        "message": "Cost is disabled",
    }


def test_manager_cost_global_disable_uses_structured_error(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint.id)
    monkeypatch.setattr(
        "app.routers.manager.cost.load_app_settings_for_db",
        lambda _db: AppSettings(),
    )

    with pytest.raises(HTTPException) as exc_info:
        manager_cost_me(
            month="2026-01",
            context=S3ExecutionContext.from_account(account),
            db=db_session,
        )

    _assert_cost_disabled_error(exc_info.value)


def test_portal_cost_global_disable_uses_structured_error(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint.id)
    user = User(email="cost-disabled@example.test", hashed_password="x", role="ui_user")
    db_session.add(user)
    db_session.commit()
    access = AccountAccess(
        account=account,
        actor=user,
        membership=None,
        capabilities=AccountCapabilities(),
        portal_role="portal_user",
    )
    monkeypatch.setattr(
        "app.routers.portal_cost.load_app_settings_for_db",
        lambda _db: AppSettings(),
    )

    with pytest.raises(HTTPException) as exc_info:
        portal_cost_me(month="2026-01", access=access, db=db_session)

    _assert_cost_disabled_error(exc_info.value)


def test_manager_cost_requires_targeted_subject_opt_in(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint.id)
    settings = _enabled_cost_settings()
    monkeypatch.setattr(
        "app.routers.manager.cost.load_app_settings_for_db",
        lambda _db: settings,
    )
    context = S3ExecutionContext.from_account(account)
    context.source_account = None

    with pytest.raises(HTTPException) as exc_info:
        manager_cost_me(month="2026-01", context=context, db=db_session)

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == "Cost estimation is disabled for this Manager context"


def test_manager_cost_returns_estimate_after_targeted_opt_in(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint.id)
    account.feature_overrides = {"cost_estimation": True}
    db_session.commit()
    settings = _enabled_cost_settings()
    monkeypatch.setattr(
        "app.routers.manager.cost.load_app_settings_for_db",
        lambda _db: settings,
    )
    captured = {}
    monkeypatch.setattr(
        "app.routers.manager.cost.CostService.subject_detail",
        lambda _self, month, endpoint_id, subject_type, subject_id: captured.update(
            month=month,
            endpoint_id=endpoint_id,
            subject_type=subject_type,
            subject_id=subject_id,
        ) or SimpleNamespace(subject_id=subject_id),
    )

    context = S3ExecutionContext.from_account(account)
    context.source_account = None
    result = manager_cost_me(
        month="2026-01",
        context=context,
        db=db_session,
    )

    assert result.subject_id == account.id
    assert captured == {
        "month": "2026-01",
        "endpoint_id": endpoint.id,
        "subject_type": "account",
        "subject_id": account.id,
    }


def test_manager_cost_returns_estimate_for_opted_in_s3_user(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    user = _seed_s3_user(db_session, endpoint.id)
    monkeypatch.setattr(
        "app.routers.manager.cost.load_app_settings_for_db",
        lambda _db: _enabled_cost_settings(),
    )
    captured = {}
    monkeypatch.setattr(
        "app.routers.manager.cost.CostService.subject_detail",
        lambda _self, month, endpoint_id, subject_type, subject_id: captured.update(
            month=month,
            endpoint_id=endpoint_id,
            subject_type=subject_type,
            subject_id=subject_id,
        ) or SimpleNamespace(subject_id=subject_id),
    )

    context = S3ExecutionContext.from_s3_user(user)
    context.source_s3_user = None
    result = manager_cost_me(
        month="2026-01",
        context=context,
        db=db_session,
    )

    assert result.subject_id == user.id
    assert captured == {
        "month": "2026-01",
        "endpoint_id": endpoint.id,
        "subject_type": "s3_user",
        "subject_id": user.id,
    }


def test_portal_cost_requires_project_opt_in(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint.id)
    user = User(email="cost-portal@example.test", hashed_password="x", role="ui_user")
    db_session.add(user)
    db_session.commit()
    access = AccountAccess(
        account=account,
        actor=user,
        membership=None,
        capabilities=AccountCapabilities(),
        portal_role="portal_user",
    )
    monkeypatch.setattr(
        "app.routers.portal_cost.load_app_settings_for_db",
        lambda _db: _enabled_cost_settings(),
    )
    monkeypatch.setattr(
        "app.routers.portal_cost.PortalService.get_effective_portal_settings",
        lambda _self, _account: SimpleNamespace(cost_estimation_enabled=False),
    )

    with pytest.raises(HTTPException) as exc_info:
        portal_cost_me(month="2026-01", access=access, db=db_session)

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == "Cost estimation is disabled for this Portal project"


def test_portal_cost_returns_estimate_after_project_opt_in(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint.id)
    user = User(email="cost-portal-opt-in@example.test", hashed_password="x", role="ui_user")
    db_session.add(user)
    db_session.commit()
    access = AccountAccess(
        account=account,
        actor=user,
        membership=None,
        capabilities=AccountCapabilities(),
        portal_role="portal_user",
    )
    monkeypatch.setattr(
        "app.routers.portal_cost.load_app_settings_for_db",
        lambda _db: _enabled_cost_settings(),
    )
    monkeypatch.setattr(
        "app.routers.portal_cost.PortalService.get_effective_portal_settings",
        lambda _self, _account: SimpleNamespace(cost_estimation_enabled=True),
    )
    captured = {}
    monkeypatch.setattr(
        "app.routers.portal_cost.CostService.subject_detail",
        lambda _self, month, endpoint_id, subject_type, subject_id: captured.update(
            month=month,
            endpoint_id=endpoint_id,
            subject_type=subject_type,
            subject_id=subject_id,
        ) or SimpleNamespace(subject_id=subject_id),
    )

    result = portal_cost_me(month="2026-01", access=access, db=db_session)

    assert result.subject_id == account.id
    assert captured == {
        "month": "2026-01",
        "endpoint_id": endpoint.id,
        "subject_type": "account",
        "subject_id": account.id,
    }


def test_parse_cost_month():
    period = parse_cost_month("2026-01")
    assert period.start == date(2026, 1, 1)
    assert period.end == date(2026, 2, 1)
    assert period.days_in_month == 31


def test_cost_collection_returns_structured_errors_without_exception_detail(db_session, monkeypatch):
    endpoint = StorageEndpoint(
        name="cost-error-endpoint",
        endpoint_url="https://cost-error.example.test",
        provider="ceph",
        features=persisted_endpoint_features("features:\n  admin:\n    enabled: true\n"),
        is_default=False,
    )
    db_session.add(endpoint)
    db_session.commit()
    db_session.refresh(endpoint)

    class GeneralSettings:
        cost_enabled = True

    class AppSettings:
        general = GeneralSettings()

    monkeypatch.setattr("app.services.app_settings_service.load_app_settings_for_db", lambda _db: AppSettings())
    monkeypatch.setattr(
        "app.services.cost_collection_service.get_supervision_rgw_client",
        lambda _endpoint: (_ for _ in ()).throw(RGWAdminError("secret upstream detail")),
    )
    monkeypatch.setattr(
        "app.services.cost_collection_service.DataRetentionService.purge_all",
        lambda _self: {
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
    )

    result = CostCollector(db_session).collect_daily(date(2026, 9, 25))

    assert result.errors == [
        CostEndpointCollectionError(
            stage="endpoint",
            endpoint_id=endpoint.id,
        )
    ]
    assert "secret upstream detail" not in repr(result)


def test_cost_collection_does_not_hide_unexpected_supervision_client_errors(db_session, monkeypatch):
    endpoint = StorageEndpoint(
        name="cost-programming-error-endpoint",
        endpoint_url="https://cost-error.example.test",
        provider="ceph",
        features=persisted_endpoint_features("features:\n  admin:\n    enabled: true\n"),
        is_default=False,
    )
    db_session.add(endpoint)
    db_session.commit()

    class GeneralSettings:
        cost_enabled = True

    class AppSettings:
        general = GeneralSettings()

    monkeypatch.setattr("app.services.app_settings_service.load_app_settings_for_db", lambda _db: AppSettings())
    monkeypatch.setattr(
        "app.services.cost_collection_service.get_supervision_rgw_client",
        lambda _endpoint: (_ for _ in ()).throw(TypeError("unexpected supervision client bug")),
    )

    with pytest.raises(TypeError, match="unexpected supervision client bug"):
        CostCollector(db_session).collect_daily(date(2026, 9, 25))


def test_cost_subject_collection_only_absorbs_domain_collection_errors(db_session):
    endpoint = _seed_endpoint(db_session)
    _seed_account(db_session, endpoint.id)
    _seed_s3_user(db_session, endpoint.id)
    collector = CostCollector(db_session)
    subjects = collector._load_subjects(endpoint)
    for subject in subjects:
        db_session.expunge(subject.principal)
    db_session.expunge(endpoint)
    db_session.rollback()

    created, errors = collector._collect_subjects(
        stage="storage",
        endpoint=endpoint,
        subjects=subjects,
        operation=lambda subject: (_ for _ in ()).throw(ValueError("invalid measurement"))
        if subject.kind == "account"
        else None,
    )

    assert created == 1
    assert len(errors) == 1
    assert errors[0].stage == "storage"
    assert errors[0].subject == "account"

    with pytest.raises(RuntimeError, match="database write failed"):
        collector._collect_subjects(
            stage="storage",
            endpoint=endpoint,
            subjects=subjects,
            operation=lambda _subject: (_ for _ in ()).throw(RuntimeError("database write failed")),
        )


def test_cost_usage_collection_uses_half_open_daily_window(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint.id)
    collector = CostCollector(db_session)
    subject = collector._load_subjects(endpoint)[0]
    start = datetime(2026, 1, 1)
    end = start + timedelta(days=1)
    captured: dict[str, datetime] = {}

    class FakeRgwAdmin:
        def get_usage(self, **_kwargs):
            return []

    def fake_aggregate(_entries, *, start, end):
        captured["start"] = start
        captured["end"] = end
        return {"totals": {}, "category_breakdown": []}

    monkeypatch.setattr(
        "app.services.cost_collection_service.aggregate_usage",
        fake_aggregate,
    )
    monkeypatch.setattr(collector, "_upsert_usage", lambda **_kwargs: None)

    collector._collect_usage_subject(
        FakeRgwAdmin(), endpoint, date(2026, 1, 1), start, end, subject
    )

    assert captured == {
        "start": start,
        "end": end - timedelta(microseconds=1),
    }


def test_cost_daily_upsert_rolls_back_when_commit_fails(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint.id)
    collector = CostCollector(db_session)

    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            collector._upsert_usage(
                day=date(2026, 1, 1),
                endpoint_id=endpoint.id,
                s3_account_id=account.id,
                s3_user_id=None,
                bytes_in=1,
                bytes_out=2,
                ops_total=3,
                ops_breakdown={"get": 3},
            )

    assert db_session.scalar(select(func.count()).select_from(CostUsageDaily)) == 0


def test_cost_bucket_stats_accept_explicit_empty_usage_map(db_session):
    collector = CostCollector(db_session)

    class FakeRgwAdmin:
        def get_all_buckets(self, **_kwargs):
            return [{"bucket": "empty", "usage": {}}]

    total_bytes, total_objects = collector._collect_bucket_stats(
        FakeRgwAdmin(), "empty-user"
    )

    assert total_bytes == 0
    assert total_objects == 0


def test_cost_bucket_stats_reject_incomplete_measurement(db_session, monkeypatch):
    collector = CostCollector(db_session)

    class FakeRgwAdmin:
        def get_all_buckets(self, **_kwargs):
            return [{"bucket": "partial", "usage": {"rgw.main": {"size": 42}}}]

    monkeypatch.setattr(
        "app.services.cost_collection_service.extract_usage_stats",
        lambda _usage: (42, None),
    )

    with pytest.raises(ValueError, match="RGW bucket statistics are incomplete"):
        collector._collect_bucket_stats(FakeRgwAdmin(), "partial-user")


def test_cost_ops_breakdown_requires_integer_values():
    assert validate_ops_breakdown({"get": 12, "put": 3}) == {
        "get": 12,
        "put": 3,
    }
    for value in ('{"get":12}', [], {"get": "12"}, {"get": True}):
        with pytest.raises(ValueError):
            validate_ops_breakdown(value)


def test_cost_summary_and_cost(db_session):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint.id)

    day_one = date(2026, 1, 10)
    day_two = date(2026, 1, 11)

    db_session.add_all(
        [
            CostUsageDaily(
                day=day_one,
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                bytes_in=1024,
                bytes_out=2048,
                ops_total=1000,
                source="rgw_admin_usage",
                collected_at=utcnow(),
            ),
            CostUsageDaily(
                day=day_two,
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                bytes_in=2048,
                bytes_out=4096,
                ops_total=500,
                source="rgw_admin_usage",
                collected_at=utcnow(),
            ),
            CostStorageDaily(
                day=day_one,
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                total_bytes=100,
                total_objects=10,
                source="rgw_admin_bucket_stats",
                collected_at=utcnow(),
            ),
            CostStorageDaily(
                day=day_two,
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                total_bytes=300,
                total_objects=20,
                source="rgw_admin_bucket_stats",
                collected_at=utcnow(),
            ),
        ]
    )

    model = CostModel(
        id=1,
        currency="EUR",
        storage_gb_month_price=1.0,
        egress_gb_price=2.0,
        ingress_gb_price=0.5,
        requests_per_1000_price=3.0,
        created_at=utcnow(),
        updated_at=utcnow(),
    )
    db_session.add(model)
    db_session.commit()

    service = CostService(db_session)
    summary = service.summary("2026-01", endpoint.id)

    assert summary.usage.bytes_in == 3072
    assert summary.usage.bytes_out == 6144
    assert summary.usage.ops_total == 1500
    assert summary.storage.avg_bytes == 200
    assert summary.coverage.days_collected == 2
    assert summary.coverage.storage_days_collected == 2
    assert summary.coverage.usage_days_collected == 2

    assert summary.cost is not None
    assert summary.cost.currency == "EUR"
    assert summary.cost.pricing_source == "global"
    assert summary.cost.total_cost is not None
    assert summary.cost.total_cost > 0


def test_cost_endpoint_override_completely_replaces_global_rates(db_session):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint.id)
    db_session.add_all(
        [
            CostModel(
                id=1,
                currency="EUR",
                storage_gb_month_price=1,
                egress_gb_price=1,
                ingress_gb_price=1,
                requests_per_1000_price=1,
                created_at=utcnow(),
                updated_at=utcnow(),
            ),
            CostEndpointOverride(
                storage_endpoint_id=endpoint.id,
                storage_gb_month_price=0,
                egress_gb_price=0,
                ingress_gb_price=0,
                requests_per_1000_price=7,
                created_at=utcnow(),
                updated_at=utcnow(),
            ),
            CostUsageDaily(
                day=date(2026, 1, 5),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                bytes_in=1024**3,
                bytes_out=1024**3,
                ops_total=2000,
                source="rgw_admin_usage",
                collected_at=utcnow(),
            ),
            CostStorageDaily(
                day=date(2026, 1, 5),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                total_bytes=1024**3,
                total_objects=1,
                source="rgw_admin_bucket_stats",
                collected_at=utcnow(),
            ),
        ]
    )
    db_session.commit()

    cost = CostService(db_session).summary("2026-01", endpoint.id).cost

    assert cost is not None
    assert cost.pricing_source == "endpoint_override"
    assert cost.storage_cost == 0
    assert cost.ingress_cost == 0
    assert cost.egress_cost == 0
    assert cost.requests_cost == 14
    assert cost.total_cost == 14


def test_cost_usage_remains_available_without_configured_model(db_session):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint.id)
    db_session.add(
        CostUsageDaily(
            day=date(2026, 1, 5),
            storage_endpoint_id=endpoint.id,
            s3_account_id=account.id,
            bytes_in=10,
            bytes_out=20,
            ops_total=30,
            source="rgw_admin_usage",
            collected_at=utcnow(),
        )
    )
    db_session.commit()

    summary = CostService(db_session).summary("2026-01", endpoint.id)

    assert summary.usage.bytes_in == 10
    assert summary.usage.bytes_out == 20
    assert summary.usage.ops_total == 30
    assert summary.cost is None


def test_cost_subject_detail_and_export(db_session):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint.id)

    db_session.add(
        CostUsageDaily(
            day=date(2026, 1, 5),
            storage_endpoint_id=endpoint.id,
            s3_account_id=account.id,
            bytes_in=0,
            bytes_out=1024,
            ops_total=100,
            source="rgw_admin_usage",
            collected_at=utcnow(),
        )
    )
    db_session.add(
        CostStorageDaily(
            day=date(2026, 1, 5),
            storage_endpoint_id=endpoint.id,
            s3_account_id=account.id,
            total_bytes=2048,
            total_objects=5,
            source="rgw_admin_bucket_stats",
            collected_at=utcnow(),
        )
    )
    db_session.commit()

    service = CostService(db_session)
    subjects = service.list_subjects(
        CostSubjectListingRequest(
            month="2026-01",
            endpoint_id=endpoint.id,
            subject_type="account",
            page_size=50,
        )
    )
    detail = service.subject_detail("2026-01", endpoint.id, "account", account.id)

    assert subjects.items[0].rgw_identifier == account.rgw_user_uid
    assert detail.subject_id == account.id
    assert detail.rgw_identifier == account.rgw_user_uid
    assert detail.usage.bytes_out == 1024
    assert detail.storage.avg_bytes == 2048
    assert detail.coverage.days_collected == 1
    assert detail.coverage.storage_days_collected == 1
    assert detail.coverage.usage_days_collected == 1
    assert len(detail.daily) == 1

    filename, payload = service.export_csv("2026-01", endpoint.id)
    assert filename.startswith("cost-2026-01")
    assert "subject_type" in payload
    assert str(account.id) in payload
    assert account.rgw_user_uid in payload


def test_cost_subject_listing_resolves_pricing_once_per_endpoint(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    _seed_account(db_session, endpoint.id)
    db_session.add(
        S3Account(
            name="secondary-account",
            rgw_account_id="RGW12345678901234568",
            rgw_user_uid="rgw12345678901234568-admin",
            storage_endpoint_id=endpoint.id,
        )
    )
    db_session.commit()

    service = CostService(db_session)
    original_resolve_model = service.queries.resolve_model
    resolved_endpoint_ids: list[int | None] = []

    def resolve_model(endpoint_id: int | None):
        resolved_endpoint_ids.append(endpoint_id)
        return original_resolve_model(endpoint_id)

    monkeypatch.setattr(service.queries, "resolve_model", resolve_model)

    subjects = service.list_subjects(
        CostSubjectListingRequest(
            month="2026-01",
            endpoint_id=endpoint.id,
            subject_type="account",
            page_size=50,
        )
    )

    assert subjects.total == 2
    assert resolved_endpoint_ids == [endpoint.id]


def test_cost_s3_user_subject_detail_uses_user_scoped_daily_rows(db_session):
    endpoint = _seed_endpoint(db_session)
    user = _seed_s3_user(db_session, endpoint.id)
    db_session.add_all(
        [
            CostUsageDaily(
                day=date(2026, 1, 5),
                storage_endpoint_id=endpoint.id,
                s3_user_id=user.id,
                bytes_in=256,
                bytes_out=512,
                ops_total=12,
                source="rgw_admin_usage",
                collected_at=utcnow(),
            ),
            CostStorageDaily(
                day=date(2026, 1, 5),
                storage_endpoint_id=endpoint.id,
                s3_user_id=user.id,
                total_bytes=4096,
                total_objects=3,
                source="rgw_admin_bucket_stats",
                collected_at=utcnow(),
            ),
        ]
    )
    db_session.commit()

    detail = CostService(db_session).subject_detail(
        "2026-01",
        endpoint.id,
        "s3_user",
        user.id,
    )

    assert detail.subject_id == user.id
    assert detail.subject_type == "s3_user"
    assert detail.rgw_identifier == user.rgw_user_uid
    assert detail.usage.bytes_in == 256
    assert detail.usage.bytes_out == 512
    assert detail.storage.avg_bytes == 4096
    assert detail.storage.total_objects == 3


def test_admin_cost_subject_detail_includes_scoped_twelve_month_history(db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint.id)
    other_account = S3Account(
        name="other-account",
        rgw_account_id="RGW99999999999999999",
        rgw_user_uid="other-account-admin",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(other_account)
    db_session.flush()
    db_session.add_all(
        [
            CostModel(
                id=1,
                currency="EUR",
                storage_gb_month_price=0,
                egress_gb_price=0,
                ingress_gb_price=0,
                requests_per_1000_price=1,
                created_at=utcnow(),
                updated_at=utcnow(),
            ),
            CostUsageDaily(
                day=date(2026, 6, 10),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                bytes_in=0,
                bytes_out=0,
                ops_total=1000,
                ops_breakdown={"get": 700, "put": 300},
                source="rgw_admin_usage",
                collected_at=utcnow(),
            ),
            CostUsageDaily(
                day=date(2026, 7, 10),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                bytes_in=0,
                bytes_out=0,
                ops_total=2000,
                ops_breakdown={"get": 1500, "put": 500},
                source="rgw_admin_usage",
                collected_at=utcnow(),
            ),
            CostUsageDaily(
                day=date(2026, 7, 10),
                storage_endpoint_id=endpoint.id,
                s3_account_id=other_account.id,
                bytes_in=0,
                bytes_out=0,
                ops_total=999000,
                source="rgw_admin_usage",
                collected_at=utcnow(),
            ),
        ]
    )
    db_session.commit()
    monkeypatch.setattr(admin_cost_service, "load_app_settings_for_db", lambda _db: _enabled_cost_settings())

    detail = AdminCostService(db_session).subject_detail("2026-07", endpoint.id, "account", account.id)

    assert len(detail.history) == 12
    assert detail.history[0].month == "2025-08"
    assert detail.history[-1].month == "2026-07"
    assert detail.history[-2].cost is not None
    assert detail.history[-2].cost.total_cost == pytest.approx(1)
    assert detail.history[-1].cost is not None
    assert detail.history[-1].cost.total_cost == pytest.approx(2)
    assert detail.usage.ops_breakdown == {"get": 1500, "put": 500}


def test_cost_subject_detail_types_missing_subject_separately_from_invalid_input(db_session):
    endpoint = _seed_endpoint(db_session)
    service = CostService(db_session)

    with pytest.raises(CostSubjectNotFoundError, match="Subject not found"):
        service.subject_detail("2026-01", endpoint.id, "account", 999)

    with pytest.raises(ValueError, match="Invalid subject type"):
        service.subject_detail("2026-01", endpoint.id, "invalid", 999)

    with pytest.raises(ValueError, match="Invalid month format"):
        service.subject_detail("invalid", endpoint.id, "account", 999)


@pytest.mark.parametrize(
    ("subject_type", "subject_id", "month", "expected_status"),
    [
        ("account", 999, "2026-01", 404),
        ("invalid", 999, "2026-01", 400),
        ("account", 999, "invalid", 400),
    ],
)
def test_admin_cost_subject_detail_distinguishes_missing_from_invalid_input(
    client,
    db_session,
    monkeypatch,
    subject_type,
    subject_id,
    month,
    expected_status,
):
    endpoint = _seed_endpoint(db_session)
    monkeypatch.setattr(admin_cost_service, "load_app_settings_for_db", lambda _db: _enabled_cost_settings())

    response = client.get(
        f"/api/admin/cost/subject/{subject_type}/{subject_id}",
        params={"month": month, "endpoint_id": endpoint.id},
    )

    assert response.status_code == expected_status, response.text


def test_admin_cost_service_rejects_missing_and_non_ceph_endpoints(db_session, monkeypatch):
    monkeypatch.setattr(admin_cost_service, "load_app_settings_for_db", lambda _db: _enabled_cost_settings())
    service = AdminCostService(db_session)

    with pytest.raises(ValueError, match="Endpoint not found"):
        service.summary("2026-01", 999)

    endpoint = StorageEndpoint(
        name="s3-generic",
        endpoint_url="https://s3.example.test",
        provider="aws",
        is_default=False,
    )
    db_session.add(endpoint)
    db_session.commit()

    with pytest.raises(ValueError, match="not a Ceph endpoint"):
        service.summary("2026-01", endpoint.id)


def test_admin_cost_routes_preserve_feature_and_endpoint_status_codes(client, db_session, monkeypatch):
    disabled = AppSettings()
    disabled.general.cost_enabled = False
    monkeypatch.setattr(admin_cost_service, "load_app_settings_for_db", lambda _db: disabled)

    response = client.get("/api/admin/cost/summary", params={"month": "2026-01"})
    assert response.status_code == 403, response.text
    assert response.json()["detail"] == {
        "code": "cost_disabled",
        "message": "Cost is disabled",
    }

    monkeypatch.setattr(admin_cost_service, "load_app_settings_for_db", lambda _db: _enabled_cost_settings())
    response = client.get(
        "/api/admin/cost/summary",
        params={"month": "2026-01", "endpoint_id": 999},
    )
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Endpoint not found"

    endpoint = StorageEndpoint(
        name="aws-cost",
        endpoint_url="https://s3.amazonaws.com",
        provider="aws",
        is_default=False,
    )
    db_session.add(endpoint)
    db_session.commit()

    response = client.get(
        "/api/admin/cost/summary",
        params={"month": "2026-01", "endpoint_id": endpoint.id},
    )
    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "This endpoint is not a Ceph endpoint"


def test_admin_cost_openapi_uses_canonical_subject_type_query_parameter():
    paths = app.openapi()["paths"]

    for path in (
        "/api/admin/cost/subjects",
        "/api/admin/cost/analytics",
        "/api/admin/cost/export.csv",
    ):
        parameter_names = {
            parameter["name"]
            for parameter in paths[path]["get"]["parameters"]
            if parameter["in"] == "query"
        }
        assert "subject_type" in parameter_names
        assert "type" not in parameter_names


@pytest.mark.parametrize(
    "params",
    [
        {"sort_by": "unknown"},
        {"sort_dir": "sideways"},
        {"subject_type": "unknown"},
    ],
)
def test_admin_cost_subjects_reject_invalid_listing_contract(client, params):
    response = client.get(
        "/api/admin/cost/subjects",
        params={"month": "2026-01", **params},
    )

    assert response.status_code == 422, response.text


def test_cost_coverage_tracks_storage_and_usage_days_separately(db_session):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint.id)

    db_session.add_all(
        [
            CostUsageDaily(
                day=date(2026, 1, 5),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                bytes_in=100,
                bytes_out=200,
                ops_total=10,
                source="rgw_admin_usage",
                collected_at=utcnow(),
            ),
            CostUsageDaily(
                day=date(2026, 1, 6),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                bytes_in=300,
                bytes_out=400,
                ops_total=20,
                source="rgw_admin_usage",
                collected_at=utcnow(),
            ),
            CostStorageDaily(
                day=date(2026, 1, 5),
                storage_endpoint_id=endpoint.id,
                s3_account_id=account.id,
                total_bytes=2048,
                total_objects=5,
                source="rgw_admin_bucket_stats",
                collected_at=utcnow(),
            ),
        ]
    )
    db_session.commit()

    service = CostService(db_session)

    summary = service.summary("2026-01", endpoint.id)
    assert summary.coverage.days_collected == 2
    assert summary.coverage.storage_days_collected == 1
    assert summary.coverage.usage_days_collected == 2

    detail = service.subject_detail("2026-01", endpoint.id, "account", account.id)
    assert detail.coverage.days_collected == 2
    assert detail.coverage.storage_days_collected == 1
    assert detail.coverage.usage_days_collected == 2


def test_cost_subjects_merge_endpoints_and_types_with_global_search_pagination_and_csv(db_session):
    endpoint_a = _seed_endpoint(db_session)
    endpoint_b = StorageEndpoint(
        name="ceph-secondary",
        endpoint_url="http://rgw-secondary.local",
        provider="ceph",
        is_default=False,
    )
    db_session.add(endpoint_b)
    db_session.commit()

    account_a = _seed_account(db_session, endpoint_a.id)
    user_a = _seed_s3_user(db_session, endpoint_a.id)
    account_b = S3Account(
        name="zeta-account",
        rgw_account_id="RGW22222222222222222",
        rgw_user_uid="secondary-account-admin",
        storage_endpoint_id=endpoint_b.id,
    )
    user_b = S3User(
        name="alpha-user",
        rgw_user_uid="secondary-user",
        rgw_access_key="SECONDARY-AK",
        rgw_secret_key="SECONDARY-SK",
        storage_endpoint_id=endpoint_b.id,
        feature_overrides={"cost_estimation": True},
    )
    db_session.add_all([account_b, user_b])
    db_session.flush()
    db_session.add_all(
        [
            CostUsageDaily(
                day=date(2026, 1, 5),
                storage_endpoint_id=endpoint_b.id,
                s3_account_id=account_b.id,
                bytes_in=200,
                bytes_out=0,
                ops_total=0,
                source="rgw_admin_usage",
                collected_at=utcnow(),
            ),
            CostUsageDaily(
                day=date(2026, 1, 5),
                storage_endpoint_id=endpoint_b.id,
                s3_user_id=user_b.id,
                bytes_in=300,
                bytes_out=0,
                ops_total=0,
                source="rgw_admin_usage",
                collected_at=utcnow(),
            ),
        ]
    )
    db_session.commit()

    service = CostService(db_session)

    merged = service.list_subjects(CostSubjectListingRequest(month="2026-01", page_size=10))
    assert merged.total == 4
    assert [item.name for item in merged.items] == ["acme", "alpha-user", "cost-user", "zeta-account"]
    assert {
        (item.storage_endpoint_id, item.storage_endpoint_name, item.subject_type)
        for item in merged.items
    } == {
        (endpoint_a.id, endpoint_a.name, "account"),
        (endpoint_a.id, endpoint_a.name, "s3_user"),
        (endpoint_b.id, endpoint_b.name, "account"),
        (endpoint_b.id, endpoint_b.name, "s3_user"),
    }

    second_page = service.list_subjects(
        CostSubjectListingRequest(month="2026-01", page=2, page_size=2)
    )
    assert second_page.total == 4
    assert [item.name for item in second_page.items] == ["cost-user", "zeta-account"]
    assert second_page.has_next is False

    endpoint_search = service.list_subjects(
        CostSubjectListingRequest(
            month="2026-01",
            page_size=10,
            search="SECONDARY",
        )
    )
    assert {item.name for item in endpoint_search.items} == {"alpha-user", "zeta-account"}

    identifier_search = service.list_subjects(
        CostSubjectListingRequest(
            month="2026-01",
            page_size=10,
            search=account_a.rgw_user_uid,
        )
    )
    assert [item.name for item in identifier_search.items] == [account_a.name]

    users_only = service.list_subjects(
        CostSubjectListingRequest(
            month="2026-01",
            subject_type="s3_user",
            page_size=10,
            sort_by="endpoint",
        )
    )
    assert users_only.total == 2
    assert {item.subject_id for item in users_only.items} == {user_a.id, user_b.id}

    ingress_desc = service.list_subjects(
        CostSubjectListingRequest(
            month="2026-01",
            page_size=10,
            sort_by="ingress",
            sort_dir="desc",
        )
    )
    assert [item.name for item in ingress_desc.items[:2]] == [user_b.name, account_b.name]

    filename, payload = service.export_csv("2026-01", None, "all")
    assert filename == "cost-2026-01-all-endpoints.csv"
    assert "storage_endpoint_id,storage_endpoint_name,subject_type" in payload
    assert endpoint_a.name in payload
    assert endpoint_b.name in payload
    assert account_b.name in payload
    assert user_b.name in payload


def test_cost_analytics_reconciles_endpoints_pricing_top_ten_and_history(db_session):
    endpoint_a = _seed_endpoint(db_session)
    endpoint_b = StorageEndpoint(
        name="ceph-secondary",
        endpoint_url="http://rgw-secondary.local",
        provider="ceph",
        is_default=False,
    )
    non_ceph_endpoint = StorageEndpoint(
        name="aws-ignored",
        endpoint_url="https://s3.example.test",
        provider="aws",
        is_default=False,
    )
    db_session.add_all([endpoint_b, non_ceph_endpoint])
    db_session.commit()

    account = _seed_account(db_session, endpoint_a.id)
    non_ceph_user = S3User(
        name="ignored-user",
        rgw_user_uid="ignored-user",
        rgw_access_key="IGNORED-AK",
        rgw_secret_key="IGNORED-SK",
        storage_endpoint_id=non_ceph_endpoint.id,
        feature_overrides={"cost_estimation": True},
    )
    db_session.add(non_ceph_user)
    users = []
    for index in range(1, 12):
        user = S3User(
            name=f"user-{index:02d}",
            rgw_user_uid=f"secondary-user-{index:02d}",
            rgw_access_key=f"SECONDARY-AK-{index:02d}",
            rgw_secret_key=f"SECONDARY-SK-{index:02d}",
            storage_endpoint_id=endpoint_b.id,
            feature_overrides={"cost_estimation": True},
        )
        db_session.add(user)
        users.append(user)
    db_session.flush()

    db_session.add_all(
        [
            CostModel(
                id=1,
                currency="EUR",
                storage_gb_month_price=0,
                egress_gb_price=0,
                ingress_gb_price=0,
                requests_per_1000_price=1,
                created_at=utcnow(),
                updated_at=utcnow(),
            ),
            CostEndpointOverride(
                storage_endpoint_id=endpoint_b.id,
                storage_gb_month_price=0,
                egress_gb_price=0,
                ingress_gb_price=0,
                requests_per_1000_price=2,
                created_at=utcnow(),
                updated_at=utcnow(),
            ),
            CostUsageDaily(
                day=date(2026, 1, 5),
                storage_endpoint_id=endpoint_a.id,
                s3_account_id=account.id,
                bytes_in=0,
                bytes_out=0,
                ops_total=1000,
                source="rgw_admin_usage",
                collected_at=utcnow(),
            ),
            CostUsageDaily(
                day=date(2026, 1, 5),
                storage_endpoint_id=non_ceph_endpoint.id,
                s3_user_id=non_ceph_user.id,
                bytes_in=0,
                bytes_out=0,
                ops_total=999000,
                source="rgw_admin_usage",
                collected_at=utcnow(),
            ),
        ]
    )
    for index, user in enumerate(users, start=1):
        db_session.add(
            CostUsageDaily(
                day=date(2026, 1, 5),
                storage_endpoint_id=endpoint_b.id,
                s3_user_id=user.id,
                bytes_in=0,
                bytes_out=0,
                ops_total=index * 1000,
                source="rgw_admin_usage",
                collected_at=utcnow(),
            )
        )
    db_session.commit()

    service = CostService(db_session)
    result = service.analytics("2026-01", None, "all")

    assert result.summary.cost is not None
    assert result.summary.cost.total_cost == pytest.approx(133)
    assert result.summary.cost.pricing_source == "mixed"
    assert result.summary.coverage.days_collected == 1

    assert [entry.storage_endpoint_id for entry in result.by_endpoint] == [endpoint_b.id, endpoint_a.id]
    assert [entry.cost.total_cost for entry in result.by_endpoint if entry.cost] == pytest.approx([132, 1])
    assert sum(entry.cost.total_cost for entry in result.by_endpoint if entry.cost) == pytest.approx(
        result.summary.cost.total_cost
    )

    assert len(result.top_subjects) == 10
    assert result.top_subjects[0].name == "user-11"
    assert result.top_subjects[-1].name == "user-02"
    assert result.concentration.top_five_cost == pytest.approx(90)
    assert result.concentration.other_cost == pytest.approx(43)
    assert result.concentration.top_five_ratio == pytest.approx(90 / 133)

    assert len(result.history) == 12
    assert result.history[0].month == "2025-02"
    assert result.history[-1].month == "2026-01"

    accounts_only = service.analytics("2026-01", None, "account")
    assert accounts_only.subject_type == "account"
    assert accounts_only.summary.usage.ops_total == 1000
    assert accounts_only.summary.cost is not None
    assert accounts_only.summary.cost.total_cost == pytest.approx(1)
    assert [entry.storage_endpoint_id for entry in accounts_only.by_endpoint] == [endpoint_a.id]
    assert [entry.name for entry in accounts_only.top_subjects] == [account.name]

    no_data = service.analytics("2026-02", None, "all")
    assert no_data.summary.coverage.days_collected == 0
    assert no_data.by_endpoint == []
    assert no_data.top_subjects == []


def _legacy_subject_order(entries, sort_by, desc):
    """The pre-bounded Python listing order, kept as the ranking reference."""
    getters = {
        "cost": lambda entry: (
            entry.cost.total_cost if entry.cost and entry.cost.total_cost is not None else -1
        ),
        "egress": lambda entry: entry.usage.bytes_out,
        "ingress": lambda entry: entry.usage.bytes_in,
        "storage": lambda entry: entry.storage.avg_bytes or 0,
        "requests": lambda entry: entry.usage.ops_total,
        "endpoint": lambda entry: entry.storage_endpoint_name.casefold(),
        "name": lambda entry: entry.name.casefold(),
    }
    return sorted(entries, key=getters[sort_by], reverse=desc)


def test_cost_subject_listing_sql_ranking_matches_the_python_reference(db_session):
    endpoint_a = _seed_endpoint(db_session)
    endpoint_b = StorageEndpoint(
        name="ceph-beta",
        endpoint_url="http://rgw-beta.local",
        provider="ceph",
        is_default=False,
    )
    db_session.add(endpoint_b)
    db_session.commit()

    acc_alpha = S3Account(
        name="alpha-account", rgw_account_id="RGW33333333333333333",
        rgw_user_uid="alpha-admin", storage_endpoint_id=endpoint_a.id,
    )
    acc_bravo = S3Account(
        name="Bravo-account", rgw_account_id="RGW44444444444444444",
        rgw_user_uid="bravo-admin", storage_endpoint_id=endpoint_a.id,
    )
    user_charlie = S3User(
        name="charlie-user", rgw_user_uid="charlie-user", rgw_access_key="CHARLIE-AK",
        rgw_secret_key="CHARLIE-SK", storage_endpoint_id=endpoint_b.id,
        feature_overrides={"cost_estimation": True},
    )
    user_delta = S3User(
        name="delta-user", rgw_user_uid="delta-user", rgw_access_key="DELTA-AK",
        rgw_secret_key="DELTA-SK", storage_endpoint_id=endpoint_b.id,
        feature_overrides={"cost_estimation": True},
    )
    db_session.add_all([acc_alpha, acc_bravo, user_charlie, user_delta])
    db_session.add_all(
        [
            CostModel(
                id=1, currency="EUR", storage_gb_month_price=1, egress_gb_price=2,
                ingress_gb_price=0.5, requests_per_1000_price=3,
                created_at=utcnow(), updated_at=utcnow(),
            ),
            CostEndpointOverride(
                storage_endpoint_id=endpoint_b.id, storage_gb_month_price=2, egress_gb_price=2,
                ingress_gb_price=0.5, requests_per_1000_price=5,
                created_at=utcnow(), updated_at=utcnow(),
            ),
            # alpha: full telemetry under the global pricing.
            CostUsageDaily(
                day=date(2026, 1, 5), storage_endpoint_id=endpoint_a.id, s3_account_id=acc_alpha.id,
                bytes_in=100, bytes_out=200, ops_total=3000,
                source="rgw_admin_usage", collected_at=utcnow(),
            ),
            CostStorageDaily(
                day=date(2026, 1, 5), storage_endpoint_id=endpoint_a.id, s3_account_id=acc_alpha.id,
                total_bytes=400, total_objects=4, source="rgw_admin_bucket_stats", collected_at=utcnow(),
            ),
            CostStorageDaily(
                day=date(2026, 1, 6), storage_endpoint_id=endpoint_a.id, s3_account_id=acc_alpha.id,
                total_bytes=100, total_objects=1, source="rgw_admin_bucket_stats", collected_at=utcnow(),
            ),
            # charlie: telemetry under the endpoint override pricing.
            CostUsageDaily(
                day=date(2026, 1, 5), storage_endpoint_id=endpoint_b.id, s3_user_id=user_charlie.id,
                bytes_in=50, bytes_out=400, ops_total=1000,
                source="rgw_admin_usage", collected_at=utcnow(),
            ),
            CostStorageDaily(
                day=date(2026, 1, 5), storage_endpoint_id=endpoint_b.id, s3_user_id=user_charlie.id,
                total_bytes=100, total_objects=2, source="rgw_admin_bucket_stats", collected_at=utcnow(),
            ),
            # delta: a single request keeps every metric distinct from bravo.
            CostUsageDaily(
                day=date(2026, 1, 5), storage_endpoint_id=endpoint_b.id, s3_user_id=user_delta.id,
                bytes_in=0, bytes_out=1, ops_total=1,
                source="rgw_admin_usage", collected_at=utcnow(),
            ),
            # bravo: no observation at all.
        ]
    )
    db_session.commit()

    service = CostService(db_session)
    period = parse_cost_month("2026-01")
    reference = service._all_subject_summaries(period, None, "all")

    for sort_by in ("name", "endpoint", "cost", "egress", "ingress", "storage", "requests"):
        for sort_dir in ("asc", "desc"):
            ordered = service.list_subjects(
                CostSubjectListingRequest(
                    month="2026-01", page_size=100, sort_by=sort_by, sort_dir=sort_dir,
                )
            )
            assert ordered.total == 4
            expected = _legacy_subject_order(reference, sort_by, sort_dir == "desc")
            assert [(item.subject_type, item.subject_id) for item in ordered.items] == [
                (item.subject_type, item.subject_id) for item in expected
            ], (sort_by, sort_dir)


def test_cost_subject_listing_and_history_query_counts_stay_bounded(db_session):
    endpoint = _seed_endpoint(db_session)
    db_session.add_all(
        S3Account(
            name=f"bounded-account-{index}", rgw_account_id=f"RGW{500 + index:017d}",
            rgw_user_uid=f"bounded-admin-{index}", storage_endpoint_id=endpoint.id,
        )
        for index in range(5)
    )
    db_session.commit()
    endpoint_id = int(endpoint.id)

    service = CostService(db_session)
    statements: list[str] = []

    def capture_selects(_conn, _cursor, statement, *_args):
        if statement.startswith("SELECT"):
            statements.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture_selects)
    try:
        small = service.list_subjects(
            CostSubjectListingRequest(month="2026-01", endpoint_id=endpoint_id, page_size=200)
        )
        small_count = len(statements)
        statements.clear()

        # Grow the same endpoint inventory: twenty-five more subjects.
        db_session.add_all(
            S3Account(
                name=f"grown-account-{index}", rgw_account_id=f"RGW{600 + index:017d}",
                rgw_user_uid=f"grown-admin-{index}", storage_endpoint_id=endpoint_id,
            )
            for index in range(25)
        )
        db_session.commit()
        statements.clear()

        grown = service.list_subjects(
            CostSubjectListingRequest(month="2026-01", endpoint_id=endpoint_id, page_size=200)
        )
        grown_count = len(statements)
        statements.clear()

        # A second endpoint joins the scope; the bounded queries stay constant
        # while the pricing resolution follows the endpoints of the page.
        endpoint_b = StorageEndpoint(
            name="ceph-bounded", endpoint_url="http://rgw-bounded.local",
            provider="ceph", is_default=False,
        )
        db_session.add(endpoint_b)
        db_session.flush()
        endpoint_b_id = int(endpoint_b.id)
        db_session.add_all(
            S3Account(
                name=f"scoped-account-{index}", rgw_account_id=f"RGW{700 + index:017d}",
                rgw_user_uid=f"scoped-admin-{index}", storage_endpoint_id=endpoint_b_id,
            )
            for index in range(5)
        )
        db_session.commit()
        statements.clear()

        scoped = service.list_subjects(
            CostSubjectListingRequest(month="2026-01", endpoint_id=endpoint_b_id, page_size=200)
        )
        assert small.total == 5 and grown.total == 30 and scoped.total == 5
        assert grown_count == small_count
        statements.clear()

        wide = service.list_subjects(
            CostSubjectListingRequest(month="2026-01", page_size=200)
        )
        wide_count = len(statements)
        statements.clear()

        # The wide listing keeps the same query budget when the inventory of
        # both endpoints grows again.
        db_session.add_all(
            S3Account(
                name=f"wider-account-{index}", rgw_account_id=f"RGW{800 + index:017d}",
                rgw_user_uid=f"wider-admin-{index}", storage_endpoint_id=endpoint_b_id,
            )
            for index in range(25)
        )
        db_session.commit()
        statements.clear()

        wider = service.list_subjects(
            CostSubjectListingRequest(month="2026-01", page_size=200)
        )
        assert wide.total == 35 and wider.total == 60
        assert len(statements) == wide_count
        statements.clear()

        # The history reads the whole window in two range queries, whatever
        # the number of daily rows inside it.
        history_account = S3Account(
            name="history-account", rgw_account_id="RGW01234567890123456",
            rgw_user_uid="history-admin", storage_endpoint_id=endpoint_b_id,
        )
        db_session.add(history_account)
        db_session.flush()
        history_account_id = int(history_account.id)
        db_session.commit()
        statements.clear()

        history = service.subject_history("2026-01", endpoint_b_id, "account", history_account_id)
        history_count = len(statements)
        statements.clear()

        db_session.add_all(
            CostUsageDaily(
                day=date(2026, 1, day), storage_endpoint_id=endpoint_b_id,
                s3_account_id=history_account_id, bytes_in=day, bytes_out=day, ops_total=day,
                source="rgw_admin_usage", collected_at=utcnow(),
            )
            for day in range(1, 29)
        )
        db_session.commit()
        statements.clear()

        grown_history = service.subject_history("2026-01", endpoint_b_id, "account", history_account_id)
        assert len(history) == 12 and len(grown_history) == 12
        assert len(statements) == history_count
    finally:
        event.remove(bind, "before_cursor_execute", capture_selects)


def test_cost_subject_history_buckets_rows_on_month_boundaries(db_session):
    endpoint = _seed_endpoint(db_session)
    account = _seed_account(db_session, endpoint.id)
    db_session.add_all(
        [
            CostModel(
                id=1, currency="EUR", storage_gb_month_price=0, egress_gb_price=0,
                ingress_gb_price=0, requests_per_1000_price=1,
                created_at=utcnow(), updated_at=utcnow(),
            ),
            CostUsageDaily(
                day=date(2026, 1, 31), storage_endpoint_id=endpoint.id, s3_account_id=account.id,
                bytes_in=0, bytes_out=0, ops_total=1000,
                source="rgw_admin_usage", collected_at=utcnow(),
            ),
            CostUsageDaily(
                day=date(2026, 2, 1), storage_endpoint_id=endpoint.id, s3_account_id=account.id,
                bytes_in=0, bytes_out=0, ops_total=2000,
                source="rgw_admin_usage", collected_at=utcnow(),
            ),
        ]
    )
    db_session.commit()

    history = CostService(db_session).subject_history("2026-02", endpoint.id, "account", account.id)

    assert len(history) == 12
    by_month = {point.month: point for point in history}
    assert by_month["2025-03"].coverage.days_collected == 0
    assert by_month["2026-01"].cost.total_cost == pytest.approx(1)
    assert by_month["2026-01"].coverage.days_collected == 1
    assert by_month["2026-02"].cost.total_cost == pytest.approx(2)
    assert by_month["2026-02"].coverage.days_collected == 1


def test_cost_subject_listing_pages_past_the_end_and_empty_search(db_session):
    endpoint = _seed_endpoint(db_session)
    db_session.add_all(
        S3Account(
            name=f"page-account-{index}", rgw_account_id=f"RGW{900 + index:017d}",
            rgw_user_uid=f"page-admin-{index}", storage_endpoint_id=endpoint.id,
        )
        for index in range(3)
    )
    db_session.commit()

    service = CostService(db_session)
    second = service.list_subjects(
        CostSubjectListingRequest(month="2026-01", page=2, page_size=2)
    )
    assert second.total == 3 and len(second.items) == 1 and second.has_next is False

    third = service.list_subjects(
        CostSubjectListingRequest(month="2026-01", page=3, page_size=2)
    )
    assert third.total == 3 and third.items == [] and third.has_next is False

    missing = service.list_subjects(
        CostSubjectListingRequest(month="2026-01", page_size=10, search="no-such-subject")
    )
    assert missing.total == 0 and missing.items == [] and missing.has_next is False

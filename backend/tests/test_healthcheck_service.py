# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import requests
import pytest
from datetime import timedelta

from sqlalchemy import select

from app.db import (
    EndpointHealthCheck,
    EndpointHealthLatest,
    EndpointHealthRollup,
    EndpointHealthStatusSegment,
    StorageEndpoint,
)
from app.core.domain_enums import HealthCheckStatus, HealthWindow, StorageProvider
from app.models.pagination import PaginationRequest
from app.services import healthcheck_persistence_service, healthcheck_query_service, healthcheck_service
from app.services.healthcheck_common import (
    EndpointCheckTarget,
    HealthCheckProfile,
    HealthCheckResult,
)
from app.services.healthcheck_persistence_service import HealthCheckPersistenceService
from app.services.healthcheck_query_service import HealthCheckQueryService
from app.services.healthcheck_service import HealthCheckService
from app.utils.time import utcnow
from tests.db_transaction_test_utils import fail_next_sqlite_statement_with_busy_snapshot
from tests.storage_endpoint_features import persisted_endpoint_features


def _build_target(
    *,
    verify_tls: bool,
    force_path_style: bool = False,
    endpoint_id: int = 1,
) -> EndpointCheckTarget:
    return EndpointCheckTarget(
        endpoint_id=endpoint_id,
        name=f"endpoint-{endpoint_id}",
        endpoint_url=f"https://endpoint-{endpoint_id}.example.test",
        force_path_style=force_path_style,
        verify_tls=verify_tls,
        region="us-east-1",
        supervision_access_key="AKIA-TEST",
        supervision_secret_key="SECRET-TEST",
        admin_access_key=None,
        admin_secret_key=None,
    )


def _seed_endpoint(db_session, *, name: str, endpoint_url: str, is_default: bool) -> None:
    db_session.add(
        StorageEndpoint(
            name=name,
            endpoint_url=endpoint_url,
            provider=StorageProvider.CEPH.value,
            features=persisted_endpoint_features(),
            is_default=is_default,
            is_editable=True,
        )
    )


def test_healthcheck_probe_runs_outside_transaction_and_is_not_repeated_on_busy(
    db_session,
    monkeypatch,
):
    _seed_endpoint(
        db_session,
        name="Busy boundary endpoint",
        endpoint_url="https://busy-boundary.example.test",
        is_default=True,
    )
    db_session.commit()
    endpoint_id = int(
        db_session.scalars(
            select(StorageEndpoint).where(
                StorageEndpoint.name == "Busy boundary endpoint"
            )
        ).one().id
    )
    monkeypatch.setattr(
        healthcheck_service,
        "load_app_settings_for_db",
        lambda _db: type(
            "AppSettings",
            (),
            {"general": type("General", (), {"endpoint_status_enabled": True})()},
        )(),
    )
    monkeypatch.setattr(
        HealthCheckPersistenceService,
        "prune_history",
        lambda _self: None,
    )

    probe_calls = 0

    def run_endpoint_checks(_self, check_targets, *, profiles, baselines):
        nonlocal probe_calls
        probe_calls += 1
        assert db_session.in_transaction() is False
        assert [target.endpoint_id for target in check_targets] == [endpoint_id]
        assert endpoint_id in profiles
        assert endpoint_id in baselines
        return [
            HealthCheckResult(
                endpoint_id=endpoint_id,
                status=HealthCheckStatus.UP,
                checked_at=utcnow(),
                latency_ms=12,
                http_status=200,
                error_message=None,
                check_mode="http",
            )
        ]

    monkeypatch.setattr(
        HealthCheckService,
        "_run_endpoint_checks",
        run_endpoint_checks,
    )
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "INSERT INTO endpoint_health_checks",
    ) as statements:
        result = HealthCheckService(db_session).run_checks()

    assert probe_calls == 1
    assert len(statements) == 2
    assert result["total"] == 1
    db_session.rollback()
    assert len(db_session.scalars(select(EndpointHealthCheck)).all()) == 1
    assert len(db_session.scalars(select(EndpointHealthLatest)).all()) == 1
    assert len(db_session.scalars(select(EndpointHealthRollup)).all()) == 1
    assert len(db_session.scalars(select(EndpointHealthStatusSegment)).all()) == 1


def test_healthcheck_target_uses_canonical_persisted_endpoint_fields(db_session):
    _seed_endpoint(
        db_session,
        name="Canonical target",
        endpoint_url="https://canonical.example.test",
        is_default=True,
    )
    db_session.commit()
    endpoint = db_session.scalars(select(StorageEndpoint).where(StorageEndpoint.name == "Canonical target")).one()

    target = HealthCheckService._to_check_target(endpoint)

    assert target.endpoint_url == endpoint.endpoint_url
    assert target.force_path_style is endpoint.force_path_style
    assert target.verify_tls is endpoint.verify_tls


def test_http_healthcheck_honors_endpoint_insecure_tls(monkeypatch):
    service = HealthCheckService(db=None)
    target = _build_target(verify_tls=False)
    profile = HealthCheckProfile(mode="http", target_url="https://selfsigned.example.test")

    monkeypatch.setattr(healthcheck_service.settings, "healthcheck_verify_ssl", True)

    captured: dict[str, object] = {}

    class FakeResponse:
        status_code = 200

    def fake_get(url: str, **kwargs):
        captured["verify"] = kwargs.get("verify")
        captured["allow_redirects"] = kwargs.get("allow_redirects")
        if kwargs.get("verify"):
            raise requests.exceptions.SSLError("SSLCertVerificationError")
        return FakeResponse()

    monkeypatch.setattr(healthcheck_service.requests, "get", fake_get)

    result = service._check_endpoint(target, profile=profile, baseline_latency_ms=None)

    assert captured["verify"] is False
    assert captured["allow_redirects"] is False
    assert result.status == HealthCheckStatus.UP
    assert result.error_message is None


def test_s3_healthcheck_honors_endpoint_insecure_tls(monkeypatch):
    service = HealthCheckService(db=None)
    target = _build_target(verify_tls=False)
    profile = HealthCheckProfile(mode="s3", target_url="https://selfsigned.example.test")

    monkeypatch.setattr(healthcheck_service.settings, "healthcheck_verify_ssl", True)

    captured: dict[str, object] = {}

    class FakeS3Client:
        @staticmethod
        def list_buckets():
            return {"ResponseMetadata": {"HTTPStatusCode": 200}}

    def fake_get_s3_client(**kwargs):
        captured["verify_tls"] = kwargs.get("verify_tls")
        return FakeS3Client()

    monkeypatch.setattr(healthcheck_service, "get_s3_client", fake_get_s3_client)

    result = service._check_endpoint(target, profile=profile, baseline_latency_ms=None)

    assert captured["verify_tls"] is False
    assert result.status == HealthCheckStatus.UP
    assert result.error_message is None


def test_s3_healthcheck_honors_endpoint_force_path_style(monkeypatch):
    service = HealthCheckService(db=None)
    target = _build_target(verify_tls=True, force_path_style=True)
    profile = HealthCheckProfile(mode="s3", target_url="https://path-style.example.test")

    captured: dict[str, object] = {}

    class FakeS3Client:
        @staticmethod
        def list_buckets():
            return {"ResponseMetadata": {"HTTPStatusCode": 200}}

    def fake_get_s3_client(**kwargs):
        captured["force_path_style"] = kwargs.get("force_path_style")
        return FakeS3Client()

    monkeypatch.setattr(healthcheck_service, "get_s3_client", fake_get_s3_client)

    result = service._check_endpoint(target, profile=profile, baseline_latency_ms=None)

    assert captured["force_path_style"] is True
    assert result.status == HealthCheckStatus.UP
    assert result.error_message is None


def test_run_endpoint_checks_sorts_results(monkeypatch):
    service = HealthCheckService(db=None)
    targets = [
        _build_target(verify_tls=True, endpoint_id=2),
        _build_target(verify_tls=True, endpoint_id=1),
    ]
    profiles = {
        1: HealthCheckProfile(mode="http", target_url=targets[1].endpoint_url),
        2: HealthCheckProfile(mode="http", target_url=targets[0].endpoint_url),
    }

    def fake_check(target, *, profile, baseline_latency_ms):
        assert profile is profiles[target.endpoint_id]
        assert baseline_latency_ms is None
        return HealthCheckResult(
            endpoint_id=target.endpoint_id,
            status=HealthCheckStatus.UP,
            checked_at=utcnow(),
            latency_ms=10,
            http_status=200,
            error_message=None,
            check_mode=profile.mode,
        )

    monkeypatch.setattr(service, "_check_endpoint", fake_check)

    results = service._run_endpoint_checks(
        targets,
        profiles=profiles,
        baselines={1: None, 2: None},
    )

    assert [result.endpoint_id for result in results] == [1, 2]


def test_run_endpoint_checks_propagates_worker_failures(monkeypatch):
    service = HealthCheckService(db=None)
    target = _build_target(verify_tls=True, endpoint_id=1)
    profile = HealthCheckProfile(mode="http", target_url=target.endpoint_url)

    def fake_check(target, *, profile, baseline_latency_ms):
        raise RuntimeError("worker exploded")

    monkeypatch.setattr(service, "_check_endpoint", fake_check)

    with pytest.raises(RuntimeError, match="worker exploded"):
        service._run_endpoint_checks(
            [target],
            profiles={target.endpoint_id: profile},
            baselines={target.endpoint_id: None},
        )


def test_healthcheck_classifies_http_server_error_as_degraded():
    status, error_message = HealthCheckService(db=None)._classify_probe_result(
        http_status=503,
        latency_ms=25,
        error_message=None,
        baseline_latency_ms=None,
    )

    assert status == HealthCheckStatus.DEGRADED
    assert error_message == "HTTP 503"


def test_healthcheck_classifies_relative_latency_spike_as_degraded(monkeypatch):
    monkeypatch.setattr(healthcheck_service.settings, "healthcheck_degraded_latency_ms", 2000)
    monkeypatch.setattr(healthcheck_service.settings, "healthcheck_relative_degraded_ratio", 1.8)
    monkeypatch.setattr(healthcheck_service.settings, "healthcheck_relative_degraded_min_delta_ms", 200)

    status, error_message = HealthCheckService(db=None)._classify_probe_result(
        http_status=200,
        latency_ms=300,
        error_message=None,
        baseline_latency_ms=100,
    )

    assert status == HealthCheckStatus.DEGRADED
    assert error_message == "Latency spike: 300 ms vs baseline 100 ms"


def test_healthcheck_classifies_absolute_latency_threshold_as_degraded(monkeypatch):
    monkeypatch.setattr(healthcheck_service.settings, "healthcheck_degraded_latency_ms", 100)

    status, error_message = HealthCheckService(db=None)._classify_probe_result(
        http_status=200,
        latency_ms=120,
        error_message=None,
        baseline_latency_ms=None,
    )

    assert status == HealthCheckStatus.DEGRADED
    assert error_message == "Latency 120 ms above threshold"


def test_healthcheck_endpoint_lists_are_sorted_by_name_case_insensitive(db_session):
    _seed_endpoint(db_session, name="Zulu", endpoint_url="https://zulu.example.test", is_default=True)
    _seed_endpoint(db_session, name="alpha", endpoint_url="https://alpha.example.test", is_default=False)
    _seed_endpoint(db_session, name="Beta", endpoint_url="https://beta.example.test", is_default=False)
    db_session.commit()

    service = HealthCheckQueryService(db_session)
    expected = ["alpha", "Beta", "Zulu"]

    summary_names = [entry["name"] for entry in service.build_summary()["endpoints"]]
    overview_names = [entry["name"] for entry in service.build_overview(HealthWindow.WEEK)["endpoints"]]
    latency_names = [entry["name"] for entry in service.build_latency_overview(HealthWindow.DAY)["endpoints"]]
    workspace_names = [entry["name"] for entry in service.build_workspace_health_overview()["endpoints"]]

    assert summary_names == expected
    assert overview_names == expected
    assert latency_names == expected
    assert workspace_names == expected


def test_workspace_health_overview_uses_requested_incident_window(db_session):
    service = HealthCheckQueryService(db_session)

    payload = service.build_workspace_health_overview(incident_highlight_minutes=7 * 24 * 60)

    assert payload["incident_highlight_minutes"] == 10080


def test_raw_health_checks_are_paginated_with_filtered_total(db_session):
    _seed_endpoint(
        db_session,
        name="Raw checks endpoint",
        endpoint_url="https://raw-checks.example.test",
        is_default=True,
    )
    db_session.flush()
    endpoint = db_session.scalars(
        select(StorageEndpoint).where(StorageEndpoint.name == "Raw checks endpoint")
    ).one()
    now = utcnow()
    db_session.add_all(
        [
            EndpointHealthCheck(
                storage_endpoint_id=endpoint.id,
                checked_at=now - timedelta(days=8),
                check_mode="http",
                status=HealthCheckStatus.DOWN.value,
                latency_ms=900,
            ),
            EndpointHealthCheck(
                storage_endpoint_id=endpoint.id,
                checked_at=now - timedelta(minutes=3),
                check_mode="http",
                status=HealthCheckStatus.UP.value,
                latency_ms=30,
            ),
            EndpointHealthCheck(
                storage_endpoint_id=endpoint.id,
                checked_at=now - timedelta(minutes=2),
                check_mode="http",
                status=HealthCheckStatus.DEGRADED.value,
                latency_ms=20,
            ),
            EndpointHealthCheck(
                storage_endpoint_id=endpoint.id,
                checked_at=now - timedelta(minutes=1),
                check_mode="http",
                status=HealthCheckStatus.UP.value,
                latency_ms=10,
            ),
        ]
    )
    db_session.commit()

    payload = HealthCheckQueryService(db_session).build_raw_checks(
        endpoint.id,
        HealthWindow.WEEK,
        PaginationRequest(page=2, page_size=2),
    )

    assert payload["total"] == 3
    assert payload["page"] == 2
    assert payload["page_size"] == 2
    assert [check["latency_ms"] for check in payload["checks"]] == [30]


def test_workspace_health_overview_uses_configured_interval_for_stale_counts(db_session, monkeypatch):
    _seed_endpoint(
        db_session,
        name="Stale endpoint",
        endpoint_url="https://stale.example.test",
        is_default=True,
    )
    db_session.flush()
    endpoint = db_session.scalars(select(StorageEndpoint).where(StorageEndpoint.name == "Stale endpoint")).one()
    db_session.add(
        EndpointHealthLatest(
            storage_endpoint_id=endpoint.id,
            checked_at=utcnow() - timedelta(seconds=61),
            check_mode="http",
            status=HealthCheckStatus.UP.value,
        )
    )
    db_session.commit()
    monkeypatch.setattr(healthcheck_query_service.settings, "healthcheck_interval_seconds", 30)

    payload = HealthCheckQueryService(db_session).build_workspace_health_overview()

    assert payload["stale_after_seconds"] == 60
    assert payload["endpoints"][0]["is_stale"] is True
    assert payload["up_count"] == 0
    assert payload["unknown_count"] == 1


def test_workspace_health_overview_projects_ongoing_and_recent_incidents(db_session):
    _seed_endpoint(
        db_session,
        name="Incident endpoint",
        endpoint_url="https://incident.example.test",
        is_default=True,
    )
    db_session.flush()
    endpoint = db_session.scalars(
        select(StorageEndpoint).where(StorageEndpoint.name == "Incident endpoint")
    ).one()
    now = utcnow()
    db_session.add_all(
        [
            EndpointHealthStatusSegment(
                storage_endpoint_id=endpoint.id,
                check_mode="http",
                status=HealthCheckStatus.DOWN.value,
                started_at=now - timedelta(minutes=10),
                ended_at=None,
            ),
            EndpointHealthStatusSegment(
                storage_endpoint_id=endpoint.id,
                check_mode="s3",
                status=HealthCheckStatus.DEGRADED.value,
                started_at=now - timedelta(minutes=20),
                ended_at=now - timedelta(minutes=5),
            ),
        ]
    )
    db_session.commit()

    payload = HealthCheckQueryService(db_session).build_workspace_health_overview(
        incident_highlight_minutes=60
    )

    assert [incident["status"] for incident in payload["incidents"]] == [
        HealthCheckStatus.DOWN.value,
        HealthCheckStatus.DEGRADED.value,
    ]
    assert payload["incidents"][0]["ongoing"] is True
    assert payload["incidents"][0]["recent"] is False
    assert payload["incidents"][1]["ongoing"] is False
    assert payload["incidents"][1]["recent"] is True
    assert payload["incidents"][1]["duration_minutes"] == 15


def test_healthcheck_retention_failure_keeps_atomic_projection_commit(db_session, monkeypatch):
    _seed_endpoint(
        db_session,
        name="Projection rollback endpoint",
        endpoint_url="https://projection-rollback.example.test",
        is_default=True,
    )
    db_session.commit()
    endpoint = db_session.scalars(
        select(StorageEndpoint).where(StorageEndpoint.name == "Projection rollback endpoint")
    ).one()
    result = HealthCheckResult(
        endpoint_id=endpoint.id,
        status=HealthCheckStatus.UP,
        checked_at=utcnow(),
        latency_ms=12,
        http_status=200,
        error_message=None,
        check_mode="http",
    )
    monkeypatch.setattr(
        healthcheck_service,
        "load_app_settings_for_db",
        lambda _db: type(
            "AppSettings",
            (),
            {"general": type("General", (), {"endpoint_status_enabled": True})()},
        )(),
    )
    monkeypatch.setattr(
        HealthCheckService,
        "_run_endpoint_checks",
        lambda _self, _targets, *, profiles, baselines: [result],
    )
    monkeypatch.setattr(
        HealthCheckPersistenceService,
        "_prune_history_once",
        lambda _self, _cutoff: (_ for _ in ()).throw(RuntimeError("prune failed")),
    )

    with pytest.raises(RuntimeError, match="prune failed"):
        HealthCheckService(db_session).run_checks(endpoint_id=endpoint.id)

    assert db_session.scalars(select(EndpointHealthCheck)).all()
    assert db_session.scalars(select(EndpointHealthLatest)).all()
    assert db_session.scalars(select(EndpointHealthRollup)).all()
    assert db_session.scalars(select(EndpointHealthStatusSegment)).all()


def test_healthcheck_history_pruning_keeps_recent_and_active_rows(db_session, monkeypatch):
    _seed_endpoint(
        db_session,
        name="Retention endpoint",
        endpoint_url="https://retention.example.test",
        is_default=True,
    )
    db_session.flush()
    endpoint = db_session.scalars(
        select(StorageEndpoint).where(StorageEndpoint.name == "Retention endpoint")
    ).one()
    now = utcnow()
    old = now - timedelta(days=31)
    recent = now - timedelta(days=1)
    db_session.add_all(
        [
            EndpointHealthCheck(
                storage_endpoint_id=endpoint.id,
                checked_at=old,
                check_mode="http",
                status=HealthCheckStatus.UP.value,
            ),
            EndpointHealthCheck(
                storage_endpoint_id=endpoint.id,
                checked_at=recent,
                check_mode="http",
                status=HealthCheckStatus.UP.value,
            ),
            EndpointHealthRollup(
                storage_endpoint_id=endpoint.id,
                check_mode="http",
                bucket_start=old,
            ),
            EndpointHealthRollup(
                storage_endpoint_id=endpoint.id,
                check_mode="http",
                bucket_start=recent,
            ),
            EndpointHealthStatusSegment(
                storage_endpoint_id=endpoint.id,
                check_mode="http",
                status=HealthCheckStatus.UP.value,
                started_at=old - timedelta(hours=1),
                ended_at=old,
            ),
            EndpointHealthStatusSegment(
                storage_endpoint_id=endpoint.id,
                check_mode="http",
                status=HealthCheckStatus.UP.value,
                started_at=old,
                ended_at=None,
            ),
            EndpointHealthStatusSegment(
                storage_endpoint_id=endpoint.id,
                check_mode="http",
                status=HealthCheckStatus.UP.value,
                started_at=recent - timedelta(hours=1),
                ended_at=recent,
            ),
        ]
    )
    db_session.commit()
    monkeypatch.setattr(
        healthcheck_persistence_service.settings,
        "healthcheck_retention_days",
        30,
    )

    HealthCheckPersistenceService(db_session).prune_history()

    raw_rows = db_session.scalars(select(EndpointHealthCheck)).all()
    rollup_rows = db_session.scalars(select(EndpointHealthRollup)).all()
    segment_rows = db_session.scalars(select(EndpointHealthStatusSegment)).all()
    assert [row.checked_at for row in raw_rows] == [recent]
    assert [row.bucket_start for row in rollup_rows] == [recent]
    assert sorted(row.ended_at for row in segment_rows if row.ended_at is not None) == [recent]
    assert sum(row.ended_at is None for row in segment_rows) == 1


def _seed_endpoint_id(db_session, *, name: str) -> int:
    _seed_endpoint(db_session, name=name, endpoint_url=f"https://{name}.example.test", is_default=False)
    db_session.commit()
    return int(
        db_session.scalars(select(StorageEndpoint).where(StorageEndpoint.name == name)).one().id
    )


def _stage_segment_series(db_session, endpoint_id, series, *, status=HealthCheckStatus.UP, check_mode="http"):
    """Stage a same-status latency series and return the single active segment."""
    is_down = status is HealthCheckStatus.DOWN
    service = HealthCheckPersistenceService(db_session)
    base = utcnow()
    service.stage_results(
        [
            HealthCheckResult(
                endpoint_id=endpoint_id,
                status=status,
                checked_at=base + timedelta(seconds=index),
                latency_ms=latency,
                http_status=503 if is_down else 200,
                error_message="probe failed" if is_down else None,
                check_mode=check_mode,
            )
            for index, latency in enumerate(series)
        ]
    )
    db_session.flush()
    return db_session.scalars(
        select(EndpointHealthStatusSegment).where(
            EndpointHealthStatusSegment.storage_endpoint_id == endpoint_id,
            EndpointHealthStatusSegment.check_mode == check_mode,
            EndpointHealthStatusSegment.ended_at.is_(None),
        )
    ).one()


def test_status_segment_average_uses_exact_cumulative(db_session):
    # The reference series from the backlog: rebuilding the total from the
    # already rounded average reported 1 ms; the exact cumulative reports 2 ms.
    endpoint_id = _seed_endpoint_id(db_session, name="Exact average segment")
    segment = _stage_segment_series(db_session, endpoint_id, [1, 1, 2, 2, 2])
    assert segment.latency_total_ms == 8
    assert segment.latency_sample_count == 5
    assert segment.avg_latency_ms == 2
    assert segment.min_latency_ms == 1
    assert segment.max_latency_ms == 2


def test_status_segment_long_series_keeps_exact_cumulative(db_session):
    endpoint_id = _seed_endpoint_id(db_session, name="Long exact segment")
    series = [1, 2, 3] * 20
    segment = _stage_segment_series(db_session, endpoint_id, series)
    assert segment.latency_sample_count == len(series)
    assert segment.latency_total_ms == sum(series)
    assert segment.avg_latency_ms == int(round(sum(series) / len(series)))


def test_status_segment_without_latency_samples_stays_empty(db_session):
    endpoint_id = _seed_endpoint_id(db_session, name="Empty latency segment")
    segment = _stage_segment_series(
        db_session, endpoint_id, [None, None], status=HealthCheckStatus.DOWN
    )
    assert segment.status == HealthCheckStatus.DOWN.value
    assert segment.latency_sample_count == 0
    assert segment.latency_total_ms == 0
    assert segment.avg_latency_ms is None
    assert segment.min_latency_ms is None
    assert segment.max_latency_ms is None


def test_status_segment_state_transition_starts_fresh_segment(db_session):
    endpoint_id = _seed_endpoint_id(db_session, name="Transition segment")
    service = HealthCheckPersistenceService(db_session)
    base = utcnow()
    service.stage_results(
        [
            HealthCheckResult(
                endpoint_id=endpoint_id, status=HealthCheckStatus.UP, checked_at=base,
                latency_ms=4, http_status=200, error_message=None, check_mode="http",
            ),
            HealthCheckResult(
                endpoint_id=endpoint_id, status=HealthCheckStatus.UP, checked_at=base + timedelta(seconds=1),
                latency_ms=6, http_status=200, error_message=None, check_mode="http",
            ),
            HealthCheckResult(
                endpoint_id=endpoint_id, status=HealthCheckStatus.DOWN, checked_at=base + timedelta(seconds=2),
                latency_ms=5000, http_status=503, error_message="probe failed", check_mode="http",
            ),
        ]
    )
    db_session.flush()
    segments = db_session.scalars(
        select(EndpointHealthStatusSegment)
        .where(EndpointHealthStatusSegment.storage_endpoint_id == endpoint_id)
        .order_by(EndpointHealthStatusSegment.started_at)
    ).all()
    assert len(segments) == 2
    up_segment, down_segment = segments
    assert up_segment.status == HealthCheckStatus.UP.value
    assert up_segment.ended_at is not None
    assert up_segment.latency_total_ms == 10
    assert up_segment.latency_sample_count == 2
    assert up_segment.avg_latency_ms == 5
    assert down_segment.status == HealthCheckStatus.DOWN.value
    assert down_segment.ended_at is None
    # A failed probe may carry the duration of the failure, but down results are
    # deliberately excluded from the segment latency statistics (the same guard
    # as the latest window), so the down segment starts empty.
    assert down_segment.latency_total_ms == 0
    assert down_segment.latency_sample_count == 0
    assert down_segment.avg_latency_ms is None


def test_status_segment_incomplete_cumulative_is_not_given_an_exact_total(db_session):
    endpoint_id = _seed_endpoint_id(db_session, name="Incomplete segment")
    db_session.add(
        EndpointHealthStatusSegment(
            storage_endpoint_id=endpoint_id,
            check_mode="http",
            status=HealthCheckStatus.UP.value,
            started_at=utcnow() - timedelta(minutes=5),
            ended_at=None,
            min_latency_ms=2,
            avg_latency_ms=2,
            max_latency_ms=2,
            latency_sample_count=3,
            latency_total_ms=None,
            updated_at=utcnow(),
        )
    )
    db_session.commit()

    service = HealthCheckPersistenceService(db_session)
    service.stage_results(
        [
            HealthCheckResult(
                endpoint_id=endpoint_id, status=HealthCheckStatus.UP, checked_at=utcnow(),
                latency_ms=4, http_status=200, error_message=None, check_mode="http",
            ),
        ]
    )
    db_session.flush()
    segment = db_session.scalars(
        select(EndpointHealthStatusSegment).where(
            EndpointHealthStatusSegment.storage_endpoint_id == endpoint_id,
            EndpointHealthStatusSegment.ended_at.is_(None),
        )
    ).one()
    # The exact total is unknowable for a purged segment, so it stays NULL while
    # the average continues approximately: round((2 * 3 + 4) / 4) = round(2.5) = 2.
    assert segment.latency_total_ms is None
    assert segment.latency_sample_count == 4
    assert segment.avg_latency_ms == 2


def test_latest_entry_latency_window_aggregates_in_sql(db_session):
    endpoint_id = _seed_endpoint_id(db_session, name="Latest window endpoint")
    base = utcnow()
    # Rows outside the 24 h window and from another check mode must not leak
    # into the http window aggregates; they exist before staging so the window
    # queries can see them.
    db_session.add_all(
        [
            EndpointHealthCheck(
                storage_endpoint_id=endpoint_id,
                checked_at=base - timedelta(days=2),
                http_status=200,
                latency_ms=9999,
                check_mode="http",
                status=HealthCheckStatus.UP.value,
            ),
            EndpointHealthCheck(
                storage_endpoint_id=endpoint_id,
                checked_at=base - timedelta(minutes=5),
                http_status=200,
                latency_ms=5,
                check_mode="s3",
                status=HealthCheckStatus.UP.value,
            ),
        ]
    )
    db_session.flush()

    service = HealthCheckPersistenceService(db_session)
    service.stage_results(
        [
            HealthCheckResult(
                endpoint_id=endpoint_id, status=HealthCheckStatus.UP, checked_at=base - timedelta(minutes=30),
                latency_ms=100, http_status=200, error_message=None, check_mode="http",
            ),
            HealthCheckResult(
                endpoint_id=endpoint_id, status=HealthCheckStatus.DOWN, checked_at=base - timedelta(minutes=20),
                latency_ms=None, http_status=503, error_message="probe failed", check_mode="http",
            ),
            HealthCheckResult(
                endpoint_id=endpoint_id, status=HealthCheckStatus.UP, checked_at=base - timedelta(minutes=10),
                latency_ms=200, http_status=200, error_message=None, check_mode="http",
            ),
            HealthCheckResult(
                endpoint_id=endpoint_id, status=HealthCheckStatus.DEGRADED, checked_at=base,
                latency_ms=300, http_status=200, error_message=None, check_mode="http",
            ),
        ]
    )
    db_session.flush()
    latest = db_session.scalars(
        select(EndpointHealthLatest).where(
            EndpointHealthLatest.storage_endpoint_id == endpoint_id,
            EndpointHealthLatest.check_mode == "http",
        )
    ).one()
    # The down probe carries no latency and stays excluded, the stale row and
    # the s3 row stay outside the window aggregates, and the average is the
    # single rounding of the exact window sum: round((100 + 200 + 300) / 3).
    assert latest.min_latency_ms == 100
    assert latest.avg_latency_ms == 200
    assert latest.max_latency_ms == 300
    assert latest.status == HealthCheckStatus.DEGRADED.value
    assert latest.latency_ms == 300


def test_latest_entry_average_keeps_single_rounding_of_the_window_sum(db_session):
    # The SQL window sum keeps the previous banker's rounding of the Python
    # materialization: round(1.5) = 2 and round(0.5) = 0.
    endpoint_a = _seed_endpoint_id(db_session, name="Window rounding A")
    endpoint_b = _seed_endpoint_id(db_session, name="Window rounding B")
    base = utcnow()
    service = HealthCheckPersistenceService(db_session)
    service.stage_results(
        [
            HealthCheckResult(
                endpoint_id=endpoint_a, status=HealthCheckStatus.UP, checked_at=base - timedelta(minutes=1),
                latency_ms=1, http_status=200, error_message=None, check_mode="http",
            ),
            HealthCheckResult(
                endpoint_id=endpoint_a, status=HealthCheckStatus.UP, checked_at=base,
                latency_ms=2, http_status=200, error_message=None, check_mode="http",
            ),
            HealthCheckResult(
                endpoint_id=endpoint_b, status=HealthCheckStatus.UP, checked_at=base - timedelta(minutes=1),
                latency_ms=0, http_status=200, error_message=None, check_mode="http",
            ),
            HealthCheckResult(
                endpoint_id=endpoint_b, status=HealthCheckStatus.UP, checked_at=base,
                latency_ms=1, http_status=200, error_message=None, check_mode="http",
            ),
        ]
    )
    db_session.flush()
    latest_a = db_session.scalars(
        select(EndpointHealthLatest).where(
            EndpointHealthLatest.storage_endpoint_id == endpoint_a,
            EndpointHealthLatest.check_mode == "http",
        )
    ).one()
    latest_b = db_session.scalars(
        select(EndpointHealthLatest).where(
            EndpointHealthLatest.storage_endpoint_id == endpoint_b,
            EndpointHealthLatest.check_mode == "http",
        )
    ).one()
    assert latest_a.avg_latency_ms == 2
    assert latest_b.avg_latency_ms == 0


def test_latest_entry_latency_window_includes_the_boundary_row(db_session):
    # The window start is inclusive: a raw row exactly one day old feeds the
    # aggregates, while a row one second older stays out.
    endpoint_id = _seed_endpoint_id(db_session, name="Window boundary endpoint")
    base = utcnow()
    db_session.add_all(
        [
            EndpointHealthCheck(
                storage_endpoint_id=endpoint_id,
                checked_at=base - timedelta(days=1, seconds=1),
                http_status=200,
                latency_ms=999,
                check_mode="http",
                status=HealthCheckStatus.UP.value,
            ),
            EndpointHealthCheck(
                storage_endpoint_id=endpoint_id,
                checked_at=base - timedelta(days=1),
                http_status=200,
                latency_ms=500,
                check_mode="http",
                status=HealthCheckStatus.UP.value,
            ),
        ]
    )
    db_session.flush()

    HealthCheckPersistenceService(db_session).stage_results(
        [
            HealthCheckResult(
                endpoint_id=endpoint_id, status=HealthCheckStatus.UP, checked_at=base,
                latency_ms=10, http_status=200, error_message=None, check_mode="http",
            ),
        ]
    )
    db_session.flush()
    latest = db_session.scalars(
        select(EndpointHealthLatest).where(
            EndpointHealthLatest.storage_endpoint_id == endpoint_id,
            EndpointHealthLatest.check_mode == "http",
        )
    ).one()
    # round((500 + 10) / 2) = 255 and max 500 prove the boundary row is in;
    # pulling in the 999 row one second older would give avg 503 and max 999.
    assert latest.min_latency_ms == 10
    assert latest.avg_latency_ms == 255
    assert latest.max_latency_ms == 500

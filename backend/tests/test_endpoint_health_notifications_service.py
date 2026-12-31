# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from app.db import EndpointHealthCheck, StorageEndpoint, User, UserNotification, WebhookDelivery
from app.core.domain_enums import HealthCheckStatus, StorageProvider, UserRole
from app.models.webhook import WebhookEndpointPayload
from app.services.endpoint_health_notifications_service import (
    EndpointHealthNotificationsService,
)
from app.services.healthcheck_common import HealthCheckResult
from app.services.healthcheck_persistence_service import HealthCheckPersistenceService
from app.services.webhook_catalog import ENDPOINT_HEALTH_EVENT_TYPE
from app.services.webhook_service import WebhookQueueError, WebhookService
from app.utils.time import utcnow


@pytest.mark.parametrize(
    ("previous", "current", "expected"),
    [
        (None, "up", False),
        (None, "degraded", True),
        (None, "down", True),
        (None, "unknown", False),
        ("up", "up", False),
        ("up", "degraded", True),
        ("up", "down", True),
        ("up", "unknown", False),
        ("degraded", "up", True),
        ("degraded", "degraded", False),
        ("degraded", "down", True),
        ("degraded", "unknown", False),
        ("down", "up", True),
        ("down", "degraded", True),
        ("down", "down", False),
        ("down", "unknown", False),
        ("unknown", "up", False),
        ("unknown", "degraded", True),
        ("unknown", "down", True),
        ("unknown", "unknown", False),
    ],
)
def test_endpoint_notification_transition_matrix(
    previous: str | None,
    current: str,
    expected: bool,
):
    assert (
        EndpointHealthNotificationsService._should_notify(previous, current)
        is expected
    )


def _result(
    endpoint_id: int,
    status: HealthCheckStatus,
    *,
    offset_minutes: int,
    error_message: str | None = None,
) -> HealthCheckResult:
    return HealthCheckResult(
        endpoint_id=endpoint_id,
        status=status,
        checked_at=utcnow() + timedelta(minutes=offset_minutes),
        latency_ms=2500 if status == HealthCheckStatus.DEGRADED else 20,
        http_status=503 if status == HealthCheckStatus.DEGRADED else 200,
        error_message=error_message,
        check_mode="http",
    )


def test_endpoint_health_notifications_follow_transitions_and_admin_scope(
    db_session,
    monkeypatch,
):
    endpoint = StorageEndpoint(
        name="Transition endpoint",
        endpoint_url="https://transition.example.test",
        provider=StorageProvider.CEPH.value,
        is_default=True,
    )
    admin = User(
        email="health-admin@example.test",
        hashed_password="x",
        role=UserRole.UI_ADMIN.value,
        is_active=True,
    )
    superadmin = User(
        email="health-superadmin@example.test",
        hashed_password="x",
        role=UserRole.UI_SUPERADMIN.value,
        is_active=True,
    )
    inactive_admin = User(
        email="health-inactive@example.test",
        hashed_password="x",
        role=UserRole.UI_ADMIN.value,
        is_active=False,
    )
    standard_user = User(
        email="health-user@example.test",
        hashed_password="x",
        role=UserRole.UI_USER.value,
        is_active=True,
    )
    db_session.add_all([endpoint, admin, superadmin, inactive_admin, standard_user])
    db_session.commit()
    monkeypatch.setattr("app.services.webhook_service.validate_webhook_target_url", lambda *_args, **_kwargs: None)
    webhook = WebhookService(db_session).create_endpoint(
        WebhookEndpointPayload(
            name="health-events",
            url="https://hooks.example.test/health",
            enabled=True,
            event_types=[ENDPOINT_HEALTH_EVENT_TYPE],
        )
    )
    service = EndpointHealthNotificationsService(db_session)
    endpoints = {int(endpoint.id): endpoint}

    first_up = _result(endpoint.id, HealthCheckStatus.UP, offset_minutes=0)
    assert service.create_transition_notifications(
        results=[first_up], endpoints=endpoints, previous_statuses={}
    ) == 0

    degraded = _result(
        endpoint.id,
        HealthCheckStatus.DEGRADED,
        offset_minutes=1,
        error_message="access_key=AKIA1234567890123456 timed out",
    )
    assert service.create_transition_notifications(
        results=[degraded],
        endpoints=endpoints,
        previous_statuses={(endpoint.id, "http"): "up"},
    ) == 2
    assert service.create_transition_notifications(
        results=[_result(endpoint.id, HealthCheckStatus.DEGRADED, offset_minutes=2)],
        endpoints=endpoints,
        previous_statuses={(endpoint.id, "http"): "degraded"},
    ) == 0

    down = _result(
        endpoint.id,
        HealthCheckStatus.DOWN,
        offset_minutes=3,
        error_message="connection refused",
    )
    assert service.create_transition_notifications(
        results=[down],
        endpoints=endpoints,
        previous_statuses={(endpoint.id, "http"): "degraded"},
    ) == 2
    improved = _result(endpoint.id, HealthCheckStatus.DEGRADED, offset_minutes=4)
    assert service.create_transition_notifications(
        results=[improved],
        endpoints=endpoints,
        previous_statuses={(endpoint.id, "http"): "down"},
    ) == 2
    recovered = _result(endpoint.id, HealthCheckStatus.UP, offset_minutes=5)
    assert service.create_transition_notifications(
        results=[recovered],
        endpoints=endpoints,
        previous_statuses={(endpoint.id, "http"): "degraded"},
    ) == 2
    db_session.commit()

    rows = db_session.scalars(sa.select(UserNotification).order_by(UserNotification.id)).all()
    assert len(rows) == 8
    assert {row.user_id for row in rows} == {admin.id, superadmin.id}
    assert {row.subject_type for row in rows} == {"endpoint"}
    assert [row.severity for row in rows[::2]] == [
        "warning",
        "error",
        "warning",
        "info",
    ]
    degraded_payload = rows[0].payload
    assert degraded_payload["current_status"] == "degraded"
    assert degraded_payload["error_message"] == "access_key=<redacted> timed out"
    assert "AKIA1234567890123456" not in rows[0].message

    deliveries = db_session.scalars(
        sa.select(WebhookDelivery)
        .where(WebhookDelivery.endpoint_id == webhook.id)
        .order_by(WebhookDelivery.id)
    ).all()
    assert len(deliveries) == 4
    assert {delivery.event_type for delivery in deliveries} == {ENDPOINT_HEALTH_EVENT_TYPE}
    webhook_payload = deliveries[0].payload
    assert webhook_payload["data"]["current_status"] == "degraded"
    assert webhook_payload["data"]["error_message"] == "access_key=<redacted> timed out"


def test_endpoint_health_webhook_failure_does_not_block_ui_notification(
    db_session,
    monkeypatch,
):
    endpoint = StorageEndpoint(
        name="Webhook failure endpoint",
        endpoint_url="https://webhook-failure.example.test",
        provider=StorageProvider.CEPH.value,
        is_default=True,
    )
    admin = User(
        email="webhook-failure-admin@example.test",
        hashed_password="x",
        role=UserRole.UI_ADMIN.value,
        is_active=True,
    )
    db_session.add_all([endpoint, admin])
    db_session.commit()

    def fail_webhook(*_args, **_kwargs):
        raise WebhookQueueError("webhook unavailable")

    monkeypatch.setattr(
        "app.services.endpoint_health_notifications_service."
        "WebhookEventPublisher.publish_event_in_current_transaction",
        fail_webhook,
    )

    created = EndpointHealthNotificationsService(
        db_session
    ).create_transition_notifications(
        results=[
            _result(endpoint.id, HealthCheckStatus.DEGRADED, offset_minutes=1)
        ],
        endpoints={int(endpoint.id): endpoint},
        previous_statuses={(endpoint.id, "http"): "up"},
    )

    assert created == 1
    notification = db_session.scalar(
        sa.select(UserNotification).where(UserNotification.user_id == admin.id)
    )
    assert notification is not None
    assert notification.payload["current_status"] == "degraded"


def test_endpoint_health_webhook_does_not_mask_unexpected_publisher_failure():
    def fail_webhook(*_args, **_kwargs):
        raise RuntimeError("unexpected publisher regression")

    publisher = SimpleNamespace(publish_event_in_current_transaction=fail_webhook)

    with pytest.raises(RuntimeError, match="unexpected publisher regression"):
        EndpointHealthNotificationsService._publish_webhook(
            publisher=publisher,
            endpoint=SimpleNamespace(id=1),
            result=SimpleNamespace(checked_at=utcnow()),
            payload={"endpoint_id": 1},
        )


def test_previous_endpoint_status_uses_latest_projection(db_session):
    endpoint = StorageEndpoint(
        name="Previous endpoint",
        endpoint_url="https://previous.example.test",
        provider=StorageProvider.CEPH.value,
        is_default=True,
    )
    db_session.add(endpoint)
    db_session.commit()
    base = utcnow()
    HealthCheckPersistenceService(db_session).stage_results(
        [
            HealthCheckResult(
                endpoint_id=endpoint.id,
                status=HealthCheckStatus.UP,
                checked_at=base - timedelta(minutes=2),
                latency_ms=10,
                http_status=200,
                error_message=None,
                check_mode="http",
            ),
            HealthCheckResult(
                endpoint_id=endpoint.id,
                status=HealthCheckStatus.DEGRADED,
                checked_at=base - timedelta(minutes=1),
                latency_ms=2500,
                http_status=503,
                error_message=None,
                check_mode="http",
            ),
        ]
    )
    db_session.commit()

    statuses = EndpointHealthNotificationsService(db_session).load_previous_statuses(
        [_result(endpoint.id, HealthCheckStatus.DOWN, offset_minutes=0)]
    )

    assert statuses == {(endpoint.id, "http"): "degraded"}


def test_previous_endpoint_status_projection_ignores_other_check_modes(db_session):
    endpoint = StorageEndpoint(
        name="Multi mode endpoint",
        endpoint_url="https://multi-mode.example.test",
        provider=StorageProvider.CEPH.value,
        is_default=True,
    )
    db_session.add(endpoint)
    db_session.commit()
    base = utcnow()
    HealthCheckPersistenceService(db_session).stage_results(
        [
            HealthCheckResult(
                endpoint_id=endpoint.id,
                status=HealthCheckStatus.DEGRADED,
                checked_at=base - timedelta(minutes=2),
                latency_ms=2500,
                http_status=503,
                error_message=None,
                check_mode="http",
            ),
            HealthCheckResult(
                endpoint_id=endpoint.id,
                status=HealthCheckStatus.UP,
                checked_at=base - timedelta(minutes=1),
                latency_ms=10,
                http_status=200,
                error_message=None,
                check_mode="s3",
            ),
        ]
    )
    db_session.commit()

    statuses = EndpointHealthNotificationsService(db_session).load_previous_statuses(
        [_result(endpoint.id, HealthCheckStatus.DOWN, offset_minutes=0)]
    )

    assert statuses == {(endpoint.id, "http"): "degraded"}


def test_previous_endpoint_status_projection_survives_raw_history_expiry(db_session):
    endpoint = StorageEndpoint(
        name="Returning endpoint",
        endpoint_url="https://returning.example.test",
        provider=StorageProvider.CEPH.value,
        is_default=True,
    )
    admin = User(
        email="returning-admin@example.test",
        hashed_password="x",
        role=UserRole.UI_ADMIN.value,
        is_active=True,
    )
    db_session.add_all([endpoint, admin])
    db_session.commit()
    base = utcnow()
    HealthCheckPersistenceService(db_session).stage_results(
        [
            HealthCheckResult(
                endpoint_id=endpoint.id,
                status=HealthCheckStatus.UP,
                checked_at=base - timedelta(minutes=2),
                latency_ms=10,
                http_status=200,
                error_message=None,
                check_mode="http",
            ),
            HealthCheckResult(
                endpoint_id=endpoint.id,
                status=HealthCheckStatus.DOWN,
                checked_at=base - timedelta(minutes=1),
                latency_ms=None,
                http_status=503,
                error_message="connection refused",
                check_mode="http",
            ),
        ]
    )
    db_session.commit()
    # The raw retention purges the check history but never the latest row.
    db_session.execute(sa.delete(EndpointHealthCheck))
    db_session.commit()

    previous_statuses = EndpointHealthNotificationsService(db_session).load_previous_statuses(
        [_result(endpoint.id, HealthCheckStatus.UP, offset_minutes=0)]
    )
    assert previous_statuses == {(endpoint.id, "http"): "down"}

    created = EndpointHealthNotificationsService(db_session).create_transition_notifications(
        results=[_result(endpoint.id, HealthCheckStatus.UP, offset_minutes=1)],
        endpoints={int(endpoint.id): endpoint},
        previous_statuses=previous_statuses,
    )
    db_session.commit()

    assert created == 1
    notification = db_session.scalar(
        sa.select(UserNotification).where(UserNotification.user_id == admin.id)
    )
    assert notification is not None
    assert notification.severity == "info"
    assert notification.payload["previous_status"] == "down"
    assert notification.payload["current_status"] == "up"


def test_previous_endpoint_status_requires_a_latest_projection_row(db_session):
    # The projection is the single source of truth for transitions: a raw
    # history staged out of band without its latest row no longer feeds the
    # previous statuses instead of returning a divergent answer.
    endpoint = StorageEndpoint(
        name="Raw only endpoint",
        endpoint_url="https://raw-only.example.test",
        provider=StorageProvider.CEPH.value,
        is_default=True,
    )
    db_session.add(endpoint)
    db_session.commit()
    now = utcnow()
    db_session.add_all(
        [
            EndpointHealthCheck(
                storage_endpoint_id=endpoint.id,
                checked_at=now - timedelta(minutes=2),
                http_status=200,
                latency_ms=10,
                check_mode="http",
                status="up",
            ),
            EndpointHealthCheck(
                storage_endpoint_id=endpoint.id,
                checked_at=now - timedelta(minutes=1),
                http_status=503,
                latency_ms=2500,
                check_mode="http",
                status="degraded",
            ),
        ]
    )
    db_session.commit()

    statuses = EndpointHealthNotificationsService(db_session).load_previous_statuses(
        [_result(endpoint.id, HealthCheckStatus.DOWN, offset_minutes=0)]
    )

    assert statuses == {}


def test_previous_endpoint_status_projection_breaks_timestamp_ties_by_write_order(db_session):
    # Two raw checks share one timestamp: the retired raw scan tie-broke on
    # the highest row id, and the projection keeps the same answer because
    # the latest row is rewritten in staging order.
    endpoint = StorageEndpoint(
        name="Tied timestamp endpoint",
        endpoint_url="https://tied.example.test",
        provider=StorageProvider.CEPH.value,
        is_default=True,
    )
    db_session.add(endpoint)
    db_session.commit()
    tied = utcnow()
    HealthCheckPersistenceService(db_session).stage_results(
        [
            HealthCheckResult(
                endpoint_id=endpoint.id,
                status=HealthCheckStatus.DEGRADED,
                checked_at=tied,
                latency_ms=2500,
                http_status=503,
                error_message=None,
                check_mode="http",
            ),
            HealthCheckResult(
                endpoint_id=endpoint.id,
                status=HealthCheckStatus.UP,
                checked_at=tied,
                latency_ms=10,
                http_status=200,
                error_message=None,
                check_mode="http",
            ),
        ]
    )
    db_session.commit()

    statuses = EndpointHealthNotificationsService(db_session).load_previous_statuses(
        [_result(endpoint.id, HealthCheckStatus.DOWN, offset_minutes=0)]
    )

    assert statuses == {(endpoint.id, "http"): "up"}

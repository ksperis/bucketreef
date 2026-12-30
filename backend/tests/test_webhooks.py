# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import ast
from dataclasses import replace
from datetime import datetime, timedelta
import hashlib
import hmac
import ipaddress
from pathlib import Path
import threading
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import requests
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.schema import CreateTable
from sqlalchemy import event, func, select, text
from sqlalchemy.orm import Session, sessionmaker
from pydantic import ValidationError

from app.core.config import Settings
from app.core.domain_errors import WebhookEndpointNotFoundError
from app.db import AuditLog, User, WebhookDelivery, WebhookEndpoint, WebhookEndpointSubscription
from app.core.domain_enums import UserRole
from app.models.webhook import WebhookEndpointPayload
from app.services.audit_policy import should_persist_audit_action
from app.services.audit_service import AuditService
from app.services.operation_lease_service import OperationLeaseService
from app.services.webhook_catalog import (
    KNOWN_WEBHOOK_EVENT_TYPES,
    MIGRATION_EVENT_TYPE,
)
from app.services.webhook_query_service import WebhookQueryService
from app.services.webhook_service import (
    WebhookEventPublisher,
    WebhookQueueError,
    WebhookService,
    serialize_webhook_payload,
    validate_webhook_target_url,
    webhook_dispatcher_enabled,
    webhook_runtime_config,
)
from app.services.webhook_worker import WebhookDeliveryWorker
from app.utils.time import utcnow
from tests.db_transaction_test_utils import (
    fail_next_sqlite_statement_with_busy_snapshot,
    fail_next_transaction_commit,
)


def test_webhook_endpoint_payload_requires_complete_state() -> None:
    with pytest.raises(ValidationError):
        WebhookEndpointPayload.model_validate(
            {
                "name": "ops",
                "url": "https://hooks.example.test/ops",
            }
        )


def _create_endpoint(
    db_session,
    monkeypatch,
    *,
    name: str,
    event_types: list[str],
    enabled: bool = True,
):
    monkeypatch.setattr("app.services.webhook_service.validate_webhook_target_url", lambda *_args, **_kwargs: None)
    return WebhookService(db_session).create_endpoint(
        WebhookEndpointPayload(
            name=name,
            url=f"https://hooks.example.test/{name}",
            enabled=enabled,
            event_types=event_types,
        )
    )


def test_webhook_secret_is_one_time_and_encrypted_at_rest(db_session, monkeypatch):
    created = _create_endpoint(
        db_session,
        monkeypatch,
        name="ops",
        event_types=["*"],
        enabled=False,
    )

    assert created.signing_secret
    assert created.has_signing_secret is True
    raw_secret = db_session.execute(
        text("SELECT signing_secret FROM webhook_endpoints WHERE id = :endpoint_id"),
        {"endpoint_id": created.id},
    ).scalar_one()
    assert raw_secret != created.signing_secret
    assert created.signing_secret not in raw_secret

    listed = WebhookQueryService(db_session).list_endpoints()
    loaded = WebhookQueryService(db_session).get_endpoint(created.id)
    assert listed[0].has_signing_secret is True
    assert not hasattr(listed[0], "signing_secret")
    assert not hasattr(loaded, "signing_secret")


def test_webhook_query_service_raises_typed_error_for_missing_endpoint(db_session):
    with pytest.raises(WebhookEndpointNotFoundError, match=r"^Webhook endpoint not found$"):
        WebhookQueryService(db_session).get_endpoint(999999)


def test_webhook_list_endpoints_loads_subscriptions_in_one_query(db_session, monkeypatch):
    _create_endpoint(
        db_session,
        monkeypatch,
        name="audit-events",
        event_types=["audit.admin.update_ui_user"],
    )
    _create_endpoint(
        db_session,
        monkeypatch,
        name="all-events",
        event_types=["*"],
    )
    subscription_selects: list[str] = []
    bind = db_session.get_bind()

    def track_subscription_selects(_conn, _cursor, statement, _parameters, _context, _executemany):
        if "FROM webhook_endpoint_subscriptions" in statement:
            subscription_selects.append(statement)

    event.listen(bind, "before_cursor_execute", track_subscription_selects)
    try:
        listed = WebhookQueryService(db_session).list_endpoints()
    finally:
        event.remove(bind, "before_cursor_execute", track_subscription_selects)

    assert {item.name: item.event_types for item in listed} == {
        "all-events": ["*"],
        "audit-events": ["audit.admin.update_ui_user"],
    }
    assert len(subscription_selects) == 1


def test_webhook_create_rolls_back_when_commit_fails(db_session, monkeypatch):
    monkeypatch.setattr("app.services.webhook_service.validate_webhook_target_url", lambda *_args, **_kwargs: None)

    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            WebhookService(db_session).create_endpoint(
                WebhookEndpointPayload(
                    name="failed-create",
                    url="https://hooks.example.test/failed-create",
                    enabled=True,
                    event_types=["*"],
                )
            )

    assert db_session.scalar(select(func.count()).select_from(WebhookEndpoint)) == 0


def test_webhook_create_retries_busy_snapshot_without_duplicate_subscriptions(db_session, monkeypatch):
    monkeypatch.setattr("app.services.webhook_service.validate_webhook_target_url", lambda *_args, **_kwargs: None)

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "INSERT INTO webhook_endpoints",
    ) as matching_statements:
        created = WebhookService(db_session).create_endpoint(
            WebhookEndpointPayload(
                name="busy-create",
                url="https://hooks.example.test/busy-create",
                enabled=True,
                event_types=["*", "audit.admin.update_ui_user"],
            )
        )

    assert len(matching_statements) == 2
    assert db_session.scalar(select(func.count()).select_from(WebhookEndpoint)) == 1
    assert db_session.scalar(
        select(func.count())
        .select_from(WebhookEndpointSubscription)
        .where(WebhookEndpointSubscription.endpoint_id == created.id)
    ) == 1


def test_webhook_update_rolls_back_when_commit_fails(db_session, monkeypatch):
    created = _create_endpoint(db_session, monkeypatch, name="before-update", event_types=["*"])

    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            WebhookService(db_session).update_endpoint(
                created.id,
                WebhookEndpointPayload(
                    name="after-update",
                    url="https://hooks.example.test/after-update",
                    enabled=True,
                    event_types=["*"],
                ),
            )

    db_session.expire_all()
    assert db_session.get(WebhookEndpoint, created.id).name == "before-update"


def test_webhook_update_retries_busy_snapshot_without_duplicate_subscriptions(db_session, monkeypatch):
    created = _create_endpoint(db_session, monkeypatch, name="busy-update-before", event_types=["*"])

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "DELETE FROM webhook_endpoint_subscriptions",
    ) as matching_statements:
        updated = WebhookService(db_session).update_endpoint(
            created.id,
            WebhookEndpointPayload(
                name="busy-update-after",
                url="https://hooks.example.test/busy-update-after",
                enabled=True,
                event_types=["audit.admin.update_ui_user"],
            ),
        )

    assert len(matching_statements) == 2
    assert updated.name == "busy-update-after"
    subscriptions = db_session.scalars(
        select(WebhookEndpointSubscription).where(
            WebhookEndpointSubscription.endpoint_id == created.id
        )
    ).all()
    assert [row.event_type for row in subscriptions] == ["audit.admin.update_ui_user"]


def test_webhook_delete_rolls_back_when_commit_fails(db_session, monkeypatch):
    created = _create_endpoint(db_session, monkeypatch, name="delete-failure", event_types=["*"])

    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            WebhookService(db_session).delete_endpoint(created.id)

    assert db_session.get(WebhookEndpoint, created.id) is not None


def test_webhook_delete_retries_busy_snapshot(db_session, monkeypatch):
    created = _create_endpoint(db_session, monkeypatch, name="busy-delete", event_types=["*"])

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "DELETE FROM webhook_endpoints",
    ) as matching_statements:
        WebhookService(db_session).delete_endpoint(created.id)

    assert len(matching_statements) == 2
    assert db_session.get(WebhookEndpoint, created.id) is None


def test_webhook_delete_cascades_persisted_children(db_session, monkeypatch):
    created = _create_endpoint(db_session, monkeypatch, name="delete-cascade", event_types=["*"])
    db_session.add(
        WebhookDelivery(
            delivery_id="delivery-delete-cascade",
            event_id="event-delete-cascade",
            endpoint_id=created.id,
            event_type="audit.admin.update_ui_user",
            payload={"event": "delete-cascade"},
        )
    )
    db_session.commit()

    WebhookService(db_session).delete_endpoint(created.id)

    assert db_session.scalar(
        select(func.count())
        .select_from(WebhookDelivery)
        .where(WebhookDelivery.endpoint_id == created.id)
    ) == 0
    assert db_session.scalar(
        select(func.count())
        .select_from(WebhookEndpointSubscription)
        .where(WebhookEndpointSubscription.endpoint_id == created.id)
    ) == 0


def test_webhook_secret_rotation_rolls_back_when_commit_fails(db_session, monkeypatch):
    created = _create_endpoint(db_session, monkeypatch, name="rotate-failure", event_types=["*"])
    endpoint = db_session.get(WebhookEndpoint, created.id)
    original_secret = endpoint.signing_secret

    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            WebhookService(db_session).rotate_secret(created.id)

    db_session.expire_all()
    assert db_session.get(WebhookEndpoint, created.id).signing_secret == original_secret


def test_webhook_secret_rotation_retries_busy_snapshot_with_stable_secret(db_session, monkeypatch):
    created = _create_endpoint(db_session, monkeypatch, name="busy-rotate", event_types=["*"])
    generated_secrets: list[str] = []

    def generate_secret() -> str:
        secret = f"stable-secret-{len(generated_secrets) + 1}"
        generated_secrets.append(secret)
        return secret

    monkeypatch.setattr("app.services.webhook_service._new_signing_secret", generate_secret)
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE webhook_endpoints",
    ) as matching_statements:
        rotated = WebhookService(db_session).rotate_secret(created.id)

    assert len(matching_statements) == 2
    assert generated_secrets == ["stable-secret-1"]
    assert rotated.signing_secret == "stable-secret-1"
    db_session.expire_all()
    assert db_session.get(WebhookEndpoint, created.id).signing_secret == "stable-secret-1"


def test_webhook_event_publish_rolls_back_when_commit_fails(db_session, monkeypatch):
    _create_endpoint(db_session, monkeypatch, name="publish-failure", event_types=["*"])

    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            WebhookEventPublisher(db_session).publish_event(
                event_type="audit.admin.update_ui_user",
                data={"entity_id": "42"},
                commit=True,
            )

    assert db_session.scalar(select(func.count()).select_from(WebhookDelivery)) == 0


def test_webhook_event_publish_retries_busy_snapshot_without_duplicate_deliveries(db_session, monkeypatch):
    first = _create_endpoint(db_session, monkeypatch, name="busy-publish-1", event_types=["*"])
    second = _create_endpoint(db_session, monkeypatch, name="busy-publish-2", event_types=["*"])

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "INSERT INTO webhook_deliveries",
    ) as matching_statements:
        delivery_ids = WebhookEventPublisher(db_session).publish_event(
            event_type="audit.admin.update_ui_user",
            data={"entity_id": "42"},
            commit=True,
        )

    assert len(matching_statements) >= 2
    assert len(delivery_ids) == 2
    assert len(set(delivery_ids)) == 2
    deliveries = db_session.scalars(
        select(WebhookDelivery).where(WebhookDelivery.delivery_id.in_(delivery_ids))
    ).all()
    assert len(deliveries) == 2
    assert {row.endpoint_id for row in deliveries} == {first.id, second.id}
    assert len({row.event_id for row in deliveries}) == 1


def test_webhook_event_publisher_types_database_queue_failures(db_session, monkeypatch):
    publisher = WebhookEventPublisher(db_session)

    def fail_endpoint_lookup(*_args, **_kwargs):
        raise SQLAlchemyError("database unavailable")

    monkeypatch.setattr(publisher, "_event_endpoints", fail_endpoint_lookup)

    with pytest.raises(WebhookQueueError) as exc_info:
        publisher.publish_event(
            event_type="audit.admin.update_ui_user",
            data={"entity_id": "42"},
            commit=True,
        )

    assert isinstance(exc_info.value.__cause__, SQLAlchemyError)


def test_webhook_event_publisher_matches_wildcard_and_exact_subscriptions(db_session, monkeypatch):
    wildcard = _create_endpoint(db_session, monkeypatch, name="all", event_types=["*"])
    exact = _create_endpoint(
        db_session,
        monkeypatch,
        name="audit",
        event_types=["audit.admin.update_ui_user"],
    )
    _create_endpoint(db_session, monkeypatch, name="migration", event_types=[MIGRATION_EVENT_TYPE])

    delivery_ids = WebhookEventPublisher(db_session).publish_event(
        event_type="audit.admin.update_ui_user",
        data={"entity_id": "42"},
        commit=True,
    )

    deliveries = db_session.scalars(
        select(WebhookDelivery).where(WebhookDelivery.delivery_id.in_(delivery_ids))
    ).all()
    assert len(delivery_ids) == 2
    assert {delivery.endpoint_id for delivery in deliveries} == {wildcard.id, exact.id}
    assert len({delivery.event_id for delivery in deliveries}) == 1
    assert all(delivery.status == "pending" for delivery in deliveries)


def test_disabled_endpoint_is_skipped_for_production_events_but_accepts_test(db_session, monkeypatch):
    created = _create_endpoint(db_session, monkeypatch, name="disabled", event_types=["*"], enabled=False)

    WebhookEventPublisher(db_session).publish_event(
        event_type="audit.admin.update_ui_user",
        data={},
        commit=True,
    )
    assert db_session.scalar(select(func.count()).select_from(WebhookDelivery)) == 0

    queued = WebhookService(db_session).enqueue_test(created.id)
    delivery = db_session.scalars(
        select(WebhookDelivery).where(WebhookDelivery.delivery_id == queued.delivery_id)
    ).one()
    assert delivery.is_test is True
    assert delivery.status == "pending"


def test_endpoint_without_secret_cannot_be_enabled(db_session, monkeypatch):
    endpoint = WebhookEndpoint(
        name="legacy migration webhook",
        url="https://hooks.example.test/legacy",
        enabled=False,
        signing_secret=None,
    )
    db_session.add(endpoint)
    db_session.commit()
    monkeypatch.setattr("app.services.webhook_service.validate_webhook_target_url", lambda *_args, **_kwargs: None)

    with pytest.raises(ValueError, match="Rotate the signing secret"):
        WebhookService(db_session).update_endpoint(
            endpoint.id,
            WebhookEndpointPayload(
                name=endpoint.name,
                url=endpoint.url,
                enabled=True,
                event_types=[MIGRATION_EVENT_TYPE],
            ),
        )


def test_audit_service_queues_control_plane_event_but_excludes_object_data_plane(db_session, monkeypatch):
    endpoint = _create_endpoint(db_session, monkeypatch, name="audit-all", event_types=["*"])

    AuditService(db_session).record_action(
        user=None,
        user_email="admin@example.test",
        user_role="ui_superadmin",
        scope="admin",
        action="update_ui_user",
        entity_type="user",
        entity_id="7",
    )
    delivery = db_session.scalars(
        select(WebhookDelivery).where(WebhookDelivery.endpoint_id == endpoint.id)
    ).one()
    assert delivery.event_type == "audit.admin.update_ui_user"

    AuditService(db_session).record_action(
        user=None,
        user_email="admin@example.test",
        user_role="ui_superadmin",
        scope="browser",
        action="upload_object",
        entity_type="object",
        entity_id="secret-file.bin",
    )
    assert db_session.scalar(
        select(func.count())
        .select_from(WebhookDelivery)
        .where(WebhookDelivery.endpoint_id == endpoint.id)
    ) == 1


def test_audit_webhook_queue_failure_does_not_discard_persisted_audit_log(
    db_session,
    monkeypatch,
):
    def fail_publish(*_args, **_kwargs):
        raise WebhookQueueError("queue unavailable")

    monkeypatch.setattr(WebhookEventPublisher, "publish_audit_event", fail_publish)

    AuditService(db_session).record_action(
        user=None,
        user_email="admin@example.test",
        user_role="ui_superadmin",
        scope="admin",
        action="update_ui_user",
        entity_type="user",
        entity_id="7",
    )

    assert db_session.scalar(select(func.count()).select_from(AuditLog)) == 1


def test_audit_webhook_does_not_mask_unexpected_publisher_failure(db_session, monkeypatch):
    def fail_publish(*_args, **_kwargs):
        raise RuntimeError("unexpected publisher regression")

    monkeypatch.setattr(WebhookEventPublisher, "publish_audit_event", fail_publish)

    with pytest.raises(RuntimeError, match="unexpected publisher regression"):
        AuditService(db_session).record_action(
            user=None,
            user_email="admin@example.test",
            user_role="ui_superadmin",
            scope="admin",
            action="update_ui_user",
            entity_type="user",
            entity_id="7",
        )

    assert db_session.scalar(select(func.count()).select_from(AuditLog)) == 1


def test_literal_persisted_audit_actions_are_present_in_webhook_catalog():
    app_root = Path(__file__).resolve().parents[1] / "app"
    missing: list[str] = []

    for path in app_root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            function_name = (
                node.func.attr
                if isinstance(node.func, ast.Attribute)
                else node.func.id
                if isinstance(node.func, ast.Name)
                else ""
            )
            if function_name != "record_action":
                continue
            keywords = {keyword.arg: keyword.value for keyword in node.keywords if keyword.arg}

            def literal(name: str) -> str | None:
                value = keywords.get(name)
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    return value.value
                return None

            scope = literal("scope")
            action = literal("action")
            if scope and action and should_persist_audit_action(action):
                event_type = f"audit.{scope}.{action}"
                if event_type not in KNOWN_WEBHOOK_EVENT_TYPES:
                    missing.append(f"{event_type} ({path.relative_to(app_root.parent)}:{node.lineno})")

    assert missing == []


def test_retired_bucket_migration_rollback_events_are_absent_from_webhook_catalog():
    assert {
        "audit.manager.rollback_bucket_migration",
        "audit.manager.rollback_bucket_migration_item",
        "audit.manager.rollback_failed_bucket_migration_items",
    }.isdisjoint(KNOWN_WEBHOOK_EVENT_TYPES)


def test_openstack_audit_actions_are_present_in_webhook_catalog():
    expected = {
        "audit.admin.openstack.cloud.create",
        "audit.admin.openstack.cloud.delete",
        "audit.admin.openstack.cloud.update",
        "audit.auth.connection.create.openstack",
        "audit.auth.openstack.connect",
        "audit.auth.openstack.connect.failure",
        "audit.auth.openstack.connection.forget",
        "audit.auth.openstack.context.activate",
        "audit.auth.openstack.disconnect",
    }

    assert expected <= KNOWN_WEBHOOK_EVENT_TYPES


def test_transactional_webhook_failure_rolls_back_only_webhook_savepoint(db_session, monkeypatch):
    endpoint = _create_endpoint(db_session, monkeypatch, name="savepoint", event_types=["*"])
    business_user = User(
        email="business-state@example.test",
        full_name="Business State",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_USER.value,
    )
    db_session.add(business_user)
    publisher = WebhookEventPublisher(db_session)

    def fail_publish(**_kwargs):
        now = utcnow()
        db_session.add(
            WebhookDelivery(
                delivery_id="savepoint-rollback-delivery",
                event_id="savepoint-rollback-event",
                endpoint_id=endpoint.id,
                event_type="system.endpoint_health.changed",
                payload={},
                is_test=False,
                status="pending",
                attempt_count=0,
                next_attempt_at=now,
                created_at=now,
                updated_at=now,
            )
        )
        db_session.flush()
        raise RuntimeError("webhook queue write failed")

    monkeypatch.setattr(publisher, "publish_event", fail_publish)
    with pytest.raises(RuntimeError, match="webhook queue write failed"):
        publisher.publish_event_in_current_transaction(
            event_type="system.endpoint_health.changed",
            data={"endpoint_id": 1},
        )

    db_session.commit()
    assert business_user.id is not None
    assert db_session.get(User, business_user.id) is not None
    assert db_session.scalar(
        select(func.count())
        .select_from(WebhookDelivery)
        .where(WebhookDelivery.delivery_id == "savepoint-rollback-delivery")
    ) == 0


def test_transactional_webhook_does_not_classify_business_flush_failure_as_queue_failure(
    db_session,
    monkeypatch,
):
    publisher = WebhookEventPublisher(db_session)

    def fail_flush(*_args, **_kwargs):
        raise SQLAlchemyError("business flush failed")

    monkeypatch.setattr(db_session, "flush", fail_flush)

    with pytest.raises(SQLAlchemyError, match="business flush failed"):
        publisher.publish_event_in_current_transaction(
            event_type="system.endpoint_health.changed",
            data={"endpoint_id": 1},
        )


def test_production_webhook_target_requires_https_and_explicit_allowlist(monkeypatch):
    settings = Settings(
        _env_file=None,
        app_env="production",
        webhook_allowed_hosts=[],
        webhook_allow_private_targets=False,
    )
    with pytest.raises(ValueError, match="host is not allowed by policy"):
        validate_webhook_target_url("https://hooks.example.test/events", settings)

    settings = Settings(
        _env_file=None,
        app_env="production",
        webhook_allowed_hosts=["hooks.example.test"],
        webhook_allow_private_targets=False,
    )
    monkeypatch.setattr(
        "app.utils.network_targets.resolve_hostname_ips",
        lambda _host: {ipaddress.ip_address("93.184.216.34")},
    )
    validate_webhook_target_url("https://hooks.example.test/events", settings)
    with pytest.raises(ValueError, match="valid https URL"):
        validate_webhook_target_url("http://hooks.example.test/events", settings)


def test_webhook_runtime_lease_always_exceeds_http_timeout():
    runtime = webhook_runtime_config(
        Settings(
            _env_file=None,
            webhook_timeout_seconds=45.2,
            webhook_worker_lease_seconds=15,
        )
    )
    assert runtime.timeout_seconds == 45.2
    assert runtime.lease_seconds >= 56


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("webhook_timeout_seconds", 0.09),
        ("webhook_poll_interval_seconds", 0.19),
    ],
)
def test_webhook_runtime_minimums_are_validated_by_settings(setting, value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{setting: value})


@pytest.mark.parametrize(
    ("profile", "admin_enabled", "worker_enabled", "expected"),
    [
        ("full", None, True, True),
        ("admin", True, True, True),
        ("user", False, True, False),
        ("admin", True, False, False),
        ("full", False, True, False),
    ],
)
def test_webhook_dispatcher_is_owned_only_by_admin_capable_profiles(
    profile,
    admin_enabled,
    worker_enabled,
    expected,
):
    settings = Settings(
        _env_file=None,
        deployment_profile=profile,
        runtime_surfaces=[] if profile == "full" and admin_enabled is False else None,
        webhook_worker_enabled=worker_enabled,
    )

    assert webhook_dispatcher_enabled(settings) is expected


def test_webhook_schema_compiles_for_postgresql_with_timezone_and_cascade():
    dialect = postgresql.dialect()
    endpoint_sql = str(CreateTable(WebhookEndpoint.__table__).compile(dialect=dialect))
    subscription_sql = str(CreateTable(WebhookEndpointSubscription.__table__).compile(dialect=dialect))
    delivery_sql = str(CreateTable(WebhookDelivery.__table__).compile(dialect=dialect))

    assert "TIMESTAMP WITH TIME ZONE" in endpoint_sql
    assert delivery_sql.count("TIMESTAMP WITH TIME ZONE") >= 4
    assert "ON DELETE CASCADE" in subscription_sql
    assert "ON DELETE CASCADE" in delivery_sql
    assert "SERIAL" in endpoint_sql
    assert "SERIAL" in delivery_sql


def test_webhook_wire_serializer_preserves_canonical_body_contract():
    payload = {
        "version": 1,
        "type": "audit.admin.update_ui_user",
        "occurred_at": "2026-10-30T12:34:56+00:00",
        "id": "event-1",
        "data": {"value": "é", "count": 2},
    }

    assert serialize_webhook_payload(payload) == (
        b'{"data":{"count":2,"value":"\\u00e9"},"id":"event-1",'
        b'"occurred_at":"2026-10-30T12:34:56+00:00",'
        b'"type":"audit.admin.update_ui_user","version":1}'
    )


def test_worker_signs_exact_body_and_marks_success(db_session, monkeypatch):
    created = _create_endpoint(
        db_session,
        monkeypatch,
        name="signed",
        event_types=["audit.admin.update_ui_user"],
    )
    delivery_ids = WebhookEventPublisher(db_session).publish_event(
        event_type="audit.admin.update_ui_user",
        data={"value": "a b", "count": 2},
        commit=True,
    )
    delivery = db_session.scalars(
        select(WebhookDelivery).where(WebhookDelivery.delivery_id == delivery_ids[0])
    ).one()
    session_factory = sessionmaker(bind=db_session.get_bind())
    worker = WebhookDeliveryWorker(session_factory)

    monkeypatch.setattr("app.services.webhook_worker.validate_webhook_target_url", lambda *_args, **_kwargs: None)
    with patch("app.services.webhook_worker.requests.post") as post:
        post.return_value = SimpleNamespace(status_code=204, headers={})
        worker._deliver_one(delivery.id)

    assert post.call_count == 1
    _args, kwargs = post.call_args
    body = kwargs["data"]
    headers = kwargs["headers"]
    assert body == serialize_webhook_payload(delivery.payload)
    expected = hmac.new(
        created.signing_secret.encode("utf-8"),
        headers["X-BucketReef-Timestamp"].encode("ascii") + b"." + body,
        hashlib.sha256,
    ).hexdigest()
    assert headers["X-BucketReef-Signature"] == f"v1={expected}"
    assert headers["X-BucketReef-Delivery"] == delivery.delivery_id
    assert headers["X-BucketReef-Event"] == delivery.event_type
    assert kwargs["allow_redirects"] is False

    db_session.rollback()
    delivered = db_session.get(WebhookDelivery, delivery.id)
    assert delivered.status == "delivered"
    assert delivered.attempt_count == 1
    assert delivered.last_http_status == 204


def test_worker_posts_without_transaction_and_busy_persistence_does_not_repost(
    db_session,
    monkeypatch,
):
    _create_endpoint(
        db_session,
        monkeypatch,
        name="busy-persistence",
        event_types=["audit.admin.update_ui_user"],
    )
    delivery_id = WebhookEventPublisher(db_session).publish_event(
        event_type="audit.admin.update_ui_user",
        data={},
        commit=True,
    )[0]
    delivery = db_session.scalars(
        select(WebhookDelivery).where(WebhookDelivery.delivery_id == delivery_id)
    ).one()
    worker_sessions: list[Session] = []

    class TrackingSession(Session):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            worker_sessions.append(self)

    worker = WebhookDeliveryWorker(
        sessionmaker(bind=db_session.get_bind(), class_=TrackingSession)
    )
    monkeypatch.setattr(
        "app.services.webhook_worker.validate_webhook_target_url",
        lambda *_args, **_kwargs: None,
    )
    post_calls = 0

    def post(*_args, **_kwargs):
        nonlocal post_calls
        post_calls += 1
        assert worker_sessions
        assert all(session.in_transaction() is False for session in worker_sessions)
        return SimpleNamespace(status_code=204, headers={})

    monkeypatch.setattr("app.services.webhook_worker.requests.post", post)

    # The first matching statement is the attempt claim; the busy snapshot
    # lands on the response persistence and replays without reposting.
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE webhook_deliveries",
        occurrence=2,
    ) as matching_statements:
        worker._deliver_one(delivery.id)

    assert post_calls == 1
    assert len(matching_statements) == 3
    db_session.rollback()
    persisted = db_session.get(WebhookDelivery, delivery.id)
    assert persisted.status == "delivered"
    assert persisted.attempt_count == 1


def test_worker_commit_failure_rolls_back_and_leaves_delivery_retriable(
    db_session,
    monkeypatch,
):
    _create_endpoint(
        db_session,
        monkeypatch,
        name="commit-retry",
        event_types=["audit.admin.update_ui_user"],
    )
    delivery_id = WebhookEventPublisher(db_session).publish_event(
        event_type="audit.admin.update_ui_user",
        data={},
        commit=True,
    )[0]
    delivery = db_session.scalars(
        select(WebhookDelivery).where(WebhookDelivery.delivery_id == delivery_id)
    ).one()

    worker = WebhookDeliveryWorker(sessionmaker(bind=db_session.get_bind()))
    monkeypatch.setattr(
        "app.services.webhook_worker.validate_webhook_target_url",
        lambda *_args, **_kwargs: None,
    )

    with patch("app.services.webhook_worker.requests.post") as post:
        post.return_value = SimpleNamespace(status_code=204, headers={})
        # The first commit is the attempt claim; the failed one is the
        # response persistence, which must leave the delivery retriable.
        with fail_next_transaction_commit(db_session, occurrence=2):
            with pytest.raises(RuntimeError, match="commit failed"):
                worker._deliver_one(delivery.id)

        db_session.rollback()
        pending = db_session.get(WebhookDelivery, delivery.id)
        assert pending.status == "pending"
        assert pending.attempt_count == 0

        db_session.rollback()
        worker._deliver_one(delivery.id)

    db_session.rollback()
    delivered = db_session.get(WebhookDelivery, delivery.id)
    assert delivered.status == "delivered"
    assert delivered.attempt_count == 1
    assert post.call_count == 2


@pytest.mark.parametrize("failure_source", ["validation", "request"])
def test_worker_centralizes_error_sanitization(db_session, monkeypatch, failure_source):
    _create_endpoint(
        db_session,
        monkeypatch,
        name=f"sanitize-{failure_source}",
        event_types=["audit.admin.update_ui_user"],
    )
    delivery_id = WebhookEventPublisher(db_session).publish_event(
        event_type="audit.admin.update_ui_user",
        data={},
        commit=True,
    )[0]
    delivery = db_session.scalars(
        select(WebhookDelivery).where(WebhookDelivery.delivery_id == delivery_id)
    ).one()
    worker = WebhookDeliveryWorker(sessionmaker(bind=db_session.get_bind()))
    sensitive_message = "secret_key=TOPSECRET endpoint=https://private.example.test/webhook"

    if failure_source == "validation":
        monkeypatch.setattr(
            "app.services.webhook_worker.validate_webhook_target_url",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(
                ValueError(sensitive_message)
            ),
        )
        worker._deliver_one(delivery.id)
    else:
        monkeypatch.setattr(
            "app.services.webhook_worker.validate_webhook_target_url",
            lambda *_args, **_kwargs: None,
        )
        with patch(
            "app.services.webhook_worker.requests.post",
            side_effect=requests.RequestException(sensitive_message),
        ):
            worker._deliver_one(delivery.id)

    db_session.rollback()
    persisted = db_session.get(WebhookDelivery, delivery.id)
    assert persisted.last_error == "secret_key=<redacted> endpoint=<redacted-url>"


def test_worker_propagates_unexpected_request_runtime_error(db_session, monkeypatch):
    _create_endpoint(
        db_session,
        monkeypatch,
        name="unexpected-request-error",
        event_types=["audit.admin.update_ui_user"],
    )
    delivery_id = WebhookEventPublisher(db_session).publish_event(
        event_type="audit.admin.update_ui_user",
        data={},
        commit=True,
    )[0]
    delivery = db_session.scalars(
        select(WebhookDelivery).where(WebhookDelivery.delivery_id == delivery_id)
    ).one()
    worker = WebhookDeliveryWorker(sessionmaker(bind=db_session.get_bind()))
    monkeypatch.setattr(
        "app.services.webhook_worker.validate_webhook_target_url",
        lambda *_args, **_kwargs: None,
    )

    with patch(
        "app.services.webhook_worker.requests.post",
        side_effect=RuntimeError("unexpected request wrapper failure"),
    ):
        with pytest.raises(RuntimeError, match="unexpected request wrapper failure"):
            worker._deliver_one(delivery.id)

    db_session.rollback()
    persisted = db_session.get(WebhookDelivery, delivery.id)
    assert persisted.status == "pending"
    assert persisted.attempt_count == 0
    assert persisted.last_error is None


def test_worker_retries_429_with_retry_after_then_fails_at_attempt_limit(db_session, monkeypatch):
    _create_endpoint(db_session, monkeypatch, name="retry", event_types=["audit.admin.update_ui_user"])
    delivery_ids = WebhookEventPublisher(db_session).publish_event(
        event_type="audit.admin.update_ui_user",
        data={},
        commit=True,
    )
    delivery = db_session.scalars(
        select(WebhookDelivery).where(WebhookDelivery.delivery_id == delivery_ids[0])
    ).one()
    session_factory = sessionmaker(bind=db_session.get_bind())
    worker = WebhookDeliveryWorker(session_factory)
    worker._runtime = replace(
        worker._runtime,
        max_attempts=2,
        retry_initial_seconds=30,
        retry_max_seconds=3600,
    )
    monkeypatch.setattr("app.services.webhook_worker.validate_webhook_target_url", lambda *_args, **_kwargs: None)

    before = utcnow()
    with patch("app.services.webhook_worker.requests.post") as post:
        post.return_value = SimpleNamespace(status_code=429, headers={"Retry-After": "120"})
        worker._deliver_one(delivery.id)

    db_session.rollback()
    retrying = db_session.get(WebhookDelivery, delivery.id)
    assert retrying.status == "retrying"
    assert retrying.attempt_count == 1
    assert retrying.next_attempt_at >= before + timedelta(seconds=119)
    # The retry transition releases the attempt reservation.
    assert retrying.in_flight_token is None
    assert retrying.in_flight_until is None

    with patch("app.services.webhook_worker.requests.post") as post:
        post.return_value = SimpleNamespace(status_code=503, headers={})
        db_session.rollback()
        worker._deliver_one(delivery.id)

    db_session.rollback()
    failed = db_session.get(WebhookDelivery, delivery.id)
    assert failed.status == "failed"
    assert failed.attempt_count == 2
    assert failed.last_http_status == 503
    assert failed.in_flight_token is None
    assert failed.in_flight_until is None


def test_worker_dispatches_delivery_persisted_before_worker_creation(db_session, monkeypatch):
    _create_endpoint(db_session, monkeypatch, name="restart", event_types=["audit.admin.update_ui_user"])
    delivery_ids = WebhookEventPublisher(db_session).publish_event(
        event_type="audit.admin.update_ui_user",
        data={"after": "restart"},
        commit=True,
    )
    session_factory = sessionmaker(bind=db_session.get_bind())
    worker = WebhookDeliveryWorker(session_factory)
    monkeypatch.setattr("app.services.webhook_worker.validate_webhook_target_url", lambda *_args, **_kwargs: None)

    with patch("app.services.webhook_worker.requests.post") as post:
        post.return_value = SimpleNamespace(status_code=200, headers={})
        assert worker._dispatch_due() is True

    db_session.rollback()
    delivery = db_session.scalars(
        select(WebhookDelivery).where(WebhookDelivery.delivery_id == delivery_ids[0])
    ).one()
    assert delivery.status == "delivered"
    assert delivery.attempt_count == 1


class _SimulatedClock:
    """A controllable ``utcnow`` replacement for the reservation window."""

    def __init__(self, start: datetime) -> None:
        self.current = start

    def __call__(self) -> datetime:
        return self.current

    def advance(self, seconds: float) -> None:
        self.current = self.current + timedelta(seconds=seconds)


def test_worker_reservation_blocks_a_second_concurrent_attempt(db_session, monkeypatch):
    _create_endpoint(db_session, monkeypatch, name="in-flight", event_types=["audit.admin.update_ui_user"])
    delivery_id = WebhookEventPublisher(db_session).publish_event(
        event_type="audit.admin.update_ui_user",
        data={},
        commit=True,
    )[0]
    delivery = db_session.scalars(
        select(WebhookDelivery).where(WebhookDelivery.delivery_id == delivery_id)
    ).one()
    session_factory = sessionmaker(bind=db_session.get_bind())
    worker_a = WebhookDeliveryWorker(session_factory)
    worker_b = WebhookDeliveryWorker(session_factory)
    monkeypatch.setattr(
        "app.services.webhook_worker.validate_webhook_target_url",
        lambda *_args, **_kwargs: None,
    )
    entered = threading.Event()
    release = threading.Event()
    post_calls = 0

    def slow_post(*_args, **_kwargs):
        nonlocal post_calls
        post_calls += 1
        entered.set()
        assert release.wait(timeout=10)
        return SimpleNamespace(status_code=204, headers={})

    monkeypatch.setattr("app.services.webhook_worker.requests.post", slow_post)
    owner = threading.Thread(target=worker_a._deliver_one, args=(delivery.id,))
    owner.start()
    assert entered.wait(timeout=10)
    try:
        # The first attempt holds the live reservation: the second owner does
        # not send a duplicate copy while it is unexpired.
        worker_b._deliver_one(delivery.id)
        assert post_calls == 1
    finally:
        release.set()
        owner.join(timeout=10)
    assert not owner.is_alive()

    db_session.rollback()
    persisted = db_session.get(WebhookDelivery, delivery.id)
    assert persisted.status == "delivered"
    assert persisted.attempt_count == 1
    assert persisted.in_flight_token is None
    assert persisted.in_flight_until is None


def test_late_attempt_result_cannot_overwrite_a_newer_outcome(db_session, monkeypatch):
    _create_endpoint(db_session, monkeypatch, name="stale-attempt", event_types=["audit.admin.update_ui_user"])
    delivery_id = WebhookEventPublisher(db_session).publish_event(
        event_type="audit.admin.update_ui_user",
        data={},
        commit=True,
    )[0]
    delivery = db_session.scalars(
        select(WebhookDelivery).where(WebhookDelivery.delivery_id == delivery_id)
    ).one()
    session_factory = sessionmaker(bind=db_session.get_bind())
    clock = _SimulatedClock(utcnow())
    monkeypatch.setattr("app.services.webhook_worker.utcnow", clock)
    worker_a = WebhookDeliveryWorker(session_factory)
    worker_b = WebhookDeliveryWorker(session_factory)
    monkeypatch.setattr(
        "app.services.webhook_worker.validate_webhook_target_url",
        lambda *_args, **_kwargs: None,
    )

    # The first owner reserves the attempt and sends, then stalls before
    # persisting its 503 outcome.
    token_a = worker_a._claim_attempt(delivery.id)
    assert token_a is not None
    late_response = SimpleNamespace(status_code=503, headers={})
    clock.advance(worker_a._runtime.timeout_seconds + 11)

    # The reservation expired: a second worker takes over and delivers.
    with patch("app.services.webhook_worker.requests.post") as post:
        post.return_value = SimpleNamespace(status_code=204, headers={})
        worker_b._deliver_one(delivery.id)
    assert post.call_count == 1

    # The stalled attempt finally wakes up: its late results must be dropped
    # instead of retrying or failing an already delivered delivery.
    worker_a._persist_delivery_response(delivery.id, late_response, token_a)
    worker_a._persist_delivery_failure(
        delivery.id, requests.RequestException("late failure"), token_a
    )

    db_session.rollback()
    persisted = db_session.get(WebhookDelivery, delivery.id)
    assert persisted.status == "delivered"
    assert persisted.attempt_count == 1
    assert persisted.last_http_status == 204
    assert persisted.in_flight_token is None


def test_expired_reservation_lets_a_new_worker_redeliver_after_a_crash(db_session, monkeypatch):
    _create_endpoint(db_session, monkeypatch, name="crashed-attempt", event_types=["audit.admin.update_ui_user"])
    delivery_id = WebhookEventPublisher(db_session).publish_event(
        event_type="audit.admin.update_ui_user",
        data={},
        commit=True,
    )[0]
    delivery = db_session.scalars(
        select(WebhookDelivery).where(WebhookDelivery.delivery_id == delivery_id)
    ).one()
    session_factory = sessionmaker(bind=db_session.get_bind())
    clock = _SimulatedClock(utcnow())
    monkeypatch.setattr("app.services.webhook_worker.utcnow", clock)
    crashed = WebhookDeliveryWorker(session_factory)
    monkeypatch.setattr(
        "app.services.webhook_worker.validate_webhook_target_url",
        lambda *_args, **_kwargs: None,
    )

    # The crashed owner reserved the attempt and sent, but died before
    # persisting the outcome.
    token_a = crashed._claim_attempt(delivery.id)
    assert token_a is not None
    recovery = WebhookDeliveryWorker(session_factory)
    assert recovery._dispatch_due() is False

    clock.advance(crashed._runtime.timeout_seconds + 11)
    with patch("app.services.webhook_worker.requests.post") as post:
        post.return_value = SimpleNamespace(status_code=200, headers={})
        assert recovery._dispatch_due() is True
    assert post.call_count == 1

    # The dead owner's stale token no longer matches anything.
    crashed._persist_delivery_response(
        delivery.id, SimpleNamespace(status_code=503, headers={}), token_a
    )

    db_session.rollback()
    persisted = db_session.get(WebhookDelivery, delivery.id)
    assert persisted.status == "delivered"
    assert persisted.attempt_count == 1
    assert persisted.in_flight_token is None


def test_global_webhook_lease_allows_only_one_dispatch_owner(db_session):
    session_factory = sessionmaker(bind=db_session.get_bind())
    with session_factory() as first_db, session_factory() as second_db:
        first_service = OperationLeaseService(first_db)
        second_service = OperationLeaseService(second_db)
        first = first_service.acquire("webhooks:dispatch", ttl_seconds=60, owner="worker-one")
        assert first is not None
        assert second_service.acquire("webhooks:dispatch", ttl_seconds=60, owner="worker-two") is None

        first_service.release(first)
        second = second_service.acquire("webhooks:dispatch", ttl_seconds=60, owner="worker-two")
        assert second is not None
        second_service.release(second)


def test_worker_retention_purges_terminal_deliveries_only(db_session, monkeypatch):
    endpoint = _create_endpoint(db_session, monkeypatch, name="retention", event_types=["*"])
    old = utcnow() - timedelta(days=2)
    rows = [
        WebhookDelivery(
            delivery_id="terminal-old",
            event_id="event-terminal-old",
            endpoint_id=endpoint.id,
            event_type="audit.admin.update_ui_user",
            payload={},
            is_test=False,
            status="delivered",
            attempt_count=1,
            next_attempt_at=old,
            created_at=old,
            updated_at=old,
            delivered_at=old,
        ),
        WebhookDelivery(
            delivery_id="pending-old",
            event_id="event-pending-old",
            endpoint_id=endpoint.id,
            event_type="audit.admin.update_ui_user",
            payload={},
            is_test=False,
            status="pending",
            attempt_count=0,
            next_attempt_at=old,
            created_at=old,
            updated_at=old,
        ),
    ]
    db_session.add_all(rows)
    db_session.commit()
    worker = WebhookDeliveryWorker(sessionmaker(bind=db_session.get_bind()))
    worker._runtime = replace(worker._runtime, retention_days=1)

    worker._purge_if_due()

    db_session.rollback()
    assert db_session.scalar(
        select(func.count())
        .select_from(WebhookDelivery)
        .where(WebhookDelivery.delivery_id == "terminal-old")
    ) == 0
    assert db_session.scalar(
        select(func.count())
        .select_from(WebhookDelivery)
        .where(WebhookDelivery.delivery_id == "pending-old")
    ) == 1

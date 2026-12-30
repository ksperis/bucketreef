# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock
import io
import json

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session
from botocore.exceptions import ClientError
from app.services.s3_execution_context import S3ExecutionContext
from app.db import BucketMigration, BucketMigrationItem, PortalStorageSpaceMetadata
from app.models.bucket_migration import (
    BucketMigrationDiagnostic,
    BucketMigrationActionAvailability,
    BucketMigrationBucketMapping,
    BucketMigrationCreateRequest,
    BucketMigrationDetail,
    BucketMigrationEventView,
    BucketMigrationItemView,
    BucketMigrationListItem,
    BucketMigrationListResponse,
    BucketMigrationPrecheckItemView,
    BucketMigrationPrecheckReportView,
    BucketMigrationUpdateRequest,
    BucketMigrationView,
)
from app.services.bucket_migration import maintenance as bucket_migration_maintenance
from app.services.bucket_migration.diagnostics import (
    MigrationPrecheckError,
    MigrationRecoveryError,
)
from app.services.bucket_migration.execution_object_models import BucketVersionEntry
from app.services.bucket_migration.precheck_reporting import build_diagnostic
from app.services.bucket_migration_service import BucketMigrationService
from app.services.s3_client import S3OperationError
from app.services.bucket_migration.workflow import PRECHECK_MAX_AGE, available_actions, preparation_state
from app.services.managed_resource_naming import MIGRATION_PROBE_OBJECT_KEY
from app.services.mappers.bucket_migration import bucket_migration_to_detail, bucket_migration_to_list_item
from app.utils.time import utcnow
from tests.test_bucket_migration_service import (
    _create_account,
    _create_user,
    _bucket_profile_stub,
    _current_only_execution_strategy,
)
from tests.db_transaction_test_utils import fail_next_sqlite_statement_with_busy_snapshot


def test_bucket_migration_diagnostic_requires_complete_nullable_metadata():
    assert set(BucketMigrationDiagnostic.model_json_schema()["required"]) == {
        "code",
        "severity",
        "blocking",
        "scope",
        "message",
        "impact",
        "remediation",
        "permission",
        "context_id",
        "bucket",
        "details",
    }


def test_bucket_migration_maintenance_contract_uses_closed_values():
    properties = BucketMigrationView.model_json_schema()["properties"]

    assert properties["preparation_status"]["enum"] == [
        "unverified",
        "checking",
        "blocked",
        "ready",
        "stale",
    ]
    assert properties["maintenance_status"]["enum"] == [
        "idle",
        "queued",
        "running",
        "failed",
        "completed",
    ]
    operation_variants = properties["maintenance_operation"]["anyOf"]
    assert operation_variants[0]["enum"] == [
        "restore_access",
        "cleanup_source",
        "cleanup_target",
    ]
    assert operation_variants[1] == {"type": "null"}


@pytest.fixture
def prepared(db_session):
    user = _create_user(db_session)
    source = _create_account(
        db_session,
        name="source",
        endpoint_url="https://source.example.test",
        account_id="RGW001",
    )
    target = _create_account(
        db_session,
        name="target",
        endpoint_url="https://target.example.test",
        account_id="RGW002",
    )
    db_session.commit()
    service = BucketMigrationService(db_session)
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        buckets=[
            BucketMigrationBucketMapping(
                source_bucket="source-bucket", target_bucket="new-bucket"
            )
        ],
    )
    migration = service.create_migration(payload, user)
    service._precheck_can_list_bucket = Mock()
    service._count_bucket_objects = Mock(return_value=1)
    service._precheck_bucket_exists = Mock(return_value=False)
    service._precheck_policy_roundtrip = Mock()
    service._precheck_destination = Mock()
    service._inspector.inspect_bucket_state = Mock(
        return_value=_bucket_profile_stub("source-bucket")
    )
    return service, migration, payload


@pytest.mark.parametrize(
    "model",
    [
        BucketMigrationActionAvailability,
        BucketMigrationPrecheckItemView,
        BucketMigrationPrecheckReportView,
        BucketMigrationItemView,
        BucketMigrationEventView,
        BucketMigrationView,
        BucketMigrationListItem,
        BucketMigrationDetail,
        BucketMigrationListResponse,
    ],
)
def test_bucket_migration_read_models_require_complete_payloads(model):
    schema = model.model_json_schema()
    assert set(schema["required"]) == set(schema["properties"])


def test_check_is_queued_persisted_and_never_starts(prepared, db_session):
    service, migration, _ = prepared
    result = service.request_precheck(migration.id)
    assert result.status == "draft"
    assert result.preparation_status == "checking"
    service._precheck_can_list_bucket.assert_not_called()
    assert (
        service.claim_next_runnable_migration_id(worker_id="copy", lease_seconds=60)
        is None
    )
    assert (
        service.claim_next_preparation_id(worker_id="check", lease_seconds=60)
        == migration.id
    )
    service.run_precheck(migration.id, worker_id="check")
    db_session.expire_all()
    detail = service.get_migration(migration.id)
    assert detail.status == "draft"
    assert detail.preparation_status == "unverified"
    service._precheck_policy_roundtrip.assert_not_called()
    service._precheck_destination.assert_not_called()
    assert not available_actions(detail)["start"]["enabled"]


def test_preparation_writes_progress_once_per_checked_bucket(prepared, db_session):
    service, migration, _ = prepared
    migration_id = migration.id
    migration.items.append(BucketMigrationItem(source_bucket="second-source", target_bucket="second-target"))
    db_session.commit()
    statements = []

    def observe_update(_connection, _cursor, statement, _params, _context, _executemany):
        if statement.startswith("UPDATE bucket_migrations SET"):
            statements.append(statement)

    engine = db_session.get_bind()
    sa.event.listen(engine, "before_cursor_execute", observe_update)
    try:
        checked = service.run_precheck(migration_id, active_checks=False)
    finally:
        sa.event.remove(engine, "before_cursor_execute", observe_update)

    assert checked.preparation_status == "unverified"
    assert len(checked.precheck_report["items"]) == 2
    assert len(statements) == 4  # Start, one result per bucket, completion.


def test_preparation_lease_claim_and_completion_retry_sqlite_busy_snapshot(
    prepared, db_session
):
    service, migration, _ = prepared
    migration.preparation_status = "checking"
    migration.preparation_requested_at = utcnow()
    db_session.commit()

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session, "UPDATE bucket_migrations"
    ) as claim_statements:
        claimed = service.claim_next_preparation_id(
            worker_id="check", lease_seconds=60
        )

    assert claimed == migration.id
    service._bind_workflow_lease(migration.id, "check")
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session, "UPDATE bucket_migrations"
    ) as completion_statements:
        completed = service._complete_precheck_report(
            migration, {"items": [], "checks": []}, revision=migration.configuration_revision, active_checks=True
        )

    assert completed.preparation_status == "ready"
    assert completed.worker_lease_owner is None
    assert completed.worker_lease_until is None
    assert len(claim_statements) >= 2
    assert len(completion_statements) >= 2


def test_active_checks_require_explicit_start_and_current_revision(prepared):
    service, migration, payload = prepared
    service.run_precheck(migration.id, active_checks=True)
    assert migration.status == "draft"
    assert available_actions(migration)["start"]["enabled"]
    with pytest.raises(ValueError, match="revision"):
        service.start_migration(migration.id, configuration_revision=2)
    service.update_draft_migration(
        migration.id,
        BucketMigrationUpdateRequest(**payload.model_dump(), configuration_revision=1),
    )
    assert migration.configuration_revision == 2
    assert migration.preparation_status == "stale"
    with pytest.raises(ValueError, match="active checks"):
        service.start_migration(migration.id, configuration_revision=1)


def test_expired_report_cannot_start(prepared):
    service, migration, _ = prepared
    service.run_precheck(migration.id, active_checks=True)
    migration.precheck_checked_at = utcnow() - timedelta(minutes=16)
    assert preparation_state(migration) == "stale"
    with pytest.raises(ValueError, match="active checks"):
        service.start_migration(migration.id, configuration_revision=1)


def test_start_persists_sanitized_precondition_errors(prepared):
    service, migration, _ = prepared
    service.run_precheck(migration.id, active_checks=True)
    service._revalidate_transfer_preconditions = Mock(
        side_effect=ValueError(
            "secret_key=TOPSECRET endpoint=https://private.example.test/admin"
        )
    )

    with pytest.raises(ValueError, match="TOPSECRET"):
        service.start_migration(migration.id, configuration_revision=1)

    report = migration.precheck_report
    assert report["checks"][0]["code"] == "start_precondition_changed"
    assert report["checks"][0]["message"] == (
        "secret_key=<redacted> endpoint=<redacted-url>"
    )


def test_start_precondition_failure_retries_sqlite_busy(prepared, db_session):
    service, migration, _ = prepared
    service.run_precheck(migration.id, active_checks=True)
    service._revalidate_transfer_preconditions = Mock(
        side_effect=ValueError("Source versioning changed since preparation")
    )
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migrations",
    ) as statements:
        with pytest.raises(ValueError, match="versioning changed"):
            service.start_migration(migration.id, configuration_revision=1)

    assert len(statements) >= 2
    assert migration.preparation_status == "stale"
    assert migration.precheck_report["checks"][0]["code"] == "start_precondition_changed"


def test_start_failure_cannot_overwrite_a_new_precheck(prepared):
    service, migration, _ = prepared
    migration_id = migration.id
    service.run_precheck(migration_id, active_checks=True)

    def queue_checks_while_revalidating(_migration):
        with Session(service.db.get_bind()) as db:
            BucketMigrationService(db).request_precheck(migration_id, active_checks=True)
        raise ValueError("Source versioning changed since preparation")

    service._revalidate_transfer_preconditions = queue_checks_while_revalidating
    with pytest.raises(ValueError, match="versioning changed"):
        service.start_migration(migration_id, configuration_revision=1)

    current = service.get_migration(migration_id)
    assert current.preparation_status == "checking"
    assert current.precheck_report is None


def test_start_cannot_queue_a_draft_with_a_replacement_precheck(prepared):
    service, migration, _ = prepared
    migration_id = migration.id
    service.run_precheck(migration_id, active_checks=True)
    replacement_checked_at = migration.precheck_checked_at + timedelta(microseconds=1)

    def replace_report_while_revalidating(_migration):
        with service.db.get_bind().begin() as connection:
            connection.execute(
                sa.update(BucketMigration)
                .where(BucketMigration.id == migration_id)
                .values(precheck_checked_at=replacement_checked_at)
            )

    service._revalidate_transfer_preconditions = replace_report_while_revalidating
    with pytest.raises(ValueError, match="migration changed"):
        service.start_migration(migration_id, configuration_revision=1)

    current = service.get_migration(migration_id)
    assert current.status == "draft"
    assert current.preparation_status == "ready"
    assert current.precheck_checked_at == replacement_checked_at


def test_start_rolls_back_if_the_report_expires_during_checks(prepared, monkeypatch):
    service, migration, _ = prepared
    migration_id = migration.id
    service.run_precheck(migration_id, active_checks=True)
    now = migration.precheck_checked_at
    monkeypatch.setattr("app.services.bucket_migration.workflow.utcnow", lambda: now)

    def finish_checks_after_expiration(_migration):
        nonlocal now
        now += PRECHECK_MAX_AGE + timedelta(seconds=1)

    service._revalidate_transfer_preconditions = finish_checks_after_expiration
    with pytest.raises(ValueError, match="Precheck must pass before start"):
        service.start_migration(migration_id, configuration_revision=1)

    current = service.get_migration(migration_id)
    assert current.status == "draft"
    assert preparation_state(current) == "stale"
    assert not any(event.message == "Migration queued." for event in current.events)


@pytest.mark.parametrize(
    ("command", "status", "item_status"),
    [
        ("resume_migration", "paused", "paused"),
        ("continue_after_presync", "awaiting_cutover", "awaiting_cutover"),
        ("retry_item", "failed", "failed"),
        ("retry_failed_items", "failed", "failed"),
    ],
)
def test_transfer_commands_reject_a_changed_migration_after_checks(prepared, command, status, item_status):
    service, migration, _ = prepared
    migration_id = migration.id
    item = migration.items[0]
    item_id = item.id
    migration.status, item.status = status, item_status
    service._commit()
    replacement_updated_at = migration.updated_at + timedelta(microseconds=1)

    def finish_another_operation(_migration, **_kwargs):
        with service.db.get_bind().begin() as connection:
            connection.execute(
                sa.update(BucketMigration)
                .where(BucketMigration.id == migration_id)
                .values(updated_at=replacement_updated_at)
            )

    service._revalidate_transfer_preconditions = finish_another_operation
    kwargs = {"continue_after_presync": {"confirmed": True}, "retry_item": {"item_id": item_id}}
    with pytest.raises(ValueError, match="migration changed"):
        getattr(service, command)(migration_id, **kwargs.get(command, {}))

    current = service.get_migration(migration_id)
    assert current.status == status
    assert current.updated_at == replacement_updated_at
    assert current.items[0].status == item_status


def test_immediate_copy_requires_interruption_confirmation(prepared):
    service, migration, _ = prepared
    migration.mode = "one_shot"
    service._commit()
    service.run_precheck(migration.id, active_checks=True)
    with pytest.raises(ValueError, match="interruption"):
        service.start_migration(migration.id, configuration_revision=1)
    assert migration.status == "draft"
    assert (
        service.start_migration(
            migration.id, configuration_revision=1, confirm_write_interruption=True
        ).status
        == "queued"
    )


def test_existing_destination_blocks_instead_of_skipping(prepared):
    service, migration, _ = prepared
    service._precheck_bucket_exists.return_value = True
    service.run_precheck(migration.id, active_checks=True)
    assert migration.preparation_status == "blocked"
    report = migration.precheck_report
    check = next(
        entry
        for entry in report["items"][0]["checks"]
        if entry["code"] == "target_exists"
    )
    assert check["blocking"] is True
    assert check["remediation"] == "Choose a new destination name."
    assert migration.items[0].status == "pending"


@pytest.mark.parametrize("side", ["source", "target"])
def test_managed_portal_bucket_blocks_migration_precheck(prepared, db_session, side):
    service, migration, _ = prepared
    db_session.add(PortalStorageSpaceMetadata(
        account_id=int(getattr(migration, f"{side}_context_id")),
        bucket_name=getattr(migration.items[0], f"{side}_bucket"),
        owner_user_id=migration.created_by_user_id,
        origin="imported",
    ))
    db_session.commit()
    service.run_precheck(migration.id, active_checks=True)
    assert migration.preparation_status == "blocked"
    assert any(check["code"] == "portal_managed_bucket" and check["blocking"]
               for check in migration.precheck_report["items"][0]["checks"])
    service._precheck_can_list_bucket.assert_not_called()
    service._precheck_policy_roundtrip.assert_not_called()
    service._inspector.inspect_bucket_state.assert_not_called()


def test_unknown_destination_existence_blocks_precheck(prepared):
    service, migration, _ = prepared
    service._precheck_bucket_exists.return_value = None

    service.run_precheck(migration.id, active_checks=True)

    assert migration.preparation_status == "blocked"
    check = next(
        entry
        for entry in migration.precheck_report["items"][0]["checks"]
        if entry["code"] == "target_existence_unknown"
    )
    assert check["blocking"] is True


def test_failed_destination_existence_probe_blocks_precheck(prepared):
    service, migration, _ = prepared
    service._precheck_bucket_exists.side_effect = MigrationPrecheckError("probe failed")

    service.run_precheck(migration.id, active_checks=True)

    assert migration.preparation_status == "blocked"
    check = next(
        entry
        for entry in migration.precheck_report["items"][0]["checks"]
        if entry["code"] == "target_existence_failed"
    )
    assert check["blocking"] is True
    assert "probe failed" in check["message"]


def test_destination_checks_run_without_write_lock(prepared):
    service, migration, _ = prepared
    migration.lock_target_writes = False
    service._commit()
    service.run_precheck(migration.id, active_checks=True)
    service._precheck_destination.assert_called_once()


def test_changed_destination_blocks_start(prepared):
    service, migration, _ = prepared
    service.run_precheck(migration.id, active_checks=True)
    service._precheck_bucket_exists.return_value = True
    with pytest.raises(ValueError, match="already exists"):
        service.start_migration(migration.id, configuration_revision=1)
    assert migration.status == "draft"


def test_same_endpoint_copy_aggregates_success(prepared):
    service, migration, _ = prepared
    migration.use_same_endpoint_copy = True
    service._commit()
    service._is_same_endpoint = Mock(return_value=True)
    service._precheck_same_endpoint_copy_source_access = Mock(return_value="validated")
    service.run_precheck(migration.id, active_checks=True)
    report = migration.precheck_report
    assert any(
        check["code"] == "same_endpoint_copy_validated"
        for check in report["items"][0]["checks"]
    )


def test_source_deletion_configuration_field_is_rejected(prepared):
    _, _, payload = prepared
    with pytest.raises(ValueError, match="delete_source"):
        BucketMigrationCreateRequest(**{**payload.model_dump(), "delete_source": True})


@pytest.mark.parametrize(
    "name",
    [
        "UPPER",
        "a",
        "has space",
        "bad..dots",
        "1.2.3.4",
        "999.999.999.999",
        "bad-",
        "xn--reserved",
        "x" * 64,
    ],
)
def test_invalid_destinations_rejected_by_backend(prepared, name):
    service, _, payload = prepared
    payload.buckets[0].target_bucket = name
    with pytest.raises(ValueError, match="Invalid destination"):
        service._build_bucket_mappings(payload)


def test_content_and_tag_access_are_checked_without_trimming(prepared):
    service, _, _ = prepared
    client = Mock()
    client.list_objects_v2.return_value = {"Contents": [{"Key": " key "}]}
    client.get_object.return_value = {"Body": io.BytesIO(b"content")}
    client.get_object_tagging.side_effect = ClientError(
        {"Error": {"Code": "AccessDenied"}}, "GetObjectTagging"
    )
    service._context_client = Mock(return_value=client)
    with pytest.raises(RuntimeError, match="GetObjectTagging"):
        BucketMigrationService._precheck_can_list_bucket(
            service, SimpleNamespace(), "source-bucket"
        )
    client.get_object.assert_called_once_with(Bucket="source-bucket", Key=" key ")
    client.get_object_tagging.assert_called_once_with(
        Bucket="source-bucket", Key=" key "
    )


def test_forbidden_destination_is_unknown_not_absent(prepared):
    service, _, _ = prepared
    client = Mock()
    client.head_bucket.side_effect = ClientError(
        {
            "Error": {"Code": "AccessDenied"},
            "ResponseMetadata": {"HTTPStatusCode": 403},
        },
        "HeadBucket",
    )
    client.list_buckets.return_value = {"Buckets": []}
    service._context_client = Mock(return_value=client)
    assert (
        BucketMigrationService._precheck_bucket_exists(
            service, SimpleNamespace(), "other-bucket"
        )
        is None
    )


def test_policy_intent_precedes_mutation_and_survives_interruption(
    prepared, db_session
):
    service, migration, _ = prepared
    item = migration.items[0]
    service._preparation_item = item
    policy = {"Version": "2012-10-17", "Statement": []}
    configuration = Mock()
    configuration.get_policy.return_value = policy

    def interrupted(*args):
        durable = db_session.scalar(
            sa.select(BucketMigrationItem.preparation_effects).where(BucketMigrationItem.id == item.id)
        )
        assert durable["source_policy"]["policy"] == policy
        raise KeyboardInterrupt("process interrupted")

    configuration.put_policy.side_effect = interrupted
    service._configuration = configuration
    with pytest.raises(KeyboardInterrupt):
        BucketMigrationService._precheck_policy_roundtrip(
            service, service._resolve_context(migration.source_context_id).execution_context, item.source_bucket
        )
    assert item.preparation_effects
    configuration.put_policy.side_effect = None
    service._recover_preparation_effects(migration)
    assert item.preparation_effects is None
    configuration.put_policy.assert_called_with(
        item.source_bucket,
        service._resolve_context(migration.source_context_id).execution_context,
        policy,
    )


def test_preparation_effect_clear_retries_sqlite_busy(prepared, db_session):
    service, migration, _ = prepared
    item = migration.items[0]
    item.preparation_effects = {
        "source_policy": {
            "context_id": migration.source_context_id,
            "bucket": item.source_bucket,
            "policy": None,
        }
    }
    db_session.commit()
    service._workflow_migration_id = migration.id
    service._workflow_worker_id = None

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migration_items",
    ) as statements:
        service._clear_preparation_effect(item, "source_policy")

    assert len(statements) >= 2
    assert item.preparation_effects is None
    db_session.expire_all()
    assert db_session.get(BucketMigrationItem, item.id).preparation_effects is None


def test_policy_roundtrip_types_provider_failure_after_restoration(prepared):
    service, migration, _ = prepared
    item = migration.items[0]
    service._preparation_item = item
    configuration = Mock()
    configuration.get_policy.side_effect = [None, None]
    configuration.put_policy.side_effect = S3OperationError("policy provider unavailable")
    service._configuration = configuration

    with pytest.raises(
        MigrationPrecheckError,
        match="Unable to apply source protection during precheck",
    ):
        BucketMigrationService._precheck_policy_roundtrip(
            service,
            service._resolve_context(migration.source_context_id).execution_context,
            item.source_bucket,
        )

    assert item.preparation_effects is None
    configuration.delete_policy.assert_called_once()


def test_prepare_migration_run_retries_sqlite_busy(prepared, db_session):
    service, migration, _ = prepared
    migration.status = "queued"
    db_session.commit()

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migrations",
    ) as statements:
        current = service._prepare_migration_run(
            migration,
            worker_id=None,
            lease_seconds=30,
        )

    assert len(statements) >= 2
    assert current is not None
    assert current.status == "running"


def test_start_command_retries_sqlite_busy(prepared, db_session):
    service, migration, _ = prepared
    service.run_precheck(migration.id, active_checks=True)
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migrations",
    ) as statements:
        queued = service.start_migration(migration.id, configuration_revision=1)

    assert len(statements) >= 2
    assert queued.status == "queued"
    db_session.expire_all()
    assert db_session.get(BucketMigration, migration.id).status == "queued"


def test_sync_progress_checkpoint_retries_sqlite_busy_without_double_counting(
    prepared,
    db_session,
):
    service, migration, _ = prepared
    item = migration.items[0]

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migration_items",
    ) as statements:
        _migration, current_item = service._persist_sync_progress_checkpoint(
            migration.id,
            item.id,
            copied_inc=3,
            deleted_inc=2,
        )

    assert len(statements) >= 2
    assert current_item.objects_copied == 3
    assert current_item.objects_deleted == 2
    db_session.expire_all()
    stored_item = db_session.get(BucketMigrationItem, item.id)
    assert stored_item.objects_copied == 3
    assert stored_item.objects_deleted == 2


def test_item_running_checkpoint_retries_without_replaying_execution(
    prepared,
    db_session,
):
    service, migration, _ = prepared
    item = migration.items[0]
    service._revalidate_transfer_preconditions = Mock()
    service._run_item = Mock()

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migration_items",
    ) as statements:
        service._execute_migration_item(
            migration,
            item,
            SimpleNamespace(),
            SimpleNamespace(),
            control_check=lambda: "run",
        )

    assert len(statements) >= 2
    service._run_item.assert_called_once()
    db_session.expire_all()
    assert db_session.get(BucketMigrationItem, item.id).status == "running"


def test_target_lock_checkpoint_retries_without_replaying_policy_apply(
    prepared,
    db_session,
):
    service, migration, _ = prepared
    item = migration.items[0]
    migration.mode = "pre_sync"
    item.status = "running"
    item.step = "apply_target_lock"
    item.target_lock_applied = True
    item.pre_sync_done = False
    db_session.commit()
    service._apply_target_write_lock_policy = Mock()

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migration_items",
    ) as statements:
        _migration, current_item = service._run_apply_target_lock_step(
            migration,
            item,
            service._resolve_context(migration.target_context_id),
        )

    assert len(statements) >= 2
    service._apply_target_write_lock_policy.assert_called_once()
    assert current_item.step == "pre_sync"


def test_target_lock_intent_retries_sqlite_busy_before_policy_apply(
    prepared,
    db_session,
):
    service, migration, _ = prepared
    item = migration.items[0]
    target = service._resolve_context(migration.target_context_id)
    service._configuration.get_policy = Mock(return_value=None)
    service._configuration.put_policy = Mock()

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migration_items",
    ) as statements:
        service._apply_target_write_lock_policy(target, item.target_bucket, item)

    assert len(statements) >= 2
    service._configuration.put_policy.assert_called_once()
    assert not db_session.is_modified(item, include_collections=True)
    db_session.expire_all()
    stored = db_session.get(BucketMigrationItem, item.id)
    assert stored.target_lock_applied is True


def test_target_lock_intent_replays_missing_policy_without_replacing_backup(prepared, db_session):
    service, migration, _ = prepared
    item = migration.items[0]
    target = service._resolve_context(migration.target_context_id)
    original = {"Version": "2012-10-17", "Statement": []}
    current = {"Version": "2012-10-17", "Statement": [{"Sid": "ExternalRule", "Effect": "Deny", "Action": "s3:GetObject", "Resource": "*"}]}
    item.target_lock_applied = True
    item.target_policy_backup = original
    db_session.commit()
    service._configuration.get_policy = Mock(return_value=current)
    service._configuration.put_policy = Mock()

    # The worker persisted the intent, but stopped before writing the lock.
    service._apply_target_write_lock_policy(target, item.target_bucket, item)

    service._configuration.put_policy.assert_called_once()
    installed = service._configuration.put_policy.call_args.args[2]
    assert installed["Statement"][0] == current["Statement"][0]
    assert installed["Statement"][1]["Sid"] == "BucketReefMigrationTargetWriteLockDeny"
    db_session.refresh(item)
    assert item.target_policy_backup == original

    service._configuration.get_policy.return_value = installed
    service._apply_target_write_lock_policy(target, item.target_bucket, item)
    service._configuration.put_policy.assert_called_once()


def test_source_read_only_intent_retries_sqlite_busy_before_policy_apply(
    prepared,
    db_session,
):
    service, migration, _ = prepared
    item = migration.items[0]
    source = service._resolve_context(migration.source_context_id)
    service._configuration.get_policy = Mock(return_value=None)
    service._configuration.put_policy = Mock()

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migration_items",
    ) as statements:
        service._apply_read_only_policy(
            source.execution_context,
            item.source_bucket,
            item,
        )

    assert len(statements) >= 2
    service._configuration.put_policy.assert_called_once()
    assert not db_session.is_modified(item, include_collections=True)
    db_session.expire_all()
    stored = db_session.get(BucketMigrationItem, item.id)
    assert stored.read_only_applied is True


def test_failed_restoration_blocks_checks_edits_and_start(prepared):
    service, migration, payload = prepared
    item = migration.items[0]
    item.preparation_effects = {
        "source_policy": {
            "bucket": item.source_bucket,
            "context_id": migration.source_context_id,
            "policy": None,
        }
    }
    service._configuration.delete_policy = Mock(
        side_effect=RuntimeError("AccessDenied token=do-not-leak")
    )
    service._commit()
    service.run_precheck(migration.id, active_checks=True)
    assert migration.preparation_status == "blocked"
    assert "do-not-leak" not in migration.error_message
    assert available_actions(migration)["restore_access"]["enabled"]
    with pytest.raises(ValueError):
        service.update_draft_migration(
            migration.id,
            BucketMigrationUpdateRequest(**payload.model_dump(), configuration_revision=1),
        )
    with pytest.raises(ValueError):
        service.start_migration(migration.id, configuration_revision=1)
    assert item.preparation_effects


def test_available_actions_combine_item_cleanup_and_access_state():
    item = SimpleNamespace(
        preparation_effects=None,
        source_deleted=False,
        status="failed",
        read_only_applied=True,
        target_lock_applied=False,
        target_created_by_migration=True,
    )
    migration = SimpleNamespace(
        items=[item],
        status="completed_with_errors",
        preparation_status="ready",
        maintenance_status="idle",
        archived=False,
        configuration_revision=1,
        precheck_checked_at=utcnow(),
    )

    actions = available_actions(migration)

    assert actions["retry"]["enabled"] is True
    assert actions["restore_access"]["enabled"] is True
    assert actions["cleanup_target"]["enabled"] is True
    assert actions["cleanup_source"]["enabled"] is False
    assert actions["delete"]["enabled"] is False

    migration.status = "awaiting_cutover"
    assert not available_actions(migration)["cutover"]["enabled"]
    item.status = "awaiting_cutover"
    assert available_actions(migration)["cutover"]["enabled"]


def test_available_actions_keep_archived_migrations_readable_but_not_replayable():
    protected_item = SimpleNamespace(
        preparation_effects=None,
        source_deleted=False,
        status="failed",
        read_only_applied=True,
        target_lock_applied=False,
        target_created_by_migration=True,
    )
    archived = SimpleNamespace(
        items=[protected_item],
        status="completed_with_errors",
        preparation_status="unverified",
        maintenance_status="idle",
        archived=True,
        configuration_revision=1,
        precheck_checked_at=None,
    )

    actions = available_actions(archived)

    # History stays readable and restorable, but the current engine never
    # replays or cleans up an archived row.
    assert actions["retry"]["enabled"] is False
    assert actions["cleanup_source"]["enabled"] is False
    assert actions["cleanup_target"]["enabled"] is False
    assert actions["restore_access"]["enabled"] is True
    assert actions["delete"]["enabled"] is False

    protected_item.read_only_applied = False
    assert available_actions(archived)["delete"]["enabled"] is True


def test_archived_migration_refuses_replay_commands(prepared, db_session):
    service, migration, _ = prepared
    migration.archived = True
    migration.status = "failed"
    db_session.commit()

    with pytest.raises(ValueError, match="Historical or busy migrations cannot be replayed"):
        service.retry_failed_items(migration.id)


def test_stale_worker_cannot_publish_ready(prepared):
    service, migration, _ = prepared
    service.request_precheck(migration.id, active_checks=True)
    service.claim_next_preparation_id(worker_id="owner", lease_seconds=60)
    with pytest.raises(RuntimeError, match="lease"):
        service.run_precheck(migration.id, worker_id="other")
    assert service.get_migration(migration.id).preparation_status == "checking"


@pytest.mark.parametrize("resuming", [False, True])
def test_precheck_progress_tracks_the_saved_report(prepared, resuming):
    service, migration, _ = prepared
    progress_counts: list[int] = []
    service.request_precheck(migration.id, active_checks=True)
    if resuming:
        migration.precheck_report = {"checks": [], "items": [{"bucket": "source-bucket", "checks": []}]}
        migration.worker_lease_owner = "expired-worker"
        migration.worker_lease_until = utcnow() - timedelta(seconds=1)
        service._commit()
    assert service.claim_next_preparation_id(worker_id="checker", lease_seconds=60) == migration.id

    def list_count():
        (stored, counts), = service.list_migrations()
        return bucket_migration_to_list_item(stored, counts).preparation_completed_items

    def run_planner(current, *, checked_at, check_access, save_item_plan):
        check_access()
        progress_counts.append(list_count())
        report = {
            "checked_at": checked_at.isoformat(),
            "checks": [],
            "items": [{"bucket": "source-bucket", "checks": []}],
        }
        save_item_plan(report, service._precheck_planner._build_item_plan(
            item_id=current.items[0].id,
            checked_at=checked_at,
            source_object_count=None,
            target_object_count=None,
            source_profile=None,
            strategy="current_only",
        ))
        progress_counts.append(list_count())
        return report

    service._precheck_planner.run = Mock(side_effect=run_planner)

    checked = service.run_precheck(migration.id, worker_id="checker")

    assert progress_counts == [int(resuming), 1]
    assert list_count() == 1
    assert checked.preparation_status == "ready"


def test_interrupted_preparation_counts_diagnostics_from_the_saved_checkpoint(prepared):
    service, migration, _ = prepared

    def interrupt_planning(current, *, checked_at, check_access, save_item_plan):
        check_access()
        item = current.items[0]
        report = {
            "checked_at": checked_at.isoformat(),
            "checks": [],
            "items": [{
                "item_id": item.id,
                "source_bucket": item.source_bucket,
                "strategy": "current_only",
                "state": "blocked",
                "settings_copied": [],
                "settings_omitted": [],
                "checks": [
                    build_diagnostic(code="test_warning", severity="warning", blocking=False,
                                     scope="source_bucket", message="Count unavailable"),
                    build_diagnostic(code="test_error", severity="error", blocking=True,
                                     scope="target_bucket", message="Destination unavailable"),
                ],
            }],
        }
        save_item_plan(report, service._precheck_planner._build_item_plan(
            item_id=item.id,
            checked_at=checked_at,
            source_object_count=None,
            target_object_count=None,
            source_profile=None,
            strategy="current_only",
        ))
        raise RuntimeError("Planning interrupted")

    service._precheck_planner.run = interrupt_planning
    stored = service.run_precheck(migration.id, active_checks=True)
    detail = bucket_migration_to_detail(stored, items=stored.items, recent_events=[])

    assert detail.preparation_status == "blocked"
    assert detail.precheck_report.errors == 2
    assert detail.precheck_report.warnings == 1
    assert detail.precheck_report.items[0].blocking is True
    assert detail.precheck_report.items[0].warnings == 1
    assert [entry.code for entry in detail.precheck_report.checks] == ["preparation_interrupted"]


def test_preparation_rechecks_access_before_recording_a_temporary_change(prepared):
    service, migration, _ = prepared
    migration_id = migration.id
    source = service._resolve_context(migration.source_context_id)
    target = service._resolve_context(migration.target_context_id)
    allowed_contexts = {migration.source_context_id, migration.target_context_id}
    service._creator_allowed_context_ids = Mock(side_effect=lambda _migration: set(allowed_contexts))
    service._buckets.create_bucket = Mock(side_effect=RuntimeError("Probe creation should be blocked"))
    service._buckets.delete_bucket = Mock()
    original_persist = service._persist_item_checkpoint

    def revoke_before_journaling(migration_id, item_id, mutate):
        allowed_contexts.clear()
        return original_persist(migration_id, item_id, mutate)

    def prepare_probe(current, *, checked_at, check_access, save_item_plan):
        check_access()
        BucketMigrationService._precheck_destination(
            service, current, current.items[0], source, target, strategy="current_only",
        )

    service._persist_item_checkpoint = revoke_before_journaling
    service._precheck_planner.run = prepare_probe

    stored = service.run_precheck(migration_id, active_checks=True)

    assert stored.preparation_status == "blocked"
    assert "access has been revoked" in stored.error_message
    assert stored.items[0].preparation_effects is None
    service._buckets.create_bucket.assert_not_called()


def test_precheck_item_plan_checkpoint_retries_without_replaying_planner(
    prepared,
    db_session,
):
    service, migration, _ = prepared
    planner_calls = 0

    def run_planner(_migration, *, checked_at, check_access, save_item_plan):
        nonlocal planner_calls
        planner_calls += 1
        report = {
            "checked_at": checked_at.isoformat(),
            "checks": [],
            "items": [{"bucket": "source-bucket", "checks": []}],
        }
        save_item_plan(
            report,
            {
                "item_id": migration.items[0].id,
                "source_count": 12,
                "target_count": 3,
                "source_snapshot": {"versioning": {"enabled": False}},
                "execution_strategy": "current_only",
                "updated_at": checked_at,
            },
        )
        return report

    service._precheck_planner.run = Mock(side_effect=run_planner)

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migration_items",
    ) as statements:
        checked = service.run_precheck(migration.id, active_checks=True)

    assert len(statements) >= 2
    assert planner_calls == 1
    assert checked.preparation_status == "ready"
    item = checked.items[0]
    assert item.source_count == 12
    assert item.target_count == 3
    assert item.execution_strategy == "current_only"


def test_created_destination_provenance_allows_retry_only_for_own_bucket(prepared):
    service, migration, _ = prepared
    service.run_precheck(migration.id, active_checks=True)
    service._precheck_bucket_exists.return_value = True
    with pytest.raises(ValueError, match="already exists"):
        service._revalidate_transfer_preconditions(migration)
    migration.items[0].target_created_by_migration = True
    service._revalidate_transfer_preconditions(migration)


def test_source_revalidation_only_wraps_expected_provider_failures(prepared):
    service, migration, _ = prepared
    source = service._resolve_context(migration.source_context_id)
    item = migration.items[0]

    service._inspector.inspect_bucket_state.side_effect = S3OperationError("source unavailable")
    with pytest.raises(
        ValueError,
        match="Source 'source-bucket' needs attention: source unavailable",
    ):
        service._revalidate_source_transfer_preconditions(migration, source, item)

    service._inspector.inspect_bucket_state.side_effect = RuntimeError(
        "unexpected inspection regression"
    )
    with pytest.raises(RuntimeError, match="unexpected inspection regression"):
        service._revalidate_source_transfer_preconditions(migration, source, item)

    service._inspector.inspect_bucket_state.side_effect = TypeError("unexpected inspection bug")
    with pytest.raises(TypeError, match="unexpected inspection bug"):
        service._revalidate_source_transfer_preconditions(migration, source, item)


def test_current_only_start_does_not_require_version_content_permissions(prepared):
    service, migration, _ = prepared
    service.run_precheck(migration.id, active_checks=True)
    service._precheck_version_aware_source_access = Mock(
        side_effect=RuntimeError("version reads denied")
    )
    service.start_migration(migration.id, configuration_revision=1)
    assert migration.status == "queued"
    service._precheck_version_aware_source_access.assert_not_called()


def test_pause_tolerates_worker_transition_from_queued_to_running(prepared):
    service, migration, _ = prepared
    migration.status = "queued"
    service._commit()
    original_transition = service._persist_transition_command

    def transition_after_worker_claim(expected, **kwargs):
        with service.db.get_bind().begin() as connection:
            connection.execute(
                sa.update(BucketMigration)
                .where(BucketMigration.id == expected.migration_id)
                .values(status="running", updated_at=utcnow())
            )
        return original_transition(expected, **kwargs)

    service._persist_transition_command = transition_after_worker_claim

    paused = service.request_pause(migration.id)

    assert paused.status == "pause_requested"


def test_prepare_migration_run_does_not_overwrite_pause_after_stale_read(
    prepared, monkeypatch
):
    service, migration, _ = prepared
    migration.status = "queued"
    service._commit()
    injected = False

    def pause_after_status_check():
        nonlocal injected
        now = utcnow()
        if not injected:
            injected = True
            with service.db.get_bind().begin() as connection:
                connection.execute(
                    sa.update(BucketMigration)
                    .where(BucketMigration.id == migration.id)
                    .values(status="pause_requested")
                )
        return now

    monkeypatch.setattr(
        "app.services.bucket_migration.execution_control.utcnow",
        pause_after_status_check,
    )

    prepared_migration = service._prepare_migration_run(
        migration,
        worker_id=None,
        lease_seconds=60,
    )

    assert prepared_migration is migration
    service.db.refresh(migration)
    assert migration.status == "pause_requested"


def test_maintenance_bucket_delete_invalidates_bucket_list_caches(prepared, monkeypatch):
    service, _, _ = prepared
    account = S3ExecutionContext(context_id="17", context_kind="account", id=17, name="test", access_key=None, secret_key=None)
    context = SimpleNamespace(execution_context=account)
    client = Mock()
    service._context_client = Mock(return_value=client)
    service._precheck_bucket_exists = Mock(return_value=False)
    purge_result = SimpleNamespace(failed_count=0, missing_bucket=False)
    monkeypatch.setattr(
        bucket_migration_maintenance,
        "purge_bucket_contents",
        Mock(return_value=purge_result),
    )
    manager_cache_invalidate = Mock()
    browser_cache_invalidate = Mock()
    monkeypatch.setattr(
        bucket_migration_maintenance,
        "invalidate_bucket_listing_cache_for_context",
        manager_cache_invalidate,
    )
    monkeypatch.setattr(
        bucket_migration_maintenance,
        "BrowserService",
        Mock(
            return_value=SimpleNamespace(
                invalidate_bucket_list_cache_for_context=browser_cache_invalidate
            )
        ),
    )

    service._delete_maintenance_bucket(context, "source-bucket", lambda: "run")

    client.delete_bucket.assert_called_once_with(Bucket="source-bucket")
    manager_cache_invalidate.assert_called_once_with(account)
    browser_cache_invalidate.assert_called_once_with(account)


def test_maintenance_bucket_delete_retries_while_bucket_index_lags(prepared, monkeypatch):
    service, _, _ = prepared
    account = S3ExecutionContext(context_id="17", context_kind="account", id=17, name="test", access_key=None, secret_key=None)
    context = SimpleNamespace(execution_context=account)
    client = Mock()
    service._context_client = Mock(return_value=client)
    # Multisite RGW may keep listing the bucket until its index catches up
    # with the purge; the removal must converge within the bounded window.
    service._precheck_bucket_exists = Mock(side_effect=[True, False])
    purge_result = SimpleNamespace(failed_count=0, missing_bucket=False)
    monkeypatch.setattr(
        bucket_migration_maintenance,
        "purge_bucket_contents",
        Mock(return_value=purge_result),
    )
    # The first DeleteBucket hits the lagging index; the retry succeeds.
    lagging_index_error = ClientError(
        {"Error": {"Code": "BucketNotEmpty", "Message": "Bucket is not empty"}},
        "DeleteBucket",
    )
    client.delete_bucket = Mock(side_effect=[lagging_index_error, None])
    monkeypatch.setattr(bucket_migration_maintenance.time, "sleep", Mock())
    monkeypatch.setattr(
        bucket_migration_maintenance,
        "invalidate_bucket_listing_cache_for_context",
        Mock(),
    )
    monkeypatch.setattr(
        bucket_migration_maintenance,
        "BrowserService",
        Mock(
            return_value=SimpleNamespace(
                invalidate_bucket_list_cache_for_context=Mock()
            )
        ),
    )

    service._delete_maintenance_bucket(context, "source-bucket", lambda: "run")

    assert client.delete_bucket.call_count == 2
    bucket_migration_maintenance.time.sleep.assert_called_once_with(
        bucket_migration_maintenance.BUCKET_REMOVAL_RETRY_DELAY_SECONDS
    )


def test_cleanup_failure_preserves_verified_transfer(prepared):
    service, migration, _ = prepared
    migration.status = "completed"
    item = migration.items[0]
    item.status = "completed"
    item.read_only_applied = True
    item.target_created_by_migration = True
    service._commit()
    service._cleanup_verified_source = Mock(side_effect=RuntimeError("cleanup denied"))
    service.request_maintenance(
        migration.id, operation="cleanup_source", confirmed=True
    )
    service.run_maintenance(migration.id)
    assert migration.status == "completed"
    assert item.status == "completed"
    assert item.cleanup_error == "cleanup denied"
    assert migration.maintenance_status == "failed"
    assert not item.source_deleted


def test_access_recovery_resolves_restoration_failure_after_source_deletion(prepared):
    service, migration, _ = prepared
    migration.status = "completed"
    item = migration.items[0]
    item.status = "completed"
    item.source_deleted = True
    item.target_lock_applied = True
    item.cleanup_error = "Could not restore destination policy"
    service._configuration.get_policy = Mock(return_value=None)
    service._configuration.delete_policy = Mock()
    service._commit()
    service.request_maintenance(
        migration.id, operation="restore_access", confirmed=True
    )
    service.run_maintenance(migration.id)
    assert migration.status == item.status == "completed"
    assert migration.maintenance_status == "completed"
    assert item.cleanup_error is None
    assert item.source_deleted and not item.target_lock_applied


def test_request_maintenance_retries_sqlite_busy(prepared, db_session):
    service, migration, _ = prepared
    item = migration.items[0]
    migration.status = item.status = "completed"
    item.read_only_applied = True
    service._commit()
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migrations",
    ) as statements:
        queued = service.request_maintenance(
            migration.id,
            operation="restore_access",
            confirmed=True,
        )

    assert len(statements) >= 2
    assert queued.maintenance_status == "queued"
    assert queued.maintenance_operation == "restore_access"
    assert [
        event.message
        for event in queued.events
        if event.message == "Recovery operation queued: restore_access."
    ] == ["Recovery operation queued: restore_access."]


def test_empty_source_does_not_claim_content_and_tag_checks_passed(prepared):
    service, migration, _ = prepared
    service._precheck_can_list_bucket.return_value = False
    service._count_bucket_objects.return_value = 0
    service.run_precheck(migration.id, active_checks=False)
    checks = migration.precheck_report["items"][0]["checks"]
    diagnostic = next(
        check for check in checks if check["code"] == "source_object_reads_not_tested"
    )
    assert diagnostic["severity"] == "warning"
    assert "unverified" in diagnostic["message"]


def test_source_cleanup_requires_confirmation_and_fresh_strong_verification(prepared):
    service, migration, _ = prepared
    migration.status = "completed"
    item = migration.items[0]
    item.status = "completed"
    item.read_only_applied = True
    item.target_created_by_migration = True
    service._commit()
    with pytest.raises(ValueError, match="confirm"):
        service.request_maintenance(
            migration.id, operation="cleanup_source", confirmed=False
        )
    service._apply_target_write_lock_policy = Mock()
    service._apply_read_only_policy = Mock()
    service._cleanup_fingerprint = Mock(side_effect=["destination", "different-source"])
    service._delete_maintenance_bucket = Mock()
    service.request_maintenance(
        migration.id, operation="cleanup_source", confirmed=True
    )
    service.run_maintenance(migration.id)
    service._delete_maintenance_bucket.assert_not_called()
    assert item.status == "completed"
    assert "SHA-256" in item.cleanup_error


def test_fingerprint_detects_tag_changes_and_preserves_exact_identity(prepared):
    service, _, _ = prepared
    service._iter_bucket_objects = Mock(return_value=[SimpleNamespace(key=" key ")])
    client = Mock()
    client.get_object_tagging.return_value = {
        "TagSet": [{"Key": " tag ", "Value": " value "}]
    }
    service._context_client = Mock(return_value=client)
    service._stream_object_sha256 = Mock(return_value="same-content")
    first = service._cleanup_fingerprint(
        object(), "bucket", strategy="current_only", check=lambda: "run"
    )
    client.get_object_tagging.assert_called_with(Bucket="bucket", Key=" key ")
    client.get_object_tagging.return_value = {
        "TagSet": [{"Key": "tag", "Value": "value"}]
    }
    second = service._cleanup_fingerprint(
        object(), "bucket", strategy="current_only", check=lambda: "run"
    )
    assert first != second


def test_version_aware_fingerprint_uses_exact_version_identity(prepared):
    service, _, _ = prepared
    entries = [
        BucketVersionEntry(
            key=" key ",
            version_id="version-1",
            is_delete_marker=False,
            is_latest=False,
            last_modified=None,
            size=7,
            etag="etag",
            storage_class=None,
            order_index=0,
        ),
        BucketVersionEntry(
            key=" key ",
            version_id="delete-marker-1",
            is_delete_marker=True,
            is_latest=True,
            last_modified=None,
            size=0,
            etag=None,
            storage_class=None,
            order_index=1,
        ),
    ]
    service._iter_bucket_version_timelines = Mock(
        return_value=iter([(" key ", entries)])
    )
    client = Mock()
    client.get_object_tagging.return_value = {
        "TagSet": [{"Key": " tag ", "Value": " value "}]
    }
    service._context_client = Mock(return_value=client)
    service._stream_object_sha256 = Mock(return_value="content-sha256")
    check = Mock(return_value="run")

    service._cleanup_fingerprint(
        object(), "bucket", strategy="version_aware", check=check
    )

    client.get_object_tagging.assert_called_once_with(
        Bucket="bucket", Key=" key ", VersionId="version-1"
    )
    service._stream_object_sha256.assert_called_once_with(
        client,
        "bucket",
        " key ",
        version_id="version-1",
        control_check=check,
    )


def test_cleanup_target_keeps_success_and_source_protection(prepared):
    service, migration, _ = prepared
    migration.status = "completed_with_errors"
    failed = migration.items[0]
    failed.status = "failed"
    failed.execution_strategy = _current_only_execution_strategy()
    failed.target_created_by_migration = True
    failed.read_only_applied = True
    complete = BucketMigrationItem(
        source_bucket="complete",
        target_bucket="complete-copy",
        status="completed",
        target_created_by_migration=True,
    )
    migration.items.append(complete)
    service._apply_target_write_lock_policy = Mock()
    service._delete_maintenance_bucket = Mock()
    service._commit()
    service.request_maintenance(
        migration.id, operation="cleanup_target", confirmed=True
    )
    service.run_maintenance(migration.id)
    assert complete.status == "completed" and complete.target_created_by_migration
    assert failed.read_only_applied is True
    assert failed.step == "create_bucket"
    assert not failed.target_created_by_migration
    service._delete_maintenance_bucket.assert_called_once()


def test_partial_retry_does_not_reset_successful_items(prepared):
    service, migration, _ = prepared
    service.run_precheck(migration.id, active_checks=True)
    migration.status = "completed_with_errors"
    failed = migration.items[0]
    failed.status = "failed"
    complete = BucketMigrationItem(
        source_bucket="done",
        target_bucket="done-copy",
        status="completed",
        step="completed",
        objects_copied=42,
    )
    migration.items.append(complete)
    service._commit()
    service.retry_failed_items(migration.id)
    assert complete.status == "completed"
    assert complete.objects_copied == 42
    assert failed.status == "pending"


def test_cutover_is_explicit_and_keeps_source(prepared):
    service, migration, _ = prepared
    service.run_precheck(migration.id, active_checks=True)
    migration.status = "awaiting_cutover"
    migration.items[0].status = "awaiting_cutover"
    service._commit()
    with pytest.raises(ValueError, match="Confirm"):
        service.continue_after_presync(migration.id)
    service.continue_after_presync(migration.id, confirmed=True)
    assert migration.items[0].step == "apply_read_only"
    assert migration.items[0].source_deleted is False


def test_maintenance_result_and_actions_are_exposed_without_policy_backups(prepared):
    service, migration, _ = prepared
    migration.items[0].preparation_effects = {"internal": {"policy": "not-public"}}
    detail = bucket_migration_to_detail(
        migration, items=migration.items, recent_events=[]
    ).model_dump_json()
    assert '"recovery_required":true' in detail
    assert '"restore_access"' in detail
    assert "not-public" not in detail


def test_new_source_versioning_blocks_a_previously_valid_plan(prepared):
    service, migration, _ = prepared
    service.run_precheck(migration.id, active_checks=True)
    changed = _bucket_profile_stub("source-bucket")
    changed["versioning"] = {"enabled": True, "status": "Enabled", "suspended": False}
    service._inspector.inspect_bucket_state.return_value = changed
    with pytest.raises(ValueError, match="versioning changed"):
        service.start_migration(migration.id, configuration_revision=1)
    assert migration.status == "draft"


def test_diagnostics_identify_permission_identity_and_remediation(prepared):
    from app.services.bucket_migration.diagnostics import MigrationPermissionCheckError

    service, migration, _ = prepared
    service._precheck_can_list_bucket.side_effect = MigrationPermissionCheckError(
        "Cannot read source object tags.",
        "s3:GetObjectTagging",
        RuntimeError("token=secret-value"),
    )
    service.run_precheck(migration.id)
    check = migration.precheck_report["items"][0]["checks"][0]
    assert check["permission"] == "s3:GetObjectTagging"
    assert check["context_id"] == migration.source_context_id
    assert check["bucket"] == "source-bucket"
    assert "s3:GetObjectTagging" in check["remediation"]
    assert "secret-value" not in json.dumps(check)


def test_operator_revocation_keeps_preparation_as_draft(prepared):
    service, migration, _ = prepared
    service.request_precheck(migration.id)
    service._creator_allowed_context_ids = Mock(return_value=set())
    service.run_precheck(migration.id)
    assert migration.status == "draft"
    assert migration.preparation_status == "blocked"
    assert "revoked" in migration.error_message


def test_concurrent_editor_cannot_overwrite_a_saved_revision(prepared, db_session):
    from sqlalchemy.orm import Session

    service, migration, payload = prepared
    with Session(db_session.get_bind(), autoflush=False) as other_db:
        other = BucketMigrationService(other_db)
        stale_revision = other.get_migration(migration.id).configuration_revision
        other_db.rollback()
        service.update_draft_migration(
            migration.id,
            BucketMigrationUpdateRequest(**payload.model_dump(), configuration_revision=1),
        )
        assert stale_revision == 1
        with pytest.raises(ValueError, match="changed"):
            other.update_draft_migration(
                migration.id,
                BucketMigrationUpdateRequest(
                    **payload.model_dump(),
                    configuration_revision=stale_revision,
                ),
            )
    assert service.get_migration(migration.id).configuration_revision == 2


def test_stop_cannot_interrupt_preparation_or_cleanup(prepared):
    service, migration, _ = prepared
    service.request_precheck(migration.id)
    with pytest.raises(ValueError, match="no active transfer"):
        service.stop_migration(migration.id)
    assert migration.status == "draft" and migration.preparation_status == "checking"


def test_active_destination_probe_exercises_multipart_tags_and_cleanup(prepared, db_session):
    service, migration, _ = prepared
    item = migration.items[0]
    migration.lock_target_writes = False
    service._commit()
    source = service._resolve_context(migration.source_context_id)
    target = service._resolve_context(migration.target_context_id)
    client = Mock()
    client.put_object.return_value = {}
    client.get_object.return_value = {"Body": io.BytesIO(b"test")}
    client.create_multipart_upload.return_value = {"UploadId": "upload"}
    client.upload_part.return_value = {"ETag": "etag"}
    service._context_client = Mock(return_value=client)
    service._precheck_bucket_exists = Mock(side_effect=[False, True, False])

    def create_probe(*_args, **_kwargs):
        assert item.preparation_effects["probe_bucket"]["creation_confirmed"] is False

    service._buckets.create_bucket = Mock(side_effect=create_probe)
    service._buckets.delete_bucket = Mock()
    confirm_probe = service._confirm_probe_bucket_creation

    def confirm_after_sqlite_retry(probe_item, probe):
        with fail_next_sqlite_statement_with_busy_snapshot(db_session, "UPDATE bucket_migration_items") as statements:
            confirm_probe(probe_item, probe)
        assert len(statements) >= 2
        assert item.preparation_effects["probe_bucket"]["creation_confirmed"] is True

    service._confirm_probe_bucket_creation = confirm_after_sqlite_retry
    BucketMigrationService._precheck_destination(
        service, migration, item, source, target, strategy="current_only"
    )
    assert item.preparation_effects is None
    service._buckets.create_bucket.assert_called_once()
    assert client.put_object.call_args.kwargs["Key"] == MIGRATION_PROBE_OBJECT_KEY
    client.put_object_tagging.assert_called_once()
    client.get_object_tagging.assert_called_once()
    client.complete_multipart_upload.assert_called_once()
    client.abort_multipart_upload.assert_called_once()
    service._buckets.delete_bucket.assert_called_once()


def test_destination_probe_types_provider_failure_after_cleanup(prepared):
    service, migration, _ = prepared
    item = migration.items[0]
    source = service._resolve_context(migration.source_context_id)
    target = service._resolve_context(migration.target_context_id)
    service._buckets.create_bucket = Mock()
    service._configuration.set_versioning = Mock(
        side_effect=S3OperationError("destination provider unavailable")
    )
    service._cleanup_destination_probe_bucket = Mock()

    with pytest.raises(
        MigrationPrecheckError,
        match="destination provider unavailable",
    ):
        BucketMigrationService._precheck_destination(
            service,
            migration,
            item,
            source,
            target,
            strategy="version_aware",
        )

    assert service._cleanup_destination_probe_bucket.call_args.kwargs["creation_confirmed"] is True
    assert item.preparation_effects is None


def test_destination_probe_does_not_retype_unexpected_runtime_failure(prepared):
    service, migration, _ = prepared
    item = migration.items[0]
    source = service._resolve_context(migration.source_context_id)
    target = service._resolve_context(migration.target_context_id)
    service._buckets.create_bucket = Mock()
    service._run_destination_probe = Mock(
        side_effect=RuntimeError("unexpected destination regression")
    )
    service._cleanup_destination_probe_bucket = Mock()

    with pytest.raises(RuntimeError, match="unexpected destination regression"):
        BucketMigrationService._precheck_destination(
            service,
            migration,
            item,
            source,
            target,
            strategy="current_only",
        )

    service._cleanup_destination_probe_bucket.assert_called_once()
    assert item.preparation_effects is None


@pytest.mark.parametrize("code", ["BucketAlreadyExists", "BucketAlreadyOwnedByYou"])
def test_destination_probe_never_cleans_a_bucket_rejected_at_creation(prepared, code):
    service, migration, _ = prepared
    item = migration.items[0]
    source = service._resolve_context(migration.source_context_id)
    target = service._resolve_context(migration.target_context_id)

    def reject_creation(*_args, **_kwargs):
        try:
            raise ClientError({"Error": {"Code": code}}, "CreateBucket")
        except ClientError as exc:
            raise S3OperationError(code) from exc

    service._buckets.create_bucket = Mock(side_effect=reject_creation)
    service._buckets.delete_bucket = Mock()
    service._configuration.delete_policy = Mock()
    service._precheck_bucket_exists = Mock(side_effect=lambda *_args: (
        service._buckets.create_bucket.called and not service._buckets.delete_bucket.called
    ))

    with pytest.raises(MigrationPrecheckError, match="is already in use"):
        BucketMigrationService._precheck_destination(
            service, migration, item, source, target, strategy="current_only"
        )

    service._configuration.delete_policy.assert_not_called()
    service._buckets.delete_bucket.assert_not_called()
    assert item.preparation_effects is None


@pytest.mark.parametrize("exists", [True, None])
def test_destination_probe_requires_confirmed_absence_before_creation(prepared, exists):
    service, migration, _ = prepared
    item = migration.items[0]
    source = service._resolve_context(migration.source_context_id)
    target = service._resolve_context(migration.target_context_id)
    service._precheck_bucket_exists = Mock(return_value=exists)
    service._buckets.create_bucket = Mock()
    service._buckets.delete_bucket = Mock()

    with pytest.raises(MigrationPrecheckError, match="name .* is unavailable"):
        BucketMigrationService._precheck_destination(
            service, migration, item, source, target, strategy="current_only"
        )

    service._buckets.create_bucket.assert_not_called()
    service._buckets.delete_bucket.assert_not_called()
    assert item.preparation_effects is None


def test_same_endpoint_probe_uses_in_memory_source_profile(prepared):
    service, migration, _ = prepared
    item = migration.items[0]
    source = service._resolve_context(migration.source_context_id)
    target = service._resolve_context(migration.target_context_id)
    source_client = Mock()
    source_client.list_objects_v2.return_value = {"Contents": []}
    target_client = Mock()
    item.source_snapshot = None

    service._context_client = Mock(return_value=source_client)
    service._probe_same_endpoint_copy(
        migration,
        item,
        source,
        target,
        target_client,
        "probe-bucket",
        source_profile={
            "version_scan": {
                "sample_version": {
                    "key": "versioned-object",
                    "version_id": "version-1",
                }
            }
        },
    )

    target_client.copy_object.assert_called_once_with(
        Bucket="probe-bucket",
        Key="copy-check",
        CopySource={
            "Bucket": item.source_bucket,
            "Key": "versioned-object",
            "VersionId": "version-1",
        },
    )


def test_interrupted_probe_creation_requires_verifying_absence_for_recovery(prepared):
    service, migration, _ = prepared
    item = migration.items[0]
    migration.lock_target_writes = False
    service._commit()
    service._buckets.create_bucket = Mock(side_effect=KeyboardInterrupt())
    source = service._resolve_context(migration.source_context_id)
    target = service._resolve_context(migration.target_context_id)
    with pytest.raises(KeyboardInterrupt):
        BucketMigrationService._precheck_destination(
            service, migration, item, source, target, strategy="current_only"
        )
    effect = item.preparation_effects["probe_bucket"]
    assert effect["bucket"].startswith("bkr-mig-precheck-")
    assert effect["creation_confirmed"] is False
    service._precheck_bucket_exists = Mock(return_value=True)
    service._configuration.delete_policy = Mock()
    service._buckets.delete_bucket = Mock()
    with pytest.raises(MigrationRecoveryError, match="was not confirmed"):
        service._recover_preparation_effects(migration)
    assert item.preparation_effects["probe_bucket"] == effect
    service._buckets.delete_bucket.assert_not_called()
    service._configuration.delete_policy.assert_not_called()

    service._precheck_bucket_exists.return_value = False
    service._recover_preparation_effects(migration)
    assert item.preparation_effects is None


def test_interruption_after_probe_creation_retains_confirmed_recovery_record(prepared):
    service, migration, _ = prepared
    item = migration.items[0]
    migration.lock_target_writes = False
    service._commit()
    source = service._resolve_context(migration.source_context_id)
    target = service._resolve_context(migration.target_context_id)
    service._buckets.create_bucket = Mock()
    service._run_destination_probe = Mock(side_effect=KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        BucketMigrationService._precheck_destination(
            service, migration, item, source, target, strategy="current_only"
        )

    assert item.preparation_effects["probe_bucket"]["creation_confirmed"] is True
    service._precheck_bucket_exists = Mock(side_effect=[True, False])
    service._buckets.delete_bucket = Mock()
    service._recover_preparation_effects(migration)
    service._buckets.delete_bucket.assert_called_once()
    assert item.preparation_effects is None


def test_probe_cleanup_unknown_state_keeps_recovery_record(prepared):
    service, migration, _ = prepared
    item = migration.items[0]
    item.preparation_effects = {
        "probe_bucket": {
            "context_id": migration.target_context_id,
            "bucket": "temporary-bucket",
            "creation_confirmed": True,
        }
    }
    service._precheck_bucket_exists = Mock(side_effect=[True, True])
    service._buckets.delete_bucket = Mock()
    with pytest.raises(MigrationRecoveryError, match="removal could not be verified"):
        service._recover_preparation_effects(migration)
    assert item.preparation_effects is not None


def test_finished_cutover_does_not_wait_for_another_cutover(prepared):
    service, migration, _ = prepared
    migration.status = "running"
    migration.items[0].status = "completed"
    service._commit()
    service._finalize_or_wait_cutover(migration)
    assert migration.status == "completed"


def test_finalize_completed_retries_sqlite_busy(prepared, db_session):
    service, migration, _ = prepared
    migration.status = "running"
    migration.items[0].status = "completed"
    service._commit()

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migrations",
    ) as statements:
        current = service._finalize_or_wait_cutover(migration)

    assert len(statements) >= 2
    assert current.status == "completed"
    db_session.expire_all()
    assert db_session.get(BucketMigration, migration.id).status == "completed"


def test_finalize_awaiting_cutover_retries_sqlite_busy(
    prepared,
    db_session,
):
    service, migration, _ = prepared
    migration.mode = "pre_sync"
    migration.status = "running"
    migration.items[0].status = "awaiting_cutover"
    service._commit()

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migrations",
    ) as statements:
        current = service._finalize_or_wait_cutover(migration)

    assert len(statements) >= 2
    assert current.status == "awaiting_cutover"
    db_session.expire_all()
    assert db_session.get(BucketMigration, migration.id).status == "awaiting_cutover"


def test_finalize_pause_retries_sqlite_busy(prepared, db_session):
    service, migration, _ = prepared
    migration.status = "pause_requested"
    migration.items[0].status = "running"
    service._commit()

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migrations",
    ) as statements:
        current = service._finalize_or_wait_cutover(migration)

    assert len(statements) >= 2
    assert current.status == "paused"
    db_session.expire_all()
    stored = db_session.get(BucketMigration, migration.id)
    assert stored.status == "paused"
    assert stored.items[0].status == "paused"


def test_finalize_running_checkpoint_retries_sqlite_busy(prepared, db_session):
    service, migration, _ = prepared
    migration.status = "running"
    migration.items[0].status = "pending"
    service._commit()

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migrations",
    ) as statements:
        current = service._finalize_or_wait_cutover(migration)

    assert len(statements) >= 2
    assert current.status == "running"
    db_session.expire_all()
    assert db_session.get(BucketMigration, migration.id).status == "running"


def test_finalize_sanitizes_target_lock_release_errors(prepared):
    service, migration, _ = prepared
    item = migration.items[0]
    migration.status = "running"
    item.status = "completed"
    item.target_lock_applied = True
    item.target_policy_backup = {}
    service._commit()
    service._restore_target_write_lock_policy = Mock(
        side_effect=RuntimeError(
            "secret_key=TOPSECRET endpoint=https://private.example.test/admin"
        )
    )

    service._finalize_or_wait_cutover(
        migration,
        target_ctx=service._resolve_context(migration.target_context_id),
    )

    assert migration.status == "completed_with_errors"
    assert migration.error_message is not None
    assert "TOPSECRET" not in migration.error_message
    assert "private.example.test" not in migration.error_message
    assert "secret_key=<redacted> endpoint=<redacted-url>" in migration.error_message


def test_finalize_honors_pause_requested_after_item_stops(prepared):
    service, migration, _ = prepared
    item = migration.items[0]
    migration.status = "pause_requested"
    item.status = "paused"
    service._commit()

    service._finalize_or_wait_cutover(migration)

    assert migration.status == "paused"
    assert item.status == "paused"


def test_run_migration_rechecks_pause_after_last_item(prepared):
    service, migration, _ = prepared
    item = migration.items[0]
    migration.mode = "pre_sync"
    migration.status = "queued"
    service._commit()
    service._assert_migration_creator_access = Mock()
    service._resolve_context = Mock(
        return_value=SimpleNamespace(execution_context=SimpleNamespace())
    )
    service._control_state = Mock(side_effect=["run", "pause"])

    def _finish_item(*_args, **_kwargs):
        item.status = "awaiting_cutover"
        item.step = "awaiting_cutover"
        service._commit()
        return migration

    service._execute_migration_item = Mock(side_effect=_finish_item)
    service._finalize_or_wait_cutover = Mock()

    service.run_migration(migration.id)

    assert migration.status == "paused"
    assert item.status == "awaiting_cutover"
    service._finalize_or_wait_cutover.assert_not_called()


def test_run_migration_stops_before_next_item_when_precopy_enters_cutover(prepared):
    service, migration, _ = prepared
    first_item = migration.items[0]
    second_item = BucketMigrationItem(
        source_bucket="second-source",
        target_bucket="second-target",
        status="pending",
    )
    migration.items.append(second_item)
    migration.mode = "pre_sync"
    migration.status = "queued"
    service._commit()
    service._assert_migration_creator_access = Mock()
    service._resolve_context = Mock(
        return_value=SimpleNamespace(execution_context=SimpleNamespace())
    )
    service._control_state = Mock(return_value="run")

    def _finish_first_item(*_args, **_kwargs):
        first_item.status = "awaiting_cutover"
        first_item.step = "awaiting_cutover"
        migration.status = "awaiting_cutover"
        service._commit()
        return migration

    service._execute_migration_item = Mock(side_effect=_finish_first_item)
    service._finalize_or_wait_cutover = Mock()

    service.run_migration(migration.id)

    assert service._execute_migration_item.call_count == 1
    assert migration.status == "awaiting_cutover"
    assert first_item.status == "awaiting_cutover"
    assert second_item.status == "pending"
    service._finalize_or_wait_cutover.assert_not_called()


def test_partial_precopy_preserves_successful_destination_lock(prepared):
    service, migration, _ = prepared
    migration.status = "running"
    migration.items[0].status = "awaiting_cutover"
    migration.items[0].target_lock_applied = True
    migration.items.append(
        BucketMigrationItem(
            source_bucket="failed-source",
            target_bucket="failed-target",
            status="failed",
        )
    )
    service._commit()
    service._restore_target_write_lock_policy = Mock()
    service._finalize_or_wait_cutover(
        migration, target_ctx=service._resolve_context(migration.target_context_id)
    )
    assert migration.status == "completed_with_errors"
    assert migration.items[0].target_lock_applied is True
    service._restore_target_write_lock_policy.assert_not_called()


def test_verified_source_cleanup_keeps_receipt_before_destructive_call(prepared):
    service, migration, _ = prepared
    item = migration.items[0]
    migration.status = "completed"
    item.status = "completed"
    item.read_only_applied = True
    item.target_created_by_migration = True
    service._commit()
    service._apply_target_write_lock_policy = Mock()
    service._apply_read_only_policy = Mock()
    service._configuration.put_policy = Mock()
    service._restore_checked_policy = Mock()
    service._cleanup_fingerprint = Mock(return_value="verified-sha256")
    service._precheck_bucket_exists = Mock(side_effect=[True, False])

    def delete(context, bucket, check):
        assert (
            item.cleanup_verification["target_sha256"]
            == "verified-sha256"
        )
        policy = service._configuration.put_policy.call_args.args[2]
        delete_rule = policy["Statement"][-1]
        assert "s3:DeleteObject" in delete_rule["Action"]
        assert "aws:UserAgent" in delete_rule["Condition"]["StringNotLike"]

    service._delete_maintenance_bucket = Mock(side_effect=delete)
    service.request_maintenance(
        migration.id, operation="cleanup_source", confirmed=True
    )
    service.run_maintenance(migration.id)
    assert item.source_deleted and item.status == "completed"
    assert (
        migration.status == "completed" and migration.maintenance_status == "completed"
    )
    assert not item.read_only_applied and not item.target_lock_applied
    assert all(
        call.kwargs["strategy"] == "version_aware"
        for call in service._cleanup_fingerprint.call_args_list
    )


def test_cleanup_verification_checkpoint_retries_without_rehashing(
    prepared,
    db_session,
):
    service, migration, _ = prepared
    item = migration.items[0]
    migration.status = item.status = "completed"
    item.target_created_by_migration = True
    item.target_lock_applied = True
    item.read_only_applied = True
    service._commit()
    source = service._resolve_context(migration.source_context_id)
    target = service._resolve_context(migration.target_context_id)
    service._configuration.put_policy = Mock()
    service._apply_read_only_policy = Mock()
    service._cleanup_fingerprint = Mock(return_value="verified-sha256")

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migration_items",
    ) as statements:
        service._verify_source_cleanup_contents(item, source, target, lambda: "run")

    assert len(statements) >= 2
    assert service._cleanup_fingerprint.call_count == 2
    db_session.expire_all()
    stored = db_session.get(BucketMigrationItem, item.id)
    assert stored.cleanup_verification["target_sha256"] == "verified-sha256"


def test_cleanup_finalization_retries_local_checkpoint_without_restoring_twice(
    prepared,
    db_session,
):
    service, migration, _ = prepared
    item = migration.items[0]
    item.read_only_applied = True
    item.source_policy_backup = {"Version": "2012-10-17", "Statement": []}
    item.target_lock_applied = True
    item.target_policy_backup = {"Version": "2012-10-17", "Statement": []}
    service._commit()
    target = service._resolve_context(migration.target_context_id)
    service._restore_checked_policy = Mock()

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migration_items",
        occurrence=2,
    ) as statements:
        service._finalize_verified_source_cleanup(item, target)

    assert len(statements) >= 3
    service._restore_checked_policy.assert_called_once()
    db_session.expire_all()
    stored = db_session.get(BucketMigrationItem, item.id)
    assert stored.source_deleted is True
    assert stored.read_only_applied is False
    assert stored.target_lock_applied is False
    assert stored.target_policy_backup is None


def test_failed_target_cleanup_retries_local_checkpoint_without_redeleting(
    prepared,
    db_session,
):
    service, migration, _ = prepared
    item = migration.items[0]
    item.status = "failed"
    item.execution_strategy = _current_only_execution_strategy()
    item.target_created_by_migration = True
    item.target_lock_applied = True
    service._commit()
    source = service._resolve_context(migration.source_context_id)
    target = service._resolve_context(migration.target_context_id)
    service._delete_maintenance_bucket = Mock()
    service._remove_deleted_bucket_ui_tags = Mock()

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migration_items",
    ) as statements:
        service._cleanup_failed_target(item, source, target, lambda: "run")

    assert len(statements) >= 2
    service._delete_maintenance_bucket.assert_called_once()
    service._remove_deleted_bucket_ui_tags.assert_called_once()
    db_session.expire_all()
    stored = db_session.get(BucketMigrationItem, item.id)
    assert stored.target_created_by_migration is False
    assert stored.target_lock_applied is False
    assert stored.target_policy_backup is None
    assert stored.cleanup_error is None


def test_maintenance_start_retries_sqlite_busy(prepared, db_session):
    service, migration, _ = prepared
    item = migration.items[0]
    migration.status = item.status = "completed"
    item.read_only_applied = True
    service._commit()
    service.request_maintenance(
        migration.id,
        operation="restore_access",
        confirmed=True,
    )
    service._restore_migration_access = Mock(return_value=[])
    service._resolve_context = Mock(return_value=SimpleNamespace())

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migrations",
    ) as statements:
        service.run_maintenance(migration.id)

    assert len(statements) >= 3
    service._restore_migration_access.assert_called_once()
    db_session.expire_all()
    stored = db_session.get(BucketMigration, migration.id)
    assert stored.maintenance_status == "completed"


def test_partial_source_cleanup_blocks_when_protection_was_changed(prepared):
    service, migration, _ = prepared
    item = migration.items[0]
    migration.status = item.status = "completed"
    item.read_only_applied = item.target_created_by_migration = True
    item.cleanup_verification = {"target_sha256": "verified"}
    service._apply_target_write_lock_policy = Mock()
    service._cleanup_fingerprint = Mock(return_value="verified")
    service._precheck_bucket_exists = Mock(return_value=True)
    service._configuration.get_policy = Mock(return_value=None)
    service._delete_maintenance_bucket = Mock()
    service._commit()
    service.request_maintenance(
        migration.id, operation="cleanup_source", confirmed=True
    )
    service.run_maintenance(migration.id)
    assert migration.maintenance_status == "failed"
    assert "protection changed" in item.cleanup_error
    service._delete_maintenance_bucket.assert_not_called()


def test_stale_worker_cannot_fail_another_workers_job(prepared):
    service, migration, _ = prepared
    migration.worker_lease_owner = "current-owner"
    service._commit()
    service.fail_migration_fatal(
        migration.id, error=RuntimeError("stale"), worker_id="former-owner"
    )
    assert migration.status == "draft"
    assert migration.worker_lease_owner == "current-owner"


def test_expired_recovery_worker_cannot_clear_replacement_lease(prepared):
    service, migration, _ = prepared
    item = migration.items[0]
    migration.status = item.status = "completed"
    item.read_only_applied = True
    service._commit()
    service.request_maintenance(
        migration.id, operation="restore_access", confirmed=True
    )
    service.claim_next_runnable_migration_id(worker_id="former-owner", lease_seconds=60)

    def lose_lease(*args, **kwargs):
        migration.worker_lease_owner = "replacement-owner"
        service._commit()
        return ["lease lost"]

    service._release_source_read_only_policies = Mock(side_effect=lose_lease)
    with pytest.raises(RuntimeError, match="lease"):
        service.run_maintenance(migration.id, worker_id="former-owner")
    service.db.rollback()
    service.db.refresh(migration)
    assert migration.worker_lease_owner == "replacement-owner"
    assert migration.maintenance_status == "running"


def test_precheck_api_returns_202_and_result_survives_reopen(
    prepared, client, monkeypatch
):
    from app.main import app
    from app.routers import dependencies
    from tests.test_manager_migrations_permissions import _override_migration_scope

    service, migration, _ = prepared
    _override_migration_scope(
        user_id=migration.created_by_user_id,
        allowed_context_ids={migration.source_context_id, migration.target_context_id},
    )
    monkeypatch.setattr(
        "app.routers.manager.migrations_definition.wake_bucket_migration_worker", lambda: None
    )
    try:
        response = client.post(
            f"/api/manager/migrations/{migration.id}/precheck",
            json={"active_checks": False},
        )
        assert response.status_code == 202
        assert response.json()["status"] == "draft"
        assert response.json()["preparation_completed_items"] == 0
        assert (
            client.get(f"/api/manager/migrations/{migration.id}").json()[
                "preparation_status"
            ]
            == "checking"
        )
        service.run_precheck(migration.id)
        persisted_report = service.get_migration(migration.id).precheck_report or {}
        reopened = client.get(f"/api/manager/migrations/{migration.id}").json()
        assert reopened["status"] == "draft"
        assert reopened["preparation_status"] == "unverified"
        assert reopened["preparation_completed_items"] == len(reopened["precheck_report"]["items"]) == 1
        listed = client.get("/api/manager/migrations").json()["items"]
        assert [row["preparation_completed_items"] for row in listed if row["id"] == migration.id] == [1]
        assert reopened["configuration_revision"] == 1
        assert {"status", "configuration_revision", "active_checks"}.isdisjoint(persisted_report)
        assert "source_profile" in persisted_report["items"][0]
        assert set(reopened["precheck_report"]) == {
            "errors",
            "warnings",
            "checks",
            "items",
        }
        assert set(reopened["precheck_report"]["items"][0]) == {
            "item_id",
            "source_bucket",
            "strategy",
            "state",
            "blocking",
            "warnings",
            "settings_copied",
            "settings_omitted",
            "source_object_count",
            "checks",
        }
        assert "source_profile" not in reopened["precheck_report"]["items"][0]
        assert reopened["precheck_report"]["errors"] == 0
        assert reopened["precheck_report"]["items"][0]["blocking"] is True
        assert not reopened["available_actions"]["start"]["enabled"]
        queued_again = client.post(f"/api/manager/migrations/{migration.id}/precheck", json={})
        assert queued_again.status_code == 202
        assert queued_again.json()["preparation_completed_items"] == 0
        assert queued_again.json()["precheck_report"] is None
    finally:
        app.dependency_overrides.pop(
            dependencies.get_current_bucket_migration_scope, None
        )

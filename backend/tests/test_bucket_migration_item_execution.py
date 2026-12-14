# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.services.bucket_migration import planning as migration_planning
from app.services.bucket_migration.diagnostics import MigrationExecutionStrategyError
from app.services.bucket_migration_service import BucketMigrationService
from app.services.s3_execution_context import S3ExecutionContext


def _migration(**overrides):
    values = {
        "id": 101,
        "parallelism_max": 3,
        "strong_integrity_check": False,
        "updated_at": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _item(*, step: str):
    return SimpleNamespace(
        id=201,
        execution_strategy="current_only",
        source_bucket="bucket-a",
        target_bucket="bucket-b",
        status="running",
        step=step,
        target_created_by_migration=False,
        target_lock_applied=False,
        read_only_applied=False,
        pre_sync_done=False,
        error_message=None,
        finished_at=None,
        updated_at=None,
    )


def _install_in_memory_checkpoint(service, migration, item) -> None:
    def persist_item_checkpoint(_migration_id, _item_id, mutate):
        mutate(migration, item)
        return migration, item

    service._persist_item_checkpoint = persist_item_checkpoint  # type: ignore[method-assign]


def _diff(*, different_count: int = 0, only_source_count: int = 0):
    return SimpleNamespace(
        source_count=1,
        target_count=1,
        matched_count=1,
        different_count=different_count,
        only_source_count=only_source_count,
        only_target_count=0,
        sample={
            "only_source_sample": [],
            "only_target_sample": [],
            "different_sample": [],
        },
    )


def test_run_item_dispatches_step_handlers_in_order(db_session):
    service = BucketMigrationService(db_session)
    migration = _migration()
    item = _item(step="copy_bucket_settings")
    source_ctx = SimpleNamespace(execution_context=S3ExecutionContext(context_id="test", context_kind="connection", name="test", access_key=None, secret_key=None))
    target_ctx = SimpleNamespace(execution_context=S3ExecutionContext(context_id="test", context_kind="connection", name="test", access_key=None, secret_key=None))
    calls: list[object] = []
    _install_in_memory_checkpoint(service, migration, item)

    service._copy_bucket_settings = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: calls.append("copy_settings")
    )
    service._next_step_after_target_setup = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: "apply_read_only"
    )
    service._apply_read_only_policy = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: calls.append("apply_read_only")
    )

    def sync_bucket(*_args, **kwargs):
        calls.append(("sync", kwargs["allow_delete"]))
        return 2, 1, _diff()

    def verify_step(*_args, **kwargs):
        calls.append(("verify", kwargs["strategy"]))
        item.status = "completed"
        item.step = "completed"
        item.finished_at = datetime.now(timezone.utc)
        return False

    service._sync_bucket = sync_bucket  # type: ignore[method-assign]
    service._run_verify_step = verify_step  # type: ignore[method-assign]
    service._add_event = lambda *_args, **_kwargs: None  # type: ignore[method-assign]

    service._run_item(
        migration,
        item,
        source_ctx,
        target_ctx,
        control_check=lambda: "run",
    )

    assert calls == [
        "copy_settings",
        "apply_read_only",
        ("sync", True),
        ("verify", "current_only"),
    ]
    assert item.status == "completed"
    assert item.step == "completed"
    assert item.read_only_applied is True
    assert item.matched_count == 1


def test_resume_copies_destination_settings_before_applying_target_lock(db_session):
    service = BucketMigrationService(db_session)
    migration = _migration(mode="pre_sync", lock_target_writes=True)
    item = _item(step="copy_bucket_settings")
    item.target_created_by_migration = True
    _install_in_memory_checkpoint(service, migration, item)
    calls = []
    service._copy_bucket_settings = lambda *_args, **_kwargs: calls.append("copy_settings")
    service._apply_target_write_lock_policy = lambda *_args: calls.append("apply_target_lock")
    service._add_event = lambda *_args, **_kwargs: None
    states = iter(["run", "run", "pause"])

    service._run_item(
        migration, item,
        SimpleNamespace(execution_context=S3ExecutionContext(context_id="test", context_kind="connection", name="test", access_key=None, secret_key=None)),
        SimpleNamespace(execution_context=S3ExecutionContext(context_id="test", context_kind="connection", name="test", access_key=None, secret_key=None)),
        control_check=lambda: next(states),
    )

    assert calls == ["copy_settings", "apply_target_lock"]
    assert item.target_lock_applied is True
    assert item.step == "pre_sync"


def test_run_item_turns_interrupted_sync_into_paused_state(db_session):
    service = BucketMigrationService(db_session)
    migration = _migration(id=102, parallelism_max=2)
    item = _item(step="sync")
    control_states = iter(["run", "pause"])
    _install_in_memory_checkpoint(service, migration, item)
    service._sync_bucket = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: (-1, -1, SimpleNamespace())
    )

    service._run_item(
        migration,
        item,
        SimpleNamespace(execution_context=S3ExecutionContext(context_id="test", context_kind="connection", name="test", access_key=None, secret_key=None)),
        SimpleNamespace(execution_context=S3ExecutionContext(context_id="test", context_kind="connection", name="test", access_key=None, secret_key=None)),
        control_check=lambda: next(control_states),
    )

    assert item.status == "paused"
    assert item.step == "sync"
    assert item.finished_at is None
    assert item.updated_at is not None


def test_run_item_rejects_unknown_step(db_session):
    service = BucketMigrationService(db_session)
    migration = _migration(id=103, parallelism_max=1)
    item = _item(step="unknown")
    _install_in_memory_checkpoint(service, migration, item)

    with pytest.raises(RuntimeError, match="^Unsupported item step: unknown$"):
        service._run_item(
            migration,
            item,
            SimpleNamespace(execution_context=S3ExecutionContext(context_id="test", context_kind="connection", name="test", access_key=None, secret_key=None)),
            SimpleNamespace(execution_context=S3ExecutionContext(context_id="test", context_kind="connection", name="test", access_key=None, secret_key=None)),
            control_check=lambda: "run",
        )


@pytest.mark.parametrize(
    "strategy",
    [None, "", 42],
)
def test_execution_strategy_requires_explicit_string_value(db_session, strategy):
    service = BucketMigrationService(db_session)
    item = _item(step="sync")
    item.execution_strategy = strategy

    with pytest.raises(
        MigrationExecutionStrategyError,
        match="^Migration item is missing a valid execution strategy",
    ):
        service._assert_item_execution_strategy_supported(item)


def test_execution_strategy_rejects_retired_skip_existing(db_session):
    service = BucketMigrationService(db_session)
    item = _item(step="sync")
    item.execution_strategy = "skip_existing"

    with pytest.raises(
        MigrationExecutionStrategyError,
        match="^Execution strategy 'skip_existing' is not implemented",
    ):
        service._assert_item_execution_strategy_supported(item)


def test_start_plan_maps_execution_strategy_errors_to_stale_precheck(db_session, monkeypatch):
    service = BucketMigrationService(db_session)
    migration = SimpleNamespace(
        status="draft",
        items=[SimpleNamespace(source_bucket="bucket-a", target_bucket="bucket-b")],
    )
    monkeypatch.setattr(migration_planning, "preparation_is_current", lambda _migration: True)
    monkeypatch.setattr(
        service,
        "_assert_item_execution_strategy_supported",
        lambda _item: (_ for _ in ()).throw(MigrationExecutionStrategyError("retired strategy")),
    )

    with pytest.raises(ValueError, match="Precheck must be re-run before start"):
        service._validate_start_execution_plan(migration)


def test_start_plan_does_not_mask_unexpected_strategy_runtime_errors(db_session, monkeypatch):
    service = BucketMigrationService(db_session)
    migration = SimpleNamespace(
        status="draft",
        items=[SimpleNamespace(source_bucket="bucket-a", target_bucket="bucket-b")],
    )
    monkeypatch.setattr(migration_planning, "preparation_is_current", lambda _migration: True)
    monkeypatch.setattr(
        service,
        "_assert_item_execution_strategy_supported",
        lambda _item: (_ for _ in ()).throw(RuntimeError("unexpected strategy regression")),
    )

    with pytest.raises(RuntimeError, match="unexpected strategy regression"):
        service._validate_start_execution_plan(migration)


def test_verify_step_fails_non_clean_diff(db_session):
    service = BucketMigrationService(db_session)
    migration = _migration()
    item = _item(step="verify")
    events: list[dict[str, object]] = []
    _install_in_memory_checkpoint(service, migration, item)
    service._compare_buckets_streamed = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: _diff(different_count=1, only_source_count=2)
    )
    service._add_event = (  # type: ignore[method-assign]
        lambda *_args, **kwargs: events.append(kwargs)
    )

    should_continue = service._run_verify_step(
        migration,
        item,
        SimpleNamespace(execution_context=S3ExecutionContext(context_id="test", context_kind="connection", name="test", access_key=None, secret_key=None)),
        SimpleNamespace(execution_context=S3ExecutionContext(context_id="test", context_kind="connection", name="test", access_key=None, secret_key=None)),
        strategy="current_only",
        control_check=lambda: "run",
    )

    assert should_continue is False
    assert item.status == "failed"
    assert item.step == "verify"
    assert item.error_message == "Final diff is not clean"
    assert item.finished_at is not None
    assert events == [
        {
            "item": item,
            "level": "error",
            "message": "Final diff detected differences.",
            "metadata": {
                "different_count": 1,
                "only_source_count": 2,
                "only_target_count": 0,
            },
        }
    ]


def test_verify_step_completes_clean_item_without_source_deletion(db_session):
    service = BucketMigrationService(db_session)
    migration = _migration()
    item = _item(step="verify")
    target_execution_context = object()
    finalized: list[tuple[object, str]] = []
    events: list[str] = []
    _install_in_memory_checkpoint(service, migration, item)
    service._compare_buckets_streamed = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: _diff()
    )
    service._finalize_target_versioning_state = (  # type: ignore[method-assign]
        lambda account, bucket, *_args: finalized.append((account, bucket))
    )
    service._add_event = (  # type: ignore[method-assign]
        lambda *_args, **kwargs: events.append(kwargs["message"])
    )

    should_continue = service._run_verify_step(
        migration,
        item,
        SimpleNamespace(execution_context=S3ExecutionContext(context_id="test", context_kind="connection", name="test", access_key=None, secret_key=None)),
        SimpleNamespace(execution_context=target_execution_context),
        strategy="current_only",
        control_check=lambda: "run",
    )

    assert should_continue is False
    assert item.status == "completed"
    assert item.step == "completed"
    assert item.finished_at is not None
    assert finalized == [(target_execution_context, "bucket-b")]
    assert events == ["Item completed with clean diff."]

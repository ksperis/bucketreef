# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from fastapi import HTTPException
from sqlalchemy.orm import Session, sessionmaker

from app.db import BucketMigration, BucketMigrationEvent, BucketMigrationItem
from app.services.access_context_contracts import BucketMigrationAccessScope
from app.routers.manager import migrations_read as migrations_router


def _seed_migration(session_factory: sessionmaker, *, status: str) -> int:
    with session_factory() as db:
        migration = BucketMigration(
            source_context_id="source-ctx",
            target_context_id="target-ctx",
            mode="one_shot",
            copy_bucket_settings=False,
            lock_target_writes=True,
            use_same_endpoint_copy=False,
            auto_grant_source_read_for_copy=False,
            status=status,
            parallelism_max=4,
        )
        db.add(migration)
        db.flush()

        if status in {"completed", "completed_with_errors", "failed", "canceled"}:
            item_status = "completed"
        else:
            item_status = "running"
        item_step = "completed" if item_status == "completed" else "sync"
        item = BucketMigrationItem(
            migration_id=migration.id,
            source_bucket="bucket-a",
            target_bucket="bucket-a-copy",
            status=item_status,
            step=item_step,
        )
        db.add(item)
        db.flush()

        event = BucketMigrationEvent(
            migration_id=migration.id,
            item_id=item.id,
            level="info",
            message="Migration seed event.",
        )
        db.add(event)
        db.commit()
        return int(migration.id)


def _request_with_disconnect_after(calls_before_disconnect: int):
    state = {"calls": 0}

    async def is_disconnected() -> bool:
        state["calls"] += 1
        return state["calls"] > calls_before_disconnect

    return SimpleNamespace(is_disconnected=is_disconnected)


async def _read_stream_body(response) -> str:
    chunks: list[str] = []
    async for chunk in response.body_iterator:
        chunks.append(chunk.decode() if isinstance(chunk, bytes) else chunk)
    return "".join(chunks)


def _scope(*context_ids: str) -> BucketMigrationAccessScope:
    return BucketMigrationAccessScope(
        user=SimpleNamespace(id=1),
        allowed_context_ids=set(context_ids),
    )


def test_manager_migration_stream_emits_snapshot_and_done_for_final_state(
    db_session,
    monkeypatch: pytest.MonkeyPatch,
):
    test_session_factory = sessionmaker(autocommit=False, autoflush=False, bind=db_session.get_bind())
    monkeypatch.setattr(migrations_router, "SessionLocal", test_session_factory)
    migration_id = _seed_migration(test_session_factory, status="completed")

    async def _run() -> str:
        request = _request_with_disconnect_after(calls_before_disconnect=100)
        response = await migrations_router.stream_migration(
            migration_id=migration_id,
            request=request,
            events_limit=200,
            scope=_scope("source-ctx", "target-ctx"),
        )
        return await _read_stream_body(response)

    body = asyncio.run(_run())
    assert "event: snapshot" in body
    assert "event: done" in body
    assert f'"migration_id":{migration_id}' in body
    assert '"reason":"final_state"' in body


def test_manager_migration_stream_closes_read_transaction_before_yield(
    db_session, monkeypatch: pytest.MonkeyPatch,
):
    sessions = []

    class TrackedSession(Session):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            sessions.append(self)

    test_session_factory = sessionmaker(bind=db_session.get_bind(), class_=TrackedSession)
    migration_id = _seed_migration(test_session_factory, status="completed")
    monkeypatch.setattr(migrations_router, "SessionLocal", test_session_factory)

    async def _run():
        response = await migrations_router.stream_migration(
            migration_id=migration_id,
            request=_request_with_disconnect_after(100),
            events_limit=200,
            scope=_scope("source-ctx", "target-ctx"),
        )
        try:
            snapshot = await anext(response.body_iterator)
            assert "event: snapshot" in snapshot
            assert len(sessions) >= 3
            assert all(not session.in_transaction() for session in sessions)
            done = await anext(response.body_iterator)
            assert "event: done" in done
            assert all(not session.in_transaction() for session in sessions)
        finally:
            await response.body_iterator.aclose()

    asyncio.run(_run())


def test_manager_migration_stream_returns_404_for_unknown_migration(
    db_session,
    monkeypatch: pytest.MonkeyPatch,
):
    test_session_factory = sessionmaker(autocommit=False, autoflush=False, bind=db_session.get_bind())
    monkeypatch.setattr(migrations_router, "SessionLocal", test_session_factory)

    async def _run() -> None:
        request = _request_with_disconnect_after(calls_before_disconnect=1)
        with pytest.raises(HTTPException) as exc:
            await migrations_router.stream_migration(
                migration_id=99999,
                request=request,
                events_limit=200,
                scope=_scope("source-ctx", "target-ctx"),
            )
        assert exc.value.status_code == 404

    asyncio.run(_run())


def test_manager_migration_stream_stops_when_client_disconnects(
    db_session,
    monkeypatch: pytest.MonkeyPatch,
):
    test_session_factory = sessionmaker(autocommit=False, autoflush=False, bind=db_session.get_bind())
    monkeypatch.setattr(migrations_router, "SessionLocal", test_session_factory)
    monkeypatch.setattr(migrations_router, "_MIGRATION_STREAM_POLL_INTERVAL_SECONDS", 0.01)
    migration_id = _seed_migration(test_session_factory, status="running")

    async def _run() -> str:
        request = _request_with_disconnect_after(calls_before_disconnect=1)
        response = await migrations_router.stream_migration(
            migration_id=migration_id,
            request=request,
            events_limit=200,
            scope=_scope("source-ctx", "target-ctx"),
        )
        return await asyncio.wait_for(_read_stream_body(response), timeout=1.0)

    body = asyncio.run(_run())
    assert "event: snapshot" in body
    assert "event: done" not in body


@pytest.mark.parametrize(
    "failure",
    [
        RuntimeError("secret stream failure token=leaked"),
        ValueError("secret stream validation token=leaked"),
    ],
)
def test_manager_migration_stream_hides_unexpected_error_details(
    db_session,
    monkeypatch: pytest.MonkeyPatch,
    failure: Exception,
):
    test_session_factory = sessionmaker(autocommit=False, autoflush=False, bind=db_session.get_bind())
    monkeypatch.setattr(migrations_router, "SessionLocal", test_session_factory)
    migration_id = _seed_migration(test_session_factory, status="running")

    def fail_snapshot(*_args, **_kwargs):
        raise failure

    monkeypatch.setattr(migrations_router, "load_migration_stream_snapshot", fail_snapshot)

    async def _run() -> str:
        request = _request_with_disconnect_after(calls_before_disconnect=100)
        response = await migrations_router.stream_migration(
            migration_id=migration_id,
            request=request,
            events_limit=200,
            scope=_scope("source-ctx", "target-ctx"),
        )
        return await _read_stream_body(response)

    body = asyncio.run(_run())
    assert "event: error" in body
    assert "Bucket migration stream failed" in body
    assert "token=leaked" not in body


def test_manager_migration_stream_emits_multiple_snapshots_when_item_timestamp_changes(
    db_session,
    monkeypatch: pytest.MonkeyPatch,
):
    test_session_factory = sessionmaker(autocommit=False, autoflush=False, bind=db_session.get_bind())
    monkeypatch.setattr(migrations_router, "SessionLocal", test_session_factory)
    monkeypatch.setattr(migrations_router, "_MIGRATION_STREAM_POLL_INTERVAL_SECONDS", 0.01)
    migration_id = _seed_migration(test_session_factory, status="running")

    async def _touch_item_timestamp() -> None:
        await asyncio.sleep(0.06)
        with test_session_factory() as db:
            migration = db.scalar(sa.select(BucketMigration).where(BucketMigration.id == migration_id))
            item = db.scalar(
                sa.select(BucketMigrationItem).where(BucketMigrationItem.migration_id == migration_id)
            )
            assert migration is not None
            assert item is not None
            migration.updated_at = migration.updated_at + timedelta(seconds=2)
            item.updated_at = item.updated_at + timedelta(seconds=2)
            db.commit()

    async def _run() -> str:
        request = _request_with_disconnect_after(calls_before_disconnect=7)
        response = await migrations_router.stream_migration(
            migration_id=migration_id,
            request=request,
            events_limit=200,
            scope=_scope("source-ctx", "target-ctx"),
        )
        updater = asyncio.create_task(_touch_item_timestamp())
        body = await asyncio.wait_for(_read_stream_body(response), timeout=1.0)
        await updater
        return body

    body = asyncio.run(_run())
    assert body.count("event: snapshot") >= 2


def test_manager_migration_get_detail_respects_events_limit(
    db_session,
    monkeypatch: pytest.MonkeyPatch,
):
    test_session_factory = sessionmaker(autocommit=False, autoflush=False, bind=db_session.get_bind())
    monkeypatch.setattr(migrations_router, "SessionLocal", test_session_factory)
    migration_id = _seed_migration(test_session_factory, status="running")
    with test_session_factory() as db:
        for index in range(5):
            db.add(
                BucketMigrationEvent(
                    migration_id=migration_id,
                    level="info",
                    message=f"event-{index}",
                )
            )
        db.commit()

    with test_session_factory() as db:
        detail = migrations_router.get_migration(
            migration_id=migration_id,
            events_limit=2,
            db=db,
            scope=_scope("source-ctx", "target-ctx"),
        )

    assert len(detail.recent_events) == 2


def test_manager_migration_detail_loads_authorized_rows_once(db_session):
    test_session_factory = sessionmaker(bind=db_session.get_bind())
    migration_id = _seed_migration(test_session_factory, status="completed")
    statements = []
    bind = db_session.get_bind()

    def record_select(_conn, _cursor, statement, _params, _context, _executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    sa.event.listen(bind, "before_cursor_execute", record_select)
    try:
        with test_session_factory() as db:
            detail = migrations_router.get_migration(
                migration_id=migration_id,
                events_limit=200,
                db=db,
                scope=_scope("source-ctx", "target-ctx"),
            )
    finally:
        sa.event.remove(bind, "before_cursor_execute", record_select)

    assert len(statements) == 3
    assert detail.completed_items == 1
    assert detail.items[0].status == "completed"
    assert detail.available_actions["delete"].enabled


@pytest.mark.parametrize("contexts", [("source-ctx",), ("target-ctx",), ()])
def test_manager_migration_detail_requires_both_contexts(db_session, contexts):
    test_session_factory = sessionmaker(bind=db_session.get_bind())
    migration_id = _seed_migration(test_session_factory, status="completed")
    with test_session_factory() as db, pytest.raises(HTTPException) as exc:
        migrations_router.get_migration(
            migration_id=migration_id, events_limit=200, db=db, scope=_scope(*contexts)
        )
    assert exc.value.status_code == 404

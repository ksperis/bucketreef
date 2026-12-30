# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Historical bucket migrations archive as readable, non-replayable history."""

from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.orm import Session

from app.db import BucketMigration, BucketMigrationEvent, BucketMigrationItem


_PRE_ARCHIVE_REVISION = "0308_webhook_attempt_reservation"

_MIGRATION_INSERT = (
    "INSERT INTO bucket_migrations (id, source_context_id, target_context_id, status, "
    "workflow_version, maintenance_status, created_at, updated_at) "
    "VALUES ({migration_id}, 'os-source-{migration_id}', 'os-target-{migration_id}', "
    "'{status}', {version}, '{maintenance}', '2026-01-01 00:00:00', '2026-01-01 00:00:00')"
)
_ITEM_INSERT = (
    "INSERT INTO bucket_migration_items (id, migration_id, source_bucket, target_bucket, "
    "status, read_only_applied, target_lock_applied, preparation_effects, created_at, updated_at) "
    "VALUES ({item_id}, {migration_id}, 'source-{item_id}', 'target-{item_id}', '{status}', "
    "{read_only}, {lock}, {effects}, '2026-01-01 00:00:00', '2026-01-01 00:00:00')"
)
_EVENT_INSERT = (
    "INSERT INTO bucket_migration_events (id, migration_id, item_id, level, message, created_at) "
    "VALUES (1, {migration_id}, NULL, 'info', 'historical compensation journal', "
    "'2026-01-01 00:00:00')"
)


def _alembic_config(database_url: str) -> Config:
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    config.attributes["configure_logger"] = False
    config.attributes["database_url_override"] = database_url
    return config


def _seed(engine, statements) -> None:
    with engine.begin() as connection:
        for statement in statements:
            connection.execute(sa.text(statement))


def _seed_classified_dataset(engine) -> None:
    """v1 successes, v1 failure, protected v1 source, and untouched v2 rows."""
    _seed(engine, [
        # v1 completed with its historical journal (succès v1).
        _MIGRATION_INSERT.format(migration_id=1, status="completed", version=1, maintenance="idle"),
        _ITEM_INSERT.format(
            item_id=1, migration_id=1, status="completed",
            read_only=0, lock=0, effects="NULL",
        ),
        _EVENT_INSERT.format(migration_id=1),
        # v1 failed (échec v1).
        _MIGRATION_INSERT.format(migration_id=2, status="failed", version=1, maintenance="idle"),
        _ITEM_INSERT.format(
            item_id=2, migration_id=2, status="failed",
            read_only=0, lock=0, effects="NULL",
        ),
        # v1 completed with a protected read-only source (source protégée).
        _MIGRATION_INSERT.format(migration_id=3, status="completed", version=1, maintenance="idle"),
        _ITEM_INSERT.format(
            item_id=3, migration_id=3, status="completed",
            read_only=1, lock=0, effects="NULL",
        ),
        # Current-engine rows stay untouched (brouillon et workflow v2 en cours).
        _MIGRATION_INSERT.format(migration_id=4, status="draft", version=2, maintenance="idle"),
        _ITEM_INSERT.format(
            item_id=4, migration_id=4, status="pending",
            read_only=0, lock=0, effects="NULL",
        ),
        _MIGRATION_INSERT.format(migration_id=5, status="running", version=2, maintenance="idle"),
        _ITEM_INSERT.format(
            item_id=5, migration_id=5, status="running",
            read_only=0, lock=0, effects="NULL",
        ),
        _MIGRATION_INSERT.format(migration_id=6, status="completed", version=2, maintenance="idle"),
    ])


def test_head_archives_classified_v1_rows_and_preserves_history(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'archive.sqlite'}"
    config = _alembic_config(database_url)
    command.upgrade(config, _PRE_ARCHIVE_REVISION)
    engine = sa.create_engine(database_url)
    _seed_classified_dataset(engine)

    command.upgrade(config, "head")

    columns = {column["name"] for column in sa.inspect(engine).get_columns("bucket_migrations")}
    assert "workflow_version" not in columns
    assert "archived" in columns

    with Session(engine) as db:
        archived = {
            migration.id
            for migration in db.scalars(sa.select(BucketMigration)).all()
            if migration.archived
        }
        assert archived == {1, 2, 3}
        # History stays readable: statuses, items, flags, and journals survive.
        completed = db.get(BucketMigration, 1)
        assert completed.status == "completed"
        assert db.scalar(
            sa.select(BucketMigrationEvent)
            .where(BucketMigrationEvent.migration_id == 1)
        ).message == "historical compensation journal"
        failed = db.get(BucketMigration, 2)
        assert failed.status == "failed"
        assert [item.status for item in failed.items] == ["failed"]
        # Protections stay recoverable: the read-only flag and its item survive.
        protected = db.get(BucketMigration, 3)
        assert [item.read_only_applied for item in protected.items] == [True]
        # No automatic relaunch: nothing was queued or leased by the upgrade.
        assert all(
            migration.status in {"completed", "failed", "draft", "running"}
            and migration.worker_lease_owner is None
            for migration in db.scalars(sa.select(BucketMigration)).all()
        )
        # Current-engine rows keep their exact state.
        assert db.get(BucketMigration, 4).status == "draft"
        assert db.get(BucketMigration, 5).status == "running"
        assert db.get(BucketMigration, 6).status == "completed"
    engine.dispose()


@pytest.mark.parametrize(
    ("statements", "expected"),
    [
        (
            [
                _MIGRATION_INSERT.format(migration_id=1, status="running", version=1, maintenance="idle"),
            ],
            "migration 1 is historical but not final (status running)",
        ),
        (
            [
                _MIGRATION_INSERT.format(migration_id=1, status="completed", version=1, maintenance="idle"),
                _ITEM_INSERT.format(
                    item_id=1, migration_id=1, status="completed",
                    read_only=0, lock=1, effects="NULL",
                ),
            ],
            "migration 1 item 1 still locks its target",
        ),
        (
            [
                _MIGRATION_INSERT.format(migration_id=1, status="failed", version=1, maintenance="idle"),
                _ITEM_INSERT.format(
                    item_id=1, migration_id=1, status="failed",
                    read_only=1, lock=0, effects="NULL",
                ),
            ],
            "keeps its source read-only outside a completed migration",
        ),
        (
            [
                _MIGRATION_INSERT.format(migration_id=1, status="completed", version=1, maintenance="idle"),
                _ITEM_INSERT.format(
                    item_id=1, migration_id=1, status="completed",
                    read_only=0, lock=0, effects="'{}'".format('{"granted": true}'),
                ),
            ],
            "still carries preparation effects",
        ),
        (
            [
                _MIGRATION_INSERT.format(migration_id=1, status="completed", version=1, maintenance="queued"),
            ],
            "unfinished maintenance (queued)",
        ),
    ],
)
def test_head_blocks_unclassifiable_v1_states(tmp_path, statements, expected):
    database_url = f"sqlite:///{tmp_path / 'blocked.sqlite'}"
    config = _alembic_config(database_url)
    command.upgrade(config, _PRE_ARCHIVE_REVISION)
    engine = sa.create_engine(database_url)
    _seed(engine, statements)

    with pytest.raises(RuntimeError) as excinfo:
        command.upgrade(config, "head")

    message = str(excinfo.value)
    assert "Historical bucket migrations must be resolved before archiving" in message
    assert expected in message
    # Nothing was archived and the version stayed behind the blocked upgrade.
    with engine.connect() as connection:
        assert connection.scalar(sa.text("SELECT version_num FROM alembic_version")) == _PRE_ARCHIVE_REVISION
        blocked_columns = {
            column["name"]
            for column in sa.inspect(connection).get_columns("bucket_migrations")
        }
        assert "archived" not in blocked_columns
    engine.dispose()


def test_downgrade_restores_the_workflow_version(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'downgrade.sqlite'}"
    config = _alembic_config(database_url)
    command.upgrade(config, _PRE_ARCHIVE_REVISION)
    engine = sa.create_engine(database_url)
    _seed_classified_dataset(engine)
    command.upgrade(config, "head")
    command.downgrade(config, _PRE_ARCHIVE_REVISION)

    columns = {column["name"] for column in sa.inspect(engine).get_columns("bucket_migrations")}
    assert "archived" not in columns
    assert "workflow_version" in columns
    with engine.connect() as connection:
        versions = dict(connection.execute(
            sa.text("SELECT id, workflow_version FROM bucket_migrations ORDER BY id")
        ).all())
        assert versions == {1: 1, 2: 1, 3: 1, 4: 2, 5: 2, 6: 2}
    engine.dispose()
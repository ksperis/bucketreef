# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

from importlib import util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def _load_migration():
    path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0306_canonical_user_emails.py"
    )
    spec = util.spec_from_file_location("migration_0306_canonical_user_emails", path)
    assert spec and spec.loader
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _create_schema(engine) -> None:
    metadata = sa.MetaData()
    sa.Table(
        "users",
        metadata,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("email", sa.String(), nullable=False, unique=True),
    )
    metadata.create_all(engine)


def _seed(engine, rows) -> None:
    with engine.begin() as connection:
        connection.execute(
            sa.text("INSERT INTO users (id, email) VALUES (:id, :email)"),
            [{"id": user_id, "email": email} for user_id, email in rows],
        )


def _stored_emails(engine) -> dict[int, str]:
    with engine.connect() as connection:
        return dict(
            connection.execute(sa.text("SELECT id, email FROM users ORDER BY id")).all()
        )


def _run_migration(engine, entrypoint: str) -> None:
    migration = _load_migration()
    with engine.begin() as connection:
        # The migration only reads and rewrites rows, so it runs against the
        # caller transaction exactly like the deployed Alembic runner does.
        monkeypatched = Operations(MigrationContext.configure(connection))
        migration.op = monkeypatched
        getattr(migration, entrypoint)()


def test_migration_canonicalizes_mixed_case_and_whitespace_emails():
    engine = sa.create_engine("sqlite:///:memory:")
    _create_schema(engine)
    _seed(
        engine,
        [
            (1, "Alice@Example.com"),
            (2, "  bob@Example.COM  "),
            (3, "carol@example.com"),
            (4, "Ünïcode.User@Example.COM"),
        ],
    )

    _run_migration(engine, "upgrade")

    assert _stored_emails(engine) == {
        1: "alice@example.com",
        2: "bob@example.com",
        3: "carol@example.com",
        # Python lowercases Unicode consistently on both dialects, where
        # SQLite lower() is ASCII-only and PostgreSQL lower() is locale-bound.
        4: "ünïcode.user@example.com",
    }


def test_migration_blocks_on_historical_collisions_without_merging_identities():
    engine = sa.create_engine("sqlite:///:memory:")
    _create_schema(engine)
    _seed(
        engine,
        [
            (1, "Alice@Example.com"),
            (2, "alice@example.com"),
            (3, "  ALICE@example.com "),
            (4, "dave@example.com"),
        ],
    )

    with pytest.raises(RuntimeError) as excinfo:
        _run_migration(engine, "upgrade")

    message = str(excinfo.value)
    assert "collide once canonicalized" in message
    assert "alice@example.com" in message
    assert "1, 2, 3" in message
    # No identity was merged and nothing was rewritten before resolution.
    assert _stored_emails(engine) == {
        1: "Alice@Example.com",
        2: "alice@example.com",
        3: "  ALICE@example.com ",
        4: "dave@example.com",
    }


def test_migration_applies_once_the_historical_collisions_are_resolved():
    engine = sa.create_engine("sqlite:///:memory:")
    _create_schema(engine)
    _seed(
        engine,
        [
            (1, "Alice@Example.com"),
            (2, "alice@example.com"),
        ],
    )
    with pytest.raises(RuntimeError):
        _run_migration(engine, "upgrade")

    # The operator renames the historical duplicate to its own identity.
    with engine.begin() as connection:
        connection.execute(
            sa.text("UPDATE users SET email = 'alice.work@example.com' WHERE id = 2")
        )

    _run_migration(engine, "upgrade")

    assert _stored_emails(engine) == {
        1: "alice@example.com",
        2: "alice.work@example.com",
    }


def test_downgrade_keeps_the_canonical_values():
    engine = sa.create_engine("sqlite:///:memory:")
    _create_schema(engine)
    _seed(engine, [(1, "Alice@Example.com")])

    _run_migration(engine, "upgrade")
    _run_migration(engine, "downgrade")

    # Canonicalization is one-way: the downgrade keeps the canonical value
    # because the original casing is not recoverable.
    assert _stored_emails(engine) == {1: "alice@example.com"}

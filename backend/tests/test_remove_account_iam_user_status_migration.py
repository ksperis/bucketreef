# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

from importlib import util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def _load_migration():
    migration_path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0281_remove_account_iam_user_status.py"
    )
    spec = util.spec_from_file_location(
        "migration_0281_remove_account_iam_user_status",
        migration_path,
    )
    assert spec and spec.loader
    migration = util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _create_schema(engine, *, include_status: bool) -> None:
    metadata = sa.MetaData()
    sa.Table("users", metadata, sa.Column("id", sa.Integer(), primary_key=True))
    sa.Table(
        "s3_accounts",
        metadata,
        sa.Column("id", sa.Integer(), primary_key=True),
    )
    columns = [
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "account_id",
            sa.Integer(),
            sa.ForeignKey("s3_accounts.id"),
            nullable=False,
        ),
        sa.Column("iam_user_id", sa.String(), nullable=False),
        sa.Column("iam_username", sa.String(), nullable=True),
        sa.Column("active_access_key", sa.String(), nullable=True),
        sa.Column("active_secret_key", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("user_id", "account_id", name="uq_account_iam_user"),
        sa.UniqueConstraint("iam_user_id", name="uq_account_iam_user_id"),
    ]
    if include_status:
        columns.append(
            sa.Column("status", sa.String(), nullable=False, server_default="Active")
        )
        columns.append(
            sa.CheckConstraint(
                "status IN ('Active', 'RevocationPending')",
                name="ck_account_iam_users_status",
            )
        )
    account_iam_users = sa.Table("account_iam_users", metadata, *columns)
    sa.Index(
        "ix_account_iam_users_account_user",
        account_iam_users.c.account_id,
        account_iam_users.c.user_id,
    )
    sa.Index("ix_account_iam_users_id", account_iam_users.c.id)
    metadata.create_all(engine)


def _install_operations(monkeypatch, migration, connection) -> None:
    monkeypatch.setattr(
        migration,
        "op",
        Operations(MigrationContext.configure(connection)),
    )


def test_migration_removes_legacy_status_and_preserves_account_iam_users(monkeypatch):
    engine = sa.create_engine("sqlite:///:memory:")
    _create_schema(engine, include_status=True)
    migration = _load_migration()

    with engine.begin() as connection:
        connection.execute(sa.text("INSERT INTO users (id) VALUES (1), (2)"))
        connection.execute(sa.text("INSERT INTO s3_accounts (id) VALUES (10)"))
        connection.execute(
            sa.text(
                "INSERT INTO account_iam_users "
                "(id, user_id, account_id, iam_user_id, iam_username, "
                "active_access_key, active_secret_key, created_at, status) "
                "VALUES "
                "(1, 1, 10, 'iam-user-1', 'user-1', 'access-1', 'secret-1', "
                "'2026-01-01 00:00:00', 'Active'), "
                "(2, 2, 10, 'iam-user-2', 'user-2', 'access-2', 'secret-2', "
                "'2026-01-02 00:00:00', 'RevocationPending')"
            )
        )
        _install_operations(monkeypatch, migration, connection)

        migration.upgrade()

        columns = {
            column["name"]
            for column in sa.inspect(connection).get_columns("account_iam_users")
        }
        assert "status" not in columns
        rows = connection.execute(
            sa.text(
                "SELECT id, user_id, account_id, iam_user_id, iam_username, "
                "active_access_key, active_secret_key, created_at "
                "FROM account_iam_users ORDER BY id"
            )
        ).all()
        assert rows == [
            (1, 1, 10, "iam-user-1", "user-1", "access-1", "secret-1", "2026-01-01 00:00:00"),
            (2, 2, 10, "iam-user-2", "user-2", "access-2", "secret-2", "2026-01-02 00:00:00"),
        ]
        assert {
            index["name"]
            for index in sa.inspect(connection).get_indexes("account_iam_users")
        } == {"ix_account_iam_users_account_user", "ix_account_iam_users_id"}
        assert {
            constraint["name"]
            for constraint in sa.inspect(connection).get_unique_constraints("account_iam_users")
        } == {"uq_account_iam_user", "uq_account_iam_user_id"}


def test_migration_is_noop_when_legacy_status_is_absent(monkeypatch):
    engine = sa.create_engine("sqlite:///:memory:")
    _create_schema(engine, include_status=False)
    migration = _load_migration()

    with engine.begin() as connection:
        _install_operations(monkeypatch, migration, connection)

        migration.upgrade()

        columns = {
            column["name"]
            for column in sa.inspect(connection).get_columns("account_iam_users")
        }
        assert "status" not in columns

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Qualify the 0313 private connection tag owner constraint on PostgreSQL.

User deletion used to release the owner of private connection tag
definitions instead of deleting them: two owners of the same private
label collided on the ownerless-label unique index at the second
deletion, and the released definition became a silently shared global
tag. This test proves, against a real PostgreSQL schema, that the
migration blocks on an ownerless private definition that still carries a
connection link, deletes the verified orphans afterwards, keeps the
genuinely global definitions, and that the database rejects any new
ownerless private connection definition.
"""
from __future__ import annotations

from contextlib import contextmanager
import os
import uuid

from alembic import command
from alembic.script import ScriptDirectory
import pytest
import sqlalchemy as sa

PREVIOUS_REVISION = "0312_bucket_usage_stats_64bit_volumes"


def _postgresql_url() -> str:
    url = os.getenv("POSTGRES_TEST_DATABASE_URL", "").strip()
    if not url:
        pytest.skip("POSTGRES_TEST_DATABASE_URL is required for PostgreSQL integration tests")
    if not url.startswith(("postgresql://", "postgresql+psycopg2://")):
        pytest.fail("POSTGRES_TEST_DATABASE_URL must target PostgreSQL")
    return url


@contextmanager
def _scoped_schema(prefix: str):
    """One isolated schema per test, dropped with every seeded object."""
    database_url = _postgresql_url()
    admin_engine = sa.create_engine(database_url, pool_pre_ping=True)
    schema_name = f"bucketreef_{prefix}_{uuid.uuid4().hex}"
    scoped_engine = None
    try:
        with admin_engine.begin() as connection:
            connection.execute(sa.text(f'CREATE SCHEMA "{schema_name}"'))
        scoped_engine = sa.create_engine(
            database_url,
            connect_args={"options": f"-csearch_path={schema_name}"},
            pool_pre_ping=True,
        )
        from app.services import database_initialization

        config = database_initialization._alembic_config(database_url)
        config.attributes["configure_logger"] = False
        yield scoped_engine, config
    finally:
        if scoped_engine is not None:
            scoped_engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(sa.text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
        admin_engine.dispose()


def _upgrade(scoped_engine, config, revision: str) -> None:
    with scoped_engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, revision)


def _downgrade(scoped_engine, config, revision: str) -> None:
    with scoped_engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, revision)


def _version(scoped_engine) -> str:
    with scoped_engine.connect() as connection:
        return connection.scalar(sa.text("SELECT version_num FROM alembic_version"))


def _insert_definition(domain_kind, owner_user_id, label, label_key, color_key) -> str:
    owner = "NULL" if owner_user_id is None else str(owner_user_id)
    return (
        "INSERT INTO tag_definitions "
        "(domain_kind, owner_user_id, label, label_key, color_key, created_at, updated_at) "
        f"VALUES ('{domain_kind}', {owner}, '{label}', '{label_key}', '{color_key}', "
        "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
    )


def test_postgresql_private_connection_tag_owner_migration_round_trip() -> None:
    with _scoped_schema("private_tag_owner") as (engine, config):
        _upgrade(engine, config, PREVIOUS_REVISION)
        with engine.begin() as connection:
            connection.execute(sa.text(
                "INSERT INTO users (id, email, hashed_password, role, is_active, updated_at) "
                "VALUES (73, 'tag-pg@example.test', 'password-hash', 'ui_user', TRUE, "
                "CURRENT_TIMESTAMP)"
            ))
            connection.execute(sa.text(
                "INSERT INTO storage_endpoints "
                "(id, name, endpoint_url, provider, identity_namespace, features, "
                "created_at, updated_at) "
                "VALUES (73, 'tag-pg', 'https://s3.example.test', 'ceph', :namespace, "
                "'{}'::json, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            ), {"namespace": "c" * 32})
            connection.execute(sa.text(
                "INSERT INTO s3_connections "
                "(id, created_by_user_id, name, is_shared, is_active, access_manager, "
                "access_browser, server_managed, storage_endpoint_id, access_key_id, "
                "secret_access_key, created_at, updated_at) "
                "VALUES (73, 73, 'tag-pg-connection', FALSE, TRUE, TRUE, TRUE, FALSE, 73, "
                "'AKIA-TAG-PG', 'SECRET-TAG-PG', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            ))
            # The legacy state: an owned private definition, an ownerless
            # release of the same private label without links (verified
            # orphan) and an ownerless release that still carries a
            # connection link (inconsistent link, blocks the upgrade).
            connection.execute(sa.text(_insert_definition(
                "private_connection_user", 73, "Prod", "prod", "slate"
            )))
            connection.execute(sa.text(
                "INSERT INTO tag_definitions "
                "(id, domain_kind, owner_user_id, label, label_key, color_key, "
                "created_at, updated_at) "
                "VALUES (74, 'private_connection_user', NULL, 'Prod', 'prod', 'slate', "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            ))
            connection.execute(sa.text(
                "INSERT INTO tag_definitions "
                "(id, domain_kind, owner_user_id, label, label_key, color_key, "
                "created_at, updated_at) "
                "VALUES (75, 'private_connection_user', NULL, 'Legacy', 'legacy', 'slate', "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            ))
            connection.execute(sa.text(
                "INSERT INTO s3_connection_tags "
                "(s3_connection_id, tag_definition_id, position, created_at, updated_at) "
                "VALUES (73, 74, 0, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            ))
            connection.execute(sa.text(_insert_definition(
                "admin_managed", None, "prod", "prod", "red"
            )))

        # The linked ownerless definition blocks the upgrade and pins the
        # schema version; nothing is deleted while the link is inconsistent.
        with pytest.raises(RuntimeError, match="Migration blocked"):
            _upgrade(engine, config, "head")
        assert _version(engine) == PREVIOUS_REVISION
        with engine.connect() as connection:
            assert connection.scalar(sa.text(
                "SELECT count(*) FROM tag_definitions WHERE owner_user_id IS NULL "
                "AND domain_kind = 'private_connection_user'"
            )) == 2

        # Once the operator removes the inconsistent link, the upgrade
        # deletes both verified orphans and adds the owner constraint.
        with engine.begin() as connection:
            connection.execute(sa.text(
                "DELETE FROM s3_connection_tags WHERE tag_definition_id = 74"
            ))
        _upgrade(engine, config, "head")
        expected_head = ScriptDirectory.from_config(config).get_current_head()
        assert _version(engine) == expected_head
        with engine.connect() as connection:
            assert connection.execute(sa.text(
                "SELECT domain_kind, owner_user_id, label FROM tag_definitions "
                "ORDER BY domain_kind"
            )).all() == [
                ("admin_managed", None, "prod"),
                ("private_connection_user", 73, "Prod"),
            ]

        # The database rejects any new ownerless private definition while an
        # owned definition and the shared bucket UI definitions stay free.
        with pytest.raises(sa.exc.IntegrityError):
            with engine.begin() as connection:
                connection.execute(sa.text(_insert_definition(
                    "private_connection_user", None, "New", "new", "slate"
                )))
        with engine.begin() as connection:
            connection.execute(sa.text(_insert_definition(
                "private_connection_user", 73, "New", "new", "slate"
            )))
            connection.execute(sa.text(_insert_definition(
                "bucket_ui_ceph_admin", None, "Shared", "shared", "green"
            )))

        # The downgrade drops the constraint without touching the data.
        _downgrade(engine, config, PREVIOUS_REVISION)
        with engine.begin() as connection:
            connection.execute(sa.text(_insert_definition(
                "private_connection_user", None, "After", "after", "slate"
            )))
        with engine.connect() as connection:
            assert connection.scalar(sa.text(
                "SELECT count(*) FROM tag_definitions WHERE label_key = 'after'"
            )) == 1

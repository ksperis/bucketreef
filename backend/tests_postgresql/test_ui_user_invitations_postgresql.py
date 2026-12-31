# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.core.domain_errors import ResourceConflictError
from app.db import UiUserInvitation, User
from app.models.user import UserCreateIdentity
from app.services.app_settings_service import bootstrap_app_settings_for_db, load_app_settings_for_db, save_app_settings_for_db
from app.services.database_initialization import _alembic_config
from app.services.smtp_mailer import SMTPMailer
from app.services.user_invitation_service import InvitationUnavailableError, UserInvitationService
from app.services.user_provisioning_service import UserProvisioningService


_PREVIOUS = "0305_app_settings_revision"
_PASSWORD = "disposable postgres invitation password"


@pytest.fixture(scope="module")
def invitation_db():
    url = os.getenv("POSTGRES_TEST_DATABASE_URL", "").strip()
    if not url:
        pytest.skip("POSTGRES_TEST_DATABASE_URL is required for PostgreSQL integration tests")
    target = make_url(url)
    if target.get_backend_name() != "postgresql":
        pytest.fail("POSTGRES_TEST_DATABASE_URL must target PostgreSQL")
    database = f"invitation_tests_{uuid4().hex}"
    controller = sa.create_engine(target, isolation_level="AUTOCOMMIT")
    engine = sa.create_engine(target.set(database=database))
    with controller.connect() as control:
        control.exec_driver_sql(f"CREATE DATABASE {database}")
        try:
            config = _alembic_config(engine.url.render_as_string(hide_password=False))
            command.upgrade(config, _PREVIOUS)
            session = sessionmaker(bind=engine, autoflush=False)
            with session.begin() as db:
                operator = User(email="historical-admin@example.com", role="ui_superadmin", hashed_password="kept")
                db.add(operator)
                db.flush()
                actor_id = operator.id
            command.upgrade(config, "head")
            yield session, actor_id, engine
        finally:
            engine.dispose()
            control.exec_driver_sql(f"DROP DATABASE {database}")
    controller.dispose()


@pytest.fixture
def outbox(invitation_db, monkeypatch):
    session, _actor_id, _engine = invitation_db
    with session() as db:
        bootstrap_app_settings_for_db(db)
        settings = load_app_settings_for_db(db)
        settings.quota_notifications.smtp_host = "127.0.0.1"
        settings.quota_notifications.smtp_from_email = "bucketreef@example.com"
        save_app_settings_for_db(db, settings)
    monkeypatch.setattr(get_settings(), "smtp_password", None)
    delivered = []

    def capture(_mailer, *, recipients, subject, body):
        delivered.append(parse_qs(urlsplit(body.splitlines()[-1]).fragment)["token"][0])

    monkeypatch.setattr(SMTPMailer, "send", capture)
    return delivered


def _create(session, actor_id, address):
    with session() as db:
        return UserInvitationService(db).create(
            UserCreateIdentity(
                email=address, role="ui_user", can_access_ceph_admin=False, can_access_storage_ops=False,
                can_create_manual_private_connections=False, allow_multisite_endpoint_switching=False,
                manager_tool_access={}, browser_advanced_features_enabled=False,
            ),
            language="en", actor_id=actor_id, authorize=lambda _db: None,
        )


def _accept(session, token):
    with session() as db:
        try:
            UserInvitationService(db).accept(token, _PASSWORD, origin=get_settings().public_origin)
        except InvitationUnavailableError:
            return "unavailable"
        return "accepted"


def test_postgresql_invitation_migration_preserves_existing_users(invitation_db):
    session, actor_id, engine = invitation_db
    config = _alembic_config(engine.url.render_as_string(hide_password=False))
    expected_head = ScriptDirectory.from_config(config).get_current_head()
    with session() as db:
        assert db.get(User, actor_id).hashed_password == "kept"
        assert db.get(UiUserInvitation, actor_id) is None
        # Pin the dynamic head: a stale constant silently lags behind new
        # migrations while the fixture upgrades all the way to head.
        assert db.scalar(sa.text("SELECT version_num FROM alembic_version")) == expected_head
    columns = {column["name"]: column["type"] for column in sa.inspect(engine).get_columns("ui_user_invitations")}
    assert columns["expires_at"].timezone is True
    assert columns["send_deadline"].timezone is True


def test_postgresql_concurrent_creation_and_acceptance_have_one_winner(invitation_db, outbox, monkeypatch):
    session, actor_id, _engine = invitation_db
    creation_barrier = Barrier(2)
    stage_original = UserProvisioningService.stage_local_user

    def stage_simultaneously(service, *args, **kwargs):
        creation_barrier.wait(timeout=10)
        return stage_original(service, *args, **kwargs)

    monkeypatch.setattr(UserProvisioningService, "stage_local_user", stage_simultaneously)

    def invite(address):
        try:
            return _create(session, actor_id, address)
        except ResourceConflictError:
            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        created = list(executor.map(invite, ["postgres.concurrent@example.com", "Postgres.Concurrent@Example.com"]))
    assert created.count(None) == 1
    assert len(outbox) == 1
    token = outbox[0]
    acceptance_barrier = Barrier(2)

    def accept_simultaneously(_index):
        acceptance_barrier.wait(timeout=10)
        return _accept(session, token)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(accept_simultaneously, range(2)))
    assert sorted(results) == ["accepted", "unavailable"]
    with session() as db:
        user = db.scalar(sa.select(User).where(User.email == "postgres.concurrent@example.com"))
        row = db.get(UiUserInvitation, user.id)
        assert user.is_active and user.hashed_password
        assert row.accepted_at is not None and row.token_digest is None


def test_postgresql_serializes_acceptance_against_revocation(invitation_db, outbox):
    session, actor_id, _engine = invitation_db
    user_id = _create(session, actor_id, "postgres.revoke-race@example.com")
    token = outbox[-1]
    barrier = Barrier(2)

    def accept():
        barrier.wait(timeout=10)
        return _accept(session, token)

    def revoke():
        with session() as db:
            barrier.wait(timeout=10)
            try:
                UserInvitationService(db).revoke(user_id, actor_id=actor_id, authorize=lambda *_: None)
            except ResourceConflictError:
                return "already closed"
            return "revoked"

    with ThreadPoolExecutor(max_workers=2) as executor:
        acceptance = executor.submit(accept)
        revocation = executor.submit(revoke)
        result = acceptance.result(timeout=15), revocation.result(timeout=15)
    assert result in {("accepted", "already closed"), ("unavailable", "revoked")}
    with session() as db:
        row = db.get(UiUserInvitation, user_id)
        assert (row.accepted_at is not None) != (row.revoked_at is not None)
        assert row.token_digest is None
        assert db.get(User, user_id).is_active == (row.accepted_at is not None)


def test_postgresql_blocks_parallel_resend_and_keeps_revocation_after_late_smtp(
    invitation_db, outbox, monkeypatch,
):
    session, actor_id, _engine = invitation_db
    user_id = _create(session, actor_id, "postgres.late-mail@example.com")
    first_token = outbox[-1]
    original_send = SMTPMailer.send
    dispatching = Event()
    finish_sending = Event()

    def send_in_flight(mailer, **email):
        dispatching.set()
        assert finish_sending.wait(timeout=10)
        original_send(mailer, **email)

    monkeypatch.setattr(SMTPMailer, "send", send_in_flight)

    def resend():
        with session() as db:
            UserInvitationService(db).resend(user_id, actor_id=actor_id, authorize=lambda *_: None)

    with ThreadPoolExecutor(max_workers=1) as executor:
        sending = executor.submit(resend)
        try:
            assert dispatching.wait(timeout=10)
            with pytest.raises(ResourceConflictError, match="already being sent"):
                resend()
            assert _accept(session, first_token) == "unavailable"
            with session() as db:
                UserInvitationService(db).revoke(user_id, actor_id=actor_id, authorize=lambda *_: None)
        finally:
            finish_sending.set()
        sending.result(timeout=10)

    assert len(outbox) == 2
    assert _accept(session, outbox[-1]) == "unavailable"
    with session() as db:
        row = db.get(UiUserInvitation, user_id)
        assert row.revoked_at is not None and row.delivery == "uncertain" and row.token_digest is None
        assert not db.get(User, user_id).is_active

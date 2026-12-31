# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Qualify the durable external Portal credential creation journal.

`create_external_access_key` used to keep its recovery state in the request
only: an interruption between the remote IAM effects (identity, inline
policy, access key) and the credential publication left an untraceable IAM
identity, and a failed compensation was reduced to a log line. The journal
now records the secret-free intent before the first remote effect and
confirms each step afterwards, so the next external credential creation for
the account reconciles partial states instead of issuing a duplicate
credential whose one-time secret was lost.
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Optional

import pytest
import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.engine import Engine

from app.core.domain_enums import PortalAccountRole
from app.db import (
    PortalExternalAccessCredential,
    PortalExternalAccessCredentialIntent,
    PortalStorageSpaceMetadata,
    User,
)
from app.models.iam import AccessKey as IAMAccessKey, IAMUser
from app.models.portal_access_keys import PortalAccessKeyCreate
from app.services.access_context_contracts import AccountAccess, AccountCapabilities
from app.services.portal.exceptions import PortalOperationError
from app.services.portal_service import PortalService
from app.services.rgw_iam import RGWIAMError
from tests.feature_policy_fixtures import portal_settings_fixture
from tests.s3_account_factory import make_s3_account


class _SimulatedCrash(BaseException):
    """Escape `except Exception` handlers like a real process interruption."""


@contextmanager
def crash_on_statement(bind: Engine, statement_prefix: str):
    """Raise a BaseException on the first matching statement, like a crash."""

    def crash_once(_connection, _cursor, statement, _parameters, _context, _executemany):
        if statement.startswith(statement_prefix):
            raise _SimulatedCrash

    event.listen(bind, "before_cursor_execute", crash_once)
    try:
        yield
    finally:
        event.remove(bind, "before_cursor_execute", crash_once)


class _FakeIAMService:
    def __init__(self):
        self.calls: list[tuple] = []
        self.users: dict[str, IAMUser] = {}
        self.keys: dict[str, str] = {}
        self.policies: dict[tuple[str, str], dict] = {}
        self.fail_deletes = False
        self.crash_on_create_user = False
        self.crash_on_policy = False
        self._key_counter = 0

    def get_user(self, name: str) -> Optional[IAMUser]:
        return self.users.get(name)

    def create_user(self, name, create_key=False, allow_existing=False):
        self.calls.append(("create_user", name))
        user = IAMUser(name=name, user_id=f"uid-{name}")
        self.users[name] = user
        if self.crash_on_create_user:
            raise _SimulatedCrash
        return user, None

    def put_user_inline_policy(self, user_name, policy_name, policy_document):
        self.calls.append(("put_policy", user_name, policy_name))
        self.policies[(user_name, policy_name)] = policy_document
        if self.crash_on_policy:
            raise _SimulatedCrash

    def create_access_key(self, user_name):
        self.calls.append(("create_key", user_name))
        self._key_counter += 1
        access_key_id = f"AK-EXT-{self._key_counter}-{user_name[-6:]}"
        self.keys[user_name] = access_key_id
        return IAMAccessKey(
            access_key_id=access_key_id,
            secret_access_key=f"SK-EXT-SECRET-{self._key_counter}",
            status="Active",
        )

    def _maybe_fail_delete(self, resource: str) -> None:
        if self.fail_deletes:
            raise RGWIAMError(f"simulated {resource} delete failure")

    def delete_access_key(self, user_name, access_key_id):
        self.calls.append(("delete_key", user_name, access_key_id))
        self._maybe_fail_delete("access key")
        self.keys.pop(user_name, None)

    def delete_user_inline_policy(self, user_name, policy_name):
        self.calls.append(("delete_policy", user_name, policy_name))
        self._maybe_fail_delete("policy")
        self.policies.pop((user_name, policy_name), None)

    def delete_user(self, user_name):
        self.calls.append(("delete_user", user_name))
        self._maybe_fail_delete("user")
        self.users.pop(user_name, None)

    def deletes_for(self, username: str) -> list[tuple]:
        return [call for call in self.calls if call[0].startswith("delete") and call[1] == username]


def _portal_access(account, user):
    return AccountAccess(
        account=account,
        actor=user,
        membership=None,
        portal_role=PortalAccountRole.PORTAL_MANAGER.value,
        capabilities=AccountCapabilities(
            can_manage_buckets=True,
            can_manage_portal_users=True,
            can_manage_iam=False,
            can_view_root_key=False,
            using_root_key=False,
        ),
    )


def _setup(monkeypatch, db_session, suffix: str, *, bucket_name: Optional[str] = None):
    account = make_s3_account(
        db_session,
        name=f"portal-account-ext-{suffix}",
        rgw_access_key="ROOT-AK",
        rgw_secret_key="ROOT-SK",
    )
    user = User(email=f"portal-owner-ext-{suffix}@example.com", hashed_password="x", role="ui_user")
    db_session.add_all([account, user])
    db_session.commit()
    metadata = PortalStorageSpaceMetadata(
        account_id=account.id,
        bucket_name=bucket_name or f"external-{suffix}",
        display_name=f"External {suffix}",
        owner_user_id=user.id,
    )
    db_session.add(metadata)
    db_session.commit()
    service = PortalService(db_session)
    monkeypatch.setattr(
        service,
        "get_effective_portal_settings",
        lambda _account: portal_settings_fixture(allow_portal_user_external_sharing=True),
    )
    return service, user, _portal_access(account, user), metadata


def _create(service, user, access, metadata, email="partner@example.org"):
    return service.create_external_access_key(
        user,
        access,
        PortalAccessKeyCreate(
            target_type="external",
            storage_space_id=metadata.bucket_name,
            external_email=email,
            permission="read_only",
        ),
    )


def _intents(db_session):
    return list(
        db_session.execute(
            sa.select(PortalExternalAccessCredentialIntent).order_by(
                PortalExternalAccessCredentialIntent.id
            )
        ).scalars()
    )


def _credentials(db_session):
    return list(
        db_session.execute(
            sa.select(PortalExternalAccessCredential).order_by(
                PortalExternalAccessCredential.id
            )
        ).scalars()
    )


def test_create_external_access_key_completes_the_creation_journal(monkeypatch, db_session):
    service, user, access, metadata = _setup(monkeypatch, db_session, "journal-happy")
    iam_service = _FakeIAMService()
    monkeypatch.setattr(service, "_get_iam_service", lambda _account: iam_service)
    journal_snapshot: list[str] = []

    def projection_with_snapshot(_account, _metadata, **_kwargs):
        intent = _intents(db_session)
        assert len(intent) == 1
        row = intent[0]
        journal_snapshot.append(
            repr(
                [
                    row.external_email,
                    row.permission,
                    row.iam_username,
                    row.steps,
                    row.cleanup_error,
                ]
            )
        )

    monkeypatch.setattr(
        service,
        "_sync_storage_space_access_projection",
        projection_with_snapshot,
    )

    created = _create(service, user, access, metadata)

    assert created.secret_access_key == "SK-EXT-SECRET-1"
    # The one-time secret never reaches the journal.
    assert journal_snapshot and "SK-EXT-SECRET" not in journal_snapshot[0]
    assert _intents(db_session) == []
    assert len(_credentials(db_session)) == 1
    assert [call[0] for call in iam_service.calls] == ["create_user", "put_policy", "create_key"]


def test_create_external_access_key_crash_after_identity_creation_is_reconciled(monkeypatch, db_session):
    service, user, access, metadata = _setup(monkeypatch, db_session, "journal-identity")
    iam_service = _FakeIAMService()
    iam_service.crash_on_policy = True
    monkeypatch.setattr(service, "_get_iam_service", lambda _account: iam_service)
    monkeypatch.setattr(
        service,
        "_sync_storage_space_access_projection",
        lambda *_args, **_kwargs: None,
    )

    with pytest.raises(_SimulatedCrash):
        _create(service, user, access, metadata)

    intents = _intents(db_session)
    assert len(intents) == 1
    interrupted_username = intents[0].iam_username
    assert interrupted_username in iam_service.users
    assert intents[0].steps == {"identity_created": True}

    iam_service.crash_on_policy = False
    _create(service, user, access, metadata)

    # The interrupted identity was removed and only the new credential remains.
    assert ("delete_user", interrupted_username) in iam_service.deletes_for(interrupted_username)
    assert interrupted_username not in iam_service.users
    assert _intents(db_session) == []
    assert len(_credentials(db_session)) == 1


def test_create_external_access_key_crash_after_key_creation_is_reconciled(monkeypatch, db_session):
    service, user, access, metadata = _setup(monkeypatch, db_session, "journal-key")
    iam_service = _FakeIAMService()
    monkeypatch.setattr(service, "_get_iam_service", lambda _account: iam_service)
    monkeypatch.setattr(
        service,
        "_sync_storage_space_access_projection",
        lambda *_args, **_kwargs: None,
    )

    with crash_on_statement(db_session.get_bind(), "INSERT INTO portal_external_access_credentials"):
        with pytest.raises(_SimulatedCrash):
            _create(service, user, access, metadata)

    intents = _intents(db_session)
    assert len(intents) == 1
    interrupted_username = intents[0].iam_username
    assert intents[0].steps["identity_created"] is True
    assert intents[0].steps["policy_applied"] is True
    interrupted_key_id = intents[0].steps["access_key_id"]
    assert "credential_id" not in intents[0].steps
    assert len(_credentials(db_session)) == 0

    _create(service, user, access, metadata)

    deletes = iam_service.deletes_for(interrupted_username)
    assert ("delete_key", interrupted_username, interrupted_key_id) in deletes
    assert any(call[0] == "delete_policy" for call in deletes)
    assert ("delete_user", interrupted_username) in deletes
    assert _intents(db_session) == []
    assert len(_credentials(db_session)) == 1


def test_create_external_access_key_crash_after_staging_compensates_before_new_issuance(monkeypatch, db_session):
    service, user, access, metadata = _setup(monkeypatch, db_session, "journal-staged")
    iam_service = _FakeIAMService()
    monkeypatch.setattr(service, "_get_iam_service", lambda _account: iam_service)

    def crash_projection(*_args, **_kwargs):
        raise _SimulatedCrash

    monkeypatch.setattr(service, "_sync_storage_space_access_projection", crash_projection)

    with pytest.raises(_SimulatedCrash):
        _create(service, user, access, metadata)

    intents = _intents(db_session)
    assert len(intents) == 1
    interrupted_username = intents[0].iam_username
    assert isinstance(intents[0].steps["credential_id"], int)
    assert len(_credentials(db_session)) == 1

    monkeypatch.setattr(
        service,
        "_sync_storage_space_access_projection",
        lambda *_args, **_kwargs: None,
    )
    _create(service, user, access, metadata)

    # The staged credential with its lost one-time secret was cleaned up
    # before the new issuance: no duplicate credential remains.
    deletes = iam_service.deletes_for(interrupted_username)
    assert any(call[0] == "delete_key" for call in deletes)
    assert ("delete_user", interrupted_username) in deletes
    remaining = _credentials(db_session)
    assert len(remaining) == 1
    assert remaining[0].iam_username != interrupted_username
    assert _intents(db_session) == []


def test_create_external_access_key_crash_after_projection_clears_stale_journal(monkeypatch, db_session):
    service, user, access, metadata = _setup(monkeypatch, db_session, "journal-projection")
    iam_service = _FakeIAMService()
    monkeypatch.setattr(service, "_get_iam_service", lambda _account: iam_service)
    monkeypatch.setattr(
        service,
        "_sync_storage_space_access_projection",
        lambda *_args, **_kwargs: None,
    )
    real_complete = service._complete_external_credential_journal
    complete_calls: list[int] = []

    def crash_first_complete(intent_id: int) -> None:
        complete_calls.append(intent_id)
        if len(complete_calls) == 1:
            raise _SimulatedCrash
        real_complete(intent_id)

    monkeypatch.setattr(service, "_complete_external_credential_journal", crash_first_complete)
    with pytest.raises(_SimulatedCrash):
        _create(service, user, access, metadata)

    intents = _intents(db_session)
    assert len(intents) == 1
    interrupted_username = intents[0].iam_username
    assert intents[0].steps["projection_confirmed"] is True
    assert len(_credentials(db_session)) == 1

    _create(service, user, access, metadata)

    # The fully published credential stays; only the stale journal entry clears.
    assert iam_service.deletes_for(interrupted_username) == []
    assert len(_credentials(db_session)) == 2
    assert _intents(db_session) == []


def test_create_external_access_key_compensation_failure_is_journaled_and_retried(monkeypatch, db_session):
    service, user, access, metadata = _setup(monkeypatch, db_session, "journal-cleanup-failure")
    iam_service = _FakeIAMService()
    iam_service.fail_deletes = True
    monkeypatch.setattr(service, "_get_iam_service", lambda _account: iam_service)

    def failing_projection(*_args, **_kwargs):
        raise RuntimeError("projection down")

    monkeypatch.setattr(service, "_sync_storage_space_access_projection", failing_projection)
    with pytest.raises(PortalOperationError, match="rollback also failed"):
        _create(service, user, access, metadata)

    intents = _intents(db_session)
    assert len(intents) == 1
    interrupted_username = intents[0].iam_username
    assert "projection down" in intents[0].cleanup_error

    # The retry reconciles the interrupted remote state before issuing again.
    iam_service.fail_deletes = False
    monkeypatch.setattr(
        service,
        "_sync_storage_space_access_projection",
        lambda *_args, **_kwargs: None,
    )
    _create(service, user, access, metadata)

    assert iam_service.deletes_for(interrupted_username) != []
    assert _intents(db_session) == []
    assert len(_credentials(db_session)) == 1


def test_create_external_access_key_unconfirmed_identity_probes_before_cleanup(monkeypatch, db_session):
    service, user, access, metadata = _setup(monkeypatch, db_session, "journal-unconfirmed")
    iam_service = _FakeIAMService()
    iam_service.crash_on_create_user = True
    monkeypatch.setattr(service, "_get_iam_service", lambda _account: iam_service)
    monkeypatch.setattr(
        service,
        "_sync_storage_space_access_projection",
        lambda *_args, **_kwargs: None,
    )

    with pytest.raises(_SimulatedCrash):
        _create(service, user, access, metadata)

    intents = _intents(db_session)
    assert len(intents) == 1
    assert intents[0].steps == {}
    interrupted_username = intents[0].iam_username

    # The identity exists remotely but its creation was never confirmed:
    # cleanup must not run blindly on an unverified identity.
    with pytest.raises(PortalOperationError, match="not confirmed"):
        _create(service, user, access, metadata)
    assert iam_service.deletes_for(interrupted_username) == []
    assert "Verify its ownership" in _intents(db_session)[0].cleanup_error

    # Once the operator verified and removed the identity, the journal
    # clears and the new issuance proceeds.
    iam_service.users.pop(interrupted_username, None)
    iam_service.crash_on_create_user = False
    _create(service, user, access, metadata)

    assert _intents(db_session) == []
    assert len(_credentials(db_session)) == 1


def test_create_external_access_key_pending_intent_is_cleaned_when_space_is_gone(monkeypatch, db_session):
    service, user, access, metadata = _setup(monkeypatch, db_session, "journal-space-gone")
    iam_service = _FakeIAMService()
    iam_service.crash_on_policy = True
    monkeypatch.setattr(service, "_get_iam_service", lambda _account: iam_service)
    monkeypatch.setattr(
        service,
        "_sync_storage_space_access_projection",
        lambda *_args, **_kwargs: None,
    )

    with pytest.raises(_SimulatedCrash):
        _create(service, user, access, metadata)

    intents = _intents(db_session)
    assert len(intents) == 1
    interrupted_username = intents[0].iam_username
    interrupted_metadata_id = int(intents[0].storage_space_metadata_id)

    db_session.delete(metadata)
    db_session.commit()
    iam_service.crash_on_policy = False
    second_metadata = PortalStorageSpaceMetadata(
        account_id=access.account.id,
        bucket_name="external-space-gone-second",
        display_name="External second",
        owner_user_id=user.id,
    )
    db_session.add(second_metadata)
    db_session.commit()

    # The recovery checks the Storage Space: the space is gone, so the
    # confirmed remote identity is cleaned up for the new issuance.
    _create(service, user, access, second_metadata)

    assert ("delete_user", interrupted_username) in iam_service.deletes_for(interrupted_username)
    assert interrupted_username not in iam_service.users
    assert _intents(db_session) == []
    remaining = _credentials(db_session)
    assert len(remaining) == 1
    assert remaining[0].bucket_name == "external-space-gone-second"
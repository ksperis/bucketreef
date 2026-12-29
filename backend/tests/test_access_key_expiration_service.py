# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy.orm import Session

from app.db import (
    AccountIAMUser, ManagedPrivateAccess, ManagerAccessKeyMetadata, PortalExternalAccessCredential,
    PortalIAMRevocation, PortalStorageSpaceMetadata, S3Account, S3User, StorageEndpoint, User,
)
from app.core.domain_enums import StorageProvider
from app.models.access_key_metadata import AccessKeyMetadataInput
from app.models.iam import AccessKey
from app.services import access_key_expiration_service, rgw_iam
from app.services.access_key_expiration_service import (
    AccessKeyExpirationService,
    RetryableExpirationError,
)
from app.services.access_key_metadata_service import AccessKeyMetadataService
from app.services.s3_execution_context import S3ExecutionContext
from app.utils.storage_endpoint_features import normalize_features
from app.utils.time import utcnow
from tests.db_transaction_test_utils import (
    fail_next_sqlite_statement_with_busy_snapshot,
    fail_next_transaction_commit,
)


class _FakeAuditService:
    calls: list[dict] = []

    def __init__(self, _db) -> None:
        pass

    def record_action(self, **kwargs) -> None:
        type(self).calls.append(kwargs)


class _FakeRGWAdmin:
    def __init__(self, db, *, active: bool = True, missing: bool = False, failure: Exception | None = None) -> None:
        self.db = db
        self.active = active
        self.missing = missing
        self.failure = failure
        self.calls: list[tuple] = []

    def get_user(self, uid: str, *, tenant, allow_not_found) -> dict:
        assert self.db.in_transaction() is False
        assert uid == "expiration-user"
        assert tenant is None
        assert allow_not_found
        self.calls.append(("get", uid))
        if self.failure is not None:
            raise self.failure
        keys = [{"access_key": "AK-INTERFACE", "status": "enabled"}]
        if not self.missing:
            keys.append({"access_key": "AK-SECONDARY", "status": "enabled" if self.active else "disabled"})
        return {"uid": uid, "keys": keys}

    @staticmethod
    def extract_keys(payload: dict) -> list[dict]:
        return payload["keys"]

    def set_access_key_status(
        self,
        uid: str,
        access_key: str,
        active: bool,
        *,
        tenant,
    ) -> None:
        assert self.db.in_transaction() is False
        assert tenant is None
        self.calls.append(("set", uid, access_key, active))
        self.active = active


class _FakeIamService:
    def __init__(self) -> None:
        self.status = "Active"
        self.calls: list[tuple] = []

    def list_access_keys(self, user_name: str) -> list[AccessKey]:
        self.calls.append(("list", user_name))
        return [AccessKey(access_key_id="AK-IAM", status=self.status)]

    def update_access_key_status(self, user_name: str, access_key_id: str, status: str) -> None:
        self.calls.append(("set", user_name, access_key_id, status))
        self.status = status


def _endpoint(db_session) -> StorageEndpoint:
    endpoint = StorageEndpoint(
        name="expiration-endpoint",
        endpoint_url="https://expiration.example.test",
        provider=StorageProvider.CEPH.value,
        features=normalize_features(StorageProvider.CEPH, {"iam": {"enabled": True}}),
    )
    db_session.add(endpoint)
    db_session.flush()
    return endpoint


def _s3_user(db_session, endpoint: StorageEndpoint) -> S3User:
    user = S3User(
        name="expiration-user",
        rgw_user_uid="expiration-user",
        rgw_access_key="AK-INTERFACE",
        rgw_secret_key="SK-INTERFACE",
        storage_endpoint_id=endpoint.id,
        feature_overrides={
            "ceph_s3_user_keys": False,
            "access_key_expiration": False,
        },
    )
    db_session.add(user)
    db_session.flush()
    return user


def _due_s3_user_row(db_session, s3_user: S3User, access_key_id: str = "AK-SECONDARY") -> ManagerAccessKeyMetadata:
    row = ManagerAccessKeyMetadata(
        s3_user_id=s3_user.id,
        access_key_id=access_key_id,
        expires_at=utcnow() - timedelta(minutes=1),
        expiration_state="scheduled",
    )
    db_session.add(row)
    db_session.commit()
    return row


def _patch_audit(monkeypatch) -> None:
    _FakeAuditService.calls.clear()
    monkeypatch.setattr(access_key_expiration_service, "AuditService", _FakeAuditService)


def _patch_s3_user_keys(monkeypatch, fake: _FakeRGWAdmin) -> None:
    monkeypatch.setattr(
        access_key_expiration_service.S3UserRgwContextService,
        "admin_for_endpoint",
        staticmethod(lambda _endpoint: fake),
    )


@pytest.mark.parametrize("cancel", [False, True])
def test_changed_expiration_after_selection_is_not_claimed(db_session, monkeypatch, cancel):
    endpoint = _endpoint(db_session)
    s3_user = _s3_user(db_session, endpoint)
    row = _due_s3_user_row(db_session, s3_user)
    user_id = s3_user.id
    new_expiry = None if cancel else utcnow() + timedelta(days=1)
    fake = _FakeRGWAdmin(db_session)
    _patch_s3_user_keys(monkeypatch, fake)
    _patch_audit(monkeypatch)
    service = AccessKeyExpirationService(db_session)
    process = service._process

    def change_before_claim(revision, due_at):
        with Session(bind=db_session.get_bind()) as concurrent_db:
            AccessKeyMetadataService(concurrent_db).set_s3_user_metadata(
                user_id, "AK-SECONDARY", AccessKeyMetadataInput(name="keep", expires_at=new_expiry)
            )
        return process(revision, due_at)

    monkeypatch.setattr(service, "_process", change_before_claim)

    result = service.run_due()

    db_session.refresh(row)
    assert result.processed == 0
    assert row.expires_at == new_expiry
    assert row.expiration_state == (None if cancel else "scheduled")
    assert row.expiration_last_attempt_at is None
    assert fake.calls == []
    assert not _FakeAuditService.calls


@pytest.mark.parametrize("provider_outcome", ["active", "missing", "failure", "changed_after_update"])
def test_changed_expiration_during_provider_call_preserves_new_schedule(db_session, monkeypatch, provider_outcome):
    endpoint = _endpoint(db_session)
    s3_user = _s3_user(db_session, endpoint)
    row = _due_s3_user_row(db_session, s3_user)
    user_id = s3_user.id
    new_expiry = utcnow() + timedelta(days=1)

    def postpone():
        assert not db_session.in_transaction()
        with Session(bind=db_session.get_bind()) as concurrent_db:
            AccessKeyMetadataService(concurrent_db).set_s3_user_metadata(
                user_id, "AK-SECONDARY", AccessKeyMetadataInput(expires_at=new_expiry)
            )

    class RescheduledRGWAdmin(_FakeRGWAdmin):
        def get_user(self, uid, *, tenant, allow_not_found):
            if provider_outcome != "changed_after_update" and not self.calls:
                postpone()
            return super().get_user(uid, tenant=tenant, allow_not_found=allow_not_found)

        def set_access_key_status(self, uid, access_key, active, *, tenant):
            super().set_access_key_status(uid, access_key, active, tenant=tenant)
            postpone()

    fake = RescheduledRGWAdmin(
        db_session,
        missing=provider_outcome == "missing",
        failure=ValueError("temporary provider outage") if provider_outcome == "failure" else None,
    )
    _patch_s3_user_keys(monkeypatch, fake)
    _patch_audit(monkeypatch)

    result = AccessKeyExpirationService(db_session).run_due()

    db_session.refresh(row)
    assert result.processed == 0
    assert result.enforced == result.retried == result.blocked == result.missing == 0
    assert row.expires_at == new_expiry
    assert row.expiration_state == "scheduled"
    assert row.expiration_last_attempt_at is None
    assert row.expiration_enforced_at is None
    assert row.expiration_last_error is None
    assert not _FakeAuditService.calls
    if provider_outcome == "changed_after_update":
        assert fake.calls == [
            ("get", "expiration-user"),
            ("set", "expiration-user", "AK-SECONDARY", False),
            ("get", "expiration-user"),
        ]
    else:
        assert fake.calls == [("get", "expiration-user")]


def test_due_rgw_user_key_is_disabled_even_after_resource_opt_out(db_session, monkeypatch):
    endpoint = _endpoint(db_session)
    s3_user = _s3_user(db_session, endpoint)
    row = _due_s3_user_row(db_session, s3_user)
    fake = _FakeRGWAdmin(db_session, active=True)
    _patch_s3_user_keys(monkeypatch, fake)
    _patch_audit(monkeypatch)

    result = AccessKeyExpirationService(db_session).run_due()

    db_session.refresh(row)
    assert result.enforced == 1
    assert row.expiration_state == "enforced"
    assert row.expiration_enforced_at is not None
    assert fake.calls == [
        ("get", "expiration-user"),
        ("set", "expiration-user", "AK-SECONDARY", False),
        ("get", "expiration-user"),
    ]
    audit_context = _FakeAuditService.calls[0]["execution_context"]
    assert audit_context.context_kind == "s3_user"
    assert audit_context.context_id == f"s3u-{s3_user.id}"


@pytest.mark.parametrize("secondary_status", ["enabled", "disabled", None])
def test_due_rgw_key_retries_when_interface_key_ownership_has_changed(db_session, monkeypatch, secondary_status):
    endpoint = _endpoint(db_session)
    s3_user = _s3_user(db_session, endpoint)
    row = _due_s3_user_row(db_session, s3_user)
    calls = []

    class Admin:
        def get_user(self, uid, *, tenant, allow_not_found):
            assert not db_session.in_transaction()
            assert uid == "expiration-user"
            calls.append(uid)
            keys = [] if secondary_status is None else [{"access_key": "AK-SECONDARY", "status": secondary_status}]
            return {"uid": uid, "keys": keys}

        def extract_keys(self, payload):
            return payload["keys"]

        def set_access_key_status(self, *_args, **_kwargs):
            pytest.fail("must not mutate keys belonging to an unverified RGW identity")

    monkeypatch.setattr(
        access_key_expiration_service.S3UserRgwContextService,
        "admin_for_endpoint",
        staticmethod(lambda _endpoint: Admin()),
    )
    _patch_audit(monkeypatch)

    result = AccessKeyExpirationService(db_session).run_due()

    db_session.refresh(row)
    assert result.retried == 1
    assert row.expiration_state == "retrying"
    assert row.expiration_enforced_at is None
    assert "no longer owns its stored access key" in row.expiration_last_error
    assert calls == ["expiration-user"]
    assert not _FakeAuditService.calls


def test_due_rgw_key_retries_when_ownership_changes_after_status_update(db_session, monkeypatch):
    endpoint = _endpoint(db_session)
    s3_user = _s3_user(db_session, endpoint)
    row = _due_s3_user_row(db_session, s3_user)

    class ChangedOwnerRGWAdmin(_FakeRGWAdmin):
        def get_user(self, uid, *, tenant, allow_not_found):
            payload = super().get_user(uid, tenant=tenant, allow_not_found=allow_not_found)
            if not self.active:
                payload["keys"] = [key for key in payload["keys"] if key["access_key"] != "AK-INTERFACE"]
            return payload

    fake = ChangedOwnerRGWAdmin(db_session)
    _patch_s3_user_keys(monkeypatch, fake)
    _patch_audit(monkeypatch)

    result = AccessKeyExpirationService(db_session).run_due()

    db_session.refresh(row)
    assert result.retried == 1
    assert row.expiration_state == "retrying"
    assert row.expiration_enforced_at is None
    assert "no longer owns its stored access key" in row.expiration_last_error
    assert fake.calls == [
        ("get", "expiration-user"),
        ("set", "expiration-user", "AK-SECONDARY", False),
        ("get", "expiration-user"),
    ]
    assert not _FakeAuditService.calls


def test_enforced_persistence_retries_sqlite_busy_without_repeating_provider_call(
    db_session,
    monkeypatch,
):
    endpoint = _endpoint(db_session)
    s3_user = _s3_user(db_session, endpoint)
    row = _due_s3_user_row(db_session, s3_user)
    fake = _FakeRGWAdmin(db_session, active=True)
    _patch_s3_user_keys(monkeypatch, fake)
    _patch_audit(monkeypatch)

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE manager_access_key_metadata SET expiration_state",
    ) as statements:
        result = AccessKeyExpirationService(db_session).run_due()

    db_session.refresh(row)
    assert result.enforced == 1
    assert row.expiration_state == "enforced"
    assert len(statements) == 2
    assert fake.calls == [
        ("get", "expiration-user"),
        ("set", "expiration-user", "AK-SECONDARY", False),
        ("get", "expiration-user"),
    ]


def test_attempt_commit_failure_rolls_back_before_provider_call(db_session, monkeypatch):
    endpoint = _endpoint(db_session)
    s3_user = _s3_user(db_session, endpoint)
    row = _due_s3_user_row(db_session, s3_user)
    fake = _FakeRGWAdmin(db_session, active=True)
    _patch_s3_user_keys(monkeypatch, fake)

    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            AccessKeyExpirationService(db_session).run_due()

    assert fake.calls == []
    db_session.expire_all()
    persisted = db_session.get(ManagerAccessKeyMetadata, row.id)
    assert persisted is not None
    assert persisted.expiration_state == "scheduled"
    assert persisted.expiration_last_attempt_at is None


def test_already_inactive_key_is_idempotently_enforced(db_session, monkeypatch):
    endpoint = _endpoint(db_session)
    s3_user = _s3_user(db_session, endpoint)
    row = _due_s3_user_row(db_session, s3_user)
    fake = _FakeRGWAdmin(db_session, active=False)
    _patch_s3_user_keys(monkeypatch, fake)
    _patch_audit(monkeypatch)

    result = AccessKeyExpirationService(db_session).run_due()

    db_session.refresh(row)
    assert result.enforced == 1
    assert row.expiration_state == "enforced"
    assert fake.calls == [("get", "expiration-user")]


def test_provider_failure_is_retried_without_marking_key_expired(db_session, monkeypatch):
    endpoint = _endpoint(db_session)
    s3_user = _s3_user(db_session, endpoint)
    row = _due_s3_user_row(db_session, s3_user)
    fake = _FakeRGWAdmin(db_session, failure=ValueError("temporary provider outage"))
    _patch_s3_user_keys(monkeypatch, fake)
    _patch_audit(monkeypatch)

    result = AccessKeyExpirationService(db_session).run_due()

    db_session.refresh(row)
    assert result.retried == 1
    assert row.expiration_state == "retrying"
    assert row.expiration_enforced_at is None
    assert "temporary provider outage" in (row.expiration_last_error or "")


def test_missing_account_credentials_are_typed_as_retryable():
    account = S3Account(
        name="expiration-account-missing-credentials",
        rgw_account_id="80000000000000009",
        rgw_user_uid="80000000000000009-admin",
        rgw_access_key=None,
        rgw_secret_key=None,
    )

    with pytest.raises(
        RetryableExpirationError,
        match="credentials are unavailable",
    ):
        AccessKeyExpirationService._iam_service_for_context(S3ExecutionContext.from_account_root_credentials(account))


def test_expiration_uses_account_credentials_and_iam_client_options(db_session, monkeypatch):
    endpoint = _endpoint(db_session)
    endpoint.region = "test-region"
    endpoint.verify_tls = False
    account = S3Account(
        name="expiration-account-client-options",
        rgw_account_id="80000000000000010",
        rgw_user_uid="80000000000000010-admin",
        rgw_access_key="AK-ROOT",
        rgw_secret_key="SK-ROOT",
        storage_endpoint=endpoint,
    )
    db_session.add(account)
    db_session.flush()
    fake = _FakeIamService()

    def build_iam(access_key, secret_key, *, endpoint, region, verify_tls):
        assert (access_key, secret_key) == ("AK-ROOT", "SK-ROOT")
        assert endpoint == "https://expiration.example.test"
        assert region == "test-region"
        assert verify_tls is False
        return fake

    monkeypatch.setattr(rgw_iam, "RGWIAMService", build_iam)

    context = S3ExecutionContext.from_account_root_credentials(account)
    iam = AccessKeyExpirationService._iam_service_for_context(context)

    assert context.context_kind == "account"
    assert context.id == account.id
    assert iam is fake


def test_s3_user_provider_must_confirm_key_is_inactive(db_session, monkeypatch):
    endpoint = _endpoint(db_session)
    s3_user = _s3_user(db_session, endpoint)
    row = _due_s3_user_row(db_session, s3_user)

    class UnconfirmedRGWAdmin(_FakeRGWAdmin):
        def set_access_key_status(self, uid, access_key, active, *, tenant):
            assert not self.db.in_transaction()
            self.calls.append(("set", uid, access_key, active))

    fake = UnconfirmedRGWAdmin(db_session, active=True)
    _patch_s3_user_keys(monkeypatch, fake)

    result = AccessKeyExpirationService(db_session).run_due()

    db_session.refresh(row)
    assert result.retried == 1
    assert row.expiration_state == "retrying"
    assert "did not confirm the RGW access key as inactive" in row.expiration_last_error


def test_failure_state_commit_failure_restores_session(db_session, monkeypatch):
    endpoint = _endpoint(db_session)
    s3_user = _s3_user(db_session, endpoint)
    row = _due_s3_user_row(db_session, s3_user)
    fake = _FakeRGWAdmin(db_session, failure=ValueError("temporary provider outage"))
    _patch_s3_user_keys(monkeypatch, fake)

    with fail_next_transaction_commit(db_session, occurrence=2):
        with pytest.raises(RuntimeError, match="commit failed"):
            AccessKeyExpirationService(db_session).run_due()

    assert fake.calls == [("get", "expiration-user")]
    db_session.expire_all()
    persisted = db_session.get(ManagerAccessKeyMetadata, row.id)
    assert persisted is not None
    assert persisted.expiration_state == "scheduled"
    assert persisted.expiration_last_attempt_at is not None
    assert persisted.expiration_last_error is None


def test_provider_failure_persists_only_sanitized_error_details(db_session, monkeypatch):
    endpoint = _endpoint(db_session)
    s3_user = _s3_user(db_session, endpoint)
    row = _due_s3_user_row(db_session, s3_user)
    fake = _FakeRGWAdmin(
        db_session,
        failure=ValueError("secret_key=TOPSECRET endpoint=https://private.example.test/admin"),
    )
    _patch_s3_user_keys(monkeypatch, fake)
    _patch_audit(monkeypatch)

    result = AccessKeyExpirationService(db_session).run_due()

    db_session.refresh(row)
    assert result.retried == 1
    assert row.expiration_state == "retrying"
    assert row.expiration_last_error == "secret_key=<redacted> endpoint=<redacted-url>"
    assert "TOPSECRET" not in (row.expiration_last_error or "")
    assert "private.example.test" not in (row.expiration_last_error or "")


def test_interface_key_is_blocked_without_provider_mutation(db_session, monkeypatch):
    endpoint = _endpoint(db_session)
    s3_user = _s3_user(db_session, endpoint)
    row = _due_s3_user_row(db_session, s3_user, access_key_id="AK-INTERFACE")
    fake = _FakeRGWAdmin(db_session, active=True)
    _patch_s3_user_keys(monkeypatch, fake)
    _patch_audit(monkeypatch)

    result = AccessKeyExpirationService(db_session).run_due()

    db_session.refresh(row)
    assert result.blocked == 1
    assert row.expiration_state == "blocked"
    assert "interface" in (row.expiration_last_error or "").lower()
    assert fake.calls == []


def test_missing_provider_key_removes_stale_local_record(db_session, monkeypatch):
    endpoint = _endpoint(db_session)
    s3_user = _s3_user(db_session, endpoint)
    row = _due_s3_user_row(db_session, s3_user)
    row_id = row.id
    fake = _FakeRGWAdmin(db_session, missing=True)
    _patch_s3_user_keys(monkeypatch, fake)
    _patch_audit(monkeypatch)

    result = AccessKeyExpirationService(db_session).run_due()

    assert result.missing == 1
    assert db_session.get(ManagerAccessKeyMetadata, row_id) is None
    assert fake.calls == [("get", "expiration-user")]
    assert not _FakeAuditService.calls


def test_due_iam_key_is_disabled_and_confirmed(db_session, monkeypatch):
    endpoint = _endpoint(db_session)
    account = S3Account(
        name="expiration-account",
        rgw_account_id="80000000000000002",
        rgw_user_uid="80000000000000002-admin",
        rgw_access_key="AK-ROOT",
        rgw_secret_key="SK-ROOT",
        storage_endpoint_id=endpoint.id,
        feature_overrides={"access_key_expiration": False},
    )
    db_session.add(account)
    db_session.flush()
    row = ManagerAccessKeyMetadata(
        account_id=account.id,
        principal_name="alice",
        access_key_id="AK-IAM",
        expires_at=utcnow() - timedelta(minutes=1),
        expiration_state="scheduled",
    )
    db_session.add(row)
    db_session.commit()
    fake = _FakeIamService()
    monkeypatch.setattr(rgw_iam, "RGWIAMService", lambda *_args, **_kwargs: fake)
    _patch_audit(monkeypatch)

    result = AccessKeyExpirationService(db_session).run_due()

    db_session.refresh(row)
    assert result.enforced == 1
    assert row.expiration_state == "enforced"
    assert fake.calls == [
        ("list", "alice"),
        ("set", "alice", "AK-IAM", "Inactive"),
        ("list", "alice"),
    ]


def _due_iam_row(db_session):
    endpoint = _endpoint(db_session)
    account = S3Account(
        name="expiration-account-protected",
        rgw_account_id="80000000000000006",
        rgw_user_uid="80000000000000006-admin",
        rgw_access_key="AK-ROOT",
        rgw_secret_key="SK-ROOT",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(account)
    db_session.flush()
    row = ManagerAccessKeyMetadata(
        account_id=account.id, principal_name="alice", access_key_id="AK-IAM",
        expires_at=utcnow() - timedelta(minutes=1), expiration_state="scheduled",
    )
    db_session.add(row)
    db_session.commit()
    return row


def _add_managed_iam_source(db, account_id, source):
    if source == "revocation":
        db.add(PortalIAMRevocation(account_id=account_id, user_id=999999, iam_user_id="alice-id", iam_username="alice"))
    elif source in {"external", "external_pending", "external_revoked"}:
        space = PortalStorageSpaceMetadata(account_id=account_id, bucket_name="space", visibility="shared")
        db.add(space)
        db.flush()
        db.add(PortalExternalAccessCredential(
            account_id=account_id, storage_space_metadata_id=space.id, bucket_name="space",
            external_email="alice@example.test", permission="read_only", iam_username="alice", access_key_id="AK-IAM",
            status={"external": "Active", "external_pending": "RevocationPending", "external_revoked": "Inactive"}[source],
            revoked_at=utcnow() if source == "external_revoked" else None,
        ))
    else:
        owner = User(email="alice@example.test", hashed_password="x", role="ui_user", is_active=True)
        db.add(owner)
        db.flush()
        if source == "private":
            db.add(ManagedPrivateAccess(
                owner_user_id=owner.id, source_context_type="account", source_context_id=account_id,
                remote_principal_type="iam_user", remote_principal_identifier="alice", iam_username="alice",
                access_key_id="AK-IAM", state="active",
            ))
        else:
            assert source == "portal"
            db.add(AccountIAMUser(account_id=account_id, user_id=owner.id, iam_user_id="alice-id", iam_username="alice"))
    db.commit()


@pytest.mark.parametrize("source", ["private", "portal", "external", "external_pending", "revocation", "external_revoked"])
def test_due_iam_key_respects_managed_principal_protection(db_session, monkeypatch, source):
    row = _due_iam_row(db_session)
    _add_managed_iam_source(db_session, row.account_id, source)
    fake = _FakeIamService()
    monkeypatch.setattr(rgw_iam, "RGWIAMService", lambda *_args, **_kwargs: fake)
    _patch_audit(monkeypatch)

    result = AccessKeyExpirationService(db_session).run_due()

    db_session.refresh(row)
    if source == "external_revoked":
        assert result.enforced == 1
        assert row.expiration_state == "enforced"
        assert fake.status == "Inactive"
    else:
        assert result.blocked == 1
        assert row.expiration_state == "blocked"
        assert row.expiration_last_error == "BucketReef managed IAM access keys cannot be expired"
        assert fake.calls == []
        assert not _FakeAuditService.calls


def test_due_iam_key_is_not_disabled_if_principal_becomes_managed_during_read(db_session, monkeypatch):
    row = _due_iam_row(db_session)
    account_id = row.account_id

    class NewlyManagedIamService(_FakeIamService):
        def list_access_keys(self, user_name):
            assert not db_session.in_transaction()
            with Session(bind=db_session.get_bind()) as concurrent_db:
                _add_managed_iam_source(concurrent_db, account_id, "revocation")
            return super().list_access_keys(user_name)

    fake = NewlyManagedIamService()
    monkeypatch.setattr(rgw_iam, "RGWIAMService", lambda *_args, **_kwargs: fake)
    _patch_audit(monkeypatch)

    result = AccessKeyExpirationService(db_session).run_due()

    db_session.refresh(row)
    assert result.blocked == 1
    assert row.expiration_state == "blocked"
    assert fake.calls == [("list", "alice")]
    assert not _FakeAuditService.calls


def test_renamed_iam_principal_during_provider_read_is_not_disabled(db_session, monkeypatch):
    endpoint = _endpoint(db_session)
    account = S3Account(
        name="expiration-account-renamed",
        rgw_account_id="80000000000000005",
        rgw_user_uid="80000000000000005-admin",
        rgw_access_key="AK-ROOT",
        rgw_secret_key="SK-ROOT",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(account)
    db_session.flush()
    account_id = account.id
    row = ManagerAccessKeyMetadata(
        account_id=account_id,
        principal_name="alice",
        access_key_id="AK-IAM",
        expires_at=utcnow() - timedelta(minutes=1),
        expiration_state="scheduled",
    )
    db_session.add(row)
    db_session.commit()

    class RenamedIamService(_FakeIamService):
        def list_access_keys(self, user_name):
            assert not db_session.in_transaction()
            with Session(bind=db_session.get_bind()) as concurrent_db:
                AccessKeyMetadataService(concurrent_db).rename_iam_principal_metadata(account_id, "alice", "bob")
            return super().list_access_keys(user_name)

    fake = RenamedIamService()
    monkeypatch.setattr(rgw_iam, "RGWIAMService", lambda *_args, **_kwargs: fake)
    _patch_audit(monkeypatch)

    result = AccessKeyExpirationService(db_session).run_due()

    db_session.refresh(row)
    assert result.processed == 0
    assert row.principal_name == "bob"
    assert row.expiration_state == "scheduled"
    assert row.expiration_enforced_at is None
    assert fake.calls == [("list", "alice")]
    assert not _FakeAuditService.calls


def test_missing_iam_provider_key_removes_stale_local_record(db_session, monkeypatch):
    endpoint = _endpoint(db_session)
    account = S3Account(
        name="expiration-account-missing",
        rgw_account_id="80000000000000003",
        rgw_user_uid="80000000000000003-admin",
        rgw_access_key="AK-ROOT",
        rgw_secret_key="SK-ROOT",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(account)
    db_session.flush()
    row = ManagerAccessKeyMetadata(
        account_id=account.id,
        principal_name="alice",
        access_key_id="AK-IAM",
        expires_at=utcnow() - timedelta(minutes=1),
        expiration_state="scheduled",
    )
    db_session.add(row)
    db_session.commit()
    row_id = row.id

    class MissingIamService(_FakeIamService):
        def list_access_keys(self, user_name: str) -> list[AccessKey]:
            self.calls.append(("list", user_name))
            return []

    fake = MissingIamService()
    monkeypatch.setattr(rgw_iam, "RGWIAMService", lambda *_args, **_kwargs: fake)

    result = AccessKeyExpirationService(db_session).run_due()

    assert result.missing == 1
    assert db_session.get(ManagerAccessKeyMetadata, row_id) is None
    assert fake.calls == [("list", "alice")]


def test_iam_provider_must_confirm_key_is_inactive(db_session, monkeypatch):
    endpoint = _endpoint(db_session)
    account = S3Account(
        name="expiration-account-unconfirmed",
        rgw_account_id="80000000000000004",
        rgw_user_uid="80000000000000004-admin",
        rgw_access_key="AK-ROOT",
        rgw_secret_key="SK-ROOT",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(account)
    db_session.flush()
    row = ManagerAccessKeyMetadata(
        account_id=account.id,
        principal_name="alice",
        access_key_id="AK-IAM",
        expires_at=utcnow() - timedelta(minutes=1),
        expiration_state="scheduled",
    )
    db_session.add(row)
    db_session.commit()

    class UnconfirmedIamService(_FakeIamService):
        def update_access_key_status(
            self,
            user_name: str,
            access_key_id: str,
            status: str,
        ) -> None:
            self.calls.append(("set", user_name, access_key_id, status))

    fake = UnconfirmedIamService()
    with pytest.raises(
        RetryableExpirationError,
        match="did not confirm the IAM access key as inactive",
    ):
        AccessKeyExpirationService._ensure_iam_key_inactive(
            fake,
            principal_name="alice",
            access_key_id="AK-IAM",
            before_update=lambda: None,
        )

    fake = UnconfirmedIamService()
    monkeypatch.setattr(rgw_iam, "RGWIAMService", lambda *_args, **_kwargs: fake)

    result = AccessKeyExpirationService(db_session).run_due()

    db_session.refresh(row)
    assert result.retried == 1
    assert row.expiration_state == "retrying"
    assert row.expiration_enforced_at is None
    assert "did not confirm" in (row.expiration_last_error or "")
    assert fake.calls == [
        ("list", "alice"),
        ("set", "alice", "AK-IAM", "Inactive"),
        ("list", "alice"),
    ]

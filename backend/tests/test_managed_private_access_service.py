# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.db import (
    AccountIAMUser,
    AuditLog,
    KeyRotationIntent,
    ManagedPrivateAccess,
    ManagerAccessKeyMetadata,
    S3Account,
    S3Connection,
    S3User,
    StorageEndpoint,
    UiGroup,
    UiGroupS3Account,
    User,
    UserS3Account,
    UserS3Connection,
    UserS3User,
    UserUiGroup,
)
from app.core.domain_enums import ManagerAccountRole, StorageProvider, UserRole
from app.models.iam import AccessKey, IAMGroup, IAMUser
from app.models.app_settings import AppSettings
from app.models.managed_private_access import (
    ManagedIAMPrivateAccessRequest,
)
from app.models.policy import Policy
from app.models.key_rotation import KeyRotationType
from app.models.s3_account import S3AccountUpdate
from app.models.ui_group import UiGroupUpdate
from app.models.user import UserUpdate
from app.models.s3_connection import S3ConnectionUpdate
from app.models.s3_user import S3UserGeneratedKey, S3UserUpdate
from app.routers.dependencies import get_current_account_user
from app.services.managed_private_access_errors import (
    ManagedPrivateAccessConflict,
    ManagedPrivateAccessError,
    ManagedPrivateAccessForbidden,
    ManagedPrivateAccessNotFound,
)
from app.services.managed_private_access_cleanup_service import (
    ManagedPrivateAccessCleanupService,
)
from app.services.managed_private_access_iam_service import ManagedPrivateAccessIAMService
from app.services.managed_private_access_service import ManagedPrivateAccessService
from app.services.managed_private_access_remote_cleanup_service import (
    ManagedPrivateAccessRemoteCleanupService,
)
from app.services.managed_private_access_state_service import ManagedPrivateAccessStateService
from app.services.access_key_expiration_service import AccessKeyExpirationService
from app.utils.time import utcnow
from app.services.key_rotation_service import KeyRotationService
from app.services.native_s3_access_service import NativeS3AccessService
from app.services.s3_account_update_service import S3AccountUpdateService
from app.services.s3_user_rgw_context_service import S3UserRgwContextService
from app.services.s3_user_update_service import S3UserUpdateService
from app.services.ui_groups_service import UiGroupsService
from app.services.user_update_service import UserUpdateService
from tests.s3_connection_factory import custom_endpoint_fields
from tests.storage_endpoint_features import persisted_endpoint_features
from app.services.managed_resource_naming import PORTAL_MANAGED_IAM_GROUP_NAMES
from app.services import app_settings_service
from app.services.s3_connections_service import S3ConnectionsService
from app.services.s3_execution_context import S3ExecutionContext
from tests.db_transaction_test_utils import (
    fail_next_sqlite_statement_with_busy_snapshot,
    fail_next_transaction_commit,
)


class FakeIAM:
    def __init__(self, *, cleanup_fails: bool = False) -> None:
        self.cleanup_fails = cleanup_fails
        self.created_users: list[str] = []
        self.created_keys: list[str] = []
        self.deleted_keys: list[tuple[str, str]] = []
        self.deleted_users: list[str] = []
        self.groups: list[tuple[str, str]] = []
        self.removed_groups: list[tuple[str, str]] = []
        self.attached: list[tuple[str, str]] = []
        self.detached: list[tuple[str, str]] = []
        self.inline: list[tuple[str, str]] = []
        self.deleted_inline: list[tuple[str, str]] = []

    def list_groups(self):
        return [IAMGroup(name="operators")]

    def list_policies(self):
        return [Policy(name="S3ReadOnly", arn="arn:test:readonly")]

    def get_user(self, _name):
        return None

    def create_user(self, name, create_key=False):
        assert create_key is False
        self.created_users.append(name)
        return IAMUser(name=name), None

    def add_user_to_group(self, group, username):
        self.groups.append((group, username))

    def attach_user_policy(self, username, arn):
        self.attached.append((username, arn))

    def put_user_inline_policy(self, username, name, _document):
        self.inline.append((username, name))

    def create_access_key(self, username):
        self.created_keys.append(username)
        return AccessKey(access_key_id="AK-MANAGED", secret_access_key="NEVER-IN-RESPONSE")

    def delete_access_key(self, username, access_key_id):
        if self.cleanup_fails:
            raise RuntimeError("cleanup refused")
        self.deleted_keys.append((username, access_key_id))

    def delete_user_inline_policy(self, username, name):
        self.deleted_inline.append((username, name))

    def detach_user_policy(self, username, arn):
        self.detached.append((username, arn))

    def remove_user_from_group(self, group, username):
        self.removed_groups.append((group, username))

    def delete_user(self, username):
        self.deleted_users.append(username)


@pytest.fixture(autouse=True)
def _enable_manager_features(monkeypatch, db_session):
    from tests.feature_policy_fixtures import enable_manager_features
    settings = enable_manager_features(db_session)
    monkeypatch.setattr(app_settings_service, "load_app_settings_for_db", lambda _db: settings)


def _user(db_session, *, email="owner@example.test"):
    row = User(
        email=email,
        hashed_password="x",
        role=UserRole.UI_SUPERADMIN.value,
        is_active=True,
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def _endpoint(db_session, *, iam=True, admin=False):
    features = ["features:"]
    features.extend(["  iam:", f"    enabled: {'true' if iam else 'false'}"])
    features.extend(["  admin:", f"    enabled: {'true' if admin else 'false'}"])
    endpoint = StorageEndpoint(
        name=f"endpoint-{int(iam)}-{int(admin)}",
        endpoint_url="https://s3.example.test",
        region="us-east-1",
        provider=StorageProvider.CEPH.value,
        admin_access_key="ADMIN-AK" if admin else None,
        admin_secret_key="ADMIN-SK" if admin else None,
        features=persisted_endpoint_features("\n".join(features) + "\n"),
        force_path_style=True,
        verify_tls=True,
    )
    db_session.add(endpoint)
    db_session.commit()
    db_session.refresh(endpoint)
    return endpoint


def _account(db_session, user, endpoint, *, tenant="", user_uid="tenant-a-admin"):
    account = S3Account(
        name="managed-account",
        rgw_account_id="RGW00000000000000001",
        rgw_user_uid=user_uid,
        rgw_tenant=tenant,
        rgw_access_key="ROOT-AK",
        rgw_secret_key="ROOT-SK",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(account)
    db_session.flush()
    db_session.add(
        UserS3Account(
            user_id=user.id,
            account_id=account.id,
            manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
            portal_role=None,
        )
    )
    db_session.commit()
    db_session.refresh(account)
    return account


def _payload(name="Private account access"):
    return ManagedIAMPrivateAccessRequest(
        connection_name=name,
        groups=["operators"],
        managed_policies=["arn:test:readonly"],
        inline_policies=[{"name": "inline-read", "document": {"Statement": []}}],
    )


def _disable_capability_probe(monkeypatch):
    monkeypatch.setattr(
        "app.services.s3_connection_capabilities_service.probe_connection_iam_options",
        lambda *_args: False,
    )


def _connection_context(source: S3Connection) -> S3ExecutionContext:
    return S3ExecutionContext.from_connection(source)


def _account_context(source: S3Account) -> S3ExecutionContext:
    access_key, secret_key = source.effective_rgw_credentials()
    return S3ExecutionContext.from_account(
        source,
        access_key=access_key,
        secret_key=secret_key,
    )


def _provision_test_iam(service, user, account, payload):
    grant = service.db.scalar(sa.select(UserS3Account).where(
        UserS3Account.user_id == user.id, UserS3Account.account_id == account.id,
    ))
    grant.browser_mode = "personal_iam"
    service.db.commit()
    source = service.iam_sources.account_source(user.id, account)
    iam = service.iam.for_context(_account_context(account))
    return service._provision_iam(user, source, iam, payload)


def test_iam_provisioning_never_serializes_or_audits_secret_and_is_idempotent(db_session, monkeypatch):
    user = _user(db_session)
    account = _account(db_session, user, _endpoint(db_session))
    fake = FakeIAM()
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)
    _disable_capability_probe(monkeypatch)

    result = _provision_test_iam(service, user, account, _payload())

    assert result.status == "active"
    assert result.connection.server_managed is True
    assert result.connection.access_key_id != "AK-MANAGED"
    serialized = result.model_dump_json()
    assert "NEVER-IN-RESPONSE" not in serialized
    assert "secret_access_key" not in serialized
    connection = db_session.scalars(
        sa.select(S3Connection).where(S3Connection.id == result.connection.id)
    ).one()
    assert connection.secret_access_key == "NEVER-IN-RESPONSE"
    assert connection.storage_endpoint_id == account.storage_endpoint_id
    assert connection.rgw_user_uid == account.rgw_user_uid
    assert connection.rgw_tenant == account.rgw_tenant
    assert connection.rgw_account_id == account.rgw_account_id
    execution_context = S3ExecutionContext.from_connection(connection)
    assert execution_context.rgw_user_uid == account.rgw_user_uid
    assert execution_context.rgw_tenant == account.rgw_tenant
    assert execution_context.rgw_account_id == account.rgw_account_id
    audits = db_session.scalars(sa.select(AuditLog)).all()
    assert audits
    assert all("NEVER-IN-RESPONSE" not in str(audit.audit_metadata or {}) for audit in audits)
    assert all("AK-MANAGED" not in str(audit.audit_metadata or {}) for audit in audits)
    assert all(audit.context_kind == "account" for audit in audits)
    assert all(audit.context_id == str(account.id) for audit in audits)
    assert all(audit.context_name == account.name for audit in audits)

    assert service.browser_credentials(user, account) == ("AK-MANAGED", "NEVER-IN-RESPONSE")
    assert db_session.scalar(sa.select(ManagedPrivateAccess)).s3_connection_id == result.connection.id
    assert fake.created_users == [f"bkr-private-browser-u{user.id}-a{account.id}"]
    assert fake.created_keys == [f"bkr-private-browser-u{user.id}-a{account.id}"]


def test_iam_provisioning_preserves_tenant_account_identity(db_session, monkeypatch):
    user = _user(db_session, email="tenant-account@example.test")
    account = _account(
        db_session,
        user,
        _endpoint(db_session),
        tenant="customer01",
        user_uid="account-root",
    )
    fake = FakeIAM()
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)
    _disable_capability_probe(monkeypatch)

    result = _provision_test_iam(service, user, account, _payload("Tenant private access"))

    connection = db_session.scalars(
        sa.select(S3Connection).where(S3Connection.id == result.connection.id)
    ).one()
    assert connection.rgw_account_id == account.rgw_account_id
    assert connection.rgw_user_uid == "account-root"
    assert connection.rgw_tenant == "customer01"
    context = S3ExecutionContext.from_connection(connection)
    assert context.rgw_account_id == account.rgw_account_id
    assert context.rgw_user_uid == "account-root"
    assert context.rgw_tenant == "customer01"


@pytest.mark.parametrize(
    ("loses_claim", "succeeds"),
    [(False, True), (True, True), (False, False)],
    ids=["sees-provisioning", "loses-unique-claim", "winner-fails"],
)
def test_concurrent_browser_credentials_share_the_winning_attempt(db_session, monkeypatch, loses_claim, succeeds):
    user = _user(db_session)
    account = _account(db_session, user, _endpoint(db_session))
    grant = db_session.scalar(sa.select(UserS3Account).where(UserS3Account.account_id == account.id))
    grant.browser_mode = "personal_iam"
    db_session.commit()
    user_id, account_id = user.id, account.id
    bind = db_session.get_bind()
    db_session.rollback()

    claimed, release_iam = Event(), Event()

    class PausedIAM(FakeIAM):
        def get_user(self, name):
            claimed.set()
            assert release_iam.wait(10)
            return None if succeeds else IAMUser(name=name)

    fake = PausedIAM()
    _disable_capability_probe(monkeypatch)
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(ManagedPrivateAccessIAMService, "for_context", lambda *_args: fake)

    def provision():
        with Session(bind) as winner_db:
            return ManagedPrivateAccessService(winner_db).browser_credentials(
                winner_db.get(User, user_id), winner_db.get(S3Account, account_id),
            )

    with ThreadPoolExecutor(max_workers=1) as executor:
        def start_winner():
            future = executor.submit(provision)
            assert claimed.wait(10)
            return future

        if loses_claim:
            find_access = service.lifecycle.queries.active_for_source

            def read_empty_slot_then_start_winner(*args):
                nonlocal winner
                existing = find_access(*args)
                if winner is None:
                    assert existing is None
                    winner = start_winner()
                return existing

            winner = None
            monkeypatch.setattr(service.lifecycle.queries, "active_for_source", read_empty_slot_then_start_winner)
        else:
            winner = start_winner()

        def complete_winner_during_wait(_delay):
            release_iam.set()
            if succeeds:
                assert winner.result(timeout=10) == ("AK-MANAGED", "NEVER-IN-RESPONSE")
            else:
                with pytest.raises(ManagedPrivateAccessConflict, match="already exists"):
                    winner.result(timeout=10)

        monkeypatch.setattr("app.services.managed_private_access_service.sleep", complete_winner_during_wait)
        try:
            if succeeds:
                assert service.browser_credentials(user, account) == ("AK-MANAGED", "NEVER-IN-RESPONSE")
            else:
                with pytest.raises(ManagedPrivateAccessConflict, match="credentials are unavailable"):
                    service.browser_credentials(user, account)
            assert release_iam.is_set()
        finally:
            release_iam.set()

    managed = db_session.scalars(sa.select(ManagedPrivateAccess)).one()
    if succeeds:
        assert managed.state == "active"
        assert managed.connection is not None
        assert fake.created_keys == [f"bkr-private-browser-u{user_id}-a{account_id}"]
    else:
        assert managed.state == "failed"
        assert managed.connection is None
        assert fake.created_keys == []


def test_browser_provisioning_wait_is_bounded(db_session, monkeypatch):
    user = _user(db_session)
    account = _account(db_session, user, _endpoint(db_session))
    grant = db_session.scalar(sa.select(UserS3Account).where(UserS3Account.account_id == account.id))
    grant.browser_mode = "personal_iam"
    db_session.commit()
    service = ManagedPrivateAccessService(db_session)
    source = service.iam_sources.account_source(user.id, account)
    service.lifecycle.state.claim(user, source)

    monkeypatch.setattr("app.services.managed_private_access_service.BROWSER_PROVISIONING_WAIT_SECONDS", 0)
    with pytest.raises(ManagedPrivateAccessConflict, match="still in progress"):
        service.browser_credentials(user, account)

    assert db_session.scalars(sa.select(ManagedPrivateAccess)).one().state == "provisioning"


def test_profile_lists_owned_managed_access_with_private_connections_disabled(db_session, client, monkeypatch):
    user = _user(db_session)
    other = _user(db_session, email="other@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    service = ManagedPrivateAccessService(db_session)
    fake = FakeIAM()
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)
    _disable_capability_probe(monkeypatch)
    result = _provision_test_iam(service, user, account, _payload())
    settings = app_settings_service.load_app_settings_for_db(db_session)
    settings.general.private_s3_connections_enabled = False
    route = "/api/connections/managed-access"

    assert client.get(route).status_code == 401
    overrides = client.app.dependency_overrides
    monkeypatch.setitem(overrides, get_current_account_user, lambda: user)
    response = client.get(route)
    assert response.status_code == 200
    assert response.json() == [{
        "id": result.provisioning_id,
        "resource_kind": "account",
        "resource_id": account.id,
        "resource_name": account.name,
        "mode": "personal_iam",
        "state": "active",
        "browser_available": True,
    }]
    assert client.get("/api/connections").status_code == 403
    assert client.delete(f"{route}/{result.provisioning_id}/self-service").status_code in {404, 405}

    monkeypatch.setitem(overrides, get_current_account_user, lambda: other)
    assert client.get(route).json() == []


@pytest.fixture
def personal_iam(db_session, monkeypatch):
    class PersonalIAM(FakeIAM):
        def delete_access_key(self, username, access_key_id):
            assert not db_session.in_transaction()
            return super().delete_access_key(username, access_key_id)

        def create_access_key(self, username):
            if self.created_keys:
                assert not db_session.in_transaction()
                self.created_keys.append(username)
                return AccessKey(access_key_id="REPLACEMENT", secret_access_key="NEW-SECRET")
            return super().create_access_key(username)

    fake = PersonalIAM()
    monkeypatch.setattr(ManagedPrivateAccessIAMService, "for_context", lambda *_args: fake)
    _disable_capability_probe(monkeypatch)
    return fake


def _browser_account(db):
    user = _user(db)
    account = _account(db, user, _endpoint(db))
    grant = db.scalar(sa.select(UserS3Account))
    grant.browser_mode = "personal_iam"
    db.commit()
    ManagedPrivateAccessService(db).browser_credentials(user, account)
    return user, account, db.scalars(sa.select(ManagedPrivateAccess)).one()


def test_manager_personal_iam_key_deletion_is_protected(db_session, personal_iam, monkeypatch):
    from fastapi import HTTPException
    from app.routers.manager import iam_users

    user, account, access = _browser_account(db_session)
    username = access.iam_username
    context = S3ExecutionContext.from_account(account)
    monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _: pytest.fail("IAM must not be called"))
    audit = SimpleNamespace(record_action=lambda **_: pytest.fail("Unexpected audit"))
    with pytest.raises(HTTPException) as exc:
        iam_users.delete_access_key(username, "AK-MANAGED", context, user, audit, db_session)
    assert exc.value.status_code == 409
    db_session.refresh(access)
    assert access.access_key_id == "AK-MANAGED"
    assert access.connection.is_active and not access.connection.remediation_required
    assert not personal_iam.deleted_keys
    assert db_session.scalar(sa.select(UserS3Account)).browser_mode == "personal_iam"


def test_manager_personal_iam_key_list_distinguishes_direct_key_and_principal(db_session, personal_iam, monkeypatch):
    from app.routers.manager import iam_users

    user, account, access = _browser_account(db_session)
    context = S3ExecutionContext.from_account(account)
    service = SimpleNamespace(list_access_keys=lambda _: [
        AccessKey(access_key_id=access.access_key_id),
        AccessKey(access_key_id="AK-ADDITIONAL"),
        AccessKey(access_key_id="AK-ADDITIONAL-2"),
    ])
    monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _: service)

    keys = iam_users.list_access_keys(access.iam_username, context, user, db_session)

    assert [key.is_private_access_managed for key in keys] == [True, False, False]
    assert [key.managed_connection_id for key in keys] == [access.s3_connection_id, None, None]
    assert [key.management_source for key in keys] == ["private_access"] * 3
    assert [key.management_owner for key in keys] == [user.full_name or user.email] * 3


def test_manager_personal_user_identity_and_status_are_protected(db_session, personal_iam, monkeypatch):
    from fastapi import HTTPException
    from app.models.access_key_metadata import AccessKeyStatusChange
    from app.models.iam import IAMUserUpdate
    from app.routers.manager import iam_users

    user, account, access = _browser_account(db_session)
    name = access.iam_username
    context = S3ExecutionContext.from_account(account)
    monkeypatch.setattr(iam_users, "get_iam_service_for_context", lambda _: personal_iam)
    audit = SimpleNamespace(record_action=lambda **_: pytest.fail("Unexpected audit"))
    for operation, args in [
        (iam_users.update_user, (name, IAMUserUpdate(name="renamed-personal-user"))),
        (iam_users.update_user, (name, IAMUserUpdate(path="/new/"))),
        (iam_users.update_access_key_status, (name, "AK-MANAGED", AccessKeyStatusChange(active=False))),
        (iam_users.delete_user, (name,)),
    ]:
        with pytest.raises(HTTPException) as exc:
            operation(*args, context, user, audit, db_session)
        assert exc.value.status_code == 409
    db_session.refresh(access)
    assert access.iam_username == name and access.access_key_id == "AK-MANAGED"
    assert access.connection.is_active and not access.connection.remediation_required
    assert not personal_iam.deleted_users and not personal_iam.deleted_keys


@pytest.mark.parametrize("key_id", ["AK-MANAGED", "AK-ADDITIONAL"])
def test_browser_iam_scheduled_expiration_is_blocked(db_session, personal_iam, monkeypatch, key_id):
    _user, account, access = _browser_account(db_session)
    row = ManagerAccessKeyMetadata(
        account_id=account.id, principal_name=access.iam_username, access_key_id=key_id,
        expires_at=utcnow() - timedelta(minutes=1), expiration_state="scheduled",
    )
    db_session.add(row)
    db_session.commit()
    monkeypatch.setattr(AccessKeyExpirationService, "_iam_service_for_context", lambda *_: pytest.fail("IAM must not be called"))
    result = AccessKeyExpirationService(db_session).run_due()
    db_session.refresh(row)
    assert result.blocked == 1 and row.expiration_state == "blocked"
    assert not personal_iam.deleted_keys
    assert access.connection.is_active


def test_last_direct_grant_retires_key_and_reissues_only_on_use(db_session, personal_iam):
    user, account, access = _browser_account(db_session)
    update = S3AccountUpdateService(db_session)
    update.metrics.get_quota_bytes = lambda *_: (None, None)
    grant = dict(user_id=user.id, manager_role="account_administrator", portal_role=None,
                 allow_manager_browser_data_access=True)
    update.update_account(account.id, S3AccountUpdate(user_links=[grant]))
    assert not personal_iam.deleted_keys  # omitted Browser grant is unchanged
    update.update_account(account.id, S3AccountUpdate(user_links=[dict(grant, browser_mode=None)]))
    db_session.refresh(access)
    assert personal_iam.deleted_keys == [(access.iam_username, "AK-MANAGED")]
    assert access.key_state == "revoked" and not access.created_access_key
    assert access.access_key_id is None and not access.connection.secret_access_key
    assert not access.connection.is_active
    assert access.iam_inline_policy_names == ["BucketReefPersonalBrowserAccess"]
    assert NativeS3AccessService(db_session).list(user)[0].state == "retained"
    targets, _, _ = KeyRotationService(db_session)._rotation_targets(
        account.storage_endpoint, KeyRotationType.MANAGED_PRIVATE_ACCESS,
    )
    assert targets == []
    with pytest.raises(ManagedPrivateAccessForbidden):
        ManagedPrivateAccessService(db_session).browser_credentials(user, account)
    update.update_account(account.id, S3AccountUpdate(user_links=[dict(grant, browser_mode="personal_iam")]))
    assert len(personal_iam.created_keys) == 1
    assert NativeS3AccessService(db_session).list(user)[0].state == "pending"
    service = ManagedPrivateAccessService(db_session)
    for _ in range(2):
        assert service.browser_credentials(user, account) == ("REPLACEMENT", "NEW-SECRET")
    assert len(personal_iam.created_keys) == 2
    assert len(personal_iam.created_users) == len(personal_iam.inline) == 1
    assert not personal_iam.deleted_users
    assert access.connection.is_active and access.connection.access_key_id == access.access_key_id == "REPLACEMENT"
    assert db_session.scalars(sa.select(ManagedPrivateAccess)).one().id == access.id


@pytest.mark.parametrize("withdraw", ["membership", "group_grant", "member_list", "delete_group"])
def test_group_protects_personal_key_until_last_link_disappears(db_session, personal_iam, withdraw):
    user, account, access = _browser_account(db_session)
    group = UiGroup(name="Browser")
    db_session.add(group)
    db_session.flush()
    db_session.add(UiGroupS3Account(group_id=group.id, account_id=account.id, browser_mode="personal_iam"))
    if withdraw != "membership":
        db_session.add(UserUiGroup(user_id=user.id, group_id=group.id))
    db_session.commit()
    users = UserUpdateService(db_session)
    # A single edit can transfer a direct grant to a group.
    edit = UserUpdate(account_links=[], group_ids=[group.id]) if withdraw == "membership" else UserUpdate(account_links=[])
    users.update_user(user.id, edit)
    assert not personal_iam.deleted_keys
    groups = UiGroupsService(db_session)
    if withdraw == "membership":
        users.update_user(user.id, UserUpdate(group_ids=[]))
    elif withdraw == "group_grant":
        groups.update_group(group.id, UiGroupUpdate(account_links=[]))
    elif withdraw == "member_list":
        groups.update_group(group.id, UiGroupUpdate(user_ids=[]))
    else:
        groups.delete_group(group.id)
    assert personal_iam.deleted_keys == [(access.iam_username, "AK-MANAGED")]
    assert not personal_iam.deleted_users


def test_removing_all_users_grant_retires_key_even_when_owner_is_suspended(db_session, personal_iam):
    user, account, access = _browser_account(db_session)
    group = UiGroup(name="All users", system_key="all_users")
    db_session.add(group)
    db_session.flush()
    db_session.add(UiGroupS3Account(group_id=group.id, account_id=account.id, browser_mode="personal_iam"))
    db_session.commit()
    UserUpdateService(db_session).update_user(user.id, UserUpdate(account_links=[], is_active=False))
    assert not personal_iam.deleted_keys
    UiGroupsService(db_session).update_group(group.id, UiGroupUpdate(account_links=[]))
    assert personal_iam.deleted_keys == [(access.iam_username, "AK-MANAGED")]


def test_last_user_link_retries_only_the_remote_deletion(db_session, personal_iam):
    user, account, access = _browser_account(db_session)
    personal_iam.cleanup_fails = True
    UserUpdateService(db_session).update_user(user.id, UserUpdate(account_links=[]))
    db_session.refresh(access)
    assert access.key_state == "revoking" and not access.connection.is_active
    assert not access.connection.secret_access_key
    with pytest.raises(ManagedPrivateAccessForbidden):
        ManagedPrivateAccessService(db_session).browser_credentials(user, account)
    personal_iam.cleanup_fails = False
    for _ in range(2):
        AccessKeyExpirationService(db_session).run_due()
    assert personal_iam.deleted_keys == [(access.iam_username, "AK-MANAGED")]
    assert not personal_iam.deleted_users
    assert access.key_state == "revoked"
    events = db_session.scalars(sa.select(AuditLog).where(
        AuditLog.action == "managed_private_access.key.revoke",
    ).order_by(AuditLog.id)).all()
    assert [event.status for event in events] == ["failure", "success"]
    assert [event.audit_metadata["key_state"] for event in events] == ["revoking", "revoked"]
    assert all(event.audit_metadata["owner_user_id"] == user.id for event in events)
    assert all("NEVER-IN-RESPONSE" not in str(event.audit_metadata) for event in events)


def test_withdrawal_rollback_and_rotation_never_delete_a_key(db_session, personal_iam):
    user, account, access = _browser_account(db_session)
    with fail_next_transaction_commit(db_session), pytest.raises(RuntimeError, match="commit failed"):
        UserUpdateService(db_session).update_user(user.id, UserUpdate(account_links=[]))
    db_session.refresh(access)
    assert access.key_state is None and access.connection.secret_access_key
    db_session.add(KeyRotationIntent(
        endpoint_id=account.storage_endpoint_id, key_type="managed_private_access",
        target_id=access.id, rgw_uid=access.iam_username, rgw_endpoint="https://s3.example.test",
        old_access_key=access.access_key_id, new_access_key="NEXT", new_secret_key="NEXT-SECRET",
    ))
    db_session.commit()
    with pytest.raises(ManagedPrivateAccessConflict, match="rotation"):
        UserUpdateService(db_session).update_user(user.id, UserUpdate(account_links=[]))
    assert db_session.scalar(sa.select(UserS3Account)).browser_mode == "personal_iam"
    assert not personal_iam.deleted_keys


def test_reissue_commit_failure_compensates_only_new_key(db_session, personal_iam):
    user, account, access = _browser_account(db_session)
    UserUpdateService(db_session).update_user(user.id, UserUpdate(account_links=[]))
    db_session.add(UserS3Account(user_id=user.id, account_id=account.id, browser_mode="personal_iam"))
    db_session.commit()
    with fail_next_transaction_commit(db_session, occurrence=2), pytest.raises(ManagedPrivateAccessConflict):
        ManagedPrivateAccessService(db_session).browser_credentials(user, account)
    db_session.refresh(access)
    assert access.key_state == "revoked" and not access.connection.secret_access_key
    assert [key for _, key in personal_iam.deleted_keys] == ["AK-MANAGED", "REPLACEMENT"]
    assert not personal_iam.deleted_users
    assert access.iam_inline_policy_names == ["BucketReefPersonalBrowserAccess"]


def test_withdraw_while_browser_is_creating_first_key(db_session, personal_iam, monkeypatch):
    user = _user(db_session)
    account = _account(db_session, user, _endpoint(db_session))
    db_session.scalar(sa.select(UserS3Account)).browser_mode = "personal_iam"
    db_session.commit()
    user_id = user.id
    original = personal_iam.create_access_key

    def withdraw_then_return_key(name):
        with Session(db_session.get_bind()) as other:
            UserUpdateService(other).update_user(user_id, UserUpdate(account_links=[]))
        return original(name)

    monkeypatch.setattr(personal_iam, "create_access_key", withdraw_then_return_key)
    with pytest.raises((ManagedPrivateAccessConflict, ManagedPrivateAccessForbidden)):
        ManagedPrivateAccessService(db_session).browser_credentials(user, account)
    assert [key for _, key in personal_iam.deleted_keys] == ["AK-MANAGED"]
    assert not personal_iam.deleted_users
    assert db_session.scalar(sa.select(ManagedPrivateAccess)).key_state == "revoked"


def test_personal_rgw_user_key_preserves_technical_and_foreign_keys(db_session, monkeypatch):
    user = _user(db_session)
    endpoint = _endpoint(db_session, iam=False, admin=True)
    resource = S3User(
        name="Native RGW", rgw_user_uid="storage", rgw_tenant="customer01",
        rgw_access_key="TECHNICAL", rgw_secret_key="TECHNICAL-SECRET", storage_endpoint_id=endpoint.id,
    )
    db_session.add(resource)
    db_session.flush()
    db_session.add(UserS3User(user_id=user.id, s3_user_id=resource.id, manager_access=False, browser_mode="personal_key"))
    db_session.commit()
    _disable_capability_probe(monkeypatch)
    keys = ["TECHNICAL", "FOREIGN"]
    issued = iter(["FIRST", "SECOND"])
    reads = []

    class Admin:
        def get_user(self, uid, *, tenant, allow_not_found):
            assert not db_session.in_transaction()
            assert (uid, tenant) == ("storage", "customer01")
            if allow_not_found:
                reads.append(uid)
            return {"user_id": uid, "tenant": tenant, "keys": [
                {"access_key": key, "secret_key": key + "-SECRET"} for key in keys
            ]}

        def extract_keys(self, payload):
            return payload["keys"]

        def create_access_key(self, uid, *, tenant):
            keys.append(next(issued))
            return self.get_user(uid, tenant=tenant, allow_not_found=False)

        def delete_access_key(self, uid, key, *, tenant):
            assert not db_session.in_transaction()
            assert (uid, tenant, key) == ("storage", "customer01", "FIRST")
            keys.remove(key)

    monkeypatch.setattr(S3UserRgwContextService, "admin_for_context", lambda *_: Admin())
    service = ManagedPrivateAccessService(db_session)
    assert service.browser_credentials(user, resource) == ("FIRST", "FIRST-SECRET")
    assert reads == ["storage"]
    update = S3UserUpdateService(db_session)
    reads.clear()
    update.update_user(resource.id, S3UserUpdate(user_links=[]))
    assert reads == ["storage"]
    assert keys == ["TECHNICAL", "FOREIGN"]
    update.update_user(resource.id, S3UserUpdate(user_links=[dict(
        user_id=user.id, manager_access=False, allow_manager_browser_data_access=False, browser_mode="personal_key",
    )]))
    reads.clear()
    assert service.browser_credentials(user, resource) == ("SECOND", "SECOND-SECRET")
    assert reads == ["storage"]
    assert keys == ["TECHNICAL", "FOREIGN", "SECOND"]


def test_manager_rgw_personal_key_deletion_preserves_grant_and_technical_key(db_session, monkeypatch):
    from fastapi import HTTPException
    from app.routers.manager import ceph_keys

    user = _user(db_session)
    resource = S3User(
        name="Native RGW", rgw_user_uid="storage", rgw_tenant="customer01",
        rgw_access_key="TECHNICAL", rgw_secret_key="TECHNICAL-SECRET",
        storage_endpoint_id=_endpoint(db_session, iam=False, admin=True).id,
    )
    db_session.add(resource)
    db_session.flush()
    db_session.add(UserS3User(user_id=user.id, s3_user_id=resource.id, manager_access=True, browser_mode="personal_key"))
    db_session.commit()
    _disable_capability_probe(monkeypatch)
    keys = ["TECHNICAL", "FOREIGN"]

    class Admin:
        def get_user(self, uid, *, tenant, allow_not_found):
            assert (uid, tenant) == ("storage", "customer01")
            return {"user_id": uid, "tenant": tenant, "keys": [
                {"access_key": key, "secret_key": key + "-SECRET"} for key in keys
            ]}

        def extract_keys(self, payload):
            return payload["keys"]

        def create_access_key(self, uid, *, tenant):
            keys.append("PERSONAL")
            return self.get_user(uid, tenant=tenant, allow_not_found=False)

        def delete_access_key(self, uid, key, *, tenant):
            assert (uid, tenant, key) == ("storage", "customer01", "PERSONAL")
            keys.remove(key)

    monkeypatch.setattr(S3UserRgwContextService, "admin_for_context", lambda *_: Admin())
    service = ManagedPrivateAccessService(db_session)
    assert service.browser_credentials(user, resource) == ("PERSONAL", "PERSONAL-SECRET")
    context = S3ExecutionContext.from_s3_user(resource)
    audit = SimpleNamespace(record_action=lambda **_kwargs: None)
    listed = {key.access_key_id: key for key in ceph_keys.list_ceph_access_keys(context, user, db_session)}
    assert listed["PERSONAL"].management_source == "private_access"
    assert listed["PERSONAL"].management_owner == user.email
    assert listed["TECHNICAL"].is_ui_managed
    with pytest.raises(HTTPException):
        ceph_keys.delete_ceph_access_key("TECHNICAL", context, user, audit, db_session)
    from app.models.access_key_metadata import AccessKeyMetadataInput, AccessKeyStatusChange
    for operation, args in [
        (ceph_keys.delete_ceph_access_key, ("PERSONAL",)),
        (ceph_keys.update_ceph_access_key_status, ("PERSONAL", AccessKeyStatusChange(active=False))),
        (ceph_keys.update_ceph_access_key_metadata, ("PERSONAL", AccessKeyMetadataInput(expires_at=None))),
    ]:
        with pytest.raises(HTTPException) as exc:
            operation(*args, context, user, audit, db_session)
        assert exc.value.status_code == 409
    access = db_session.scalar(sa.select(ManagedPrivateAccess))
    assert keys == ["TECHNICAL", "FOREIGN", "PERSONAL"]
    assert access.connection.server_managed and access.connection.is_active
    assert not access.connection.remediation_required
    assert db_session.scalar(sa.select(UserS3User)).browser_mode == "personal_key"
    assert service.browser_credentials(user, resource) == ("PERSONAL", "PERSONAL-SECRET")
    row = ManagerAccessKeyMetadata(
        s3_user_id=resource.id, access_key_id="PERSONAL", expires_at=utcnow() - timedelta(minutes=1),
        expiration_state="scheduled",
    )
    db_session.add(row)
    db_session.commit()
    monkeypatch.setattr(S3UserRgwContextService, "admin_for_endpoint", lambda *_: pytest.fail("RGW must not be called"))
    result = AccessKeyExpirationService(db_session).run_due()
    db_session.refresh(row)
    assert result.blocked == 1 and row.expiration_state == "blocked"
    assert access.connection.is_active



@pytest.mark.parametrize("grant_origin", ["direct", "all_users_suspended"])
def test_explicit_cleanup_refuses_retained_access_with_a_suspended_grant(
    db_session, monkeypatch, personal_iam, grant_origin,
):
    user = _user(db_session)
    actor = _user(db_session, email="cleanup-admin@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    fake = personal_iam
    service = ManagedPrivateAccessService(db_session)
    result = _provision_test_iam(service, user, account, _payload())
    UserUpdateService(db_session).update_user(user.id, UserUpdate(account_links=[]))
    if grant_origin == "direct":
        account_link = UserS3Account(user_id=user.id, account_id=account.id, browser_mode="personal_iam")
    else:
        group = UiGroup(name="All users", system_key="all_users")
        db_session.add(group)
        db_session.flush()
        account_link = UiGroupS3Account(group_id=group.id, account_id=account.id, browser_mode="personal_iam")
        user.is_active = False
    db_session.add(account_link)
    db_session.commit()
    settings = AppSettings()
    settings.general.browser_root_enabled = False
    monkeypatch.setattr(app_settings_service, "load_app_settings_for_db", lambda _db: settings)

    with pytest.raises(ManagedPrivateAccessConflict, match="direct and inherited"):
        service.cleanup.delete_unused_native_access(user=user, provisioning_id=result.provisioning_id, actor=actor)
    assert len(fake.deleted_keys) == 1 and not fake.deleted_users
    assert db_session.get(ManagedPrivateAccess, result.provisioning_id).state == "active"

    db_session.delete(account_link)
    db_session.commit()
    service.cleanup.delete_unused_native_access(user=user, provisioning_id=result.provisioning_id, actor=actor)
    assert len(fake.deleted_keys) == 1
    assert fake.deleted_users == [f"bkr-private-browser-u{user.id}-a{account.id}"]
    assert db_session.get(ManagedPrivateAccess, result.provisioning_id) is None


def test_internal_cleanup_uses_persisted_account_after_owner_access_is_revoked(
    db_session,
    monkeypatch,
):
    user = _user(db_session, email="cleanup-revoked@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    provisioning = ManagedPrivateAccess(
        owner_user_id=user.id,
        source_context_type="account",
        source_context_id=account.id,
        remote_principal_type="iam_user",
        remote_principal_identifier="managed-user",
        iam_username="managed-user",
        state="cleanup_pending",
    )
    db_session.add(provisioning)
    db_session.execute(
        sa.delete(UserS3Account).where(
            UserS3Account.user_id == user.id,
            UserS3Account.account_id == account.id,
        )
    )
    db_session.commit()

    fake = FakeIAM()
    iam = ManagedPrivateAccessIAMService(db_session)
    cleanup_contexts: list[S3ExecutionContext] = []

    def _fake_for_context(context: S3ExecutionContext):
        cleanup_contexts.append(context)
        return fake

    monkeypatch.setattr(iam, "for_context", _fake_for_context)

    with pytest.raises(ManagedPrivateAccessForbidden, match="Account access was revoked"):
        iam.for_source(provisioning, user)

    assert iam.for_cleanup_source(provisioning) is fake
    assert len(cleanup_contexts) == 1
    cleanup_context = cleanup_contexts[0]
    assert cleanup_context.context_kind == "account"
    assert cleanup_context.id == account.id
    assert cleanup_context.effective_rgw_credentials() == ("ROOT-AK", "ROOT-SK")


@pytest.mark.parametrize("source_type,expected_options", [
    ("custom_aws", ("https://iam.amazonaws.com", "us-east-1", False)),
    ("custom_ceph", ("https://custom.example.test", "eu-west-1", False)),
    ("attached_ceph", ("https://iam.example.test", "us-east-1", True)),
    ("attached_disabled", (None, "us-east-1", True)),
])
def test_connection_iam_source_and_cleanup_use_same_client_options(
    db_session, monkeypatch, source_type, expected_options,
):
    user = _user(db_session)
    if source_type.startswith("attached"):
        endpoint = _endpoint(db_session, iam=source_type == "attached_ceph")
        if source_type == "attached_ceph":
            endpoint.features = persisted_endpoint_features(
                "features:\n  iam:\n    enabled: true\n    endpoint: https://iam.example.test\n"
            )
        endpoint_fields = {"storage_endpoint_id": endpoint.id}
    else:
        endpoint_fields = custom_endpoint_fields(
            "https://custom.example.test", region="eu-west-1", verify_tls=False,
            provider="aws" if source_type == "custom_aws" else "ceph",
        )
    connection = S3Connection(
        created_by_user_id=user.id,
        name="source connection",
        access_manager=True,
        access_key_id="SOURCE-AK",
        secret_access_key="SOURCE-SK",
        **endpoint_fields,
    )
    db_session.add(connection)
    db_session.flush()
    provisioning = ManagedPrivateAccess(
        owner_user_id=user.id,
        source_context_type="connection",
        source_context_id=connection.id,
        remote_principal_type="iam_user",
        remote_principal_identifier="managed-user",
        state="cleanup_pending",
    )
    db_session.add(provisioning)
    db_session.commit()

    fake = FakeIAM()
    calls = []

    def create_client(access_key, secret_key, *, endpoint, region, verify_tls):
        calls.append((access_key, secret_key, endpoint, region, verify_tls))
        return fake

    monkeypatch.setattr("app.services.rgw_iam.RGWIAMService", create_client)
    iam = ManagedPrivateAccessIAMService(db_session)
    assert iam.for_source(provisioning, user) is fake
    assert iam.for_cleanup_source(provisioning) is fake

    connection.access_manager = False
    db_session.commit()
    with pytest.raises(ManagedPrivateAccessForbidden, match="Source connection access was revoked"):
        iam.for_source(provisioning, user)
    assert iam.for_cleanup_source(provisioning) is fake
    assert calls == [("SOURCE-AK", "SOURCE-SK", *expected_options)] * 3


def test_remote_cleanup_skips_iam_resolution_after_all_checkpoints_are_cleared(
    db_session,
):
    user = _user(db_session, email="cleanup-complete@example.test")
    provisioning = ManagedPrivateAccess(
        owner_user_id=user.id,
        source_context_type="account",
        source_context_id=9999,
        remote_principal_type="iam_user",
        remote_principal_identifier="already-removed",
        iam_username="already-removed",
        access_key_id=None,
        state="cleanup_pending",
        iam_groups=[],
        iam_managed_policies=[],
        iam_inline_policy_names=[],
        created_remote_principal=False,
        created_access_key=False,
    )
    db_session.add(provisioning)
    db_session.commit()

    class UnexpectedIAMResolution:
        def for_source(self, *_args, **_kwargs):
            raise AssertionError("IAM source should not be resolved")

        def for_cleanup_source(self, *_args, **_kwargs):
            raise AssertionError("cleanup IAM source should not be resolved")

    ManagedPrivateAccessRemoteCleanupService(
        db_session,
        iam=UnexpectedIAMResolution(),
    ).cleanup(
        provisioning,
        user=user,
        use_persisted_source=True,
    )


def test_iam_provisioning_never_reuses_portal_identity(db_session, monkeypatch):
    user = _user(db_session, email="portal-distinct@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    portal = AccountIAMUser(
        user_id=user.id,
        account_id=account.id,
        iam_user_id="portal-principal-id",
        iam_username="portal-u-existing",
        active_access_key="PORTAL-AK",
        active_secret_key="PORTAL-SK",
    )
    db_session.add(portal)
    db_session.commit()
    fake = FakeIAM()
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)
    _disable_capability_probe(monkeypatch)

    result = _provision_test_iam(service, user, account, _payload())

    provisioning = db_session.scalars(
        sa.select(ManagedPrivateAccess).where(ManagedPrivateAccess.s3_connection_id == result.connection.id)
    ).one()
    assert provisioning.iam_username == f"bkr-private-browser-u{user.id}-a{account.id}"
    assert not provisioning.iam_username.startswith("portal-")
    assert provisioning.remote_principal_identifier != portal.iam_user_id
    assert portal.active_access_key == "PORTAL-AK"


def test_new_browser_grant_keeps_converted_manager_connection_and_iam_user(db_session, monkeypatch):
    user = _user(db_session, email="converted-manager@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    old_username = f"bkr-private-u{user.id}-acc{account.id}"
    # A converted private connection can even have the new default display name.
    old_connection = S3Connection(
        created_by_user_id=user.id,
        storage_endpoint_id=account.storage_endpoint_id,
        name=f"Browser · {account.name} (account {account.id})",
        access_manager=True,
        access_browser=True,
        access_key_id="OLD-AK",
        secret_access_key="OLD-SECRET",
        server_managed=False,
        is_shared=False,
        is_active=True,
    )
    db_session.add(old_connection)
    grant = db_session.scalar(sa.select(UserS3Account))
    grant.browser_mode = "personal_iam"
    db_session.commit()
    fake = FakeIAM()
    fake.get_user = lambda name: IAMUser(name=name) if name == old_username else None
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)
    _disable_capability_probe(monkeypatch)

    assert service.browser_credentials(user, account) == ("AK-MANAGED", "NEVER-IN-RESPONSE")
    db_session.refresh(old_connection)
    provisioning = db_session.scalar(sa.select(ManagedPrivateAccess))
    assert provisioning.iam_username == f"bkr-private-browser-u{user.id}-a{account.id}"
    assert provisioning.connection.name != old_connection.name
    assert provisioning.connection.server_managed
    assert old_connection.access_key_id == "OLD-AK"
    assert old_connection.secret_access_key == "OLD-SECRET"
    assert old_connection.access_manager and old_connection.access_browser
    assert not old_connection.server_managed
    assert fake.created_users == [provisioning.iam_username]
    assert not fake.deleted_keys and not fake.deleted_users


def test_existing_untracked_deterministic_iam_user_is_never_adopted(db_session, monkeypatch):
    user = _user(db_session, email="remote-conflict@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    fake = FakeIAM()
    fake.get_user = lambda name: IAMUser(name=name)
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)

    with pytest.raises(ManagedPrivateAccessConflict, match="already exists"):
        _provision_test_iam(service, user, account, _payload())

    provisioning = db_session.scalars(sa.select(ManagedPrivateAccess)).one()
    assert provisioning.state == "failed"
    assert fake.created_users == []
    assert fake.created_keys == []


def test_claim_constraint_rejects_concurrent_active_source(db_session):
    user = _user(db_session, email="concurrent@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    service = ManagedPrivateAccessService(db_session)
    source = service.iam_sources.account_source(user.id, account)
    state = ManagedPrivateAccessStateService(db_session)

    state.claim(user, source)
    with pytest.raises(ManagedPrivateAccessConflict, match="already exists"):
        state.claim(user, source)


def test_managed_private_access_claim_retries_sqlite_busy(db_session):
    user = _user(db_session, email="claim-busy@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    source = ManagedPrivateAccessService(db_session).iam_sources.account_source(user.id, account)
    state = ManagedPrivateAccessStateService(db_session)
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "INSERT INTO managed_private_accesses",
    ) as statements:
        provisioning = state.claim(user, source)

    assert len(statements) == 2
    assert provisioning.state == "provisioning"
    assert db_session.scalar(sa.select(sa.func.count()).select_from(ManagedPrivateAccess)) == 1


def test_managed_private_access_claim_rolls_back_when_commit_fails(db_session):
    user = _user(db_session, email="claim-rollback@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    source = ManagedPrivateAccessService(db_session).iam_sources.account_source(user.id, account)
    state = ManagedPrivateAccessStateService(db_session)
    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            state.claim(user, source)

    assert db_session.scalar(sa.select(sa.func.count()).select_from(ManagedPrivateAccess)) == 0


def test_managed_private_access_checkpoint_rolls_back_when_commit_fails(db_session):
    user = _user(db_session, email="checkpoint-rollback@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    source = ManagedPrivateAccessService(db_session).iam_sources.account_source(user.id, account)
    state = ManagedPrivateAccessStateService(db_session)
    provisioning = state.claim(user, source)
    previous_updated_at = provisioning.updated_at
    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            state.checkpoint(provisioning)

    db_session.expire_all()
    assert db_session.get(ManagedPrivateAccess, provisioning.id).updated_at == previous_updated_at


def test_managed_private_access_cleanup_checkpoint_retries_sqlite_busy_without_replaying_remote(
    db_session,
    monkeypatch,
):
    user = _user(db_session, email="cleanup-checkpoint-busy@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    source = ManagedPrivateAccessService(db_session).iam_sources.account_source(user.id, account)
    state = ManagedPrivateAccessStateService(db_session)
    provisioning = state.claim(user, source)
    state.checkpoint(provisioning, iam_managed_policies=["arn:test:readonly"])

    detached: list[tuple[str, str]] = []

    class CleanupIAM(FakeIAM):
        def detach_user_policy(self, username, arn):
            detached.append((username, arn))

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE managed_private_accesses",
    ) as statements:
        ManagedPrivateAccessRemoteCleanupService(
            db_session,
            state=state,
        ).cleanup_iam_resources(provisioning, CleanupIAM())

    assert len(statements) == 2
    assert detached == [(provisioning.iam_username, "arn:test:readonly")]
    db_session.expire_all()
    persisted = db_session.get(ManagedPrivateAccess, provisioning.id)
    assert persisted.iam_managed_policies == []


@pytest.mark.parametrize(
    ("method_name", "args"),
    [
        ("mark_failed", ("remote provisioning failed",)),
        ("mark_deleting", ()),
        ("mark_cleanup_pending", ("cleanup failed",)),
    ],
)
def test_managed_private_access_state_transition_rolls_back_when_commit_fails(
    db_session,
    method_name,
    args,
):
    user = _user(db_session, email=f"{method_name}-rollback@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    source = ManagedPrivateAccessService(db_session).iam_sources.account_source(user.id, account)
    state = ManagedPrivateAccessStateService(db_session)
    provisioning = state.claim(user, source)
    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            getattr(state, method_name)(provisioning, *args)

    db_session.expire_all()
    persisted = db_session.get(ManagedPrivateAccess, provisioning.id)
    assert persisted.state == "provisioning"
    assert persisted.cleanup_error is None


def test_managed_private_access_activation_rolls_back_when_commit_fails(
    db_session, monkeypatch
):
    user = _user(db_session, email="activation-rollback@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    service = ManagedPrivateAccessService(db_session)
    source = service.iam_sources.account_source(user.id, account)
    destination = service.destinations.resolve(source)
    provisioning = ManagedPrivateAccessStateService(db_session).claim(user, source)
    _disable_capability_probe(monkeypatch)

    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            service.connection.activate(
                user=user,
                provisioning=provisioning,
                destination=destination,
                payload=_payload(),
                access_key_id="AK-MANAGED",
                secret_access_key="NEVER-IN-RESPONSE",
            )

    assert db_session.scalar(sa.select(sa.func.count()).select_from(S3Connection)) == 0
    db_session.expire_all()
    persisted = db_session.get(ManagedPrivateAccess, provisioning.id)
    assert persisted.state == "provisioning"
    assert persisted.s3_connection_id is None


def test_managed_private_access_activation_attaches_managed_endpoint_for_capability_probe(
    db_session,
    monkeypatch,
):
    user = _user(db_session, email="probe-endpoint@example.test")
    endpoint = _endpoint(db_session)
    account = _account(db_session, user, endpoint)
    service = ManagedPrivateAccessService(db_session)
    source = service.iam_sources.account_source(user.id, account)
    destination = service.destinations.resolve(source)
    provisioning = ManagedPrivateAccessStateService(db_session).claim(user, source)
    probed: dict[str, object] = {}

    def capture_probe(access_key, secret_key, options):
        assert not db_session.in_transaction()
        probed["options"] = options
        assert (access_key, secret_key) == ("AK-MANAGED", "NEVER-IN-RESPONSE")
        return False

    monkeypatch.setattr(
        "app.services.s3_connection_capabilities_service.probe_connection_iam_options",
        capture_probe,
    )

    result = service.connection.activate(
        user=user,
        provisioning=provisioning,
        destination=destination,
        payload=_payload(),
        access_key_id="AK-MANAGED",
        secret_access_key="NEVER-IN-RESPONSE",
    )

    assert result.status == "active"
    assert probed == {"options": (endpoint.endpoint_url, endpoint.region, endpoint.verify_tls)}
    connection = db_session.get(S3Connection, result.connection.id)
    assert connection.storage_endpoint_id == endpoint.id


def test_failed_local_creation_compensates_remote_resources(db_session, monkeypatch):
    user = _user(db_session, email="compensate@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    fake = FakeIAM()
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)
    monkeypatch.setattr(
        service.connection,
        "activate",
        lambda **_kwargs: (_ for _ in ()).throw(
            RuntimeError(
                "db failed secret_access_key=LEAK-ME "
                "endpoint=https://private.example.test/admin"
            )
        ),
    )

    with pytest.raises(ManagedPrivateAccessError, match="Unable to create") as raised:
        _provision_test_iam(service, user, account, _payload())
    assert "LEAK-ME" not in str(raised.value)

    provisioning = db_session.scalars(sa.select(ManagedPrivateAccess)).one()
    assert provisioning.state == "failed"
    assert provisioning.s3_connection_id is None
    assert provisioning.cleanup_error == (
        "db failed secret_access_key=<redacted> endpoint=<redacted-url>"
    )
    assert fake.deleted_keys == [(provisioning.iam_username, "AK-MANAGED")]
    assert fake.deleted_users == [provisioning.iam_username]
    actions = [row.action for row in db_session.scalars(sa.select(AuditLog).order_by(AuditLog.id)).all()]
    assert "managed_private_access.provision.failure" in actions
    assert "managed_private_access.compensation.success" in actions
    assert all(
        "LEAK-ME" not in f"{row.message or ''}{row.audit_metadata or {}}"
        for row in db_session.scalars(sa.select(AuditLog)).all()
    )


@pytest.mark.parametrize(
    ("failed_checkpoint", "expected_remote_cleanup"),
    [
        (1, (False, False, False, False)),
        (2, (True, False, False, False)),
        (3, (True, True, False, False)),
        (4, (True, True, True, False)),
        (5, (True, True, True, True)),
    ],
    ids=["principal", "group", "managed-policy", "inline-policy", "access-key"],
)
def test_iam_provisioning_rolls_back_remote_mutation_when_checkpoint_fails(
    db_session,
    monkeypatch,
    failed_checkpoint,
    expected_remote_cleanup,
):
    user = _user(db_session, email=f"checkpoint-failure-{failed_checkpoint}@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    fake = FakeIAM()
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)
    original_checkpoint = service.credentials.state.checkpoint
    checkpoint_count = 0

    def fail_selected_checkpoint(provisioning, **changes):
        nonlocal checkpoint_count
        checkpoint_count += 1
        if checkpoint_count == failed_checkpoint:
            with fail_next_transaction_commit(db_session):
                return original_checkpoint(provisioning, **changes)
        return original_checkpoint(provisioning, **changes)

    monkeypatch.setattr(
        service.credentials.state,
        "checkpoint",
        fail_selected_checkpoint,
    )

    with pytest.raises(ManagedPrivateAccessError, match="Unable to create"):
        _provision_test_iam(service, user, account, _payload())

    provisioning = db_session.scalars(sa.select(ManagedPrivateAccess)).one()
    username = provisioning.iam_username
    assert provisioning.state == "failed"
    assert fake.deleted_users == [username]
    assert fake.removed_groups == (
        [("operators", username)] if expected_remote_cleanup[0] else []
    )
    assert fake.detached == (
        [(username, "arn:test:readonly")] if expected_remote_cleanup[1] else []
    )
    assert fake.deleted_inline == (
        [(username, "inline-read")] if expected_remote_cleanup[2] else []
    )
    assert fake.deleted_keys == (
        [(username, "AK-MANAGED")] if expected_remote_cleanup[3] else []
    )
    assert provisioning.iam_groups == []
    assert provisioning.iam_managed_policies == []
    assert provisioning.iam_inline_policy_names == []
    assert provisioning.created_remote_principal is False
    assert provisioning.created_access_key is False


def test_iam_checkpoint_failure_records_cleanup_when_immediate_rollback_fails(
    db_session,
    monkeypatch,
):
    user = _user(db_session, email="checkpoint-cleanup-pending@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    fake = FakeIAM(cleanup_fails=True)
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)
    original_checkpoint = service.credentials.state.checkpoint
    checkpoint_count = 0

    def fail_access_key_checkpoint(provisioning, **changes):
        nonlocal checkpoint_count
        checkpoint_count += 1
        if checkpoint_count == 5:
            with fail_next_transaction_commit(db_session):
                return original_checkpoint(provisioning, **changes)
        return original_checkpoint(provisioning, **changes)

    monkeypatch.setattr(
        service.credentials.state,
        "checkpoint",
        fail_access_key_checkpoint,
    )

    with pytest.raises(ManagedPrivateAccessError, match="remote cleanup requires remediation"):
        _provision_test_iam(service, user, account, _payload())

    provisioning = db_session.scalars(sa.select(ManagedPrivateAccess)).one()
    provisioning_id = int(provisioning.id)
    username = provisioning.iam_username
    assert provisioning.state == "cleanup_pending"
    assert provisioning.access_key_id == "AK-MANAGED"
    assert provisioning.created_access_key is True
    assert provisioning.created_remote_principal is False
    assert provisioning.iam_groups == []
    assert provisioning.iam_managed_policies == []
    assert provisioning.iam_inline_policy_names == []

    fake.cleanup_fails = False
    service.cleanup.retry_provisioning_cleanup(
        user=user,
        provisioning_id=provisioning_id,
    )

    assert db_session.get(ManagedPrivateAccess, provisioning_id) is None
    assert fake.deleted_keys == [(username, "AK-MANAGED")]


def test_managed_activation_replays_local_write_without_repeating_probe(db_session, monkeypatch):
    user = _user(db_session, email="activation-replay@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    fake = FakeIAM()
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)
    calls = []

    def probe(*args):
        assert not db_session.in_transaction()
        calls.append(args)
        return True

    monkeypatch.setattr(
        "app.services.s3_connection_capabilities_service.probe_connection_iam_options", probe,
    )
    with fail_next_sqlite_statement_with_busy_snapshot(db_session, "INSERT INTO s3_connections") as statements:
        result = _provision_test_iam(service, user, account, _payload())

    assert len(statements) == 2
    assert len(calls) == 1
    assert result.status == "active"
    assert db_session.get(S3Connection, result.connection.id).capabilities["can_manage_iam"] is True
    assert db_session.scalar(sa.select(sa.func.count()).select_from(S3Connection)) == 1
    assert len(fake.created_keys) == 1
    assert not fake.deleted_keys


def test_managed_activation_compensates_when_endpoint_changes_during_probe(db_session, monkeypatch):
    user = _user(db_session, email="activation-endpoint-change@example.test")
    endpoint = _endpoint(db_session)
    endpoint_id = endpoint.id
    account = _account(db_session, user, endpoint)
    fake = FakeIAM()
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)

    def probe(*_args):
        assert not db_session.in_transaction()
        db_session.get(StorageEndpoint, endpoint_id).verify_tls = False
        db_session.commit()
        return True

    monkeypatch.setattr(
        "app.services.s3_connection_capabilities_service.probe_connection_iam_options", probe,
    )
    with pytest.raises(ManagedPrivateAccessError, match="Unable to create"):
        _provision_test_iam(service, user, account, _payload())

    provisioning = db_session.scalars(sa.select(ManagedPrivateAccess)).one()
    assert provisioning.state == "failed"
    assert provisioning.s3_connection_id is None
    assert db_session.scalar(sa.select(sa.func.count()).select_from(S3Connection)) == 0
    assert fake.deleted_keys == [(provisioning.iam_username, "AK-MANAGED")]
    assert fake.deleted_users == [provisioning.iam_username]


def test_failed_capability_probe_compensates_before_local_connection(db_session, monkeypatch):
    user = _user(db_session, email="probe-rollback@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    fake = FakeIAM()
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)
    monkeypatch.setattr(
        "app.services.s3_connection_capabilities_service.probe_connection_iam_options",
        lambda *_args: (_ for _ in ()).throw(RuntimeError("probe failed")),
    )

    with pytest.raises(ManagedPrivateAccessError, match="Unable to create"):
        _provision_test_iam(service, user, account, _payload())

    assert db_session.scalar(sa.select(sa.func.count()).select_from(S3Connection)) == 0
    provisioning = db_session.scalars(sa.select(ManagedPrivateAccess)).one()
    assert provisioning.state == "failed"
    assert provisioning.s3_connection_id is None
    assert fake.deleted_keys == [(provisioning.iam_username, "AK-MANAGED")]


def test_failed_compensation_is_durable_cleanup_pending(db_session, monkeypatch):
    user = _user(db_session, email="cleanup@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    fake = FakeIAM(cleanup_fails=True)
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)
    monkeypatch.setattr(
        service.connection,
        "activate",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("db failed")),
    )

    with pytest.raises(ManagedPrivateAccessError):
        _provision_test_iam(service, user, account, _payload())

    provisioning = db_session.scalars(sa.select(ManagedPrivateAccess)).one()
    assert provisioning.state == "cleanup_pending"
    assert provisioning.access_key_id == "AK-MANAGED"
    assert "cleanup refused" in (provisioning.cleanup_error or "")
    actions = [row.action for row in db_session.scalars(sa.select(AuditLog).order_by(AuditLog.id)).all()]
    assert "managed_private_access.compensation.failure" in actions
    assert "managed_private_access.cleanup_pending" in actions

    fake.cleanup_fails = False
    provisioning_id = int(provisioning.id)
    iam_username = provisioning.iam_username
    service.cleanup.retry_provisioning_cleanup(user=user, provisioning_id=provisioning_id)
    assert db_session.scalar(
        sa.select(ManagedPrivateAccess).where(ManagedPrivateAccess.id == provisioning_id)
    ) is None
    assert fake.deleted_keys == [(iam_username, "AK-MANAGED")]
    retry_audit = db_session.scalars(
        sa.select(AuditLog).where(AuditLog.action == "managed_private_access.compensation.retry.success")
    ).one()
    assert "NEVER-IN-RESPONSE" not in (retry_audit.message or "")


def test_retry_cleanup_uses_typed_not_found_errors(db_session):
    user = _user(db_session, email="missing-cleanup@example.test")
    service = ManagedPrivateAccessCleanupService(db_session)

    with pytest.raises(ManagedPrivateAccessNotFound, match="cleanup not found"):
        service.retry_cleanup(user=user, connection_id=999)

    with pytest.raises(ManagedPrivateAccessNotFound, match="provisioning cleanup not found"):
        service.retry_provisioning_cleanup(user=user, provisioning_id=999)


@pytest.mark.parametrize("tenant", ["", "customer01"])
def test_personal_rgw_user_provisioning_preserves_tenant_identity(db_session, monkeypatch, tenant):
    user = _user(db_session, email="rgw@example.test")
    endpoint = _endpoint(db_session, iam=False, admin=True)
    s3_user = S3User(
        rgw_tenant=tenant,
        name="RGW user",
        rgw_user_uid="rgw-principal",
        rgw_access_key="TECHNICAL-AK",
        rgw_secret_key="TECHNICAL-SK",
        storage_endpoint_id=endpoint.id,
        feature_overrides={"ceph_s3_user_keys": False},
    )
    db_session.add(s3_user)
    db_session.flush()
    db_session.add(UserS3User(user_id=user.id, s3_user_id=s3_user.id, browser_mode="personal_key"))
    db_session.commit()

    class FakeS3UserKeyManagementService:
        def create_access_key_entry(self, user_id: int) -> S3UserGeneratedKey:
            assert user_id == s3_user.id
            return S3UserGeneratedKey(
                access_key_id="PERSONAL-AK",
                secret_access_key="PERSONAL-SK",
            )

    monkeypatch.setattr(
        "app.services.managed_private_access_credential_service.S3UserKeyManagementService",
        lambda _db: FakeS3UserKeyManagementService(),
    )
    _disable_capability_probe(monkeypatch)

    assert ManagedPrivateAccessService(db_session).browser_credentials(user, s3_user) == ("PERSONAL-AK", "PERSONAL-SK")
    created = db_session.scalar(sa.select(S3Connection))
    assert created.storage_endpoint_id == endpoint.id
    assert created.access_key_id == "PERSONAL-AK"
    assert created.access_key_id != s3_user.rgw_access_key
    assert created.rgw_user_uid == s3_user.rgw_user_uid
    assert created.rgw_tenant == (tenant or "")
    assert created.rgw_account_id is None
    audits = db_session.scalars(
        sa.select(AuditLog).where(AuditLog.action.like("managed_private_access.%"))
    ).all()
    assert audits
    assert all(audit.context_kind == "s3_user" for audit in audits)
    assert all(audit.context_id == f"s3u-{s3_user.id}" for audit in audits)
    assert all(audit.context_name == s3_user.name for audit in audits)


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_personal_rgw_user_key_checkpoint_failure_is_compensated(
    db_session, monkeypatch, cleanup_fails,
):
    user = _user(db_session, email="rgw-checkpoint@example.test")
    endpoint = _endpoint(db_session, iam=False, admin=True)
    s3_user = S3User(
        rgw_tenant="customer01",
        name="RGW user",
        rgw_user_uid="rgw-principal",
        rgw_access_key="TECHNICAL-AK",
        rgw_secret_key="TECHNICAL-SK",
        storage_endpoint_id=endpoint.id,
        feature_overrides={"ceph_s3_user_keys": False},
    )
    db_session.add(s3_user)
    db_session.flush()
    source_id = s3_user.id
    db_session.add(UserS3User(user_id=user.id, s3_user_id=source_id, browser_mode="personal_key"))
    db_session.commit()

    class FakeKeys:
        fail_cleanup = cleanup_fails
        remote_keys = {"TECHNICAL-AK", "FOREIGN-AK"}

        def create_access_key_entry(self, user_id):
            assert user_id == source_id
            self.remote_keys.add("PERSONAL-AK")
            return S3UserGeneratedKey(access_key_id="PERSONAL-AK", secret_access_key="PERSONAL-SK")

        def delete_key(self, user_id, access_key):
            assert user_id == source_id
            assert access_key == "PERSONAL-AK"
            if self.fail_cleanup:
                raise RuntimeError("remote cleanup unavailable")
            self.remote_keys.remove(access_key)

    keys = FakeKeys()
    for module in ("managed_private_access_credential_service", "managed_private_access_remote_cleanup_service"):
        monkeypatch.setattr(f"app.services.{module}.S3UserKeyManagementService", lambda _db: keys)
    service = ManagedPrivateAccessService(db_session)
    original_checkpoint = service.credentials.state.checkpoint
    failed_once = False

    def fail_first_key_checkpoint(provisioning, **changes):
        nonlocal failed_once
        if changes.get("created_access_key") and not failed_once:
            failed_once = True
            with fail_next_transaction_commit(db_session):
                return original_checkpoint(provisioning, **changes)
        return original_checkpoint(provisioning, **changes)

    monkeypatch.setattr(service.credentials.state, "checkpoint", fail_first_key_checkpoint)
    _disable_capability_probe(monkeypatch)

    with pytest.raises(ManagedPrivateAccessError, match=("remote cleanup requires remediation" if cleanup_fails else "Unable to create")):
        service.browser_credentials(user, s3_user)

    provisioning = db_session.scalars(sa.select(ManagedPrivateAccess)).one()
    assert db_session.scalar(sa.select(sa.func.count()).select_from(S3Connection)) == 0
    if cleanup_fails:
        assert provisioning.state == "cleanup_pending"
        assert provisioning.access_key_id == "PERSONAL-AK"
        assert provisioning.created_access_key is True
        assert "PERSONAL-AK" in keys.remote_keys
        provisioning_id = provisioning.id
        keys.fail_cleanup = False
        service.cleanup.retry_provisioning_cleanup(user=user, provisioning_id=provisioning_id)
        assert db_session.get(ManagedPrivateAccess, provisioning_id) is None
    else:
        assert provisioning.state == "failed"
        assert provisioning.created_access_key is False
    assert keys.remote_keys == {"TECHNICAL-AK", "FOREIGN-AK"}


def test_managed_iam_connection_delete_cleans_remote_resources_before_local_rows(db_session, monkeypatch):
    user = _user(db_session, email="delete-managed@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    fake = FakeIAM()
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)
    _disable_capability_probe(monkeypatch)
    result = _provision_test_iam(service, user, account, _payload())

    db_session.execute(sa.delete(UserS3Account).where(UserS3Account.user_id == user.id))
    db_session.commit()
    settings = AppSettings()
    monkeypatch.setattr(app_settings_service, "load_app_settings_for_db", lambda _db: settings)

    service.cleanup.delete_unused_native_access(
        user=user,
        provisioning_id=result.provisioning_id,
        actor=user,
    )

    assert fake.deleted_keys == [(f"bkr-private-browser-u{user.id}-a{account.id}", "AK-MANAGED")]
    assert fake.deleted_users == [f"bkr-private-browser-u{user.id}-a{account.id}"]
    assert db_session.scalar(sa.select(S3Connection).where(S3Connection.id == result.connection.id)) is None
    assert db_session.scalar(
        sa.select(ManagedPrivateAccess).where(ManagedPrivateAccess.id == result.provisioning_id)
    ) is None


def test_managed_iam_connection_delete_recovers_after_final_commit_failure(
    db_session,
    monkeypatch,
):
    user = _user(db_session, email="delete-retry@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    fake = FakeIAM()
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)
    _disable_capability_probe(monkeypatch)
    result = _provision_test_iam(service, user, account, _payload())
    connection_id = result.connection.id
    provisioning_id = result.provisioning_id
    db_session.execute(sa.delete(UserS3Account).where(UserS3Account.user_id == user.id))
    db_session.commit()

    final_delete_pending = False

    def observe_delete(_connection, _cursor, statement, _parameters, _context, _executemany):
        nonlocal final_delete_pending
        if statement.startswith("DELETE FROM managed_private_accesses"):
            final_delete_pending = True

    def fail_final_commit(_connection):
        if final_delete_pending:
            raise RuntimeError("commit failed")

    bind = db_session.get_bind()
    sa.event.listen(bind, "before_cursor_execute", observe_delete)
    sa.event.listen(bind, "commit", fail_final_commit)
    try:
        with pytest.raises(RuntimeError, match="commit failed"):
            service.cleanup.delete_unused_native_access(
                user=user,
                provisioning_id=provisioning_id,
                actor=user,
            )
    finally:
        sa.event.remove(bind, "before_cursor_execute", observe_delete)
        sa.event.remove(bind, "commit", fail_final_commit)

    db_session.expire_all()
    provisioning = db_session.get(ManagedPrivateAccess, provisioning_id)
    connection = db_session.get(S3Connection, connection_id)
    assert provisioning is not None
    assert connection is not None
    assert provisioning.state == "deleting"
    assert provisioning.created_access_key is False
    assert provisioning.created_remote_principal is False
    assert connection.is_active is False

    deleted_keys = list(fake.deleted_keys)
    deleted_users = list(fake.deleted_users)

    service.cleanup.delete_unused_native_access(
        user=user,
        provisioning_id=provisioning_id,
        actor=user,
    )
    assert fake.deleted_keys == deleted_keys
    assert fake.deleted_users == deleted_users
    assert db_session.get(S3Connection, connection_id) is None
    assert db_session.get(ManagedPrivateAccess, provisioning_id) is None


def test_server_managed_connection_generic_updates_protect_provenance_and_credentials(db_session):
    user = _user(db_session, email="immutable@example.test")
    connection = S3Connection(
        created_by_user_id=user.id,
        name="managed",
        is_shared=False,
        access_browser=True,
        access_manager=False,
        server_managed=True,
        **custom_endpoint_fields("https://managed.example.test"),
        access_key_id="MANAGED-AK",
        secret_access_key="MANAGED-SK",
        capabilities={"can_manage_iam": False},
    )
    db_session.add(connection)
    db_session.commit()
    service = S3ConnectionsService(db_session)

    renamed = service.update(user.id, connection.id, S3ConnectionUpdate(name="renamed", access_manager=True))
    assert renamed.name == "renamed"
    assert renamed.access_manager is True

    with pytest.raises(ValueError, match="immutable"):
        service.update(user.id, connection.id, S3ConnectionUpdate(endpoint_url="https://other.example.test"))
    with pytest.raises(ValueError, match="At least one access flag"):
        service.update(
            user.id,
            connection.id,
            S3ConnectionUpdate(access_browser=False, access_manager=False),
        )
    with pytest.raises(ValueError, match="deleted by the provisioning service"):
        service.delete(user.id, connection.id)

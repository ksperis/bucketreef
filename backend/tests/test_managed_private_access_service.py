# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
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
    ManagedRGWUserPrivateAccessRequest,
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
from app.services.managed_private_access_policy_service import ManagedPrivateAccessPolicyService
from app.services.managed_private_access_service import ManagedPrivateAccessService
from app.services.managed_private_access_remote_cleanup_service import (
    ManagedPrivateAccessRemoteCleanupService,
)
from app.services.managed_private_access_state_service import ManagedPrivateAccessStateService
from app.services.access_key_expiration_service import AccessKeyExpirationService
from app.services.key_rotation_service import KeyRotationService
from app.services.native_s3_access_service import NativeS3AccessService
from app.services.s3_account_update_service import S3AccountUpdateService
from app.services.s3_user_rgw_context_service import S3UserRgwContextService
from app.services.s3_user_update_service import S3UserUpdateService
from app.services.ui_groups_service import UiGroupsService
from app.services.user_update_service import UserUpdateService
from app.services.rgw_iam import RGWIAMError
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
def _enable_managed_private_connection_provisioning(monkeypatch, db_session):
    from tests.feature_policy_fixtures import enable_manager_features
    settings = enable_manager_features(db_session)
    settings.manager.feature_policies.managed_private_connection_provisioning = "targeted"
    monkeypatch.setattr(app_settings_service, "load_app_settings_for_db", lambda _db: settings)


def _user(db_session, *, email="owner@example.test", managed=True):
    row = User(
        email=email,
        hashed_password="x",
        role=UserRole.UI_SUPERADMIN.value,
        is_active=True,
        can_provision_managed_private_connections=managed,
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
        access_browser=True,
        access_manager=False,
        groups=["operators"],
        managed_policies=["arn:test:readonly"],
        inline_policies=[{"name": "inline-read", "document": {"Statement": []}}],
    )


def test_managed_private_access_policy_only_wraps_expected_iam_errors(db_session):
    service = ManagedPrivateAccessPolicyService(db_session)

    class FailingIAM(FakeIAM):
        def list_groups(self):
            raise RGWIAMError("provider unavailable")

    with pytest.raises(ManagedPrivateAccessError, match="Unable to validate IAM groups and policies"):
        service.validate_iam_provisioning_request(FailingIAM(), _payload())

    class BrokenIAM(FakeIAM):
        def list_groups(self):
            raise RuntimeError("unexpected IAM validation bug")

    with pytest.raises(RuntimeError, match="unexpected IAM validation bug"):
        service.validate_iam_provisioning_request(BrokenIAM(), _payload())


def test_managed_private_access_respects_global_private_connection_switch(db_session):
    user = _user(db_session, managed=True)
    settings = app_settings_service.load_app_settings_for_db(db_session)
    settings.general.private_s3_connections_enabled = False
    service = ManagedPrivateAccessPolicyService(db_session)

    assert service.managed_provisioning_allowed(user) is False
    with pytest.raises(ManagedPrivateAccessForbidden):
        service.ensure_managed_private_connection_provisioning_allowed(user)


def _disable_capability_probe(monkeypatch):
    monkeypatch.setattr(
        "app.services.managed_private_access_connection_service.refresh_connection_detected_capabilities",
        lambda row: setattr(row, "capabilities", {"can_manage_iam": False}),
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


def test_iam_provisioning_never_serializes_or_audits_secret_and_is_idempotent(db_session, monkeypatch):
    user = _user(db_session)
    account = _account(db_session, user, _endpoint(db_session))
    fake = FakeIAM()
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)
    _disable_capability_probe(monkeypatch)

    result = service.provision_iam(user=user, context=_account_context(account), payload=_payload())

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

    repeated = service.provision_iam(user=user, context=_account_context(account), payload=_payload())
    assert repeated.connection.id == result.connection.id
    assert fake.created_users == [f"bkr-private-u{user.id}-acc{account.id}"]
    assert fake.created_keys == [f"bkr-private-u{user.id}-acc{account.id}"]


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

    result = service.provision_iam(
        user=user,
        context=_account_context(account),
        payload=_payload("Tenant private access"),
    )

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


@pytest.mark.parametrize("admin_first", [False, True])
def test_native_browser_and_manager_share_one_identity_and_preserve_its_policy(db_session, monkeypatch, admin_first):
    user = _user(db_session)
    account = _account(db_session, user, _endpoint(db_session), tenant="customer01")
    grant = db_session.scalar(sa.select(UserS3Account).where(UserS3Account.account_id == account.id))
    grant.browser_mode = "personal_iam"
    db_session.commit()
    fake = FakeIAM()
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)
    _disable_capability_probe(monkeypatch)

    if admin_first:
        assert service.browser_credentials(user, account) == ("AK-MANAGED", "NEVER-IN-RESPONSE")
        managed = db_session.scalar(sa.select(ManagedPrivateAccess))
        assert managed.browser_self_service is False
        assert managed.connection.access_manager is False

    payload = _payload().model_copy(update={"access_manager": True})
    result = service.provision_iam(user=user, context=_account_context(account), payload=payload)
    assert service.browser_credentials(user, account) == ("AK-MANAGED", "NEVER-IN-RESPONSE")
    managed = db_session.scalars(sa.select(ManagedPrivateAccess)).one()
    assert managed.browser_self_service is True
    assert managed.connection.access_manager is True
    assert managed.s3_connection_id == result.connection.id
    name = f"bkr-private-u{user.id}-acc{account.id}"
    assert fake.created_users == fake.created_keys == [name]
    original_policy = "BucketReefPersonalBrowserAccess" if admin_first else "inline-read"
    assert fake.inline == [(name, original_policy)]
    assert managed.iam_inline_policy_names == [original_policy]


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
        assert fake.created_keys == [f"bkr-private-u{user_id}-acc{account_id}"]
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
    result = service.provision_iam(user=user, context=_account_context(account), payload=_payload())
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
        "self_service": True,
        "browser_available": False,
    }]
    assert client.get("/api/connections").status_code == 403
    assert client.delete(f"{route}/{result.provisioning_id}/self-service").status_code == 403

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


def test_direct_and_self_service_links_can_be_withdrawn_in_either_order(db_session, personal_iam):
    user, account, access = _browser_account(db_session)
    service = ManagedPrivateAccessService(db_session)
    service.provision_iam(user=user, context=_account_context(account), payload=_payload())
    links = NativeS3AccessService(db_session)
    assert links.remove_self_service(user, user.id, provisioning_id=access.id)
    assert service.browser_credentials(user, account)[0] == "AK-MANAGED"
    service.provision_iam(user=user, context=_account_context(account), payload=_payload())
    UserUpdateService(db_session).update_user(user.id, UserUpdate(account_links=[]))
    assert service.browser_credentials(user, account)[0] == "AK-MANAGED"
    assert not personal_iam.deleted_keys
    assert links.remove_self_service(user, user.id, provisioning_id=access.id)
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

    class Admin:
        def get_user(self, uid, *, tenant, allow_not_found):
            assert (uid, tenant) == ("storage", "customer01")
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
    update = S3UserUpdateService(db_session)
    monkeypatch.setattr(update, "_serialize_updated_user", lambda row: row)
    update.update_user(resource.id, S3UserUpdate(user_links=[]))
    assert keys == ["TECHNICAL", "FOREIGN"]
    update.update_user(resource.id, S3UserUpdate(user_links=[dict(
        user_id=user.id, manager_access=False, allow_manager_browser_data_access=False, browser_mode="personal_key",
    )]))
    assert service.browser_credentials(user, resource) == ("SECOND", "SECOND-SECRET")
    assert keys == ["TECHNICAL", "FOREIGN", "SECOND"]


def test_self_service_manager_access_and_custom_policy_survive_browser_withdrawal(db_session, personal_iam):
    user = _user(db_session)
    account = _account(db_session, user, _endpoint(db_session))
    service = ManagedPrivateAccessService(db_session)
    payload = _payload().model_copy(update={"access_manager": True})
    result = service.provision_iam(user=user, context=_account_context(account), payload=payload)
    links = NativeS3AccessService(db_session)
    assert links.remove_self_service(user, user.id, resource=("account", account.id))
    assert not personal_iam.deleted_keys
    assert links.remove_self_service(user, user.id, provisioning_id=result.provisioning_id)
    assert len(personal_iam.deleted_keys) == 1
    assert not links.remove_self_service(user, user.id, provisioning_id=result.provisioning_id)
    again = service.provision_iam(user=user, context=_account_context(account), payload=payload)
    assert again.provisioning_id == result.provisioning_id
    assert "NEW-SECRET" not in again.model_dump_json()
    assert service.browser_credentials(user, account) == ("REPLACEMENT", "NEW-SECRET")
    assert len(personal_iam.created_users) == len(personal_iam.inline) == len(personal_iam.groups) == 1
    assert len(personal_iam.attached) == 1 and not personal_iam.deleted_users


def test_explicit_cleanup_refuses_retained_access_with_a_suspended_grant(db_session, monkeypatch, personal_iam):
    user = _user(db_session)
    actor = _user(db_session, email="cleanup-admin@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    fake = personal_iam
    service = ManagedPrivateAccessService(db_session)
    result = service.provision_iam(user=user, context=_account_context(account), payload=_payload())
    assert NativeS3AccessService(db_session).remove_self_service(user, user.id, provisioning_id=result.provisioning_id)
    account_link = db_session.scalar(sa.select(UserS3Account).where(UserS3Account.account_id == account.id))
    account_link.browser_mode = "personal_iam"
    db_session.commit()
    settings = AppSettings()
    settings.general.browser_root_enabled = False
    monkeypatch.setattr(app_settings_service, "load_app_settings_for_db", lambda _db: settings)

    with pytest.raises(ManagedPrivateAccessConflict, match="direct and inherited"):
        service.cleanup.delete_unused_native_access(user=user, provisioning_id=result.provisioning_id, actor=actor)
    assert len(fake.deleted_keys) == 1 and not fake.deleted_users
    assert db_session.get(ManagedPrivateAccess, result.provisioning_id).state == "active"

    account_link.browser_mode = None
    db_session.commit()
    service.cleanup.delete_unused_native_access(user=user, provisioning_id=result.provisioning_id, actor=actor)
    assert len(fake.deleted_keys) == 1
    assert fake.deleted_users == [f"bkr-private-u{user.id}-acc{account.id}"]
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


def test_iam_provisioning_accepts_builtin_full_access_when_catalog_omits_it(db_session, monkeypatch):
    user = _user(db_session, email="full-access-default@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    fake = FakeIAM()
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)
    _disable_capability_probe(monkeypatch)
    policy_arn = "arn:aws:iam::aws:policy/AmazonS3FullAccess"

    result = service.provision_iam(
        user=user,
        context=_account_context(account),
        payload=ManagedIAMPrivateAccessRequest(
            connection_name="Browser full access",
            access_browser=True,
            access_manager=False,
            groups=[],
            managed_policies=[policy_arn],
            inline_policies=[],
        ),
    )

    assert result.status == "active"
    assert fake.attached == [(f"bkr-private-u{user.id}-acc{account.id}", policy_arn)]


@pytest.mark.parametrize("technical_group", sorted(PORTAL_MANAGED_IAM_GROUP_NAMES))
def test_iam_provisioning_rejects_portal_technical_groups_without_remote_mutation(
    db_session, monkeypatch, technical_group,
):
    user = _user(db_session, email=f"deny-{technical_group}@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    fake = FakeIAM()
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)
    payload = _payload()
    payload.groups = ["operators", technical_group]

    with pytest.raises(ManagedPrivateAccessForbidden, match="Portal-managed IAM groups"):
        service.provision_iam(user=user, context=_account_context(account), payload=payload)

    assert not fake.created_users
    assert not fake.groups
    assert not fake.created_keys
    assert db_session.scalar(sa.select(sa.func.count()).select_from(ManagedPrivateAccess)) == 0


@pytest.mark.parametrize("shared", [False, True])
def test_iam_provisioning_accepts_authorized_private_or_shared_connection_source(db_session, monkeypatch, shared):
    user = _user(db_session, email=f"source-{shared}@example.test")
    creator = user if not shared else _user(db_session, email="shared-owner@example.test")
    source = S3Connection(
        created_by_user_id=creator.id,
        name=f"source-{shared}",
        is_shared=shared,
        is_active=True,
        access_manager=True,
        access_browser=not shared,
        **custom_endpoint_fields(
            "https://custom.example.test",
            region="eu-west-3",
            provider="other",
            force_path_style=True,
        ),
        access_key_id="SOURCE-AK",
        secret_access_key="SOURCE-SECRET",
        rgw_account_id="RGW00000000000000002",
        rgw_user_uid="source-root",
        rgw_tenant="source_tenant",
        capabilities={"can_manage_iam": True},
    )
    db_session.add(source)
    db_session.flush()
    if shared:
        db_session.add(UserS3Connection(user_id=user.id, s3_connection_id=source.id))
    db_session.commit()
    context = _connection_context(source)
    fake = FakeIAM()
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)
    monkeypatch.setattr(
            "app.services.managed_private_access_destination_service.validate_user_supplied_s3_endpoint",
        lambda value, field_name="Endpoint URL": value,
    )
    _disable_capability_probe(monkeypatch)

    result = service.provision_iam(user=user, context=context, payload=_payload(f"private-{shared}"))

    created = db_session.scalars(
        sa.select(S3Connection).where(S3Connection.id == result.connection.id)
    ).one()
    assert created.is_shared is False
    assert created.access_key_id == "AK-MANAGED"
    assert created.access_key_id != source.access_key_id
    assert created.rgw_account_id == source.rgw_account_id
    assert created.rgw_user_uid == source.rgw_user_uid
    assert created.rgw_tenant == source.rgw_tenant
    assert (
        created.custom_endpoint_url,
        created.custom_region,
        created.custom_force_path_style,
        created.custom_verify_tls,
        created.custom_provider,
    ) == (
        source.custom_endpoint_url,
        source.custom_region,
        source.custom_force_path_style,
        source.custom_verify_tls,
        source.custom_provider,
    )
    audits = db_session.scalars(
        sa.select(AuditLog).where(AuditLog.action.like("managed_private_access.%"))
    ).all()
    assert audits
    assert all(audit.context_kind == "connection" for audit in audits)
    assert all(audit.context_id == f"conn-{source.id}" for audit in audits)
    assert all(audit.context_name == source.name for audit in audits)


@pytest.mark.parametrize(
    ("assigned", "access_manager", "iam_capable"),
    [(False, True, True), (True, False, True), (True, True, False)],
)
def test_iam_connection_source_requires_assignment_manager_execution_and_iam_capability(
    db_session,
    assigned,
    access_manager,
    iam_capable,
):
    user = _user(db_session, email=f"denied-{assigned}-{access_manager}-{iam_capable}@example.test")
    creator = _user(db_session, email=f"creator-{assigned}-{access_manager}-{iam_capable}@example.test")
    source = S3Connection(
        created_by_user_id=creator.id,
        name=f"denied-{assigned}-{access_manager}-{iam_capable}",
        is_shared=True,
        is_active=True,
        access_manager=access_manager,
        access_browser=False,
        **custom_endpoint_fields("https://custom.example.test"),
        access_key_id="SOURCE-AK",
        secret_access_key="SOURCE-SK",
        capabilities={"can_manage_iam": iam_capable},
    )
    db_session.add(source)
    db_session.flush()
    if assigned:
        db_session.add(UserS3Connection(user_id=user.id, s3_connection_id=source.id))
    db_session.commit()

    with pytest.raises(ManagedPrivateAccessForbidden, match="not allowed"):
        ManagedPrivateAccessService(db_session).provision_iam(
            user=user,
            context=_connection_context(source),
            payload=_payload(),
        )


def test_managed_connection_permission_is_required_before_remote_calls(db_session, monkeypatch):
    user = _user(db_session, email="private-disabled@example.test", managed=False)
    account = _account(db_session, user, _endpoint(db_session))
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(
        service.iam,
        "for_context",
        lambda _context: (_ for _ in ()).throw(AssertionError("IAM must not be contacted")),
    )

    with pytest.raises(ManagedPrivateAccessForbidden, match="not allowed"):
        service.provision_iam(user=user, context=_account_context(account), payload=_payload())


@pytest.mark.parametrize("grant_source", ["direct", "group"])
def test_global_flag_is_required_before_remote_calls(
    db_session,
    monkeypatch,
    grant_source,
):
    settings = AppSettings()
    monkeypatch.setattr(app_settings_service, "load_app_settings_for_db", lambda _db: settings)
    user = _user(
        db_session,
        email=f"private-global-disabled-{grant_source}@example.test",
        managed=grant_source == "direct",
    )
    if grant_source == "group":
        group = UiGroup(
            name="private-global-disabled",
            can_provision_managed_private_connections=True,
        )
        db_session.add(group)
        db_session.flush()
        db_session.add(UserUiGroup(user_id=user.id, group_id=group.id))
        db_session.commit()
    account = _account(db_session, user, _endpoint(db_session))
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(
        service.iam,
        "for_context",
        lambda _context: (_ for _ in ()).throw(AssertionError("IAM must not be contacted")),
    )

    assert service.policy.managed_provisioning_allowed(user) is False
    with pytest.raises(ManagedPrivateAccessForbidden, match="not allowed"):
        service.provision_iam(user=user, context=_account_context(account), payload=_payload())


def test_managed_connection_permission_is_inherited_from_group_and_revoked_before_remote_calls(
    db_session,
    monkeypatch,
):
    user = _user(db_session, email="private-group@example.test", managed=False)
    group = UiGroup(
        name="private-provisioners",
        can_provision_managed_private_connections=True,
    )
    db_session.add(group)
    db_session.flush()
    membership = UserUiGroup(user_id=user.id, group_id=group.id)
    db_session.add(membership)
    db_session.commit()
    account = _account(db_session, user, _endpoint(db_session))
    fake = FakeIAM()
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)
    _disable_capability_probe(monkeypatch)

    result = service.provision_iam(user=user, context=_account_context(account), payload=_payload("Group private access"))
    assert result.status == "active"
    assert fake.created_keys == [f"bkr-private-u{user.id}-acc{account.id}"]

    db_session.delete(membership)
    db_session.commit()
    monkeypatch.setattr(
        service.iam,
        "for_context",
        lambda _context: (_ for _ in ()).throw(AssertionError("IAM must not be contacted")),
    )

    with pytest.raises(ManagedPrivateAccessForbidden, match="not allowed"):
        service.provision_iam(user=user, context=_account_context(account), payload=_payload("Group private access"))


def test_custom_connection_destination_must_pass_private_tls_rules(db_session, monkeypatch):
    user = _user(db_session, email="tls-disabled@example.test")
    source = S3Connection(
        created_by_user_id=user.id,
        name="insecure-source",
        is_shared=False,
        is_active=True,
        access_manager=True,
        access_browser=False,
        **custom_endpoint_fields("https://custom.example.test", verify_tls=False),
        access_key_id="SOURCE-AK",
        secret_access_key="SOURCE-SK",
        capabilities={"can_manage_iam": True},
    )
    db_session.add(source)
    db_session.commit()
    monkeypatch.setattr(
        "app.services.managed_private_access_destination_service.validate_user_supplied_s3_endpoint",
        lambda value, field_name="Endpoint URL": value,
    )

    with pytest.raises(ManagedPrivateAccessError, match="TLS verification"):
        ManagedPrivateAccessService(db_session).provision_iam(
            user=user,
            context=_connection_context(source),
            payload=_payload(),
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

    result = service.provision_iam(user=user, context=_account_context(account), payload=_payload())

    provisioning = db_session.scalars(
        sa.select(ManagedPrivateAccess).where(ManagedPrivateAccess.s3_connection_id == result.connection.id)
    ).one()
    assert provisioning.iam_username == f"bkr-private-u{user.id}-acc{account.id}"
    assert not provisioning.iam_username.startswith("portal-")
    assert provisioning.remote_principal_identifier != portal.iam_user_id
    assert portal.active_access_key == "PORTAL-AK"


def test_existing_untracked_deterministic_iam_user_is_never_adopted(db_session, monkeypatch):
    user = _user(db_session, email="remote-conflict@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    fake = FakeIAM()
    fake.get_user = lambda name: IAMUser(name=name)
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)

    with pytest.raises(ManagedPrivateAccessConflict, match="already exists"):
        service.provision_iam(user=user, context=_account_context(account), payload=_payload())

    provisioning = db_session.scalars(sa.select(ManagedPrivateAccess)).one()
    assert provisioning.state == "failed"
    assert fake.created_users == []
    assert fake.created_keys == []


def test_claim_constraint_rejects_concurrent_active_source(db_session):
    user = _user(db_session, email="concurrent@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    service = ManagedPrivateAccessService(db_session)
    source = service.iam_sources.resolve(user, _account_context(account))
    state = ManagedPrivateAccessStateService(db_session)

    state.claim(user, source)
    with pytest.raises(ManagedPrivateAccessConflict, match="already exists"):
        state.claim(user, source)


def test_managed_private_access_claim_retries_sqlite_busy(db_session):
    user = _user(db_session, email="claim-busy@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    source = ManagedPrivateAccessService(db_session).iam_sources.resolve(user, _account_context(account))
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
    source = ManagedPrivateAccessService(db_session).iam_sources.resolve(user, _account_context(account))
    state = ManagedPrivateAccessStateService(db_session)
    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            state.claim(user, source)

    assert db_session.scalar(sa.select(sa.func.count()).select_from(ManagedPrivateAccess)) == 0


def test_managed_private_access_checkpoint_rolls_back_when_commit_fails(db_session):
    user = _user(db_session, email="checkpoint-rollback@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    source = ManagedPrivateAccessService(db_session).iam_sources.resolve(user, _account_context(account))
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
    source = ManagedPrivateAccessService(db_session).iam_sources.resolve(user, _account_context(account))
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
    source = ManagedPrivateAccessService(db_session).iam_sources.resolve(user, _account_context(account))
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
    source = service.iam_sources.resolve(user, _account_context(account))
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
    source = service.iam_sources.resolve(user, _account_context(account))
    destination = service.destinations.resolve(source)
    provisioning = ManagedPrivateAccessStateService(db_session).claim(user, source)
    probed: dict[str, object] = {}

    def capture_probe(row):
        probed["endpoint_id"] = row.storage_endpoint.id
        probed["endpoint_url"] = row.storage_endpoint.endpoint_url
        probed["capabilities"] = row.capabilities
        return False

    monkeypatch.setattr(
        "app.services.s3_connection_capabilities_service.probe_connection_can_manage_iam",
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
    assert probed == {
        "endpoint_id": endpoint.id,
        "endpoint_url": endpoint.endpoint_url,
        "capabilities": {"can_manage_iam": False},
    }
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
        service.provision_iam(user=user, context=_account_context(account), payload=_payload())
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
        service.provision_iam(
            user=user,
            context=_account_context(account),
            payload=_payload(),
        )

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
        service.provision_iam(
            user=user,
            context=_account_context(account),
            payload=_payload(),
        )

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


def test_failed_capability_probe_rolls_back_flushed_local_connection(db_session, monkeypatch):
    user = _user(db_session, email="probe-rollback@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    fake = FakeIAM()
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)
    monkeypatch.setattr(
        "app.services.managed_private_access_connection_service.refresh_connection_detected_capabilities",
        lambda _row: (_ for _ in ()).throw(RuntimeError("probe failed")),
    )

    with pytest.raises(ManagedPrivateAccessError, match="Unable to create"):
        service.provision_iam(user=user, context=_account_context(account), payload=_payload())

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
        service.provision_iam(user=user, context=_account_context(account), payload=_payload())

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
def test_rgw_user_provisioning_uses_dedicated_resource_opt_in(db_session, monkeypatch, tenant):
    user = _user(db_session, email="rgw@example.test")
    endpoint = _endpoint(db_session, iam=False, admin=True)
    s3_user = S3User(
        rgw_tenant=tenant,
        name="RGW user",
        rgw_user_uid="rgw-principal",
        rgw_access_key="TECHNICAL-AK",
        rgw_secret_key="TECHNICAL-SK",
        storage_endpoint_id=endpoint.id,
        allow_access_key_management=False,
        allow_managed_private_connection_provisioning=True,
    )
    db_session.add(s3_user)
    db_session.flush()
    db_session.add(UserS3User(user_id=user.id, s3_user_id=s3_user.id))
    db_session.commit()
    context = S3ExecutionContext.from_s3_user(s3_user)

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

    result = ManagedPrivateAccessService(db_session).provision_rgw_user(
        user=user,
        context=context,
        payload=ManagedRGWUserPrivateAccessRequest(
            connection_name="RGW private",
            access_browser=True,
            access_manager=False,
        ),
    )

    created = db_session.scalars(
        sa.select(S3Connection).where(S3Connection.id == result.connection.id)
    ).one()
    assert created.storage_endpoint_id == endpoint.id
    assert created.access_key_id == "PERSONAL-AK"
    assert created.access_key_id != s3_user.rgw_access_key
    assert created.rgw_user_uid == s3_user.rgw_user_uid
    assert created.rgw_tenant == (tenant or "")
    assert created.rgw_account_id is None
    assert "PERSONAL-SK" not in result.model_dump_json()
    audits = db_session.scalars(
        sa.select(AuditLog).where(AuditLog.action.like("managed_private_access.%"))
    ).all()
    assert audits
    assert all(audit.context_kind == "s3_user" for audit in audits)
    assert all(audit.context_id == f"s3u-{s3_user.id}" for audit in audits)
    assert all(audit.context_name == s3_user.name for audit in audits)


def test_rgw_user_provisioning_requires_managed_connection_permission(db_session):
    user = _user(db_session, email="rgw-denied@example.test", managed=False)
    endpoint = _endpoint(db_session, iam=False, admin=True)
    s3_user = S3User(
        name="RGW denied",
        rgw_user_uid="rgw-denied",
        rgw_access_key="TECHNICAL-AK",
        rgw_secret_key="TECHNICAL-SK",
        storage_endpoint_id=endpoint.id,
        allow_managed_private_connection_provisioning=True,
    )
    db_session.add(s3_user)
    db_session.flush()
    db_session.add(UserS3User(user_id=user.id, s3_user_id=s3_user.id))
    db_session.commit()
    context = S3ExecutionContext.from_s3_user(s3_user)

    with pytest.raises(ManagedPrivateAccessForbidden, match="not allowed"):
        ManagedPrivateAccessService(db_session).provision_rgw_user(
            user=user,
            context=context,
            payload=ManagedRGWUserPrivateAccessRequest(
                connection_name="RGW private",
                access_browser=True,
                access_manager=False,
            ),
        )


def test_rgw_user_provisioning_requires_resource_opt_in_before_remote_calls(db_session, monkeypatch):
    user = _user(db_session, email="rgw-no-opt-in@example.test", managed=True)
    endpoint = _endpoint(db_session, iam=False, admin=True)
    s3_user = S3User(
        name="RGW no opt-in",
        rgw_user_uid="rgw-no-opt-in",
        rgw_access_key="TECHNICAL-AK",
        rgw_secret_key="TECHNICAL-SK",
        storage_endpoint_id=endpoint.id,
        allow_access_key_management=True,
        allow_managed_private_connection_provisioning=False,
    )
    db_session.add(s3_user)
    db_session.flush()
    db_session.add(UserS3User(user_id=user.id, s3_user_id=s3_user.id))
    db_session.commit()
    context = S3ExecutionContext.from_s3_user(s3_user)
    monkeypatch.setattr(
        "app.services.managed_private_access_credential_service.S3UserKeyManagementService",
        lambda _db: (_ for _ in ()).throw(AssertionError("RGW must not be contacted")),
    )

    with pytest.raises(ManagedPrivateAccessForbidden, match="not allowed"):
        ManagedPrivateAccessService(db_session).provision_rgw_user(
            user=user,
            context=context,
            payload=ManagedRGWUserPrivateAccessRequest(
                connection_name="RGW private",
                access_browser=True,
                access_manager=False,
            ),
        )


def test_managed_iam_connection_delete_cleans_remote_resources_before_local_rows(db_session, monkeypatch):
    user = _user(db_session, email="delete-managed@example.test")
    account = _account(db_session, user, _endpoint(db_session))
    fake = FakeIAM()
    service = ManagedPrivateAccessService(db_session)
    monkeypatch.setattr(service.iam, "for_context", lambda _context: fake)
    _disable_capability_probe(monkeypatch)
    result = service.provision_iam(user=user, context=_account_context(account), payload=_payload())

    user.can_provision_managed_private_connections = False
    db_session.commit()
    settings = AppSettings()
    monkeypatch.setattr(app_settings_service, "load_app_settings_for_db", lambda _db: settings)

    deleted = service.cleanup.delete_owned_connection(
        user=user,
        connection_id=result.connection.id,
    )

    assert deleted is True
    assert fake.deleted_keys == [(f"bkr-private-u{user.id}-acc{account.id}", "AK-MANAGED")]
    assert fake.deleted_users == [f"bkr-private-u{user.id}-acc{account.id}"]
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
    result = service.provision_iam(user=user, context=_account_context(account), payload=_payload())
    connection_id = result.connection.id
    provisioning_id = result.provisioning_id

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
            service.cleanup.delete_owned_connection(
                user=user,
                connection_id=connection_id,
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

    assert service.cleanup.delete_owned_connection(
        user=user,
        connection_id=connection_id,
    ) is True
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

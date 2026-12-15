# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.services.app_settings_service import enable_onboarding_features
from app.core.domain_enums import PortalAccountRole
from app.db import AccountIAMUser, PortalIAMRevocation, User, UserS3Account
from app.services.portal.exceptions import PortalConflictError, PortalOperationError
from app.services.portal_role_sync import acquire_portal_role_write_transaction, commit_portal_role_changes
from app.services.portal_service import PortalService
from app.services.rgw_iam import RGWIAMError
from tests.db_transaction_test_utils import fail_next_sqlite_statement_with_busy_snapshot
from tests.portal_iam_test_support import (
    FakePortalRevocationIAM,
    install_portal_revocation_fakes,
)
from tests.s3_account_factory import make_s3_account
from tests.storage_endpoint_features import persisted_endpoint_features


def _seed_portal_identity(db_session, *, suffix: str, portal_role: str):
    account = make_s3_account(
        db_session,
        name=f"role-revocation-{suffix}",
        rgw_access_key="ROOT-AK",
        rgw_secret_key="ROOT-SK",
    )
    user = User(
        email=f"role-revocation-{suffix}@example.test",
        hashed_password="x",
        role="ui_user",
    )
    db_session.add_all([account, user])
    db_session.flush()
    association = UserS3Account(
        user_id=user.id,
        account_id=account.id,
        manager_role=None,
        portal_role=portal_role,
    )
    iam_link = AccountIAMUser(
        user_id=user.id,
        account_id=account.id,
        iam_user_id=f"iam-{suffix}",
        iam_username=f"portal-{suffix}",
        active_access_key=f"AK-{suffix.upper()}",
        active_secret_key=f"SK-{suffix.upper()}",
    )
    db_session.add_all([association, iam_link])
    db_session.commit()
    return account, user, association, iam_link


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("override", [None, "https://iam.test.invalid"])
def test_portal_role_removal_uses_configured_iam_routing(monkeypatch, db_session, enabled, override):
    account, user, association, iam_link = _seed_portal_identity(
        db_session, suffix="routing", portal_role=PortalAccountRole.PORTAL_USER.value,
    )
    endpoint = account.storage_endpoint
    endpoint.features = persisted_endpoint_features(
        f"features:\n  iam:\n    enabled: {str(enabled).lower()}\n"
        + (f"    endpoint: {override}\n" if override else ""),
    )
    endpoint.region = "test-region"
    endpoint.verify_tls = False
    db_session.commit()
    portal = PortalService(db_session)
    fake_iam = FakePortalRevocationIAM(iam_link.iam_username, iam_link.active_access_key)
    expected_endpoint = override or endpoint.endpoint_url
    if not enabled:
        with pytest.raises(RGWIAMError, match="IAM endpoint is not configured"):
            portal._get_iam_service(account)

    created = []

    def make_iam(access_key, secret_key, *, endpoint, region, verify_tls):
        assert (access_key, secret_key) == ("ROOT-AK", "ROOT-SK")
        assert (endpoint, region, verify_tls) == (expected_endpoint, "test-region", False)
        created.append(endpoint)
        return fake_iam

    monkeypatch.setattr("app.services.rgw_iam.RGWIAMService", make_iam)
    monkeypatch.setattr(PortalService, "_sync_account_storage_space_bucket_policies", lambda *_args: None)
    monkeypatch.setattr(PortalService, "_sync_portal_server_access_log_bucket_policy_if_present", lambda *_args: None)
    if enabled:
        assert portal._get_iam_service(account) is fake_iam
        created.clear()

    before = {(user.id, account.id): PortalAccountRole.PORTAL_USER.value}
    db_session.delete(association)
    db_session.flush()
    commit_portal_role_changes(db_session, before=before, user_ids=[user.id], account_ids=[account.id])

    assert len(created) == 2
    assert fake_iam.key_status == "Inactive"
    assert not fake_iam.key_exists
    assert not fake_iam.user_exists
    assert db_session.scalar(select(PortalIAMRevocation.id)) is None


def test_portal_iam_client_requires_root_credentials(monkeypatch, db_session):
    account = make_s3_account(db_session, name="missing-portal-credentials")
    monkeypatch.setattr(
        "app.services.rgw_iam.RGWIAMService",
        lambda *_args, **_kwargs: pytest.fail("IAM client must not be constructed without root credentials"),
    )
    for reconcile_existing in (False, True):
        with pytest.raises(PortalOperationError, match="S3Account is missing root credentials"):
            PortalService(db_session)._get_iam_service(account, reconcile_existing=reconcile_existing)


def test_role_removal_commit_failure_restores_disabled_portal_key(monkeypatch, db_session):
    account, user, association, iam_link = _seed_portal_identity(
        db_session,
        suffix="commit-rollback",
        portal_role=PortalAccountRole.PORTAL_USER.value,
    )
    fake_iam = FakePortalRevocationIAM(iam_link.iam_username, iam_link.active_access_key)
    install_portal_revocation_fakes(monkeypatch, fake_iam)
    before = {(user.id, account.id): PortalAccountRole.PORTAL_USER.value}
    db_session.delete(association)
    db_session.flush()
    monkeypatch.setattr(
        db_session,
        "commit",
        lambda: (_ for _ in ()).throw(RuntimeError("simulated role commit failure")),
    )

    with pytest.raises(RuntimeError, match="simulated role commit failure"):
        commit_portal_role_changes(
            db_session,
            before=before,
            user_ids=[user.id],
            account_ids=[account.id],
        )

    restored_association = db_session.scalar(
        select(UserS3Account).where(
            UserS3Account.user_id == user.id,
            UserS3Account.account_id == account.id,
        )
    )
    restored_iam = db_session.scalar(
        select(AccountIAMUser).where(
            AccountIAMUser.user_id == user.id,
            AccountIAMUser.account_id == account.id,
        )
    )
    assert restored_association is not None
    assert restored_association.portal_role == PortalAccountRole.PORTAL_USER.value
    assert restored_iam is not None
    assert db_session.scalar(
        select(PortalIAMRevocation.id).where(
            PortalIAMRevocation.user_id == user.id,
            PortalIAMRevocation.account_id == account.id,
        )
    ) is None
    assert fake_iam.key_status == "Active"
    assert [call for call in fake_iam.calls if call[0] == "update_access_key_status"] == [
        ("update_access_key_status", iam_link.iam_username, iam_link.active_access_key, "Inactive"),
        ("update_access_key_status", iam_link.iam_username, iam_link.active_access_key, "Active"),
    ]


def test_role_removal_flush_failure_restores_disabled_portal_key(monkeypatch, db_session):
    account, user, association, iam_link = _seed_portal_identity(
        db_session,
        suffix="flush-rollback",
        portal_role=PortalAccountRole.PORTAL_USER.value,
    )
    fake_iam = FakePortalRevocationIAM(iam_link.iam_username, iam_link.active_access_key)
    install_portal_revocation_fakes(monkeypatch, fake_iam)
    before = {(user.id, account.id): PortalAccountRole.PORTAL_USER.value}
    db_session.delete(association)
    db_session.flush()
    real_flush = db_session.flush
    flush_calls = 0

    def fail_revocation_flush(*args, **kwargs):
        nonlocal flush_calls
        flush_calls += 1
        if flush_calls == 1:
            raise RuntimeError("simulated revocation flush failure")
        return real_flush(*args, **kwargs)

    monkeypatch.setattr(db_session, "flush", fail_revocation_flush)

    with pytest.raises(RuntimeError, match="simulated revocation flush failure"):
        commit_portal_role_changes(
            db_session,
            before=before,
            user_ids=[user.id],
            account_ids=[account.id],
        )

    assert fake_iam.key_status == "Active"
    assert [call for call in fake_iam.calls if call[0] == "update_access_key_status"] == [
        ("update_access_key_status", iam_link.iam_username, iam_link.active_access_key, "Inactive"),
        ("update_access_key_status", iam_link.iam_username, iam_link.active_access_key, "Active"),
    ]


@pytest.mark.parametrize("failure", [None, "commit", "policy"])
def test_role_downgrade_preserves_transaction_and_restores_previous_remote_role(monkeypatch, db_session, failure):
    enable_onboarding_features(db_session, ("portal_enabled",))
    account, user, association, iam_link = _seed_portal_identity(
        db_session,
        suffix="role-rollback",
        portal_role=PortalAccountRole.PORTAL_MANAGER.value,
    )
    iam_link.storage_space_bucket_policies_synced = True
    db_session.commit()
    user_id, account_id, link_id = user.id, account.id, iam_link.id
    before = {(user_id, account_id): PortalAccountRole.PORTAL_MANAGER.value}
    acquire_portal_role_write_transaction(db_session)
    association.portal_role = PortalAccountRole.PORTAL_USER.value
    db_session.flush()
    synced_roles: list[str | None] = []

    def sync_group(_service, _iam, _username, role, **_kwargs):
        synced_roles.append(role)
        # A concurrent reader must still observe the original committed role.
        with Session(db_session.get_bind()) as reader:
            assert reader.scalar(select(UserS3Account.portal_role).where(
                UserS3Account.user_id == user_id, UserS3Account.account_id == account_id,
            )) == PortalAccountRole.PORTAL_MANAGER.value
        assert db_session.get(AccountIAMUser, link_id).storage_space_bucket_policies_synced is False

    def sync_policies(_service, _account):
        if failure == "policy" and synced_roles[-1] == PortalAccountRole.PORTAL_USER.value:
            raise RuntimeError("simulated downgrade policy failure")

    monkeypatch.setattr(PortalService, "_get_iam_service", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(PortalService, "_sync_user_group_membership", sync_group)
    monkeypatch.setattr(PortalService, "_sync_user_storage_space_projection", lambda *_args: None)
    monkeypatch.setattr(PortalService, "_sync_account_storage_space_bucket_policies", sync_policies)
    if failure == "commit":
        monkeypatch.setattr(
            db_session,
            "commit",
            lambda: (_ for _ in ()).throw(RuntimeError("simulated downgrade commit failure")),
        )

    def change_role():
        commit_portal_role_changes(
            db_session,
            before=before,
            user_ids=[user_id],
            account_ids=[account_id],
        )

    if failure is None:
        change_role()
    else:
        with pytest.raises(RuntimeError, match=f"simulated downgrade {failure} failure"):
            change_role()

    db_session.refresh(association)
    db_session.refresh(iam_link)
    assert iam_link.storage_space_bucket_policies_synced is True
    if failure is None:
        assert association.portal_role == PortalAccountRole.PORTAL_USER.value
        assert synced_roles == [PortalAccountRole.PORTAL_USER.value]
    else:
        assert association.portal_role == PortalAccountRole.PORTAL_MANAGER.value
        assert synced_roles == [PortalAccountRole.PORTAL_USER.value, PortalAccountRole.PORTAL_MANAGER.value]


def test_role_removal_cleanup_failure_is_pending_and_retryable(monkeypatch, db_session):
    account, user, association, iam_link = _seed_portal_identity(
        db_session,
        suffix="cleanup-retry",
        portal_role=PortalAccountRole.PORTAL_USER.value,
    )
    fake_iam = FakePortalRevocationIAM(iam_link.iam_username, iam_link.active_access_key)
    fake_iam.fail_delete_key = True
    install_portal_revocation_fakes(monkeypatch, fake_iam)
    before = {(user.id, account.id): PortalAccountRole.PORTAL_USER.value}
    db_session.delete(association)
    db_session.flush()

    commit_portal_role_changes(
        db_session,
        before=before,
        user_ids=[user.id],
        account_ids=[account.id],
    )

    pending = db_session.scalar(
        select(PortalIAMRevocation).where(
            PortalIAMRevocation.user_id == user.id,
            PortalIAMRevocation.account_id == account.id,
        )
    )
    assert pending is not None
    assert pending.iam_username == iam_link.iam_username
    assert fake_iam.key_status == "Inactive"
    assert db_session.scalar(
        select(AccountIAMUser.id).where(
            AccountIAMUser.user_id == user.id,
            AccountIAMUser.account_id == account.id,
        )
    ) is None
    assert db_session.scalar(
        select(UserS3Account).where(
            UserS3Account.user_id == user.id,
            UserS3Account.account_id == account.id,
        )
    ) is None

    fake_iam.fail_delete_key = False
    commit_portal_role_changes(
        db_session,
        before={(user.id, account.id): None},
        user_ids=[user.id],
        account_ids=[account.id],
    )

    assert db_session.scalar(
        select(PortalIAMRevocation).where(
            PortalIAMRevocation.user_id == user.id,
            PortalIAMRevocation.account_id == account.id,
        )
    ) is None
    assert fake_iam.key_exists is False
    assert fake_iam.user_exists is False


def test_pending_revocation_sqlite_retry_does_not_replay_remote_cleanup(monkeypatch, db_session):
    account, user, association, iam_link = _seed_portal_identity(
        db_session,
        suffix="sqlite-finalize-retry",
        portal_role=PortalAccountRole.PORTAL_USER.value,
    )
    fake_iam = FakePortalRevocationIAM(iam_link.iam_username, iam_link.active_access_key)
    install_portal_revocation_fakes(monkeypatch, fake_iam)
    db_session.delete(association)
    db_session.delete(iam_link)
    db_session.add(
        PortalIAMRevocation(
            user_id=user.id,
            account_id=account.id,
            iam_user_id=iam_link.iam_user_id,
            iam_username=iam_link.iam_username,
        )
    )
    db_session.commit()

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "DELETE FROM portal_iam_revocations",
    ) as matching_statements:
        assert PortalService(db_session)._finalize_portal_iam_revocation(
            user_id=int(user.id),
            account_id=int(account.id),
        ) is True

    assert len(matching_statements) == 2
    assert [call for call in fake_iam.calls if call[0] == "delete_access_key"] == [
        ("delete_access_key", iam_link.iam_username, iam_link.active_access_key),
    ]
    assert [call for call in fake_iam.calls if call[0] == "delete_user"] == [
        ("delete_user", iam_link.iam_username),
    ]
    assert db_session.scalar(
        select(PortalIAMRevocation).where(
            PortalIAMRevocation.user_id == user.id,
            PortalIAMRevocation.account_id == account.id,
        )
    ) is None


def test_direct_portal_revocation_retries_sqlite_write_intent_before_remote_changes(
    monkeypatch,
    db_session,
):
    account, user, _association, iam_link = _seed_portal_identity(
        db_session,
        suffix="sqlite-direct-revoke",
        portal_role=PortalAccountRole.PORTAL_USER.value,
    )
    iam_username = iam_link.iam_username
    access_key = iam_link.active_access_key
    fake_iam = FakePortalRevocationIAM(iam_username, access_key)
    install_portal_revocation_fakes(monkeypatch, fake_iam)

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE users SET id=",
    ) as matching_statements:
        PortalService(db_session).revoke_portal_user(user, account)

    assert len(matching_statements) == 2
    assert [call for call in fake_iam.calls if call[0] == "update_access_key_status"] == [
        ("update_access_key_status", iam_username, access_key, "Inactive"),
    ]
    assert [call for call in fake_iam.calls if call[0] == "delete_access_key"] == [
        ("delete_access_key", iam_username, access_key),
    ]
    assert [call for call in fake_iam.calls if call[0] == "delete_user"] == [
        ("delete_user", iam_username),
    ]


def test_pending_revocation_blocks_portal_role_restoration(monkeypatch, db_session):
    enable_onboarding_features(db_session, ("portal_enabled",))
    account, user, association, iam_link = _seed_portal_identity(
        db_session,
        suffix="pending-promotion",
        portal_role=PortalAccountRole.PORTAL_USER.value,
    )
    db_session.delete(association)
    db_session.delete(iam_link)
    db_session.add(
        PortalIAMRevocation(
            user_id=user.id,
            account_id=account.id,
            iam_user_id=iam_link.iam_user_id,
            iam_username=iam_link.iam_username,
        )
    )
    db_session.commit()
    replacement = UserS3Account(
        user_id=user.id,
        account_id=account.id,
        manager_role=None,
        portal_role=PortalAccountRole.PORTAL_USER.value,
    )
    db_session.add(replacement)
    db_session.flush()

    with pytest.raises(PortalConflictError, match="revocation is pending"):
        commit_portal_role_changes(
            db_session,
            before={(user.id, account.id): None},
            user_ids=[user.id],
            account_ids=[account.id],
        )

    assert db_session.scalar(
        select(UserS3Account).where(
            UserS3Account.user_id == user.id,
            UserS3Account.account_id == account.id,
        )
    ) is None
    pending = db_session.scalar(
        select(PortalIAMRevocation).where(
            PortalIAMRevocation.user_id == user.id,
            PortalIAMRevocation.account_id == account.id,
        )
    )
    assert pending is not None

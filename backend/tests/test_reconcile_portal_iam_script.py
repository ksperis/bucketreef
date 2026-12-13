# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from unittest.mock import Mock

import sqlalchemy as sa
import pytest

from app.db import AccountIAMUser, PortalIAMRevocation, PortalStorageSpaceMetadata, User, UserS3Account
from app.core.domain_enums import ManagerAccountRole, PortalAccountRole, UserRole
from app.models.app_settings import AppSettings
from app.scripts import reconcile_portal_iam as script
from app.services import s3_bucket_access
from app.services.managed_resource_naming import portal_iam_username
from app.services.portal_service import PortalService
from tests.portal_iam_test_support import (
    FakePortalRevocationIAM,
    install_portal_revocation_fakes,
)
from tests.s3_account_factory import make_s3_account


@pytest.fixture(autouse=True)
def enabled_portal(monkeypatch):
    settings = AppSettings()
    settings.general.portal_enabled = True
    monkeypatch.setattr(script, "load_app_settings_for_db", lambda _db: settings)
    return settings.general


class _FakePortalService:
    def __init__(
        self,
        *,
        failing_user_id: int | None = None,
        failure_message: str = "simulated IAM failure",
    ) -> None:
        self.failing_user_id = failing_user_id
        self.failure_message = failure_message
        self.calls: list[tuple[int, int, str]] = []

    def provision_portal_user(self, user, account, role):
        if user.id == self.failing_user_id:
            raise RuntimeError(self.failure_message)
        self.calls.append((int(user.id), int(account.id), str(role)))

    def sync_existing_portal_user_access(self, user, account, role):
        self.calls.append((int(user.id), int(account.id), str(role)))

    def revoke_portal_user(self, user, account):
        self.calls.append((int(user.id), int(account.id), "removed"))


def _seed_access(db_session):
    account = make_s3_account(db_session, name="reconcile-account", rgw_account_id="RGW-RECONCILE")
    administrator = User(
        email="reconcile-admin@example.test",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_USER.value,
    )
    viewer = User(
        email="reconcile-viewer@example.test",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_USER.value,
    )
    db_session.add_all([account, administrator, viewer])
    db_session.flush()
    db_session.add_all(
        [
            UserS3Account(
                user_id=administrator.id,
                account_id=account.id,
                manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
                portal_role=None,
            ),
            UserS3Account(
                user_id=viewer.id,
                account_id=account.id,
                manager_role=None,
                portal_role=PortalAccountRole.PORTAL_USER.value,
            ),
        ]
    )
    db_session.commit()
    return account, administrator, viewer


def test_reconcile_portal_iam_dry_run_then_apply_keeps_db_roles(monkeypatch, db_session):
    account, administrator, viewer = _seed_access(db_session)
    portal = _FakePortalService()
    monkeypatch.setattr(script, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(script, "PortalService", lambda _db: portal)
    monkeypatch.setattr(script.EffectiveAccessService, "portal_account_is_compatible", lambda _account: True)

    dry_run = script.reconcile_portal_iam(dry_run=True, account_id=account.id)
    assert dry_run[0]["planned"] == 1
    assert portal.calls == []

    applied = script.reconcile_portal_iam(dry_run=False, account_id=account.id)
    assert applied[0]["reconciled"] == 1
    assert portal.calls == [
        (viewer.id, account.id, PortalAccountRole.PORTAL_USER.value),
    ]
    roles = {
        row.user_id: (row.manager_role, row.portal_role)
        for row in db_session.scalars(
            sa.select(UserS3Account).where(UserS3Account.account_id == account.id)
        ).all()
    }
    assert roles == {
        administrator.id: (ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value, None),
        viewer.id: (None, PortalAccountRole.PORTAL_USER.value),
    }


def test_upgrade_policy_check_repairs_a_stale_boundary_without_iam_changes(monkeypatch, db_session):
    account, _administrator, viewer = _seed_access(db_session)
    account.rgw_access_key = "ROOT-AK"
    account.rgw_secret_key = "ROOT-SK"
    grant = db_session.scalar(sa.select(UserS3Account).where(UserS3Account.user_id == viewer.id))
    grant.portal_role = "portal_manager"
    grant.browser_mode = "portal"
    metadata = PortalStorageSpaceMetadata(account_id=account.id, bucket_name="existing-space", visibility="shared")
    db_session.add(metadata)
    db_session.commit()
    account_id, space_id = account.id, metadata.id

    portal = PortalService(db_session)
    remote_policy = portal._storage_space_bucket_policy(account, metadata.bucket_name, metadata, None)
    assert remote_policy["Statement"][0]["Principal"] == "*"
    remote_policy["Id"] = "keep-policy-id"
    foreign_rule = {
        "Sid": "ExternalGuard", "Effect": "Deny", "Principal": "*",
        "Action": "s3:DeleteBucket", "Resource": "arn:aws:s3:::existing-space",
    }
    remote_policy["Statement"].append(foreign_rule)
    username = portal_iam_username(account.id, viewer.id)
    expected_principal = f"arn:aws:iam::{account.rgw_account_id}:user/{username}"
    identity = AccountIAMUser(
        account_id=account.id, user_id=viewer.id, iam_username=username,
        iam_user_id="existing-iam-user", active_access_key="existing-key",
    )
    db_session.add(identity)
    db_session.commit()
    identity_id = identity.id
    iam = Mock(side_effect=AssertionError("Policy reconciliation must not call IAM"))
    monkeypatch.setattr(PortalService, "_get_iam_service", iam)
    monkeypatch.setattr(script, "SessionLocal", lambda: db_session)

    def get_policy(_bucket, **_kwargs):
        assert not db_session.in_transaction()
        return remote_policy

    def put_policy(_bucket, *, policy, **_kwargs):
        nonlocal remote_policy
        assert not db_session.in_transaction()
        remote_policy = policy

    write_policy = Mock(side_effect=put_policy)
    monkeypatch.setattr(s3_bucket_access, "get_bucket_policy", get_policy)
    monkeypatch.setattr(s3_bucket_access, "put_bucket_policy", write_policy)

    assert script.reconcile_storage_space_policies(account_id=account_id) == [{
        "account_id": account_id, "space_id": space_id, "status": "outdated", "error": None,
    }]
    write_policy.assert_not_called()
    assert script.reconcile_storage_space_policies(dry_run=False, account_id=account_id)[0]["status"] == "updated"
    assert script.reconcile_storage_space_policies(account_id=account_id)[0]["status"] == "current"
    write_policy.assert_called_once()
    iam.assert_not_called()
    assert remote_policy["Id"] == "keep-policy-id"
    assert foreign_rule in remote_policy["Statement"]
    boundary = next(rule for rule in remote_policy["Statement"] if rule["Sid"] == portal._storage_space_access_sid)
    assert expected_principal in boundary["NotPrincipal"]["AWS"]
    assert db_session.get(AccountIAMUser, identity_id).active_access_key == "existing-key"


def test_reconcile_leaves_browser_portal_identity_while_suspended(monkeypatch, db_session, enabled_portal):
    from app.db import AccountIAMUser
    from app.utils.account_roles import PORTAL_BROWSER_DATA_ROLE

    account, _administrator, viewer = _seed_access(db_session)
    link = db_session.scalar(sa.select(UserS3Account).where(UserS3Account.user_id == viewer.id))
    link.portal_role = None
    link.browser_mode = "portal"
    db_session.add(AccountIAMUser(user_id=viewer.id, account_id=account.id, iam_username="qa-portal", iam_user_id="qa-portal-id"))
    db_session.commit()
    portal = _FakePortalService()
    monkeypatch.setattr(script, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(script, "PortalService", lambda _db: portal)
    monkeypatch.setattr(script.EffectiveAccessService, "portal_account_is_compatible", lambda _account: True)

    enabled_portal.portal_enabled = False
    script.reconcile_portal_iam(dry_run=False)
    enabled_portal.portal_enabled = True
    enabled_portal.browser_root_enabled = False
    script.reconcile_portal_iam(dry_run=False)
    assert portal.calls == []

    enabled_portal.browser_root_enabled = True
    script.reconcile_portal_iam(dry_run=False)
    assert portal.calls == [(viewer.id, account.id, PORTAL_BROWSER_DATA_ROLE)]


def test_reconcile_portal_iam_reports_partial_errors_and_continues(monkeypatch, db_session):
    account, administrator, viewer = _seed_access(db_session)
    account_id = int(account.id)
    viewer_id = int(viewer.id)
    portal = _FakePortalService(failing_user_id=viewer.id)
    monkeypatch.setattr(script, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(script, "PortalService", lambda _db: portal)
    monkeypatch.setattr(script.EffectiveAccessService, "portal_account_is_compatible", lambda _account: True)

    summaries = script.reconcile_portal_iam(dry_run=False, account_id=account_id)

    assert summaries[0]["reconciled"] == 0
    assert summaries[0]["errors"] == [
        {"user_id": viewer_id, "error": "simulated IAM failure"}
    ]
    assert portal.calls == []


def test_reconcile_portal_iam_redacts_sensitive_error_details(monkeypatch, db_session):
    account, _administrator, viewer = _seed_access(db_session)
    viewer_id = int(viewer.id)
    portal = _FakePortalService(
        failing_user_id=viewer_id,
        failure_message="secret_access_key=abc123",
    )
    monkeypatch.setattr(script, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(script, "PortalService", lambda _db: portal)
    monkeypatch.setattr(
        script.EffectiveAccessService,
        "portal_account_is_compatible",
        lambda _account: True,
    )

    summaries = script.reconcile_portal_iam(dry_run=False, account_id=account.id)

    assert summaries[0]["errors"] == [
        {"user_id": viewer_id, "error": "secret_access_key=<redacted>"}
    ]


def test_reconcile_portal_iam_finishes_orphaned_pending_revocation(
    monkeypatch,
    db_session,
):
    account, _administrator, viewer = _seed_access(db_session)
    viewer_id = int(viewer.id)
    account_id = int(account.id)
    pending = PortalIAMRevocation(
        user_id=viewer_id,
        account_id=account_id,
        iam_user_id="iam-orphaned-reconcile",
        iam_username="portal-orphaned-reconcile",
    )
    db_session.add(pending)
    db_session.execute(
        sa.delete(UserS3Account).where(UserS3Account.user_id == viewer_id)
    )
    db_session.delete(viewer)
    db_session.commit()

    fake_iam = FakePortalRevocationIAM(
        "portal-orphaned-reconcile",
        "AK-ORPHANED-RECONCILE",
    )
    fake_iam.key_status = "Inactive"
    install_portal_revocation_fakes(monkeypatch, fake_iam)
    monkeypatch.setattr(script, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(
        script.EffectiveAccessService,
        "portal_account_is_compatible",
        lambda _account: True,
    )

    summaries = script.reconcile_portal_iam(dry_run=False, account_id=account_id)

    assert summaries[0]["removed"] == 1
    assert summaries[0]["errors"] == []
    assert db_session.scalar(
        sa.select(PortalIAMRevocation).where(
            PortalIAMRevocation.user_id == viewer_id,
            PortalIAMRevocation.account_id == account_id,
        )
    ) is None
    assert fake_iam.user_exists is False

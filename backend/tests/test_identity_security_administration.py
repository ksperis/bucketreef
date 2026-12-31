# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, update

from app.db import (
    AppSetting,
    AuditLog,
    AuthChallenge,
    ExternalIdentity,
    ExternalIdentityLinkRequest,
    RecoveryCode,
    S3Connection,
    S3Session,
    S3User,
    StorageEndpoint,
    UiGroup,
    UiGroupS3Account,
    UiGroupS3Connection,
    UiGroupS3User,
    User,
    UserS3Account,
    UserS3Connection,
    UserUiGroup,
    UserS3User,
    WebAuthnCredential,
)
from app.core.domain_enums import StorageProvider, UserRole
from app.db.openstack import OpenStackCloud
from app.main import app
from app.models.app_settings import AppSettings
from app.models.user import ManagerToolAccess
from app.routers import dependencies
from app.services.api_token_service import ApiTokenService
from app.services import app_settings_service
from app.services.app_settings_service import bootstrap_app_settings_for_db, load_app_settings_for_db
from app.services.auth_session_service import AuthSessionService
from app.services.mfa_reset_service import MfaResetService
from app.services.ui_groups_service import UiGroupsService
from app.services.user_update_service import UserUpdateService
from app.utils.time import utcnow
from tests.auth_test_utils import authenticate_ui_client, clear_ui_client, trusted_origin_headers
from tests.db_transaction_test_utils import fail_next_transaction_commit
from tests.s3_account_factory import make_s3_account
from tests.s3_connection_factory import custom_endpoint_fields
from tests.service_identity_helpers import service_identity
from tests.storage_endpoint_features import persisted_endpoint_features


@pytest.fixture
def auth_client(db_session):
    def override_get_db():
        yield db_session

    app.dependency_overrides[dependencies.get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides = {}


def _user(db_session, *, email: str, role: str) -> User:
    row = User(
        email=email,
        full_name=email.split("@", 1)[0],
        hashed_password="local-password-hash",
        is_active=True,
        role=role,
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def _user_create_payload(
    *,
    email: str,
    password: str,
    role: str = UserRole.UI_USER.value,
    **overrides: object,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "email": email,
        "password": password,
        "role": role,
        "can_access_ceph_admin": False,
        "can_access_storage_ops": False,
        "can_create_manual_private_connections": False,
        "allow_multisite_endpoint_switching": False,
        "manager_tool_access": {},
        "browser_advanced_features_enabled": False,
    }
    payload.update(overrides)
    return payload


def _group_create_payload(*, name: str, **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "name": name,
        "can_access_ceph_admin": False,
        "can_access_storage_ops": False,
        "can_create_manual_private_connections": False,
        "allow_multisite_endpoint_switching": False,
        "manager_tool_access": {},
        "browser_advanced_features_enabled": False,
    }
    payload.update(overrides)
    return payload


def _set_admin_passkey_policy(db_session, required: bool) -> None:
    bootstrap_app_settings_for_db(db_session)
    row = db_session.scalars(
        select(AppSetting).where(AppSetting.key == "default")
    ).one()
    settings = AppSettings.model_validate(row.payload)
    settings.general.require_passkey_for_admins = required
    row.payload = settings.model_dump(mode="json")
    db_session.add(row)
    db_session.commit()


def test_common_mfa_reset_removes_all_factors_sessions_and_tokens(db_session):
    target = _user(db_session, email="reset-target@example.com", role=UserRole.UI_ADMIN.value)
    db_session.add_all(
        [
            WebAuthnCredential(
                id="reset-passkey",
                user_id=target.id,
                credential_id="reset-passkey-credential",
                public_key="public-key",
                sign_count=0,
                transports=[],
                name="Passkey",
            ),
            RecoveryCode(
                id="reset-recovery",
                user_id=target.id,
                code_hash="reset-recovery-hash",
            ),
            AuthChallenge(
                id="reset-challenge",
                user_id=target.id,
                binding_sid="pre-auth",
                purpose="authentication",
                challenge_hash="reset-challenge-hash",
                payload={},
                expires_at=utcnow() + timedelta(minutes=5),
            ),
        ]
    )
    db_session.commit()
    session = AuthSessionService(db_session).create_for_user(
        target,
        auth_type="password",
        ip_address="127.0.0.1",
        user_agent="pytest",
        mfa_verified=True,
    ).session
    _, token = ApiTokenService(db_session).create_for_user(
        target,
        name="before-reset",
        scopes=["profile:read"],
    )
    previous_version = target.auth_version

    result = MfaResetService(db_session).reset(target, reason="test_mfa_reset")

    assert result.passkeys_removed == 1
    assert result.recovery_codes_removed == 1
    assert result.challenges_removed == 1
    assert db_session.scalar(select(func.count()).select_from(WebAuthnCredential)) == 0
    assert db_session.scalar(select(func.count()).select_from(RecoveryCode)) == 0
    assert db_session.scalar(select(func.count()).select_from(AuthChallenge)) == 0
    db_session.refresh(target)
    db_session.refresh(session)
    db_session.refresh(token)
    assert target.auth_version == previous_version + 1
    assert session.revoked_at is not None
    assert token.revoked_at is not None


def test_common_mfa_reset_rolls_back_all_changes_when_commit_fails(db_session):
    target = _user(db_session, email="reset-rollback@example.com", role=UserRole.UI_ADMIN.value)
    passkey = WebAuthnCredential(
        id="reset-rollback-passkey",
        user_id=target.id,
        credential_id="reset-rollback-passkey-credential",
        public_key="public-key",
        sign_count=0,
        transports=[],
        name="Passkey",
    )
    recovery_code = RecoveryCode(
        id="reset-rollback-recovery",
        user_id=target.id,
        code_hash="reset-rollback-recovery-hash",
    )
    challenge = AuthChallenge(
        id="reset-rollback-challenge",
        user_id=target.id,
        binding_sid="pre-auth",
        purpose="authentication",
        challenge_hash="reset-rollback-challenge-hash",
        payload={},
        expires_at=utcnow() + timedelta(minutes=5),
    )
    db_session.add_all([passkey, recovery_code, challenge])
    db_session.commit()
    session = AuthSessionService(db_session).create_for_user(
        target,
        auth_type="password",
        ip_address="127.0.0.1",
        user_agent="pytest",
        mfa_verified=True,
    ).session
    _, token = ApiTokenService(db_session).create_for_user(
        target,
        name="before-failed-reset",
        scopes=["profile:read"],
    )
    previous_version = target.auth_version
    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            MfaResetService(db_session).reset(target, reason="test_failed_mfa_reset")

    db_session.expire_all()
    restored_target = db_session.get(User, target.id)
    restored_session = db_session.get(type(session), session.id)
    restored_token = db_session.get(type(token), token.id)
    assert restored_target is not None
    assert restored_target.auth_version == previous_version
    assert restored_session is not None
    assert restored_session.revoked_at is None
    assert restored_token is not None
    assert restored_token.revoked_at is None
    assert db_session.get(WebAuthnCredential, passkey.id) is not None
    assert db_session.get(RecoveryCode, recovery_code.id) is not None
    assert db_session.get(AuthChallenge, challenge.id) is not None


def test_admin_mfa_reset_honors_role_hierarchy(auth_client, db_session):
    _set_admin_passkey_policy(db_session, False)
    admin = _user(db_session, email="reset-admin@example.com", role=UserRole.UI_ADMIN.value)
    standard = _user(db_session, email="reset-standard@example.com", role=UserRole.UI_USER.value)
    privileged = _user(db_session, email="reset-privileged@example.com", role=UserRole.UI_ADMIN.value)
    admin_credentials = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=False)

    standard_response = auth_client.post(
        f"/api/admin/users/{standard.id}/mfa/reset",
        headers=trusted_origin_headers(csrf_token=admin_credentials.csrf_token),
    )
    privileged_response = auth_client.post(
        f"/api/admin/users/{privileged.id}/mfa/reset",
        headers=trusted_origin_headers(csrf_token=admin_credentials.csrf_token),
    )

    assert standard_response.status_code == 204
    assert standard_response.content == b""
    assert privileged_response.status_code == 403

    clear_ui_client(auth_client)
    superadmin = _user(db_session, email="reset-superadmin@example.com", role=UserRole.UI_SUPERADMIN.value)
    super_credentials = authenticate_ui_client(auth_client, db_session, superadmin, mfa_verified=False)
    privileged_response = auth_client.post(
        f"/api/admin/users/{privileged.id}/mfa/reset",
        headers=trusted_origin_headers(csrf_token=super_credentials.csrf_token),
    )
    self_response = auth_client.post(
        f"/api/admin/users/{superadmin.id}/mfa/reset",
        headers=trusted_origin_headers(csrf_token=super_credentials.csrf_token),
    )

    assert privileged_response.status_code == 204
    assert self_response.status_code == 400


def test_admin_global_session_inventory_filters_privileged_accounts(auth_client, db_session):
    _set_admin_passkey_policy(db_session, False)
    admin = _user(db_session, email="session-admin@example.com", role=UserRole.UI_ADMIN.value)
    standard = _user(db_session, email="session-standard@example.com", role=UserRole.UI_USER.value)
    privileged = _user(db_session, email="session-privileged@example.com", role=UserRole.UI_SUPERADMIN.value)
    authenticate_ui_client(auth_client, db_session, admin, mfa_verified=False)
    standard_session = AuthSessionService(db_session).create_for_user(
        standard,
        auth_type="password",
        ip_address="192.0.2.10",
        user_agent="pytest-standard",
        mfa_verified=False,
    ).session
    AuthSessionService(db_session).create_for_user(
        privileged,
        auth_type="password",
        ip_address="192.0.2.11",
        user_agent="pytest-privileged",
        mfa_verified=True,
    )

    response = auth_client.get("/api/admin/identity/sessions")

    assert response.status_code == 200
    payload = response.json()
    assert [row["id"] for row in payload] == [standard_session.id]
    assert payload[0]["user_email"] == standard.email
    assert payload[0]["user_full_name"] == standard.full_name
    assert payload[0]["user_role"] == UserRole.UI_USER.value

    summary = auth_client.get("/api/admin/stats/summary")
    assert summary.status_code == 200
    assert summary.json()["total_active_sessions"] == len(payload)
    assert summary.json()["active_sessions_by_type"] == {"ui": len(payload), "s3": 0}


def test_superadmin_session_summary_groups_ui_and_s3_sessions(auth_client, db_session):
    superadmin = _user(db_session, email="summary-superadmin@example.com", role=UserRole.UI_SUPERADMIN.value)
    standard = _user(db_session, email="summary-standard@example.com", role=UserRole.UI_USER.value)
    authenticate_ui_client(auth_client, db_session, superadmin, mfa_verified=True)
    AuthSessionService(db_session).create_for_user(
        standard,
        auth_type="password",
        ip_address="192.0.2.12",
        user_agent="pytest-standard",
        mfa_verified=False,
    )
    now = utcnow()
    s3_session = S3Session(
        id="summary-s3-session",
        access_key_enc="ACCESS",
        secret_key_enc="SECRET",
        access_key_hash="summary-hash",
        actor_type="s3_account",
        role=UserRole.UI_USER.value,
        capabilities={"access_browser": True},
        created_at=now,
        last_used_at=now,
        idle_expires_at=now + timedelta(minutes=30),
        absolute_expires_at=now + timedelta(hours=8),
    )
    db_session.add(s3_session)
    db_session.commit()
    AuthSessionService(db_session).create_for_s3_session(
        s3_session,
        ip_address="192.0.2.13",
        user_agent="pytest-s3",
    )

    summary = auth_client.get("/api/admin/stats/summary")

    assert summary.status_code == 200
    assert summary.json()["total_active_sessions"] == 3
    assert summary.json()["active_sessions_by_type"] == {"ui": 2, "s3": 1}


def test_admin_link_request_queue_is_filtered_by_role_hierarchy(auth_client, db_session):
    _set_admin_passkey_policy(db_session, False)
    admin = _user(db_session, email="link-admin@example.com", role=UserRole.UI_ADMIN.value)
    standard = _user(db_session, email="link-standard@example.com", role=UserRole.UI_USER.value)
    privileged = _user(db_session, email="link-privileged@example.com", role=UserRole.UI_ADMIN.value)
    now = utcnow()
    db_session.add_all(
        [
            ExternalIdentityLinkRequest(
                id="standard-link-request",
                user_id=standard.id,
                provider_type="oidc",
                provider_id="company",
                issuer="https://issuer.example.com",
                subject="standard-sensitive-subject",
                email=standard.email,
                email_verified=True,
                request_source="login_collision",
                status="pending",
                created_at=now,
                expires_at=now + timedelta(hours=1),
            ),
            ExternalIdentityLinkRequest(
                id="privileged-link-request",
                user_id=privileged.id,
                provider_type="oidc",
                provider_id="company",
                issuer="https://issuer.example.com",
                subject="privileged-sensitive-subject",
                email=privileged.email,
                email_verified=False,
                request_source="profile",
                status="pending",
                created_at=now,
                expires_at=now + timedelta(hours=1),
            ),
        ]
    )
    db_session.commit()
    credentials = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=False)
    headers = trusted_origin_headers(csrf_token=credentials.csrf_token)

    inventory = auth_client.get("/api/admin/identity/link-requests")
    privileged_decision = auth_client.post(
        "/api/admin/identity/link-requests/privileged-link-request",
        json={"approve": True},
        headers=headers,
    )
    standard_decision = auth_client.post(
        "/api/admin/identity/link-requests/standard-link-request",
        json={"approve": True},
        headers=headers,
    )

    assert inventory.status_code == 200
    assert [row["id"] for row in inventory.json()] == ["standard-link-request"]
    assert inventory.json()[0]["issuer"] == "https://issuer.example.com"
    assert inventory.json()[0]["subject"] == "standard-sensitive-subject"
    assert inventory.json()[0]["email_verified"] is True
    assert inventory.json()[0]["request_source"] == "login_collision"
    assert "privileged-sensitive-subject" not in inventory.text
    assert privileged_decision.status_code == 403
    assert standard_decision.status_code == 200
    assert db_session.scalar(
        select(func.count())
        .select_from(ExternalIdentity)
        .where(ExternalIdentity.user_id == standard.id)
    ) == 1
    audit = db_session.scalars(
        select(AuditLog).where(AuditLog.action == "external_identity_link_decision")
    ).one()
    assert "standard-sensitive-subject" not in str(audit.audit_metadata or {})


def test_only_superadmin_can_manage_privileged_users_and_self_protection_applies(auth_client, db_session):
    admin = _user(db_session, email="hierarchy-admin@example.com", role=UserRole.UI_ADMIN.value)
    admin_credentials = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=False)
    create_admin = auth_client.post(
        "/api/admin/users",
        json=_user_create_payload(
            email="forbidden-admin@example.com",
            password="correct horse battery staple",
            role=UserRole.UI_ADMIN.value,
        ),
        headers=trusted_origin_headers(csrf_token=admin_credentials.csrf_token),
    )
    assert create_admin.status_code == 403

    clear_ui_client(auth_client)
    superadmin = _user(db_session, email="sole-superadmin@example.com", role=UserRole.UI_SUPERADMIN.value)
    super_credentials = authenticate_ui_client(auth_client, db_session, superadmin, mfa_verified=False)
    headers = trusted_origin_headers(csrf_token=super_credentials.csrf_token)

    deactivate = auth_client.patch(
        f"/api/admin/users/{superadmin.id}",
        json={"is_active": False},
        headers=headers,
    )
    demote = auth_client.patch(
        f"/api/admin/users/{superadmin.id}",
        json={"role": UserRole.UI_USER.value},
        headers=headers,
    )
    delete = auth_client.delete(f"/api/admin/users/{superadmin.id}", headers=headers)

    assert deactivate.status_code == 400
    assert demote.status_code == 400
    assert delete.status_code == 400
    assert db_session.scalars(
        select(User).where(User.id == superadmin.id)
    ).one().is_active is True


def test_stale_admin_session_can_read_security_data_and_revoke_access(auth_client, db_session):
    admin = _user(db_session, email="balanced-admin@example.com", role=UserRole.UI_SUPERADMIN.value)
    target = _user(db_session, email="balanced-target@example.com", role=UserRole.UI_USER.value)
    credentials = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=False)
    target_session = AuthSessionService(db_session).create_for_user(
        target,
        auth_type="password",
        ip_address="192.0.2.20",
        user_agent="pytest-target",
        mfa_verified=False,
    ).session
    _, token_row = ApiTokenService(db_session).create_for_user(
        admin,
        name="balanced-revocation",
        scopes=["admin:read"],
    )
    headers = trusted_origin_headers(csrf_token=credentials.csrf_token)

    assert auth_client.get(f"/api/admin/users/{target.id}/security").status_code == 200
    assert auth_client.get("/api/admin/identity/link-requests").status_code == 200
    assert auth_client.get("/api/admin/identity/sessions").status_code == 200
    assert auth_client.get("/api/auth/api-tokens").status_code == 200
    assert auth_client.delete(
        f"/api/admin/identity/sessions/{target_session.id}",
        headers=headers,
    ).status_code == 204
    assert auth_client.delete(
        f"/api/auth/api-tokens/{token_row.id}",
        headers=headers,
    ).status_code == 204


def test_admin_user_security_hides_expired_sessions_until_requested(auth_client, db_session):
    admin = _user(db_session, email="session-history-admin@example.com", role=UserRole.UI_SUPERADMIN.value)
    target = _user(db_session, email="session-history-target@example.com", role=UserRole.UI_USER.value)
    authenticate_ui_client(auth_client, db_session, admin, mfa_verified=False)
    service = AuthSessionService(db_session)
    active_session = service.create_for_user(
        target,
        auth_type="password",
        ip_address="192.0.2.30",
        user_agent="pytest-active",
        mfa_verified=False,
    ).session
    expired_session = service.create_for_user(
        target,
        auth_type="oidc",
        ip_address="192.0.2.31",
        user_agent="pytest-expired",
        mfa_verified=False,
    ).session
    expired_session.idle_expires_at = utcnow() - timedelta(minutes=1)
    db_session.add(expired_session)
    db_session.commit()

    default_response = auth_client.get(f"/api/admin/users/{target.id}/security")
    history_response = auth_client.get(
        f"/api/admin/users/{target.id}/security?include_inactive_sessions=true"
    )

    assert default_response.status_code == 200
    assert [row["id"] for row in default_response.json()["sessions"]] == [active_session.id]
    assert history_response.status_code == 200
    history_ids = [row["id"] for row in history_response.json()["sessions"]]
    assert history_ids == [expired_session.id, active_session.id]
    db_session.refresh(expired_session)
    assert expired_session.revoked_at is None


def test_stale_admin_session_rejects_only_critical_link_decision(auth_client, db_session):
    _set_admin_passkey_policy(db_session, True)
    admin = _user(db_session, email="decision-admin@example.com", role=UserRole.UI_SUPERADMIN.value)
    target = _user(db_session, email="decision-target@example.com", role=UserRole.UI_USER.value)
    now = utcnow()
    db_session.add_all(
        [
            ExternalIdentityLinkRequest(
                id="reject-without-step-up",
                user_id=target.id,
                provider_type="oidc",
                provider_id="company",
                issuer="https://issuer.example.test",
                subject="reject-subject",
                email=target.email,
                status="pending",
                created_at=now,
                expires_at=now + timedelta(hours=1),
            ),
            ExternalIdentityLinkRequest(
                id="approve-with-step-up",
                user_id=target.id,
                provider_type="oidc",
                provider_id="company",
                issuer="https://issuer.example.test",
                subject="approve-subject",
                email=target.email,
                status="pending",
                created_at=now,
                expires_at=now + timedelta(hours=1),
            ),
        ]
    )
    db_session.commit()
    credentials = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=False)
    headers = trusted_origin_headers(csrf_token=credentials.csrf_token)

    rejected = auth_client.post(
        "/api/admin/identity/link-requests/reject-without-step-up",
        json={"approve": False},
        headers=headers,
    )
    approved = auth_client.post(
        "/api/admin/identity/link-requests/approve-with-step-up",
        json={"approve": True},
        headers=headers,
    )

    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    assert approved.status_code == 403
    assert approved.json()["detail"] == "Recent WebAuthn verification required"


def test_user_update_step_up_depends_on_persisted_security_change(auth_client, db_session):
    _set_admin_passkey_policy(db_session, True)
    admin = _user(db_session, email="user-guard-admin@example.com", role=UserRole.UI_SUPERADMIN.value)
    target = _user(db_session, email="user-guard-target@example.com", role=UserRole.UI_USER.value)
    credentials = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=False)
    headers = trusted_origin_headers(csrf_token=credentials.csrf_token)

    name_only = auth_client.patch(
        f"/api/admin/users/{target.id}",
        json={"full_name": "Updated Name"},
        headers=headers,
    )
    identical_role = auth_client.patch(
        f"/api/admin/users/{target.id}",
        json={"role": UserRole.UI_USER.value},
        headers=headers,
    )
    role_change = auth_client.patch(
        f"/api/admin/users/{target.id}",
        json={"role": UserRole.UI_NONE.value},
        headers=headers,
    )

    assert name_only.status_code == 200
    assert name_only.json()["full_name"] == "Updated Name"
    assert identical_role.status_code == 200
    assert role_change.status_code == 403
    assert role_change.json()["detail"] == "Recent WebAuthn verification required"

    _set_admin_passkey_policy(db_session, False)
    role_change_without_policy = auth_client.patch(
        f"/api/admin/users/{target.id}",
        json={"role": UserRole.UI_NONE.value},
        headers=headers,
    )
    assert role_change_without_policy.status_code == 200
    assert role_change_without_policy.json()["role"] == UserRole.UI_NONE.value


def test_user_multisite_permission_changes_require_recent_webauthn(auth_client, db_session):
    _set_admin_passkey_policy(db_session, True)
    admin = _user(db_session, email="multisite-guard-admin@example.com", role=UserRole.UI_SUPERADMIN.value)
    target = _user(db_session, email="multisite-guard-target@example.com", role=UserRole.UI_USER.value)
    credentials = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=False)
    headers = trusted_origin_headers(csrf_token=credentials.csrf_token)
    url = f"/api/admin/users/{target.id}"

    unchanged = auth_client.patch(url, json={"allow_multisite_endpoint_switching": False}, headers=headers)
    assert unchanged.status_code == 200
    blocked = auth_client.patch(url, json={"allow_multisite_endpoint_switching": True}, headers=headers)
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == "Recent WebAuthn verification required"

    clear_ui_client(auth_client)
    verified = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=True)
    granted = auth_client.patch(
        url,
        json={"allow_multisite_endpoint_switching": True},
        headers=trusted_origin_headers(csrf_token=verified.csrf_token),
    )
    assert granted.status_code == 200
    assert granted.json()["allow_multisite_endpoint_switching"] is True

    clear_ui_client(auth_client)
    stale = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=False)
    headers = trusted_origin_headers(csrf_token=stale.csrf_token)
    unchanged = auth_client.patch(url, json={"allow_multisite_endpoint_switching": True}, headers=headers)
    assert unchanged.status_code == 200
    blocked_revoke = auth_client.patch(url, json={"allow_multisite_endpoint_switching": False}, headers=headers)
    assert blocked_revoke.status_code == 403
    assert blocked_revoke.json()["detail"] == "Recent WebAuthn verification required"


def test_storage_endpoint_mutations_require_recent_webauthn_and_detection_rejects_bearer(
    auth_client,
    db_session,
    monkeypatch,
):
    _set_admin_passkey_policy(db_session, True)
    admin = _user(db_session, email="endpoint-guard-admin@example.com", role=UserRole.UI_SUPERADMIN.value)
    endpoint = StorageEndpoint(
        name="endpoint-guard",
        endpoint_url="https://endpoint-guard.example.test",
        provider=StorageProvider.CEPH.value,
        features=persisted_endpoint_features(),
        is_default=False,
        is_editable=True,
        service_identities=[service_identity("runtime", mode="managed")],
    )
    db_session.add(endpoint)
    db_session.commit()
    db_session.refresh(endpoint)
    credentials = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=False)
    headers = trusted_origin_headers(csrf_token=credentials.csrf_token)

    blocked_update = auth_client.patch(
        f"/api/admin/storage-endpoints/{endpoint.id}",
        json={"name": "endpoint-guard-renamed"},
        headers=headers,
    )
    blocked_create = auth_client.post(
        "/api/admin/storage-endpoints",
        json={
            "name": "endpoint-guard-new",
            "endpoint_url": "https://endpoint-guard-new.example.test",
            "provider": "ceph",
        },
        headers=headers,
    )
    assert blocked_update.status_code == 403
    assert blocked_update.json()["detail"] == "Recent WebAuthn verification required"
    assert blocked_create.status_code == 403
    assert blocked_create.json()["detail"] == "Recent WebAuthn verification required"

    clear_ui_client(auth_client)
    api_token, _ = ApiTokenService(db_session).create_for_user(
        admin,
        name="endpoint-detect-bearer",
        scopes=["admin:read", "admin:write"],
    )
    bearer_detection = auth_client.post(
        "/api/admin/storage-endpoints/detect-features",
        json={"endpoint_url": endpoint.endpoint_url},
        headers={"Authorization": f"Bearer {api_token}"},
    )
    assert bearer_detection.status_code == 401
    assert bearer_detection.json()["detail"] == "UI session required"

    verified = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=True)
    monkeypatch.setattr(
        "app.routers.admin.storage_endpoints.run_initial_healthchecks",
        lambda **_kwargs: None,
    )
    verified_update = auth_client.patch(
        f"/api/admin/storage-endpoints/{endpoint.id}",
        json={"name": "endpoint-guard-renamed"},
        headers=trusted_origin_headers(csrf_token=verified.csrf_token),
    )
    assert verified_update.status_code == 200
    assert verified_update.json()["name"] == "endpoint-guard-renamed"


@pytest.mark.parametrize("field", ["can_access_storage_ops", "allow_multisite_endpoint_switching"])
def test_group_access_mutations_require_recent_webauthn_but_descriptive_changes_do_not(
    auth_client,
    db_session,
    field,
):
    _set_admin_passkey_policy(db_session, True)
    admin = _user(db_session, email="group-guard-admin@example.com", role=UserRole.UI_SUPERADMIN.value)
    credentials = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=False)
    headers = trusted_origin_headers(csrf_token=credentials.csrf_token)

    descriptive_create = auth_client.post(
        "/api/admin/groups",
        json=_group_create_payload(
            name="Descriptive group",
            description="No access yet",
        ),
        headers=headers,
    )
    assert descriptive_create.status_code == 201
    group_id = descriptive_create.json()["id"]

    descriptive_update = auth_client.patch(
        f"/api/admin/groups/{group_id}",
        json={"description": "Still descriptive"},
        headers=headers,
    )
    assert descriptive_update.status_code == 200

    blocked_update = auth_client.patch(
        f"/api/admin/groups/{group_id}",
        json={field: True},
        headers=headers,
    )
    blocked_create = auth_client.post(
        "/api/admin/groups",
        json=_group_create_payload(
            name="Sensitive group",
            **{field: True},
        ),
        headers=headers,
    )
    assert blocked_update.status_code == 403
    assert blocked_update.json()["detail"] == "Recent WebAuthn verification required"
    assert blocked_create.status_code == 403
    assert blocked_create.json()["detail"] == "Recent WebAuthn verification required"

    clear_ui_client(auth_client)
    verified = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=True)
    verified_update = auth_client.patch(
        f"/api/admin/groups/{group_id}",
        json={field: True},
        headers=trusted_origin_headers(csrf_token=verified.csrf_token),
    )
    assert verified_update.status_code == 200
    assert verified_update.json()[field] is True


@pytest.mark.parametrize("principal_type", ["users", "groups"])
@pytest.mark.parametrize("resource_type", ["account", "s3_user"])
def test_hidden_browser_associations_require_step_up_only_when_changed(
    auth_client, db_session, principal_type, resource_type,
):
    _set_admin_passkey_policy(db_session, True)
    settings = load_app_settings_for_db(db_session)
    settings.general.browser_enabled = True
    settings.general.browser_root_enabled = False
    app_settings_service.save_app_settings_for_db(db_session, settings)
    admin = _user(db_session, email="hidden-browser-admin@example.test", role=UserRole.UI_SUPERADMIN.value)
    if principal_type == "users":
        principal = _user(db_session, email="hidden-browser-user@example.test", role=UserRole.UI_USER.value)
        owner = {"user_id": principal.id}
    else:
        principal = UiGroup(name="Hidden Browser group")
        db_session.add(principal)
        db_session.commit()
        owner = {"group_id": principal.id}

    account = make_s3_account(db_session, name="hidden-browser", rgw_access_key="AK", rgw_secret_key="SK")
    db_session.add(account)
    db_session.flush()
    if resource_type == "account":
        model = UserS3Account if principal_type == "users" else UiGroupS3Account
        row = model(**owner, account_id=account.id, browser_mode="personal_iam")
        manager_field, manager_grant, manager_absent = "manager_role", "account_administrator", None
    else:
        s3_user = S3User(
            name="hidden-browser-rgw-user", rgw_user_uid="browser-user",
            storage_endpoint_id=account.storage_endpoint_id,
            rgw_access_key="USER-AK", rgw_secret_key="USER-SK",
        )
        db_session.add(s3_user)
        db_session.flush()
        model = UserS3User if principal_type == "users" else UiGroupS3User
        row = model(**owner, s3_user_id=s3_user.id, manager_access=False, browser_mode="personal_key")
        manager_field, manager_grant, manager_absent = "manager_access", True, False
    db_session.add(row)
    db_session.commit()
    row_id, browser_mode = row.id, row.browser_mode
    url = f"/api/admin/{principal_type}/{principal.id}"
    field = f"{resource_type}_links"
    descriptive_field = "full_name" if principal_type == "users" else "description"

    def update(*, verified, status, links=None):
        clear_ui_client(auth_client)
        session = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=verified)
        response = auth_client.patch(
            url, json={field: links if links is not None else [], descriptive_field: "Updated"},
            headers=trusted_origin_headers(csrf_token=session.csrf_token),
        )
        assert response.status_code == status, response.text
        if status == 200:
            assert response.json()[descriptive_field] == "Updated"
        else:
            assert response.json()["detail"] == "Recent WebAuthn verification required"

    update(verified=False, status=200)
    db_session.refresh(row)
    assert row.browser_mode == browser_mode
    assert getattr(row, manager_field) == manager_absent

    setattr(row, manager_field, manager_grant)
    row.allow_manager_browser_data_access = True
    db_session.commit()
    grant = {
        f"{resource_type}_id": getattr(row, f"{resource_type}_id"),
        manager_field: manager_grant,
        "allow_manager_browser_data_access": True,
    }
    if resource_type == "account":
        grant["portal_role"] = None
    revoked_browser = {**grant, "browser_mode": None}
    update(verified=False, status=200, links=[revoked_browser, grant])
    db_session.refresh(row)
    assert row.browser_mode == browser_mode
    update(verified=False, status=403, links=[grant, revoked_browser])
    if principal_type == "users" and resource_type == "account":
        principal.role = UserRole.UI_NONE.value
        db_session.commit()
        update(verified=False, status=403, links=[grant])
        update(verified=True, status=200, links=[grant])
        db_session.refresh(principal)
        assert principal.role == UserRole.UI_USER.value
    update(verified=False, status=403)
    db_session.refresh(row)
    assert getattr(row, manager_field) == manager_grant
    assert row.allow_manager_browser_data_access
    update(verified=True, status=200)
    db_session.refresh(row)
    assert getattr(row, manager_field) == manager_absent
    assert not row.allow_manager_browser_data_access
    assert row.browser_mode == browser_mode

    settings = load_app_settings_for_db(db_session)
    settings.general.browser_root_enabled = True
    app_settings_service.save_app_settings_for_db(db_session, settings)
    update(verified=False, status=403)
    update(verified=True, status=200)
    assert db_session.get(model, row_id) is None


@pytest.mark.parametrize("principal_type", ["users", "groups"])
def test_openstack_cloud_associations_require_step_up_only_when_changed(
    auth_client, db_session, principal_type,
):
    _set_admin_passkey_policy(db_session, True)
    settings = load_app_settings_for_db(db_session)
    settings.general.openstack_enabled = True
    app_settings_service.save_app_settings_for_db(db_session, settings)
    admin = _user(
        db_session, email="openstack-guard-admin@example.test", role=UserRole.UI_SUPERADMIN.value,
    )
    clouds = [
        OpenStackCloud(name=name, auth_url="https://identity.example.test/v3", enabled=True)
        for name in ("Cloud A", "Cloud B")
    ]
    db_session.add_all(clouds)
    db_session.commit()
    cloud_ids = [cloud.id for cloud in clouds]
    stale = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=False)
    headers = trusted_origin_headers(csrf_token=stale.csrf_token)
    if principal_type == "users":
        principal_id = _user(
            db_session, email="openstack-guard-user@example.test", role=UserRole.UI_USER.value,
        ).id
    else:
        created = auth_client.post(
            "/api/admin/groups", json=_group_create_payload(name="OpenStack guard group"), headers=headers,
        )
        assert created.status_code == 201
        principal_id = created.json()["id"]
    url = f"/api/admin/{principal_type}/{principal_id}"
    descriptive_field = "description" if principal_type == "groups" else "full_name"

    def update(ids, request_headers, expected_status):
        response = auth_client.patch(
            url, json={"openstack_cloud_ids": ids, descriptive_field: "Updated"}, headers=request_headers,
        )
        assert response.status_code == expected_status, response.text
        if expected_status == 200:
            assert response.json()[descriptive_field] == "Updated"
            assert {cloud["id"] for cloud in response.json()["openstack_cloud_details"]} == set(ids)
        else:
            assert response.json()["detail"] == "Recent WebAuthn verification required"

    update([], headers, 200)
    update(cloud_ids, headers, 403)
    clear_ui_client(auth_client)
    verified = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=True)
    update(cloud_ids, trusted_origin_headers(csrf_token=verified.csrf_token), 200)
    clear_ui_client(auth_client)
    stale = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=False)
    headers = trusted_origin_headers(csrf_token=stale.csrf_token)
    update([cloud_ids[1], cloud_ids[0], cloud_ids[1]], headers, 200)
    update([cloud_ids[0]], headers, 403)
    update(cloud_ids, headers, 200)
    clear_ui_client(auth_client)
    verified = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=True)
    update([], trusted_origin_headers(csrf_token=verified.csrf_token), 200)
    settings = load_app_settings_for_db(db_session)
    settings.general.openstack_enabled = False
    app_settings_service.save_app_settings_for_db(db_session, settings)
    disabled = auth_client.patch(
        url, json={"openstack_cloud_ids": []}, headers=trusted_origin_headers(csrf_token=verified.csrf_token),
    )
    assert disabled.status_code == 403
    assert disabled.json()["detail"]["code"] == "feature_disabled"


@pytest.mark.parametrize("principal_type", ["users", "groups"])
@pytest.mark.parametrize("association", ["membership", "manager", "browser"])
def test_principal_association_no_op_is_not_replayed_after_authorization(
    auth_client, db_session, monkeypatch, principal_type, association,
):
    _set_admin_passkey_policy(db_session, True)
    admin = _user(db_session, email="principal-guard-admin@example.test", role=UserRole.UI_SUPERADMIN.value)
    user = _user(db_session, email="principal-guard-user@example.com", role=UserRole.UI_USER.value)
    group = UiGroup(name="Principal guard group")
    connection = S3Connection(
        created_by_user_id=admin.id,
        name="principal-guarded",
        is_shared=True,
        is_active=True,
        access_manager=True,
        access_browser=True,
        access_key_id="GUARDED-AK",
        secret_access_key="GUARDED-SK",
        **custom_endpoint_fields("https://principal-guard.example.test"),
    )
    db_session.add_all([group, connection])
    db_session.commit()
    is_user = principal_type == "users"
    principal_id = user.id if is_user else group.id
    if association == "membership":
        field = "group_ids" if is_user else "user_ids"
        details_field = "group_details" if is_user else "user_details"
        target_id = group.id if is_user else user.id
        association_delete = delete(UserUiGroup).where(
            UserUiGroup.user_id == user.id, UserUiGroup.group_id == group.id,
        )
    else:
        field = "s3_connection_ids" if association == "manager" else "browser_s3_connection_ids"
        details_field = "s3_connection_details"
        target_id = connection.id
        model = UserS3Connection if is_user else UiGroupS3Connection
        owner_column = model.user_id if is_user else model.group_id
        association_delete = delete(model).where(
            owner_column == principal_id, model.s3_connection_id == target_id,
        )
    service = UserUpdateService if is_user else UiGroupsService
    method_name = "update_user" if is_user else "update_group"
    original_update = getattr(service, method_name)
    revoke_before_write = False

    def update_with_concurrent_revocation(self, entity_id, payload):
        if revoke_before_write:
            self.db.execute(association_delete)
            self.db.commit()
            self.db.expire_all()
        return original_update(self, entity_id, payload)

    monkeypatch.setattr(service, method_name, update_with_concurrent_revocation)

    def update(ids, expected_status, *, verified=False, expected_ids=None):
        clear_ui_client(auth_client)
        session = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=verified)
        response = auth_client.patch(
            f"/api/admin/{principal_type}/{principal_id}",
            json={field: ids},
            headers=trusted_origin_headers(csrf_token=session.csrf_token),
        )
        assert response.status_code == expected_status, response.text
        if expected_status == 200:
            details = response.json()[details_field]
            if association != "membership":
                details = [item for item in details if item[f"{association}_access"]]
            assert {item["id"] for item in details} == set(ids if expected_ids is None else expected_ids)
        else:
            assert response.json()["detail"] == "Recent WebAuthn verification required"

    update([], 200)
    update([target_id], 403)
    update([target_id], 200, verified=True)
    update([target_id, target_id], 200)
    update([], 403)
    revoke_before_write = True
    update([target_id], 200, expected_ids=[])
    revoke_before_write = False
    update([target_id], 403)
    update([target_id], 200, verified=True)
    update([], 200, verified=True)


@pytest.mark.parametrize(
    ("principal_type", "field", "column", "initial", "concurrent"),
    [
        ("users", "email", "email", "scalar-guard-user@example.com", "new-scalar-guard@example.com"),
        ("users", "role", "role", UserRole.UI_USER.value, UserRole.UI_NONE.value),
        ("users", "is_active", "is_active", True, False),
        ("users", "browser_advanced_features_enabled", "browser_advanced_features_enabled", True, False),
        ("groups", "browser_advanced_features_enabled", "browser_advanced_features_enabled", True, False),
        ("users", "manager_tool_access", "can_access_manager_bucket_compare", True, False),
        ("groups", "manager_tool_access", "can_access_manager_bucket_compare", True, False),
    ],
)
def test_principal_security_no_op_is_not_replayed_after_authorization(
    auth_client, db_session, monkeypatch, principal_type, field, column, initial, concurrent,
):
    _set_admin_passkey_policy(db_session, True)
    admin = _user(db_session, email="scalar-guard-admin@example.test", role=UserRole.UI_SUPERADMIN.value)
    if principal_type == "users":
        principal = _user(db_session, email="scalar-guard-user@example.com", role=UserRole.UI_USER.value)
        model, service, method_name = User, UserUpdateService, "update_user"
    else:
        principal = UiGroup(name="Scalar guard group")
        db_session.add(principal)
        model, service, method_name = UiGroup, UiGroupsService, "update_group"
    setattr(principal, column, initial)
    db_session.commit()
    principal_id = principal.id
    original_update = getattr(service, method_name)
    change_before_write = False

    def update_with_concurrent_change(self, entity_id, payload):
        if change_before_write:
            self.db.execute(update(model).where(model.id == entity_id).values({column: concurrent}))
            self.db.commit()
            self.db.expire_all()
        return original_update(self, entity_id, payload)

    monkeypatch.setattr(service, method_name, update_with_concurrent_change)

    def patch(value, expected_status, *, verified=False, expected_value=None):
        clear_ui_client(auth_client)
        session = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=verified)
        body = {"bucket_compare": value} if field == "manager_tool_access" else value
        response = auth_client.patch(
            f"/api/admin/{principal_type}/{principal_id}",
            json={field: body},
            headers=trusted_origin_headers(csrf_token=session.csrf_token),
        )
        assert response.status_code == expected_status, response.text
        if expected_status == 200:
            db_session.refresh(principal)
            assert getattr(principal, column) == expected_value
        else:
            assert response.json()["detail"] == "Recent WebAuthn verification required"

    patch(concurrent, 403)
    patch(initial, 200, expected_value=initial)
    change_before_write = True
    patch(initial, 200, expected_value=concurrent)
    change_before_write = False
    patch(initial, 403)
    patch(initial, 200, verified=True, expected_value=initial)


def test_shared_connection_expansion_requires_recent_webauthn_but_revocation_does_not(
    auth_client,
    db_session,
    monkeypatch,
):
    monkeypatch.setattr(
        "app.services.s3_connection_capabilities_service.probe_connection_iam_options",
        lambda *_: False,
    )
    _set_admin_passkey_policy(db_session, True)
    admin = _user(db_session, email="connection-guard-admin@example.com", role=UserRole.UI_SUPERADMIN.value)
    connection = S3Connection(
        created_by_user_id=admin.id,
        name="guarded-shared",
        is_shared=True,
        is_active=True,
        access_manager=True,
        access_browser=False,
        access_key_id="GUARDED-AK",
        secret_access_key="GUARDED-SK",
        rgw_user_uid="alice",
        rgw_tenant="tenant-a",
        **custom_endpoint_fields("https://guarded-shared.example.test"),
    )
    removable = S3Connection(
        created_by_user_id=admin.id,
        name="guarded-removable",
        is_shared=True,
        is_active=True,
        access_manager=True,
        access_browser=False,
        access_key_id="REMOVABLE-AK",
        secret_access_key="REMOVABLE-SK",
        **custom_endpoint_fields("https://guarded-removable.example.test"),
    )
    db_session.add_all([connection, removable])
    db_session.commit()
    db_session.refresh(connection)
    db_session.refresh(removable)
    credentials = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=False)
    headers = trusted_origin_headers(csrf_token=credentials.csrf_token)

    name_only = auth_client.patch(
        f"/api/admin/s3-connections/{connection.id}",
        json={"name": "guarded-shared-renamed"},
        headers=headers,
    )
    unchanged_endpoint = auth_client.patch(
        f"/api/admin/s3-connections/{connection.id}",
        json={"endpoint_url": "https://guarded-shared.example.test/"},
        headers=headers,
    )
    changed_endpoint = auth_client.patch(
        f"/api/admin/s3-connections/{connection.id}",
        json={"endpoint_url": "https://guarded-replacement.example.test"},
        headers=headers,
    )
    deactivated = auth_client.patch(
        f"/api/admin/s3-connections/{connection.id}",
        json={"is_active": False},
        headers=headers,
    )
    deleted = auth_client.delete(
        f"/api/admin/s3-connections/{removable.id}",
        headers=headers,
    )
    blocked_reactivation = auth_client.patch(
        f"/api/admin/s3-connections/{connection.id}",
        json={"is_active": True},
        headers=headers,
    )
    blocked_create = auth_client.post(
        "/api/admin/s3-connections",
        json={
            "name": "guarded-created",
            "endpoint_url": "https://guarded-created.example.test",
            "access_key_id": "CREATED-AK",
            "secret_access_key": "CREATED-SK",
        },
        headers=headers,
    )

    assert name_only.status_code == 200
    assert unchanged_endpoint.status_code == 200
    assert unchanged_endpoint.json()["endpoint_url"] == "https://guarded-shared.example.test"
    assert unchanged_endpoint.json()["rgw_user_uid"] == "alice"
    assert changed_endpoint.status_code == 403
    assert changed_endpoint.json()["detail"] == "Recent WebAuthn verification required"
    db_session.refresh(connection)
    assert connection.custom_endpoint_url == "https://guarded-shared.example.test"
    assert connection.rgw_user_uid == "alice"
    assert deactivated.status_code == 200
    assert deleted.status_code == 204
    assert blocked_reactivation.status_code == 403
    assert blocked_reactivation.json()["detail"] == "Recent WebAuthn verification required"
    assert blocked_create.status_code == 403
    assert blocked_create.json()["detail"] == "Recent WebAuthn verification required"

    clear_ui_client(auth_client)
    verified = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=True)
    reactivated = auth_client.patch(
        f"/api/admin/s3-connections/{connection.id}",
        json={"is_active": True},
        headers=trusted_origin_headers(csrf_token=verified.csrf_token),
    )
    assert reactivated.status_code == 200
    updated_endpoint = auth_client.patch(
        f"/api/admin/s3-connections/{connection.id}",
        json={"endpoint_url": "https://guarded-replacement.example.test/"},
        headers=trusted_origin_headers(csrf_token=verified.csrf_token),
    )
    assert updated_endpoint.status_code == 200
    assert updated_endpoint.json()["endpoint_url"] == "https://guarded-replacement.example.test"
    assert updated_endpoint.json()["rgw_user_uid"] is None


@pytest.mark.parametrize("principal_type", ["user", "group"])
@pytest.mark.parametrize("axis", ["manager", "browser"])
def test_shared_connection_assignment_changes_require_recent_webauthn(
    auth_client, db_session, principal_type, axis,
):
    _set_admin_passkey_policy(db_session, True)
    admin = _user(db_session, email="assignment-admin@example.test", role=UserRole.UI_SUPERADMIN.value)
    if principal_type == "user":
        principal = _user(db_session, email="assignment-user@example.test", role=UserRole.UI_USER.value)
    else:
        principal = UiGroup(name="Assignment guard group")
        db_session.add(principal)
        db_session.flush()
    connection = S3Connection(
        created_by_user_id=admin.id,
        name="assignment-guarded",
        is_shared=True,
        is_active=True,
        access_manager=True,
        access_browser=True,
        access_key_id="GUARDED-AK",
        secret_access_key="GUARDED-SK",
        **custom_endpoint_fields("https://assignment.example.test"),
    )
    db_session.add(connection)
    db_session.commit()
    principal_id = principal.id
    field = f"{principal_type}_ids" if axis == "manager" else f"browser_{principal_type}_ids"
    url = f"/api/admin/s3-connections/{connection.id}"

    def update(ids, expected_status, *, verified=False):
        clear_ui_client(auth_client)
        session = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=verified)
        response = auth_client.patch(
            url, json={field: ids}, headers=trusted_origin_headers(csrf_token=session.csrf_token),
        )
        assert response.status_code == expected_status, response.text
        if expected_status == 200:
            details = response.json()[f"{principal_type}_details"]
            assert {detail["id"] for detail in details if detail[f"{axis}_access"]} == set(ids)
        elif expected_status == 403:
            assert response.json()["detail"] == "Recent WebAuthn verification required"

    update([], 200)
    update([principal_id], 403)
    update([principal_id], 200, verified=True)
    update([principal_id, principal_id], 200)
    update([], 403)
    update([], 200, verified=True)


@pytest.mark.parametrize(
    ("unchanged", "changed", "field", "expected"),
    [
        ({"rgw_user_uid": " alice "}, {"rgw_user_uid": "bob"}, "rgw_user_uid", "bob"),
        ({"rgw_tenant": " tenant_a "}, {"rgw_tenant": "tenant_b"}, "rgw_tenant", "tenant_b"),
        (
            {"rgw_account_id": " rgw00000000000000001 "},
            {"rgw_account_id": "rgw00000000000000002"},
            "rgw_account_id",
            "RGW00000000000000002",
        ),
        (
            {"rgw_account_id": "RGW00000000000000001"},
            {"rgw_account_id": None},
            "rgw_account_id",
            None,
        ),
    ],
)
def test_shared_connection_rgw_identity_change_requires_recent_webauthn(
    auth_client, db_session, unchanged, changed, field, expected,
):
    _set_admin_passkey_policy(db_session, True)
    admin = _user(db_session, email="identity-guard-admin@example.com", role=UserRole.UI_SUPERADMIN.value)
    connection = S3Connection(
        created_by_user_id=admin.id,
        name="identity-guarded",
        is_shared=True,
        is_active=True,
        access_manager=True,
        access_browser=False,
        access_key_id="GUARDED-AK",
        secret_access_key="GUARDED-SK",
        rgw_user_uid="alice",
        rgw_tenant="tenant_a",
        rgw_account_id="RGW00000000000000001",
        **custom_endpoint_fields("https://guarded-shared.example.test"),
    )
    db_session.add(connection)
    db_session.commit()
    connection_id = connection.id
    original = getattr(connection, field)
    credentials = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=False)
    headers = trusted_origin_headers(csrf_token=credentials.csrf_token)
    url = f"/api/admin/s3-connections/{connection_id}"

    same = auth_client.patch(url, json=unchanged, headers=headers)
    assert same.status_code == 200
    assert same.json()[field] == original

    denied = auth_client.patch(url, json=changed, headers=headers)
    assert denied.status_code == 403
    assert denied.json()["detail"] == "Recent WebAuthn verification required"
    db_session.refresh(connection)
    assert getattr(connection, field) == original

    clear_ui_client(auth_client)
    verified = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=True)
    updated = auth_client.patch(
        url, json=changed,
        headers=trusted_origin_headers(csrf_token=verified.csrf_token),
    )
    assert updated.status_code == 200
    assert updated.json()[field] == expected
    db_session.refresh(connection)
    assert getattr(connection, field) == expected


@pytest.mark.parametrize("tool", list(ManagerToolAccess.model_fields))
@pytest.mark.parametrize("current", [False, True])
def test_each_manager_tool_mutation_requires_recent_mfa(auth_client, db_session, tool, current):
    admin = _user(db_session, email="tool-guard-admin@example.com", role=UserRole.UI_SUPERADMIN.value)
    target = _user(db_session, email="tool-guard-target@example.com", role=UserRole.UI_USER.value)
    setattr(target, f"can_access_manager_{tool}", current)
    db_session.commit()
    _set_admin_passkey_policy(db_session, True)
    credentials = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=False)
    headers = trusted_origin_headers(csrf_token=credentials.csrf_token)
    unchanged_payload = {"manager_tool_access": {tool: current}}
    changed_payload = {"manager_tool_access": {tool: not current}}

    unchanged = auth_client.patch(f"/api/admin/users/{target.id}", json=unchanged_payload, headers=headers)
    assert unchanged.status_code == 200
    assert unchanged.json()["manager_tool_access"][tool] is current

    denied = auth_client.patch(f"/api/admin/users/{target.id}", json=changed_payload, headers=headers)
    assert denied.status_code == 403
    assert denied.json()["detail"] == "Recent WebAuthn verification required"
    db_session.refresh(target)
    assert getattr(target, f"can_access_manager_{tool}") is current

    clear_ui_client(auth_client)
    verified = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=True)
    updated = auth_client.patch(
        f"/api/admin/users/{target.id}",
        json=changed_payload,
        headers=trusted_origin_headers(csrf_token=verified.csrf_token),
    )
    assert updated.status_code == 200
    expected = ManagerToolAccess(**{tool: not current}).model_dump()
    assert updated.json()["manager_tool_access"] == expected
    db_session.refresh(target)
    assert getattr(target, f"can_access_manager_{tool}") is not current


def test_stale_session_must_step_up_for_user_creation_and_deletion(auth_client, db_session):
    _set_admin_passkey_policy(db_session, True)
    admin = _user(db_session, email="user-mutation-admin@example.com", role=UserRole.UI_SUPERADMIN.value)
    target = _user(db_session, email="user-mutation-target@example.com", role=UserRole.UI_USER.value)
    credentials = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=False)
    headers = trusted_origin_headers(csrf_token=credentials.csrf_token)

    created = auth_client.post(
        "/api/admin/users",
        json=_user_create_payload(
            email="blocked-create@example.com",
            password="correct horse battery staple",
        ),
        headers=headers,
    )
    deleted = auth_client.delete(f"/api/admin/users/{target.id}", headers=headers)

    assert created.status_code == 403
    assert deleted.status_code == 403
    assert db_session.scalar(select(User).where(User.id == target.id)) is not None


def test_authentication_setting_change_is_guarded_before_side_effects(auth_client, db_session, monkeypatch):
    @contextmanager
    def settings_session():
        yield db_session

    monkeypatch.setattr(app_settings_service, "_open_settings_session", settings_session)
    _set_admin_passkey_policy(db_session, True)
    admin = _user(db_session, email="settings-guard-admin@example.com", role=UserRole.UI_SUPERADMIN.value)
    credentials = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=False)
    headers = trusted_origin_headers(csrf_token=credentials.csrf_token)
    current = load_app_settings_for_db(db_session)

    unchanged = auth_client.put(
        "/api/admin/settings",
        json=current.model_dump(mode="json"),
        headers=headers,
    )
    weakened = current.model_copy(deep=True)
    weakened.general.require_passkey_for_admins = False
    disabling_policy = auth_client.put(
        "/api/admin/settings",
        json=weakened.model_dump(mode="json"),
        headers=headers,
    )

    assert unchanged.status_code == 200
    assert disabling_policy.status_code == 403
    assert disabling_policy.json()["detail"] == "Recent WebAuthn verification required"
    assert load_app_settings_for_db(db_session).general.require_passkey_for_admins is True


def test_public_password_reset_setting_change_is_guarded_before_side_effects(auth_client, db_session, monkeypatch):
    @contextmanager
    def settings_session():
        yield db_session

    monkeypatch.setattr(app_settings_service, "_open_settings_session", settings_session)
    _set_admin_passkey_policy(db_session, True)
    admin = _user(db_session, email="reset-switch-admin@example.com", role=UserRole.UI_SUPERADMIN.value)
    credentials = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=False)
    headers = trusted_origin_headers(csrf_token=credentials.csrf_token)
    current = load_app_settings_for_db(db_session)
    assert current.general.allow_public_password_reset_request is False

    enabling = current.model_copy(deep=True)
    enabling.general.allow_public_password_reset_request = True
    guarded = auth_client.put(
        "/api/admin/settings",
        json=enabling.model_dump(mode="json"),
        headers=headers,
    )

    assert guarded.status_code == 403
    assert guarded.json()["detail"] == "Recent WebAuthn verification required"
    assert load_app_settings_for_db(db_session).general.allow_public_password_reset_request is False

    # Without the admin passkey requirement the interactive superadmin session
    # satisfies the same guard, and the switch persists.
    _set_admin_passkey_policy(db_session, False)
    fresh = load_app_settings_for_db(db_session)
    enabling_now = fresh.model_copy(deep=True)
    enabling_now.general.allow_public_password_reset_request = True
    allowed = auth_client.put(
        "/api/admin/settings",
        json=enabling_now.model_dump(mode="json"),
        headers=headers,
    )

    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["general"]["allow_public_password_reset_request"] is True
    assert load_app_settings_for_db(db_session).general.allow_public_password_reset_request is True


@pytest.mark.parametrize("role,verified,expected", [
    (UserRole.UI_USER.value, True, 403),
    (UserRole.UI_ADMIN.value, True, 403),
    (UserRole.UI_SUPERADMIN.value, False, 403),
    (UserRole.UI_SUPERADMIN.value, True, 200),
])
@pytest.mark.parametrize("initial", [False, True])
@pytest.mark.parametrize("feature_field", ["ceph_admin_enabled", "openstack_enabled"])
def test_sensitive_global_toggle_requires_superadmin_and_recent_mfa(
    auth_client, db_session, monkeypatch, role, verified, expected, initial, feature_field,
):
    @contextmanager
    def settings_session():
        yield db_session

    monkeypatch.setattr(app_settings_service, "_open_settings_session", settings_session)
    _set_admin_passkey_policy(db_session, True)
    current = load_app_settings_for_db(db_session)
    setattr(current.general, feature_field, initial)
    app_settings_service.save_app_settings_for_db(db_session, current)
    actor = _user(db_session, email="ceph-settings-guard@example.com", role=role)
    credentials = authenticate_ui_client(auth_client, db_session, actor, mfa_verified=verified)

    def unexpected_rgw(**kwargs):
        raise AssertionError("Changing global enablement must not contact RGW")

    monkeypatch.setattr("app.services.rgw_admin.get_rgw_admin_client", unexpected_rgw)
    requested = current.model_copy(deep=True)
    setattr(requested.general, feature_field, not initial)
    response = auth_client.put(
        "/api/admin/settings", json=requested.model_dump(mode="json"),
        headers=trusted_origin_headers(csrf_token=credentials.csrf_token),
    )
    assert response.status_code == expected
    assert getattr(load_app_settings_for_db(db_session).general, feature_field) is (not initial if expected == 200 else initial)


def test_ceph_admin_activation_route_is_removed(auth_client):
    assert "/api/admin/settings/ceph-admin" not in app.openapi()["paths"]


def test_bearer_token_is_denied_on_direct_identity_routes(auth_client, db_session):
    admin = _user(db_session, email="automation-exception@example.com", role=UserRole.UI_SUPERADMIN.value)
    api_token, _ = ApiTokenService(db_session).create_for_user(
        admin,
        name="automation-exception",
        scopes=["admin:read", "admin:write"],
    )
    clear_ui_client(auth_client)
    authorization = {"Authorization": f"Bearer {api_token}"}

    direct = auth_client.get("/api/admin/users/options", headers=authorization)
    assert direct.status_code == 401
    assert direct.json()["detail"] == "UI session required"


def test_bearer_token_cannot_perform_sensitive_access_mutations(auth_client, db_session):
    admin = _user(db_session, email="sensitive-bearer@example.com", role=UserRole.UI_SUPERADMIN.value)
    api_token, _ = ApiTokenService(db_session).create_for_user(
        admin,
        name="sensitive-bearer",
        scopes=["admin:read", "admin:write"],
    )
    clear_ui_client(auth_client)
    authorization = {"Authorization": f"Bearer {api_token}"}

    group_response = auth_client.post(
        "/api/admin/groups",
        json=_group_create_payload(
            name="Bearer sensitive group",
            can_access_storage_ops=True,
        ),
        headers=authorization,
    )
    connection_response = auth_client.post(
        "/api/admin/s3-connections",
        json={
            "name": "Bearer sensitive connection",
            "endpoint_url": "https://bearer-sensitive.example.test",
            "access_key_id": "BEARER-AK",
            "secret_access_key": "BEARER-SK",
        },
        headers=authorization,
    )
    endpoint_response = auth_client.post(
        "/api/admin/storage-endpoints",
        json={
            "name": "Bearer sensitive endpoint",
            "endpoint_url": "https://bearer-endpoint.example.test",
            "provider": "ceph",
        },
        headers=authorization,
    )

    for response in (group_response, connection_response, endpoint_response):
        assert response.status_code == 401
        assert response.json()["detail"] == "UI session required"


@pytest.mark.parametrize(
    ("path", "payload"),
    [
        (
            "/api/admin/settings/oidc/providers",
            {
                "provider_id": "guarded-oidc",
                "display_name": "Guarded OIDC",
                "discovery_url": "https://issuer.example.test/.well-known/openid-configuration",
                "client_id": "client-id",
                "redirect_uri": "https://app.example.test/auth/callback",
                "scopes": ["openid"],
                "prompt": None,
                "enabled": True,
                "icon_url": None,
                "use_pkce": True,
                "use_nonce": True,
                "linking_policy": "manual",
                "trusted_email_domains": [],
            },
        ),
        (
            "/api/admin/settings/ldap/providers",
            {
                "provider_id": "guarded-ldap",
                "display_name": "Guarded LDAP",
                "url": "ldaps://ldap.example.test",
                "bind_dn": "",
                "bind_password": "",
                "user_base_dn": "ou=people,dc=example,dc=test",
                "user_filter": "(uid={username})",
                "email_attribute": "mail",
                "name_attribute": "displayName",
                "subject_attribute": None,
                "start_tls": False,
                "tls_verify": True,
                "tls_ca_file": None,
                "allow_legacy_tls": False,
                "timeout_seconds": 5,
                "enabled": True,
                "allow_insecure": False,
            },
        ),
    ],
)
def test_oidc_and_ldap_mutations_require_recent_passkey(auth_client, db_session, path, payload):
    _set_admin_passkey_policy(db_session, True)
    admin = _user(db_session, email=f"provider-guard-{payload['provider_id']}@example.com", role=UserRole.UI_SUPERADMIN.value)
    credentials = authenticate_ui_client(auth_client, db_session, admin, mfa_verified=False)

    response = auth_client.post(
        path,
        json=payload,
        headers=trusted_origin_headers(csrf_token=credentials.csrf_token),
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "Recent WebAuthn verification required"

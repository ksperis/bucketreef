# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import hashlib
import sqlite3
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.db import AuditLog, ExternalIdentity, Organization, UiGroup, UiUserInvitation, User, UserOrganizationAdminGrant
from app.main import app
from app.routers import auth_common
from app.routers.dependencies import get_current_ui_admin
from app.services.app_settings_service import load_app_settings_for_db, save_app_settings_for_db
from app.services.smtp_mailer import SMTPMailer
from app.services.user_invitation_email import InvitationConfigurationError, invitation_origin
from app.services.user_invitation_service import UserInvitationService
from app.utils.time import utcnow
from tests.auth_test_utils import authenticate_ui_client, clear_ui_client, trusted_origin_headers


ADMIN = "/api/admin/users"
ACCEPT = "/api/auth/invitations/accept"
PASSWORD = "a local test password"
INVALID = {"detail": {"code": "invitation_unavailable"}}


def _session(client, db, user, *, mfa_verified=True):
    clear_ui_client(client)
    session = authenticate_ui_client(client, db, user, mfa_verified=mfa_verified)
    return trusted_origin_headers(csrf_token=session.csrf_token)


@pytest.fixture
def admin(client, db_session, monkeypatch):
    monkeypatch.delitem(app.dependency_overrides, get_current_ui_admin)
    user = User(email="operator@example.com", role="ui_superadmin")
    db_session.add(user)
    db_session.commit()
    return user, _session(client, db_session, user)


@pytest.fixture
def smtp_outbox(db_session, monkeypatch):
    settings = load_app_settings_for_db(db_session)
    settings.general.quota_alerts_enabled = False
    settings.quota_notifications.smtp_host = "127.0.0.1"
    settings.quota_notifications.smtp_from_email = "bucketreef@example.com"
    save_app_settings_for_db(db_session, settings)
    monkeypatch.setattr(get_settings(), "smtp_password", None)
    outbox = []

    def capture(_mailer, *, recipients, subject, body):
        assert not db_session.in_transaction()
        outbox.append((recipients, subject, body))

    monkeypatch.setattr(SMTPMailer, "send", capture)
    return outbox


def _admin_payload(email, *, role="ui_user", **fields):
    return {
        "email": email, "role": role, "can_access_ceph_admin": False, "can_access_storage_ops": False,
        "can_create_manual_private_connections": False, "allow_multisite_endpoint_switching": False,
        "manager_tool_access": {}, "browser_advanced_features_enabled": False, **fields,
    }


def _invite(client, headers, email, **fields):
    result = client.post(f"{ADMIN}/invitations", headers=headers, json=_admin_payload(email, **fields))
    assert result.status_code == 201, result.json()
    return result.json()


def _token(message):
    return parse_qs(urlsplit(message[2].splitlines()[-1]).fragment)["token"][0]


def _accept(client, token, password=PASSWORD):
    return client.post(ACCEPT, headers=trusted_origin_headers(), json={"token": token, "password": password})


def _resend(client, headers, user_id):
    return client.post(f"{ADMIN}/{user_id}/invitation/resend", headers=headers)


def _revoke(client, headers, user_id):
    return client.post(f"{ADMIN}/{user_id}/invitation/revoke", headers=headers, json={"confirmed": True})


@pytest.mark.parametrize("require_passkey", [False, True])
def test_invitation_activates_without_session_and_preserves_normal_login_policy(
    client, db_session, admin, smtp_outbox, caplog, require_passkey,
):
    operator, headers = admin
    settings = load_app_settings_for_db(db_session)
    settings.general.require_passkey_for_users = require_passkey
    save_app_settings_for_db(db_session, settings)
    group = UiGroup(name="Invited group")
    db_session.add(group)
    db_session.commit()

    created = _invite(client, headers, "Invited@Example.com", language="fr-FR", group_ids=[group.id])
    assert created["email"] == "invited@example.com"
    assert created["is_active"] is False
    assert created["has_local_password"] is False
    assert created["group_details"] == [{"id": group.id, "name": group.name}]
    assert created["invitation"]["state"] == "pending"
    assert created["invitation"]["delivery"] == "sent"
    assert smtp_outbox[0][0:2] == (["invited@example.com"], "Votre invitation BucketReef")
    assert "48 heures" in smtp_outbox[0][2]
    token = _token(smtp_outbox[0])

    persisted = db_session.get(UiUserInvitation, created["id"])
    assert persisted.expires_at - persisted.issued_at == timedelta(hours=48)
    assert persisted.token_digest == hashlib.sha256(token.encode()).hexdigest()
    assert db_session.get(User, created["id"]).hashed_password is None
    assert client.get(ADMIN, params={"search": created["email"]}).json()["items"][0]["invitation"]["state"] == "pending"

    clear_ui_client(client)
    sign_in = {"username": created["email"], "password": PASSWORD}
    assert client.post("/api/auth/login", headers=trusted_origin_headers(), data=sign_in).status_code == 401
    assert client.post(ACCEPT, headers={"Origin": "https://other.example.com"}, json={"token": token, "password": PASSWORD}).status_code == 403
    assert _accept(client, token, "short").status_code == 400
    invalid_payload = client.post(
        ACCEPT, headers=trusted_origin_headers(), json={"token": [token], "password": [PASSWORD], token: token},
    )
    assert invalid_payload.status_code == 422
    assert token not in invalid_payload.text and PASSWORD not in invalid_payload.text
    accepted = _accept(client, token)
    assert accepted.status_code == 204
    assert accepted.headers["cache-control"] == "no-store"
    assert "set-cookie" not in accepted.headers
    assert client.get("/api/auth/session").status_code == 401
    assert _accept(client, token).json() == INVALID
    late_revocation = _revoke(client, _session(client, db_session, operator), created["id"])
    assert late_revocation.status_code == 409
    assert late_revocation.json()["detail"]["code"] == "invitation_already_accepted"
    clear_ui_client(client)
    login = client.post("/api/auth/login", headers=trusted_origin_headers(), data=sign_in).json()
    assert login["status"] == ("mfa_enrollment_required" if require_passkey else "authenticated")
    if not require_passkey:
        assert login["user"]["invitation"] is None
        assert login["user"]["group_details"] == created["group_details"]

    db_session.expire_all()
    assert db_session.get(UiUserInvitation, created["id"]).token_digest is None
    logs = db_session.scalars(select(AuditLog).where(AuditLog.action.like("ui_user_invitation_%"))).all()
    assert {row.action for row in logs} >= {
        "ui_user_invitation_issued", "ui_user_invitation_smtp", "ui_user_invitation_accepted",
    }
    assert all(token not in str(row.audit_metadata) and PASSWORD not in str(row.audit_metadata) for row in logs)
    assert token not in caplog.text and PASSWORD not in caplog.text


def test_duplicate_protected_roles_and_missing_settings_do_not_create_accounts(client, db_session, admin):
    operator, headers = admin
    result = client.post(f"{ADMIN}/invitations", headers=headers, json=_admin_payload("missing@example.com"))
    assert result.status_code == 503
    assert result.json()["detail"]["code"] == "invitation_configuration"
    # The stored address is canonical after migration 0306; the invitation
    # payload below still carries a case variant to prove the duplicate check
    # normalizes its input.
    db_session.add(User(email="existing@example.com", is_active=False))
    db_session.commit()
    taken = client.post(f"{ADMIN}/invitations", headers=headers, json=_admin_payload("existing@example.COM"))
    assert taken.status_code == 409
    assert taken.json()["detail"] == "Email address is unavailable."
    operator.role = "ui_admin"
    db_session.commit()
    headers = _session(client, db_session, operator)
    denied = client.post(f"{ADMIN}/invitations", headers=headers, json=_admin_payload("another@example.com", role="ui_admin"))
    assert denied.status_code == 403
    assert len(db_session.scalars(select(User)).all()) == 2
    assert db_session.scalars(select(UiUserInvitation)).all() == []


def test_resend_rotates_expired_link_and_preserves_language_then_revoke(client, db_session, admin, smtp_outbox):
    _, headers = admin
    user = _invite(client, headers, "expiry@example.com", language="de")
    old_token = _token(smtp_outbox[-1])
    row = db_session.get(UiUserInvitation, user["id"])
    row.expires_at = utcnow() - timedelta(seconds=1)
    db_session.commit()

    assert _accept(client, old_token).json() == INVALID
    assert _accept(client, "unknown").json() == INVALID
    resent = _resend(client, headers, user["id"])
    assert resent.status_code == 200 and resent.json()["invitation"]["state"] == "pending"
    new_token = _token(smtp_outbox[-1])
    assert old_token != new_token
    assert smtp_outbox[-1][1] == "Ihre BucketReef-Einladung"
    assert _accept(client, old_token).json() == INVALID
    rejected_confirmation = client.post(f"{ADMIN}/{user['id']}/invitation/revoke", headers=headers, json={"confirmed": False})
    assert rejected_confirmation.status_code == 422
    revoked = _revoke(client, headers, user["id"])
    assert revoked.status_code == 200 and revoked.json()["invitation"]["state"] == "revoked"
    assert _accept(client, new_token).json() == INVALID
    assert _resend(client, headers, user["id"]).status_code == 409
    assert not db_session.get(User, user["id"]).is_active


def test_scope_changes_and_other_credentials_invalidate_outstanding_links(client, db_session, admin, smtp_outbox):
    _, headers = admin
    created = _invite(client, headers, "changing@example.com")
    email_token = _token(smtp_outbox[-1])
    path = f"{ADMIN}/{created['id']}"
    updated = client.patch(path, headers=headers, json={"email": "renamed@example.com", "role": "ui_none"})
    assert updated.status_code == 200 and updated.json()["invitation"]["state"] == "needs_resend"
    assert _accept(client, email_token).json() == INVALID
    assert client.patch(path, headers=headers, json={"email": created["email"], "role": "ui_user"}).status_code == 200
    assert _accept(client, email_token).json() == INVALID

    assert _resend(client, headers, created["id"]).status_code == 200
    linked_token = _token(smtp_outbox[-1])
    db_session.add(ExternalIdentity(
        id="federated-invitation-test", user_id=created["id"], provider_type="ldap", provider_id="test",
        subject="uid=federated-user", email=created["email"], link_source="administrator",
    ))
    db_session.commit()
    assert _accept(client, linked_token).json() == INVALID
    assert _resend(client, headers, created["id"]).status_code == 409

    alternate = _invite(client, headers, "manual@example.com")
    manual_token = _token(smtp_outbox[-1])
    manual_path = f"{ADMIN}/{alternate['id']}"
    assert client.patch(manual_path, headers=headers, json={"is_active": True}).status_code == 200
    assert client.patch(manual_path, headers=headers, json={"is_active": False}).status_code == 200
    assert _accept(client, manual_token).json() == INVALID
    assert _resend(client, headers, alternate["id"]).status_code == 409
    assert client.delete(manual_path, headers=headers).status_code == 204
    assert db_session.get(UiUserInvitation, alternate["id"]) is None


def test_org_invitation_is_scoped_and_acceptance_waits_for_active_organization(client, db_session, smtp_outbox):
    settings = load_app_settings_for_db(db_session)
    settings.general.organizations_enabled = True
    save_app_settings_for_db(db_session, settings)
    a, b = Organization(name="Research"), Organization(name="Private")
    delegate = User(email="delegate@example.com", role="ui_user")
    db_session.add_all([a, b, delegate])
    db_session.flush()
    db_session.add(UserOrganizationAdminGrant(organization_id=a.id, user_id=delegate.id))
    db_session.commit()
    headers = _session(client, db_session, delegate)

    path = f"/api/organizations/{a.id}/users"
    payload = {"email": "org.member@example.com", "language": "zh"}
    assert client.post(f"/api/organizations/{b.id}/users/invitations", headers=headers, json=payload).status_code == 404
    assert client.post(f"{path}/invitations", headers=headers, json={**payload, "role": "ui_admin"}).status_code == 422
    creation = client.post(f"{path}/invitations", headers=headers, json=payload)
    assert creation.status_code == 201
    member_id = creation.json()["id"]
    user = db_session.get(User, member_id)
    assert not user.is_active and user.role == "ui_user" and user.organization_id == a.id
    assert smtp_outbox[-1][1] == "您的 BucketReef 邀请"
    assert f"组织：{a.name}" in smtp_outbox[-1][2]
    token = _token(smtp_outbox[-1])
    assert client.post(
        f"/api/organizations/{b.id}/users/{member_id}/invitation/revoke", headers=headers, json={"confirmed": True},
    ).status_code == 404
    invited_inventory = client.get(f"/api/organizations/{a.id}/users").json()["items"]
    assert next(item for item in invited_inventory if item["id"] == member_id)["invitation"]["can_resend"]

    a.is_active = False
    db_session.commit()
    assert _accept(client, token).json() == INVALID
    a.is_active = True
    db_session.commit()
    assert _accept(client, token).status_code == 204
    assert client.post(f"{path}/{member_id}/invitation/resend", headers=headers).status_code == 409


def test_interrupted_delivery_checkpoint_and_sqlite_retry_do_not_replay_smtp(
    client, db_session, admin, smtp_outbox, monkeypatch,
):
    _, headers = admin
    checkpoint = UserInvitationService._checkpoint_delivery
    invocations = 0

    def busy_once(db, attempt, outcome):
        nonlocal invocations
        invocations += 1
        checkpoint(db, attempt, outcome)
        if invocations == 1:
            busy = sqlite3.OperationalError("database is locked")
            busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
            raise OperationalError("busy checkpoint", {}, busy)

    monkeypatch.setattr(UserInvitationService, "_checkpoint_delivery", staticmethod(busy_once))
    user = _invite(client, headers, "retry@example.com")
    assert invocations == 2 and len(smtp_outbox) == 1
    assert user["invitation"]["delivery"] == "sent"

    def unavailable(*_args):
        raise OperationalError("checkpoint unavailable", {}, RuntimeError("unavailable"))

    monkeypatch.setattr(UserInvitationService, "_checkpoint_delivery", staticmethod(unavailable))
    interrupted = _invite(client, headers, "interrupted@example.com")
    interrupted_id = interrupted["id"]
    assert interrupted["invitation"]["delivery"] == "sending"
    assert _resend(client, headers, interrupted_id).status_code == 409
    row = db_session.get(UiUserInvitation, interrupted_id)
    row.send_deadline = utcnow() - timedelta(seconds=1)
    db_session.commit()
    visible = client.get(ADMIN, params={"search": "interrupted@example.com"}).json()["items"][0]
    assert visible["invitation"]["delivery"] == "uncertain" and visible["invitation"]["can_resend"]
    monkeypatch.setattr(UserInvitationService, "_checkpoint_delivery", staticmethod(checkpoint))
    assert _resend(client, headers, interrupted_id).json()["invitation"]["delivery"] == "sent"
    assert len(smtp_outbox) == 3


def test_smtp_timeout_reports_uncertain_and_does_not_log_relay_data(client, admin, smtp_outbox, monkeypatch, caplog):
    _, headers = admin

    def timeout(*_args, **_kwargs):
        raise TimeoutError("private SMTP payload")

    monkeypatch.setattr(SMTPMailer, "send", timeout)
    user = _invite(client, headers, "uncertain@example.com", language="unknown")
    assert user["invitation"]["delivery"] == "uncertain"
    assert not user["is_active"] and user["invitation"]["can_resend"]
    assert "private SMTP payload" not in caplog.text


def test_invitation_acceptance_uses_the_auth_rate_limit(client, monkeypatch):
    monkeypatch.setattr(auth_common.settings, "login_rate_limit_max_attempts", 2)
    for token in ("bad-token-one", "bad-token-two"):
        assert _accept(client, token).json() == INVALID
    limited = _accept(client, "bad-token-three")
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) > 0


def test_split_origin_is_trusted_and_privileged_users_use_admin_origin(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "public_origin", "https://admin.example.com")
    monkeypatch.setattr(settings, "public_origins", ["https://ui.example.com", "http://localhost:4173"])
    monkeypatch.setattr(settings, "ui_invitation_origin", "https://ui.example.com")
    assert invitation_origin("ui_user") == "https://ui.example.com"
    assert invitation_origin("ui_admin") == "https://admin.example.com"
    for origin in ("https://untrusted.example.com", "http://localhost:4173", "https://ui.example.com/path"):
        monkeypatch.setattr(settings, "ui_invitation_origin", origin)
        with pytest.raises(InvitationConfigurationError):
            invitation_origin("ui_user")

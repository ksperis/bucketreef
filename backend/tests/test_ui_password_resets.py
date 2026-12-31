# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import hashlib
import json
import smtplib
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.security import get_password_hash, verify_password
from app.db import AuditLog, AuthSession, Organization, UiUserPasswordReset, User, UserOrganizationAdminGrant
from app.main import app
from app.models.user_password_reset import PASSWORD_RESET_REQUEST_MESSAGE
from app.routers import auth_common
from app.routers.dependencies import get_current_ui_admin
from app.services.app_settings_service import load_app_settings_for_db, save_app_settings_for_db
from app.services.auth_session_service import AuthSessionService
from app.services.smtp_mailer import SMTPMailer
from app.utils.time import utcnow
from tests.auth_test_utils import authenticate_ui_client, clear_ui_client, trusted_origin_headers


ADMIN = "/api/admin/users"
ACCEPT = "/api/auth/password-reset/accept"
REQUEST = "/api/auth/password-reset/request"
OLD_PASSWORD = "an existing local password"
NEW_PASSWORD = "a new local test password"
UNAVAILABLE = {"detail": {"code": "password_reset_unavailable"}}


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

    def capture(_mailer, *, recipients, subject, body, html_body=None):
        assert not db_session.in_transaction()
        outbox.append((recipients, subject, body, html_body))

    monkeypatch.setattr(SMTPMailer, "send", capture)
    return outbox


def _seed_user(db, email, *, password=OLD_PASSWORD, **fields):
    user = User(
        email=email,
        role="ui_user",
        is_active=fields.pop("is_active", True),
        hashed_password=get_password_hash(password) if password else None,
        **fields,
    )
    db.add(user)
    db.commit()
    return user


def _request_reset(client, headers, user_id):
    return client.post(f"{ADMIN}/{user_id}/password-reset", headers=headers)


def _revoke_reset(client, headers, user_id):
    return client.post(f"{ADMIN}/{user_id}/password-reset/revoke", headers=headers, json={"confirmed": True})


def _security(client, headers, user_id):
    response = client.get(f"{ADMIN}/{user_id}/security", headers=headers)
    assert response.status_code == 200, response.json()
    return response.json()


def _token(message):
    return parse_qs(urlsplit(message[2].splitlines()[-1]).fragment)["token"][0]


def _accept(client, token, password=NEW_PASSWORD):
    return client.post(ACCEPT, headers=trusted_origin_headers(), json={"token": token, "password": password})


def test_password_reset_link_replaces_local_password_and_revokes_sessions(
    client, db_session, admin, smtp_outbox, caplog,
):
    operator, headers = admin
    member = _seed_user(db_session, "member@example.com")
    AuthSessionService(db_session).create_for_user(
        member, auth_type="test", ip_address="testclient", user_agent="pytest", mfa_verified=True,
    )
    db_session.commit()
    previous_auth_version = member.auth_version

    assert _security(client, headers, member.id)["password_reset"] is None
    assert _request_reset(client, headers, member.id).status_code == 204
    assert smtp_outbox[0][0:2] == (["member@example.com"], "Your BucketReef password reset")
    assert "/reset-password#token=" in smtp_outbox[0][2]
    token = _token(smtp_outbox[0])
    reset_html = smtp_outbox[0][3]
    assert reset_html is not None
    assert "Reset my password" in reset_html
    assert f"/reset-password#token={token}" in reset_html
    assert "30 minutes" in reset_html

    persisted = db_session.get(UiUserPasswordReset, member.id)
    assert persisted.expires_at - persisted.issued_at == timedelta(minutes=30)
    assert persisted.token_digest == hashlib.sha256(token.encode()).hexdigest()
    assert persisted.consumed_at is None and persisted.revoked_at is None
    # Issuing the link keeps the current password and sessions valid.
    db_session.expire_all()
    assert verify_password(OLD_PASSWORD, db_session.get(User, member.id).hashed_password)
    assert db_session.get(User, member.id).auth_version == previous_auth_version

    detail = _security(client, headers, member.id)["password_reset"]
    assert detail["state"] == "pending" and detail["delivery"] == "sent"
    assert detail["can_resend"] and detail["can_revoke"]

    # A password-policy failure keeps the link pending and consumes nothing.
    assert _accept(client, token, "short").status_code == 400
    assert _security(client, headers, member.id)["password_reset"]["state"] == "pending"
    # An untrusted origin cannot consume the link.
    rejected_origin = client.post(
        ACCEPT, headers={"Origin": "https://other.example.com"}, json={"token": token, "password": NEW_PASSWORD},
    )
    assert rejected_origin.status_code == 403

    accepted = _accept(client, token)
    assert accepted.status_code == 204
    assert accepted.headers["cache-control"] == "no-store"
    assert "set-cookie" not in accepted.headers
    assert _accept(client, token).json() == UNAVAILABLE

    db_session.expire_all()
    refreshed = db_session.get(User, member.id)
    assert refreshed.auth_version == previous_auth_version + 1
    assert verify_password(NEW_PASSWORD, refreshed.hashed_password)
    assert not verify_password(OLD_PASSWORD, refreshed.hashed_password)
    revoked = db_session.scalars(select(AuthSession).where(AuthSession.user_id == member.id)).all()
    assert revoked and all(row.revoked_at is not None and row.revoke_reason == "password_reset" for row in revoked)
    assert persisted.token_digest is None and persisted.consumed_at is not None

    clear_ui_client(client)
    assert client.post(
        "/api/auth/login", headers=trusted_origin_headers(),
        data={"username": "member@example.com", "password": OLD_PASSWORD},
    ).status_code == 401
    login = client.post(
        "/api/auth/login", headers=trusted_origin_headers(),
        data={"username": "member@example.com", "password": NEW_PASSWORD},
    ).json()
    assert login["status"] == "authenticated"

    logs = db_session.scalars(select(AuditLog).where(AuditLog.action.like("ui_user_password_reset_%"))).all()
    assert {row.action for row in logs} >= {
        "ui_user_password_reset_issued", "ui_user_password_reset_smtp", "ui_user_password_reset_completed",
    }
    assert all(token not in str(row.audit_metadata) and NEW_PASSWORD not in str(row.audit_metadata) for row in logs)
    assert token not in caplog.text and NEW_PASSWORD not in caplog.text and OLD_PASSWORD not in caplog.text


def test_password_reset_requires_an_active_account_with_a_local_password(client, db_session, admin):
    operator, headers = admin
    inactive = _seed_user(db_session, "inactive@example.com", is_active=False)
    assert _request_reset(client, headers, inactive.id).status_code == 409
    federated = _seed_user(db_session, "federated@example.com", password=None)
    conflict = _request_reset(client, headers, federated.id)
    assert conflict.status_code == 409 and "local password" in conflict.json()["detail"]
    assert _request_reset(client, headers, 999_999).status_code == 404
    # The administrator changes their own password from their profile, not from here.
    assert _request_reset(client, headers, operator.id).status_code == 400
    assert db_session.scalars(select(UiUserPasswordReset)).all() == []


def test_resend_replaces_the_previous_link_and_revocation_blocks_acceptance(
    client, db_session, admin, smtp_outbox,
):
    _, headers = admin
    member = _seed_user(db_session, "rotating@example.com", ui_language="de")
    assert _request_reset(client, headers, member.id).status_code == 204
    first_token = _token(smtp_outbox[-1])
    assert smtp_outbox[-1][1] == "Ihre BucketReef-Passwort-Zurücksetzung"
    row = db_session.get(UiUserPasswordReset, member.id)
    row.expires_at = utcnow() - timedelta(seconds=1)
    db_session.commit()

    assert _security(client, headers, member.id)["password_reset"]["state"] == "expired"
    assert _accept(client, first_token).json() == UNAVAILABLE
    assert _accept(client, "unknown-token").json() == UNAVAILABLE

    assert _request_reset(client, headers, member.id).status_code == 204
    second_token = _token(smtp_outbox[-1])
    assert second_token != first_token
    assert _accept(client, first_token).json() == UNAVAILABLE

    rejected_confirmation = client.post(
        f"{ADMIN}/{member.id}/password-reset/revoke", headers=headers, json={"confirmed": False},
    )
    assert rejected_confirmation.status_code == 422
    assert _revoke_reset(client, headers, member.id).status_code == 204
    assert _accept(client, second_token).json() == UNAVAILABLE
    # A revoked link is terminal; only a fresh request re-arms the account.
    assert _revoke_reset(client, headers, member.id).status_code == 409
    assert _request_reset(client, headers, member.id).status_code == 204
    detail = _security(client, headers, member.id)["password_reset"]
    assert detail["state"] == "pending" and detail["can_revoke"]


def test_scope_changes_and_credential_updates_invalidate_pending_links(client, db_session, admin, smtp_outbox):
    _, headers = admin
    member = _seed_user(db_session, "changing@example.com")
    assert _request_reset(client, headers, member.id).status_code == 204
    token = _token(smtp_outbox[-1])
    path = f"{ADMIN}/{member.id}"

    # Any scope change or credential update retires the pending link: the
    # snapshot no longer matches, so the state becomes needs_resend.
    assert client.patch(path, headers=headers, json={"email": "renamed@example.com"}).status_code == 200
    assert _security(client, headers, member.id)["password_reset"]["state"] == "needs_resend"
    assert _accept(client, token).json() == UNAVAILABLE
    assert client.patch(path, headers=headers, json={"email": "changing@example.com"}).status_code == 200
    assert _accept(client, token).json() == UNAVAILABLE

    assert _request_reset(client, headers, member.id).status_code == 204
    fresh_token = _token(smtp_outbox[-1])
    # Setting the password directly from the security sheet closes the link.
    direct = client.put(
        f"{ADMIN}/{member.id}/security/password", headers=headers,
        json={"password": NEW_PASSWORD},
    )
    assert direct.status_code == 204
    assert _security(client, headers, member.id)["password_reset"]["state"] == "revoked"
    assert _accept(client, fresh_token).json() == UNAVAILABLE

    # Deactivation also closes the link and blocks any new request.
    assert _request_reset(client, headers, member.id).status_code == 204
    deactivated_token = _token(smtp_outbox[-1])
    assert client.patch(path, headers=headers, json={"is_active": False}).status_code == 200
    assert _security(client, headers, member.id)["password_reset"]["state"] == "revoked"
    assert _accept(client, deactivated_token).json() == UNAVAILABLE
    assert _request_reset(client, headers, member.id).status_code == 409

    # Deleting the account cascades the reset row away.
    assert client.delete(path, headers=headers).status_code == 204
    assert db_session.get(UiUserPasswordReset, member.id) is None


def test_smtp_failure_and_timeout_leave_recoverable_links(client, db_session, admin, smtp_outbox, monkeypatch, caplog):
    _, headers = admin
    member = _seed_user(db_session, "failing@example.com")

    def refuse(*_args, **_kwargs):
        raise smtplib.SMTPResponseException(550, "private relay detail")

    monkeypatch.setattr(SMTPMailer, "send", refuse)
    assert _request_reset(client, headers, member.id).status_code == 204
    detail = _security(client, headers, member.id)["password_reset"]
    assert detail["delivery"] == "failed" and detail["can_resend"]
    assert "private relay detail" not in caplog.text

    def timeout(*_args, **_kwargs):
        raise TimeoutError("private SMTP payload")

    monkeypatch.setattr(SMTPMailer, "send", timeout)
    slow = _seed_user(db_session, "slow@example.com")
    assert _request_reset(client, headers, slow.id).status_code == 204
    detail = _security(client, headers, slow.id)["password_reset"]
    assert detail["delivery"] == "uncertain" and detail["can_resend"]
    assert "private SMTP payload" not in caplog.text


def test_missing_smtp_blocks_the_request_without_any_write(client, db_session, admin):
    _, headers = admin
    member = _seed_user(db_session, "nosmtp@example.com")
    result = _request_reset(client, headers, member.id)
    assert result.status_code == 503
    assert result.json()["detail"]["code"] == "password_reset_configuration"
    assert db_session.scalars(select(UiUserPasswordReset)).all() == []
    db_session.expire_all()
    assert verify_password(OLD_PASSWORD, db_session.get(User, member.id).hashed_password)
    logs = db_session.scalars(select(AuditLog).where(AuditLog.action.like("ui_user_password_reset_%"))).all()
    assert logs == []


def test_public_acceptance_masks_validation_and_hides_token_material(client):
    invalid_payload = client.post(
        ACCEPT, headers=trusted_origin_headers(),
        json={"token": [NEW_PASSWORD], "password": [NEW_PASSWORD], NEW_PASSWORD: NEW_PASSWORD},
    )
    assert invalid_payload.status_code == 422
    assert invalid_payload.json() == {"detail": {"code": "password_reset_invalid_request"}}
    assert NEW_PASSWORD not in invalid_payload.text
    # A well-formed but unknown token is refused like an expired or consumed one.
    assert _accept(client, "A" * 43).json() == UNAVAILABLE


def test_password_reset_acceptance_uses_the_auth_rate_limit(client, monkeypatch):
    monkeypatch.setattr(auth_common.settings, "login_rate_limit_max_attempts", 2)
    for token in ("bad-token-one", "bad-token-two"):
        assert _accept(client, token).json() == UNAVAILABLE
    limited = _accept(client, "bad-token-three")
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) > 0


def test_org_delegate_manages_member_password_reset_within_scope(client, db_session, smtp_outbox):
    settings = load_app_settings_for_db(db_session)
    settings.general.organizations_enabled = True
    save_app_settings_for_db(db_session, settings)
    a, b = Organization(name="Research"), Organization(name="Private")
    db_session.add_all([a, b])
    db_session.flush()
    # The delegate belongs to the organization they administer, so targeting
    # themselves reaches the provider-management guard rather than the scope one.
    delegate = _seed_user(db_session, "delegate@example.com", organization_id=a.id)
    db_session.add(UserOrganizationAdminGrant(organization_id=a.id, user_id=delegate.id))
    db_session.flush()
    member = _seed_user(db_session, "org.member@example.com", organization_id=a.id)
    foreign = _seed_user(db_session, "org.foreign@example.com", organization_id=b.id)
    admin_member = _seed_user(db_session, "org.admin@example.com", organization_id=a.id)
    db_session.add(UserOrganizationAdminGrant(organization_id=a.id, user_id=admin_member.id))
    db_session.commit()
    headers = _session(client, db_session, delegate)
    base = f"/api/organizations/{a.id}/users"

    # A foreign organization and a foreign member are not found through this grant.
    assert client.post(f"/api/organizations/{b.id}/users/{member.id}/password-reset", headers=headers).status_code == 404
    assert client.post(f"{base}/{foreign.id}/password-reset", headers=headers).status_code == 404
    # A delegate never resets their own password, and organization administrators
    # stay provider-managed.
    assert client.post(f"{base}/{delegate.id}/password-reset", headers=headers).status_code == 409
    assert client.post(f"{base}/{admin_member.id}/password-reset", headers=headers).status_code == 409

    issued = client.post(f"{base}/{member.id}/password-reset", headers=headers)
    assert issued.status_code == 200, issued.json()
    assert issued.json()["password_reset"]["state"] == "pending"
    token = _token(smtp_outbox[-1])
    assert smtp_outbox[-1][0] == ["org.member@example.com"]

    rows = {row["id"]: row for row in client.get(f"{base}", headers=headers).json()["items"]}
    assert rows[member.id]["password_reset"]["state"] == "pending"
    assert rows[member.id]["password_reset"]["can_revoke"]
    assert rows[admin_member.id]["password_reset"] is None

    # An inactive organization hides the whole delegated scope.
    a.is_active = False
    db_session.commit()
    assert client.post(f"{base}/{member.id}/password-reset", headers=headers).status_code == 404
    a.is_active = True
    db_session.commit()

    # Inactive or password-less targets are refused before any staging.
    member.is_active = False
    db_session.commit()
    assert client.post(f"{base}/{member.id}/password-reset", headers=headers).status_code == 409
    member.is_active = True
    member.hashed_password = None
    db_session.commit()
    assert client.post(f"{base}/{member.id}/password-reset", headers=headers).status_code == 409
    member.hashed_password = get_password_hash(OLD_PASSWORD)
    db_session.commit()

    # The link staged before the refusals is still the current one; the
    # refusals themselves staged nothing.
    revoked = client.post(f"{base}/{member.id}/password-reset/revoke", headers=headers, json={"confirmed": True})
    assert revoked.status_code == 200
    assert revoked.json()["password_reset"]["state"] == "revoked"
    assert _accept(client, token).json() == UNAVAILABLE
    assert client.post(f"{base}/{member.id}/password-reset/revoke", headers=headers, json={"confirmed": True}).status_code == 409

    # A fresh request re-arms the account after revocation.
    issued = client.post(f"{base}/{member.id}/password-reset", headers=headers)
    assert issued.status_code == 200
    assert issued.json()["password_reset"]["state"] == "pending"
    assert _token(smtp_outbox[-1]) != token

    logs = db_session.scalars(select(AuditLog).where(
        AuditLog.action.like("ui_user_password_reset_%"), AuditLog.scope == "organization",
    )).all()
    assert {row.action for row in logs} >= {"ui_user_password_reset_issued", "ui_user_password_reset_revoked"}
    assert all(token not in str(row.audit_metadata) for row in logs)


def _public_request(client, email):
    return client.post(REQUEST, headers=trusted_origin_headers(), json={"email": email})


def _enable_public_password_reset(db):
    settings = load_app_settings_for_db(db)
    settings.general.allow_public_password_reset_request = True
    save_app_settings_for_db(db, settings)


def test_public_password_reset_request_is_gated_by_the_general_setting(client, db_session, smtp_outbox):
    member = _seed_user(db_session, "forgot@example.com")

    # Disabled by default: the endpoint answers uniformly and stages nothing.
    disabled = _public_request(client, "forgot@example.com")
    assert disabled.status_code == 200, disabled.text
    assert disabled.json() == {"message": PASSWORD_RESET_REQUEST_MESSAGE}
    assert disabled.headers["cache-control"] == "no-store"
    assert smtp_outbox == []
    assert db_session.scalar(select(func.count()).select_from(UiUserPasswordReset)) == 0

    _enable_public_password_reset(db_session)
    enabled = _public_request(client, "forgot@example.com")
    assert enabled.status_code == 200
    assert enabled.json() == disabled.json()
    assert smtp_outbox[-1][0] == ["forgot@example.com"]
    token = _token(smtp_outbox[-1])
    row = db_session.get(UiUserPasswordReset, member.id)
    assert row is not None
    assert row.token_digest == hashlib.sha256(token.encode()).hexdigest()

    # The public link behaves exactly like an administrator-issued one.
    assert _accept(client, token).status_code == 204
    db_session.expire_all()
    assert verify_password(NEW_PASSWORD, db_session.get(User, member.id).hashed_password)

    logs = db_session.scalars(select(AuditLog).where(
        AuditLog.action.like("ui_user_password_reset_%"), AuditLog.scope == "public",
    )).all()
    assert {row.action for row in logs} == {"ui_user_password_reset_issued", "ui_user_password_reset_smtp"}
    assert all(row.user_id is None and row.ip_address for row in logs)
    assert all(token not in str(row.audit_metadata) for row in logs)


def test_public_password_reset_request_never_reveals_account_existence(client, db_session, smtp_outbox):
    _enable_public_password_reset(db_session)
    member = _seed_user(db_session, "known@example.com")
    _seed_user(db_session, "dormant@example.com", is_active=False)
    _seed_user(db_session, "passwordless@example.com", password=None)
    dormant_org = Organization(name="Dormant", is_active=False)
    db_session.add(dormant_org)
    db_session.flush()
    _seed_user(db_session, "org.member@example.com", organization_id=dormant_org.id)
    db_session.commit()

    bodies = set()
    for email in (
        "known@example.com", "KNOWN@example.com", "unknown@example.com",
        "dormant@example.com", "passwordless@example.com", "org.member@example.com",
    ):
        response = _public_request(client, email)
        assert response.status_code == 200, response.text
        bodies.add(json.dumps(response.json(), sort_keys=True))
    assert bodies == {json.dumps({"message": PASSWORD_RESET_REQUEST_MESSAGE}, sort_keys=True)}

    # Only the eligible account produced mail; the case-variant request
    # resolved to the same account and refreshed its single current link.
    assert [message[0] for message in smtp_outbox] == [["known@example.com"], ["known@example.com"]]
    assert db_session.scalars(select(UiUserPasswordReset.user_id)).all() == [member.id]
    # Exactly one link is ever current: the second request replaced the first.
    first_token = _token(smtp_outbox[0])
    second_token = _token(smtp_outbox[-1])
    assert first_token != second_token
    row = db_session.get(UiUserPasswordReset, member.id)
    assert row.token_digest == hashlib.sha256(second_token.encode()).hexdigest()
    assert _accept(client, first_token).json() == UNAVAILABLE

    # A malformed address is masked like every other invalid request.
    malformed = client.post(REQUEST, headers=trusted_origin_headers(), json={"email": "not-an-email"})
    assert malformed.status_code == 422
    assert malformed.json() == {"detail": {"code": "password_reset_invalid_request"}}


def test_public_password_reset_request_is_rate_limited_per_address_and_origin(
    client, db_session, smtp_outbox, monkeypatch,
):
    _enable_public_password_reset(db_session)
    monkeypatch.setattr(auth_common.settings, "login_rate_limit_max_attempts", 2)
    _seed_user(db_session, "limited@example.com")
    assert _public_request(client, "limited@example.com").status_code == 200
    # Each address keeps its own budget; the shared origin cap stays higher.
    assert _public_request(client, "other@example.com").status_code == 200
    assert _public_request(client, "limited@example.com").status_code == 200
    limited = _public_request(client, "limited@example.com")
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) > 0
    # An untouched address is unaffected by the exhausted first-address budget.
    assert _public_request(client, "third@example.com").status_code == 200
    assert len(smtp_outbox) == 2


def test_public_password_reset_request_without_smtp_stays_uniform(client, db_session):
    # Without the smtp_outbox fixture no relay is configured.
    _enable_public_password_reset(db_session)
    _seed_user(db_session, "nosmtp@example.com")
    response = _public_request(client, "nosmtp@example.com")
    assert response.status_code == 200
    assert response.json() == {"message": PASSWORD_RESET_REQUEST_MESSAGE}
    assert db_session.scalar(select(func.count()).select_from(UiUserPasswordReset)) == 0


def test_public_password_reset_request_requires_a_trusted_origin(client):
    response = client.post(
        REQUEST, headers={"Origin": "https://other.example.com"}, json={"email": "anyone@example.com"},
    )
    assert response.status_code == 403
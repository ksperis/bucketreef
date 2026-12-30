# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from tests.db_transaction_test_utils import fail_next_sqlite_statement_with_busy_snapshot
from app.db import AuditLog, ExternalIdentity, ExternalIdentityLinkRequest, User, UserNotification
from app.core.domain_enums import UserRole
from app.services.external_identity_user_service import (
    ExternalIdentityLinkRequiredError,
    ExternalIdentityUserService,
)
from app.utils.time import utcnow

OIDC_ISSUER = "https://issuer.example.test"


def test_get_or_create_oidc_user_creates_new_user(db_session):
    service = ExternalIdentityUserService(db_session)

    user, created = service.get_or_create_oidc_user(
        provider="Google",
        issuer=OIDC_ISSUER,
        subject=" sub-123 ",
        email="oidc@example.com",
        full_name="OIDC User",
        picture_url="http://example.com/pic.png",
    )

    assert created is True
    assert user.email == "oidc@example.com"
    identity = db_session.scalars(select(ExternalIdentity)).one()
    assert identity.user_id == user.id
    assert identity.provider_type == "oidc"
    assert identity.provider_id == "google"
    assert identity.issuer == OIDC_ISSUER
    assert identity.subject == "sub-123"
    assert identity.email_verified is True
    assert user.full_name == "OIDC User"
    assert user.hashed_password is None


def test_get_or_create_oidc_user_retries_jit_insert_from_fresh_sqlite_snapshot(db_session):
    service = ExternalIdentityUserService(db_session)

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "INSERT INTO users",
    ) as matching_statements:
        user, created = service.get_or_create_oidc_user(
            provider="Google",
            issuer=OIDC_ISSUER,
            subject="jit-retry-subject",
            email="jit-retry@example.com",
            full_name="JIT Retry",
            picture_url=None,
        )

    assert len(matching_statements) == 2
    assert created is True
    assert db_session.scalars(select(User).where(User.id == user.id)).all() == [user]
    identities = db_session.scalars(
        select(ExternalIdentity).where(ExternalIdentity.user_id == user.id)
    ).all()
    assert len(identities) == 1
    assert identities[0].subject == "jit-retry-subject"


def test_get_or_create_oidc_user_requires_approval_for_existing_email(db_session):
    # Stored emails are canonical after migration 0306; the IdP claim below
    # carries a case variant that the service normalizes before the lookup.
    existing = User(
        email="existing@example.com",
        full_name="Existing",
        hashed_password="hash",
        is_active=True,
        role=UserRole.UI_USER.value,
    )
    db_session.add(existing)
    db_session.commit()

    service = ExternalIdentityUserService(db_session)
    with pytest.raises(ExternalIdentityLinkRequiredError):
        service.get_or_create_oidc_user(
            provider="google",
            issuer=OIDC_ISSUER,
            subject="sub-456",
            email="Existing@Example.com",
            full_name="Existing Linked",
            picture_url=None,
        )

    request = db_session.scalars(select(ExternalIdentityLinkRequest)).one()
    assert request.user_id == existing.id
    assert request.provider_type == "oidc"
    assert request.provider_id == "google"
    assert request.subject == "sub-456"
    assert db_session.scalar(select(func.count()).select_from(ExternalIdentity)) == 0


def test_identity_link_request_notifies_authorized_admins_once_per_episode(
    db_session,
):
    existing = User(
        email="identity-target@example.com",
        hashed_password="hash",
        is_active=True,
        role=UserRole.UI_USER.value,
    )
    admin = User(
        email="identity-admin@example.com",
        hashed_password="hash",
        is_active=True,
        role=UserRole.UI_ADMIN.value,
    )
    superadmin = User(
        email="identity-superadmin@example.com",
        hashed_password="hash",
        is_active=True,
        role=UserRole.UI_SUPERADMIN.value,
    )
    inactive_admin = User(
        email="identity-inactive@example.com",
        hashed_password="hash",
        is_active=False,
        role=UserRole.UI_ADMIN.value,
    )
    db_session.add_all([existing, admin, superadmin, inactive_admin])
    db_session.commit()
    service = ExternalIdentityUserService(db_session)

    def request_link() -> None:
        with pytest.raises(ExternalIdentityLinkRequiredError):
            service.get_or_create_oidc_user(
                provider="google",
                issuer=OIDC_ISSUER,
                subject="identity-notification-subject",
                email=existing.email,
                full_name="Identity Target",
                picture_url=None,
            )

    request_link()
    request_link()

    rows = db_session.scalars(
        select(UserNotification).order_by(UserNotification.user_id)
    ).all()
    assert {row.user_id for row in rows} == {admin.id, superadmin.id}
    assert {row.notification_type for row in rows} == {"identity_link_request"}
    assert {row.subject_type for row in rows} == {"identity_request"}
    assert {row.severity for row in rows} == {"warning"}
    assert all(
        "identity-notification-subject" not in json.dumps(row.payload, sort_keys=True)
        for row in rows
    )

    link_request = db_session.scalars(select(ExternalIdentityLinkRequest)).one()
    link_request.expires_at = utcnow() - timedelta(seconds=1)
    db_session.add(link_request)
    db_session.commit()

    request_link()

    assert db_session.scalar(select(func.count()).select_from(UserNotification)) == 4
    assert len({row.event_key for row in db_session.scalars(select(UserNotification)).all()}) == 2


def test_privileged_identity_link_request_notifies_superadmins_only(db_session):
    target = User(
        email="privileged-target@example.com",
        hashed_password="hash",
        is_active=True,
        role=UserRole.UI_ADMIN.value,
    )
    admin = User(
        email="standard-admin@example.com",
        hashed_password="hash",
        is_active=True,
        role=UserRole.UI_ADMIN.value,
    )
    superadmin = User(
        email="review-superadmin@example.com",
        hashed_password="hash",
        is_active=True,
        role=UserRole.UI_SUPERADMIN.value,
    )
    db_session.add_all([target, admin, superadmin])
    db_session.commit()

    with pytest.raises(ExternalIdentityLinkRequiredError):
        ExternalIdentityUserService(db_session).get_or_create_oidc_user(
            provider="google",
            issuer=OIDC_ISSUER,
            subject="privileged-notification-subject",
            email=target.email,
            full_name="Privileged Target",
            picture_url=None,
        )

    rows = db_session.scalars(select(UserNotification)).all()
    assert [row.user_id for row in rows] == [superadmin.id]


def test_get_or_create_oidc_user_rejects_email_bound_to_another_identity(
    db_session,
):
    existing = User(
        email="external@example.com",
        hashed_password=None,
        is_active=True,
        role=UserRole.UI_USER.value,
    )
    db_session.add(existing)
    db_session.flush()
    db_session.add(
        ExternalIdentity(
            id=str(uuid.uuid4()),
            user_id=existing.id,
            provider_type="ldap",
            provider_id="corp",
            subject="ldap-subject",
            email=existing.email,
            email_verified=False,
        )
    )
    db_session.commit()

    service = ExternalIdentityUserService(db_session)
    with pytest.raises(ExternalIdentityLinkRequiredError):
        service.get_or_create_oidc_user(
            provider="google",
            issuer=OIDC_ISSUER,
            subject="oidc-subject",
            email="EXTERNAL@example.com",
            full_name="External User",
            picture_url=None,
        )


def test_get_or_create_oidc_user_reuses_existing_mapping(db_session):
    mapped = User(
        email="mapped@example.com",
        full_name="Mapped",
        hashed_password=None,
        is_active=True,
        role=UserRole.UI_USER.value,
    )
    db_session.add(mapped)
    db_session.flush()
    db_session.add(
        ExternalIdentity(
            id=str(uuid.uuid4()),
            user_id=mapped.id,
            provider_type="oidc",
            provider_id="google",
            issuer=OIDC_ISSUER,
            subject="sub-999",
            email=mapped.email,
            email_verified=True,
        )
    )
    db_session.commit()

    service = ExternalIdentityUserService(db_session)
    user, created = service.get_or_create_oidc_user(
        provider="google",
        issuer=OIDC_ISSUER,
        subject="sub-999",
        email="mapped@example.com",
        full_name="Updated Name",
        picture_url=None,
    )

    assert created is False
    assert user.id == mapped.id


def test_trusted_email_policy_links_an_eligible_local_account(db_session):
    existing = User(
        email="employee@example.com",
        full_name="Employee",
        hashed_password="local-password-hash",
        is_active=True,
        role=UserRole.UI_USER.value,
    )
    db_session.add(existing)
    db_session.commit()

    user, created = ExternalIdentityUserService(db_session).get_or_create_oidc_user(
        provider="company",
        issuer=OIDC_ISSUER,
        subject="secret-provider-subject",
        email="EMPLOYEE@example.com",
        full_name="Employee",
        picture_url=None,
        email_verified=True,
        linking_policy="trusted_email",
        trusted_email_domains=["example.com"],
    )

    assert created is False
    assert user.id == existing.id
    identity = db_session.scalars(select(ExternalIdentity)).one()
    assert identity.user_id == existing.id
    assert identity.link_source == "trusted_email"
    assert db_session.scalar(
        select(func.count()).select_from(ExternalIdentityLinkRequest)
    ) == 0
    audit = db_session.scalars(
        select(AuditLog).where(AuditLog.action == "external_identity_trusted_email_linked")
    ).one()
    metadata = audit.audit_metadata or {}
    assert metadata == {"provider_id": "company", "provider_type": "oidc"}
    assert "secret-provider-subject" not in str(audit.audit_metadata or {})


@pytest.mark.parametrize(
    ("role", "is_active", "hashed_password", "email_verified", "domains"),
    [
        (UserRole.UI_ADMIN.value, True, "hash", True, ["example.com"]),
        (UserRole.UI_USER.value, False, "hash", True, ["example.com"]),
        (UserRole.UI_USER.value, True, None, True, ["example.com"]),
        (UserRole.UI_USER.value, True, "hash", False, ["example.com"]),
        (UserRole.UI_USER.value, True, "hash", True, ["other.example"]),
    ],
)
def test_trusted_email_policy_falls_back_to_manual_review(
    db_session,
    role,
    is_active,
    hashed_password,
    email_verified,
    domains,
):
    existing = User(
        email="manual-review@example.com",
        hashed_password=hashed_password,
        is_active=is_active,
        role=role,
    )
    db_session.add(existing)
    db_session.commit()

    with pytest.raises(ExternalIdentityLinkRequiredError):
        ExternalIdentityUserService(db_session).get_or_create_oidc_user(
            provider="company",
            issuer=OIDC_ISSUER,
            subject=f"manual-{role}-{is_active}-{email_verified}-{domains[0]}",
            email=existing.email,
            full_name=None,
            picture_url=None,
            email_verified=email_verified,
            linking_policy="trusted_email",
            trusted_email_domains=domains,
        )

    request = db_session.scalars(select(ExternalIdentityLinkRequest)).one()
    assert request.user_id == existing.id
    assert request.status == "pending"
    assert db_session.scalar(select(func.count()).select_from(ExternalIdentity)) == 0


def test_trusted_email_policy_rejects_accounts_with_revoked_identity_history(db_session):
    existing = User(
        email="previously-federated@example.com",
        hashed_password="hash",
        is_active=True,
        role=UserRole.UI_USER.value,
    )
    db_session.add(existing)
    db_session.flush()
    revoked = ExternalIdentity(
        id=str(uuid.uuid4()),
        user_id=existing.id,
        provider_type="ldap",
        provider_id="legacy",
        subject="legacy-subject",
        email=existing.email,
        email_verified=False,
    )
    revoked.revoked_at = utcnow()
    db_session.add(revoked)
    db_session.commit()

    with pytest.raises(ExternalIdentityLinkRequiredError):
        ExternalIdentityUserService(db_session).get_or_create_oidc_user(
            provider="company",
            issuer=OIDC_ISSUER,
            subject="new-subject",
            email=existing.email,
            full_name=None,
            picture_url=None,
            email_verified=True,
            linking_policy="trusted_email",
            trusted_email_domains=["example.com"],
        )

    assert db_session.scalar(select(func.count()).select_from(ExternalIdentity)) == 1
    assert db_session.scalar(
        select(func.count()).select_from(ExternalIdentityLinkRequest)
    ) == 1

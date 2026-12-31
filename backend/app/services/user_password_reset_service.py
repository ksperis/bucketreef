# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import hashlib
import logging
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db_transactions import run_replayable_db_unit
from app.core.domain_errors import ResourceConflictError, ResourceNotFoundError
from app.core.security import get_password_hash
from app.db import Organization, UiUserPasswordReset, User
from app.models.user import validate_password_policy
from app.services.audit_service import AuditService
from app.services.auth_session_service import AuthSessionService
from app.services.smtp_mailer import SMTPMailer
from app.services.user_invitation_email import (
    InvitationConfigurationError,
    invitation_language,
    invitation_mailer,
    invitation_origin,
    send_password_reset_email,
)
from app.services.user_password_reset_state import (
    password_reset_delivery,
    password_reset_matches_user,
    password_reset_state,
)
from app.utils.normalize import normalize_optional_email
from app.utils.time import utcnow


logger = logging.getLogger(__name__)
_LINK_LIFETIME = timedelta(minutes=30)
_MIN_SEND_LEASE_SECONDS = 300
_MUTABLE_STATES = {"pending", "expired", "needs_resend"}
_TOKEN_FORMAT = re.compile(r"[A-Za-z0-9_-]{43}")


class PasswordResetUnavailableError(ValueError):
    pass


@dataclass(frozen=True)
class _ResetAttempt:
    user_id: int
    organization_id: int | None
    attempt_id: str
    recipient: str
    origin: str
    language: str
    mailer: SMTPMailer = field(repr=False)


def _lock_sqlite_writer(db: Session) -> None:
    if db.get_bind().dialect.name == "sqlite":
        # Acquire write intent before reading state, including on SQLite drivers
        # that do not start a transaction for SELECT.
        db.execute(text("UPDATE ui_user_password_resets SET user_id = user_id WHERE 0"))


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class UserPasswordResetService:
    """Issue, deliver, revoke and consume one current reset link per UI account.

    The link replaces the local password of an already active account. Unlike
    invitations, requesting a link keeps the current password and sessions
    valid; consuming it changes the password and revokes every existing
    session and API token in the same transaction.
    """

    def __init__(self, db: Session) -> None:
        self.db = db

    def request(
        self, user_id: int, *, actor_id: int,
        authorize: Callable[[Session, User], None], organization_id: int | None = None,
    ) -> None:
        token = secrets.token_urlsafe(32)

        def persist(db: Session) -> _ResetAttempt:
            user, organization = self._manage(db, user_id, authorize, organization_id)
            if organization is not None and not organization.is_active:
                raise ResourceConflictError("The organization is inactive.")
            row = self._current_row(db, user)
            if row is not None and password_reset_delivery(row, utcnow()) == "sending":
                raise ResourceConflictError("A password reset email is already being sent.")
            if row is None:
                row = UiUserPasswordReset(user_id=user.id)
                db.add(row)
            return self._stage_attempt(
                row, user, mailer=invitation_mailer(db), origin=invitation_origin(user.role), token=token,
            )

        attempt = run_replayable_db_unit(self.db, persist)
        self._deliver(
            actor_id, "ui_user_password_reset_issued", attempt, token,
            scope="organization" if organization_id is not None else "admin",
        )

    def request_for_email(self, email: str, *, client_ip: str | None = None) -> bool:
        """Public self-service entry point behind "Forgot your password?".

        Only an active account owning a local password stages and mails a
        link. Unknown addresses, ineligible accounts, an in-flight delivery,
        an inactive organization and an unconfigured relay are all silent
        no-ops so neither the response nor the audit trail can enumerate
        accounts or leak deployment configuration. Returns whether a link
        was staged for delivery.
        """
        normalized = normalize_optional_email(email)
        if normalized is None:
            return False
        user_id = self.db.scalar(select(User.id).where(User.email == normalized))
        if user_id is None:
            self.db.rollback()
            return False
        try:
            mailer = invitation_mailer(self.db)
        except InvitationConfigurationError:
            self.db.rollback()
            logger.warning("Public password reset request skipped: no usable SMTP relay is configured")
            return False
        token = secrets.token_urlsafe(32)

        def persist(db: Session) -> _ResetAttempt | None:
            _lock_sqlite_writer(db)
            try:
                user, organization = self._manage(db, user_id, lambda _db, _user: None, None)
            except (ResourceNotFoundError, ResourceConflictError):
                return None
            if organization is not None and not organization.is_active:
                return None
            row = self._current_row(db, user)
            if row is not None and password_reset_delivery(row, utcnow()) == "sending":
                return None
            if row is None:
                row = UiUserPasswordReset(user_id=user.id)
                db.add(row)
            return self._stage_attempt(
                row, user, mailer=mailer, origin=invitation_origin(user.role), token=token,
            )

        try:
            attempt = run_replayable_db_unit(self.db, persist)
        except InvitationConfigurationError:
            logger.warning("Public password reset request skipped: the reset origin is not a trusted public origin")
            return False
        if attempt is None:
            return False
        self._deliver(
            None, "ui_user_password_reset_issued", attempt, token,
            scope="public", ip_address=client_ip,
        )
        return True

    def revoke(
        self, user_id: int, *, actor_id: int,
        authorize: Callable[[Session, User], None], organization_id: int | None = None,
    ) -> None:
        def persist(db: Session) -> tuple[str, int | None]:
            user, _ = self._manage(db, user_id, authorize, organization_id)
            row = db.get(UiUserPasswordReset, user_id, populate_existing=True, with_for_update=True)
            if row is None:
                raise ResourceNotFoundError("No password reset for this UI user.")
            if password_reset_state(row, user, utcnow()) not in _MUTABLE_STATES:
                raise ResourceConflictError("This password reset link is no longer active.")
            row.revoked_at = utcnow()
            row.token_digest = None
            if row.delivery == "sending":
                row.delivery = "uncertain"
            return row.attempt_id, user.organization_id

        attempt_id, member_organization = run_replayable_db_unit(self.db, persist)
        self._audit(
            actor_id, "ui_user_password_reset_revoked", user_id, member_organization, attempt_id,
            scope="organization" if organization_id is not None else "admin",
        )

    def accept(self, token: str, password: str, *, origin: str) -> None:
        if not _TOKEN_FORMAT.fullmatch(token):
            raise PasswordResetUnavailableError()
        digest = _digest(token)
        target = self.db.execute(select(UiUserPasswordReset.user_id).where(
            UiUserPasswordReset.token_digest == digest, UiUserPasswordReset.expires_at > utcnow(),
        )).one_or_none()
        self.db.rollback()
        if target is None:
            raise PasswordResetUnavailableError()
        user_id = target[0]
        # Hash outside the writer transaction. Validate the link again under
        # lock before reporting a password-policy error or consuming it.
        password_error = None
        try:
            validate_password_policy(password)
        except ValueError as exc:
            password_error = exc
        password_hash = get_password_hash(password) if password_error is None else None

        def persist(db: Session) -> tuple[str, int | None]:
            _lock_sqlite_writer(db)
            member_organization_id = db.execute(
                select(User.organization_id).where(User.id == user_id)
            ).scalar()
            organization = None
            if member_organization_id is not None:
                organization = db.get(
                    Organization, member_organization_id[0], populate_existing=True, with_for_update=True,
                )
                if organization is None or not organization.is_active:
                    raise PasswordResetUnavailableError()
            user = db.get(User, user_id, populate_existing=True, with_for_update=True)
            row = db.get(UiUserPasswordReset, user_id, populate_existing=True, with_for_update=True)
            if user is None or row is None:
                raise PasswordResetUnavailableError()
            now = utcnow()
            if (
                row.consumed_at is not None
                or row.revoked_at is not None
                or row.token_digest != digest
                or row.expires_at <= now
                or not password_reset_matches_user(row, user)
                or not user.is_active
            ):
                raise PasswordResetUnavailableError()
            try:
                expected_origin = invitation_origin(user.role)
            except ValueError:
                raise PasswordResetUnavailableError() from None
            if origin != expected_origin:
                raise PasswordResetUnavailableError()
            if password_error is not None:
                raise password_error
            user.hashed_password = password_hash
            user.auth_version += 1
            row.consumed_at = now
            row.token_digest = None
            if row.delivery == "sending":
                # The recipient already obtained the link; don't infer which
                # SMTP result the sender observed.
                row.delivery = "uncertain"
            AuthSessionService(db).revoke_all_for_user_in_transaction(
                user, "password_reset", increment_version=False,
            )
            return row.attempt_id, user.organization_id

        attempt_id, member_organization = run_replayable_db_unit(self.db, persist)
        self._audit(
            user_id, "ui_user_password_reset_completed", user_id, member_organization, attempt_id,
            scope="security",
        )

    def _manage(
        self, db: Session, user_id: int,
        authorize: Callable[[Session, User], None], organization_id: int | None,
    ) -> tuple[User, Organization | None]:
        _lock_sqlite_writer(db)
        target = db.execute(select(User.organization_id).where(User.id == user_id)).one_or_none()
        if target is None or (organization_id is not None and target.organization_id != organization_id):
            raise ResourceNotFoundError("UI user not found in this scope.")
        member_organization = target.organization_id
        organization = None
        if member_organization is not None:
            # Keep the same lock order as organization assignment and suspension.
            organization = db.get(Organization, member_organization, populate_existing=True, with_for_update=True)
        user = db.get(User, user_id, populate_existing=True, with_for_update=True)
        if user is None:
            raise ResourceNotFoundError("UI user not found in this scope.")
        authorize(db, user)
        if not user.is_active:
            raise ResourceConflictError("This account is not active.")
        if user.hashed_password is None:
            raise ResourceConflictError("This account has no local password to reset.")
        return user, organization

    @staticmethod
    def _current_row(db: Session, user: User) -> UiUserPasswordReset | None:
        return db.get(UiUserPasswordReset, user.id, populate_existing=True, with_for_update=True)

    @staticmethod
    def _stage_attempt(
        row: UiUserPasswordReset, user: User,
        *, mailer: SMTPMailer, origin: str, token: str,
    ) -> _ResetAttempt:
        now = utcnow()
        row.email = user.email
        row.role = user.role
        row.organization_id = user.organization_id
        row.auth_version = user.auth_version
        row.language = invitation_language(user.ui_language or "en")
        row.token_digest = _digest(token)
        row.attempt_id = str(uuid4())
        row.issued_at = now
        row.expires_at = now + _LINK_LIFETIME
        row.send_deadline = now + timedelta(seconds=max(_MIN_SEND_LEASE_SECONDS, 12 * mailer.timeout_seconds))
        row.delivery = "sending"
        row.consumed_at = None
        row.revoked_at = None
        return _ResetAttempt(
            user_id=user.id, organization_id=user.organization_id, attempt_id=row.attempt_id,
            recipient=user.email, origin=origin, language=row.language, mailer=mailer,
        )

    def _deliver(
        self, actor_id: int | None, action: str, attempt: _ResetAttempt, token: str,
        *, scope: str, ip_address: str | None = None,
    ) -> None:
        self._audit(
            actor_id, action, attempt.user_id, attempt.organization_id, attempt.attempt_id,
            scope=scope, ip_address=ip_address,
        )
        self.db.rollback()  # No request transaction during SMTP.
        outcome = send_password_reset_email(
            attempt.mailer, recipient=attempt.recipient, origin=attempt.origin, token=token,
            language=attempt.language,
        )
        try:
            run_replayable_db_unit(self.db, lambda db: self._checkpoint_delivery(db, attempt, outcome))
        except SQLAlchemyError:
            # The committed lease will become uncertain and permit manual
            # recovery. Never retry SMTP when recording its result failed.
            logger.warning(
                "Password reset delivery not recorded for UI user %s (attempt %s)",
                attempt.user_id, attempt.attempt_id,
            )
            outcome = "uncertain"
        self._audit(
            actor_id, "ui_user_password_reset_smtp", attempt.user_id, attempt.organization_id, attempt.attempt_id,
            scope=scope, outcome=outcome, ip_address=ip_address,
        )

    @staticmethod
    def _checkpoint_delivery(db: Session, attempt: _ResetAttempt, outcome) -> None:
        db.execute(update(UiUserPasswordReset).where(
            UiUserPasswordReset.user_id == attempt.user_id,
            UiUserPasswordReset.attempt_id == attempt.attempt_id,
            UiUserPasswordReset.delivery == "sending",
            UiUserPasswordReset.consumed_at.is_(None),
            UiUserPasswordReset.revoked_at.is_(None),
        ).values(delivery=outcome))

    def _audit(
        self, actor_id: int | None, action: str, user_id: int, organization_id: int | None,
        attempt_id: str, *, scope: str, outcome: str | None = None, ip_address: str | None = None,
    ) -> None:
        actor = self.db.get(User, actor_id, populate_existing=True) if actor_id is not None else None
        metadata = {"principal_kind": "user", "principal_id": user_id, "attempt_id": attempt_id}
        if outcome is not None:
            metadata["outcome"] = outcome
        AuditService(self.db).record_action(
            user=actor, scope=scope, action=action, entity_type="ui_user", entity_id=str(user_id),
            organization_id=organization_id, metadata=metadata, ip_address=ip_address,
            status={"failed": "failure", "uncertain": "partial"}.get(outcome, "success"),
        )

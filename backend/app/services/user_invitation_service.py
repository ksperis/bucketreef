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
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db_transactions import run_replayable_db_unit
from app.core.domain_errors import ResourceConflictError, ResourceNotFoundError
from app.core.security import get_password_hash
from app.db import Organization, UiUserInvitation, User
from app.models.user import UserCreateIdentity, UserUpdate, validate_password_policy
from app.models.user_invitation import InvitationDelivery, InvitationState
from app.services.audit_service import AuditService
from app.services.auth_session_service import AuthSessionService
from app.services.smtp_mailer import SMTPMailer
from app.services.user_invitation_email import (
    invitation_language,
    invitation_mailer,
    invitation_origin,
    send_invitation_email,
)
from app.services.user_invitation_state import has_external_identity, invitation_delivery, invitation_state
from app.services.user_provisioning_service import UserProvisioningService, is_ui_user_email_uniqueness_conflict
from app.services.user_query_service import UserQueryService
from app.services.user_update_service import UserUpdateService
from app.utils.time import utcnow


logger = logging.getLogger(__name__)
_LINK_LIFETIME = timedelta(hours=48)
_MIN_SEND_LEASE_SECONDS = 300
_MUTABLE_STATES = {"pending", "expired", "needs_resend"}
_TOKEN_FORMAT = re.compile(r"[A-Za-z0-9_-]{43}")


class InvitationUnavailableError(ValueError):
    pass


class InvitationAlreadyAcceptedError(ResourceConflictError):
    pass


@dataclass(frozen=True)
class _Attempt:
    user_id: int
    organization_id: int | None
    organization_name: str | None
    attempt_id: str
    recipient: str
    origin: str
    language: str
    mailer: SMTPMailer = field(repr=False)


def _lock_sqlite_writer(db: Session) -> None:
    if db.get_bind().dialect.name == "sqlite":
        # Acquire write intent before reading state, including on SQLite drivers
        # that do not start a transaction for SELECT.
        db.execute(text("UPDATE ui_user_invitations SET user_id = user_id WHERE 0"))


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _locked_user(db: Session, user_id: int, organization_id: int | None) -> User:
    user = db.get(User, user_id, populate_existing=True, with_for_update=True)
    if user is None or user.organization_id != organization_id:
        raise ResourceNotFoundError("UI user not found in this scope.")
    return user


class UserInvitationService:
    """Provision, deliver and accept a single current invitation for a UI identity."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def create(
        self, payload: UserCreateIdentity, *, language: str, actor_id: int,
        authorize: Callable[[Session], Organization | None],
    ) -> int:
        token = secrets.token_urlsafe(32)
        canonical_payload = payload.model_copy(update={"email": payload.email.lower()})

        def persist(db: Session) -> _Attempt:
            _lock_sqlite_writer(db)
            organization = authorize(db)
            if UserQueryService(db).get_by_email(canonical_payload.email):
                raise ResourceConflictError("Email address is unavailable.")
            mailer = invitation_mailer(db)
            origin = invitation_origin(payload.role)
            user = UserProvisioningService(db).stage_local_user(
                canonical_payload, password_hash=None, organization_id=organization.id if organization else None,
            )
            row = UiUserInvitation(user_id=user.id)
            db.add(row)
            return self._stage_attempt(
                row, user, organization, mailer=mailer, origin=origin, token=token,
                language=invitation_language(language),
            )

        try:
            attempt = run_replayable_db_unit(self.db, persist)
        except IntegrityError as exc:
            if is_ui_user_email_uniqueness_conflict(exc):
                raise ResourceConflictError("Email address is unavailable.") from None
            raise

        self._deliver(actor_id, "ui_user_invitation_issued", attempt, token, delegated=attempt.organization_id is not None)
        return attempt.user_id

    def resend(
        self, user_id: int, *, actor_id: int,
        authorize: Callable[[Session, User], None], organization_id: int | None = None,
        identity_update: UserUpdate | None = None,
    ) -> None:
        token = secrets.token_urlsafe(32)

        def persist(db: Session) -> _Attempt | None:
            user, row, organization = self._manage(db, user_id, authorize, organization_id)
            if organization and not organization.is_active:
                raise ResourceConflictError("The organization is inactive.")
            if invitation_delivery(row, utcnow()) == "sending":
                raise ResourceConflictError("An invitation email is already being sent.")
            if identity_update is not None:
                # The identity and replacement link commit together, under the
                # same locks used by acceptance. SMTP happens after the commit.
                try:
                    changed = UserUpdateService(db).stage_identity_updates(user, identity_update)
                except ValueError:
                    raise ResourceConflictError("Email address is unavailable.") from None
                if not changed:
                    return None  # The address is already correct; do not send a duplicate email.
                AuthSessionService(db).revoke_all_for_user_in_transaction(user, "user_security_changed")
            return self._stage_attempt(
                row, user, organization, mailer=invitation_mailer(db), origin=invitation_origin(user.role),
                token=token, language=row.language,
            )

        try:
            attempt = run_replayable_db_unit(self.db, persist)
        except IntegrityError as exc:
            if identity_update is not None and is_ui_user_email_uniqueness_conflict(exc):
                raise ResourceConflictError("Email address is unavailable.") from None
            raise
        if attempt is not None:
            self._deliver(actor_id, "ui_user_invitation_resent", attempt, token, delegated=organization_id is not None)

    def revoke(
        self, user_id: int, *, actor_id: int,
        authorize: Callable[[Session, User], None], organization_id: int | None = None,
    ) -> None:
        def persist(db: Session) -> tuple[str, int | None]:
            user, row, _ = self._manage(db, user_id, authorize, organization_id)
            row.revoked_at = utcnow()
            row.token_digest = None
            if row.delivery == "sending":
                row.delivery = "uncertain"
            return row.attempt_id, user.organization_id

        attempt_id, member_organization = run_replayable_db_unit(self.db, persist)
        self._audit(
            actor_id, "ui_user_invitation_revoked", user_id, member_organization, attempt_id,
            scope="organization" if organization_id is not None else "admin",
        )

    def accept(self, token: str, password: str, *, origin: str) -> None:
        if not _TOKEN_FORMAT.fullmatch(token):
            raise InvitationUnavailableError()
        digest = _digest(token)
        target = self.db.execute(select(UiUserInvitation.user_id, UiUserInvitation.organization_id).where(
            UiUserInvitation.token_digest == digest, UiUserInvitation.expires_at > utcnow(),
        )).one_or_none()
        self.db.rollback()
        if target is None:
            raise InvitationUnavailableError()
        user_id, organization_id = target
        # Hash outside the writer transaction. Validate the invitation again
        # under lock before reporting a password-policy error or activating it.
        password_error = None
        try:
            validate_password_policy(password)
        except ValueError as exc:
            password_error = exc
        password_hash = get_password_hash(password) if password_error is None else None

        def persist(db: Session) -> str:
            _lock_sqlite_writer(db)
            if organization_id is not None:
                organization = db.get(Organization, organization_id, populate_existing=True, with_for_update=True)
                if organization is None or not organization.is_active:
                    raise InvitationUnavailableError()
            try:
                user = _locked_user(db, user_id, organization_id)
            except ResourceNotFoundError:
                raise InvitationUnavailableError() from None
            row, state = self._current_state(db, user)
            if row is None or state != "pending" or row.token_digest != digest:
                raise InvitationUnavailableError()
            try:
                expected_origin = invitation_origin(user.role)
            except ValueError:
                raise InvitationUnavailableError() from None
            if origin != expected_origin:
                raise InvitationUnavailableError()
            if password_error is not None:
                raise password_error
            user.hashed_password = password_hash
            user.is_active = True
            user.auth_version += 1
            row.accepted_at = utcnow()
            row.token_digest = None
            if row.delivery == "sending":
                # The recipient already obtained the link; don't infer which
                # SMTP result the sender observed.
                row.delivery = "uncertain"
            return row.attempt_id

        attempt_id = run_replayable_db_unit(self.db, persist)
        self._audit(user_id, "ui_user_invitation_accepted", user_id, organization_id, attempt_id, scope="security")

    @staticmethod
    def _current_state(db: Session, user: User) -> tuple[UiUserInvitation | None, InvitationState | None]:
        row = db.get(UiUserInvitation, user.id, populate_existing=True, with_for_update=True)
        if row is None:
            return None, None
        external_identity = bool(db.scalar(select(has_external_identity(user.id))))
        return row, invitation_state(row, user, external_identity, utcnow())

    def _manage(
        self, db: Session, user_id: int,
        authorize: Callable[[Session, User], None], organization_id: int | None,
    ) -> tuple[User, UiUserInvitation, Organization | None]:
        _lock_sqlite_writer(db)
        target = db.execute(select(User.organization_id).where(User.id == user_id)).one_or_none()
        if target is None or (organization_id is not None and target.organization_id != organization_id):
            raise ResourceNotFoundError("UI user not found in this scope.")
        member_organization = target.organization_id
        organization = None
        if member_organization is not None:
            # Keep the same lock order as organization assignment and suspension.
            organization = db.get(Organization, member_organization, populate_existing=True, with_for_update=True)
        user = _locked_user(db, user_id, member_organization)
        authorize(db, user)
        row, state = self._current_state(db, user)
        if row is None:
            raise ResourceNotFoundError("No invitation for this UI user.")
        if state == "accepted":
            raise InvitationAlreadyAcceptedError("This invitation has already been accepted.")
        if state not in _MUTABLE_STATES:
            raise ResourceConflictError("This invitation is no longer pending.")
        return user, row, organization

    @staticmethod
    def _stage_attempt(
        row: UiUserInvitation, user: User, organization: Organization | None,
        *, mailer: SMTPMailer, origin: str, token: str, language: str,
    ) -> _Attempt:
        now = utcnow()
        row.email = user.email
        row.role = user.role
        row.organization_id = user.organization_id
        row.auth_version = user.auth_version
        row.language = language
        row.token_digest = _digest(token)
        row.attempt_id = str(uuid4())
        row.issued_at = now
        row.expires_at = now + _LINK_LIFETIME
        row.send_deadline = now + timedelta(seconds=max(_MIN_SEND_LEASE_SECONDS, 12 * mailer.timeout_seconds))
        row.delivery = "sending"
        return _Attempt(
            user_id=user.id, organization_id=user.organization_id,
            organization_name=organization.name if organization else None,
            attempt_id=row.attempt_id, recipient=user.email, origin=origin, language=language, mailer=mailer,
        )

    def _deliver(self, actor_id: int, action: str, attempt: _Attempt, token: str, *, delegated: bool) -> None:
        scope = "organization" if delegated else "admin"
        self._audit(actor_id, action, attempt.user_id, attempt.organization_id, attempt.attempt_id, scope=scope)
        self.db.rollback()  # No request transaction during SMTP.
        outcome = send_invitation_email(
            attempt.mailer, recipient=attempt.recipient, origin=attempt.origin, token=token,
            language=attempt.language, organization_name=attempt.organization_name,
        )
        try:
            run_replayable_db_unit(self.db, lambda db: self._checkpoint_delivery(db, attempt, outcome))
        except SQLAlchemyError:
            # The committed lease will become uncertain and permit manual
            # recovery. Never retry SMTP when recording its result failed.
            logger.warning("Invitation delivery not recorded for UI user %s (attempt %s)", attempt.user_id, attempt.attempt_id)
            outcome = "uncertain"
        self._audit(
            actor_id, "ui_user_invitation_smtp", attempt.user_id, attempt.organization_id, attempt.attempt_id,
            scope=scope, outcome=outcome,
        )

    @staticmethod
    def _checkpoint_delivery(db: Session, attempt: _Attempt, outcome: InvitationDelivery) -> None:
        db.execute(update(UiUserInvitation).where(
            UiUserInvitation.user_id == attempt.user_id,
            UiUserInvitation.attempt_id == attempt.attempt_id,
            UiUserInvitation.delivery == "sending",
            UiUserInvitation.accepted_at.is_(None),
            UiUserInvitation.revoked_at.is_(None),
        ).values(delivery=outcome))

    def _audit(
        self, actor_id: int, action: str, user_id: int, organization_id: int | None,
        attempt_id: str, *, scope: str, outcome: str | None = None,
    ) -> None:
        actor = self.db.get(User, actor_id, populate_existing=True)
        metadata = {"principal_kind": "user", "principal_id": user_id, "attempt_id": attempt_id}
        if outcome is not None:
            metadata["outcome"] = outcome
        AuditService(self.db).record_action(
            user=actor, scope=scope, action=action, entity_type="ui_user", entity_id=str(user_id),
            organization_id=organization_id, metadata=metadata,
            status={"failed": "failure", "uncertain": "partial"}.get(outcome, "success"),
        )

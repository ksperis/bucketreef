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
from app.db import ExternalIdentity, Organization, UiUserInvitation, User
from app.models.user import UserCreateIdentity, UserInvitationCreate, UserUpdate, validate_password_policy
from app.models.user_invitation import InvitationDelivery, InvitationState
from app.services.audit_service import AuditService
from app.services.auth_session_service import AuthSessionService
from app.services.external_identity_link_request_service import ExternalIdentityLinkRequestService
from app.services.ldap_provider_settings_service import resolve_ldap_provider_map
from app.services.oidc_provider_settings_service import resolve_oidc_provider_map
from app.services.smtp_mailer import SMTPMailer
from app.services.user_invitation_email import (
    invitation_language,
    invitation_mailer,
    invitation_origin,
    send_invitation_email,
    send_oidc_signin_instructions,
    send_welcome_email,
)
from app.services.user_invitation_state import (
    has_active_identity,
    has_external_identity,
    invitation_delivery,
    invitation_state,
)
from app.services.user_provisioning_service import UserProvisioningService, is_ui_user_email_uniqueness_conflict
from app.services.user_query_service import UserQueryService
from app.services.user_update_service import UserUpdateService
from app.utils.normalize import normalize_optional_email
from app.utils.time import utcnow


logger = logging.getLogger(__name__)
_LINK_LIFETIME = timedelta(hours=48)
_MIN_SEND_LEASE_SECONDS = 300
_MUTABLE_STATES = {"pending", "expired", "needs_resend"}
_TOKEN_FORMAT = re.compile(r"[A-Za-z0-9_-]{43}")
# Lifecycle audit actions are emitted through variables, like the invitation
# family above; they are internal audit rows, not webhook catalog events.
_OIDC_SIGNIN_INSTRUCTIONS_AUDIT_ACTION = "ui_user_oidc_signin_instructions"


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
    identity_source: str = "local"
    provider_name: str | None = None
    token: str | None = None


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
        # Delegated organization invites always stage local activation links;
        # only the Admin invitation payload can request a federated source.
        if getattr(payload, "identity_source", "local") == "oidc":
            return self._create_oidc(payload, language=language, actor_id=actor_id, authorize=authorize)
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

        self._deliver(
            actor_id, ("ui_user_invitation_issued", "ui_user_invitation_smtp"), attempt,
            delegated=attempt.organization_id is not None,
        )
        return attempt.user_id

    def _create_oidc(
        self, payload: UserInvitationCreate, *, language: str, actor_id: int,
        authorize: Callable[[Session], Organization | None],
    ) -> int:
        """Create an active passwordless account with a pre-possession OIDC identity."""
        assert payload.identity_source == "oidc"
        provider_id = payload.oidc_provider_id or ""
        issuer = payload.oidc_issuer
        subject = payload.oidc_subject or ""
        provider = resolve_oidc_provider_map(self.db).get(provider_id)
        if provider is None or not provider.enabled:
            raise ValueError("The OIDC provider is not configured for this invitation.")
        mailer = invitation_mailer(self.db)
        origin = invitation_origin(payload.role)
        provider_name = provider.display_name
        canonical_payload = payload.model_copy(update={"email": payload.email.lower()})

        def persist(db: Session) -> _Attempt:
            _lock_sqlite_writer(db)
            organization = authorize(db)
            if UserQueryService(db).get_by_email(canonical_payload.email):
                raise ResourceConflictError("Email address is unavailable.")
            user = UserProvisioningService(db).stage_local_user(
                canonical_payload, password_hash=None, organization_id=organization.id if organization else None,
            )
            # Federated accounts are active from creation: they sign in through
            # the provider and never receive a local password.
            user.is_active = True
            existing = db.scalar(select(ExternalIdentity).where(
                ExternalIdentity.provider_type == "oidc",
                ExternalIdentity.provider_id == provider_id,
                ExternalIdentity.issuer == issuer,
                ExternalIdentity.subject == subject,
            ).limit(1))
            if existing is not None and existing.revoked_at is not None:
                raise ResourceConflictError("External identity is revoked; explicitly restore its existing link")
            if existing is not None:
                raise ResourceConflictError("External identity subject belongs to another user")
            db.add(ExternalIdentity(
                id=str(uuid4()),
                user_id=user.id,
                provider_type="oidc",
                provider_id=provider_id,
                issuer=issuer,
                subject=subject,
                email=user.email,
                email_verified=False,
                created_at=utcnow(),
                link_source="administrator",
            ))
            ExternalIdentityLinkRequestService(db).close_pending(
                provider_type="oidc",
                provider_id=provider_id,
                issuer=issuer,
                subject=subject,
                user_id=user.id,
                source="administrator",
            )
            row = UiUserInvitation(user_id=user.id, identity_source="oidc")
            db.add(row)
            return self._stage_attempt(
                row, user, organization, mailer=mailer, origin=origin, token=None,
                provider_name=provider_name, language=invitation_language(language),
            )

        try:
            attempt = run_replayable_db_unit(self.db, persist)
        except IntegrityError as exc:
            if is_ui_user_email_uniqueness_conflict(exc):
                raise ResourceConflictError("Email address is unavailable.") from None
            raise

        self._deliver(
            actor_id, ("ui_user_welcome_issued", "ui_user_welcome_smtp"), attempt,
            delegated=attempt.organization_id is not None,
        )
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
            if row.identity_source == "local":
                return self._stage_attempt(
                    row, user, organization, mailer=invitation_mailer(db), origin=invitation_origin(user.role),
                    token=token, language=row.language,
                )
            return self._stage_attempt(
                row, user, organization, mailer=invitation_mailer(db), origin=invitation_origin(user.role),
                token=None, provider_name=self._welcome_provider_name(db, user, row), language=row.language,
            )

        try:
            attempt = run_replayable_db_unit(self.db, persist)
        except IntegrityError as exc:
            if identity_update is not None and is_ui_user_email_uniqueness_conflict(exc):
                raise ResourceConflictError("Email address is unavailable.") from None
            raise
        if attempt is not None:
            actions = (
                ("ui_user_welcome_resent", "ui_user_welcome_smtp")
                if attempt.identity_source != "local"
                else ("ui_user_invitation_resent", "ui_user_invitation_smtp")
            )
            self._deliver(actor_id, actions, attempt, delegated=organization_id is not None)

    def revoke(
        self, user_id: int, *, actor_id: int,
        authorize: Callable[[Session, User], None], organization_id: int | None = None,
    ) -> None:
        def persist(db: Session) -> tuple[str, int | None, str]:
            user, row, _ = self._manage(db, user_id, authorize, organization_id)
            row.revoked_at = utcnow()
            row.token_digest = None
            if row.delivery == "sending":
                row.delivery = "uncertain"
            return row.attempt_id, user.organization_id, row.identity_source

        attempt_id, member_organization, identity_source = run_replayable_db_unit(self.db, persist)
        action = (
            "ui_user_welcome_revoked" if identity_source != "local" else "ui_user_invitation_revoked"
        )
        self._audit(
            actor_id, action, user_id, member_organization, attempt_id,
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
        if row.identity_source != "local":
            # Welcome rows track the identity they were issued for; a revoked
            # or replaced identity closes the row instead of keeping it live.
            external_identity = bool(db.scalar(
                select(has_active_identity(user.id, row.identity_source))
            ))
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
        *, mailer: SMTPMailer, origin: str, token: str | None, language: str,
        provider_name: str | None = None,
    ) -> _Attempt:
        now = utcnow()
        row.email = user.email
        row.role = user.role
        row.organization_id = user.organization_id
        row.auth_version = user.auth_version
        row.language = language
        if token is None:
            # Welcome rows track delivery only: no token, no security expiry.
            row.token_digest = None
            row.expires_at = now
        else:
            row.token_digest = _digest(token)
            row.expires_at = now + _LINK_LIFETIME
        row.attempt_id = str(uuid4())
        row.issued_at = now
        row.send_deadline = now + timedelta(seconds=max(_MIN_SEND_LEASE_SECONDS, 12 * mailer.timeout_seconds))
        row.delivery = "sending"
        return _Attempt(
            user_id=user.id, organization_id=user.organization_id,
            organization_name=organization.name if organization else None,
            attempt_id=row.attempt_id, recipient=user.email, origin=origin, language=language, mailer=mailer,
            identity_source=row.identity_source, provider_name=provider_name, token=token,
        )

    def stage_welcome(
        self, user: User, *, mailer: SMTPMailer, origin: str, language: str,
        provider_name: str, identity_source: str, organization: Organization | None = None,
    ) -> _Attempt:
        """Stage a tokenless welcome row inside the caller's write transaction."""
        row = UiUserInvitation(user_id=user.id, identity_source=identity_source)
        self.db.add(row)
        # The caller flushes once, after _stage_attempt filled every column.
        return self._stage_attempt(
            row, user, organization, mailer=mailer, origin=origin, token=None,
            provider_name=provider_name, language=invitation_language(language),
        )

    def deliver_welcome(
        self, actor_id: int, attempt: _Attempt, *, resent: bool = False, delegated: bool = False,
    ) -> None:
        actions = (
            ("ui_user_welcome_resent", "ui_user_welcome_smtp")
            if resent
            else ("ui_user_welcome_issued", "ui_user_welcome_smtp")
        )
        self._deliver(actor_id, actions, attempt, delegated=delegated)

    def send_signin_instructions(self, *, email: str, provider_id: str, language: str, actor_id: int) -> None:
        """Send simple OIDC sign-in instructions; nothing about the request is stored."""
        provider = resolve_oidc_provider_map(self.db).get(provider_id)
        if provider is None or not provider.enabled:
            raise ValueError("The OIDC provider is not configured for these instructions.")
        recipient = normalize_optional_email(email)
        if not recipient:
            raise ValueError("A valid email address is required.")
        mailer = invitation_mailer(self.db)
        origin = invitation_origin("ui_user")
        language = invitation_language(language)
        self.db.rollback()  # No request transaction during SMTP.
        outcome = send_oidc_signin_instructions(
            mailer, recipient=recipient, origin=origin, provider_name=provider.display_name, language=language,
        )
        actor = self.db.get(User, actor_id, populate_existing=True)
        AuditService(self.db).record_action(
            user=actor, scope="admin", action=_OIDC_SIGNIN_INSTRUCTIONS_AUDIT_ACTION,
            entity_type="oidc_provider", entity_id=provider_id,
            metadata={"outcome": outcome, "language": language},
            status={"failed": "failure", "uncertain": "partial"}.get(outcome, "success"),
        )

    @staticmethod
    def _welcome_provider_name(db: Session, user: User, row: UiUserInvitation) -> str:
        identity = db.scalar(
            select(ExternalIdentity)
            .where(
                ExternalIdentity.user_id == user.id,
                ExternalIdentity.provider_type == row.identity_source,
                ExternalIdentity.revoked_at.is_(None),
            )
            .order_by(ExternalIdentity.created_at)
            .limit(1)
        )
        if identity is None:
            raise ResourceConflictError("The federated identity of this welcome email is no longer available.")
        resolver = resolve_oidc_provider_map if identity.provider_type == "oidc" else resolve_ldap_provider_map
        provider = resolver(db).get(identity.provider_id)
        return provider.display_name if provider else identity.provider_id

    def _deliver(
        self, actor_id: int, actions: tuple[str, str], attempt: _Attempt, *, delegated: bool,
    ) -> None:
        scope = "organization" if delegated else "admin"
        self._audit(actor_id, actions[0], attempt.user_id, attempt.organization_id, attempt.attempt_id, scope=scope)
        self.db.rollback()  # No request transaction during SMTP.
        if attempt.token is not None:
            outcome = send_invitation_email(
                attempt.mailer, recipient=attempt.recipient, origin=attempt.origin, token=attempt.token,
                language=attempt.language, organization_name=attempt.organization_name,
            )
        else:
            outcome = send_welcome_email(
                attempt.mailer, recipient=attempt.recipient, origin=attempt.origin,
                provider_name=attempt.provider_name or attempt.recipient,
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
            actor_id, actions[1], attempt.user_id, attempt.organization_id, attempt.attempt_id,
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

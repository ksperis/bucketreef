# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.domain_errors import (
    AuthSessionNotFoundError,
    ExternalIdentityLinkRequestNotFoundError,
    ExternalIdentityNotFoundError,
    IdentitySecurityAuthorizationError,
)
from app.db import (
    AuthSession,
    ExternalIdentity,
    ExternalIdentityLinkRequest,
    User,
    WebAuthnCredential,
)
from app.core.domain_enums import is_superadmin_ui_role
from app.models.identity_security import (
    AdminExternalIdentityInfo,
    AdminPasskeyInfo,
    AdminSessionInfo,
    AdminUserSecurity,
    ExternalIdentityLinkRequestInfo,
)
from app.services.auth_session_service import AuthSessionService
from app.services.external_identity_query_service import ExternalIdentityQueryService
from app.services.identity_security_policy import ensure_actor_can_manage_user
from app.services.identity_security_requirements import (
    STANDARD_UI_ROLES,
    passkey_required_for_role,
)
from app.services.mappers.auth_session import auth_session_info
from app.services.user_password_reset_state import password_reset_details
from app.services.user_query_service import UserQueryService


class AdminIdentitySecurityService:
    """Read and authorize administrator identity-security targets."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.users = UserQueryService(db)
        self.sessions = AuthSessionService(db)
        self.identity_queries = ExternalIdentityQueryService(db)

    @staticmethod
    def external_identity_info(row: ExternalIdentity) -> AdminExternalIdentityInfo:
        return AdminExternalIdentityInfo(
            id=row.id,
            provider_type=row.provider_type,
            provider_id=row.provider_id,
            issuer=row.issuer,
            subject=row.subject,
            email=row.email,
            email_verified=row.email_verified,
            link_source=row.link_source,
            created_at=row.created_at,
            last_login_at=row.last_login_at,
            revoked_at=row.revoked_at,
        )

    def managed_user(
        self,
        actor: User,
        user_id: int,
        *,
        allow_self: bool = True,
    ) -> User:
        target = self.users.require_by_id(user_id)
        ensure_actor_can_manage_user(actor, target, allow_self=allow_self)
        return target

    def _users_by_id(self, user_ids: set[int]) -> dict[int, User]:
        if not user_ids:
            return {}
        return {
            row.id: row
            for row in self.db.scalars(select(User).where(User.id.in_(user_ids))).all()
        }

    def user_security(
        self,
        actor: User,
        user_id: int,
        *,
        include_revoked: bool,
        include_inactive_sessions: bool,
    ) -> AdminUserSecurity:
        target = self.managed_user(actor, user_id)
        passkeys = select(WebAuthnCredential).where(
            WebAuthnCredential.user_id == target.id
        )
        if not include_revoked:
            passkeys = passkeys.where(WebAuthnCredential.revoked_at.is_(None))
        passkey_rows = self.db.scalars(
            passkeys.order_by(WebAuthnCredential.created_at.asc())
        ).all()
        identities = self.identity_queries.list_for_user(
            target.id,
            include_revoked=include_revoked,
        )
        sessions = self.sessions.list_for_user(
            target.id,
            include_inactive=include_inactive_sessions,
        )
        password_resets = password_reset_details(self.db, [target])
        return AdminUserSecurity(
            user_id=target.id,
            email=target.email,
            role=target.role,
            has_local_password=bool(target.hashed_password),
            is_active=target.is_active,
            passkey_required=passkey_required_for_role(self.db, target.role),
            passkeys=[
                AdminPasskeyInfo(
                    id=row.id,
                    name=row.name,
                    created_at=row.created_at,
                    last_used_at=row.last_used_at,
                    revoked_at=row.revoked_at,
                )
                for row in passkey_rows
            ],
            external_identities=[self.external_identity_info(row) for row in identities],
            sessions=[auth_session_info(row) for row in sessions],
            password_reset=password_resets.get(target.id),
        )

    def managed_identity(
        self,
        actor: User,
        user_id: int,
        identity_id: str,
    ) -> tuple[User, ExternalIdentity]:
        target = self.managed_user(actor, user_id, allow_self=False)
        identity = self.db.scalar(
            select(ExternalIdentity).where(
                ExternalIdentity.id == identity_id,
                ExternalIdentity.user_id == target.id,
            )
        )
        if identity is None:
            raise ExternalIdentityNotFoundError("External identity not found")
        return target, identity

    def managed_user_session(
        self,
        actor: User,
        user_id: int,
        session_id: str,
    ) -> AuthSession:
        target = self.managed_user(actor, user_id)
        session = self.db.scalar(
            select(AuthSession).where(
                AuthSession.id == session_id,
                AuthSession.user_id == target.id,
            )
        )
        if session is None:
            raise AuthSessionNotFoundError("Session not found")
        return session

    def list_link_requests(
        self,
        actor: User,
        *,
        include_decided: bool,
    ) -> list[ExternalIdentityLinkRequestInfo]:
        rows = self.identity_queries.list_link_requests(include_decided=include_decided)
        user_ids = {row.user_id for row in rows}
        users = self._users_by_id(user_ids)
        result: list[ExternalIdentityLinkRequestInfo] = []
        for row in rows:
            target = users.get(row.user_id)
            if target is None or (
                not is_superadmin_ui_role(actor.role)
                and target.role not in STANDARD_UI_ROLES
            ):
                continue
            result.append(
                ExternalIdentityLinkRequestInfo(
                    id=row.id,
                    user_id=target.id,
                    user_email=target.email,
                    user_role=target.role,
                    provider_type=row.provider_type,
                    provider_id=row.provider_id,
                    issuer=row.issuer,
                    subject=row.subject,
                    email=row.email,
                    email_verified=row.email_verified,
                    request_source=row.request_source,
                    status=row.status,
                    created_at=row.created_at,
                    expires_at=row.expires_at,
                    decided_at=row.decided_at,
                    decision_source=row.decision_source,
                )
            )
        return result

    def managed_link_request(
        self,
        actor: User,
        request_id: str,
    ) -> ExternalIdentityLinkRequest:
        link_request = self.db.scalar(
            select(ExternalIdentityLinkRequest).where(
                ExternalIdentityLinkRequest.id == request_id
            )
        )
        if link_request is None:
            raise ExternalIdentityLinkRequestNotFoundError(
                "External identity request not found"
            )
        self.managed_user(actor, link_request.user_id)
        return link_request

    def list_global_sessions(
        self,
        actor: User,
        *,
        include_revoked: bool,
    ) -> list[AdminSessionInfo]:
        rows = self.sessions.list_for_admin(actor, include_revoked=include_revoked)
        user_ids = {row.user_id for row in rows if row.user_id is not None}
        users = self._users_by_id(user_ids)
        return [
            AdminSessionInfo(
                **auth_session_info(row).model_dump(),
                user_email=users[row.user_id].email if row.user_id in users else None,
                user_full_name=(
                    users[row.user_id].full_name if row.user_id in users else None
                ),
                user_role=users[row.user_id].role if row.user_id in users else None,
            )
            for row in rows
        ]

    def managed_global_session(self, actor: User, session_id: str) -> AuthSession:
        row = self.db.scalar(
            select(AuthSession).where(AuthSession.id == session_id)
        )
        if row is None:
            raise AuthSessionNotFoundError("Session not found")
        if row.user_id is None:
            if not is_superadmin_ui_role(actor.role):
                raise IdentitySecurityAuthorizationError("Not authorized")
        else:
            self.managed_user(actor, row.user_id)
        return row

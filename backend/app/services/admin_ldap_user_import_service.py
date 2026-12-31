# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db_transactions import run_replayable_db_unit
from app.core.security import create_ldap_import_selection_token, decode_typed_token
from app.db import AuthSession, ExternalIdentity, User
from app.models.admin_ldap_import import (
    LDAPImportCreatePayload,
    LDAPImportMatchedUser,
    LDAPImportRequest,
    LDAPImportSearchItem,
    LDAPImportSearchResponse,
)
from app.services.auth_session_service import AuthSessionService
from app.services.ldap_provider_settings_service import resolve_ldap_provider_map
from app.services.ldap_service import LDAPAuthService, LDAPIdentity
from app.services.user_associations_service import UserAssociationsService
from app.services.ui_principal_access import user_access_column_values
from app.services.user_invitation_email import invitation_language, invitation_mailer, invitation_origin
from app.services.user_invitation_service import UserInvitationService, _Attempt
from app.services.user_query_service import UserQueryService
from app.utils.normalize import normalize_optional_email, normalize_optional_string
from app.utils.time import utcnow


class AdminLdapUserImportService:
    def __init__(self, db: Session, ldap: LDAPAuthService) -> None:
        self.db = db
        self.ldap = ldap
        self.user_queries = UserQueryService(db)

    @staticmethod
    def _matched_user(user: User | None) -> LDAPImportMatchedUser | None:
        if user is None:
            return None
        return LDAPImportMatchedUser(
            id=int(user.id),
            email=user.email,
            full_name=user.full_name,
            role=user.role,
        )

    def _identity_mapping(self, identity: LDAPIdentity) -> ExternalIdentity | None:
        return self.db.scalar(
            select(ExternalIdentity)
            .where(
                ExternalIdentity.provider_type == "ldap",
                ExternalIdentity.provider_id == identity.provider,
                ExternalIdentity.subject == identity.subject,
            )
            .limit(1)
        )

    def search(
        self,
        *,
        actor: User,
        session: AuthSession,
        provider_id: str,
        query: str,
    ) -> LDAPImportSearchResponse:
        identities, truncated = self.ldap.search_import_candidates(provider_id, query, limit=25)
        items: list[LDAPImportSearchItem] = []
        for identity in identities:
            mapping = self._identity_mapping(identity)
            linked_user = self.db.get(User, mapping.user_id) if mapping else None
            email_match = self.user_queries.get_by_email(identity.email) if identity.email else None
            if mapping and mapping.revoked_at is not None:
                state = "revoked"
            elif mapping:
                state = "linked"
            else:
                state = "available"
            items.append(
                LDAPImportSearchItem(
                    selection_token=create_ldap_import_selection_token(
                        user_id=int(actor.id),
                        session_id=session.id,
                        auth_version=int(actor.auth_version),
                        provider_id=identity.provider,
                        subject=identity.subject,
                        dn=identity.dn,
                    ),
                    provider_id=identity.provider,
                    email=identity.email,
                    full_name=identity.full_name,
                    directory_dn=identity.dn,
                    identity_state=state,
                    linked_user=self._matched_user(linked_user),
                    email_match_user=self._matched_user(email_match),
                )
            )
        return LDAPImportSearchResponse(items=items, truncated=truncated)

    @staticmethod
    def _selection_claims(
        request: LDAPImportRequest,
        *,
        actor: User,
        session: AuthSession,
    ) -> dict:
        claims = decode_typed_token(
            request.selection_token,
            expected_type="ldap_import_selection",
        )
        if claims is None:
            raise ValueError("LDAP import selection expired or is invalid; search again")
        if (
            claims.get("uid") != actor.id
            or claims.get("sid") != session.id
            or claims.get("auth_version") != actor.auth_version
        ):
            raise ValueError("LDAP import selection does not belong to the current administrator session")
        if not claims.get("provider_id") or not claims.get("ldap_subject") or not claims.get("ldap_dn"):
            raise ValueError("LDAP import selection is incomplete; search again")
        return claims

    def import_user(
        self,
        request: LDAPImportRequest,
        *,
        actor: User,
        session: AuthSession,
    ) -> tuple[User, str]:
        claims = self._selection_claims(request, actor=actor, session=session)
        identity = self.ldap.reread_import_identity(
            str(claims["provider_id"]),
            dn=str(claims["ldap_dn"]),
            subject=str(claims["ldap_subject"]),
        )
        persisted_at = utcnow()
        external_identity_id = str(uuid.uuid4())
        # Validate the relay and the origin before any write so a missing SMTP
        # configuration never creates an account or a tracking row.
        welcome = None
        if request.action == "create" and request.create is not None and request.create.send_welcome_email:
            welcome = (
                invitation_mailer(self.db),
                invitation_origin(request.create.role),
                invitation_language(request.create.language),
                self._welcome_provider_name(self.db, identity.provider),
            )

        def persist_import_once(write_db: Session) -> tuple[int, _Attempt | None]:
            service = AdminLdapUserImportService(write_db, self.ldap)
            attempt: _Attempt | None = None
            mapping = service._identity_mapping(identity)
            if request.action == "create":
                if mapping is not None:
                    if mapping.revoked_at is not None:
                        raise ValueError("LDAP identity is revoked; explicitly restore its existing link")
                    raise ValueError("LDAP identity is already linked to a UI user")
                assert request.create is not None
                imported = service._create_user(
                    identity,
                    request.create,
                    external_identity_id=external_identity_id,
                    created_at=persisted_at,
                )
                if welcome is not None:
                    attempt = UserInvitationService(write_db).stage_welcome(
                        imported,
                        mailer=welcome[0],
                        origin=welcome[1],
                        language=welcome[2],
                        provider_name=welcome[3],
                        identity_source="ldap",
                    )
            else:
                assert request.target_user_id is not None
                target = service.user_queries.require_by_id(request.target_user_id)
                if request.action == "restore":
                    imported = service._restore_identity(
                        identity,
                        target,
                        mapping,
                        revoked_at=persisted_at,
                    )
                else:
                    imported = service._link_identity(
                        identity,
                        target,
                        mapping,
                        external_identity_id=external_identity_id,
                        created_at=persisted_at,
                    )
            write_db.flush()
            return int(imported.id), attempt

        imported_id, attempt = run_replayable_db_unit(self.db, persist_import_once)
        imported = self.db.get(User, imported_id, populate_existing=True)
        if imported is None:  # pragma: no cover - defensive consistency check
            raise RuntimeError("Imported LDAP user could not be reloaded")
        if attempt is not None:
            UserInvitationService(self.db).deliver_welcome(actor.id, attempt)
        return imported, identity.provider

    @staticmethod
    def _welcome_provider_name(db: Session, provider_id: str) -> str:
        provider = resolve_ldap_provider_map(db).get(provider_id)
        return provider.display_name if provider else provider_id

    def _create_user(
        self,
        identity: LDAPIdentity,
        payload: LDAPImportCreatePayload,
        *,
        external_identity_id: str,
        created_at: datetime,
    ) -> User:
        email = normalize_optional_email(payload.email)
        if self.user_queries.get_by_email(email):
            raise ValueError("A UI user with this email already exists; link the LDAP identity instead")
        role = payload.role
        user = User(
            email=email,
            full_name=normalize_optional_string(payload.full_name),
            hashed_password=None,
            is_active=True,
            role=role,
            **user_access_column_values(payload, role=role),
        )
        self.db.add(user)
        self.db.flush()

        external_identity = ExternalIdentity(
            id=external_identity_id,
            user_id=user.id,
            provider_type="ldap",
            provider_id=identity.provider,
            issuer=None,
            subject=identity.subject,
            email=identity.email,
            email_verified=False,
            created_at=created_at,
            link_source="administrator",
        )
        self.db.add(external_identity)

        associations = UserAssociationsService(self.db)
        associations.apply_updates(user, payload)
        self.db.add(user)
        return user

    def _link_identity(
        self,
        identity: LDAPIdentity,
        target: User,
        mapping: ExternalIdentity | None,
        *,
        external_identity_id: str,
        created_at: datetime,
    ) -> User:
        if mapping is not None:
            if mapping.revoked_at is not None:
                raise ValueError("LDAP identity is revoked; explicitly restore its existing link")
            if mapping.user_id == target.id:
                raise ValueError("LDAP identity is already linked to this UI user")
            raise ValueError("LDAP identity is already linked to another UI user")
        row = ExternalIdentity(
            id=external_identity_id,
            user_id=target.id,
            provider_type="ldap",
            provider_id=identity.provider,
            issuer=None,
            subject=identity.subject,
            email=identity.email,
            email_verified=False,
            created_at=created_at,
            link_source="administrator",
        )
        target.auth_version += 1
        self.db.add_all([row, target])
        AuthSessionService(self.db).revoke_all_for_user_in_transaction(
            target,
            "external_identity_changed",
            increment_version=False,
            now=created_at,
        )
        return target

    def _restore_identity(
        self,
        identity: LDAPIdentity,
        target: User,
        mapping: ExternalIdentity | None,
        *,
        revoked_at: datetime,
    ) -> User:
        if mapping is None or mapping.revoked_at is None:
            raise ValueError("LDAP identity does not have a revoked link to restore")
        if mapping.user_id != target.id:
            raise ValueError("Revoked LDAP identity belongs to another UI user")
        mapping.revoked_at = None
        mapping.email = identity.email
        mapping.email_verified = False
        target.auth_version += 1
        self.db.add_all([mapping, target])
        AuthSessionService(self.db).revoke_all_for_user_in_transaction(
            target,
            "external_identity_restored",
            increment_version=False,
            now=revoked_at,
        )
        return target

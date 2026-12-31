# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.domain_enums import is_admin_ui_role
from app.db import User
from app.models.auth import LinkDecisionRequest
from app.models.identity_security import (
    AdminExternalIdentityInfo,
    AdminExternalIdentityRequest,
    AdminSessionInfo,
    AdminSetPasswordRequest,
    AdminUserSecurity,
    ExternalIdentityLinkDecisionResponse,
    ExternalIdentityLinkRequestInfo,
)
from app.models.user import UserUpdate, validate_password_policy
from app.models.user_invitation import InvitationRevocation
from app.routers.dependencies import (
    get_audit_service,
    get_current_ui_admin,
)
from app.routers.identity_security_policy import (
    ensure_actor_can_manage_user,
    identity_security_http_errors,
    require_admin_interactive_session,
    require_admin_sensitive_action,
)
from app.routers.user_password_reset_errors import password_reset_route_errors
from app.services.admin_identity_security_service import AdminIdentitySecurityService
from app.services.audit_service import AuditService
from app.services.auth_session_service import AuthSessionService
from app.services.external_identity_link_request_service import ExternalIdentityLinkRequestService
from app.services.external_identity_user_service import ExternalIdentityUserService
from app.services.identity_security_requirements import passkey_required_for_role
from app.services.mfa_reset_service import MfaResetService
from app.services.user_password_reset_service import UserPasswordResetService
from app.services.user_update_service import UserUpdateService
from app.utils.http_errors import (
    raise_bad_request_from_value_error,
    raise_http_error_from_value_error,
    raise_http_exception_from_exception,
)


router = APIRouter(prefix="/admin", tags=["admin-identity-security"])


@router.get("/users/{user_id}/security", response_model=AdminUserSecurity)
def get_user_security(
    request: Request,
    user_id: int,
    include_revoked: bool = Query(True),
    include_inactive_sessions: bool = Query(False),
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_ui_admin),
) -> AdminUserSecurity:
    require_admin_interactive_session(request, db, actor)
    with identity_security_http_errors():
        return AdminIdentitySecurityService(db).user_security(
            actor,
            user_id,
            include_revoked=include_revoked,
            include_inactive_sessions=include_inactive_sessions,
        )


@router.post("/users/{user_id}/mfa/reset", status_code=status.HTTP_204_NO_CONTENT)
def reset_user_mfa(
    request: Request,
    user_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_ui_admin),
    audit: AuditService = Depends(get_audit_service),
) -> None:
    require_admin_sensitive_action(request, db, actor)
    with identity_security_http_errors():
        target = AdminIdentitySecurityService(db).managed_user(
            actor,
            user_id,
            allow_self=False,
        )
    result = MfaResetService(db).reset(target, reason="administrator_mfa_reset")
    enrollment_required = passkey_required_for_role(db, target.role)
    audit.record_action(
        user=actor,
        scope="security",
        action="administrator_reset_user_mfa",
        entity_type="ui_user",
        entity_id=str(target.id),
        metadata={
            "passkey_enrollment_required": enrollment_required,
            "passkeys_removed": result.passkeys_removed,
            "recovery_codes_removed": result.recovery_codes_removed,
            "challenges_removed": result.challenges_removed,
        },
    )
    return None


@router.put("/users/{user_id}/security/password", status_code=status.HTTP_204_NO_CONTENT)
def set_user_password(
    request: Request,
    user_id: int,
    payload: AdminSetPasswordRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_ui_admin),
    audit: AuditService = Depends(get_audit_service),
) -> None:
    require_admin_sensitive_action(request, db, actor)
    with identity_security_http_errors():
        target = AdminIdentitySecurityService(db).managed_user(
            actor,
            user_id,
            allow_self=False,
        )
    try:
        validate_password_policy(payload.password)
        UserUpdateService(db).update_user(target.id, UserUpdate(password=payload.password))
    except ValueError as exc:
        raise_bad_request_from_value_error(exc)
    audit.record_action(
        user=actor,
        scope="security",
        action="administrator_set_local_password",
        entity_type="ui_user",
        entity_id=str(target.id),
        metadata={"sessions_revoked": True},
    )


def _password_reset_authorize(actor_id: int):
    """Re-validate the administrator inside the write transaction, as invitations do."""

    def authorize(write_db: Session, user: User) -> None:
        actor = write_db.get(User, actor_id, populate_existing=True)
        if actor is None or not actor.is_active or not is_admin_ui_role(actor.role):
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Not authorized")
        ensure_actor_can_manage_user(actor, user, allow_self=False)

    return authorize


@router.post("/users/{user_id}/password-reset", status_code=status.HTTP_204_NO_CONTENT)
def request_user_password_reset(
    request: Request,
    user_id: int,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_ui_admin),
) -> None:
    require_admin_sensitive_action(request, db, actor)
    actor_id = actor.id
    with identity_security_http_errors():
        target = AdminIdentitySecurityService(db).managed_user(actor, user_id, allow_self=False)
    with password_reset_route_errors():
        UserPasswordResetService(db).request(
            target.id, actor_id=actor_id, authorize=_password_reset_authorize(actor_id),
        )


@router.post("/users/{user_id}/password-reset/revoke", status_code=status.HTTP_204_NO_CONTENT)
def revoke_user_password_reset(
    request: Request,
    user_id: int,
    payload: InvitationRevocation,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_ui_admin),
) -> None:
    require_admin_sensitive_action(request, db, actor)
    actor_id = actor.id
    with identity_security_http_errors():
        target = AdminIdentitySecurityService(db).managed_user(actor, user_id, allow_self=False)
    with password_reset_route_errors():
        UserPasswordResetService(db).revoke(
            target.id, actor_id=actor_id, authorize=_password_reset_authorize(actor_id),
        )


@router.post(
    "/users/{user_id}/external-identities",
    response_model=AdminExternalIdentityInfo,
    status_code=status.HTTP_201_CREATED,
)
def add_user_external_identity(
    request: Request,
    user_id: int,
    payload: AdminExternalIdentityRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_ui_admin),
    audit: AuditService = Depends(get_audit_service),
) -> AdminExternalIdentityInfo:
    require_admin_sensitive_action(request, db, actor)
    security = AdminIdentitySecurityService(db)
    with identity_security_http_errors():
        target = security.managed_user(actor, user_id, allow_self=False)
    try:
        identity, changed = ExternalIdentityUserService(db).provision_identity(
            user=target,
            provider_type=payload.provider_type,
            provider_id=payload.provider_id,
            issuer=payload.issuer,
            subject=payload.subject,
            email=payload.email,
            email_verified=payload.email_verified,
            restore=payload.restore,
            link_source="administrator",
        )
    except ValueError as exc:
        raise_http_error_from_value_error(exc)
    audit.record_action(
        user=actor,
        scope="security",
        action="administrator_external_identity_linked" if changed else "administrator_external_identity_unchanged",
        entity_type="external_identity",
        entity_id=identity.id,
        metadata={"provider_type": identity.provider_type, "provider_id": identity.provider_id},
    )
    return security.external_identity_info(identity)


@router.delete("/users/{user_id}/external-identities/{identity_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_user_external_identity(
    request: Request,
    user_id: int,
    identity_id: str,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_ui_admin),
    audit: AuditService = Depends(get_audit_service),
) -> None:
    require_admin_sensitive_action(request, db, actor)
    with identity_security_http_errors():
        _, identity = AdminIdentitySecurityService(db).managed_identity(
            actor,
            user_id,
            identity_id,
        )
    try:
        ExternalIdentityUserService(db).revoke_identity(identity.id, reason="administrator_identity_revoked")
    except ValueError as exc:
        raise_http_error_from_value_error(exc)
    audit.record_action(
        user=actor,
        scope="security",
        action="administrator_external_identity_revoked",
        entity_type="external_identity",
        entity_id=identity.id,
        metadata={"provider_type": identity.provider_type, "provider_id": identity.provider_id},
    )


@router.post("/users/{user_id}/external-identities/{identity_id}/restore", response_model=AdminExternalIdentityInfo)
def restore_user_external_identity(
    request: Request,
    user_id: int,
    identity_id: str,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_ui_admin),
    audit: AuditService = Depends(get_audit_service),
) -> AdminExternalIdentityInfo:
    require_admin_sensitive_action(request, db, actor)
    security = AdminIdentitySecurityService(db)
    with identity_security_http_errors():
        _, identity = security.managed_identity(actor, user_id, identity_id)
    try:
        restored = ExternalIdentityUserService(db).restore_identity(identity.id)
    except ValueError as exc:
        raise_http_error_from_value_error(exc)
    audit.record_action(
        user=actor,
        scope="security",
        action="administrator_external_identity_restored",
        entity_type="external_identity",
        entity_id=restored.id,
        metadata={"provider_type": restored.provider_type, "provider_id": restored.provider_id},
    )
    return security.external_identity_info(restored)


@router.delete("/users/{user_id}/security/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_user_session(
    request: Request,
    user_id: int,
    session_id: str,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_ui_admin),
    audit: AuditService = Depends(get_audit_service),
) -> None:
    require_admin_interactive_session(request, db, actor)
    with identity_security_http_errors():
        session = AdminIdentitySecurityService(db).managed_user_session(
            actor,
            user_id,
            session_id,
        )
    AuthSessionService(db).revoke_session(session.id, "administrator_revoked")
    audit.record_action(
        user=actor,
        scope="security",
        action="administrator_revoke_session",
        entity_type="auth_session",
        entity_id=session.id,
    )


@router.get("/identity/link-requests", response_model=list[ExternalIdentityLinkRequestInfo])
def list_identity_link_requests(
    request: Request,
    include_decided: bool = Query(False),
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_ui_admin),
) -> list[ExternalIdentityLinkRequestInfo]:
    require_admin_interactive_session(request, db, actor)
    return AdminIdentitySecurityService(db).list_link_requests(
        actor,
        include_decided=include_decided,
    )


@router.post(
    "/identity/link-requests/{request_id}",
    response_model=ExternalIdentityLinkDecisionResponse,
)
def decide_identity_link_request(
    request: Request,
    request_id: str,
    payload: LinkDecisionRequest,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_ui_admin),
    audit: AuditService = Depends(get_audit_service),
) -> ExternalIdentityLinkDecisionResponse:
    require_admin_interactive_session(request, db, actor)
    with identity_security_http_errors():
        AdminIdentitySecurityService(db).managed_link_request(actor, request_id)
    if payload.approve:
        require_admin_sensitive_action(request, db, actor)
    try:
        decided = ExternalIdentityLinkRequestService(db).decide(
            request_id,
            superadmin=actor,
            approve=payload.approve,
            reason=payload.reason,
        )
    except ValueError as exc:
        raise_bad_request_from_value_error(exc)
    audit.record_action(
        user=actor,
        scope="security",
        action="external_identity_link_decision",
        entity_type="external_identity_link_request",
        entity_id=decided.id,
        metadata={
            "decision": decided.status,
            "provider_type": decided.provider_type,
            "provider_id": decided.provider_id,
        },
    )
    return ExternalIdentityLinkDecisionResponse(
        id=decided.id,
        status=decided.status,
    )


@router.get("/identity/sessions", response_model=list[AdminSessionInfo])
def list_global_sessions(
    request: Request,
    include_revoked: bool = Query(False),
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_ui_admin),
) -> list[AdminSessionInfo]:
    require_admin_interactive_session(request, db, actor)
    return AdminIdentitySecurityService(db).list_global_sessions(
        actor,
        include_revoked=include_revoked,
    )


@router.delete("/identity/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_global_session(
    request: Request,
    session_id: str,
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_ui_admin),
    audit: AuditService = Depends(get_audit_service),
) -> None:
    require_admin_interactive_session(request, db, actor)
    with identity_security_http_errors():
        row = AdminIdentitySecurityService(db).managed_global_session(actor, session_id)
    AuthSessionService(db).revoke_session(row.id, "administrator_revoked")
    audit.record_action(
        user=actor,
        scope="security",
        action="administrator_revoke_session",
        entity_type="auth_session",
        entity_id=row.id,
    )

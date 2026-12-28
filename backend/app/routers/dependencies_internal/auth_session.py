# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from datetime import timedelta
from typing import Optional

from fastapi import Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import constant_time_equal, decode_typed_token
from app.db import AuthSession, User
from app.core.domain_enums import UserRole, is_admin_ui_role, is_superadmin_ui_role
from app.services.access_context_contracts import ManagerActor, ManagerSessionPrincipal

from app.services import effective_access_service
from app.services.api_token_service import ApiTokenService
from app.services.organization_scope import has_allocated_native_resources
from app.services.auth_session_service import AuthSessionError, AuthSessionService
from app.services.session_service import SessionService
from app.services.webauthn_service import WebAuthnService
from app.utils.request_paths import path_matches_prefix
from app.utils.request_security import require_trusted_origin
from app.utils.time import utcnow


settings = get_settings()
bearer_scheme = HTTPBearer(auto_error=False)
_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_REQUEST_AUTH_SESSION_ATTR = "bucketreef_auth_session"


def cache_auth_session(request: Request, session: AuthSession) -> None:
    setattr(request.state, _REQUEST_AUTH_SESSION_ATTR, session)


def current_auth_session(request: Request, db: Session) -> AuthSession:
    cached = getattr(request.state, _REQUEST_AUTH_SESSION_ATTR, None)
    if isinstance(cached, AuthSession):
        return cached
    token = request.cookies.get(settings.access_token_cookie_name)
    try:
        row, _, _ = AuthSessionService(db).validate_access_token(token or "")
    except AuthSessionError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="UI session required",
        ) from exc
    cache_auth_session(request, row)
    return row


def require_recent_mfa(request: Request, db: Session) -> AuthSession:
    row = current_auth_session(request, db)
    if not WebAuthnService(db).is_recent(row):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Recent WebAuthn verification required",
        )
    return row


def require_recent_primary_auth(request: Request, db: Session) -> AuthSession:
    row = current_auth_session(request, db)
    if row.created_at < utcnow() - timedelta(minutes=settings.mfa_recent_minutes):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Recent primary authentication required",
        )
    return row


def _required_api_scope(request: Request) -> Optional[str]:
    path = request.url.path
    if path == f"{settings.api_prefix}/browser/sts/credentials":
        return None
    access = "read" if request.method in {"GET", "HEAD", "OPTIONS"} else "write"
    mappings = (
        (f"{settings.api_prefix}/admin/", "admin"),
        (f"{settings.api_prefix}/manager/", "manager"),
        (f"{settings.api_prefix}/browser", "browser"),
        (f"{settings.api_prefix}/portal", "portal"),
        (f"{settings.api_prefix}/ceph-admin/", "ceph-admin"),
        (f"{settings.api_prefix}/storage-ops", "storage-ops"),
        (f"{settings.api_prefix}/users/me", "profile"),
        (f"{settings.api_prefix}/me", "profile"),
        (f"{settings.api_prefix}/connections", "browser"),
    )
    for prefix, domain in mappings:
        if path_matches_prefix(path, prefix):
            return f"{domain}:{access}"
    return None


def _resolve_bearer(db: Session, token: str, request: Request) -> User:
    claims = decode_typed_token(token, expected_type="api_access")
    if claims is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API token")
    required_scope = _required_api_scope(request)
    if required_scope is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="API tokens are not allowed for this route")
    token_service = ApiTokenService(db)
    resolved = token_service.resolve_and_mark_used(
        claims,
        token=token,
        required_scope=required_scope,
    )
    if resolved is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="API token expired or revoked")
    user, token_row = resolved
    if required_scope not in token_row.scopes:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="API token scope is insufficient")
    return user


def _resolve_cookie(db: Session, token: str, request: Request) -> ManagerActor:
    try:
        auth_session, principal, token_type = AuthSessionService(db).validate_access_token(token)
    except AuthSessionError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired or invalid") from exc
    cache_auth_session(request, auth_session)
    if request.method in _UNSAFE_METHODS:
        require_trusted_origin(request)
        submitted = request.headers.get("x-csrf-token")
        cookie_value = request.cookies.get(settings.csrf_cookie_name)
        if not submitted or not constant_time_equal(submitted, cookie_value):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid CSRF token")
        if not AuthSessionService(db).validate_csrf(auth_session, submitted):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid CSRF token")
    if token_type == "s3_access":
        if has_allocated_native_resources(db):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access-key login is disabled")
        return SessionService(db).to_principal(principal)
    return principal


def get_current_actor(
    request: Request,
    db: Session = Depends(get_db),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> ManagerActor:
    cookie_token = request.cookies.get(settings.access_token_cookie_name)
    bearer_token = credentials.credentials if credentials else None
    if cookie_token and bearer_token:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cookie and Bearer authentication cannot be combined")
    if bearer_token:
        return _resolve_bearer(db, bearer_token, request)
    if cookie_token:
        return _resolve_cookie(db, cookie_token, request)
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")


def get_current_user(actor: ManagerActor = Depends(get_current_actor)) -> User:
    if isinstance(actor, ManagerSessionPrincipal):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="S3 session not allowed for this endpoint")
    return actor


def get_current_ui_admin(user: User = Depends(get_current_user)) -> User:
    if user.organization_id is not None or not is_admin_ui_role(user.role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized")
    return user


def get_current_ui_superadmin(user: User = Depends(get_current_user)) -> User:
    if user.organization_id is not None or not is_superadmin_ui_role(user.role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized")
    return user


def get_current_ceph_admin(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> User:
    effective = effective_access_service.EffectiveAccessService(db).resolve_user(user)
    if not is_admin_ui_role(user.role) or not effective.can_access_ceph_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized")
    return user


def get_current_storage_ops_admin(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> User:
    effective = effective_access_service.EffectiveAccessService(db).resolve_user(user)
    if user.role not in {UserRole.UI_SUPERADMIN.value, UserRole.UI_ADMIN.value, UserRole.UI_USER.value} or not effective.can_access_storage_ops:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized")
    return user


def get_current_account_admin(actor: ManagerActor = Depends(get_current_actor)) -> ManagerActor:
    if isinstance(actor, User) and actor.role not in {
        UserRole.UI_SUPERADMIN.value,
        UserRole.UI_ADMIN.value,
        UserRole.UI_USER.value,
    }:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized")
    return actor


def get_current_account_user(user: User = Depends(get_current_user)) -> User:
    if user.role not in {UserRole.UI_SUPERADMIN.value, UserRole.UI_ADMIN.value, UserRole.UI_USER.value}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized")
    return user


def require_internal_cron_token(x_internal_token: Optional[str] = Header(None, alias="X-Internal-Token")) -> None:
    expected = settings.internal_cron_token
    if not expected:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Internal token is not configured")
    if not constant_time_equal(x_internal_token, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid internal token")

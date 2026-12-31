# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import hashlib
import secrets
import uuid

from fastapi import Request, Response

from app.core.config import REFRESH_TOKEN_COOKIE_PATH, get_settings
from app.core.security import create_pre_auth_token
from app.db import User
from app.services.auth_session_service import SessionCredentials


_settings = get_settings()


def _external_identity_browser_binding_hash(raw_secret: str) -> str:
    return hashlib.sha256(raw_secret.encode("utf-8")).hexdigest()


def external_identity_browser_binding(request: Request) -> str | None:
    return request.cookies.get(_settings.external_identity_browser_cookie_name)


def external_identity_browser_binding_hash(request: Request) -> str | None:
    raw_secret = external_identity_browser_binding(request)
    return _external_identity_browser_binding_hash(raw_secret) if raw_secret else None


def ensure_external_identity_browser_binding(request: Request, response: Response) -> tuple[str, str]:
    raw_secret = external_identity_browser_binding(request) or secrets.token_urlsafe(32)
    response.set_cookie(
        _settings.external_identity_browser_cookie_name,
        raw_secret,
        max_age=max(
            _settings.oidc_state_ttl_seconds,
            _settings.external_identity_link_attempt_ttl_seconds,
        ),
        httponly=True,
        secure=_settings.refresh_token_cookie_secure,
        samesite=_settings.refresh_token_cookie_samesite,
        path="/api/auth",
    )
    return raw_secret, _external_identity_browser_binding_hash(raw_secret)


def set_auth_cookies(response: Response, credentials: SessionCredentials) -> None:
    common = {
        "secure": _settings.refresh_token_cookie_secure,
        "samesite": _settings.refresh_token_cookie_samesite,
        "domain": None,
    }
    response.set_cookie(
        _settings.access_token_cookie_name,
        credentials.access_token,
        max_age=_settings.access_token_expire_minutes * 60,
        httponly=True,
        path="/api",
        **common,
    )
    response.set_cookie(
        _settings.refresh_token_cookie_name,
        credentials.refresh_token,
        max_age=_settings.refresh_token_expire_minutes * 60,
        httponly=True,
        path=REFRESH_TOKEN_COOKIE_PATH,
        **common,
    )
    if credentials.csrf_token:
        response.set_cookie(
            _settings.csrf_cookie_name,
            credentials.csrf_token,
            max_age=_settings.refresh_token_expire_minutes * 60,
            httponly=False,
            path="/",
            **common,
        )


def set_pre_auth_cookie(response: Response, user: User, purpose: str) -> None:
    token = create_pre_auth_token(
        user_id=user.id,
        session_id=str(uuid.uuid4()),
        auth_version=user.auth_version,
        purpose=purpose,
    )
    response.set_cookie(
        _settings.pre_auth_cookie_name,
        token,
        max_age=_settings.pre_auth_expire_minutes * 60,
        httponly=True,
        secure=_settings.refresh_token_cookie_secure,
        samesite=_settings.refresh_token_cookie_samesite,
        path="/api/auth",
    )


def clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(_settings.access_token_cookie_name, path="/api")
    response.delete_cookie(_settings.refresh_token_cookie_name, path=REFRESH_TOKEN_COOKIE_PATH)
    response.delete_cookie(_settings.csrf_cookie_name, path="/")
    response.delete_cookie(_settings.pre_auth_cookie_name, path="/api/auth")

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Public password-reset routes consuming a single-use link."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.user_password_reset import (
    PasswordResetAcceptance,
    PasswordResetRequestAccepted,
    PasswordResetRequestEmail,
)
from app.routers.auth_common import AuthAttemptContext
from app.routers.dependencies import get_audit_service
from app.services.app_settings_service import load_app_settings_for_db
from app.services.audit_service import AuditService
from app.services.user_password_reset_service import (
    PasswordResetUnavailableError,
    UserPasswordResetService,
)
from app.utils.request_security import require_trusted_origin


router = APIRouter()


@router.post("/password-reset/request", response_model=PasswordResetRequestAccepted)
def request_password_reset(
    request: Request,
    payload: PasswordResetRequestEmail,
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> PasswordResetRequestAccepted:
    """Public "Forgot your password?" entry point.

    The answer is deliberately identical for every outcome: an eligible
    account, an unknown address, a disabled setting and an unusable relay all
    return the same payload, so the endpoint reveals neither accounts nor
    configuration.
    """
    require_trusted_origin(request)
    attempt = AuthAttemptContext.from_request(
        request=request, db=db, audit_service=audit_service,
        account_key=f"password-reset-request:{payload.email}",
    )
    attempt.check_rate_limit(
        user_email=None, scope="security", action="password_reset_request_rate_limited", entity_type="ui_user",
        audit_message="Password reset request rate limit exceeded",
        public_detail="Too many password reset requests. Please try again later.",
    )
    # Every request consumes the window budget, eligible or not: the mail
    # relay and the account-enumeration surface share one anti-abuse limit.
    attempt.record_attempt()
    if not load_app_settings_for_db(db).general.allow_public_password_reset_request:
        return PasswordResetRequestAccepted()
    UserPasswordResetService(db).request_for_email(payload.email, client_ip=attempt.ip_address)
    return PasswordResetRequestAccepted()


@router.post("/password-reset/accept", status_code=status.HTTP_204_NO_CONTENT)
def accept_password_reset(
    request: Request,
    payload: PasswordResetAcceptance,
    audit_service: AuditService = Depends(get_audit_service),
    db: Session = Depends(get_db),
) -> None:
    origin = require_trusted_origin(request)
    attempt = AuthAttemptContext.from_request(
        request=request, db=db, audit_service=audit_service, account_key="ui-user-password-reset",
    )
    attempt.check_rate_limit(
        user_email=None, scope="security", action="ui_user_password_reset_accept_rate_limited", entity_type="ui_user",
        audit_message="Password reset acceptance rate limit exceeded",
        public_detail="Too many password reset attempts. Please try again later.",
    )
    try:
        UserPasswordResetService(db).accept(
            payload.token.get_secret_value(), payload.password.get_secret_value(), origin=origin,
        )
    except PasswordResetUnavailableError:
        attempt.record_failure(
            user_email=None, scope="security", action="ui_user_password_reset_rejected", entity_type="ui_user",
            message="Password reset link is unavailable",
        )
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail={"code": "password_reset_unavailable"}) from None
    except ValueError:
        attempt.record_failure(
            user_email=None, scope="security", action="ui_user_password_reset_rejected", entity_type="ui_user",
            message="Password reset password policy was not satisfied",
        )
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail={"code": "password_reset_password_policy"}) from None
    attempt.clear_rate_limit()

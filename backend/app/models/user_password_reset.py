# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from datetime import datetime
from typing import Literal

from pydantic import EmailStr, Field, SecretStr

from app.models.base import ApiModel
from app.models.user_invitation import InvitationDelivery


PasswordResetState = Literal["pending", "expired", "needs_resend", "consumed", "revoked"]


class PasswordResetDetails(ApiModel):
    state: PasswordResetState
    delivery: InvitationDelivery
    issued_at: datetime
    expires_at: datetime
    consumed_at: datetime | None
    revoked_at: datetime | None
    can_resend: bool
    can_revoke: bool


class PasswordResetAcceptance(ApiModel):
    token: SecretStr = Field(default=SecretStr(""), max_length=128)
    password: SecretStr = Field(max_length=1024)


class PasswordResetRequestEmail(ApiModel):
    email: EmailStr


PASSWORD_RESET_REQUEST_MESSAGE = (
    "If an account matches that address, a password reset link is on its way."
)


class PasswordResetRequestAccepted(ApiModel):
    """Uniform public answer: eligible, unknown, disabled and misconfigured
    deployments all return this exact payload."""

    message: str = PASSWORD_RESET_REQUEST_MESSAGE

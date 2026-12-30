# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from datetime import datetime
from typing import Literal

from pydantic import Field, SecretStr

from app.models.base import ApiModel


InvitationState = Literal["pending", "expired", "needs_resend", "accepted", "revoked", "closed"]
InvitationDelivery = Literal["sending", "sent", "failed", "uncertain"]


class InvitationPreferences(ApiModel):
    language: str = Field(default="en", max_length=32)


class InvitationDetails(ApiModel):
    state: InvitationState
    delivery: InvitationDelivery
    issued_at: datetime
    expires_at: datetime
    accepted_at: datetime | None
    revoked_at: datetime | None
    can_resend: bool
    can_revoke: bool


class InvitationRevocation(ApiModel):
    confirmed: Literal[True]


class InvitationAcceptance(ApiModel):
    token: SecretStr = Field(default=SecretStr(""), max_length=128)
    password: SecretStr = Field(max_length=1024)

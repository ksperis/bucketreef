# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from datetime import datetime
from typing import Literal

from pydantic import EmailStr, Field, SecretStr, field_validator

from app.models.base import ApiModel
from app.utils.identity_provider_ids import normalize_identity_provider_id


InvitationState = Literal["pending", "expired", "needs_resend", "accepted", "revoked", "closed"]
InvitationDelivery = Literal["sending", "sent", "failed", "uncertain"]
InvitationIdentitySource = Literal["local", "ldap", "oidc"]


class InvitationPreferences(ApiModel):
    language: str = Field(default="en", max_length=32)


class InvitationDetails(ApiModel):
    # "local" rows carry a single-use activation link; "ldap"/"oidc" rows only
    # track the delivery of a welcome message for a federated account.
    identity_source: InvitationIdentitySource = "local"
    state: InvitationState
    delivery: InvitationDelivery
    issued_at: datetime
    expires_at: datetime
    accepted_at: datetime | None
    revoked_at: datetime | None
    can_resend: bool
    can_revoke: bool


class OidcSigninInstructions(ApiModel):
    """Send simple OIDC sign-in instructions to an address; nothing is stored."""

    email: EmailStr
    provider_id: str = Field(min_length=1, max_length=255)
    language: str = Field(default="en", max_length=32)

    @field_validator("provider_id", mode="before")
    @classmethod
    def normalize_provider_id(cls, value: object) -> str:
        return normalize_identity_provider_id(value)


class InvitationRevocation(ApiModel):
    confirmed: Literal[True]


class InvitationAcceptance(ApiModel):
    token: SecretStr = Field(default=SecretStr(""), max_length=128)
    password: SecretStr = Field(max_length=1024)

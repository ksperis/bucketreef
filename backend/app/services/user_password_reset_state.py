# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from datetime import datetime

from sqlalchemy import case, select, update
from sqlalchemy.orm import Session

from app.db import UiUserPasswordReset, User
from app.models.user_invitation import InvitationDelivery
from app.models.user_password_reset import PasswordResetDetails, PasswordResetState
from app.utils.time import utcnow


def password_reset_matches_user(row: UiUserPasswordReset, user: User) -> bool:
    return (
        row.email == user.email
        and row.role == user.role
        and row.organization_id == user.organization_id
        and row.auth_version == user.auth_version
    )


def password_reset_delivery(row: UiUserPasswordReset, now: datetime) -> InvitationDelivery:
    if row.delivery == "sending" and row.send_deadline <= now:
        return "uncertain"
    return row.delivery


def close_password_reset_for_account(db: Session, user_id: int) -> None:
    """Retire a pending link when the account state no longer matches its purpose."""
    db.execute(update(UiUserPasswordReset).where(
        UiUserPasswordReset.user_id == user_id,
        UiUserPasswordReset.consumed_at.is_(None),
        UiUserPasswordReset.revoked_at.is_(None),
    ).values(
        revoked_at=utcnow(),
        token_digest=None,
        delivery=case((UiUserPasswordReset.delivery == "sending", "uncertain"), else_=UiUserPasswordReset.delivery),
    ))


def password_reset_state(row: UiUserPasswordReset, user: User, now: datetime) -> PasswordResetState:
    if row.consumed_at is not None:
        return "consumed"
    if row.revoked_at is not None:
        return "revoked"
    if not password_reset_matches_user(row, user):
        return "needs_resend"
    if row.expires_at <= now:
        return "expired"
    return "pending"


_MUTABLE_STATES = {"pending", "expired", "needs_resend"}


def password_reset_details(db: Session, users: list[User]) -> dict[int, PasswordResetDetails]:
    if not users:
        return {}
    users_by_id = {user.id: user for user in users}
    rows = db.execute(select(UiUserPasswordReset).where(
        UiUserPasswordReset.user_id.in_(users_by_id),
    )).scalars()
    now = utcnow()
    details = {}
    for row in rows:
        state = password_reset_state(row, users_by_id[row.user_id], now)
        delivery = password_reset_delivery(row, now)
        mutable = state in _MUTABLE_STATES
        details[row.user_id] = PasswordResetDetails(
            state=state,
            delivery=delivery,
            issued_at=row.issued_at,
            expires_at=row.expires_at,
            consumed_at=row.consumed_at,
            revoked_at=row.revoked_at,
            can_resend=mutable and delivery != "sending",
            can_revoke=mutable,
        )
    return details

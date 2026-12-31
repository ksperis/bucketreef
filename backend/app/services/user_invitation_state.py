# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from datetime import datetime

from sqlalchemy import case, select, update
from sqlalchemy.orm import Session

from app.db import ExternalIdentity, UiUserInvitation, User
from app.models.user_invitation import InvitationDelivery, InvitationDetails, InvitationState
from app.utils.time import utcnow


def has_external_identity(user_id):
    return select(ExternalIdentity.id).where(
        ExternalIdentity.user_id == user_id,
    ).exists()


def has_active_identity(user_id, identity_source):
    # Welcome rows close when the federated identity they welcome with is gone,
    # including when that identity was explicitly revoked.
    return select(ExternalIdentity.id).where(
        ExternalIdentity.user_id == user_id,
        ExternalIdentity.provider_type == identity_source,
        ExternalIdentity.revoked_at.is_(None),
    ).exists()


def close_invitation_for_local_credentials(db: Session, user_id: int) -> None:
    """Prevent reissuing a link after provisioning the account another way.

    Only local activation links are closed explicitly: federated welcome rows
    carry no token and are retired by their computed state instead.
    """
    db.execute(update(UiUserInvitation).where(
        UiUserInvitation.user_id == user_id,
        UiUserInvitation.identity_source == "local",
        UiUserInvitation.accepted_at.is_(None),
        UiUserInvitation.revoked_at.is_(None),
    ).values(
        revoked_at=utcnow(),
        token_digest=None,
        delivery=case((UiUserInvitation.delivery == "sending", "uncertain"), else_=UiUserInvitation.delivery),
    ))


def invitation_matches_user(row: UiUserInvitation, user: User) -> bool:
    return (
        row.email == user.email
        and row.role == user.role
        and row.organization_id == user.organization_id
        and row.auth_version == user.auth_version
    )


def invitation_delivery(row: UiUserInvitation, now: datetime) -> InvitationDelivery:
    if row.delivery == "sending" and row.send_deadline <= now:
        return "uncertain"
    return row.delivery


def invitation_state(
    row: UiUserInvitation, user: User, external_identity: bool, now: datetime,
) -> InvitationState:
    if row.identity_source != "local":
        # Welcome rows track the delivery of a welcome message only: no token,
        # no security expiry. They close when the federated account stops being
        # a passwordless federated account, including identity revocation.
        if row.revoked_at is not None:
            return "revoked"
        if not user.is_active or user.hashed_password is not None or not external_identity:
            return "closed"
        if not invitation_matches_user(row, user):
            return "needs_resend"
        return "pending"
    if row.accepted_at is not None:
        return "accepted"
    if row.revoked_at is not None:
        return "revoked"
    if user.is_active or user.hashed_password is not None or external_identity:
        return "closed"
    if not invitation_matches_user(row, user):
        return "needs_resend"
    if row.expires_at <= now:
        return "expired"
    return "pending"


def invitation_details(db: Session, users: list[User]) -> dict[int, InvitationDetails]:
    if not users:
        return {}
    users_by_id = {user.id: user for user in users}
    rows = db.execute(select(
        UiUserInvitation,
        has_external_identity(UiUserInvitation.user_id),
        has_active_identity(UiUserInvitation.user_id, UiUserInvitation.identity_source),
    ).where(UiUserInvitation.user_id.in_(users_by_id)))
    now = utcnow()
    details = {}
    for row, external_identity, active_identity in rows:
        # Local links close on any external identity; welcome rows track the
        # identity they were issued for and must not outlive it.
        identity = external_identity if row.identity_source == "local" else active_identity
        state = invitation_state(row, users_by_id[row.user_id], identity, now)
        delivery = invitation_delivery(row, now)
        can_revoke = state in {"pending", "expired", "needs_resend"}
        details[row.user_id] = InvitationDetails(
            identity_source=row.identity_source,
            state=state,
            delivery=delivery,
            issued_at=row.issued_at,
            expires_at=row.expires_at,
            accepted_at=row.accepted_at,
            revoked_at=row.revoked_at,
            can_resend=can_revoke and delivery != "sending",
            can_revoke=can_revoke,
        )
    return details

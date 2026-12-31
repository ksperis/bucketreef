# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from sqlalchemy import Column, ForeignKey, Integer, String, UniqueConstraint

from app.db.base import Base
from app.db.utc_datetime import UTCDateTime


class UiUserPasswordReset(Base):
    """One current password-reset link per UI account.

    The row snapshots the identity at issuance so any later change of address,
    role, organization or credential version invalidates the pending link.
    Only the token digest is stored; the full link exists in the e-mail.
    """

    __tablename__ = "ui_user_password_resets"
    __table_args__ = (UniqueConstraint("token_digest", name="uq_ui_user_password_resets_token_digest"),)

    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    email = Column(String, nullable=False)
    role = Column(String, nullable=False)
    # Snapshot at issuance, retained even if the user later leaves this organization.
    organization_id = Column(Integer, nullable=True)
    auth_version = Column(Integer, nullable=False)
    language = Column(String(2), nullable=False)
    token_digest = Column(String(64), nullable=True)
    attempt_id = Column(String(36), nullable=False)
    issued_at = Column(UTCDateTime(), nullable=False)
    expires_at = Column(UTCDateTime(), nullable=False)
    send_deadline = Column(UTCDateTime(), nullable=False)
    delivery = Column(String(12), nullable=False)
    consumed_at = Column(UTCDateTime(), nullable=True)
    revoked_at = Column(UTCDateTime(), nullable=True)

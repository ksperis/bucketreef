# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Track invitations for local UI accounts."""

import sqlalchemy as sa
from alembic import op

from app.db.utc_datetime import UTCDateTime

revision = "0304_ui_user_invitations"
down_revision = "0303_allocation_operation_origin"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ui_user_invitations",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("organization_id", sa.Integer()),
        sa.Column("auth_version", sa.Integer(), nullable=False),
        sa.Column("language", sa.String(2), nullable=False),
        sa.Column("token_digest", sa.String(64)),
        sa.Column("attempt_id", sa.String(36), nullable=False),
        sa.Column("issued_at", UTCDateTime(), nullable=False),
        sa.Column("expires_at", UTCDateTime(), nullable=False),
        sa.Column("send_deadline", UTCDateTime(), nullable=False),
        sa.Column("delivery", sa.String(12), nullable=False),
        sa.Column("accepted_at", UTCDateTime()),
        sa.Column("revoked_at", UTCDateTime()),
        sa.UniqueConstraint("token_digest", name="uq_ui_user_invitations_token_digest"),
    )


def downgrade() -> None:
    op.drop_table("ui_user_invitations")

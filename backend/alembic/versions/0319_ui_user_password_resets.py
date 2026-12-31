# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Separate invitation identity sources and track password-reset links.

``ui_user_invitations`` gains ``identity_source`` so a first-access row can
record a local invitation (single-use activation link) or a welcome message
for a federated account (delivery tracking only, no token). The new
``ui_user_password_resets`` table stores one current reset link per account
with the same digest-only, snapshot-based design.
"""

import sqlalchemy as sa
from alembic import op

from app.db.utc_datetime import UTCDateTime

revision = "0319_ui_user_password_resets"
down_revision = "0318_healthcheck_segment_latency_total"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ui_user_invitations",
        sa.Column("identity_source", sa.String(8), nullable=False, server_default="local"),
    )
    op.create_table(
        "ui_user_password_resets",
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
        sa.Column("consumed_at", UTCDateTime()),
        sa.Column("revoked_at", UTCDateTime()),
        sa.UniqueConstraint("token_digest", name="uq_ui_user_password_resets_token_digest"),
    )


def downgrade() -> None:
    op.drop_table("ui_user_password_resets")
    op.drop_column("ui_user_invitations", "identity_source")

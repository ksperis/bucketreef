# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Add an optimistic-concurrency revision to the persisted application settings."""

import sqlalchemy as sa
from alembic import op

revision = "0305_app_settings_revision"
down_revision = "0304_ui_user_invitations"
branch_labels = None
depends_on = None

_TABLE = "app_settings"


def upgrade() -> None:
    op.add_column(
        _TABLE,
        sa.Column("revision", sa.BigInteger(), nullable=False, server_default=sa.text("1")),
    )


def downgrade() -> None:
    with op.batch_alter_table(_TABLE) as batch:
        batch.drop_column("revision")

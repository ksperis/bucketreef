# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Track Portal IAM Storage Space bucket-policy projection state."""

from alembic import op
import sqlalchemy as sa

revision = "0283_portal_iam_bucket_policy_sync"
down_revision = "0282_personal_key_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "account_iam_users",
        sa.Column(
            "storage_space_bucket_policies_synced",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
    )


def downgrade() -> None:
    op.drop_column("account_iam_users", "storage_space_bucket_policies_synced")

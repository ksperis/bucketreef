# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Track key-only retirement independently of principal cleanup."""

from alembic import op
import sqlalchemy as sa

revision = "0282_personal_key_state"
down_revision = "0281_remove_account_iam_user_status"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("managed_private_accesses", sa.Column("key_state", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("managed_private_accesses", "key_state")

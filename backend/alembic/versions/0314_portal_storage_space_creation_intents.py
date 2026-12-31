# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Add the durable Storage Space creation recovery journal.

An interrupted Portal Storage Space creation used to leave no local trace
between the successful S3 bucket creation and the metadata commit, and a
failed compensation was reduced to a log line. The new table journals the
secret-free creation intent before the first remote effect, confirms each
step afterwards, and keeps the cleanup error when the compensation fails,
so the next creation attempt for the account can recover the partial state
instead of publishing an incomplete space or deleting a bucket whose origin
stays uncertain.

Revision ID: 0314_portal_storage_space_creation_intents
Revises: 0313_private_connection_tag_owner
Create Date: 2026-12-31
"""

from alembic import op
import sqlalchemy as sa

from app.db.utc_datetime import UTCDateTime


revision = "0314_portal_storage_space_creation_intents"
down_revision = "0313_private_connection_tag_owner"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "portal_storage_space_creation_intents",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("created_by_user_id", sa.Integer(), nullable=False),
        sa.Column("bucket_name", sa.String(), nullable=False),
        sa.Column("request", sa.JSON(), nullable=False),
        sa.Column("steps", sa.JSON(), nullable=False),
        sa.Column("cleanup_error", sa.Text(), nullable=True),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["s3_accounts.id"],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "account_id",
            "bucket_name",
            name="uq_portal_storage_space_creation_intent_account_bucket",
        ),
    )


def downgrade() -> None:
    op.drop_table("portal_storage_space_creation_intents")

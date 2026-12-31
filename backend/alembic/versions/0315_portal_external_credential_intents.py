# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Add the durable external Portal credential creation recovery journal.

External Portal access key creation used to keep its recovery state in the
request only: an interruption between the remote IAM effects (identity,
inline policy, access key) and the credential publication left an
untraceable IAM identity, and a failed compensation was reduced to a log
line. The new table journals the secret-free intent before the first remote
effect, confirms each step afterwards, and keeps the cleanup error when the
compensation fails, so the next external credential creation for the account
can reconcile the partial state instead of issuing a duplicate credential
whose one-time secret was lost.

Revision ID: 0315_portal_external_credential_intents
Revises: 0314_portal_storage_space_creation_intents
Create Date: 2026-12-31
"""

from alembic import op
import sqlalchemy as sa

from app.db.utc_datetime import UTCDateTime


revision = "0315_portal_external_credential_intents"
down_revision = "0314_portal_storage_space_creation_intents"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "portal_external_access_credential_intents",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("storage_space_metadata_id", sa.Integer(), nullable=False),
        sa.Column("created_by_user_id", sa.Integer(), nullable=False),
        sa.Column("external_email", sa.String(), nullable=False),
        sa.Column("permission", sa.String(), nullable=False),
        sa.Column("iam_username", sa.String(), nullable=False),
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
    )
    op.create_index(
        "ix_portal_external_access_credential_intents_account",
        "portal_external_access_credential_intents",
        ["account_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_portal_external_access_credential_intents_account",
        table_name="portal_external_access_credential_intents",
    )
    op.drop_table("portal_external_access_credential_intents")
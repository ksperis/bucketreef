# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Anchor Portal public links in the persisted Storage Space identity.

Public links used to identify their target only through the account id and the
bucket name, so a link whose metadata had vanished stayed indistinguishable
from an active one and a re-imported bucket could silently re-authorise a
historical link. The new nullable column records the persisted Storage Space
metadata each link was published against. Rows whose account and bucket still
match a metadata row are anchored now; unverifiable historical rows keep NULL
and stay permanently inactive. ``ondelete="SET NULL"`` keeps the revoked
receipt after the space is deleted.

Revision ID: 0317_portal_public_links_storage_space_anchor
Revises: 0316_storage_allocation_operation_lease
Create Date: 2026-12-31
"""

from alembic import op
import sqlalchemy as sa


revision = "0317_portal_public_links_storage_space_anchor"
down_revision = "0316_storage_allocation_operation_lease"
branch_labels = None
depends_on = None


# PostgreSQL caps identifiers at 63 bytes, so the full
# fk_<table>_<column>_<referred_table> convention name (78 chars) does not fit;
# the shortened name still names the owning column unambiguously.
_FK_NAME = "fk_portal_public_links_storage_space_metadata_id"
_INDEX_NAME = "ix_portal_public_links_storage_space"


def upgrade() -> None:
    with op.batch_alter_table("portal_public_links") as batch_op:
        batch_op.add_column(
            sa.Column("storage_space_metadata_id", sa.Integer(), nullable=True)
        )
        batch_op.create_foreign_key(
            _FK_NAME,
            "portal_storage_space_metadata",
            ["storage_space_metadata_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index(_INDEX_NAME, ["storage_space_metadata_id"])
    # The metadata account/bucket pair is unique, so the correlated lookup
    # anchors at most one metadata row per link; unmatched rows stay NULL.
    op.execute(
        """
        UPDATE portal_public_links
        SET storage_space_metadata_id = (
            SELECT portal_storage_space_metadata.id
            FROM portal_storage_space_metadata
            WHERE portal_storage_space_metadata.account_id = portal_public_links.account_id
              AND portal_storage_space_metadata.bucket_name = portal_public_links.bucket_name
        )
        WHERE storage_space_metadata_id IS NULL
        """
    )


def downgrade() -> None:
    op.drop_index(_INDEX_NAME, table_name="portal_public_links")
    with op.batch_alter_table("portal_public_links") as batch_op:
        batch_op.drop_constraint(_FK_NAME, type_="foreignkey")
        batch_op.drop_column("storage_space_metadata_id")
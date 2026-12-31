# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Record the processing lease of a claimed storage allocation operation.

`claim_allocation_operation` used to leave only the `updated_at` column as a
liveness signal, frozen for the whole remote interaction, so the reconciler
interrupted a crashed worker and a merely slow one alike after the same
staleness window. The new nullable columns record which worker holds
processing possession and until when; the reconciler interrupts only an
operation whose lease expired, and the reservation stays retained until
native verification either way. Existing rows keep a NULL lease and fall
back to the previous staleness window.

Revision ID: 0316_storage_allocation_operation_lease
Revises: 0315_portal_external_credential_intents
Create Date: 2026-12-31
"""

from alembic import op
import sqlalchemy as sa

from app.db.utc_datetime import UTCDateTime


revision = "0316_storage_allocation_operation_lease"
down_revision = "0315_portal_external_credential_intents"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "storage_allocation_operations",
        sa.Column("lease_owner", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "storage_allocation_operations",
        sa.Column("lease_until", UTCDateTime(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("storage_allocation_operations", "lease_until")
    op.drop_column("storage_allocation_operations", "lease_owner")
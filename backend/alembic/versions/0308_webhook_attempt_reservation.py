# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Reserve the current attempt of a webhook delivery before sending it."""

from alembic import op
import sqlalchemy as sa

from app.db.utc_datetime import UTCDateTime

revision = "0308_webhook_attempt_reservation"
down_revision = "0307_allocation_endpoint_link"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Nullable reservation columns: every existing delivery stays claimable,
    # the next dispatch simply writes a fresh reservation.
    op.add_column("webhook_deliveries", sa.Column("in_flight_token", sa.String(), nullable=True))
    op.add_column("webhook_deliveries", sa.Column("in_flight_until", UTCDateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("webhook_deliveries", "in_flight_until")
    op.drop_column("webhook_deliveries", "in_flight_token")
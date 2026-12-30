# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Separate delegated operation ownership from payload fingerprints."""

import sqlalchemy as sa
from alembic import op

revision = "0303_allocation_operation_origin"
down_revision = "0302_derive_allocation_reservations"
branch_labels = None
depends_on = None

_TABLE = "storage_allocation_operations"
_PREFIX = "org:"
_OPERATIONS = sa.table(
    _TABLE,
    sa.column("delegated", sa.Boolean()),
    sa.column("request_fingerprint", sa.String(64)),
)


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("delegated", sa.Boolean(), nullable=False, server_default=sa.false()))
    fingerprint = _OPERATIONS.c.request_fingerprint
    op.execute(
        _OPERATIONS.update().where(fingerprint.startswith(_PREFIX)).values(
            delegated=True,
            request_fingerprint=sa.func.nullif(sa.func.substr(fingerprint, len(_PREFIX) + 1), ""),
        )
    )


def downgrade() -> None:
    op.execute(
        _OPERATIONS.update().where(_OPERATIONS.c.delegated.is_(True)).values(
            request_fingerprint=sa.literal(_PREFIX) + sa.func.coalesce(_OPERATIONS.c.request_fingerprint, ""),
        )
    )
    with op.batch_alter_table(_TABLE) as batch:
        batch.drop_column("delegated")

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Derive allocation reservations from the ledger state and quota delta."""

import sqlalchemy as sa
from alembic import op

revision = "0302_derive_allocation_reservations"
down_revision = "0301_feature_overrides_json"
branch_labels = None
depends_on = None

_TABLE = "storage_allocation_operations"
_CHECK = "ck_storage_allocation_op_reserved_bytes"
_OPERATIONS = sa.table(
    _TABLE,
    sa.column("id", sa.String()),
    sa.column("state", sa.String()),
    sa.column("target_bytes", sa.BigInteger()),
    sa.column("expected_bytes", sa.BigInteger()),
    sa.column("reserved_bytes", sa.BigInteger()),
)
_DELTA = sa.func.coalesce(_OPERATIONS.c.target_bytes, 0) - sa.func.coalesce(_OPERATIONS.c.expected_bytes, 0)
_RESERVATION = sa.case(
    (sa.and_(_OPERATIONS.c.state.in_(("reserved", "applying", "uncertain")), _DELTA > 0), _DELTA),
    else_=0,
)


def upgrade() -> None:
    mismatch = op.get_bind().scalar(
        sa.select(_OPERATIONS.c.id).where(_OPERATIONS.c.reserved_bytes != _RESERVATION).limit(1),
    )
    if mismatch is not None:
        raise RuntimeError(f"Allocation operation {mismatch} has an inconsistent reservation; reconcile it before upgrading.")
    with op.batch_alter_table(_TABLE) as batch:
        batch.drop_constraint(_CHECK, type_="check")
        batch.drop_column("reserved_bytes")


def downgrade() -> None:
    op.add_column(_TABLE, sa.Column("reserved_bytes", sa.BigInteger(), nullable=False, server_default="0"))
    op.execute(_OPERATIONS.update().values(reserved_bytes=_RESERVATION))
    with op.batch_alter_table(_TABLE) as batch:
        batch.alter_column("reserved_bytes", existing_type=sa.BigInteger(), existing_nullable=False, server_default=None)
        batch.create_check_constraint(_CHECK, "reserved_bytes >= 0")

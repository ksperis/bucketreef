# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Persist confirmed allocation quotas and durable RGW operation reservations."""

import sqlalchemy as sa
from alembic import op

from app.db.utc_datetime import UTCDateTime

revision = "0294_storage_allocation_operations"
down_revision = "0293_organization_foundation"
branch_labels = None
depends_on = None

_RESOURCES = ("s3_accounts", "s3_users")
_QUOTA_CHECK = (
    "(storage_allocation_id IS NULL AND allocated_quota_bytes IS NULL) OR "
    "(storage_allocation_id IS NOT NULL AND allocated_quota_bytes IS NOT NULL AND allocated_quota_bytes > 0)"
)
_OPERATIONS = "storage_allocation_operations"


def upgrade() -> None:
    op.add_column(
        "storage_allocations",
        sa.Column("reconciliation_required", sa.Boolean(), nullable=False, server_default="0"),
    )
    for table in _RESOURCES:
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("allocated_quota_bytes", sa.BigInteger(), nullable=True))
            batch.create_check_constraint(f"ck_{table}_allocation_quota", _QUOTA_CHECK)
    op.create_table(
        _OPERATIONS,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("allocation_id", sa.Integer(), sa.ForeignKey("storage_allocations.id", ondelete="RESTRICT"),
                  nullable=False),
        sa.Column("requested_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("resource_kind", sa.String(12), nullable=False),
        sa.Column("resource_id", sa.Integer(), nullable=True),
        sa.Column("rgw_identifier", sa.String(), nullable=False),
        sa.Column("rgw_tenant", sa.String(), nullable=False),
        sa.Column("action", sa.String(12), nullable=False),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("request_fingerprint", sa.String(64), nullable=True),
        sa.Column("expected_bytes", sa.BigInteger(), nullable=True),
        sa.Column("target_bytes", sa.BigInteger(), nullable=True),
        sa.Column("reserved_bytes", sa.BigInteger(), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
        sa.CheckConstraint("resource_kind IN ('account', 's3_user')", name="ck_storage_allocation_op_kind"),
        sa.CheckConstraint("action IN ('attach', 'provision', 'quota', 'delete')", name="ck_storage_allocation_op_action"),
        sa.CheckConstraint(
            "state IN ('reserved', 'applying', 'uncertain', 'confirmed', 'failed')",
            name="ck_storage_allocation_op_state",
        ),
        sa.CheckConstraint("reserved_bytes >= 0", name="ck_storage_allocation_op_reserved_bytes"),
    )
    op.create_index("ix_storage_allocation_op_allocation_state", _OPERATIONS, ["allocation_id", "state"])
    op.create_index("ix_storage_allocation_operations_requested_by_user_id", _OPERATIONS, ["requested_by_user_id"])


def downgrade() -> None:
    bind = op.get_bind()
    operations = sa.table(_OPERATIONS, sa.column("id", sa.String()))
    if bind.execute(sa.select(operations.c.id).limit(1)).first() is not None:
        raise RuntimeError("Cannot downgrade while allocation operations exist.")
    for name in _RESOURCES:
        table = sa.table(name, sa.column("storage_allocation_id", sa.Integer()))
        if bind.execute(sa.select(table.c.storage_allocation_id).where(
            table.c.storage_allocation_id.is_not(None),
        ).limit(1)).first() is not None:
            raise RuntimeError("Cannot downgrade while storage resources are allocated.")
    op.drop_table(_OPERATIONS)
    for table in _RESOURCES:
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(f"ck_{table}_allocation_quota", type_="check")
            batch.drop_column("allocated_quota_bytes")
    op.drop_column("storage_allocations", "reconciliation_required")

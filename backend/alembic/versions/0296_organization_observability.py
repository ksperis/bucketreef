# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Scope organization audit events and notifications at write time."""
import sqlalchemy as sa
from alembic import op

revision = "0296_organization_observability"
down_revision = "0295_scoped_ui_group_names"
branch_labels = None
depends_on = None


_TABLES = {
    "audit_logs": ("ix_audit_logs_organization_id_id", ("organization_id", "id")),
    "user_notifications": ("ix_user_notifications_organization_id", ("organization_id",)),
}


def upgrade() -> None:
    for table, (index, columns) in _TABLES.items():
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("organization_id", sa.Integer(), nullable=True))
            batch.create_foreign_key(
                f"fk_{table}_organization_id", "organizations", ["organization_id"], ["id"], ondelete="SET NULL",
            )
            batch.create_index(index, list(columns))


def downgrade() -> None:
    for table, (index, _columns) in reversed(_TABLES.items()):
        with op.batch_alter_table(table) as batch:
            batch.drop_index(index)
            batch.drop_constraint(f"fk_{table}_organization_id", type_="foreignkey")
            batch.drop_column("organization_id")

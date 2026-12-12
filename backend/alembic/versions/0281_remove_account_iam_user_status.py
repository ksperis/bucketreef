# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

"""Remove the orphaned AccountIAMUser status column."""

from alembic import op
import sqlalchemy as sa


revision = "0281_remove_account_iam_user_status"
down_revision = "0280_portal_quota_request_bytes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {
        column["name"]
        for column in sa.inspect(bind).get_columns("account_iam_users")
    }
    if "status" not in columns:
        return

    status_constraints = [
        constraint["name"]
        for constraint in sa.inspect(bind).get_check_constraints("account_iam_users")
        if constraint.get("name")
        and "status" in str(constraint.get("sqltext") or "").lower()
    ]
    with op.batch_alter_table("account_iam_users", schema=None) as batch_op:
        for constraint_name in status_constraints:
            batch_op.drop_constraint(constraint_name, type_="check")
        batch_op.drop_column("status")


def downgrade() -> None:
    raise RuntimeError(
        "Restore a pre-migration backup. The removed legacy status values cannot be reconstructed."
    )

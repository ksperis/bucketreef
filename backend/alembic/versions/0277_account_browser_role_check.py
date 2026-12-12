# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Require a Manager role for embedded Manager Browser grants."""

from alembic import op
import sqlalchemy as sa

revision = "0277_account_browser_role_check"
down_revision = "0276_standalone_browser_access"
branch_labels = None
depends_on = None

ACCOUNT_LINKS = ("user_s3_accounts", "ui_group_s3_accounts")
OLD_CHECK = "allow_manager_browser_data_access IS FALSE OR manager_role = 'account_administrator'"
NEW_CHECK = (
    "allow_manager_browser_data_access IS FALSE "
    "OR (manager_role IS NOT NULL AND manager_role = 'account_administrator')"
)


def upgrade():
    bind = op.get_bind()
    for name in ACCOUNT_LINKS:
        links = sa.table(
            name,
            sa.column("manager_role", sa.String),
            sa.column("allow_manager_browser_data_access", sa.Boolean),
        )
        bind.execute(
            links.update().where(
                links.c.manager_role.is_(None),
                links.c.allow_manager_browser_data_access.is_(True),
            ).values(allow_manager_browser_data_access=False)
        )
        with op.batch_alter_table(name) as batch:
            batch.drop_constraint(f"ck_{name}_manager_browser_role", type_="check")
            batch.create_check_constraint(f"ck_{name}_manager_browser_role", NEW_CHECK)


def downgrade():
    for name in ACCOUNT_LINKS:
        with op.batch_alter_table(name) as batch:
            batch.drop_constraint(f"ck_{name}_manager_browser_role", type_="check")
            batch.create_check_constraint(f"ck_{name}_manager_browser_role", OLD_CHECK)

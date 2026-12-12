# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Normalize direct UI grants and constrain them to eligible user roles."""

from alembic import op
import sqlalchemy as sa

revision = "0278_user_access_role_checks"
down_revision = "0277_account_browser_role_check"
branch_labels = None
depends_on = None

MANAGER_COLUMNS = (
    "can_access_storage_ops",
    "can_create_manual_private_connections",
    "can_provision_managed_private_connections",
    "allow_multisite_endpoint_switching",
    "can_access_manager_bucket_compare",
    "can_access_manager_bucket_integrity_check",
    "can_access_manager_bucket_migration",
    "can_access_manager_feature_rules",
    "can_access_manager_bucket_purge",
)
CEPH_ADMIN_CHECK = "role IN ('ui_superadmin', 'ui_admin') OR can_access_ceph_admin IS FALSE"
MANAGER_CHECK = "role != 'ui_none' OR (" + " AND ".join(
    f"{column} IS FALSE" for column in MANAGER_COLUMNS
) + ")"


def upgrade() -> None:
    users = sa.table(
        "users",
        sa.column("role", sa.String()),
        sa.column("can_access_ceph_admin", sa.Boolean()),
        *(sa.column(column, sa.Boolean()) for column in MANAGER_COLUMNS),
    )
    op.execute(users.update().where(
        users.c.role.notin_(("ui_superadmin", "ui_admin")),
        users.c.can_access_ceph_admin.is_(True),
    ).values(can_access_ceph_admin=False))
    op.execute(users.update().where(
        users.c.role == "ui_none",
        sa.or_(*(users.c[column].is_(True) for column in MANAGER_COLUMNS)),
    ).values(**dict.fromkeys(MANAGER_COLUMNS, False)))
    with op.batch_alter_table("users") as batch:
        batch.create_check_constraint("ck_users_ceph_admin_role", CEPH_ADMIN_CHECK)
        batch.create_check_constraint("ck_users_manager_access_role", MANAGER_CHECK)


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.drop_constraint("ck_users_manager_access_role", type_="check")
        batch.drop_constraint("ck_users_ceph_admin_role", type_="check")

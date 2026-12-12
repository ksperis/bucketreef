# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Enforce the existing Keystone catalog context contract in the database."""

from alembic import op
import sqlalchemy as sa

revision = "0279_openstack_catalog_checks"
down_revision = "0278_user_access_role_checks"
branch_labels = None
depends_on = None

CATALOG_CHECK = (
    "target_id != '' AND region_id != '' AND endpoint_url != '' "
    "AND endpoint_interface IN ('public', 'internal')"
)


def upgrade() -> None:
    contexts = sa.table("openstack_project_contexts", sa.column("id", sa.String()))
    credentials = sa.table("openstack_project_credentials", sa.column("context_id", sa.String()))
    invalid_catalog = sa.text(f"NOT ({CATALOG_CHECK})")
    invalid_contexts = sa.select(contexts.c.id).where(invalid_catalog)
    op.execute(credentials.delete().where(credentials.c.context_id.in_(invalid_contexts)))
    op.execute(contexts.delete().where(invalid_catalog))
    with op.batch_alter_table("openstack_project_contexts") as batch:
        batch.create_check_constraint("ck_openstack_project_catalog_target", CATALOG_CHECK)


def downgrade() -> None:
    with op.batch_alter_table("openstack_project_contexts") as batch:
        batch.drop_constraint("ck_openstack_project_catalog_target", type_="check")

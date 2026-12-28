# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Scope UI group names without changing uniqueness for legacy groups."""

import sqlalchemy as sa
from alembic import op

revision = "0295_scoped_ui_group_names"
down_revision = "0294_storage_allocation_operations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("ui_groups") as batch:
        batch.drop_constraint("uq_ui_groups_name", type_="unique")
    global_group = sa.text("organization_id IS NULL")
    scoped_group = sa.text("organization_id IS NOT NULL")
    op.create_index(
        "uq_ui_groups_global_name", "ui_groups", ["name"], unique=True,
        sqlite_where=global_group, postgresql_where=global_group,
    )
    op.create_index(
        "uq_ui_groups_org_name", "ui_groups", ["organization_id", "name"], unique=True,
        sqlite_where=scoped_group, postgresql_where=scoped_group,
    )


def downgrade() -> None:
    duplicates = op.get_bind().execute(sa.text(
        "SELECT name FROM ui_groups GROUP BY name HAVING count(*) > 1 LIMIT 1"
    )).first()
    if duplicates is not None:
        raise RuntimeError("Cannot downgrade while UI group names are duplicated across organizations.")
    op.drop_index("uq_ui_groups_org_name", table_name="ui_groups")
    op.drop_index("uq_ui_groups_global_name", table_name="ui_groups")
    with op.batch_alter_table("ui_groups") as batch:
        batch.create_unique_constraint("uq_ui_groups_name", ["name"])

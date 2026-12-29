# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Materialize the storage scope admitted by each storage allocation.

Standalone-zone allocations keep the historical zone scope. Realm allocations
declare their scope with the RGW realm identity, so one organization can hold
a single allocation per realm even when several zones of that realm are
registered.
"""

import sqlalchemy as sa
from alembic import op

revision = "0297_allocation_scopes"
down_revision = "0296_organization_observability"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("storage_allocations") as batch:
        batch.add_column(sa.Column("scope_kind", sa.String(12), nullable=True))
        batch.add_column(sa.Column("scope_key", sa.String(), nullable=True))
    op.get_bind().execute(sa.text(
        "UPDATE storage_allocations "
        "SET scope_kind = CASE "
        "  WHEN trim(storage_endpoints.realm_id) <> '' THEN 'realm' ELSE 'zone' END, "
        "scope_key = CASE "
        "  WHEN trim(storage_endpoints.realm_id) <> '' THEN trim(storage_endpoints.realm_id) "
        "  ELSE trim(storage_endpoints.zone_id) END "
        "FROM storage_endpoints "
        "WHERE storage_allocations.storage_endpoint_id = storage_endpoints.id"
    ))
    with op.batch_alter_table("storage_allocations") as batch:
        batch.alter_column("scope_kind", existing_type=sa.String(12), nullable=False)
        batch.alter_column("scope_key", existing_type=sa.String(), nullable=False)
        batch.create_unique_constraint(
            "uq_storage_allocations_org_scope", ["organization_id", "scope_kind", "scope_key"],
        )
        batch.create_check_constraint(
            "ck_storage_allocations_scope_kind", "scope_kind IN ('zone', 'realm')",
        )


def downgrade() -> None:
    with op.batch_alter_table("storage_allocations") as batch:
        batch.drop_constraint("ck_storage_allocations_scope_kind", type_="check")
        batch.drop_constraint("uq_storage_allocations_org_scope", type_="unique")
        batch.drop_column("scope_key")
        batch.drop_column("scope_kind")
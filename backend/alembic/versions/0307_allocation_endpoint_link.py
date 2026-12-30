# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Bind allocated native resources to their allocation endpoint in the database."""

from alembic import op
import sqlalchemy as sa

revision = "0307_allocation_endpoint_link"
down_revision = "0306_canonical_user_emails"
branch_labels = None
depends_on = None

_DIVERGENCE_QUERY = (
    "SELECT r.id, r.storage_endpoint_id, r.storage_allocation_id, a.storage_endpoint_id "
    "FROM {table} r "
    "JOIN storage_allocations a ON a.id = r.storage_allocation_id "
    "WHERE r.storage_endpoint_id <> a.storage_endpoint_id "
    "ORDER BY r.id"
)

_RESOURCE_TABLES = (
    ("account", "s3_accounts"),
    ("s3_user", "s3_users"),
)


def _divergent_resources(bind) -> list[tuple[str, int, int, int, int]]:
    """Inventory allocated resources whose endpoint diverges from their allocation."""
    divergent: list[tuple[str, int, int, int, int]] = []
    for kind, table in _RESOURCE_TABLES:
        for resource_id, endpoint_id, allocation_id, allocation_endpoint in bind.execute(
            sa.text(_DIVERGENCE_QUERY.format(table=table))
        ):
            divergent.append((kind, resource_id, endpoint_id, allocation_id, allocation_endpoint))
    return divergent


def upgrade() -> None:
    bind = op.get_bind()
    # Inventory the divergence before adding the constraint: a stored mismatch
    # must be reconciled through the allocation workflow (or detached), never
    # re-pointed by the migration itself.
    divergent = _divergent_resources(bind)
    if divergent:
        details = "; ".join(
            f"{kind} id {resource_id} on endpoint {endpoint_id} but allocation {allocation_id} "
            f"lives on endpoint {allocation_endpoint}"
            for kind, resource_id, endpoint_id, allocation_id, allocation_endpoint in divergent
        )
        raise RuntimeError(
            "Allocated RGW resources diverge from their allocation endpoint; re-point them "
            f"through the allocation workflow or detach them before upgrading: {details}"
        )
    with op.batch_alter_table("storage_allocations") as batch_op:
        # The composite key reference needs a unique constraint on the pair;
        # the allocation identifier stays the primary key.
        batch_op.create_unique_constraint("uq_storage_allocations_endpoint_id", ["storage_endpoint_id", "id"])
    for table, constraint in (
        ("s3_accounts", "fk_s3_accounts_endpoint_allocation"),
        ("s3_users", "fk_s3_users_endpoint_allocation"),
    ):
        with op.batch_alter_table(table) as batch_op:
            batch_op.create_foreign_key(
                constraint,
                "storage_allocations",
                ["storage_endpoint_id", "storage_allocation_id"],
                ["storage_endpoint_id", "id"],
                ondelete="RESTRICT",
            )


def downgrade() -> None:
    for table, constraint in (
        ("s3_accounts", "fk_s3_accounts_endpoint_allocation"),
        ("s3_users", "fk_s3_users_endpoint_allocation"),
    ):
        with op.batch_alter_table(table) as batch_op:
            batch_op.drop_constraint(constraint, type_="foreignkey")
    with op.batch_alter_table("storage_allocations") as batch_op:
        batch_op.drop_constraint("uq_storage_allocations_endpoint_id", type_="unique")

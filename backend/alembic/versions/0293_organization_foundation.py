# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Add the dormant organization and storage allocation schema."""

import sqlalchemy as sa
from alembic import op

from app.db.utc_datetime import UTCDateTime

revision = "0293_organization_foundation"
down_revision = "0292_access_key_expiration_state"
branch_labels = None
depends_on = None

_REFERENCES = (
    ("users", "organization_id", "organizations"),
    ("ui_groups", "organization_id", "organizations"),
    ("s3_accounts", "storage_allocation_id", "storage_allocations"),
    ("s3_users", "storage_allocation_id", "storage_allocations"),
)
_ADMIN_GRANTS = (
    ("user_organization_admin_grants", "user_id", "users"),
    ("ui_group_organization_admin_grants", "group_id", "ui_groups"),
)
_SETTINGS = sa.table("app_settings", sa.column("key", sa.String()), sa.column("payload", sa.JSON()))
_FEATURE = "organizations_enabled"


def _update_feature_default(*, upgrading: bool) -> None:
    bind = op.get_bind()
    row = bind.execute(sa.select(_SETTINGS.c.payload).where(_SETTINGS.c.key == "default")).first()
    if row is None:
        return
    payload = row.payload
    if not isinstance(payload, dict) or not isinstance(payload.get("general"), dict):
        raise ValueError("app_settings[default].payload.general must contain a JSON object")
    general = dict(payload["general"])
    if upgrading:
        general[_FEATURE] = False
    else:
        general.pop(_FEATURE, None)
    bind.execute(
        _SETTINGS.update().where(_SETTINGS.c.key == "default").values(payload={**payload, "general": general})
    )


def upgrade() -> None:
    op.create_table(
        "organizations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.String(2000), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
        sa.UniqueConstraint("name", name="uq_organizations_name"),
        sa.CheckConstraint("length(trim(name)) > 0", name="ck_organizations_name_not_blank"),
    )
    op.create_table(
        "storage_allocations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column(
            "storage_endpoint_id", sa.Integer(),
            sa.ForeignKey("storage_endpoints.id", ondelete="RESTRICT"), nullable=False,
        ),
        sa.Column("capacity_bytes", sa.BigInteger(), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
        sa.UniqueConstraint("organization_id", "storage_endpoint_id", name="uq_storage_allocations_org_endpoint"),
        sa.CheckConstraint("capacity_bytes > 0", name="ck_storage_allocations_positive_capacity"),
    )
    op.create_index("ix_storage_allocations_storage_endpoint_id", "storage_allocations", ["storage_endpoint_id"])
    for table, field, target in _ADMIN_GRANTS:
        op.create_table(
            table,
            sa.Column("organization_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="RESTRICT"),
                      primary_key=True),
            sa.Column(field, sa.Integer(), sa.ForeignKey(f"{target}.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("created_at", UTCDateTime(), nullable=False),
        )
        op.create_index(f"ix_{table}_{field}", table, [field])

    for table, field, target in _REFERENCES:
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column(field, sa.Integer(), nullable=True))
            batch.create_foreign_key(f"fk_{table}_{field}", target, [field], ["id"], ondelete="RESTRICT")
            batch.create_index(f"ix_{table}_{field}", [field])
    _update_feature_default(upgrading=True)


def downgrade() -> None:
    bind = op.get_bind()
    organizations = sa.table("organizations", sa.column("id", sa.Integer()))
    if bind.execute(sa.select(organizations.c.id).limit(1)).first() is not None:
        raise RuntimeError("Cannot downgrade while organizations are configured.")

    _update_feature_default(upgrading=False)
    for table, field, _target in reversed(_REFERENCES):
        with op.batch_alter_table(table) as batch:
            batch.drop_index(f"ix_{table}_{field}")
            batch.drop_constraint(f"fk_{table}_{field}", type_="foreignkey")
            batch.drop_column(field)
    for table, _field, _target in reversed(_ADMIN_GRANTS):
        op.drop_table(table)
    op.drop_table("storage_allocations")
    op.drop_table("organizations")

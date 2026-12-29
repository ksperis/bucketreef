# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Drop constant healthcheck dimension columns.

check_type and scope were canonicalized to single values ('availability',
'endpoint') by migrations 0252-0254 and rollup resolution was fixed to
300 seconds, so these columns only added storage and index weight.
Their dimensions CHECK constraints, the composite workload indexes and the
unique constraints referencing them are replaced by leaner equivalents.

Revision ID: 0298_drop_healthcheck_dimensions
Revises: 0297_allocation_scopes
Create Date: 2026-12-29
"""

from alembic import op
import sqlalchemy as sa


revision = "0298_drop_healthcheck_dimensions"
down_revision = "0297_allocation_scopes"
branch_labels = None
depends_on = None


_DIMENSION_CONSTRAINTS = {
    "endpoint_health_latest": "ck_endpoint_health_latest_dimensions",
    "endpoint_health_status_segments": "ck_endpoint_health_status_segments_dimensions",
    "endpoint_health_rollups": "ck_endpoint_health_rollups_dimensions",
}


def _assert_no_rollup_bucket_duplicates() -> None:
    duplicates = op.get_bind().execute(sa.text(
        "SELECT storage_endpoint_id, check_mode, bucket_start "
        "FROM endpoint_health_rollups "
        "GROUP BY storage_endpoint_id, check_mode, bucket_start "
        "HAVING count(*) > 1 LIMIT 1"
    )).first()
    if duplicates is not None:
        raise RuntimeError(
            "Cannot drop healthcheck rollup dimension columns while rollup "
            f"buckets are duplicated: {tuple(duplicates)}"
        )


def upgrade() -> None:
    _assert_no_rollup_bucket_duplicates()

    with op.batch_alter_table("endpoint_health_latest") as batch:
        batch.drop_constraint("ck_endpoint_health_latest_dimensions", type_="check")
        batch.drop_constraint("uq_endpoint_health_latest_scope", type_="unique")
        batch.drop_index("ix_endpoint_health_latest_endpoint_type_scope_checked")
        batch.drop_column("check_type")
        batch.drop_column("scope")
    with op.batch_alter_table("endpoint_health_latest") as batch:
        batch.create_unique_constraint(
            "uq_endpoint_health_latest_endpoint_mode",
            ["storage_endpoint_id", "check_mode"],
        )
        batch.create_index(
            "ix_endpoint_health_latest_endpoint_checked",
            ["storage_endpoint_id", "checked_at"],
            unique=False,
        )

    with op.batch_alter_table("endpoint_health_status_segments") as batch:
        batch.drop_constraint(
            "ck_endpoint_health_status_segments_dimensions", type_="check"
        )
        batch.drop_index("ix_endpoint_health_segments_endpoint_type_scope_started")
        batch.drop_index("ix_endpoint_health_segments_endpoint_type_scope_ended")
        batch.drop_column("check_type")
        batch.drop_column("scope")
    with op.batch_alter_table("endpoint_health_status_segments") as batch:
        batch.create_index(
            "ix_endpoint_health_segments_endpoint_started",
            ["storage_endpoint_id", "started_at"],
            unique=False,
        )
        batch.create_index(
            "ix_endpoint_health_segments_endpoint_ended",
            ["storage_endpoint_id", "ended_at"],
            unique=False,
        )

    with op.batch_alter_table("endpoint_health_rollups") as batch:
        batch.drop_constraint("ck_endpoint_health_rollups_dimensions", type_="check")
        batch.drop_constraint("uq_endpoint_health_rollup_bucket", type_="unique")
        batch.drop_index("ix_endpoint_health_rollups_endpoint_type_scope_res_bucket")
        batch.drop_column("check_type")
        batch.drop_column("scope")
        batch.drop_column("resolution_seconds")
    with op.batch_alter_table("endpoint_health_rollups") as batch:
        batch.create_unique_constraint(
            "uq_endpoint_health_rollup_bucket",
            ["storage_endpoint_id", "check_mode", "bucket_start"],
        )
        batch.create_index(
            "ix_endpoint_health_rollups_endpoint_bucket",
            ["storage_endpoint_id", "bucket_start"],
            unique=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("endpoint_health_rollups") as batch:
        batch.drop_constraint("uq_endpoint_health_rollup_bucket", type_="unique")
        batch.drop_index("ix_endpoint_health_rollups_endpoint_bucket")
        batch.add_column(
            sa.Column("check_type", sa.String(), nullable=False, server_default="availability")
        )
        batch.add_column(
            sa.Column("scope", sa.String(), nullable=False, server_default="endpoint")
        )
        batch.add_column(
            sa.Column("resolution_seconds", sa.Integer(), nullable=False, server_default="300")
        )
    with op.batch_alter_table("endpoint_health_rollups") as batch:
        batch.create_unique_constraint(
            "uq_endpoint_health_rollup_bucket",
            ["storage_endpoint_id", "check_mode", "check_type", "scope", "resolution_seconds", "bucket_start"],
        )
        batch.create_index(
            "ix_endpoint_health_rollups_endpoint_type_scope_res_bucket",
            ["storage_endpoint_id", "check_type", "scope", "resolution_seconds", "bucket_start"],
            unique=False,
        )
        batch.create_check_constraint(
            "ck_endpoint_health_rollups_dimensions",
            "check_type = 'availability' AND scope = 'endpoint'",
        )

    with op.batch_alter_table("endpoint_health_status_segments") as batch:
        batch.drop_index("ix_endpoint_health_segments_endpoint_started")
        batch.drop_index("ix_endpoint_health_segments_endpoint_ended")
        batch.add_column(
            sa.Column("check_type", sa.String(), nullable=False, server_default="availability")
        )
        batch.add_column(
            sa.Column("scope", sa.String(), nullable=False, server_default="endpoint")
        )
    with op.batch_alter_table("endpoint_health_status_segments") as batch:
        batch.create_index(
            "ix_endpoint_health_segments_endpoint_type_scope_started",
            ["storage_endpoint_id", "check_type", "scope", "started_at"],
            unique=False,
        )
        batch.create_index(
            "ix_endpoint_health_segments_endpoint_type_scope_ended",
            ["storage_endpoint_id", "check_type", "scope", "ended_at"],
            unique=False,
        )
        batch.create_check_constraint(
            "ck_endpoint_health_status_segments_dimensions",
            "check_type = 'availability' AND scope = 'endpoint'",
        )

    with op.batch_alter_table("endpoint_health_latest") as batch:
        batch.drop_constraint("uq_endpoint_health_latest_endpoint_mode", type_="unique")
        batch.drop_index("ix_endpoint_health_latest_endpoint_checked")
        batch.add_column(
            sa.Column("check_type", sa.String(), nullable=False, server_default="availability")
        )
        batch.add_column(
            sa.Column("scope", sa.String(), nullable=False, server_default="endpoint")
        )
    with op.batch_alter_table("endpoint_health_latest") as batch:
        batch.create_unique_constraint(
            "uq_endpoint_health_latest_scope",
            ["storage_endpoint_id", "check_mode", "check_type", "scope"],
        )
        batch.create_index(
            "ix_endpoint_health_latest_endpoint_type_scope_checked",
            ["storage_endpoint_id", "check_type", "scope", "checked_at"],
            unique=False,
        )
        batch.create_check_constraint(
            "ck_endpoint_health_latest_dimensions",
            "check_type = 'availability' AND scope = 'endpoint'",
        )
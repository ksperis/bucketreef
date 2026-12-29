# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Replace tri-state feature override columns with feature_overrides JSON.

``s3_accounts``, ``s3_users`` and ``s3_connections`` each carried their own
tri-state ``allow_*`` boolean columns (NULL = inherit the platform policy,
true/false = explicit override): 22 columns across three tables, one column
per feature per resource. The new ``feature_overrides`` JSON column stores
the same overrides keyed by feature name (absent key = inherit), so the
legacy columns can be dropped after a Python backfill that works on both
SQLite and PostgreSQL.

Revision ID: 0301_feature_overrides_json
Revises: 0300_unify_ui_assets
Create Date: 2026-12-29
"""

import json

from alembic import op
import sqlalchemy as sa


revision = "0301_feature_overrides_json"
down_revision = "0300_unify_ui_assets"
branch_labels = None
depends_on = None


# Legacy tri-state column -> feature_overrides JSON key, per table.
FEATURE_COLUMNS: dict[str, dict[str, str]] = {
    "s3_accounts": {
        "allow_bucket_quota_management": "bucket_quota_management",
        "allow_access_key_metadata": "access_key_metadata",
        "allow_access_key_expiration": "access_key_expiration",
        "allow_activity_history": "activity_history",
        "allow_rgw_usage_metrics": "rgw_usage_metrics",
        "allow_cost_estimation": "cost_estimation",
        "allow_bucket_usage_stats": "bucket_usage_stats",
        "allow_bucket_usage_stats_collection": "bucket_usage_stats_collection",
        "allow_multisite_endpoint_switching": "rgw_multisite_endpoint_switching",
        "allow_manager_browser_data_access_for_all_admins": "manager_browser_data_access",
    },
    "s3_users": {
        "allow_bucket_quota_management": "bucket_quota_management",
        "allow_access_key_management": "ceph_s3_user_keys",
        "allow_access_key_metadata": "access_key_metadata",
        "allow_access_key_expiration": "access_key_expiration",
        "allow_activity_history": "activity_history",
        "allow_rgw_usage_metrics": "rgw_usage_metrics",
        "allow_cost_estimation": "cost_estimation",
        "allow_bucket_usage_stats": "bucket_usage_stats",
        "allow_bucket_usage_stats_collection": "bucket_usage_stats_collection",
        "allow_multisite_endpoint_switching": "rgw_multisite_endpoint_switching",
        "allow_manager_browser_data_access_for_all_admins": "manager_browser_data_access",
    },
    "s3_connections": {
        "allow_activity_history": "activity_history",
    },
}


def _load_overrides(raw: object) -> dict:
    if isinstance(raw, dict):
        return raw
    if raw is None:
        return {}
    return json.loads(str(raw))


def upgrade() -> None:
    bind = op.get_bind()
    for table, columns in FEATURE_COLUMNS.items():
        op.add_column(
            table,
            sa.Column("feature_overrides", sa.JSON(), nullable=False, server_default="{}"),
        )
        column_list = ", ".join(columns)
        rows = bind.execute(
            sa.text(f"SELECT id, {column_list} FROM {table}")
        ).fetchall()
        for row in rows:
            # sqlite3 reads Boolean columns as ints; persist real JSON booleans
            # so the `is True`/`is False` identity checks of the feature policy
            # consumers match rows written later through the ORM.
            overrides = {
                key: bool(value)
                for (column, key), value in zip(columns.items(), row[1:])
                if value is not None
            }
            if overrides:
                bind.execute(
                    sa.text(
                        f"UPDATE {table} SET feature_overrides = :payload WHERE id = :id"
                    ),
                    {"payload": json.dumps(overrides), "id": row[0]},
                )
        with op.batch_alter_table(table) as batch:
            for column in columns:
                batch.drop_column(column)


def downgrade() -> None:
    bind = op.get_bind()
    for table, columns in FEATURE_COLUMNS.items():
        with op.batch_alter_table(table) as batch:
            for column in columns:
                batch.add_column(sa.Column(column, sa.Boolean(), nullable=True))
        rows = bind.execute(
            sa.text(f"SELECT id, feature_overrides FROM {table}")
        ).fetchall()
        for row in rows:
            overrides = _load_overrides(row[1])
            updates = {
                column: overrides[key]
                for column, key in columns.items()
                if key in overrides
            }
            if updates:
                set_clause = ", ".join(f"{column} = :{column}" for column in updates)
                bind.execute(
                    sa.text(f"UPDATE {table} SET {set_clause} WHERE id = :id"),
                    {**updates, "id": row[0]},
                )
        with op.batch_alter_table(table) as batch:
            batch.drop_column("feature_overrides")
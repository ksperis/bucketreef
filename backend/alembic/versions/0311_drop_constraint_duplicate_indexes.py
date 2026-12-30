# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Drop indexes that exactly duplicate a primary key or unique constraint.

Query audit (read-only metadata comparison plus EXPLAIN on SQLite):
- 51 single-column indexes duplicate their table's primary key
  (``ix_<table>_id`` on integer primary keys, plus
  ``ix_oidc_login_states_state``): on SQLite an integer primary key is the
  rowid and every other primary key already carries its own unique index,
  on PostgreSQL the primary key is a unique btree index, so no plan can
  prefer the duplicate.
- ``ix_cost_endpoint_overrides_storage_endpoint_id`` duplicates
  ``uq_cost_endpoint_overrides_endpoint`` and
  ``ix_managed_private_accesses_s3_connection_id`` duplicates
  ``uq_managed_private_access_connection``; the constraints keep their own
  unique indexes on both dialects and keep serving the override lookup,
  the managed-connection lookup and the FK cascade scans on those columns.
- Deliberately kept, they do not carry the same redundancy guarantee:
  the composite primary-key prefix indexes on the organization grant
  tables, partial indexes, and the single-column FK indexes retained for
  retention deletes and FK cascade coverage (see 0299).

Revision ID: 0311_drop_constraint_duplicate_indexes
Revises: 0310_ui_assets_owner_referential_integrity
Create Date: 2026-12-31
"""

from alembic import op


revision = "0311_drop_constraint_duplicate_indexes"
down_revision = "0310_ui_assets_owner_referential_integrity"
branch_labels = None
depends_on = None

# (table, index name, indexed column) — every entry duplicates a primary key.
_PRIMARY_KEY_DUPLICATES = (
    ("account_iam_users", "ix_account_iam_users_id", "id"),
    ("api_tokens", "ix_api_tokens_id", "id"),
    ("audit_logs", "ix_audit_logs_id", "id"),
    ("bucket_migration_events", "ix_bucket_migration_events_id", "id"),
    ("bucket_migration_items", "ix_bucket_migration_items_id", "id"),
    ("bucket_migrations", "ix_bucket_migrations_id", "id"),
    ("bucket_usage_stats_snapshots", "ix_bucket_usage_stats_snapshots_id", "id"),
    ("cost_endpoint_overrides", "ix_cost_endpoint_overrides_id", "id"),
    ("cost_storage_daily", "ix_cost_storage_daily_id", "id"),
    ("cost_usage_daily", "ix_cost_usage_daily_id", "id"),
    ("endpoint_health_checks", "ix_endpoint_health_checks_id", "id"),
    ("endpoint_health_latest", "ix_endpoint_health_latest_id", "id"),
    ("endpoint_health_rollups", "ix_endpoint_health_rollups_id", "id"),
    ("endpoint_health_status_segments", "ix_endpoint_health_status_segments_id", "id"),
    ("ldap_providers", "ix_ldap_providers_id", "id"),
    ("managed_private_accesses", "ix_managed_private_accesses_id", "id"),
    ("manager_access_key_metadata", "ix_manager_access_key_metadata_id", "id"),
    ("oidc_login_states", "ix_oidc_login_states_state", "state"),
    ("oidc_providers", "ix_oidc_providers_id", "id"),
    ("portal_admin_request_messages", "ix_portal_admin_request_messages_id", "id"),
    ("portal_admin_requests", "ix_portal_admin_requests_id", "id"),
    ("portal_external_access_credentials", "ix_portal_external_access_credentials_id", "id"),
    ("portal_iam_revocations", "ix_portal_iam_revocations_id", "id"),
    ("portal_public_links", "ix_portal_public_links_id", "id"),
    ("portal_storage_space_grants", "ix_portal_storage_space_grants_id", "id"),
    ("portal_storage_space_metadata", "ix_portal_storage_space_metadata_id", "id"),
    ("quota_alert_states", "ix_quota_alert_states_id", "id"),
    ("quota_usage_daily", "ix_quota_usage_daily_id", "id"),
    ("quota_usage_hourly", "ix_quota_usage_hourly_id", "id"),
    ("s3_account_deletions", "ix_s3_account_deletions_id", "id"),
    ("s3_account_import_intents", "ix_s3_account_import_intents_id", "id"),
    ("s3_accounts", "ix_s3_accounts_id", "id"),
    ("s3_connections", "ix_s3_connections_id", "id"),
    ("s3_sessions", "ix_s3_sessions_id", "id"),
    ("s3_user_deletions", "ix_s3_user_deletions_id", "id"),
    ("s3_user_import_intents", "ix_s3_user_import_intents_id", "id"),
    ("s3_users", "ix_s3_users_id", "id"),
    ("storage_endpoints", "ix_storage_endpoints_id", "id"),
    ("ui_group_s3_accounts", "ix_ui_group_s3_accounts_id", "id"),
    ("ui_group_s3_connections", "ix_ui_group_s3_connections_id", "id"),
    ("ui_group_s3_users", "ix_ui_group_s3_users_id", "id"),
    ("ui_groups", "ix_ui_groups_id", "id"),
    ("user_notifications", "ix_user_notifications_id", "id"),
    ("user_s3_accounts", "ix_user_s3_accounts_id", "id"),
    ("user_s3_connections", "ix_user_s3_connections_id", "id"),
    ("user_s3_users", "ix_user_s3_users_id", "id"),
    ("user_ui_groups", "ix_user_ui_groups_id", "id"),
    ("users", "ix_users_id", "id"),
    ("webhook_deliveries", "ix_webhook_deliveries_id", "id"),
    ("webhook_endpoint_subscriptions", "ix_webhook_endpoint_subscriptions_id", "id"),
    ("webhook_endpoints", "ix_webhook_endpoints_id", "id"),
)

# (table, index name, indexed column) — every entry duplicates a unique constraint.
_CONSTRAINT_DUPLICATES = (
    ("cost_endpoint_overrides", "ix_cost_endpoint_overrides_storage_endpoint_id", "storage_endpoint_id"),
    ("managed_private_accesses", "ix_managed_private_accesses_s3_connection_id", "s3_connection_id"),
)

_ALL = _PRIMARY_KEY_DUPLICATES + _CONSTRAINT_DUPLICATES


def upgrade() -> None:
    for table_name, index_name, _column in _ALL:
        op.drop_index(index_name, table_name=table_name)


def downgrade() -> None:
    for table_name, index_name, column in _ALL:
        op.create_index(index_name, table_name, [column])
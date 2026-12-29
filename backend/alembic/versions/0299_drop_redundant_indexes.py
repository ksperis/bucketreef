# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Drop redundant indexes on notification, webhook and cost tables.

Query audit (services + routers, no raw SQL):
- user_notifications: every user-facing query is scoped by user_id
  (listing/mark-read/delete dedup through ix_user_notifications_user_created,
  _user_read and uq_user_notifications_user_event) or by the subject
  composite indexes; notification_type is never filtered alone. The
  organization_id and storage_endpoint_id single indexes are kept for FK
  SET NULL cascade coverage on an unbounded table, and created_at for the
  retention DELETE range.
- webhook_deliveries: listings filter endpoint_id (covered by
  ix_webhook_deliveries_endpoint_created), the worker filters
  (status, next_attempt_at) (covered by ix_webhook_deliveries_due) and no
  query filters event_id, event_type, next_attempt_at or created_at alone.
- quota_alert_states: _find_state queries (storage_endpoint_id, subject);
  the single storage_endpoint_id index is a covered prefix and the single
  subject indexes are never filtered alone (cascade scans stay bounded to
  one row per endpoint and subject).
- cost_usage_daily / cost_storage_daily: subject aggregations filter
  (storage_endpoint_id, day range) covered by the endpoint_day_* composites;
  the single storage_endpoint_id index is a covered prefix. The single day
  and s3_account_id/s3_user_id indexes are kept for day-range aggregations,
  retention deletes and FK CASCADE coverage on unbounded tables.

Revision ID: 0299_drop_redundant_indexes
Revises: 0298_drop_healthcheck_dimensions
Create Date: 2026-12-29
"""

from alembic import op


revision = "0299_drop_redundant_indexes"
down_revision = "0298_drop_healthcheck_dimensions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # user_notifications
    op.drop_index("ix_user_notifications_user_id", table_name="user_notifications")
    op.drop_index("ix_user_notifications_s3_account_id", table_name="user_notifications")
    op.drop_index("ix_user_notifications_s3_user_id", table_name="user_notifications")
    op.drop_index("ix_user_notifications_notification_type", table_name="user_notifications")

    # webhook_deliveries
    op.drop_index("ix_webhook_deliveries_event_id", table_name="webhook_deliveries")
    op.drop_index("ix_webhook_deliveries_event", table_name="webhook_deliveries")
    op.drop_index("ix_webhook_deliveries_endpoint_id", table_name="webhook_deliveries")
    op.drop_index("ix_webhook_deliveries_event_type", table_name="webhook_deliveries")
    op.drop_index("ix_webhook_deliveries_status", table_name="webhook_deliveries")
    op.drop_index("ix_webhook_deliveries_next_attempt_at", table_name="webhook_deliveries")
    op.drop_index("ix_webhook_deliveries_created_at", table_name="webhook_deliveries")

    # quota_alert_states
    op.drop_index("ix_quota_alert_states_storage_endpoint_id", table_name="quota_alert_states")
    op.drop_index("ix_quota_alert_states_s3_account_id", table_name="quota_alert_states")
    op.drop_index("ix_quota_alert_states_s3_user_id", table_name="quota_alert_states")

    # cost_usage_daily
    op.drop_index("ix_cost_usage_daily_storage_endpoint_id", table_name="cost_usage_daily")

    # cost_storage_daily
    op.drop_index("ix_cost_storage_daily_storage_endpoint_id", table_name="cost_storage_daily")


def downgrade() -> None:
    # user_notifications
    op.create_index("ix_user_notifications_user_id", "user_notifications", ["user_id"])
    op.create_index("ix_user_notifications_s3_account_id", "user_notifications", ["s3_account_id"])
    op.create_index("ix_user_notifications_s3_user_id", "user_notifications", ["s3_user_id"])
    op.create_index("ix_user_notifications_notification_type", "user_notifications", ["notification_type"])

    # webhook_deliveries
    op.create_index("ix_webhook_deliveries_event_id", "webhook_deliveries", ["event_id"])
    op.create_index("ix_webhook_deliveries_event", "webhook_deliveries", ["event_id", "endpoint_id"])
    op.create_index("ix_webhook_deliveries_endpoint_id", "webhook_deliveries", ["endpoint_id"])
    op.create_index("ix_webhook_deliveries_event_type", "webhook_deliveries", ["event_type"])
    op.create_index("ix_webhook_deliveries_status", "webhook_deliveries", ["status"])
    op.create_index("ix_webhook_deliveries_next_attempt_at", "webhook_deliveries", ["next_attempt_at"])
    op.create_index("ix_webhook_deliveries_created_at", "webhook_deliveries", ["created_at"])

    # quota_alert_states
    op.create_index("ix_quota_alert_states_storage_endpoint_id", "quota_alert_states", ["storage_endpoint_id"])
    op.create_index("ix_quota_alert_states_s3_account_id", "quota_alert_states", ["s3_account_id"])
    op.create_index("ix_quota_alert_states_s3_user_id", "quota_alert_states", ["s3_user_id"])

    # cost_usage_daily
    op.create_index("ix_cost_usage_daily_storage_endpoint_id", "cost_usage_daily", ["storage_endpoint_id"])

    # cost_storage_daily
    op.create_index("ix_cost_storage_daily_storage_endpoint_id", "cost_storage_daily", ["storage_endpoint_id"])
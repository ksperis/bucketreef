# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

from app.db import Base
from app.db.utc_datetime import UTCDateTime


def _load_migration() -> ModuleType:
    migration_path = (
        Path(__file__).parents[1]
        / "alembic"
        / "versions"
        / "0074_timezone_aware_utc_timestamps.py"
    )
    spec = importlib.util.spec_from_file_location(
        "timezone_aware_utc_migration",
        migration_path,
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MIGRATION = _load_migration()

POST_MIGRATION_UTC_COLUMNS = {
    "ui_assets": ("updated_at", "created_at"),
    "openstack_clouds": ("created_at",),
    "openstack_connections": ("created_at",),
    "openstack_sessions": ("expires_at",),
    "openstack_project_credentials": ("validated_at", "expires_at"),
    "browser_favorites": ("created_at", "updated_at"),
    "bucket_ui_tag_assignments": ("created_at", "updated_at"),
    "oidc_authorization_codes": ("created_at", "expires_at"),
    "external_identity_link_attempts": (
        "proof_verified_at",
        "mfa_verified_at",
        "created_at",
        "expires_at",
        "consumed_at",
    ),
    "auth_challenges": ("created_at", "expires_at", "consumed_at"),
    "auth_rate_limits": ("window_started_at", "updated_at"),
    "auth_sessions": (
        "created_at",
        "last_activity_at",
        "idle_expires_at",
        "absolute_expires_at",
        "mfa_verified_at",
        "revoked_at",
    ),
    "external_identities": ("created_at", "last_login_at", "revoked_at"),
    "external_identity_link_requests": ("created_at", "expires_at", "decided_at"),
    "first_admin_bootstrap": ("expires_at", "consumed_at"),
    "ui_user_invitations": ("issued_at", "expires_at", "send_deadline", "accepted_at", "revoked_at"),
    "ui_user_password_resets": ("issued_at", "expires_at", "send_deadline", "consumed_at", "revoked_at"),
    "onboarding_journeys": ("configured_at", "created_at", "updated_at"),
    "endpoint_service_identities": ("last_reconciled_at", "created_at", "updated_at"),
    "key_rotation_intents": ("created_at", "updated_at"),
    "manager_access_key_metadata": (
        "expires_at",
        "expiration_enforced_at",
        "expiration_last_attempt_at",
        "created_at",
        "updated_at",
    ),
    "portal_iam_revocations": ("created_at",),
    "portal_storage_space_creation_intents": ("created_at", "updated_at"),
    "portal_external_access_credential_intents": ("created_at", "updated_at"),
    "s3_account_import_intents": ("created_at", "updated_at"),
    "s3_account_deletions": ("created_at", "updated_at"),
    "s3_user_deletions": ("created_at", "updated_at"),
    "s3_user_import_intents": ("created_at", "updated_at"),
    "onboarding_preferences": ("updated_at",),
    "organizations": ("created_at", "updated_at"),
    "recovery_codes": ("created_at", "consumed_at"),
    "refresh_tokens": ("created_at", "expires_at", "used_at", "revoked_at"),
    "storage_allocation_operations": ("lease_until", "created_at", "updated_at"),
    "storage_allocations": ("created_at", "updated_at"),
    "ui_group_organization_admin_grants": ("created_at",),
    "user_organization_admin_grants": ("created_at",),
    "webauthn_credentials": ("created_at", "last_used_at", "revoked_at"),
    "webhook_endpoints": ("created_at", "updated_at"),
    "webhook_deliveries": (
        "next_attempt_at",
        "created_at",
        "updated_at",
        "delivered_at",
        "in_flight_until",
    ),
}


def test_migration_covers_every_utc_datetime_column_present_at_revision() -> None:
    model_columns = {
        table.name: tuple(
            column.name
            for column in table.columns
            if isinstance(column.type, UTCDateTime)
        )
        for table in Base.metadata.sorted_tables
        if any(isinstance(column.type, UTCDateTime) for column in table.columns)
    }

    expected_current_columns = {
        table_name: columns
        for table_name, columns in MIGRATION.UTC_COLUMNS.items()
        if table_name != "refresh_sessions"
    }
    expected_current_columns.update(POST_MIGRATION_UTC_COLUMNS)
    for retired_billing_table in (
        "billing_usage_daily",
        "billing_storage_daily",
        "billing_rate_cards",
        "billing_assignments",
    ):
        expected_current_columns.pop(retired_billing_table, None)
    # Migration 0300 moved the avatar and icon timestamps into ui_assets.
    for table_name, retired_column in (
        ("users", "avatar_updated_at"),
        ("ui_groups", "avatar_updated_at"),
        ("portal_storage_space_metadata", "icon_updated_at"),
    ):
        expected_current_columns[table_name] = tuple(
            column
            for column in expected_current_columns[table_name]
            if column != retired_column
        )
    expected_current_columns.update(
        {
            "cost_usage_daily": ("collected_at",),
            "cost_storage_daily": ("collected_at",),
            "cost_models": ("created_at", "updated_at"),
            "cost_endpoint_overrides": ("created_at", "updated_at"),
        }
    )
    expected_current_columns["s3_sessions"] = (
        *expected_current_columns["s3_sessions"],
        "idle_expires_at",
        "absolute_expires_at",
        "revoked_at",
    )
    expected_current_columns["backend_operation_leases"] = (
        "lease_until",
        "updated_at",
    )
    expected_current_columns["quota_alert_states"] = (
        "created_at",
        "updated_at",
    )
    bucket_migration_columns = expected_current_columns["bucket_migrations"]
    preparation_index = bucket_migration_columns.index("precheck_checked_at") + 1
    expected_current_columns["bucket_migrations"] = (
        *bucket_migration_columns[:preparation_index],
        "preparation_requested_at",
        *bucket_migration_columns[preparation_index:],
    )
    expected_current_columns["bucket_migrations"] = tuple(
        column
        for column in expected_current_columns["bucket_migrations"]
        if column not in {"started_at", "finished_at", "last_heartbeat_at"}
    )

    assert expected_current_columns == model_columns


def test_postgresql_migration_explicitly_interprets_existing_values_as_utc() -> None:
    statements = list(MIGRATION._postgresql_statements(timezone_aware=True))
    column_count = sum(len(columns) for columns in MIGRATION.UTC_COLUMNS.values())

    assert len(statements) == column_count
    assert all("TYPE TIMESTAMP WITH TIME ZONE" in statement for statement in statements)
    assert all("AT TIME ZONE 'UTC'" in statement for statement in statements)
    assert statements[0].startswith(
        'ALTER TABLE "account_iam_users" ALTER COLUMN "created_at"'
    )


def test_postgresql_downgrade_preserves_the_utc_wall_clock_value() -> None:
    statements = list(MIGRATION._postgresql_statements(timezone_aware=False))

    assert all(
        "TYPE TIMESTAMP WITHOUT TIME ZONE" in statement
        for statement in statements
    )
    assert all("AT TIME ZONE 'UTC'" in statement for statement in statements)


def test_migration_rejects_unmanaged_database_dialects() -> None:
    with pytest.raises(RuntimeError, match="Unsupported database dialect"):
        MIGRATION._require_supported_dialect("mysql")


@pytest.mark.parametrize(
    "migration_name",
    (
        "0107_auth_session_foundation.py",
        "0108_federation_mfa_rate_limits.py",
        "0109_authentication_cutover.py",
    ),
)
def test_authentication_migrations_create_timezone_aware_postgresql_columns(migration_name: str) -> None:
    source = (Path(__file__).parents[1] / "alembic" / "versions" / migration_name).read_text()

    assert "sa.DateTime()" not in source
    assert "sa.DateTime(timezone=True)" in source

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

from itertools import pairwise
import json
from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
import pytest
import sqlalchemy as sa

from app.core.config import get_settings
from app.db import Base
from app.models.app_settings import AppSettings

from tests.recent_data_migrations import (
    OVERRIDES_REVISION,
    assert_allocations_migrated,
    assert_allocations_restored,
    break_allocation_reservation,
    repair_allocation_reservation,
    seed_allocation_operations,
)


_RECENT_LINEAR_REVISIONS = (
    "0320_public_password_reset_setting",
    "0319_ui_user_password_resets",
    "0318_healthcheck_segment_latency_total",
    "0317_portal_public_links_storage_space_anchor",
    "0316_storage_allocation_operation_lease",
    "0315_portal_external_credential_intents",
    "0314_portal_storage_space_creation_intents",
    "0313_private_connection_tag_owner",
    "0312_bucket_usage_stats_64bit_volumes",
    "0311_drop_constraint_duplicate_indexes",
    "0310_ui_assets_owner_referential_integrity",
    "0309_bucket_migration_historical_archive",
    "0308_webhook_attempt_reservation",
    "0307_allocation_endpoint_link",
    "0306_canonical_user_emails",
    "0305_app_settings_revision",
    "0304_ui_user_invitations",
    "0303_allocation_operation_origin",
    "0302_derive_allocation_reservations",
    "0301_feature_overrides_json",
    "0300_unify_ui_assets",
    "0299_drop_redundant_indexes",
    "0298_drop_healthcheck_dimensions",
    "0297_allocation_scopes",
    "0296_organization_observability",
    "0295_scoped_ui_group_names",
    "0294_storage_allocation_operations",
    "0293_organization_foundation",
    "0292_access_key_expiration_state",
    "0291_remove_precheck_report_state",
    "0290_confirm_migration_probe_creation",
    "0289_derive_precheck_diagnostic_counts",
    "0288_derive_preparation_item_count",
    "0287_derive_migration_item_counts",
    "0286_remove_manager_private_provisioning",
    "0285_usage_scan_mode",
    "0284_derive_usage_versions",
    "0283_portal_iam_bucket_policy_sync",
    "0282_personal_key_state",
    "0281_remove_account_iam_user_status",
    "0280_portal_quota_request_bytes",
    "0279_openstack_catalog_checks",
    "0278_user_access_role_checks",
    "0277_account_browser_role_check",
    "0276_standalone_browser_access",
    "0275_rgw_resource_descriptions",
    "0274_manager_browser_resource_access",
    "0273_manager_browser_data_access_policy",
    "0272_resource_feature_switches",
    "0271_deployment_configuration",
    "0270_retained_user_history_foreign_keys",
    "0269_bucket_migration_child_cascades",
    "0268_association_resource_cascades",
    "0267_endpoint_health_resource_cascades",
    "0266_cost_quota_resource_cascades",
    "0265_user_notification_subject_foreign_keys",
    "0264_bucket_migration_maintenance_requester_fk",
    "0263_portal_creator_foreign_keys",
    "0262_canonical_portal_storage_space_origin",
    "0261_canonical_onboarding_resources",
    "0260_onboarding_endpoint_checkpoint",
    "0259_onboarding_endpoint_draft",
    "0258_canonical_static_app_settings",
    "0257_remove_obsolete_onboarding_setting",
    "0256_canonical_app_settings_security",
    "0255_canonical_onboarding_completion",
    "0254_canonical_healthcheck_status",
    "0253_canonical_healthcheck_dimensions",
    "0252_canonical_healthcheck_mode",
    "0251_canonical_user_active_flag",
    "0250_remove_cost_by_bucket",
    "0249_canonical_browser_favorites",
    "0248_remove_migration_runtime_timestamps",
    "0247_remove_migration_last_heartbeat",
    "0246_remove_migration_checked_revision",
    "0245_remove_migration_target_snapshot",
    "0244_remove_migration_precheck_status",
    "0243_remove_context_service_name",
    "0242_remove_latest_sample_count",
    "0241_remove_latest_availability",
    "0240_retire_migration_skipped_status",
    "0239_canonical_migration_rollback_status",
    "0238_remove_retired_migration_webhooks",
    "0237_canonical_bucket_migration_retry_step",
    "0236_repair_portal_iam_revocation_schema",
)
_EXPECTED_ALEMBIC_HEAD = _RECENT_LINEAR_REVISIONS[0]
_PORTAL_IAM_REPAIR_REVISION = _RECENT_LINEAR_REVISIONS[-1]
_REJOINED_MERGE_REVISION = "0235_reconcile_postgresql_schema_drift"
_LEGACY_GITLAB_HEAD = "0226_reconcile_postgresql_schema_drift"


def _static_app_settings_payload() -> dict:
    payload = AppSettings().model_dump(mode="json")
    del payload["portal"]["bucket_defaults"]["cors_allowed_origins"]
    del payload["manager"]["bucket_migration_parallelism_default"]
    del payload["manager"]["bucket_migration_parallelism_max"]
    del payload["manager"]["bucket_migration_max_active_per_endpoint"]
    return payload


def test_openstack_all_users_group_migration_preserves_global_grant(tmp_path, monkeypatch):
    database_path = tmp_path / "openstack-all-users.sqlite"
    database_url = f"sqlite:///{database_path}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.delenv("BUCKETREEF_DB_BACKUP_VERIFIED", raising=False)
    get_settings.cache_clear()

    config = _alembic_config()
    engine = sa.create_engine(database_url)
    try:
        command.upgrade(config, "0195_openstack_catalog_targets")
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "INSERT INTO ui_groups (id, name, description, created_at, updated_at) "
                    "VALUES (23, 'All users', 'Legacy custom group', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                )
            )
            connection.execute(
                sa.text(
                    "INSERT INTO openstack_clouds "
                    "(id, name, auth_url, enabled, allow_password, allow_token, managed_endpoints_only, "
                    "default_domain, all_users, config_version, created_at) "
                    "VALUES (17, 'Global legacy cloud', 'https://identity.example.test/v3', "
                    "1, 1, 1, 1, NULL, 1, 1, CURRENT_TIMESTAMP)"
                )
            )

        command.upgrade(config, "head")

        with engine.connect() as connection:
            inspector = sa.inspect(connection)
            assert "all_users" not in {
                column["name"] for column in inspector.get_columns("openstack_clouds")
            }
            group = connection.execute(
                sa.text(
                    "SELECT id, name, system_key FROM ui_groups WHERE system_key = 'all_users'"
                )
            ).mappings().one()
            assert group["name"] == "All users"
            legacy_group = connection.execute(
                sa.text(
                    "SELECT id, name, system_key, description FROM ui_groups WHERE id = 23"
                )
            ).mappings().one()
            assert legacy_group == {
                "id": 23,
                "name": "All users (custom)",
                "system_key": None,
                "description": "Legacy custom group",
            }
            assert connection.scalar(
                sa.text(
                    "SELECT count(*) FROM openstack_cloud_groups "
                    "WHERE cloud_id = 17 AND group_id = :group_id"
                ),
                {"group_id": group["id"]},
            ) == 1
            assert connection.scalar(
                sa.text("SELECT count(*) FROM user_ui_groups WHERE group_id = :group_id"),
                {"group_id": group["id"]},
            ) == 0
    finally:
        engine.dispose()
        get_settings.cache_clear()


def _alembic_config() -> Config:
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    config.attributes["configure_logger"] = False
    return config


def test_ui_user_invitation_upgrade_preserves_existing_users(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'before-invitations.sqlite'}"
    config = _alembic_config()
    config.attributes["database_url_override"] = database_url
    engine = sa.create_engine(database_url)
    try:
        command.upgrade(config, "0303_allocation_operation_origin")
        with engine.begin() as connection:
            connection.execute(sa.text(
                "INSERT INTO users (id, email, hashed_password, role, is_active, updated_at) "
                "VALUES (81, 'Historical@Example.com', 'password-hash', 'ui_user', 0, CURRENT_TIMESTAMP)"
            ))
        command.upgrade(config, _EXPECTED_ALEMBIC_HEAD)
        with engine.connect() as connection:
            # The invitation upgrade preserves the account; 0306 canonicalizes
            # the historical address casing without touching credentials.
            assert connection.execute(sa.text(
                "SELECT email, hashed_password, role, is_active FROM users WHERE id = 81"
            )).one() == ("historical@example.com", "password-hash", "ui_user", 0)
            assert connection.scalar(sa.text("SELECT COUNT(*) FROM ui_user_invitations")) == 0
    finally:
        engine.dispose()


def test_upgrade_from_0275_preserves_independent_browser_favorites(tmp_path):
    database_url = f"sqlite:///{tmp_path / 'browser-favorites.sqlite'}"
    config = _alembic_config()
    config.attributes["database_url_override"] = database_url
    engine = sa.create_engine(database_url)
    try:
        command.upgrade(config, "0275_rgw_resource_descriptions")
        with engine.begin() as bind:
            metadata = sa.MetaData()
            now = sa.func.current_timestamp()

            def insert(table, **values):
                bind.execute(sa.Table(table, metadata, autoload_with=bind).insert().values(**values))

            insert("users", id=901, email="audit@example.test", is_active=True, updated_at=now)
            insert("storage_endpoints", id=901, name="audit", endpoint_url="https://s3.example.test",
                   provider="ceph", identity_namespace="a" * 32, features={}, created_at=now, updated_at=now)
            insert("s3_accounts", id=901, name="audit", rgw_account_id="RGW901", rgw_user_uid="audit",
                   storage_endpoint_id=901, created_at=now, updated_at=now)
            insert("s3_connections", id=901, created_by_user_id=901, name="legacy private connection",
                   is_shared=False, is_active=True, access_manager=True, access_browser=True, server_managed=True,
                   storage_endpoint_id=901, access_key_id="AUDIT-DUMMY", secret_access_key="AUDIT-DUMMY",
                   created_at=now, updated_at=now)
            insert("managed_private_accesses", id=901, owner_user_id=901, source_context_type="account",
                   source_context_id=901, remote_principal_type="iam_user", remote_principal_identifier="audit",
                   access_key_id="AUDIT-DUMMY", s3_connection_id=901, state="active", created_access_key=True,
                   created_at=now, updated_at=now)
            for suffix, context in ((901, "conn-901"), (902, "901")):
                insert("browser_favorites", id=f"00000000-0000-0000-0000-{suffix:012d}", user_id=901,
                       name=f"favorite {suffix}", context=context, bucket="audit-bucket", prefix="folder/",
                       revision=2, created_at=now, updated_at=now)
            favorites = metadata.tables["browser_favorites"]
            original = bind.execute(sa.select(favorites).order_by(favorites.c.id)).all()

        command.upgrade(config, "0276_standalone_browser_access")
        with engine.connect() as bind:
            assert bind.execute(sa.select(favorites).order_by(favorites.c.id)).all() == original

        command.upgrade(config, "head")
        command.upgrade(config, "head")
        with engine.connect() as bind:
            assert bind.execute(sa.select(favorites).order_by(favorites.c.id)).all() == original
            assert bind.execute(sa.text(
                "SELECT created_by_user_id, server_managed, access_browser, access_manager, "
                "access_key_id, secret_access_key FROM s3_connections WHERE id = 901"
            )).one() == (901, False, True, True, "AUDIT-DUMMY", "AUDIT-DUMMY")
            assert bind.scalar(sa.text("SELECT count(*) FROM managed_private_accesses WHERE id = 901")) == 0
            assert bind.scalar(sa.text("SELECT count(*) FROM user_s3_accounts WHERE user_id = 901")) == 0
            assert bind.exec_driver_sql("PRAGMA foreign_key_check").all() == []
            assert compare_metadata(MigrationContext.configure(bind, opts={"compare_type": True}), Base.metadata) == []
    finally:
        engine.dispose()


def test_alembic_exposes_single_head_after_rejoined_merge():
    script = ScriptDirectory.from_config(_alembic_config())

    assert script.get_heads() == [_EXPECTED_ALEMBIC_HEAD]
    for revision, predecessor in pairwise(_RECENT_LINEAR_REVISIONS):
        assert script.get_revision(revision).down_revision == predecessor
    assert (
        script.get_revision(_PORTAL_IAM_REPAIR_REVISION).down_revision
        == _REJOINED_MERGE_REVISION
    )
    assert script.get_revision(_REJOINED_MERGE_REVISION).down_revision == (
        "0234_remove_first_admin_created_user_id",
        _LEGACY_GITLAB_HEAD,
    )


def test_usage_snapshot_64bit_widening_preserves_snapshots(tmp_path):
    # Scan volumes are raw byte counts: the 0312 widening must keep the
    # pre-existing snapshots untouched, expose 64-bit columns, and never
    # truncate out-of-range volumes when the revision is rolled back.
    database_url = f"sqlite:///{tmp_path / 'usage-64bit.sqlite'}"
    legacy_revision = "0311_drop_constraint_duplicate_indexes"
    large_bytes = 3 * 1024**3  # 3 GiB, beyond the old 32-bit ceiling
    config = _alembic_config()
    config.attributes["database_url_override"] = database_url
    engine = sa.create_engine(database_url)
    try:
        command.upgrade(config, legacy_revision)
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "INSERT INTO bucket_usage_stats_snapshots ("
                    "scope_kind, scope_id, scope_name, bucket_tenant, bucket_name, scan_mode,"
                    "object_version_count, current_version_count, noncurrent_version_count,"
                    "delete_marker_count, total_bytes, current_bytes, noncurrent_bytes,"
                    "data_type_distribution, storage_class_distribution, size_distribution,"
                    "age_distribution, warnings, calculated_at, created_at, updated_at"
                    ") VALUES ('manager', 'ctx-1', 'Context 1', '', 'legacy-bucket', 'versions',"
                    "2, 1, 1, 0, 2147483647, 2147483647, 0,"
                    "'[]', '[]', '[]', '[]', NULL, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, "
                    "CURRENT_TIMESTAMP)"
                )
            )

        command.upgrade(config, _EXPECTED_ALEMBIC_HEAD)
        with engine.connect() as connection:
            assert connection.execute(
                sa.text(
                    "SELECT total_bytes, current_bytes, noncurrent_bytes,"
                    "object_version_count FROM bucket_usage_stats_snapshots"
                )
            ).one() == (2147483647, 2147483647, 0, 2)
            column_types = {
                column["name"]: str(column["type"])
                for column in sa.inspect(connection).get_columns("bucket_usage_stats_snapshots")
            }
            assert column_types["total_bytes"] == "BIGINT"
            assert column_types["object_version_count"] == "BIGINT"

        with engine.begin() as connection:
            connection.execute(
                sa.text("UPDATE bucket_usage_stats_snapshots SET total_bytes = :large"),
                {"large": large_bytes},
            )

        command.upgrade(config, legacy_revision)
        with engine.connect() as connection:
            assert connection.scalar(
                sa.text("SELECT total_bytes FROM bucket_usage_stats_snapshots")
            ) == large_bytes

        command.upgrade(config, _EXPECTED_ALEMBIC_HEAD)
        with engine.connect() as connection:
            assert connection.scalar(
                sa.text("SELECT total_bytes FROM bucket_usage_stats_snapshots")
            ) == large_bytes
    finally:
        engine.dispose()


def test_public_link_storage_space_anchor_backfill(tmp_path):
    # The 0317 revision anchors each Portal public link in the persisted
    # Storage Space identity: links whose account and bucket still match a
    # metadata row gain the reference, unverifiable historical rows stay NULL,
    # and the reference is a SET NULL foreign key that outlives the space.
    database_url = f"sqlite:///{tmp_path / 'public-link-anchor.sqlite'}"
    previous_revision = "0316_storage_allocation_operation_lease"
    config = _alembic_config()
    config.attributes["database_url_override"] = database_url
    engine = sa.create_engine(database_url)
    try:
        command.upgrade(config, previous_revision)
        with engine.begin() as connection:
            connection.execute(sa.text(
                "INSERT INTO portal_storage_space_metadata "
                "(id, account_id, bucket_name, display_name, visibility, share_scope, "
                "origin, name_editable, created_at, updated_at) "
                "VALUES (51, 9, 'anchored-bucket', 'Anchored', 'shared', 'restricted', "
                "'imported', 0, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            ))
            connection.execute(sa.text(
                "INSERT INTO portal_public_links "
                "(id, token, account_id, bucket_name, object_key, created_at) "
                "VALUES (61, 'anchor-token', 9, 'anchored-bucket', 'report.csv', "
                "CURRENT_TIMESTAMP), "
                "(62, 'orphan-token', 9, 'gone-bucket', 'legacy.csv', CURRENT_TIMESTAMP)"
            ))

        command.upgrade(config, _EXPECTED_ALEMBIC_HEAD)
        with engine.connect() as connection:
            anchored = connection.execute(sa.text(
                "SELECT id, storage_space_metadata_id FROM portal_public_links ORDER BY id"
            )).all()
            assert anchored == [(61, 51), (62, None)]
            anchor_fk = next(
                item
                for item in sa.inspect(connection).get_foreign_keys("portal_public_links")
                if item["constrained_columns"] == ["storage_space_metadata_id"]
            )
            assert anchor_fk["referred_table"] == "portal_storage_space_metadata"
            assert anchor_fk.get("options", {}).get("ondelete") == "SET NULL"

        # The downgrade drops the anchor without touching the space; the next
        # upgrade re-derives it from the account and bucket match and keeps the
        # unverifiable historical receipt NULL.
        command.downgrade(config, previous_revision)
        with engine.connect() as connection:
            columns = {
                column["name"]
                for column in sa.inspect(connection).get_columns("portal_public_links")
            }
            assert "storage_space_metadata_id" not in columns
        command.upgrade(config, _EXPECTED_ALEMBIC_HEAD)
        with engine.connect() as connection:
            assert connection.execute(sa.text(
                "SELECT storage_space_metadata_id FROM portal_public_links WHERE id = 61"
            )).scalar() == 51
            assert connection.execute(sa.text(
                "SELECT storage_space_metadata_id FROM portal_public_links WHERE id = 62"
            )).scalar() is None
    finally:
        engine.dispose()


def test_healthcheck_segment_latency_total_backfill(tmp_path):
    # The 0318 revision stores the exact latency cumulative of a status segment.
    # A segment whose raw samples are still fully retained gains its precise sum
    # and a recomputed average; a segment whose samples were partly purged keeps
    # NULL so its exact total is never invented; a boundary probe that closed a
    # segment belongs to the next segment; and a down segment stays empty even
    # when its failed probes measured a duration.
    database_url = f"sqlite:///{tmp_path / 'segment-latency-total.sqlite'}"
    previous_revision = "0317_portal_public_links_storage_space_anchor"
    config = _alembic_config()
    config.attributes["database_url_override"] = database_url
    engine = sa.create_engine(database_url)
    try:
        command.upgrade(config, previous_revision)
        with engine.begin() as connection:
            connection.execute(sa.text(
                "INSERT INTO endpoint_health_status_segments "
                "(id, storage_endpoint_id, check_mode, status, started_at, ended_at, "
                "min_latency_ms, avg_latency_ms, max_latency_ms, latency_sample_count, updated_at) "
                "VALUES (71, 7, 'http', 'up', '2026-01-01 00:00:00', '2026-01-01 01:00:00', "
                "1, 1, 2, 5, '2026-01-01 01:00:00'), "
                "(81, 8, 'http', 'up', '2026-01-01 00:00:00', '2026-01-01 01:00:00', "
                "3, 3, 3, 5, '2026-01-01 01:00:00'), "
                "(91, 9, 'http', 'up', '2026-01-01 00:00:00', '2026-01-01 00:30:00', "
                "5, 6, 7, 2, '2026-01-01 00:30:00'), "
                "(92, 10, 'http', 'down', '2026-01-01 00:00:00', '2026-01-01 01:00:00', "
                "NULL, NULL, NULL, 0, '2026-01-01 01:00:00')"
            ))
            # Endpoint 7 is fully retained (five latency samples), endpoint 8 lost
            # two of its five samples, endpoint 9 is an up segment closed by a
            # boundary down probe that measured 9000 ms, endpoint 10 is a down
            # segment whose failed probes measured durations.
            connection.execute(sa.text(
                "INSERT INTO endpoint_health_checks "
                "(id, storage_endpoint_id, checked_at, http_status, latency_ms, check_mode, status, error_message) "
                "VALUES (701, 7, '2026-01-01 00:10:00', 200, 1, 'http', 'up', NULL), "
                "(702, 7, '2026-01-01 00:20:00', 200, 1, 'http', 'up', NULL), "
                "(703, 7, '2026-01-01 00:30:00', 200, 2, 'http', 'up', NULL), "
                "(704, 7, '2026-01-01 00:40:00', 200, 2, 'http', 'up', NULL), "
                "(705, 7, '2026-01-01 00:50:00', 200, 2, 'http', 'up', NULL), "
                "(801, 8, '2026-01-01 00:10:00', 200, 3, 'http', 'up', NULL), "
                "(802, 8, '2026-01-01 00:20:00', 200, 3, 'http', 'up', NULL), "
                "(803, 8, '2026-01-01 00:30:00', 200, 3, 'http', 'up', NULL), "
                "(901, 9, '2026-01-01 00:10:00', 200, 5, 'http', 'up', NULL), "
                "(902, 9, '2026-01-01 00:20:00', 200, 7, 'http', 'up', NULL), "
                "(903, 9, '2026-01-01 00:30:00', 503, 9000, 'http', 'down', 'probe failed'), "
                "(1001, 10, '2026-01-01 00:10:00', 503, 3000, 'http', 'down', 'probe failed'), "
                "(1002, 10, '2026-01-01 00:20:00', 503, 4000, 'http', 'down', 'probe failed')"
            ))

        command.upgrade(config, _EXPECTED_ALEMBIC_HEAD)
        with engine.connect() as connection:
            column = next(
                item
                for item in sa.inspect(connection).get_columns("endpoint_health_status_segments")
                if item["name"] == "latency_total_ms"
            )
            assert isinstance(column["type"], sa.BigInteger)
            rows = {
                int(row["id"]): (row["latency_total_ms"], row["avg_latency_ms"])
                for row in connection.execute(sa.text(
                    "SELECT id, latency_total_ms, avg_latency_ms FROM endpoint_health_status_segments"
                )).mappings()
            }
            # Fully retained: exact sum 1+1+2+2+2 = 8 and the average recomputed
            # from it (2) replaces the drifted historical mean (1).
            assert rows[71] == (8, 2)
            # Partly purged: the exact total is unknowable, so it stays NULL and
            # the historical average is left untouched rather than invented.
            assert rows[81] == (None, 3)
            # Boundary probe: the down check at the segment end belongs to the
            # next segment, so the exact sum stays 5+7 = 12 (not 9012).
            assert rows[91] == (12, 6)
            # Down segment: failed probes never contribute, an empty (zero)
            # exact cumulative even though the raw down checks carry durations.
            assert rows[92] == (0, None)

        # The downgrade drops the cumulative; the next upgrade re-derives it from
        # the retained raw samples and again leaves the purged segment NULL.
        command.downgrade(config, previous_revision)
        with engine.connect() as connection:
            columns = {
                item["name"]
                for item in sa.inspect(connection).get_columns("endpoint_health_status_segments")
            }
            assert "latency_total_ms" not in columns
        command.upgrade(config, _EXPECTED_ALEMBIC_HEAD)
        with engine.connect() as connection:
            assert connection.execute(sa.text(
                "SELECT latency_total_ms FROM endpoint_health_status_segments WHERE id = 71"
            )).scalar() == 8
            assert connection.execute(sa.text(
                "SELECT latency_total_ms FROM endpoint_health_status_segments WHERE id = 81"
            )).scalar() is None
            assert connection.execute(sa.text(
                "SELECT latency_total_ms FROM endpoint_health_status_segments WHERE id = 91"
            )).scalar() == 12
    finally:
        engine.dispose()


def test_private_connection_tag_owner_migration_cleans_verified_orphans(tmp_path):
    # Legacy user deletions released private connection tag definitions
    # instead of deleting them: the ownerless orphans disappear with the
    # 0313 revision, the database then rejects any new ownerless private
    # definition, and genuinely global domains keep their definitions.
    database_url = f"sqlite:///{tmp_path / 'private-tag-owner.sqlite'}"
    previous_revision = "0312_bucket_usage_stats_64bit_volumes"
    config = _alembic_config()
    config.attributes["database_url_override"] = database_url
    engine = sa.create_engine(database_url)

    def insert_definition(domain_kind, owner_user_id, label, label_key, color_key):
        return (
            "INSERT INTO tag_definitions "
            "(domain_kind, owner_user_id, label, label_key, color_key, created_at, updated_at) "
            f"VALUES ('{domain_kind}', "
            f"{'NULL' if owner_user_id is None else owner_user_id}, "
            f"'{label}', '{label_key}', '{color_key}', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
        )

    try:
        command.upgrade(config, previous_revision)
        with engine.begin() as connection:
            connection.execute(sa.text(
                "INSERT INTO users (id, email, hashed_password, role, is_active, updated_at) "
                "VALUES (71, 'tag-owner@example.test', 'password-hash', 'ui_user', 1, "
                "CURRENT_TIMESTAMP)"
            ))
            # The owned definition and the ownerless release of the same
            # private label: the exact legacy state that collided on the
            # ownerless-label unique index at the second user deletion.
            connection.execute(sa.text(insert_definition(
                "private_connection_user", 71, "Prod", "prod", "slate"
            )))
            connection.execute(sa.text(insert_definition(
                "private_connection_user", None, "Prod", "prod", "slate"
            )))
            connection.execute(sa.text(insert_definition(
                "private_connection_user", None, "Legacy", "legacy", "slate"
            )))
            connection.execute(sa.text(insert_definition(
                "admin_managed", None, "prod", "prod", "red"
            )))
            connection.execute(sa.text(insert_definition(
                "endpoint", None, "env", "env", "red"
            )))

        command.upgrade(config, _EXPECTED_ALEMBIC_HEAD)
        with engine.connect() as connection:
            remaining = connection.execute(sa.text(
                "SELECT domain_kind, owner_user_id, label FROM tag_definitions "
                "ORDER BY domain_kind"
            )).all()
            assert remaining == [
                ("admin_managed", None, "prod"),
                ("endpoint", None, "env"),
                ("private_connection_user", 71, "Prod"),
            ]

        # The database now rejects an ownerless private definition...
        with pytest.raises(sa.exc.IntegrityError):
            with engine.begin() as connection:
                connection.execute(sa.text(insert_definition(
                    "private_connection_user", None, "New", "new", "slate"
                )))
        # ...while owned private definitions and global domains stay free.
        with engine.begin() as connection:
            connection.execute(sa.text(insert_definition(
                "private_connection_user", 71, "New", "new", "slate"
            )))
            connection.execute(sa.text(insert_definition(
                "bucket_ui_ceph_admin", None, "Shared", "shared", "green"
            )))

        # The downgrade drops the constraint; deleted orphans stay deleted.
        command.downgrade(config, previous_revision)
        with engine.begin() as connection:
            connection.execute(sa.text(insert_definition(
                "private_connection_user", None, "After", "after", "slate"
            )))
        with engine.connect() as connection:
            assert connection.scalar(sa.text(
                "SELECT count(*) FROM tag_definitions WHERE label_key = 'legacy'"
            )) == 0
    finally:
        engine.dispose()


def test_private_connection_tag_owner_migration_blocks_linked_ownerless_definitions(tmp_path):
    # An ownerless private definition still linked to a connection is an
    # inconsistent link: the migration surfaces it instead of deleting live
    # tag assignments, and completes once the operator removes the link.
    database_url = f"sqlite:///{tmp_path / 'private-tag-linked.sqlite'}"
    previous_revision = "0312_bucket_usage_stats_64bit_volumes"
    config = _alembic_config()
    config.attributes["database_url_override"] = database_url
    engine = sa.create_engine(database_url)
    try:
        command.upgrade(config, previous_revision)
        with engine.begin() as connection:
            connection.execute(sa.text(
                "INSERT INTO users (id, email, hashed_password, role, is_active, updated_at) "
                "VALUES (72, 'tag-linked@example.test', 'password-hash', 'ui_user', 1, "
                "CURRENT_TIMESTAMP)"
            ))
            connection.execute(sa.text(
                "INSERT INTO storage_endpoints "
                "(id, name, endpoint_url, provider, identity_namespace, features, "
                "created_at, updated_at) "
                "VALUES (72, 'tag-linked', 'https://s3.example.test', 'ceph', :namespace, "
                "'{}', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            ), {"namespace": "b" * 32})
            connection.execute(sa.text(
                "INSERT INTO s3_connections "
                "(id, created_by_user_id, name, is_shared, is_active, access_manager, "
                "access_browser, server_managed, storage_endpoint_id, access_key_id, "
                "secret_access_key, created_at, updated_at) "
                "VALUES (72, 72, 'tag-linked-connection', 0, 1, 1, 1, 0, 72, "
                "'AKIA-TAG-LINKED', 'SECRET-TAG-LINKED', CURRENT_TIMESTAMP, "
                "CURRENT_TIMESTAMP)"
            ))
            connection.execute(sa.text(
                "INSERT INTO tag_definitions "
                "(id, domain_kind, owner_user_id, label, label_key, color_key, "
                "created_at, updated_at) "
                "VALUES (72, 'private_connection_user', NULL, 'Prod', 'prod', 'slate', "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            ))
            connection.execute(sa.text(
                "INSERT INTO s3_connection_tags "
                "(s3_connection_id, tag_definition_id, position, created_at, updated_at) "
                "VALUES (72, 72, 0, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            ))

        with pytest.raises(RuntimeError, match="Migration blocked"):
            command.upgrade(config, _EXPECTED_ALEMBIC_HEAD)
        with engine.connect() as connection:
            assert connection.scalar(
                sa.text("SELECT version_num FROM alembic_version")
            ) == previous_revision
            assert connection.scalar(sa.text(
                "SELECT count(*) FROM tag_definitions WHERE id = 72"
            )) == 1

        # Once the inconsistent link is removed, the verified orphan is deleted.
        with engine.begin() as connection:
            connection.execute(sa.text(
                "DELETE FROM s3_connection_tags WHERE tag_definition_id = 72"
            ))
        command.upgrade(config, _EXPECTED_ALEMBIC_HEAD)
        with engine.connect() as connection:
            assert connection.scalar(
                sa.text("SELECT version_num FROM alembic_version")
            ) == _EXPECTED_ALEMBIC_HEAD
            assert connection.scalar(sa.text(
                "SELECT count(*) FROM tag_definitions WHERE id = 72"
            )) == 0
    finally:
        engine.dispose()


def test_allocation_migrations_preserve_reservations_and_request_scope(tmp_path):
    # The seeded ledger, the ambiguous-reservation refusal and the outcome
    # assertions are shared with the PostgreSQL qualification module.
    database_url = f"sqlite:///{tmp_path / 'allocation-operations.sqlite'}"
    previous_revision = OVERRIDES_REVISION
    config = _alembic_config()
    config.attributes["database_url_override"] = database_url
    command.upgrade(config, previous_revision)
    engine = sa.create_engine(database_url)
    try:
        with engine.begin() as bind:
            seed_allocation_operations(bind)
            break_allocation_reservation(bind)

        with pytest.raises(RuntimeError, match="inconsistent reservation"):
            command.upgrade(config, _EXPECTED_ALEMBIC_HEAD)

        with engine.begin() as bind:
            assert bind.scalar(sa.text("SELECT version_num FROM alembic_version")) == previous_revision
            repair_allocation_reservation(bind)

        command.upgrade(config, _EXPECTED_ALEMBIC_HEAD)
        with engine.connect() as bind:
            assert bind.exec_driver_sql("PRAGMA foreign_key_check").all() == []
            assert_allocations_migrated(bind)

        command.downgrade(config, previous_revision)
        with engine.connect() as bind:
            assert_allocations_restored(bind)
    finally:
        engine.dispose()


def test_rgw_resource_description_migration_upgrades_and_downgrades(tmp_path, monkeypatch):
    database_path = tmp_path / "rgw-resource-descriptions.sqlite"
    database_url = f"sqlite:///{database_path}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.delenv("BUCKETREEF_DB_BACKUP_VERIFIED", raising=False)
    get_settings.cache_clear()

    config = _alembic_config()
    engine = sa.create_engine(database_url)
    try:
        command.upgrade(config, "0274_manager_browser_resource_access")
        with engine.connect() as connection:
            inspector = sa.inspect(connection)
            assert "description" not in {
                column["name"] for column in inspector.get_columns("s3_accounts")
            }
            assert "description" not in {
                column["name"] for column in inspector.get_columns("s3_users")
            }

        command.upgrade(config, "0275_rgw_resource_descriptions")
        with engine.connect() as connection:
            inspector = sa.inspect(connection)
            for table_name in ("s3_accounts", "s3_users"):
                description = next(
                    column
                    for column in inspector.get_columns(table_name)
                    if column["name"] == "description"
                )
                assert description["nullable"] is True

        command.downgrade(config, "0274_manager_browser_resource_access")
        with engine.connect() as connection:
            inspector = sa.inspect(connection)
            assert "description" not in {
                column["name"] for column in inspector.get_columns("s3_accounts")
            }
            assert "description" not in {
                column["name"] for column in inspector.get_columns("s3_users")
            }
    finally:
        engine.dispose()
        get_settings.cache_clear()


def test_user_active_flag_migration_backfills_null_and_enforces_not_null(
    tmp_path,
    monkeypatch,
):
    database_path = tmp_path / "user-active-flag.sqlite"
    database_url = f"sqlite:///{database_path}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.delenv("BUCKETREEF_DB_BACKUP_VERIFIED", raising=False)
    get_settings.cache_clear()

    config = _alembic_config()
    engine = sa.create_engine(database_url)
    try:
        command.upgrade(config, "0250_remove_cost_by_bucket")
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "INSERT INTO users (email, is_active) "
                    "VALUES ('legacy-null-active@example.test', NULL)"
                )
            )

        command.upgrade(config, "head")

        with engine.connect() as connection:
            is_active_column = next(
                column
                for column in sa.inspect(connection).get_columns("users")
                if column["name"] == "is_active"
            )
            assert is_active_column["nullable"] is False
            assert not connection.scalar(
                sa.text(
                    "SELECT is_active FROM users "
                    "WHERE email = 'legacy-null-active@example.test'"
                )
            )
    finally:
        engine.dispose()
        get_settings.cache_clear()


def test_rejoined_head_repairs_missing_portal_iam_revocation_table(tmp_path, monkeypatch):
    database_path = tmp_path / "missing-portal-iam-revocations.sqlite"
    database_url = f"sqlite:///{database_path}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.delenv("BUCKETREEF_DB_BACKUP_VERIFIED", raising=False)
    get_settings.cache_clear()

    config = _alembic_config()
    engine = sa.create_engine(database_url)
    try:
        command.upgrade(config, _REJOINED_MERGE_REVISION)
        with engine.begin() as connection:
            assert "portal_iam_revocations" in sa.inspect(connection).get_table_names()
            connection.exec_driver_sql("DROP TABLE portal_iam_revocations")
            assert "portal_iam_revocations" not in sa.inspect(connection).get_table_names()
            assert connection.scalar(sa.text("SELECT version_num FROM alembic_version")) == _REJOINED_MERGE_REVISION

        command.upgrade(config, "head")

        with engine.connect() as connection:
            assert connection.scalar(sa.text("SELECT version_num FROM alembic_version")) == _EXPECTED_ALEMBIC_HEAD
            assert "portal_iam_revocations" in sa.inspect(connection).get_table_names()
            context = MigrationContext.configure(
                connection,
                opts={"compare_type": True},
            )
            assert compare_metadata(context, Base.metadata) == []
    finally:
        engine.dispose()
        get_settings.cache_clear()


def test_legacy_gitlab_head_upgrades_to_rejoined_head(tmp_path, monkeypatch):
    database_path = tmp_path / "legacy-gitlab-head.sqlite"
    database_url = f"sqlite:///{database_path}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.delenv("BUCKETREEF_DB_BACKUP_VERIFIED", raising=False)
    get_settings.cache_clear()

    config = _alembic_config()
    engine = sa.create_engine(database_url)
    try:
        command.upgrade(config, _LEGACY_GITLAB_HEAD)
        with engine.connect() as connection:
            assert connection.scalars(
                sa.text("SELECT version_num FROM alembic_version")
            ).all() == [_LEGACY_GITLAB_HEAD]

        command.upgrade(config, "head")

        with engine.connect() as connection:
            assert connection.scalars(
                sa.text("SELECT version_num FROM alembic_version")
            ).all() == [_EXPECTED_ALEMBIC_HEAD]
            context = MigrationContext.configure(
                connection,
                opts={"compare_type": True},
            )
            assert compare_metadata(context, Base.metadata) == []
    finally:
        engine.dispose()
        get_settings.cache_clear()


def test_alembic_head_matches_sqlalchemy_metadata(tmp_path, monkeypatch):
    database_path = tmp_path / "schema-current.sqlite"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{database_path}")
    monkeypatch.delenv("BUCKETREEF_DB_BACKUP_VERIFIED", raising=False)
    get_settings.cache_clear()

    config = _alembic_config()
    try:
        command.upgrade(config, "head")
        # A restarted upgrade at the same revision must leave the schema intact.
        command.upgrade(config, "head")
        engine = sa.create_engine(f"sqlite:///{database_path}")
        with engine.connect() as connection:
            assert connection.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one() == _EXPECTED_ALEMBIC_HEAD
            context = MigrationContext.configure(
                connection,
                opts={"compare_type": True},
            )
            assert compare_metadata(context, Base.metadata) == []
        engine.dispose()
    finally:
        get_settings.cache_clear()


def test_openstack_catalog_cutover_purges_pre_catalog_contexts(
    tmp_path,
    monkeypatch,
):
    database_path = tmp_path / "openstack-catalog-cutover.sqlite"
    database_url = f"sqlite:///{database_path}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.delenv("BUCKETREEF_DB_BACKUP_VERIFIED", raising=False)
    get_settings.cache_clear()

    config = _alembic_config()
    engine = sa.create_engine(database_url)
    try:
        command.upgrade(config, "0194_openstack_connect")
        with engine.begin() as connection:
            connection.execute(sa.text("PRAGMA foreign_keys=OFF"))
            connection.execute(sa.text(
                "INSERT INTO storage_endpoints "
                "(id, name, endpoint_url, provider, region, is_default, is_editable, created_at, updated_at, "
                "verify_tls, force_path_style, identity_namespace, ceph_admin_allowed) "
                "VALUES (91, 'Legacy S3', 'https://legacy-s3.example.test', 'ceph', 'legacy-region', 0, 1, "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 1, 0, 'legacy-openstack', 0)"
            ))
            connection.execute(sa.text(
                "INSERT INTO openstack_clouds "
                "(id, name, auth_url, enabled, allow_password, allow_token, all_users, created_at) "
                "VALUES (7, 'Legacy cloud', 'https://identity.example.test/v3', 1, 1, 1, 0, CURRENT_TIMESTAMP)"
            ))
            connection.execute(sa.text(
                "INSERT INTO openstack_cloud_endpoints (cloud_id, endpoint_id) VALUES (7, 91)"
            ))
            connection.execute(sa.text(
                "INSERT INTO openstack_connections "
                "(id, user_id, cloud_id, keystone_user_id, display_name, created_at) "
                "VALUES ('conn-legacy', 1, 7, 'keystone-user', 'Legacy user', CURRENT_TIMESTAMP)"
            ))
            connection.execute(sa.text(
                "INSERT INTO openstack_project_contexts "
                "(id, connection_id, endpoint_id, project_id, project_name) "
                "VALUES ('ctx-legacy', 'conn-legacy', 91, 'project-legacy', 'Legacy project')"
            ))

        command.upgrade(config, "head")

        with engine.connect() as connection:
            assert connection.execute(sa.text(
                "SELECT count(*) FROM openstack_project_contexts WHERE id = 'ctx-legacy'"
            )).scalar_one() == 0
            assert "endpoint_id" not in {
                column["name"]
                for column in sa.inspect(connection).get_columns("openstack_project_contexts")
            }
            assert "openstack_cloud_endpoints" not in sa.inspect(connection).get_table_names()
    finally:
        engine.dispose()
        get_settings.cache_clear()


def test_billing_rate_plan_migration_backfills_existing_cards_and_assignments(
    tmp_path,
    monkeypatch,
):
    database_path = tmp_path / "billing-rate-plan-cutover.sqlite"
    database_url = f"sqlite:///{database_path}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.delenv("BUCKETREEF_DB_BACKUP_VERIFIED", raising=False)
    get_settings.cache_clear()

    config = _alembic_config()
    engine = sa.create_engine(database_url)
    try:
        command.upgrade(config, "0158_connection_rgw_identity")
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "INSERT INTO storage_endpoints "
                    "(id, name, endpoint_url, provider, is_default, is_editable, created_at, updated_at, "
                    "verify_tls, force_path_style, identity_namespace, ceph_admin_allowed) "
                    "VALUES (41, 'Billing endpoint', 'https://billing.example.test', 'ceph', 0, 1, "
                    "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 1, 0, 'billing-cutover', 0)"
                )
            )
            connection.execute(
                sa.text(
                    "INSERT INTO billing_rate_cards "
                    "(id, name, currency, storage_gb_month_price, effective_from, storage_endpoint_id, "
                    "created_at, updated_at) "
                    "VALUES (51, 'default', 'EUR', 0.020000, '2026-03-01', 41, "
                    "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                )
            )
            connection.execute(
                sa.text(
                    "INSERT INTO billing_assignments "
                    "(id, storage_endpoint_id, rate_card_id, created_at) "
                    "VALUES (61, 41, 51, CURRENT_TIMESTAMP)"
                )
            )

        command.upgrade(config, "0159_billing_rate_card_versions")

        with engine.connect() as connection:
            plan = connection.execute(
                sa.text(
                    "SELECT id, name, storage_endpoint_id FROM billing_rate_plans WHERE name = 'default'"
                )
            ).mappings().one()
            card = connection.execute(
                sa.text(
                    "SELECT rate_plan_id, storage_charge_basis, effective_from, effective_to "
                    "FROM billing_rate_cards WHERE id = 51"
                )
            ).mappings().one()
            assignment = connection.execute(
                sa.text(
                    "SELECT rate_plan_id, effective_from, effective_to "
                    "FROM billing_assignments WHERE id = 61"
                )
            ).mappings().one()

            assert plan["storage_endpoint_id"] == 41
            assert card["rate_plan_id"] == plan["id"]
            assert card["storage_charge_basis"] == "actual_usage"
            assert str(card["effective_from"]) == "2026-03-01"
            assert assignment["rate_plan_id"] == plan["id"]
            assert str(assignment["effective_from"]) == "2026-03-01"
            assert assignment["effective_to"] is None
            assert "ck_billing_rate_cards_storage_charge_basis" in {
                item["name"]
                for item in sa.inspect(connection).get_check_constraints("billing_rate_cards")
            }

        command.downgrade(config, "0158_connection_rgw_identity")
        with engine.connect() as connection:
            restored_card = connection.execute(
                sa.text(
                    "SELECT name, storage_endpoint_id FROM billing_rate_cards WHERE id = 51"
                )
            ).mappings().one()
            restored_assignment = connection.execute(
                sa.text("SELECT rate_card_id FROM billing_assignments WHERE id = 61")
            ).mappings().one()
            assert restored_card == {"name": "default", "storage_endpoint_id": 41}
            assert restored_assignment["rate_card_id"] == 51
            assert "billing_rate_plans" not in sa.inspect(connection).get_table_names()
    finally:
        engine.dispose()
        get_settings.cache_clear()


def test_billing_0216_restore_preserves_history_and_resets_v2_configuration(
    tmp_path,
    monkeypatch,
):
    database_path = tmp_path / "billing-0216-restore.sqlite"
    database_url = f"sqlite:///{database_path}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.delenv("BUCKETREEF_DB_BACKUP_VERIFIED", raising=False)
    get_settings.cache_clear()

    config = _alembic_config()
    engine = sa.create_engine(database_url)
    try:
        command.upgrade(config, "0166_billing_statement_estimation")
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "INSERT INTO storage_endpoints "
                    "(id, name, endpoint_url, provider, is_default, is_editable, created_at, updated_at, "
                    "verify_tls, force_path_style, identity_namespace, ceph_admin_allowed) "
                    "VALUES (91, 'Billing restore endpoint', 'https://restore.example.test', 'ceph', 0, 1, "
                    "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 1, 0, 'billing-restore', 0)"
                )
            )
            connection.execute(
                sa.text(
                    "INSERT INTO billing_usage_daily "
                    "(id, day, storage_endpoint_id, bytes_in, bytes_out, ops_total, source, collected_at) "
                    "VALUES (92, '2026-10-01', 91, 123, 456, 7, 'rgw_admin_usage', CURRENT_TIMESTAMP)"
                )
            )
            connection.execute(
                sa.text(
                    "INSERT INTO billing_storage_daily "
                    "(id, day, storage_endpoint_id, total_bytes, total_objects, source, collected_at, "
                    "quota_size_bytes, quota_state) "
                    "VALUES (93, '2026-10-01', 91, 789, 8, 'rgw_admin_bucket_stats', CURRENT_TIMESTAMP, "
                    "4096, 'valid')"
                )
            )
            connection.execute(
                sa.text(
                    "INSERT INTO billing_rate_plans "
                    "(id, name, storage_endpoint_id, created_at, updated_at) "
                    "VALUES (94, 'v2-plan', 91, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                )
            )
            connection.execute(
                sa.text(
                    "INSERT INTO billing_rate_cards "
                    "(id, currency, storage_gb_month_price, effective_from, rate_plan_id, "
                    "storage_charge_basis, created_at, updated_at) "
                    "VALUES (95, 'EUR', 0.020000, '2026-10-01', 94, 'allocated_quota', "
                    "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                )
            )
            connection.execute(
                sa.text(
                    "INSERT INTO billing_assignments "
                    "(id, storage_endpoint_id, rate_plan_id, effective_from, created_at, updated_at) "
                    "VALUES (96, 91, 94, '2026-10-01', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                )
            )
            connection.execute(
                sa.text(
                    "INSERT INTO billing_entities "
                    "(id, name, subject_type, active, created_at, updated_at) "
                    "VALUES (97, 'V2 entity', 'account', 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                )
            )
            connection.execute(
                sa.text(
                    "INSERT INTO billing_statements "
                    "(id, public_id, billing_entity_id, billing_entity_name, subject_type, period_start, "
                    "period_end, currency, status, member_count, coverage_json, blockers_json, "
                    "storage_charge_bases_json, subtotal, total, source_fingerprint, revision, generated_at, "
                    "created_at, updated_at, estimation_mode) "
                    "VALUES (98, '00000000-0000-0000-0000-000000000098', 97, 'V2 entity', 'account', "
                    "'2026-10-01', '2026-10-31', 'EUR', 'draft', 0, '{}', '[]', '[]', 0, 0, "
                    "'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', 1, "
                    "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 'strict')"
                )
            )
            connection.execute(
                sa.text(
                    "INSERT INTO app_settings (key, payload_json, created_at, updated_at) "
                    "VALUES ('default', :payload_json, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                ),
                {
                    "payload_json": json.dumps(
                        {
                            "general": {"billing_enabled": True},
                            "billing_automation": {"mode": "automatic_draft"},
                            "billing_statement_pdf": {"organization_name": "BucketReef"},
                        }
                    )
                },
            )

        command.upgrade(config, "0275_rgw_resource_descriptions")

        with engine.connect() as connection:
            inspector = sa.inspect(connection)
            table_names = set(inspector.get_table_names())
            assert {
                "billing_rate_plans",
                "billing_entities",
                "billing_entity_groups",
                "billing_statements",
                "billing_statement_lines",
                "billing_automation_runs",
            }.isdisjoint(table_names)

            usage = connection.execute(
                sa.text(
                    "SELECT bytes_in, bytes_out, ops_total FROM cost_usage_daily WHERE id = 92"
                )
            ).mappings().one()
            assert usage == {"bytes_in": 123, "bytes_out": 456, "ops_total": 7}
            storage = connection.execute(
                sa.text(
                    "SELECT total_bytes, total_objects FROM cost_storage_daily WHERE id = 93"
                )
            ).mappings().one()
            assert storage == {"total_bytes": 789, "total_objects": 8}
            storage_columns = {
                column["name"] for column in inspector.get_columns("cost_storage_daily")
            }
            assert "quota_size_bytes" not in storage_columns
            assert "quota_state" not in storage_columns

            assert "billing_usage_daily" not in table_names
            assert "billing_storage_daily" not in table_names
            assert "billing_rate_cards" not in table_names
            assert "billing_assignments" not in table_names
            assert connection.scalar(sa.text("SELECT COUNT(*) FROM cost_models")) == 0
            assert connection.scalar(sa.text("SELECT COUNT(*) FROM cost_endpoint_overrides")) == 0
            app_settings = json.loads(
                connection.scalar(
                    sa.text(
                        "SELECT payload FROM app_settings WHERE key = 'default'"
                    )
                )
            )
            expected_settings = _static_app_settings_payload()
            del expected_settings["general"]["organizations_enabled"]
            del expected_settings["general"]["allow_shared_identity_access"]
            del expected_settings["general"]["allow_public_password_reset_request"]
            expected_settings["manager"]["feature_policies"]["managed_private_connection_provisioning"] = "disabled"
            expected_settings["portal"]["feature_policies"]["browser_access"] = "default_on"
            expected_settings["general"]["cost_enabled"] = True
            expected_settings["general"]["managed_rgw_accounts_enabled"] = True
            expected_settings["general"]["managed_rgw_users_enabled"] = True
            expected_settings["general"]["shared_s3_connections_enabled"] = True
            expected_settings["general"]["private_s3_connections_enabled"] = True
            assert app_settings == expected_settings

        command.downgrade(config, "0166_billing_statement_estimation")
        with engine.connect() as connection:
            inspector = sa.inspect(connection)
            table_names = set(inspector.get_table_names())
            assert "billing_rate_plans" in table_names
            assert "billing_entities" in table_names
            assert "billing_statements" in table_names
            assert "billing_automation_runs" in table_names
            assert connection.scalar(sa.text("SELECT COUNT(*) FROM billing_rate_plans")) == 0
            assert connection.scalar(sa.text("SELECT COUNT(*) FROM billing_rate_cards")) == 0
            assert connection.scalar(sa.text("SELECT COUNT(*) FROM billing_assignments")) == 0
            storage_columns = {
                column["name"] for column in inspector.get_columns("billing_storage_daily")
            }
            assert {"quota_size_bytes", "quota_state"}.issubset(storage_columns)
    finally:
        engine.dispose()
        get_settings.cache_clear()


def test_billing_0216_followup_removes_retired_settings_from_existing_0167_database(
    tmp_path,
    monkeypatch,
):
    database_path = tmp_path / "billing-0216-settings-followup.sqlite"
    database_url = f"sqlite:///{database_path}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.delenv("BUCKETREEF_DB_BACKUP_VERIFIED", raising=False)
    get_settings.cache_clear()

    config = _alembic_config()
    engine = sa.create_engine(database_url)
    try:
        command.upgrade(config, "0167_restore_billing_0216_model")
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "INSERT INTO app_settings (key, payload_json, created_at, updated_at) "
                    "VALUES ('default', :payload_json, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                ),
                {
                    "payload_json": json.dumps(
                        {
                            "general": {"billing_enabled": True},
                            "billing_automation": {"mode": "automatic_draft"},
                            "billing_statement_pdf": {"organization_name": "BucketReef"},
                        }
                    )
                },
            )

        command.upgrade(config, "head")

        with engine.connect() as connection:
            payload = json.loads(
                connection.scalar(
                    sa.text(
                        "SELECT payload FROM app_settings WHERE key = 'default'"
                    )
                )
            )
            expected_settings = _static_app_settings_payload()
            expected_settings["general"]["cost_enabled"] = True
            expected_settings["general"]["managed_rgw_accounts_enabled"] = True
            expected_settings["general"]["managed_rgw_users_enabled"] = True
            expected_settings["general"]["shared_s3_connections_enabled"] = True
            expected_settings["general"]["private_s3_connections_enabled"] = True
            assert payload == expected_settings
            assert connection.scalar(
                sa.text("SELECT version_num FROM alembic_version")
            ) == _EXPECTED_ALEMBIC_HEAD
    finally:
        engine.dispose()
        get_settings.cache_clear()


def test_billing_quota_history_migration_marks_existing_storage_rows_missing(
    tmp_path,
    monkeypatch,
):
    database_path = tmp_path / "billing-quota-history-cutover.sqlite"
    database_url = f"sqlite:///{database_path}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.delenv("BUCKETREEF_DB_BACKUP_VERIFIED", raising=False)
    get_settings.cache_clear()

    config = _alembic_config()
    engine = sa.create_engine(database_url)
    try:
        command.upgrade(config, "0159_billing_rate_card_versions")
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "INSERT INTO storage_endpoints "
                    "(id, name, endpoint_url, provider, is_default, is_editable, created_at, updated_at, "
                    "verify_tls, force_path_style, identity_namespace, ceph_admin_allowed) "
                    "VALUES (71, 'Billing quota endpoint', 'https://quota.example.test', 'ceph', 0, 1, "
                    "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 1, 0, 'billing-quota', 0)"
                )
            )
            connection.execute(
                sa.text(
                    "INSERT INTO billing_storage_daily "
                    "(id, day, storage_endpoint_id, total_bytes, total_objects, source, collected_at) "
                    "VALUES (81, '2026-09-01', 71, 1024, 1, 'rgw_admin_bucket_stats', CURRENT_TIMESTAMP)"
                )
            )

        command.upgrade(config, "0160_billing_storage_quota_history")

        with engine.connect() as connection:
            row = connection.execute(
                sa.text(
                    "SELECT quota_size_bytes, quota_state FROM billing_storage_daily WHERE id = 81"
                )
            ).mappings().one()
            assert row == {"quota_size_bytes": None, "quota_state": "missing"}
            assert "ck_billing_storage_daily_quota_state" in {
                item["name"]
                for item in sa.inspect(connection).get_check_constraints("billing_storage_daily")
            }
    finally:
        engine.dispose()
        get_settings.cache_clear()


@pytest.mark.parametrize(
    "starting_revision",
    [
        "0134_portal_collaborator_delegation",
        "0135_bucket_migration_workflow",
        "0135_browser_presets",
    ],
)
def test_alembic_merge_head_upgrades_from_each_branch(
    tmp_path,
    monkeypatch,
    starting_revision: str,
):
    database_path = tmp_path / f"upgrade-{starting_revision}.sqlite"
    database_url = f"sqlite:///{database_path}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.delenv("BUCKETREEF_DB_BACKUP_VERIFIED", raising=False)
    get_settings.cache_clear()

    config = _alembic_config()
    engine = sa.create_engine(database_url)
    try:
        command.upgrade(config, starting_revision)
        with engine.connect() as connection:
            table_names = set(sa.inspect(connection).get_table_names())
            migration_columns = {
                column["name"]
                for column in sa.inspect(connection).get_columns("bucket_migrations")
            }
            assert ("browser_presets" in table_names) is (
                starting_revision == "0135_browser_presets"
            )
            assert ("workflow_version" in migration_columns) is (
                starting_revision == "0135_bucket_migration_workflow"
            )

        command.upgrade(config, "head")

        with engine.connect() as connection:
            assert connection.scalars(
                sa.text("SELECT version_num FROM alembic_version")
            ).all() == [_EXPECTED_ALEMBIC_HEAD]
            table_names = set(sa.inspect(connection).get_table_names())
            assert "browser_favorites" in table_names
            assert "browser_presets" not in table_names
            head_columns = {
                column["name"]
                for column in sa.inspect(connection).get_columns("bucket_migrations")
            }
            assert "workflow_version" not in head_columns
            assert "archived" in head_columns
            context = MigrationContext.configure(
                connection,
                opts={"compare_type": True},
            )
            assert compare_metadata(context, Base.metadata) == []
    finally:
        engine.dispose()
        get_settings.cache_clear()


def test_canonical_audit_context_migration_backfills_and_drops_legacy_columns(
    tmp_path,
    monkeypatch,
):
    database_path = tmp_path / "audit-context-cutover.sqlite"
    database_url = f"sqlite:///{database_path}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.delenv("BUCKETREEF_DB_BACKUP_VERIFIED", raising=False)
    get_settings.cache_clear()

    config = _alembic_config()
    engine = sa.create_engine(database_url)
    try:
        command.upgrade(config, "0154_bucket_usage_stats_collection_policy")
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "INSERT INTO audit_logs "
                    "(created_at, user_email, user_role, scope, action, account_id, account_name, status) "
                    "VALUES (CURRENT_TIMESTAMP, 'admin@example.test', 'ui_admin', 'admin', "
                    "'legacy-account-event', 42, 'Research', 'success')"
                )
            )
            connection.execute(
                sa.text(
                    "INSERT INTO audit_logs "
                    "(created_at, user_email, user_role, scope, action, account_id, account_name, "
                    "context_kind, context_id, context_name, status) "
                    "VALUES (CURRENT_TIMESTAMP, 'portal@example.test', 'ui_user', 'portal', "
                    "'legacy-portal-event', 43, 'Portal Research', 'account', '43', "
                    "'Portal Research', 'success')"
                )
            )

        command.upgrade(config, "head")

        with engine.connect() as connection:
            columns = {column["name"] for column in sa.inspect(connection).get_columns("audit_logs")}
            assert "account_id" not in columns
            assert "account_name" not in columns
            row = connection.execute(
                sa.text(
                    "SELECT context_kind, context_id, context_name "
                    "FROM audit_logs WHERE action = 'legacy-account-event'"
                )
            ).one()
            assert tuple(row) == ("account", "42", "Research")
            portal_row = connection.execute(
                sa.text(
                    "SELECT context_kind, context_id, context_name "
                    "FROM audit_logs WHERE action = 'legacy-portal-event'"
                )
            ).one()
            assert tuple(portal_row) == ("portal_account", "43", "Portal Research")
    finally:
        engine.dispose()
        get_settings.cache_clear()

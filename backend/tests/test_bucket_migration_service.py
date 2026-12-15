# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations
from app.utils.storage_endpoint_features import parse_features_config

from datetime import datetime, timedelta, timezone
import io
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError
import pytest
import sqlalchemy as sa
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.domain_errors import S3AccountNotFoundError, S3ConnectionNotFoundError, S3UserNotFoundError
from app.db import (
    Base,
    BucketMigration,
    BucketMigrationEvent,
    BucketMigrationItem,
    S3Account,
    S3User,
    StorageEndpoint,
    User,
    UserS3Account,
    UserS3User,
    WebhookDelivery,
)
from app.core.domain_enums import ManagerAccountRole, UserRole
from app.models.bucket_migration import (
    BucketMigrationBucketMapping,
    BucketMigrationCreateRequest,
    BucketMigrationUpdateRequest,
)
from app.models.webhook import WebhookEndpointPayload
from app.services.bucket_migration.persistence_safety import (
    DB_ERROR_MESSAGE_MAX_CHARS,
    DB_EVENT_MESSAGE_MAX_CHARS,
)
from app.services.bucket_migration.execution_object_models import (
    BucketObjectEntry,
    BucketVersionEntry,
    VersionedObjectDetails,
    VersionTimelineDiffKey,
)
from app.services.bucket_migration.diagnostics import (
    MigrationCopyGrantError,
    MigrationObjectTransferError,
    MigrationPolicyApplyError,
    MigrationPrecheckError,
    MigrationRecoveryError,
)
from app.services.bucket_migration.precheck_item_inspection import BucketMigrationItemInspector
from app.services.bucket_migration.precheck import BucketMigrationPrecheckPlanner
from app.services.bucket_migration.precheck_rules import BucketMigrationPrecheckRules
from app.services.bucket_migration.execution_runtime import ResolvedContext
from app.services.bucket_migration.execution_signals import MigrationControlRequested, WorkerLeaseLostError
from app.services.bucket_migration.worker import BucketMigrationWorker
from app.services.bucket_migration_service import BucketMigrationService
from app.services.app_settings_service import bootstrap_app_settings_for_db
from app.services.mappers.bucket_migration import migration_precheck_report_to_view
from app.services.s3_client import S3OperationError
from app.services.s3_execution_context import S3ExecutionContext
from app.services.webhook_catalog import MIGRATION_EVENT_TYPE
from app.services.webhook_service import WebhookQueueError, WebhookService
from tests.storage_endpoint_features import persisted_endpoint_features
from tests.db_transaction_test_utils import fail_next_sqlite_statement_with_busy_snapshot


def _install_in_memory_sync_checkpoints(service, migration, item) -> None:
    migration.id = getattr(migration, "id", None) or 1
    item.id = getattr(item, "id", None) or 1
    item.migration_id = getattr(item, "migration_id", None) or migration.id

    def persist_item_checkpoint(_migration_id, _item_id, mutate):
        mutate(migration, item)
        return migration, item

    def persist_sync_progress_checkpoint(
        _migration_id,
        _item_id,
        *,
        copied_inc=0,
        deleted_inc=0,
    ):
        item.objects_copied = int(item.objects_copied) + int(copied_inc)
        item.objects_deleted = int(item.objects_deleted) + int(deleted_inc)
        timestamp = datetime.now(timezone.utc)
        item.updated_at = timestamp
        migration.updated_at = timestamp
        return migration, item

    service._persist_item_checkpoint = persist_item_checkpoint  # type: ignore[method-assign]
    service._persist_sync_progress_checkpoint = persist_sync_progress_checkpoint  # type: ignore[method-assign]


def _create_user(db_session) -> User:
    user = User(
        email="admin@example.com",
        full_name="Admin",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_SUPERADMIN.value,
    )
    db_session.add(user)
    db_session.flush()
    return user


def _create_account(
    db_session,
    *,
    name: str,
    endpoint_url: str,
    account_id: str,
    rgw_tenant: str = "",
) -> S3Account:
    endpoint = StorageEndpoint(
        name=f"{name}-endpoint",
        endpoint_url=endpoint_url,
        region="us-east-1",
        provider="ceph",
        features=persisted_endpoint_features(),
        is_default=False,
        is_editable=True,
    )
    db_session.add(endpoint)
    db_session.flush()

    account = S3Account(
        name=name,
        rgw_account_id=account_id,
        rgw_tenant=rgw_tenant,
        rgw_user_uid=f"{account_id.lower()}-admin",
        rgw_access_key=f"AKIA-{name}",
        rgw_secret_key=f"SECRET-{name}",
        storage_endpoint_id=endpoint.id,
    )
    account.storage_endpoint = endpoint
    db_session.add(account)
    db_session.flush()
    creator = db_session.scalar(sa.select(User).where(User.email == "admin@example.com"))
    if creator is not None:
        db_session.add(
            UserS3Account(
                user_id=creator.id,
                account_id=account.id,
                manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
                portal_role=None,
            )
        )
    return account


def _create_s3_user(db_session, *, name: str, endpoint: StorageEndpoint, uid: str) -> S3User:
    s3_user = S3User(
        name=name,
        rgw_user_uid=uid,
        email=f"{name}@example.test",
        rgw_access_key=f"AKIA-{name}",
        rgw_secret_key=f"SECRET-{name}",
        storage_endpoint_id=endpoint.id,
    )
    s3_user.storage_endpoint = endpoint
    db_session.add(s3_user)
    db_session.flush()
    creator = db_session.scalar(sa.select(User).where(User.email == "admin@example.com"))
    if creator is not None:
        db_session.add(UserS3User(user_id=creator.id, s3_user_id=s3_user.id))
    return s3_user


def _app_settings_stub(
    *,
    parallelism_default: int = 16,
    parallelism_max: int = 16,
    max_active_per_endpoint: int = 2,
):
    return SimpleNamespace(
        manager=SimpleNamespace(
            bucket_migration_parallelism_default=parallelism_default,
            bucket_migration_parallelism_max=parallelism_max,
            bucket_migration_max_active_per_endpoint=max_active_per_endpoint,
        )
    )


def _bucket_profile_stub(
    bucket_name: str,
    *,
    versioning_status: str | None = None,
    has_noncurrent_versions: bool = False,
    has_delete_markers: bool = False,
    object_lock_enabled: bool = False,
    object_lock_mode: str | None = None,
    object_lock_days: int | None = None,
    object_lock_years: int | None = None,
    encryption_enabled: bool = False,
    encryption_supported: bool = True,
    encryption_algorithms: list[str] | None = None,
    kms_key_ids: list[str] | None = None,
    unsupported_reason: str | None = None,
    unsupported_settings: list[str] | None = None,
) -> dict[str, object]:
    return {
        "bucket_name": bucket_name,
        "versioning": {
            "status": versioning_status,
            "enabled": str(versioning_status or "").strip().lower() == "enabled",
            "suspended": str(versioning_status or "").strip().lower() == "suspended",
        },
        "version_scan": {
            "current_version_count": 1,
            "noncurrent_version_count": 1 if has_noncurrent_versions else 0,
            "delete_marker_count": 1 if has_delete_markers else 0,
            "has_noncurrent_versions": has_noncurrent_versions,
            "has_delete_markers": has_delete_markers,
            "current_version_sample": ["sample-current"],
            "noncurrent_version_sample": ["sample-noncurrent"] if has_noncurrent_versions else [],
            "delete_marker_sample": ["sample-delete-marker"] if has_delete_markers else [],
        },
        "object_lock": {
            "enabled": object_lock_enabled,
            "mode": object_lock_mode,
            "days": object_lock_days,
            "years": object_lock_years,
        },
        "encryption": {
            "enabled": encryption_enabled,
            "supported": encryption_supported,
            "algorithms": encryption_algorithms or (["AES256"] if encryption_enabled and encryption_supported else []),
            "kms_key_ids": kms_key_ids or [],
            "unsupported_reason": unsupported_reason,
            "rule_count": 1 if encryption_enabled else 0,
        },
        "supported_settings": {
            "versioning": str(versioning_status or "").strip().lower() == "enabled",
            "object_lock": object_lock_enabled,
            "encryption": encryption_enabled,
            "public_access_block": False,
            "lifecycle": False,
            "cors": False,
            "tags": False,
            "access_logging": False,
            "bucket_policy": False,
        },
        "feature_availability": {},
        "skipped_features": [],
        "unsupported_settings": list(unsupported_settings or []),
    }


def _current_only_execution_strategy() -> str:
    return "current_only"


def _version_aware_execution_strategy() -> str:
    return "version_aware"


def _version_entry(
    key: str,
    version_id: str,
    *,
    last_modified: datetime | None = None,
    is_delete_marker: bool = False,
    is_latest: bool = True,
    size: int = 1,
    order_index: int = 0,
) -> BucketVersionEntry:
    return BucketVersionEntry(
        key=key,
        version_id=version_id,
        is_delete_marker=is_delete_marker,
        is_latest=is_latest,
        last_modified=last_modified or datetime(2026, 1, 1, tzinfo=timezone.utc),
        size=size,
        etag=None,
        storage_class=None,
        order_index=order_index,
    )


def _version_details(*, size: int = 1, etag: str | None = None) -> VersionedObjectDetails:
    return VersionedObjectDetails(
        size=size,
        etag=etag,
        compare_by="size",
        checksums={},
        content_type=None,
        cache_control=None,
        content_disposition=None,
        content_encoding=None,
        content_language=None,
        expires=None,
        storage_class=None,
        metadata={},
        tags=(),
    )


@pytest.mark.parametrize(
    "source,target,expected_kind,expected_compare_by",
    [
        (
            BucketObjectEntry(key="object", size=1, etag='"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"'),
            BucketObjectEntry(key="object", size=2, etag='"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"'),
            "matched",
            "md5",
        ),
        (
            BucketObjectEntry(key="object", size=7, etag='"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-2"'),
            BucketObjectEntry(key="object", size=8, etag='"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb-2"'),
            "different",
            "size",
        ),
    ],
)
def test_compare_current_object_entries_preserves_etag_fallback(
    db_session,
    source,
    target,
    expected_kind,
    expected_compare_by,
):
    result = BucketMigrationService(db_session)._compare_current_object_entries(source, target)

    assert result.kind == expected_kind
    assert result.compare_by == expected_compare_by
    assert result.key == "object"
    assert result.source_size == source.size
    assert result.target_size == target.size
    assert result.source_etag == source.etag
    assert result.target_etag == target.etag


def test_compare_version_timeline_pair_short_circuits_entry_kind_mismatch(db_session):
    service = BucketMigrationService(db_session)
    service._versioned_object_details = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: pytest.fail(
            "Object details must not be read for an entry-kind mismatch"
        )
    )

    comparison = service._compare_version_timeline_pair(
        object(),
        object(),
        source_bucket="source",
        target_bucket="target",
        key="object.txt",
        source_timeline=[_version_entry("object.txt", "v1", is_delete_marker=True)],
        target_timeline=[_version_entry("object.txt", "v2")],
    )

    assert comparison.equal is False
    assert comparison.first_difference == {
        "key": "object.txt",
        "reason": "entry_kind_mismatch",
        "source_kind": "delete_marker",
        "target_kind": "object",
    }


def test_compare_version_timeline_pair_preserves_size_only_version_ids(db_session):
    service = BucketMigrationService(db_session)
    details = iter([_version_details(size=10), _version_details(size=10)])
    service._versioned_object_details = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: next(details)
    )
    service._compare_versioned_object_details = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: (True, "size", None)
    )

    comparison = service._compare_version_timeline_pair(
        object(),
        object(),
        source_bucket="source",
        target_bucket="target",
        key="object.txt",
        source_timeline=[_version_entry("object.txt", "source-v1")],
        target_timeline=[_version_entry("object.txt", "target-v9")],
    )

    assert comparison.equal is True
    assert comparison.first_difference is None
    assert len(comparison.size_only_pairs) == 1
    pair = comparison.size_only_pairs[0]
    assert (pair.key, pair.source_version_id, pair.target_version_id) == (
        "object.txt",
        "source-v1",
        "target-v9",
    )


def test_compare_version_timeline_pair_preserves_object_mismatch_diagnostic(db_session):
    service = BucketMigrationService(db_session)
    details = iter(
        [
            _version_details(size=10, etag='"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"'),
            _version_details(size=11, etag='"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"'),
        ]
    )
    service._versioned_object_details = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: next(details)
    )
    service._compare_versioned_object_details = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: (False, "md5", "etag_mismatch")
    )

    comparison = service._compare_version_timeline_pair(
        object(),
        object(),
        source_bucket="source",
        target_bucket="target",
        key="object.txt",
        source_timeline=[_version_entry("object.txt", "source-v1")],
        target_timeline=[_version_entry("object.txt", "target-v9")],
    )

    assert comparison.equal is False
    assert comparison.first_difference == {
        "key": "object.txt",
        "reason": "etag_mismatch",
        "compare_by": "md5",
        "source_size": 10,
        "target_size": 11,
        "source_etag": '"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"',
        "target_etag": '"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"',
    }


def _make_bucket_feature_probe_stub(
    *,
    get_bucket_website=None,
    get_bucket_notifications=None,
    get_bucket_replication=None,
    get_policy=None,
):
    website_calls = {"count": 0}
    notification_calls = {"count": 0}
    replication_calls = {"count": 0}
    policy_calls = {"count": 0}

    class _BucketsStub:
        def get_bucket_properties(self, *_args, **_kwargs):
            return SimpleNamespace(versioning_status=None)

        def get_bucket_object_lock(self, *_args, **_kwargs):
            return SimpleNamespace(enabled=False, mode=None, days=None, years=None)

        def get_bucket_encryption(self, *_args, **_kwargs):
            return SimpleNamespace(rules=[])

        def get_policy(self, *_args, **_kwargs):
            policy_calls["count"] += 1
            if get_policy is not None:
                return get_policy()
            return None

        def get_bucket_logging(self, *_args, **_kwargs):
            return SimpleNamespace(enabled=False, target_bucket=None)

        def get_bucket_tags(self, *_args, **_kwargs):
            return []

        def get_lifecycle(self, *_args, **_kwargs):
            return SimpleNamespace(rules=[])

        def get_bucket_cors(self, *_args, **_kwargs):
            return []

        def get_public_access_block(self, *_args, **_kwargs):
            return None

        def get_bucket_website(self, *_args, **_kwargs):
            website_calls["count"] += 1
            if get_bucket_website is not None:
                return get_bucket_website()
            return SimpleNamespace(index_document=None, error_document=None, redirect_all_requests_to=None, routing_rules=[])

        def get_bucket_notifications(self, *_args, **_kwargs):
            notification_calls["count"] += 1
            if get_bucket_notifications is not None:
                return get_bucket_notifications()
            return SimpleNamespace(configuration={})

        def get_bucket_replication(self, *_args, **_kwargs):
            replication_calls["count"] += 1
            if get_bucket_replication is not None:
                return get_bucket_replication()
            return SimpleNamespace(configuration={})

        def get_bucket_acl(self, *_args, **_kwargs):
            return SimpleNamespace(owner=None, grants=[])

    return _BucketsStub(), website_calls, notification_calls, replication_calls, policy_calls


def test_create_migration_creates_items_and_defaults(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        mode="pre_sync",
        copy_bucket_settings=True,
        auto_grant_source_read_for_copy=False,
        buckets=[
            BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="mig-bucket-a"),
            BucketMigrationBucketMapping(source_bucket="bucket-b", target_bucket="custom-b"),
        ],
    )

    migration = service.create_migration(payload, user)

    assert migration.status == "draft"
    assert len(migration.items) == 2
    assert migration.mode == "pre_sync"
    assert migration.lock_target_writes is True
    assert migration.strong_integrity_check is False
    assert migration.use_same_endpoint_copy is False
    assert migration.auto_grant_source_read_for_copy is False
    by_source = {item.source_bucket: item for item in migration.items}
    assert by_source["bucket-a"].target_bucket == "mig-bucket-a"
    assert by_source["bucket-b"].target_bucket == "custom-b"


def test_create_migration_retries_sqlite_busy(db_session):
    user = _create_user(db_session)
    source = _create_account(
        db_session,
        name="source-busy-create",
        endpoint_url="https://source.example.test",
        account_id="RGW001",
    )
    target = _create_account(
        db_session,
        name="target-busy-create",
        endpoint_url="https://target.example.test",
        account_id="RGW002",
    )
    db_session.commit()

    service = BucketMigrationService(db_session)
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        mode="one_shot",
        buckets=[
            BucketMigrationBucketMapping(
                source_bucket="bucket-busy-create",
                target_bucket="bucket-busy-create-dst",
            )
        ],
    )
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "INSERT INTO bucket_migrations",
    ) as statements:
        migration = service.create_migration(payload, user)

    assert len(statements) >= 2
    assert migration.status == "draft"
    assert len(migration.items) == 1
    assert db_session.scalar(sa.select(sa.func.count()).select_from(BucketMigration)) == 1
    assert db_session.scalar(sa.select(sa.func.count()).select_from(BucketMigrationItem)) == 1
    assert db_session.scalar(sa.select(sa.func.count()).select_from(BucketMigrationEvent)) == 1


@pytest.mark.parametrize(
    ("context_id", "error_type"),
    [
        ("conn-999999", S3ConnectionNotFoundError),
        ("s3u-999999", S3UserNotFoundError),
        ("999999", S3AccountNotFoundError),
    ],
)
def test_migration_context_resolution_types_missing_resources(db_session, context_id, error_type):
    service = BucketMigrationService(db_session)

    with pytest.raises(error_type):
        service._context_to_execution_context(context_id)


def test_migration_context_resolution_normalizes_whitespace(db_session):
    _create_user(db_session)
    account = _create_account(
        db_session,
        name="source",
        endpoint_url="https://source.example.test",
        account_id="RGW001",
    )
    db_session.commit()

    service = BucketMigrationService(db_session)

    context = service._context_to_execution_context(f"  {account.id}  ")

    assert context.context_kind == "account"
    assert context.context_id == str(account.id)
    assert context.name == account.name
    assert context.rgw_account_id == account.rgw_account_id
    assert context.rgw_user_uid == account.rgw_user_uid
    assert context.storage_endpoint_id == account.storage_endpoint_id
    assert context.storage_endpoint == account.storage_endpoint
    assert context.effective_rgw_credentials() == account.effective_rgw_credentials()


def test_list_migrations_normalizes_context_filter(db_session):
    user = _create_user(db_session)
    source = _create_account(
        db_session,
        name="source",
        endpoint_url="https://source.example.test",
        account_id="RGW001",
    )
    target = _create_account(
        db_session,
        name="target",
        endpoint_url="https://target.example.test",
        account_id="RGW002",
    )
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            buckets=[
                BucketMigrationBucketMapping(
                    source_bucket="bucket-a",
                    target_bucket="bucket-a-dst",
                )
            ],
        ),
        user,
    )

    assert service.list_migrations(context_id=f"  {source.id}  ") == [
        (migration, {"total_items": 1, "completed_items": 0, "failed_items": 0, "canceled_items": 0, "awaiting_items": 0}),
    ]


def test_migration_endpoint_capacity_key_normalizes_context_id(db_session):
    _create_user(db_session)
    account = _create_account(
        db_session,
        name="source",
        endpoint_url="https://source.example.test",
        account_id="RGW001",
    )
    db_session.commit()

    service = BucketMigrationService(db_session)
    cache: dict[str, str] = {}

    assert service._context_endpoint_capacity_key(
        f"  {account.id}  ", cache=cache
    ) == "endpoint:https://source.example.test"
    assert list(cache) == [str(account.id)]


def test_migration_service_normalizes_authorized_context_sets(db_session):
    service = BucketMigrationService(
        db_session,
        authorized_context_ids={" 10 ", " ", "conn-7"},
        admin_account_context_ids={" 10 ", " 20 ", " "},
    )

    assert service._authorized_context_ids == {"10", "conn-7"}
    assert service._admin_account_context_ids == {"10", "20"}
    assert service._is_context_authorized(" 10 ") is True
    assert service._is_account_context_id(" 10 ") is True
    service._assert_cross_account_admin_contexts(" 10 ", " 20 ")


def test_create_migration_uses_admin_default_parallelism(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
    )

    with patch(
        "app.services.bucket_migration.execution_context.load_app_settings_for_db",
        return_value=_app_settings_stub(parallelism_default=7, parallelism_max=12),
    ):
        migration = service.create_migration(payload, user)

    assert migration.parallelism_max == 7
    assert migration.use_same_endpoint_copy is False
    assert migration.auto_grant_source_read_for_copy is False


def test_migration_runtime_limits_propagate_app_settings_errors(db_session):
    service = BucketMigrationService(db_session)

    with patch(
        "app.services.bucket_migration.execution_context.load_app_settings_for_db",
        side_effect=RuntimeError("settings unavailable"),
    ):
        with pytest.raises(RuntimeError, match="settings unavailable"):
            service._load_runtime_limits()


def test_create_migration_does_not_implicitly_grant_source_read(db_session):
    user = _create_user(db_session)
    endpoint = "https://same.example.test"
    source = _create_account(db_session, name="source", endpoint_url=endpoint, account_id="RGW001")
    target = S3Account(
        name="target",
        rgw_account_id="RGW002",
        rgw_user_uid="rgw002-admin",
        rgw_access_key="AKIA-target",
        rgw_secret_key="SECRET-target",
        storage_endpoint_id=source.storage_endpoint_id,
    )
    target.storage_endpoint = source.storage_endpoint
    db_session.add(target)
    db_session.flush()
    db_session.commit()

    service = BucketMigrationService(db_session)
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        use_same_endpoint_copy=True,
        buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-copy")],
    )

    migration = service.create_migration(payload, user)

    assert migration.use_same_endpoint_copy is True
    assert migration.auto_grant_source_read_for_copy is False


def test_create_migration_rejects_cross_account_when_admin_scope_missing_on_one_side(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(
        db_session,
        admin_account_context_ids={str(source.id)},
    )
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-copy")],
    )

    try:
        service.create_migration(payload, user)
        assert False, "Expected create_migration to reject cross-account migration without admin scope on both accounts"
    except PermissionError as exc:
        assert "admin access on both source and target account contexts" in str(exc).lower()


def test_create_migration_accepts_cross_account_when_admin_scope_present_on_both_sides(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(
        db_session,
        admin_account_context_ids={str(source.id), str(target.id)},
    )
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-copy")],
    )

    migration = service.create_migration(payload, user)
    assert migration.id is not None


def test_create_migration_rejects_same_endpoint_copy_for_cross_endpoint_contexts(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        use_same_endpoint_copy=True,
        buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-copy")],
    )

    try:
        service.create_migration(payload, user)
        assert False, "Expected create_migration to reject same-endpoint copy across different endpoints"
    except ValueError as exc:
        assert "x-amz-copy-source can only be enabled" in str(exc)


def test_create_migration_rejects_auto_grant_when_same_endpoint_copy_disabled(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        use_same_endpoint_copy=False,
        auto_grant_source_read_for_copy=True,
        buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-copy")],
    )

    try:
        service.create_migration(payload, user)
        assert False, "Expected create_migration to reject auto-grant without same-endpoint copy"
    except ValueError as exc:
        assert "auto_grant_source_read_for_copy cannot be enabled" in str(exc)


def test_create_migration_clamps_requested_parallelism_to_admin_max(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        parallelism_max=42,
        buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
    )

    with patch(
        "app.services.bucket_migration.execution_context.load_app_settings_for_db",
        return_value=_app_settings_stub(parallelism_default=7, parallelism_max=10),
    ):
        migration = service.create_migration(payload, user)

    assert migration.parallelism_max == 10
    created_event = next(event for event in migration.events if event.message == "Migration created.")
    assert created_event.event_metadata["parallelism_max"] == 10


def test_update_draft_migration_replaces_configuration_and_resets_precheck(db_session, monkeypatch):
    import ipaddress
    monkeypatch.setattr("app.utils.network_targets.resolve_hostname_ips", lambda host: {ipaddress.IPv4Address("8.8.8.8")})
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    target_alt = _create_account(db_session, name="target-alt", endpoint_url="https://target-alt.example.test", account_id="RGW003")
    db_session.commit()

    service = BucketMigrationService(db_session)
    created = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            mode="pre_sync",
            copy_bucket_settings=True,
            strong_integrity_check=True,
            lock_target_writes=True,
            auto_grant_source_read_for_copy=False,
            buckets=[
                BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="legacy-bucket-a"),
                BucketMigrationBucketMapping(source_bucket="bucket-b", target_bucket="legacy-bucket-b"),
            ],
        ),
        user,
    )
    created.preparation_status = "blocked"
    created.precheck_report = '{"status":"failed"}'
    created.precheck_checked_at = created.created_at
    first_item = created.items[0]
    first_item.status = "failed"
    first_item.step = "verify"
    first_item.objects_copied = 12
    first_item.source_count = 42
    first_item.target_count = 11
    first_item.error_message = "some previous error"
    db_session.commit()

    updated = service.update_draft_migration(
        created.id,
        BucketMigrationUpdateRequest(
            configuration_revision=1,
            source_context_id=str(source.id),
            target_context_id=str(target_alt.id),
            mode="one_shot",
            copy_bucket_settings=False,
            lock_target_writes=False,
            use_same_endpoint_copy=False,
            auto_grant_source_read_for_copy=False,
            buckets=[
                BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="new-bucket-a"),
                BucketMigrationBucketMapping(source_bucket="bucket-c", target_bucket="custom-c"),
            ],
        ),
    )

    assert updated.id == created.id
    assert updated.target_context_id == str(target_alt.id)
    assert updated.mode == "one_shot"
    assert updated.copy_bucket_settings is False
    assert updated.strong_integrity_check is False
    assert updated.lock_target_writes is False
    assert updated.use_same_endpoint_copy is False
    assert updated.auto_grant_source_read_for_copy is False
    assert updated.status == "draft"
    assert updated.preparation_status == "stale"
    assert updated.precheck_report is None
    assert updated.precheck_checked_at is None
    assert service.list_migrations() == [
        (updated, {"total_items": 2, "completed_items": 0, "failed_items": 0, "canceled_items": 0, "awaiting_items": 0}),
    ]

    by_source = {item.source_bucket: item for item in updated.items}
    assert set(by_source.keys()) == {"bucket-a", "bucket-c"}
    assert by_source["bucket-a"].target_bucket == "new-bucket-a"
    assert by_source["bucket-c"].target_bucket == "custom-c"
    assert all(item.status == "pending" for item in by_source.values())
    assert all(item.step == "create_bucket" for item in by_source.values())
    assert all(item.objects_copied == 0 for item in by_source.values())
    assert all(item.objects_deleted == 0 for item in by_source.values())
    assert all(item.error_message is None for item in by_source.values())
    assert all(item.source_snapshot is None for item in by_source.values())
    assert all(item.execution_strategy is None for item in by_source.values())
    event = next(event for event in updated.events if event.message == "Migration configuration updated.")
    assert event.event_metadata == {
        "source_context_id": updated.source_context_id,
        "target_context_id": updated.target_context_id,
        "mode": updated.mode,
        "copy_bucket_settings": updated.copy_bucket_settings,
        "strong_integrity_check": updated.strong_integrity_check,
        "lock_target_writes": updated.lock_target_writes,
        "use_same_endpoint_copy": updated.use_same_endpoint_copy,
        "auto_grant_source_read_for_copy": updated.auto_grant_source_read_for_copy,
        "parallelism_max": updated.parallelism_max,
        "items": len(updated.items),
    }


def test_update_draft_migration_retries_sqlite_busy(db_session):
    user = _create_user(db_session)
    source = _create_account(
        db_session,
        name="source-busy-update",
        endpoint_url="https://source.example.test",
        account_id="RGW001",
    )
    target = _create_account(
        db_session,
        name="target-busy-update",
        endpoint_url="https://target.example.test",
        account_id="RGW002",
    )
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            mode="one_shot",
            buckets=[
                BucketMigrationBucketMapping(
                    source_bucket="bucket-busy-update",
                    target_bucket="bucket-busy-update-dst",
                )
            ],
        ),
        user,
    )
    migration_id = int(migration.id)

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migrations",
    ) as statements:
        updated = service.update_draft_migration(
            migration_id,
            BucketMigrationUpdateRequest(
                configuration_revision=1,
                source_context_id=str(source.id),
                target_context_id=str(target.id),
                mode="one_shot",
                buckets=[
                    BucketMigrationBucketMapping(
                        source_bucket="bucket-busy-update",
                        target_bucket="bucket-busy-update-new",
                    )
                ],
            ),
        )

    assert len(statements) >= 2
    assert updated.configuration_revision == 2
    assert updated.items[0].target_bucket == "bucket-busy-update-new"
    events = db_session.scalars(
        sa.select(BucketMigrationEvent).where(
            BucketMigrationEvent.migration_id == migration_id,
            BucketMigrationEvent.message == "Migration configuration updated.",
        )
    ).all()
    assert len(events) == 1


def test_update_draft_migration_rejects_cross_account_when_admin_scope_missing_on_one_side(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    creator_service = BucketMigrationService(db_session)
    migration = creator_service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )

    service = BucketMigrationService(
        db_session,
        admin_account_context_ids={str(source.id)},
    )
    try:
        service.update_draft_migration(
            migration.id,
            BucketMigrationUpdateRequest(
                configuration_revision=1,
                source_context_id=str(source.id),
                target_context_id=str(target.id),
                buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-copy")],
            ),
        )
        assert False, "Expected update_draft_migration to reject cross-account migration without admin scope on both accounts"
    except PermissionError as exc:
        assert "admin access on both source and target account contexts" in str(exc).lower()


def test_update_draft_migration_rejects_non_draft_status(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )
    migration.status = "queued"
    db_session.commit()

    try:
        service.update_draft_migration(
            migration.id,
            BucketMigrationUpdateRequest(
                configuration_revision=1,
                source_context_id=str(source.id),
                target_context_id=str(target.id),
                buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="new-bucket-a")],
            ),
        )
        assert False, "Expected update_draft_migration to fail for non-draft migrations"
    except ValueError as exc:
        assert "Only draft migrations can be updated" in str(exc)


def test_update_draft_migration_rejects_same_endpoint_copy_for_cross_endpoint_contexts(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-copy")],
        ),
        user,
    )

    try:
        service.update_draft_migration(
            migration.id,
            BucketMigrationUpdateRequest(
                configuration_revision=1,
                source_context_id=str(source.id),
                target_context_id=str(target.id),
                use_same_endpoint_copy=True,
                buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-copy")],
            ),
        )
        assert False, "Expected update_draft_migration to reject same-endpoint copy across different endpoints"
    except ValueError as exc:
        assert "x-amz-copy-source can only be enabled" in str(exc)


def test_update_draft_migration_rejects_auto_grant_when_same_endpoint_copy_disabled(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-copy")],
        ),
        user,
    )

    try:
        service.update_draft_migration(
            migration.id,
            BucketMigrationUpdateRequest(
                configuration_revision=1,
                source_context_id=str(source.id),
                target_context_id=str(target.id),
                use_same_endpoint_copy=False,
                auto_grant_source_read_for_copy=True,
                buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-copy")],
            ),
        )
        assert False, "Expected update_draft_migration to reject auto-grant without same-endpoint copy"
    except ValueError as exc:
        assert "auto_grant_source_read_for_copy cannot be enabled" in str(exc)


def test_continue_after_presync_moves_items_to_cutover_step(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    service._revalidate_transfer_preconditions = lambda *_args, **_kwargs: None
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        mode="pre_sync",
        buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
    )
    migration = service.create_migration(payload, user)

    migration.status = "awaiting_cutover"
    migration.items[0].status = "awaiting_cutover"
    migration.items[0].step = "awaiting_cutover"
    db_session.commit()

    updated = service.continue_after_presync(migration.id, confirmed=True)

    assert updated.status == "queued"
    assert updated.items[0].status == "pending"
    assert updated.items[0].step == "apply_read_only"


def test_claim_next_runnable_migration_assigns_exclusive_lease(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        mode="one_shot",
        buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
    )
    migration = service.create_migration(payload, user)
    migration.status = "queued"
    db_session.commit()

    claimed_by_worker_1 = service.claim_next_runnable_migration_id(worker_id="worker-1", lease_seconds=120)
    claimed_by_worker_2 = service.claim_next_runnable_migration_id(worker_id="worker-2", lease_seconds=120)

    db_session.refresh(migration)
    assert claimed_by_worker_1 == migration.id
    assert claimed_by_worker_2 is None
    assert migration.worker_lease_owner == "worker-1"
    assert migration.worker_lease_until is not None


def test_claim_next_runnable_migration_retries_sqlite_busy_snapshot(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            mode="one_shot",
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )
    migration.status = "queued"
    db_session.commit()

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session, "UPDATE bucket_migrations"
    ) as statements:
        claimed = service.claim_next_runnable_migration_id(
            worker_id="worker-1", lease_seconds=120
        )

    db_session.expire_all()
    persisted = service.get_migration(migration.id)
    assert claimed == migration.id
    assert persisted.worker_lease_owner == "worker-1"
    assert len(statements) >= 2


def test_migration_lease_renew_and_release_retry_sqlite_busy_snapshot(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            mode="one_shot",
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )
    migration.status = "queued"
    migration.worker_lease_owner = "worker-1"
    migration.worker_lease_until = datetime.now(timezone.utc) + timedelta(seconds=60)
    db_session.commit()

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session, "UPDATE bucket_migrations"
    ) as renew_statements:
        assert service._renew_migration_lease(
            migration.id, worker_id="worker-1", lease_seconds=120
        )

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session, "UPDATE bucket_migrations"
    ) as release_statements:
        service._release_migration_lease(migration.id, worker_id="worker-1")

    db_session.expire_all()
    persisted = service.get_migration(migration.id)
    assert persisted.worker_lease_owner is None
    assert persisted.worker_lease_until is None
    assert len(renew_statements) >= 2
    assert len(release_statements) >= 2


def test_claim_next_runnable_migration_reclaims_expired_lease(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        mode="one_shot",
        buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
    )
    migration = service.create_migration(payload, user)
    migration.status = "queued"
    db_session.commit()

    first_claim = service.claim_next_runnable_migration_id(worker_id="worker-1", lease_seconds=120)
    assert first_claim == migration.id
    db_session.refresh(migration)
    assert migration.worker_lease_until is not None
    migration.worker_lease_until = migration.worker_lease_until - timedelta(minutes=10)
    db_session.commit()

    second_claim = service.claim_next_runnable_migration_id(worker_id="worker-2", lease_seconds=120)
    db_session.refresh(migration)
    assert second_claim == migration.id
    assert migration.worker_lease_owner == "worker-2"


@pytest.mark.parametrize(
    ("work_state", "claim_method"),
    [
        ({"status": "queued"}, "claim_next_runnable_migration_id"),
        ({"status": "draft", "preparation_status": "checking"}, "claim_next_preparation_id"),
        ({"status": "completed", "maintenance_status": "queued"}, "claim_next_runnable_migration_id"),
    ],
)
def test_expired_migration_lease_cannot_be_renewed_or_used_to_persist(db_session, work_state, claim_method):
    migration = BucketMigration(
        source_context_id="1",
        target_context_id="2",
        worker_lease_owner="expired-worker",
        worker_lease_until=datetime.now(timezone.utc) + timedelta(minutes=5),
        **work_state,
    )
    migration.items = [BucketMigrationItem(source_bucket="source", target_bucket="target")]
    db_session.add(migration)
    db_session.commit()
    migration_id = migration.id
    item_id = migration.items[0].id
    service = BucketMigrationService(db_session)
    service._bind_workflow_lease(migration_id, "expired-worker")
    migration.worker_lease_until = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.commit()

    assert not service._renew_migration_lease(migration_id, worker_id="expired-worker", lease_seconds=60)
    assert service._control_state(migration_id, worker_id="expired-worker") == "lost_lease"
    service.fail_migration_fatal(migration_id, error=RuntimeError("late failure"), worker_id="expired-worker")
    with pytest.raises(WorkerLeaseLostError):
        service._persist_migration_checkpoint(migration_id, lambda row: setattr(row, "status", "failed"))

    replacement = BucketMigrationService(db_session)
    assert getattr(replacement, claim_method)(worker_id="replacement", lease_seconds=60) == migration_id
    assert replacement._renew_migration_lease(migration_id, worker_id="replacement", lease_seconds=60)

    with pytest.raises(WorkerLeaseLostError):
        service._persist_item_checkpoint(
            migration_id, item_id, lambda _migration, item: setattr(item, "status", "failed")
        )
    with pytest.raises(WorkerLeaseLostError):
        service._persist_migration_checkpoint(migration_id, lambda row: setattr(row, "status", "failed"))
    db_session.refresh(migration)
    assert migration.worker_lease_owner == "replacement"
    assert all(getattr(migration, field) == value for field, value in work_state.items())
    assert db_session.get(BucketMigrationItem, item_id).status == "pending"


def test_claim_next_runnable_migration_respects_max_active_per_endpoint(db_session):
    user = _create_user(db_session)
    source_a = _create_account(db_session, name="source-a", endpoint_url="https://shared.example.test", account_id="RGW001")
    source_b_user = _create_s3_user(
        db_session,
        name="source-b-user",
        endpoint=source_a.storage_endpoint,
        uid="source-b-uid",
    )
    source_c = _create_account(db_session, name="source-c", endpoint_url="https://source-c.example.test", account_id="RGW003")
    target_a = _create_account(db_session, name="target-a", endpoint_url="https://target-a.example.test", account_id="RGW101")
    target_b = _create_account(db_session, name="target-b", endpoint_url="https://target-b.example.test", account_id="RGW102")
    target_c = _create_account(db_session, name="target-c", endpoint_url="https://target-c.example.test", account_id="RGW103")
    db_session.commit()

    service = BucketMigrationService(db_session)

    migration_a = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source_a.id),
            target_context_id=str(target_a.id),
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )
    migration_b = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=f"s3u-{source_b_user.id}",
            target_context_id=str(target_b.id),
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-b", target_bucket="bucket-b-dst")],
        ),
        user,
    )
    migration_c = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source_c.id),
            target_context_id=str(target_c.id),
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-c", target_bucket="bucket-c-dst")],
        ),
        user,
    )
    for migration in (migration_a, migration_b, migration_c):
        migration.status = "queued"
    db_session.commit()

    with patch(
        "app.services.bucket_migration.execution_context.load_app_settings_for_db",
        return_value=_app_settings_stub(max_active_per_endpoint=1),
    ):
        first_claim = service.claim_next_runnable_migration_id(worker_id="worker-1", lease_seconds=120)
        second_claim = service.claim_next_runnable_migration_id(worker_id="worker-2", lease_seconds=120)

    assert first_claim == migration_a.id
    assert second_claim == migration_c.id


def test_claim_next_runnable_migration_rechecks_endpoint_limit_after_claim(db_session):
    user = _create_user(db_session)
    source_a = _create_account(db_session, name="source-a", endpoint_url="https://shared.example.test", account_id="RGW001")
    source_b_user = _create_s3_user(
        db_session,
        name="source-b-user",
        endpoint=source_a.storage_endpoint,
        uid="source-b-uid",
    )
    target_a = _create_account(db_session, name="target-a", endpoint_url="https://target-a.example.test", account_id="RGW101")
    target_b = _create_account(db_session, name="target-b", endpoint_url="https://target-b.example.test", account_id="RGW102")
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration_a = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source_a.id),
            target_context_id=str(target_a.id),
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )
    migration_b = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=f"s3u-{source_b_user.id}",
            target_context_id=str(target_b.id),
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-b", target_bucket="bucket-b-dst")],
        ),
        user,
    )
    for migration in (migration_a, migration_b):
        migration.status = "queued"
    db_session.commit()

    test_session_factory = sessionmaker(autocommit=False, autoflush=False, bind=db_session.get_bind())
    with test_session_factory() as db_worker_1, test_session_factory() as db_worker_2:
        service_worker_1 = BucketMigrationService(db_worker_1)
        service_worker_2 = BucketMigrationService(db_worker_2)
        with patch(
            "app.services.bucket_migration.execution_context.load_app_settings_for_db",
            return_value=_app_settings_stub(max_active_per_endpoint=1),
        ):
            with patch.object(service_worker_1, "_active_endpoint_usage", return_value={}), patch.object(
                service_worker_2, "_active_endpoint_usage", return_value={}
            ):
                first_claim = service_worker_1.claim_next_runnable_migration_id(worker_id="worker-1", lease_seconds=120)
                second_claim = service_worker_2.claim_next_runnable_migration_id(worker_id="worker-2", lease_seconds=120)

    db_session.refresh(migration_a)
    db_session.refresh(migration_b)

    assert first_claim == migration_a.id
    assert second_claim is None
    assert migration_a.worker_lease_owner == "worker-1"
    assert migration_b.worker_lease_owner is None


def test_create_migration_rejects_same_bucket_name_on_same_endpoint(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://same.example.test", account_id="RGW001")
    target_user = _create_s3_user(db_session, name="target-user", endpoint=source.storage_endpoint, uid="target-user-uid")
    db_session.commit()

    service = BucketMigrationService(db_session)
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=f"s3u-{target_user.id}",
        mode="one_shot",
        buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a")],
    )

    try:
        service.create_migration(payload, user)
        assert False, "Expected create_migration to fail for same-bucket mapping on same endpoint"
    except ValueError as exc:
        assert "target bucket must differ from source bucket" in str(exc)


def test_apply_read_only_policy_uses_supported_actions_and_tenant_resource_arns(db_session):
    source = _create_account(
        db_session,
        name="source",
        endpoint_url="https://source.example.test",
        account_id="RGW001",
        rgw_tenant="source-tenant",
    )
    db_session.commit()

    captured: dict[str, object] = {}

    class _BucketsStub:
        def get_policy(self, *_args, **_kwargs):
            return None

        def put_policy(self, _bucket_name, _account, policy):
            captured["policy"] = policy

    service = BucketMigrationService(db_session)
    service._configuration = _BucketsStub()  # type: ignore[assignment]

    migration = BucketMigration(source_context_id="source", target_context_id="target")
    item = BucketMigrationItem(source_bucket="bucket-a", target_bucket="bucket-b")
    _install_in_memory_sync_checkpoints(service, migration, item)
    service._apply_read_only_policy(source, "bucket-a", item)

    statement = (captured["policy"] or {}).get("Statement", [])[0]
    actions = statement.get("Action", [])
    assert statement.get("Resource") == [
        "arn:aws:s3::source-tenant:bucket-a/*",
        "arn:aws:s3::source-tenant:bucket-a",
    ]
    assert "s3:PutObject" in actions
    assert "s3:DeleteObject" in actions
    assert "s3:AbortMultipartUpload" in actions
    assert "s3:DeleteBucket" in actions
    assert "s3:Put*" not in actions
    assert "s3:Delete*" not in actions
    assert "s3:ObjectOwnerOverrideToBucketOwner" not in actions


def test_set_managed_block_policy_can_keep_put_block_without_delete_deny(db_session):
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    db_session.commit()

    captured: dict[str, object] = {}

    class _BucketsStub:
        def get_policy(self, *_args, **_kwargs):
            return None

        def put_policy(self, _bucket_name, _account, policy):
            captured["policy"] = policy

    service = BucketMigrationService(db_session)
    service._configuration = _BucketsStub()  # type: ignore[assignment]

    service._set_managed_block_policy("bucket-a", source, deny_delete=False)

    statement = (captured["policy"] or {}).get("Statement", [])[0]
    actions = statement.get("Action", [])
    assert "s3:PutObject" in actions
    assert "s3:AbortMultipartUpload" in actions
    assert "s3:DeleteObject" not in actions
    assert "s3:DeleteBucket" not in actions


def test_apply_target_write_lock_policy_uses_migration_user_agent_condition_and_tenant_arns(db_session):
    target = _create_account(
        db_session,
        name="target",
        endpoint_url="https://target.example.test",
        account_id="RGW002",
        rgw_tenant="target-tenant",
    )
    db_session.commit()

    captured: dict[str, object] = {}

    class _BucketsStub:
        def get_policy(self, *_args, **_kwargs):
            return None

        def put_policy(self, _bucket_name, _account, policy):
            captured["policy"] = policy

    service = BucketMigrationService(db_session)
    service._configuration = _BucketsStub()  # type: ignore[assignment]

    migration = BucketMigration(source_context_id="source", target_context_id="target")
    item = BucketMigrationItem(source_bucket="bucket-a", target_bucket="bucket-b")
    _install_in_memory_sync_checkpoints(service, migration, item)
    service._apply_target_write_lock_policy(
        SimpleNamespace(execution_context=target),
        "bucket-a",
        item,
    )

    statement = (captured["policy"] or {}).get("Statement", [])[0]
    actions = statement.get("Action", [])
    condition = statement.get("Condition", {})
    user_agent_cond = condition.get("StringNotLike", {}).get("aws:UserAgent")

    assert statement.get("Sid") == "BucketReefMigrationTargetWriteLockDeny"
    assert statement.get("Resource") == [
        "arn:aws:s3::target-tenant:bucket-a",
        "arn:aws:s3::target-tenant:bucket-a/*",
    ]
    assert "s3:PutObject" in actions
    assert "s3:DeleteObject" in actions
    assert isinstance(user_agent_cond, str)
    assert "bucketreef-migration-worker" in user_agent_cond


@pytest.mark.parametrize(
    ("method_name", "message"),
    [
        ("_apply_read_only_policy", "Source read-only protection requires a persisted migration item"),
        ("_apply_target_write_lock_policy", "Target write lock requires a persisted migration item"),
    ],
)
def test_policy_protection_requires_persisted_item_before_remote_io(
    db_session,
    method_name,
    message,
):
    service = BucketMigrationService(db_session)
    service._configuration = SimpleNamespace(get_policy=Mock())  # type: ignore[assignment]
    item = BucketMigrationItem(source_bucket="source", target_bucket="target")

    method = getattr(service, method_name)
    if method_name == "_apply_read_only_policy":
        args = (object(), "source", item)
    else:
        args = (SimpleNamespace(execution_context=object()), "target", item)

    with pytest.raises(RuntimeError, match=message):
        method(*args)

    service._configuration.get_policy.assert_not_called()


def test_build_source_copy_grant_policy_uses_target_principal(db_session):
    service = BucketMigrationService(db_session)
    policy = service._build_source_copy_grant_policy(
        "bucket-a",
        None,
        principal="arn:aws:iam:::user/target-user",
        rgw_tenant="source-tenant",
    )

    statement = (policy.get("Statement") or [])[0]
    assert statement.get("Sid") == "BucketReefMigrationSourceCopyGrantAllow"
    assert statement.get("Effect") == "Allow"
    assert statement.get("Principal", {}).get("AWS") == "arn:aws:iam:::user/target-user"
    assert statement.get("Resource") == ["arn:aws:s3::source-tenant:bucket-a/*"]
    actions = statement.get("Action", [])
    assert "s3:GetObject" in actions
    assert "s3:GetObjectVersion" in actions


def test_select_source_copy_grant_uses_source_tenant_arn(db_session):
    service = BucketMigrationService(db_session)
    service._configuration = SimpleNamespace(put_policy=Mock())  # type: ignore[assignment]
    service._assert_workflow_lease = Mock()  # type: ignore[method-assign]
    principal = "arn:aws:iam:::user/target-user"

    selected, error = service._select_source_copy_grant_principal(
        Mock(),
        [principal],
        source_bucket="bucket-a",
        source_execution_context=SimpleNamespace(rgw_tenant="source-tenant"),
        backup_policy=None,
        sample_key=None,
        sample_version_id=None,
    )

    assert selected == principal
    assert error is None
    policy = service._configuration.put_policy.call_args.args[2]
    assert policy["Statement"][0]["Resource"] == [
        "arn:aws:s3::source-tenant:bucket-a/*"
    ]


def test_policy_builders_replace_managed_statements_and_preserve_external_rules(db_session):
    service = BucketMigrationService(db_session)
    external_statement = {
        "Sid": "ExternalBucketRule",
        "Effect": "Allow",
        "Action": ["s3:GetObject"],
        "Resource": ["arn:aws:s3:::bucket-a/*"],
    }
    builders = (
        (
            "BucketReefMigrationSourceCopyGrantAllow",
            lambda policy: service._build_source_copy_grant_policy(
                "bucket-a",
                policy,
                principal="arn:aws:iam:::user/target-user",
            ),
        ),
        (
            "BucketReefMigrationReadOnlyDeny",
            lambda policy: service._build_read_only_policy("bucket-a", policy),
        ),
        (
            "BucketReefMigrationTargetWriteLockDeny",
            lambda policy: service._build_target_write_lock_policy("bucket-a", policy),
        ),
    )

    for managed_sid, build_policy in builders:
        existing_policy = {
            "Statement": [
                external_statement,
                {"Sid": managed_sid, "Effect": "Allow"},
                {"Sid": managed_sid, "Effect": "Deny"},
            ]
        }

        policy = build_policy(existing_policy)
        statements = policy["Statement"]

        assert statements.count(external_statement) == 1
        assert sum(statement.get("Sid") == managed_sid for statement in statements) == 1
        assert len(existing_policy["Statement"]) == 3


def test_migration_bucket_policy_builders_keep_default_tenant_arns(db_session):
    service = BucketMigrationService(db_session)
    source_grant = service._build_source_copy_grant_policy(
        "bucket-a",
        None,
        principal="arn:aws:iam:::user/target-user",
    )
    read_only = service._build_read_only_policy("bucket-a", None)
    target_lock = service._build_target_write_lock_policy("bucket-a", None)

    assert source_grant["Statement"][0]["Resource"] == ["arn:aws:s3:::bucket-a/*"]
    assert read_only["Statement"][0]["Resource"] == [
        "arn:aws:s3:::bucket-a/*",
        "arn:aws:s3:::bucket-a",
    ]
    assert target_lock["Statement"][0]["Resource"] == [
        "arn:aws:s3:::bucket-a",
        "arn:aws:s3:::bucket-a/*",
    ]


@pytest.mark.parametrize("unreadable_policy", [
    {"raw": "unparseable"},
    {"Version": "2012-10-17", "Statement": "unparseable"},
    {"Statement": ["unparseable"]},
    [],
])
def test_migration_policy_mutations_refuse_unreadable_existing_policy(db_session, unreadable_policy):
    service = BucketMigrationService(db_session)
    service._configuration = Mock()
    service._configuration.get_policy.return_value = unreadable_policy
    context = SimpleNamespace(rgw_tenant=None)
    source_ctx = SimpleNamespace(context_id="1", execution_context=context)
    target_ctx = SimpleNamespace(context_id="2", execution_context=context)
    migration = BucketMigration(source_context_id="1", target_context_id="2")
    item = BucketMigrationItem(source_bucket="bucket-a", target_bucket="bucket-b")
    _install_in_memory_sync_checkpoints(service, migration, item)
    service._preparation_item = item
    service._journal_preparation_effect = Mock()

    with pytest.raises(MigrationPolicyApplyError, match="Unable to read source bucket policy"):
        service._apply_read_only_policy(context, "bucket-a", item)
    with pytest.raises(MigrationPolicyApplyError, match="Unable to read destination bucket policy"):
        service._apply_target_write_lock_policy(target_ctx, "bucket-b", item)
    with pytest.raises(MigrationPolicyApplyError, match="Unable to update source bucket protection"):
        service._set_managed_block_policy("bucket-a", context, deny_delete=False)
    with pytest.raises(MigrationPrecheckError, match="Unable to read source bucket policy"):
        service._precheck_policy_roundtrip(context, "bucket-a")
    with pytest.raises(MigrationCopyGrantError, match="Unable to read source bucket policy"):
        with service._temporary_source_copy_grant(source_ctx, target_ctx, source_bucket="bucket-a"):
            pytest.fail("Unreadable policy must not be used for a temporary grant")
    with pytest.raises(S3OperationError, match="Unable to read existing bucket policy"):
        service._remove_managed_target_write_lock_statement("bucket-b", context)

    assert not item.read_only_applied and not item.target_lock_applied
    assert item.source_policy_backup is None and item.target_policy_backup is None
    service._journal_preparation_effect.assert_not_called()
    service._configuration.put_policy.assert_not_called()
    service._configuration.delete_policy.assert_not_called()


def test_source_copy_grant_candidates_use_canonical_account_root_uid(db_session):
    target = _create_account(
        db_session,
        name="target-custom-root",
        endpoint_url="https://target.example.test",
        account_id="RGW002",
    )
    target.rgw_account_id = " RGW002 "
    target.rgw_user_uid = " custom-target-root "
    service = BucketMigrationService(db_session)
    target_ctx = ResolvedContext(
        context_id=str(target.id),
        execution_context=S3ExecutionContext.from_account(target),
        endpoint="https://target.example.test",
        region="us-east-1",
        force_path_style=False,
        verify_tls=True,
    )

    candidates = service._source_copy_grant_principal_candidates(target_ctx)

    assert "custom-target-root" in candidates
    assert "arn:aws:iam:::user/custom-target-root" in candidates
    assert "arn:aws:iam::RGW002:user/custom-target-root" in candidates
    assert "RGW002-admin" not in candidates


def test_source_copy_grant_candidates_reject_trimmed_connection_context(db_session):
    service = BucketMigrationService(db_session)
    target_ctx = SimpleNamespace(
        context_id=" conn-7 ",
        execution_context=S3ExecutionContext(
            context_id="conn-7",
            context_kind="connection",
            name="target-connection",
            access_key=None,
            secret_key=None,
            rgw_account_id="RGW002",
            rgw_user_uid="target-root",
        ),
    )

    assert service._source_copy_grant_principal_candidates(target_ctx) == []


def test_endpoint_capabilities_reject_invalid_persisted_features(db_session):
    account = _create_account(
        db_session,
        name="invalid-features",
        endpoint_url="https://invalid-features.example.test",
        account_id="RGW003",
    )
    account.storage_endpoint.features = {
        "removed_feature": {"enabled": True},
    }
    service = BucketMigrationService(db_session)
    context = ResolvedContext(
        context_id=str(account.id),
        execution_context=S3ExecutionContext.from_account(account),
        endpoint=account.storage_endpoint.endpoint_url,
        region=account.storage_endpoint.region,
        force_path_style=False,
        verify_tls=True,
    )

    with pytest.raises(ValueError, match="Unknown endpoint feature.*removed_feature"):
        service._inspector._endpoint_capabilities(context)


def test_precheck_same_endpoint_copy_source_access_can_use_temporary_auto_grant(db_session):
    source = _create_account(db_session, name="source", endpoint_url="https://same.example.test", account_id="RGW001")
    target_user = _create_s3_user(
        db_session,
        name="target-user",
        endpoint=source.storage_endpoint,
        uid="target-user",
    )
    db_session.commit()

    service = BucketMigrationService(db_session)
    recovery = BucketMigration(source_context_id=str(source.id), target_context_id=f"s3u-{target_user.id}")
    recovery.items.append(BucketMigrationItem(source_bucket="bucket-a", target_bucket="bucket-a-copy"))
    db_session.add(recovery)
    db_session.commit()
    service._preparation_item = recovery.items[0]
    source_ctx = SimpleNamespace(
        context_id=str(source.id),
        execution_context=S3ExecutionContext.from_account(source),
    )
    target_ctx = SimpleNamespace(
        context_id=f"s3u-{target_user.id}",
        execution_context=S3ExecutionContext.from_s3_user(target_user),
    )

    class _SourceClient:
        def list_objects_v2(self, **_kwargs):
            return {"Contents": [{"Key": "object-a"}]}

    class _TargetClient:
        allow = False

        def head_object(self, **_kwargs):
            if self.allow:
                return {"ContentLength": 12}
            raise ClientError(
                {
                    "Error": {"Code": "AccessDenied", "Message": "Denied"},
                    "ResponseMetadata": {"HTTPStatusCode": 403},
                },
                "HeadObject",
            )

    target_client = _TargetClient()

    service._context_client = (  # type: ignore[method-assign]
        lambda ctx: _SourceClient() if ctx is source_ctx else target_client
    )

    class _BucketsStub:
        get_policy_calls = 0
        put_policy_calls = 0
        delete_policy_calls = 0

        def get_policy(self, *_args, **_kwargs):
            self.get_policy_calls += 1
            return None

        def put_policy(self, *_args, **_kwargs):
            self.put_policy_calls += 1
            target_client.allow = True

        def delete_policy(self, *_args, **_kwargs):
            self.delete_policy_calls += 1
            target_client.allow = False

    buckets = _BucketsStub()
    service._configuration = buckets  # type: ignore[assignment]

    result = service._precheck_same_endpoint_copy_source_access(
        source_ctx,
        target_ctx,
        "bucket-a",
        auto_grant=True,
    )

    assert result == "validated_with_temporary_grant"
    assert target_client.allow is False
    assert buckets.get_policy_calls == 2
    assert buckets.put_policy_calls == 1
    assert buckets.delete_policy_calls == 1


@pytest.mark.parametrize(
    ("grant_error", "expected_error"),
    [
        (MigrationCopyGrantError("provider failure"), MigrationPrecheckError),
        (RuntimeError("unexpected regression"), RuntimeError),
    ],
)
def test_same_endpoint_copy_precheck_only_types_expected_grant_failures(
    db_session,
    grant_error,
    expected_error,
):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace()
    target_ctx = SimpleNamespace()

    class _TargetClient:
        def head_object(self, **_kwargs):
            raise ClientError(
                {
                    "Error": {"Code": "AccessDenied", "Message": "Denied"},
                    "ResponseMetadata": {"HTTPStatusCode": 403},
                },
                "HeadObject",
            )

    service._context_client = lambda _ctx: _TargetClient()  # type: ignore[method-assign]
    service._same_endpoint_copy_probe_candidate = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: ("object-a", None, None)
    )
    service._temporary_source_copy_grant = Mock(side_effect=grant_error)  # type: ignore[method-assign]

    with pytest.raises(expected_error, match=str(grant_error)):
        service._precheck_same_endpoint_copy_source_access(
            source_ctx,
            target_ctx,
            "bucket-a",
            auto_grant=True,
        )


def test_temporary_copy_grant_keeps_recovery_record_when_restoration_fails(db_session):
    service = BucketMigrationService(db_session)
    migration = BucketMigration(source_context_id="1", target_context_id="2")
    item = BucketMigrationItem(source_bucket="bucket-a", target_bucket="bucket-b")
    migration.items.append(item)
    db_session.add(migration)
    db_session.commit()
    service._preparation_item = item

    source_ctx = SimpleNamespace(context_id="1", execution_context=object())
    target_ctx = SimpleNamespace(context_id="2", execution_context=object())
    service._configuration = SimpleNamespace(get_policy=lambda *_args, **_kwargs: None)  # type: ignore[assignment]
    service._context_client = Mock(return_value=object())  # type: ignore[method-assign]
    service._source_copy_grant_principal_candidates = Mock(return_value=["arn:aws:iam:::user/target"])  # type: ignore[method-assign]
    service._select_source_copy_grant_principal = Mock(return_value=("arn:aws:iam:::user/target", None))  # type: ignore[method-assign]
    service._restore_checked_policy = Mock(  # type: ignore[method-assign]
        side_effect=MigrationRecoveryError("restore failed")
    )

    with pytest.raises(MigrationRecoveryError, match="restore failed"):
        with service._temporary_source_copy_grant(
            source_ctx,
            target_ctx,
            source_bucket="bucket-a",
            sample_key="object-a",
        ):
            pass

    assert item.preparation_effects is not None
    assert item.preparation_effects["source_copy_grant"]["bucket"] == "bucket-a"


def test_migration_event_webhook_queue_failure_is_non_blocking(db_session, monkeypatch):
    migration = BucketMigration(source_context_id="1", target_context_id="2")
    db_session.add(migration)
    db_session.flush()

    def fail_webhook(*_args, **_kwargs):
        raise WebhookQueueError("queue unavailable")

    monkeypatch.setattr(
        "app.services.bucket_migration.progress."
        "WebhookEventPublisher.publish_event_in_current_transaction",
        fail_webhook,
    )

    service = BucketMigrationService(db_session)
    service._add_event(migration, level="info", message="Migration event")

    db_session.flush()
    event = db_session.scalar(
        sa.select(BucketMigrationEvent).where(BucketMigrationEvent.migration_id == migration.id)
    )
    assert event is not None
    assert event.message == "Migration event"


def test_migration_event_webhook_does_not_mask_unexpected_publisher_failure(
    db_session,
    monkeypatch,
):
    migration = BucketMigration(source_context_id="1", target_context_id="2")
    db_session.add(migration)
    db_session.flush()

    def fail_webhook(*_args, **_kwargs):
        raise RuntimeError("unexpected publisher regression")

    monkeypatch.setattr(
        "app.services.bucket_migration.progress."
        "WebhookEventPublisher.publish_event_in_current_transaction",
        fail_webhook,
    )

    service = BucketMigrationService(db_session)
    with pytest.raises(RuntimeError, match="unexpected publisher regression"):
        service._add_event(migration, level="info", message="Migration event")


def test_copy_object_falls_back_to_stream_copy_on_copy_source_access_denied(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace()
    target_ctx = SimpleNamespace()
    source_client = SimpleNamespace(
        head_object=lambda **_kwargs: {},
        get_object_tagging=lambda **_kwargs: {"TagSet": []},
        get_object=lambda **_kwargs: {"Body": io.BytesIO(b"payload")},
    )

    copied: list[tuple[str, str]] = []

    class _TargetClient:
        def copy_object(self, **_kwargs):
            raise ClientError(
                {
                    "Error": {"Code": "AccessDenied", "Message": "Denied"},
                    "ResponseMetadata": {"HTTPStatusCode": 403},
                },
                "CopyObject",
            )

        def upload_fileobj(self, body, bucket, key):
            copied.append((bucket, key))
            body.read()

    target_client = _TargetClient()
    service._context_client = (  # type: ignore[method-assign]
        lambda ctx: source_client if ctx is source_ctx else target_client
    )

    service._copy_object(
        source_ctx,
        target_ctx,
        source_bucket="bucket-src",
        target_bucket="bucket-dst",
        key="object-key",
        same_endpoint=True,
    )

    assert copied == [("bucket-dst", "object-key")]


def test_copy_object_types_non_access_provider_failure(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace()
    target_ctx = SimpleNamespace()
    source_client = SimpleNamespace(head_object=lambda **_kwargs: {})

    class _TargetClient:
        def copy_object(self, **_kwargs):
            raise ClientError(
                {
                    "Error": {
                        "Code": "SlowDown",
                        "Message": "secret_key=COPYSECRET endpoint=https://copy.private.example.test/admin",
                    }
                },
                "CopyObject",
            )

    target_client = _TargetClient()
    service._context_client = (  # type: ignore[method-assign]
        lambda ctx: source_client if ctx is source_ctx else target_client
    )

    with pytest.raises(MigrationObjectTransferError) as error:
        service._copy_object(
            source_ctx,
            target_ctx,
            source_bucket="bucket-src",
            target_bucket="bucket-dst",
            key="object-key",
            same_endpoint=True,
        )

    message = str(error.value)
    assert "Unable to copy object 'object-key'" in message
    assert "COPYSECRET" not in message
    assert "copy.private.example.test" not in message


def test_stream_copy_rejects_missing_object_body(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace()
    target_ctx = SimpleNamespace()
    source_client = SimpleNamespace(
        head_object=lambda **_kwargs: {},
        get_object_tagging=lambda **_kwargs: {"TagSet": []},
        get_object=lambda **_kwargs: {},
    )
    target_client = Mock()
    service._context_client = (  # type: ignore[method-assign]
        lambda ctx: source_client if ctx is source_ctx else target_client
    )

    with pytest.raises(MigrationObjectTransferError, match="has no readable body"):
        service._stream_copy_object(
            source_ctx,
            target_ctx,
            source_bucket="bucket-src",
            target_bucket="bucket-dst",
            key="object-key",
        )

    target_client.upload_fileobj.assert_not_called()


def test_stream_copy_does_not_mask_unexpected_upload_runtime_failure(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace()
    target_ctx = SimpleNamespace()
    body = io.BytesIO(b"payload")
    source_client = SimpleNamespace(
        head_object=lambda **_kwargs: {},
        get_object_tagging=lambda **_kwargs: {"TagSet": []},
        get_object=lambda **_kwargs: {"Body": body},
    )
    target_client = Mock()
    target_client.upload_fileobj.side_effect = RuntimeError("unexpected upload regression")
    service._context_client = (  # type: ignore[method-assign]
        lambda ctx: source_client if ctx is source_ctx else target_client
    )

    with pytest.raises(RuntimeError, match="^unexpected upload regression$"):
        service._stream_copy_object(
            source_ctx,
            target_ctx,
            source_bucket="bucket-src",
            target_bucket="bucket-dst",
            key="object-key",
        )

    assert body.closed


def test_delete_single_object_types_provider_failure(db_session):
    service = BucketMigrationService(db_session)
    target_ctx = SimpleNamespace()
    target_client = Mock()
    target_client.delete_object.side_effect = ClientError(
        {"Error": {"Code": "SlowDown", "Message": "retry later"}},
        "DeleteObject",
    )

    with pytest.raises(MigrationObjectTransferError, match="Unable to delete target object"):
        service._delete_single_object(
            target_ctx,
            "bucket-dst",
            "object-key",
            target_client=target_client,
        )


def test_copy_object_version_falls_back_to_versioned_stream_copy_on_access_denied(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace()
    target_ctx = SimpleNamespace()
    source_version_requests: list[str | None] = []

    class _SourceClient:
        def head_object(self, *, Bucket, Key, VersionId=None):
            assert Bucket == "bucket-src"
            assert Key == "object-key"
            source_version_requests.append(VersionId)
            return {"Metadata": {"source-version": str(VersionId)}}

        def get_object_tagging(self, *, Bucket, Key, VersionId=None):
            assert Bucket == "bucket-src"
            assert Key == "object-key"
            source_version_requests.append(VersionId)
            return {"TagSet": []}

        def get_object(self, *, Bucket, Key, VersionId=None):
            assert Bucket == "bucket-src"
            assert Key == "object-key"
            source_version_requests.append(VersionId)
            return {"Body": io.BytesIO(b"versioned-payload")}

    copied: list[dict[str, object]] = []

    class _TargetClient:
        def __init__(self) -> None:
            self.copy_source: dict[str, str] | None = None

        def copy_object(self, **kwargs):
            self.copy_source = kwargs["CopySource"]
            raise ClientError(
                {
                    "Error": {"Code": "AccessDenied", "Message": "Denied"},
                    "ResponseMetadata": {"HTTPStatusCode": 403},
                },
                "CopyObject",
            )

        def upload_fileobj(self, body, bucket, key, ExtraArgs=None):
            copied.append(
                {
                    "bucket": bucket,
                    "key": key,
                    "body": body.read(),
                    "extra": ExtraArgs or {},
                }
            )

    source_client = _SourceClient()
    target_client = _TargetClient()
    service._context_client = (  # type: ignore[method-assign]
        lambda ctx: source_client if ctx is source_ctx else target_client
    )

    service._copy_object(
        source_ctx,
        target_ctx,
        source_bucket="bucket-src",
        target_bucket="bucket-dst",
        key="object-key",
        version_id="source-v1",
        same_endpoint=True,
    )

    assert target_client.copy_source == {
        "Bucket": "bucket-src",
        "Key": "object-key",
        "VersionId": "source-v1",
    }
    assert source_version_requests == ["source-v1", "source-v1", "source-v1", "source-v1"]
    assert copied == [
        {
            "bucket": "bucket-dst",
            "key": "object-key",
            "body": b"versioned-payload",
            "extra": {"Metadata": {"source-version": "source-v1"}},
        }
    ]


def test_strong_verify_single_object_prefers_head_checksum(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace()
    target_ctx = SimpleNamespace()

    class _SourceClient:
        def head_object(self, **_kwargs):
            return {"ChecksumSHA256": "abc"}

        def get_object(self, **_kwargs):
            raise AssertionError("stream fallback should not be used when checksums are available")

    class _TargetClient:
        def head_object(self, **_kwargs):
            return {"ChecksumSHA256": "abc"}

        def get_object(self, **_kwargs):
            raise AssertionError("stream fallback should not be used when checksums are available")

    source_client = _SourceClient()
    target_client = _TargetClient()
    service._context_client = (  # type: ignore[method-assign]
        lambda ctx: source_client if ctx is source_ctx else target_client
    )

    verified, method = service._strong_verify_single_object(
        source_ctx,
        target_ctx,
        source_bucket="bucket-src",
        target_bucket="bucket-dst",
        key="object-key",
    )

    assert verified is True
    assert method == "head_checksum"


def test_strong_verify_single_object_falls_back_to_stream_sha256(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace()
    target_ctx = SimpleNamespace()

    class _SourceClient:
        def head_object(self, **_kwargs):
            return {}

        def get_object(self, **_kwargs):
            return {"Body": io.BytesIO(b"payload")}

    class _TargetClient:
        def head_object(self, **_kwargs):
            return {}

        def get_object(self, **_kwargs):
            return {"Body": io.BytesIO(b"payload")}

    source_client = _SourceClient()
    target_client = _TargetClient()
    service._context_client = (  # type: ignore[method-assign]
        lambda ctx: source_client if ctx is source_ctx else target_client
    )

    verified, method = service._strong_verify_single_object(
        source_ctx,
        target_ctx,
        source_bucket="bucket-src",
        target_bucket="bucket-dst",
        key="object-key",
    )

    assert verified is True
    assert method == "stream_sha256"


def test_strong_verify_batch_keeps_expected_s3_failures_per_object(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace()
    target_ctx = SimpleNamespace()

    class _SourceClient:
        def head_object(self, **_kwargs):
            raise ClientError(
                {"Error": {"Code": "InternalError", "Message": "provider failure"}},
                "HeadObject",
            )

    verified_count, failed_keys, method_counts = service._strong_verify_size_only_objects(
        source_ctx,
        target_ctx,
        source_bucket="bucket-src",
        target_bucket="bucket-dst",
        keys=["object-key"],
        parallelism_max=1,
        control_check=lambda: "run",
        source_client=_SourceClient(),
        target_client=object(),
    )

    assert verified_count == 0
    assert failed_keys == ["object-key"]
    assert method_counts == {"head_checksum": 0, "stream_sha256": 0}


def test_strong_verify_batch_propagates_unexpected_worker_errors(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace()
    target_ctx = SimpleNamespace()

    class _SourceClient:
        def head_object(self, **_kwargs):
            raise RuntimeError("verification worker regression")

    with pytest.raises(RuntimeError, match="verification worker regression"):
        service._strong_verify_size_only_objects(
            source_ctx,
            target_ctx,
            source_bucket="bucket-src",
            target_bucket="bucket-dst",
            keys=["object-key"],
            parallelism_max=1,
            control_check=lambda: "run",
            source_client=_SourceClient(),
            target_client=object(),
        )


def test_failed_strong_transfer_verification_retains_source(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        mode="one_shot",
        strong_integrity_check=True,
        buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
    )
    migration = service.create_migration(payload, user)
    item = migration.items[0]
    item.status = "running"
    item.step = "verify"
    item.execution_strategy = _current_only_execution_strategy()
    db_session.commit()

    service._compare_buckets_streamed = lambda *_args, **_kwargs: SimpleNamespace(  # type: ignore[method-assign]
        source_count=1,
        target_count=1,
        matched_count=1,
        different_count=0,
        only_source_count=0,
        only_target_count=0,
        sample={"only_source_sample": [], "only_target_sample": [], "different_sample": []},
    )
    service._strong_verify_size_only_candidates_streamed = lambda *_args, **_kwargs: (  # type: ignore[method-assign]
        1,
        0,
        ["large-object.bin"],
        {"head_checksum": 0, "stream_sha256": 0},
    )
    source_ctx = SimpleNamespace(execution_context=S3ExecutionContext.from_account(source))
    target_ctx = SimpleNamespace(execution_context=S3ExecutionContext.from_account(target))

    service._run_item(migration, item, source_ctx, target_ctx, control_check=lambda: "run")

    db_session.refresh(item)
    assert item.status == "failed"
    assert item.step == "verify"
    assert item.source_deleted is False


def test_verified_copy_retains_source_even_when_strong_check_is_selected(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        mode="one_shot",
        strong_integrity_check=True,
        buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
    )
    migration = service.create_migration(payload, user)
    item = migration.items[0]
    item.status = "running"
    item.step = "verify"
    item.execution_strategy = _current_only_execution_strategy()
    db_session.commit()

    service._compare_buckets_streamed = lambda *_args, **_kwargs: SimpleNamespace(  # type: ignore[method-assign]
        source_count=1,
        target_count=1,
        matched_count=1,
        different_count=0,
        only_source_count=0,
        only_target_count=0,
        sample={"only_source_sample": [], "only_target_sample": [], "different_sample": []},
    )
    service._strong_verify_size_only_candidates_streamed = lambda *_args, **_kwargs: (  # type: ignore[method-assign]
        1,
        1,
        [],
        {"head_checksum": 0, "stream_sha256": 1},
    )
    service._set_managed_block_policy = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    source_ctx = SimpleNamespace(execution_context=S3ExecutionContext.from_account(source))
    target_ctx = SimpleNamespace(execution_context=S3ExecutionContext.from_account(target))

    service._run_item(migration, item, source_ctx, target_ctx, control_check=lambda: "run")

    db_session.refresh(item)
    assert item.status == "completed"
    assert item.step == "completed"
def test_verified_copy_retains_source_without_optional_strong_check(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        mode="one_shot",
        strong_integrity_check=False,
        buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
    )
    migration = service.create_migration(payload, user)
    item = migration.items[0]
    item.status = "running"
    item.step = "verify"
    item.execution_strategy = _current_only_execution_strategy()
    db_session.commit()

    service._compare_buckets_streamed = lambda *_args, **_kwargs: SimpleNamespace(  # type: ignore[method-assign]
        source_count=1,
        target_count=1,
        matched_count=1,
        different_count=0,
        only_source_count=0,
        only_target_count=0,
        sample={"only_source_sample": [], "only_target_sample": [], "different_sample": []},
    )

    def _unexpected_strong_verify(*_args, **_kwargs):
        raise AssertionError("Strong verification must be skipped when strong_integrity_check is disabled")

    service._strong_verify_size_only_candidates_streamed = _unexpected_strong_verify  # type: ignore[method-assign]
    service._set_managed_block_policy = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    source_ctx = SimpleNamespace(execution_context=S3ExecutionContext.from_account(source))
    target_ctx = SimpleNamespace(execution_context=S3ExecutionContext.from_account(target))

    service._run_item(migration, item, source_ctx, target_ctx, control_check=lambda: "run")

    db_session.refresh(item)
    assert item.status == "completed"
    assert item.step == "completed"
def test_apply_read_only_policy_returns_clear_message_on_access_denied(db_session):
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    db_session.commit()

    class _BucketsStub:
        def get_policy(self, *_args, **_kwargs):
            return None

        def put_policy(self, *_args, **_kwargs):
            cause = ClientError(
                {
                    "Error": {"Code": "AccessDenied", "Message": "Denied"},
                    "ResponseMetadata": {"HTTPStatusCode": 403},
                },
                "PutBucketPolicy",
            )
            raise S3OperationError("Unable to set bucket policy for 'bucket-a'.") from cause

    service = BucketMigrationService(db_session)
    service._configuration = _BucketsStub()  # type: ignore[assignment]
    migration = BucketMigration(source_context_id="source", target_context_id="target")
    item = BucketMigrationItem(source_bucket="bucket-a", target_bucket="bucket-b")
    _install_in_memory_sync_checkpoints(service, migration, item)

    with pytest.raises(MigrationPolicyApplyError) as error:
        service._apply_read_only_policy(source, "bucket-a", item)

    assert "set source bucket to read-only" in str(error.value)
    assert "s3:GetBucketPolicy and s3:PutBucketPolicy" in str(error.value)


def test_apply_read_only_policy_types_provider_read_failure(db_session):
    source = _create_account(
        db_session,
        name="source-read-provider-failure",
        endpoint_url="https://source.example.test",
        account_id="RGW001READ",
    )
    db_session.commit()

    class _BucketsStub:
        def get_policy(self, *_args, **_kwargs):
            raise S3OperationError(
                "secret_key=READSECRET endpoint=https://source.private.example.test/admin"
            )

    service = BucketMigrationService(db_session)
    service._configuration = _BucketsStub()  # type: ignore[assignment]
    migration = BucketMigration(source_context_id="source", target_context_id="target")
    item = BucketMigrationItem(source_bucket="bucket-a", target_bucket="bucket-b")
    _install_in_memory_sync_checkpoints(service, migration, item)

    with pytest.raises(MigrationPolicyApplyError) as error:
        service._apply_read_only_policy(source, "bucket-a", item)

    message = str(error.value)
    assert "Unable to read source bucket policy" in message
    assert "READSECRET" not in message
    assert "source.private.example.test" not in message


def test_apply_read_only_policy_does_not_remap_unexpected_runtime_errors(db_session):
    source = _create_account(
        db_session,
        name="source-runtime-regression",
        endpoint_url="https://source-runtime.example.test",
        account_id="RGW001RUNTIME",
    )
    db_session.commit()

    class _BucketsStub:
        def get_policy(self, *_args, **_kwargs):
            return None

        def put_policy(self, *_args, **_kwargs):
            cause = ClientError(
                {
                    "Error": {"Code": "AccessDenied", "Message": "Denied"},
                    "ResponseMetadata": {"HTTPStatusCode": 403},
                },
                "PutBucketPolicy",
            )
            raise RuntimeError("unexpected policy regression") from cause

    service = BucketMigrationService(db_session)
    service._configuration = _BucketsStub()  # type: ignore[assignment]
    migration = BucketMigration(source_context_id="source", target_context_id="target")
    item = BucketMigrationItem(source_bucket="bucket-a", target_bucket="bucket-b")
    _install_in_memory_sync_checkpoints(service, migration, item)

    with pytest.raises(RuntimeError, match="^unexpected policy regression$"):
        service._apply_read_only_policy(source, "bucket-a", item)


def test_start_migration_requires_precheck_passed(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        mode="one_shot",
        buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
    )
    migration = service.create_migration(payload, user)

    try:
        service.start_migration(migration.id, configuration_revision=1, confirm_write_interruption=True)
        assert False, "Expected start_migration to be blocked until precheck passes"
    except ValueError as exc:
        assert "Run and pass active checks" in str(exc)


def test_request_precheck_retries_sqlite_busy(db_session):
    user = _create_user(db_session)
    source = _create_account(
        db_session,
        name="source",
        endpoint_url="https://source.example.test",
        account_id="RGW001",
    )
    target = _create_account(
        db_session,
        name="target",
        endpoint_url="https://target.example.test",
        account_id="RGW002",
    )
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            mode="one_shot",
            buckets=[
                BucketMigrationBucketMapping(
                    source_bucket="bucket-a",
                    target_bucket="bucket-a-dst",
                )
            ],
        ),
        user,
    )
    migration_id = int(migration.id)
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migrations",
    ) as statements:
        queued = service.request_precheck(migration_id, active_checks=True)

    assert len(statements) >= 2
    assert queued.preparation_status == "checking"
    assert queued.preparation_active_checks is True
    assert queued.preparation_requested_at is not None
    events = db_session.scalars(
        sa.select(BucketMigrationEvent).where(
            BucketMigrationEvent.migration_id == migration_id,
            BucketMigrationEvent.message == "Active checks queued.",
        )
    ).all()
    assert len(events) == 1


def test_precheck_context_resolution_reports_missing_source_and_target_endpoints(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace(
        context_id="source",
        endpoint="",
        region="us-east-1",
    )
    target_ctx = SimpleNamespace(
        context_id="target",
        endpoint=None,
        region="eu-west-1",
    )
    contexts = {"source": source_ctx, "target": target_ctx}
    service._resolve_context = lambda context_id: contexts[context_id]  # type: ignore[method-assign]
    service._is_same_endpoint = lambda *_args, **_kwargs: False  # type: ignore[method-assign]
    migration = SimpleNamespace(
        source_context_id="source",
        target_context_id="target",
        use_same_endpoint_copy=False,
    )
    report: dict[str, object] = {}

    resolved_source, resolved_target, entries = service._precheck_planner._resolve_contexts(
        migration,
        report,
    )

    assert resolved_source is source_ctx
    assert resolved_target is target_ctx
    assert [entry["code"] for entry in entries] == [
        "source_endpoint_missing",
        "target_endpoint_missing",
    ]
    assert [entry["scope"] for entry in entries] == ["source_context", "target_context"]
    assert report["contexts"] == {
        "source": {
            "context_id": "source",
            "endpoint": "",
            "region": "us-east-1",
        },
        "target": {
            "context_id": "target",
            "endpoint": None,
            "region": "eu-west-1",
        },
    }
    assert report["same_endpoint"] is False


def test_run_precheck_interruption_persists_canonical_report(db_session):
    user = _create_user(db_session)
    source = _create_account(
        db_session,
        name="source",
        endpoint_url="https://source.example.test",
        account_id="RGW001",
    )
    target = _create_account(
        db_session,
        name="target",
        endpoint_url="https://target.example.test",
        account_id="RGW002",
    )
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            mode="one_shot",
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )

    def _fail_planner(*_args, **_kwargs):
        raise RuntimeError("inspection crashed")

    service._precheck_planner.run = _fail_planner  # type: ignore[method-assign]

    checked = service.run_precheck(migration.id, active_checks=True)

    assert checked.preparation_status == "blocked"
    report = checked.precheck_report or {}
    assert report["items"] == []
    assert {"errors", "warnings", "summary", "status", "configuration_revision", "active_checks"}.isdisjoint(report)
    view = migration_precheck_report_to_view(report)
    assert view.errors == 1
    assert view.warnings == 0
    assert report["capabilities"] == {}
    assert report["unsupported_features"] == []
    assert isinstance(report["checked_at"], str) and report["checked_at"]
    diagnostic = report["checks"][0]
    assert diagnostic["code"] == "preparation_interrupted"
    assert diagnostic["impact"] is None
    assert diagnostic["remediation"] == "Restore access if required, then run checks again."
    assert diagnostic["message"] == "inspection crashed"
    assert diagnostic["permission"] is None
    assert diagnostic["context_id"] is None
    assert diagnostic["bucket"] is None
    assert diagnostic["details"] is None


def test_precheck_item_collector_builds_complete_diagnostics():
    checks, add_check = BucketMigrationPrecheckPlanner._create_item_check_collector(
        SimpleNamespace(context_id="source"),
        SimpleNamespace(context_id="target"),
        SimpleNamespace(source_bucket="source-bucket", target_bucket="target-bucket"),
    )
    add_check(
        code="source_access_denied", severity="error", blocking=True,
        scope="source_bucket", message="Access denied", permission="s3:ListBucket",
        details={"password": "secret-value"},
    )
    add_check(
        code="target_exists", severity="error", blocking=True,
        scope="target_bucket", message="Destination exists",
    )
    assert checks[0]["context_id"] == "source"
    assert checks[0]["bucket"] == "source-bucket"
    assert checks[0]["remediation"] == "Allow s3:ListBucket for this execution identity, then run checks again."
    assert checks[0]["details"]["password"] != "secret-value"
    assert checks[1]["context_id"] == "target"
    assert checks[1]["bucket"] == "target-bucket"
    assert checks[1]["remediation"] == "Choose a new destination name."
    assert all(check["impact"] == "Copy cannot start until this check is resolved." for check in checks)


def test_precheck_item_inspection_records_typed_count_failure():
    checks: list[dict] = []

    class _Service:
        @staticmethod
        def _count_bucket_objects(*_args, **_kwargs):
            raise MigrationPrecheckError("count unavailable")

    inspector = SimpleNamespace(
        inspect_bucket_state=lambda *_args, **_kwargs: _bucket_profile_stub("bucket-a")
    )
    item_inspector = BucketMigrationItemInspector(_Service(), inspector)

    object_count, profile = item_inspector._inspect_existing_bucket_details(
        SimpleNamespace(),
        "bucket-a",
        scope_prefix="source",
        probe_policy=set(),
        add_check=lambda **payload: checks.append(payload),
        profile_error_severity="error",
        profile_error_blocking=True,
        profile_error_message="Unable to inspect source bucket features",
    )

    assert object_count is None
    assert profile == _bucket_profile_stub("bucket-a")
    assert checks[0]["code"] == "source_count_failed"
    assert "count unavailable" in checks[0]["message"]


def test_precheck_item_inspection_does_not_mask_unexpected_count_failure():
    class _Service:
        @staticmethod
        def _count_bucket_objects(*_args, **_kwargs):
            raise RuntimeError("unexpected count regression")

    item_inspector = BucketMigrationItemInspector(
        _Service(),
        SimpleNamespace(
            inspect_bucket_state=lambda *_args, **_kwargs: _bucket_profile_stub("bucket-a")
        ),
    )

    with pytest.raises(RuntimeError, match="unexpected count regression"):
        item_inspector._inspect_existing_bucket_details(
            SimpleNamespace(),
            "bucket-a",
            scope_prefix="source",
            probe_policy=set(),
            add_check=lambda **_payload: None,
            profile_error_severity="error",
            profile_error_blocking=True,
            profile_error_message="Unable to inspect source bucket features",
        )


def test_precheck_rules_record_typed_version_access_failure():
    service = SimpleNamespace(
        _precheck_version_aware_source_access=lambda *_args, **_kwargs: (_ for _ in ()).throw(
            MigrationPrecheckError("version access unavailable")
        )
    )
    checks: list[dict] = []

    BucketMigrationPrecheckRules(service).validate_version_aware_source_access(
        SimpleNamespace(),
        SimpleNamespace(source_bucket="bucket-a"),
        {},
        add_check=lambda **payload: checks.append(payload),
    )

    assert checks[0]["code"] == "version_aware_source_access_failed"
    assert "version access unavailable" in checks[0]["message"]


def test_precheck_rules_do_not_mask_unexpected_version_access_failure():
    service = SimpleNamespace(
        _precheck_version_aware_source_access=lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("unexpected version access regression")
        )
    )

    with pytest.raises(RuntimeError, match="unexpected version access regression"):
        BucketMigrationPrecheckRules(service).validate_version_aware_source_access(
            SimpleNamespace(),
            SimpleNamespace(source_bucket="bucket-a"),
            {},
            add_check=lambda **_payload: None,
        )


def test_precheck_rules_do_not_mask_unexpected_same_endpoint_copy_failure():
    service = SimpleNamespace(
        _precheck_same_endpoint_copy_source_access=lambda *_args, **_kwargs: (
            _ for _ in ()
        ).throw(RuntimeError("unexpected same-endpoint copy regression")),
        _preparation_active_checks=True,
    )

    with pytest.raises(RuntimeError, match="unexpected same-endpoint copy regression"):
        BucketMigrationPrecheckRules(service)._check_same_endpoint_copy_safety(
            SimpleNamespace(),
            SimpleNamespace(),
            SimpleNamespace(source_bucket="bucket-a"),
            SimpleNamespace(auto_grant_source_read_for_copy=False),
            source_access_ok=True,
            source_profile={},
            target_exists=False,
            strategy="current_only",
            enabled=True,
            add_check=lambda **_payload: None,
        )


def test_precheck_rules_do_not_mask_unexpected_cutover_probe_failures():
    source_context = SimpleNamespace(execution_context=object())
    target_context = SimpleNamespace()
    item = SimpleNamespace(source_bucket="bucket-a")
    migration = SimpleNamespace()

    policy_service = SimpleNamespace(
        _preparation_active_checks=True,
        _precheck_policy_roundtrip=lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("unexpected policy probe regression")
        ),
        _precheck_destination=lambda *_args, **_kwargs: None,
    )
    with pytest.raises(RuntimeError, match="unexpected policy probe regression"):
        BucketMigrationPrecheckRules(policy_service)._check_cutover_policies(
            source_context,
            target_context,
            item,
            migration,
            source_profile={},
            strategy="current_only",
            add_check=lambda **_payload: None,
        )

    destination_service = SimpleNamespace(
        _preparation_active_checks=True,
        _precheck_policy_roundtrip=lambda *_args, **_kwargs: None,
        _precheck_destination=lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("unexpected destination probe regression")
        ),
    )
    with pytest.raises(RuntimeError, match="unexpected destination probe regression"):
        BucketMigrationPrecheckRules(destination_service)._check_cutover_policies(
            source_context,
            target_context,
            item,
            migration,
            source_profile={},
            strategy="current_only",
            add_check=lambda **_payload: None,
        )


def test_run_precheck_passed_then_start_allowed(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        mode="one_shot",
        buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
    )
    migration = service.create_migration(payload, user)

    def _resolve_context(context_id: str):
        return SimpleNamespace(
            context_id=context_id,
            execution_context=S3ExecutionContext.from_account(source if context_id == str(source.id) else target),
            endpoint="https://s3.example.test",
            region="us-east-1",
            force_path_style=False,
            verify_tls=True,
        )

    service._resolve_context = _resolve_context  # type: ignore[method-assign]
    service._precheck_can_list_bucket = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._count_bucket_objects = lambda *_args, **_kwargs: 12  # type: ignore[method-assign]
    service._precheck_bucket_exists = lambda *_args, **_kwargs: False  # type: ignore[method-assign]
    service._precheck_same_endpoint_copy_source_access = lambda *_args, **_kwargs: "validated"  # type: ignore[method-assign]
    service._precheck_policy_roundtrip = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._precheck_destination = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._inspector.inspect_bucket_state = lambda *_args, **_kwargs: _bucket_profile_stub("bucket-a")  # type: ignore[method-assign]

    migration = service.run_precheck(migration.id, active_checks=True)

    assert migration.preparation_status == "ready"
    assert migration.items[0].source_count == 12
    report = migration.precheck_report or {}
    assert migration_precheck_report_to_view(report).errors == 0
    assert "report_version" not in report
    assert {"status", "configuration_revision", "active_checks"}.isdisjoint(report)
    assert isinstance(report["items"][0]["checks"], list)
    assert "messages" not in report["items"][0]
    assert "source_identity" not in report["items"][0]
    assert "target_identity" not in report["items"][0]
    assert migration.items[0].execution_strategy == "current_only"
    queued = service.start_migration(migration.id, configuration_revision=1, confirm_write_interruption=True)
    assert queued.status == "queued"


def test_run_precheck_failed_blocks_start(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        mode="one_shot",
        buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
    )
    migration = service.create_migration(payload, user)

    def _resolve_context(context_id: str):
        return SimpleNamespace(
            context_id=context_id,
            execution_context=S3ExecutionContext.from_account(source if context_id == str(source.id) else target),
            endpoint="https://s3.example.test",
            region="us-east-1",
            force_path_style=False,
            verify_tls=True,
        )

    def _fail_policy(*_args, **_kwargs):
        raise MigrationPrecheckError("Access denied")

    service._resolve_context = _resolve_context  # type: ignore[method-assign]
    service._precheck_can_list_bucket = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._count_bucket_objects = lambda *_args, **_kwargs: 9  # type: ignore[method-assign]
    service._precheck_bucket_exists = lambda *_args, **_kwargs: False  # type: ignore[method-assign]
    service._precheck_same_endpoint_copy_source_access = lambda *_args, **_kwargs: "validated"  # type: ignore[method-assign]
    service._precheck_policy_roundtrip = _fail_policy  # type: ignore[method-assign]
    service._inspector.inspect_bucket_state = lambda *_args, **_kwargs: _bucket_profile_stub("bucket-a")  # type: ignore[method-assign]

    migration = service.run_precheck(migration.id, active_checks=True)
    assert migration.preparation_status == "blocked"
    report = migration.precheck_report or {}
    assert migration_precheck_report_to_view(report).errors > 0

    try:
        service.start_migration(migration.id, configuration_revision=1, confirm_write_interruption=True)
        assert False, "Expected start_migration to fail when precheck is failed"
    except ValueError as exc:
        assert "Run and pass active checks" in str(exc)


def test_run_precheck_skips_same_endpoint_copy_source_access_when_option_disabled(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://same.example.test", account_id="RGW001")
    target_user = _create_s3_user(db_session, name="target-user", endpoint=source.storage_endpoint, uid="target-user-uid")
    db_session.commit()

    service = BucketMigrationService(db_session)
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=f"s3u-{target_user.id}",
        mode="one_shot",
        use_same_endpoint_copy=False,
        buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
    )
    migration = service.create_migration(payload, user)

    service._precheck_can_list_bucket = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._count_bucket_objects = lambda *_args, **_kwargs: 5  # type: ignore[method-assign]
    service._precheck_bucket_exists = lambda *_args, **_kwargs: False  # type: ignore[method-assign]
    service._precheck_policy_roundtrip = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._precheck_destination = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._inspector.inspect_bucket_state = lambda *_args, **_kwargs: _bucket_profile_stub("bucket-a")  # type: ignore[method-assign]

    def _unexpected_same_endpoint_copy(*_args, **_kwargs):
        raise AssertionError("same-endpoint x-amz-copy-source precheck should be skipped when option is disabled")

    service._precheck_same_endpoint_copy_source_access = _unexpected_same_endpoint_copy  # type: ignore[method-assign]

    migration = service.run_precheck(migration.id, active_checks=True)
    assert migration.preparation_status == "ready"
    report = migration.precheck_report or {}
    item_checks = report.get("items", [])[0].get("checks", [])
    assert not any(
        "x-amz-copy-source" in str(message.get("message", ""))
        for message in item_checks
        if isinstance(message, dict)
    )


def test_run_precheck_fails_when_same_endpoint_copy_source_access_is_missing(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://same.example.test", account_id="RGW001")
    target_user = _create_s3_user(db_session, name="target-user", endpoint=source.storage_endpoint, uid="target-user-uid")
    db_session.commit()

    service = BucketMigrationService(db_session)
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=f"s3u-{target_user.id}",
        mode="one_shot",
        use_same_endpoint_copy=True,
        buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
    )
    migration = service.create_migration(payload, user)

    service._precheck_can_list_bucket = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._count_bucket_objects = lambda *_args, **_kwargs: 5  # type: ignore[method-assign]
    service._precheck_bucket_exists = lambda *_args, **_kwargs: False  # type: ignore[method-assign]
    service._precheck_policy_roundtrip = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._precheck_destination = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._inspector.inspect_bucket_state = lambda *_args, **_kwargs: _bucket_profile_stub("bucket-a")  # type: ignore[method-assign]

    def _deny_same_endpoint_copy(*_args, **_kwargs):
        raise MigrationPrecheckError("missing s3:GetObject on source")

    service._precheck_same_endpoint_copy_source_access = _deny_same_endpoint_copy  # type: ignore[method-assign]

    migration = service.run_precheck(migration.id, active_checks=True)
    assert migration.preparation_status == "blocked"
    report = migration.precheck_report or {}
    item_checks = report.get("items", [])[0].get("checks", [])
    assert any(
        "Same-endpoint x-amz-copy-source precheck failed" in str(message.get("message", ""))
        for message in item_checks
        if isinstance(message, dict)
    )


def test_run_precheck_skips_disabled_endpoint_website_probe_when_copy_bucket_settings_enabled(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    source.storage_endpoint.features = persisted_endpoint_features("features:\n  static_website:\n    enabled: false\n  sse:\n    enabled: true\n")
    target.storage_endpoint.features = persisted_endpoint_features("features:\n  static_website:\n    enabled: false\n  sse:\n    enabled: true\n")
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            copy_bucket_settings=True,
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )

    def _resolve_context(context_id: str):
        return SimpleNamespace(
            context_id=context_id,
            execution_context=S3ExecutionContext.from_account(source if context_id == str(source.id) else target),
            endpoint="https://s3.example.test",
            region="us-east-1",
            force_path_style=False,
            verify_tls=True,
        )

    buckets_stub, website_calls, _notification_calls, _replication_calls, _policy_calls = _make_bucket_feature_probe_stub()
    service._resolve_context = _resolve_context  # type: ignore[method-assign]
    service._configuration = buckets_stub  # type: ignore[assignment]
    service._precheck_can_list_bucket = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._count_bucket_objects = lambda *_args, **_kwargs: 1  # type: ignore[method-assign]
    service._precheck_bucket_exists = lambda *_args, **_kwargs: False  # type: ignore[method-assign]
    service._precheck_policy_roundtrip = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._precheck_destination = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._inspector.scan_bucket_versions = lambda *_args, **_kwargs: _bucket_profile_stub("bucket-a")["version_scan"]  # type: ignore[method-assign]

    checked = service.run_precheck(migration.id, active_checks=True)

    assert checked.preparation_status == "ready"
    assert website_calls["count"] == 0
    report = checked.precheck_report or {}
    checks = report.get("items", [])[0].get("checks", [])
    assert not any(
        str(message.get("code", "")) == "source_profile_inspection_failed"
        for message in checks
        if isinstance(message, dict)
    )
    assert any(
        str(message.get("code", "")) == "source_feature_disabled_on_endpoint"
        and str((message.get("details") or {}).get("feature", "")) == "website"
        for message in checks
        if isinstance(message, dict)
    )


def test_run_precheck_skips_non_required_bucket_setting_probes_when_copy_bucket_settings_disabled(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    source.storage_endpoint.features = persisted_endpoint_features("features:\n  static_website:\n    enabled: true\n  sse:\n    enabled: true\n")
    target.storage_endpoint.features = persisted_endpoint_features("features:\n  static_website:\n    enabled: true\n  sse:\n    enabled: true\n")
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            copy_bucket_settings=False,
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )

    def _resolve_context(context_id: str):
        return SimpleNamespace(
            context_id=context_id,
            execution_context=S3ExecutionContext.from_account(source if context_id == str(source.id) else target),
            endpoint="https://s3.example.test",
            region="us-east-1",
            force_path_style=False,
            verify_tls=True,
        )

    def _unexpected_website():
        raise AssertionError("Website probe must be skipped when copy_bucket_settings is disabled")

    def _unexpected_policy():
        raise AssertionError("Bucket policy probe must be skipped when copy_bucket_settings is disabled")

    buckets_stub, website_calls, _notification_calls, _replication_calls, policy_calls = _make_bucket_feature_probe_stub(
        get_bucket_website=_unexpected_website,
        get_policy=_unexpected_policy,
    )
    service._resolve_context = _resolve_context  # type: ignore[method-assign]
    service._configuration = buckets_stub  # type: ignore[assignment]
    service._precheck_can_list_bucket = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._count_bucket_objects = lambda *_args, **_kwargs: 1  # type: ignore[method-assign]
    service._precheck_bucket_exists = lambda *_args, **_kwargs: False  # type: ignore[method-assign]
    service._precheck_policy_roundtrip = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._precheck_destination = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._inspector.scan_bucket_versions = lambda *_args, **_kwargs: _bucket_profile_stub("bucket-a")["version_scan"]  # type: ignore[method-assign]

    checked = service.run_precheck(migration.id, active_checks=True)

    assert checked.preparation_status == "ready"
    assert website_calls["count"] == 0
    assert policy_calls["count"] == 0
    report = checked.precheck_report or {}
    checks = report.get("items", [])[0].get("checks", [])
    assert any(
        str(message.get("code", "")) == "source_feature_skipped_not_required"
        and str((message.get("details") or {}).get("feature", "")) == "website"
        for message in checks
        if isinstance(message, dict)
    )
    assert any(
        str(message.get("code", "")) == "source_feature_skipped_not_required"
        and str((message.get("details") or {}).get("feature", "")) == "bucket_policy"
        for message in checks
        if isinstance(message, dict)
    )


def test_run_precheck_blocks_when_requested_website_inspection_is_unavailable(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    source.storage_endpoint.features = persisted_endpoint_features("features:\n  static_website:\n    enabled: true\n  sse:\n    enabled: true\n")
    target.storage_endpoint.features = persisted_endpoint_features("features:\n  static_website:\n    enabled: true\n  sse:\n    enabled: true\n")
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            copy_bucket_settings=True,
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )

    def _resolve_context(context_id: str):
        return SimpleNamespace(
            context_id=context_id,
            execution_context=S3ExecutionContext.from_account(source if context_id == str(source.id) else target),
            endpoint="https://s3.example.test",
            region="us-east-1",
            force_path_style=False,
            verify_tls=True,
        )

    def _website_method_not_allowed():
        cause = ClientError(
            {
                "Error": {"Code": "MethodNotAllowed", "Message": "Unsupported"},
                "ResponseMetadata": {"HTTPStatusCode": 405},
            },
            "GetBucketWebsite",
        )
        raise S3OperationError("Unable to fetch bucket website for 'bucket-a'.") from cause

    buckets_stub, website_calls, _notification_calls, _replication_calls, _policy_calls = _make_bucket_feature_probe_stub(
        get_bucket_website=_website_method_not_allowed,
    )
    service._resolve_context = _resolve_context  # type: ignore[method-assign]
    service._configuration = buckets_stub  # type: ignore[assignment]
    service._precheck_can_list_bucket = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._count_bucket_objects = lambda *_args, **_kwargs: 1  # type: ignore[method-assign]
    service._precheck_bucket_exists = lambda *_args, **_kwargs: False  # type: ignore[method-assign]
    service._precheck_policy_roundtrip = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._precheck_destination = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._inspector.scan_bucket_versions = lambda *_args, **_kwargs: _bucket_profile_stub("bucket-a")["version_scan"]  # type: ignore[method-assign]

    checked = service.run_precheck(migration.id, active_checks=True)

    assert checked.preparation_status == "blocked"
    assert website_calls["count"] == 1
    report = checked.precheck_report or {}
    checks = report.get("items", [])[0].get("checks", [])
    assert not any(
        str(message.get("code", "")) == "source_profile_inspection_failed"
        for message in checks
        if isinstance(message, dict)
    )
    assert any(
        str(message.get("code", "")) == "source_feature_probe_unavailable"
        and str((message.get("details") or {}).get("feature", "")) == "website"
        for message in checks
        if isinstance(message, dict)
    )


def test_start_migration_requires_current_preparation(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )
    migration.precheck_report = {"status": "passed", "errors": 0}
    db_session.commit()

    try:
        service.start_migration(migration.id, configuration_revision=1, confirm_write_interruption=True)
        assert False, "Expected start_migration to reject a report without current preparation"
    except ValueError as exc:
        assert "Run and pass active checks" in str(exc)


def test_run_precheck_passes_when_source_bucket_requires_version_aware_strategy(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )

    def _resolve_context(context_id: str):
        return SimpleNamespace(
            context_id=context_id,
            execution_context=S3ExecutionContext.from_account(source if context_id == str(source.id) else target),
            endpoint="https://s3.example.test",
            region="us-east-1",
            force_path_style=False,
            verify_tls=True,
        )

    service._resolve_context = _resolve_context  # type: ignore[method-assign]
    service._precheck_can_list_bucket = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._count_bucket_objects = lambda *_args, **_kwargs: 5  # type: ignore[method-assign]
    service._precheck_bucket_exists = lambda *_args, **_kwargs: False  # type: ignore[method-assign]
    service._precheck_policy_roundtrip = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._precheck_destination = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._precheck_version_aware_source_access = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._inspector.inspect_bucket_state = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: _bucket_profile_stub("bucket-a", versioning_status="Enabled", has_noncurrent_versions=True)
    )

    checked = service.run_precheck(migration.id, active_checks=True)

    assert checked.preparation_status == "ready"
    report = checked.precheck_report or {}
    item_report = report.get("items", [])[0]
    assert item_report.get("strategy") == "version_aware"
    assert {"errors", "warnings", "blocking"}.isdisjoint(item_report)
    assert migration_precheck_report_to_view(report).items[0].blocking is False
    capabilities = report.get("capabilities") or {}
    assert capabilities.get("version_aware_available") is True
    assert capabilities.get("supported_strategies") == ["current_only", "version_aware"]
    assert any(
        str(message.get("code", "")) == "version_aware_supported"
        for message in item_report.get("checks", [])
        if isinstance(message, dict)
    )


def test_run_precheck_reports_object_lock_without_retired_rollback_diagnostic(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )

    def _resolve_context(context_id: str):
        return SimpleNamespace(
            context_id=context_id,
            execution_context=S3ExecutionContext.from_account(source if context_id == str(source.id) else target),
            endpoint="https://s3.example.test",
            region="us-east-1",
            force_path_style=False,
            verify_tls=True,
        )

    service._resolve_context = _resolve_context  # type: ignore[method-assign]
    service._precheck_can_list_bucket = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._count_bucket_objects = lambda *_args, **_kwargs: 5  # type: ignore[method-assign]
    service._precheck_bucket_exists = lambda *_args, **_kwargs: False  # type: ignore[method-assign]
    service._precheck_policy_roundtrip = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._precheck_destination = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._precheck_version_aware_source_access = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._inspector.inspect_bucket_state = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: _bucket_profile_stub(
            "bucket-a",
            object_lock_enabled=True,
            object_lock_mode="GOVERNANCE",
            object_lock_days=30,
        )
    )

    checked = service.run_precheck(migration.id, active_checks=True)

    assert checked.preparation_status == "blocked"
    checks = (checked.precheck_report or {}).get("items", [])[0].get("checks", [])
    codes = {
        str(message.get("code", ""))
        for message in checks
        if isinstance(message, dict)
    }
    assert "object_lock_governance_not_supported" in codes
    assert "rollback_not_safe" not in codes


def test_run_precheck_fails_when_source_bucket_uses_unsupported_default_encryption(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )

    def _resolve_context(context_id: str):
        return SimpleNamespace(
            context_id=context_id,
            execution_context=S3ExecutionContext.from_account(source if context_id == str(source.id) else target),
            endpoint="https://s3.example.test",
            region="us-east-1",
            force_path_style=False,
            verify_tls=True,
        )

    service._resolve_context = _resolve_context  # type: ignore[method-assign]
    service._precheck_can_list_bucket = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._count_bucket_objects = lambda *_args, **_kwargs: 5  # type: ignore[method-assign]
    service._precheck_bucket_exists = lambda *_args, **_kwargs: False  # type: ignore[method-assign]
    service._precheck_policy_roundtrip = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._precheck_destination = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._inspector.inspect_bucket_state = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: _bucket_profile_stub(
            "bucket-a",
            encryption_enabled=True,
            encryption_supported=False,
            encryption_algorithms=["aws:kms"],
            kms_key_ids=["arn:aws:kms:eu-west-1:123:key/abc"],
            unsupported_reason="default SSE-KMS encryption is not supported",
        )
    )

    checked = service.run_precheck(migration.id, active_checks=True)

    assert checked.preparation_status == "blocked"
    report = checked.precheck_report or {}
    checks = report.get("items", [])[0].get("checks", [])
    assert any(
        str(message.get("code", "")) == "unsupported_default_encryption"
        for message in checks
        if isinstance(message, dict)
    )


def test_run_precheck_fails_when_copy_bucket_settings_hits_unsupported_source_settings(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            copy_bucket_settings=True,
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )

    def _resolve_context(context_id: str):
        return SimpleNamespace(
            context_id=context_id,
            execution_context=S3ExecutionContext.from_account(source if context_id == str(source.id) else target),
            endpoint="https://s3.example.test",
            region="us-east-1",
            force_path_style=False,
            verify_tls=True,
        )

    service._resolve_context = _resolve_context  # type: ignore[method-assign]
    service._precheck_can_list_bucket = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._count_bucket_objects = lambda *_args, **_kwargs: 5  # type: ignore[method-assign]
    service._precheck_bucket_exists = lambda *_args, **_kwargs: False  # type: ignore[method-assign]
    service._precheck_policy_roundtrip = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._precheck_destination = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._inspector.inspect_bucket_state = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: _bucket_profile_stub("bucket-a", unsupported_settings=["website", "replication"])
    )

    checked = service.run_precheck(migration.id, active_checks=True)

    assert checked.preparation_status == "blocked"
    report = checked.precheck_report or {}
    checks = report.get("items", [])[0].get("checks", [])
    assert any(
        str(message.get("code", "")) == "unsupported_bucket_settings_configured"
        for message in checks
        if isinstance(message, dict)
    )


def test_sync_bucket_uses_stream_copy_when_same_endpoint_copy_option_is_disabled(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace(
        endpoint="https://same.example.test",
        context_id="src",
        execution_context=SimpleNamespace(),
    )
    target_ctx = SimpleNamespace(
        endpoint="https://same.example.test",
        context_id="dst",
        execution_context=SimpleNamespace(),
    )
    migration = SimpleNamespace(
        use_same_endpoint_copy=False,
        auto_grant_source_read_for_copy=True,
        updated_at=None,
    )
    item = BucketMigrationItem(
        migration_id=1,
        source_bucket="bucket-a",
        target_bucket="bucket-a-dst",
        objects_copied=0,
        objects_deleted=0,
        execution_strategy=_current_only_execution_strategy(),
        replication_state=None,
        updated_at=None,
    )

    captured_same_endpoint_flags: list[bool] = []
    captured_event_metadata: list[dict[str, object] | None] = []

    service._context_client = lambda *_args, **_kwargs: SimpleNamespace()  # type: ignore[method-assign]
    service._iter_bucket_diff_entries = lambda *_args, **_kwargs: iter(  # type: ignore[method-assign]
        [
            SimpleNamespace(
                kind="only_source",
                key="object-a",
                source_size=1,
                target_size=0,
                source_etag="etag-a",
                target_etag=None,
                compare_by="presence",
            )
        ]
    )
    service._run_delete_actions = lambda *_args, **_kwargs: 0  # type: ignore[method-assign]

    def _run_copy_actions_stub(*_args, **kwargs):
        captured_same_endpoint_flags.append(bool(kwargs.get("same_endpoint")))
        return 1

    def _add_event_stub(*_args, **kwargs):
        captured_event_metadata.append(kwargs.get("metadata"))

    service._run_copy_actions = _run_copy_actions_stub  # type: ignore[method-assign]
    service._add_event = _add_event_stub  # type: ignore[method-assign]
    _install_in_memory_sync_checkpoints(service, migration, item)

    copied, deleted, _ = service._sync_bucket(
        source_ctx,
        target_ctx,
        source_bucket="bucket-a",
        target_bucket="bucket-a-dst",
        allow_delete=False,
        parallelism_max=4,
        migration=migration,
        item=item,
        control_check=lambda: "ok",
    )

    assert copied == 1
    assert deleted == 0
    assert captured_same_endpoint_flags == [False]
    assert captured_event_metadata[0]["same_endpoint_copy"] is False


def test_sync_bucket_classifies_diff_and_runs_copy_and_delete_batches(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace(
        endpoint="https://source.example.test",
        context_id="src",
        execution_context=SimpleNamespace(),
    )
    target_ctx = SimpleNamespace(
        endpoint="https://target.example.test",
        context_id="dst",
        execution_context=SimpleNamespace(),
    )
    migration = SimpleNamespace(
        use_same_endpoint_copy=False,
        auto_grant_source_read_for_copy=False,
        updated_at=None,
    )
    item = BucketMigrationItem(
        migration_id=1,
        source_bucket="bucket-a",
        target_bucket="bucket-b",
        objects_copied=0,
        objects_deleted=0,
        execution_strategy=_current_only_execution_strategy(),
        replication_state=None,
        updated_at=None,
    )
    entries = [
        SimpleNamespace(
            kind="only_source",
            key="source-only",
            source_size=1,
            target_size=0,
            source_etag="source-etag",
            target_etag=None,
            compare_by="presence",
        ),
        SimpleNamespace(
            kind="only_target",
            key="target-only",
            source_size=0,
            target_size=2,
            source_etag=None,
            target_etag="target-etag",
            compare_by="presence",
        ),
        SimpleNamespace(
            kind="matched",
            key="matched",
            source_size=3,
            target_size=3,
            source_etag="same",
            target_etag="same",
            compare_by="etag",
        ),
        SimpleNamespace(
            kind="different",
            key="different",
            source_size=4,
            target_size=5,
            source_etag="source-different",
            target_etag="target-different",
            compare_by="size",
        ),
    ]
    copied_batches: list[list[str]] = []
    deleted_batches: list[list[str]] = []
    event_metadata: list[dict[str, object]] = []

    service._context_client = lambda *_args, **_kwargs: SimpleNamespace()  # type: ignore[method-assign]
    service._iter_bucket_diff_entries = lambda *_args, **_kwargs: iter(entries)  # type: ignore[method-assign]

    def _run_copy_actions(*args, **kwargs):
        keys = list(args[4])
        copied_batches.append(keys)
        kwargs["on_progress"](copied_inc=len(keys))
        return len(keys)

    def _run_delete_actions(*args, **kwargs):
        keys = list(args[2])
        deleted_batches.append(keys)
        kwargs["on_progress"](deleted_inc=len(keys))
        return len(keys)

    service._run_copy_actions = _run_copy_actions  # type: ignore[method-assign]
    service._run_delete_actions = _run_delete_actions  # type: ignore[method-assign]
    service._add_event = (  # type: ignore[method-assign]
        lambda *_args, **kwargs: event_metadata.append(kwargs["metadata"])
    )
    _install_in_memory_sync_checkpoints(service, migration, item)

    copied, deleted, diff = service._sync_bucket(
        source_ctx,
        target_ctx,
        source_bucket="bucket-a",
        target_bucket="bucket-b",
        allow_delete=True,
        parallelism_max=4,
        migration=migration,
        item=item,
        control_check=lambda: "run",
    )

    assert copied == 2
    assert deleted == 1
    assert copied_batches == [["source-only", "different"]]
    assert deleted_batches == [["target-only"]]
    assert (diff.source_count, diff.target_count, diff.matched_count) == (3, 3, 1)
    assert (diff.only_source_count, diff.only_target_count, diff.different_count) == (1, 1, 1)
    assert diff.sample["only_source_sample"] == ["source-only"]
    assert diff.sample["only_target_sample"] == ["target-only"]
    assert diff.sample["different_sample"] == [
        {
            "key": "different",
            "source_size": 4,
            "target_size": 5,
            "source_etag": "source-different",
            "target_etag": "target-different",
            "compare_by": "size",
        }
    ]
    assert item.objects_copied == 2
    assert item.objects_deleted == 1
    assert event_metadata == [
        {
            "copied": 2,
            "deleted": 1,
            "allow_delete": True,
            "same_endpoint_copy": False,
        }
    ]


def test_compare_buckets_streamed_records_current_diff_entries(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace(context_id="src")
    target_ctx = SimpleNamespace(context_id="target")
    entries = [
        SimpleNamespace(
            kind="only_source",
            key="source-only",
            source_size=1,
            target_size=0,
            source_etag="source-etag",
            target_etag=None,
            compare_by="presence",
        ),
        SimpleNamespace(
            kind="only_target",
            key="target-only",
            source_size=0,
            target_size=2,
            source_etag=None,
            target_etag="target-etag",
            compare_by="presence",
        ),
        SimpleNamespace(
            kind="matched",
            key="matched",
            source_size=3,
            target_size=3,
            source_etag="same",
            target_etag="same",
            compare_by="md5",
        ),
        SimpleNamespace(
            kind="different",
            key="different",
            source_size=4,
            target_size=5,
            source_etag="source-different",
            target_etag="target-different",
            compare_by="size",
        ),
    ]

    service._context_client = lambda *_args, **_kwargs: object()  # type: ignore[method-assign]
    service._iter_bucket_diff_entries = lambda *_args, **_kwargs: iter(entries)  # type: ignore[method-assign]

    diff = service._compare_buckets_streamed(
        source_ctx,
        target_ctx,
        source_bucket="bucket-a",
        target_bucket="bucket-b",
        control_check=lambda: "run",
    )

    assert diff is not None
    assert (diff.source_count, diff.target_count, diff.matched_count) == (3, 3, 1)
    assert (diff.only_source_count, diff.only_target_count, diff.different_count) == (1, 1, 1)
    assert diff.sample == {
        "only_source_sample": ["source-only"],
        "only_target_sample": ["target-only"],
        "different_sample": [
            {
                "key": "different",
                "source_size": 4,
                "target_size": 5,
                "source_etag": "source-different",
                "target_etag": "target-different",
                "compare_by": "size",
            }
        ],
    }


def test_sync_bucket_version_aware_cross_endpoint_replays_versions_and_delete_markers(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace(
        context_id="src",
        endpoint="https://source.example.test",
        execution_context=SimpleNamespace(),
    )
    target_ctx = SimpleNamespace(
        context_id="dst",
        endpoint="https://target.example.test",
        execution_context=SimpleNamespace(),
    )
    migration = SimpleNamespace(
        mode="one_shot",
        use_same_endpoint_copy=False,
        auto_grant_source_read_for_copy=False,
        updated_at=None,
    )
    item = SimpleNamespace(
        execution_strategy=_version_aware_execution_strategy(),
        source_snapshot={"versioning": {"status": "Enabled"}},
        replication_state=None,
        objects_copied=0,
        objects_deleted=0,
        updated_at=None,
        pre_sync_done=False,
        read_only_applied=False,
    )

    version_timelines = [
        (
            "doc.txt",
            [
                SimpleNamespace(
                    key="doc.txt",
                    version_id="v1",
                    is_delete_marker=False,
                    is_latest=False,
                    last_modified=datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc),
                ),
                SimpleNamespace(
                    key="doc.txt",
                    version_id="v2",
                    is_delete_marker=False,
                    is_latest=False,
                    last_modified=datetime(2026, 1, 1, 11, 0, tzinfo=timezone.utc),
                ),
                SimpleNamespace(
                    key="doc.txt",
                    version_id="dm-1",
                    is_delete_marker=True,
                    is_latest=True,
                    last_modified=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
                ),
            ],
        )
    ]
    source_payloads = {
        "v1": b"old-version",
        "v2": b"new-version",
    }
    source_heads = {
        "v1": {
            "ContentLength": len(source_payloads["v1"]),
            "ETag": '"etag-v1"',
            "ContentType": "text/plain",
            "Metadata": {"x-origin": "old"},
            "StorageClass": "STANDARD",
        },
        "v2": {
            "ContentLength": len(source_payloads["v2"]),
            "ETag": '"etag-v2"',
            "ContentType": "text/plain",
            "Metadata": {"x-origin": "new"},
            "StorageClass": "STANDARD",
        },
    }

    class _SourceClient:
        def head_object(self, *, Bucket, Key, VersionId=None):
            assert Bucket == "bucket-a"
            assert Key == "doc.txt"
            return source_heads[VersionId]

        def get_object(self, *, Bucket, Key, VersionId=None):
            assert Bucket == "bucket-a"
            assert Key == "doc.txt"
            return {"Body": io.BytesIO(source_payloads[VersionId])}

        def get_object_tagging(self, *, Bucket, Key, VersionId=None):
            assert Bucket == "bucket-a"
            assert Key == "doc.txt"
            return {"TagSet": [{"Key": "stage", "Value": VersionId}]}

    class _TargetClient:
        def __init__(self):
            self.actions: list[tuple[str, object]] = []

        def upload_fileobj(self, body, bucket_name, key, ExtraArgs=None):
            self.actions.append(("upload", {"bucket": bucket_name, "key": key, "body": body.read(), "extra": ExtraArgs or {}}))

        def delete_object(self, *, Bucket, Key):
            self.actions.append(("delete_marker", {"bucket": Bucket, "key": Key}))

    target_client = _TargetClient()
    source_client = _SourceClient()

    service._context_client = lambda ctx: source_client if ctx.context_id == "src" else target_client  # type: ignore[method-assign]
    service._configuration = SimpleNamespace(set_versioning=lambda *_args, **_kwargs: None)  # type: ignore[assignment]
    service._iter_bucket_version_timelines = lambda *_args, **_kwargs: iter(version_timelines)  # type: ignore[method-assign]
    service._compare_versioned_timelines = lambda *_args, **_kwargs: SimpleNamespace(  # type: ignore[method-assign]
        source_count=0,
        target_count=0,
        matched_count=1,
        different_count=0,
        only_source_count=0,
        only_target_count=0,
        sample={"only_source_sample": [], "only_target_sample": [], "different_sample": []},
    )
    service._purge_target_bucket_for_replay = lambda *_args, **_kwargs: (2, 1)  # type: ignore[method-assign]
    service._add_event = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    _install_in_memory_sync_checkpoints(service, migration, item)

    copied, deleted, diff = service._sync_bucket(
        source_ctx,
        target_ctx,
        source_bucket="bucket-a",
        target_bucket="bucket-b",
        allow_delete=True,
        parallelism_max=4,
        migration=migration,
        item=item,
        control_check=lambda: "run",
    )

    assert copied == 3
    assert deleted == 3
    assert item.objects_copied == 3
    assert item.objects_deleted == 3
    assert item.updated_at is not None
    assert diff.matched_count == 1
    assert [entry[0] for entry in target_client.actions] == ["upload", "upload", "delete_marker"]
    assert target_client.actions[0][1]["body"] == b"old-version"
    assert target_client.actions[1][1]["body"] == b"new-version"
    assert target_client.actions[0][1]["extra"]["Metadata"] == {"x-origin": "old"}
    assert target_client.actions[1][1]["extra"]["Tagging"] == "stage=v2"


def test_stream_copy_object_preserves_headers_metadata_and_tags(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace(
        context_id="src",
        endpoint="https://source.example.test",
        execution_context=SimpleNamespace(),
    )
    target_ctx = SimpleNamespace(
        context_id="dst",
        endpoint="https://target.example.test",
        execution_context=SimpleNamespace(),
    )

    class _SourceClient:
        def head_object(self, *, Bucket, Key, VersionId=None):
            assert Bucket == "bucket-a"
            assert Key == "doc.txt"
            assert VersionId is None
            return {
                "ContentType": "text/plain",
                "CacheControl": "max-age=60",
                "ContentLanguage": "fr",
                "Metadata": {"x-origin": "suite"},
            }

        def get_object(self, *, Bucket, Key):
            assert Bucket == "bucket-a"
            assert Key == "doc.txt"
            return {"Body": io.BytesIO(b"payload")}

        def get_object_tagging(self, *, Bucket, Key, VersionId=None):
            assert Bucket == "bucket-a"
            assert Key == "doc.txt"
            assert VersionId is None
            return {"TagSet": [{"Key": "suite", "Value": "functional"}]}

    class _TargetClient:
        def __init__(self):
            self.uploads: list[dict[str, object]] = []

        def upload_fileobj(self, body, bucket_name, key, ExtraArgs=None):
            self.uploads.append(
                {
                    "bucket": bucket_name,
                    "key": key,
                    "body": body.read(),
                    "extra": ExtraArgs or {},
                }
            )

    target_client = _TargetClient()
    source_client = _SourceClient()

    service._context_client = lambda ctx: source_client if ctx.context_id == "src" else target_client  # type: ignore[method-assign]

    service._stream_copy_object(
        source_ctx,
        target_ctx,
        source_bucket="bucket-a",
        target_bucket="bucket-b",
        key="doc.txt",
    )

    assert target_client.uploads == [
        {
            "bucket": "bucket-b",
            "key": "doc.txt",
            "body": b"payload",
            "extra": {
                "ContentType": "text/plain",
                "CacheControl": "max-age=60",
                "ContentLanguage": "fr",
                "Metadata": {"x-origin": "suite"},
                "Tagging": "suite=functional",
            },
        }
    ]


def test_version_replay_sort_key_orders_objects_before_delete_markers_for_same_timestamp(db_session):
    service = BucketMigrationService(db_session)
    same_ts = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    ordered = sorted(
        [
            SimpleNamespace(
                key="doc.txt",
                version_id="delete",
                is_delete_marker=True,
                last_modified=same_ts,
                order_index=6,
            ),
            SimpleNamespace(
                key="doc.txt",
                version_id="newer-object",
                is_delete_marker=False,
                last_modified=same_ts,
                order_index=0,
            ),
            SimpleNamespace(
                key="doc.txt",
                version_id="older-object",
                is_delete_marker=False,
                last_modified=same_ts,
                order_index=1,
            ),
        ],
        key=service._version_replay_sort_key,
    )

    assert [entry.version_id for entry in ordered] == ["older-object", "newer-object", "delete"]


def test_sync_bucket_version_aware_same_endpoint_uses_copy_source_version_id(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace(
        context_id="src",
        endpoint="https://same.example.test",
        execution_context=SimpleNamespace(),
    )
    target_ctx = SimpleNamespace(
        context_id="dst",
        endpoint="https://same.example.test",
        execution_context=SimpleNamespace(),
    )
    migration = SimpleNamespace(
        mode="one_shot",
        use_same_endpoint_copy=True,
        auto_grant_source_read_for_copy=False,
        updated_at=None,
    )
    item = SimpleNamespace(
        execution_strategy=_version_aware_execution_strategy(),
        source_snapshot={"versioning": {"status": "Enabled"}},
        replication_state=None,
        objects_copied=0,
        objects_deleted=0,
        updated_at=None,
        pre_sync_done=False,
        read_only_applied=False,
    )
    version_timelines = [
        (
            "doc.txt",
            [
                SimpleNamespace(
                    key="doc.txt",
                    version_id="v1",
                    is_delete_marker=False,
                    is_latest=True,
                    last_modified=datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc),
                ),
            ],
        )
    ]

    class _SourceClient:
        def head_object(self, *, Bucket, Key, VersionId=None):
            assert Bucket == "bucket-a"
            assert Key == "doc.txt"
            return {"ETag": '"etag-v1"', "StorageClass": "STANDARD", "ContentLength": 3}

    class _TargetClient:
        def __init__(self):
            self.copy_requests: list[dict[str, object]] = []

        def copy_object(self, **kwargs):
            self.copy_requests.append(kwargs)
            return {"VersionId": "target-v1"}

    source_client = _SourceClient()
    target_client = _TargetClient()

    service._context_client = lambda ctx: source_client if ctx.context_id == "src" else target_client  # type: ignore[method-assign]
    service._configuration = SimpleNamespace(set_versioning=lambda *_args, **_kwargs: None)  # type: ignore[assignment]
    service._iter_bucket_version_timelines = lambda *_args, **_kwargs: iter(version_timelines)  # type: ignore[method-assign]
    service._compare_versioned_timelines = lambda *_args, **_kwargs: SimpleNamespace(  # type: ignore[method-assign]
        source_count=1,
        target_count=1,
        matched_count=1,
        different_count=0,
        only_source_count=0,
        only_target_count=0,
        sample={"only_source_sample": [], "only_target_sample": [], "different_sample": []},
    )
    service._purge_target_bucket_for_replay = lambda *_args, **_kwargs: (0, 0)  # type: ignore[method-assign]
    service._add_event = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    _install_in_memory_sync_checkpoints(service, migration, item)

    copied, deleted, _diff = service._sync_bucket(
        source_ctx,
        target_ctx,
        source_bucket="bucket-a",
        target_bucket="bucket-b",
        allow_delete=True,
        parallelism_max=4,
        migration=migration,
        item=item,
        control_check=lambda: "run",
    )

    assert copied == 1
    assert deleted == 0
    assert target_client.copy_requests == [
        {
            "Bucket": "bucket-b",
            "Key": "doc.txt",
            "CopySource": {"Bucket": "bucket-a", "Key": "doc.txt", "VersionId": "v1"},
            "MetadataDirective": "COPY",
            "TaggingDirective": "COPY",
            "StorageClass": "STANDARD",
        }
    ]


def test_sync_bucket_version_aware_presync_stores_watermark_and_cutover_replays_only_delta(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace(
        context_id="src",
        endpoint="https://source.example.test",
        execution_context=SimpleNamespace(),
    )
    target_ctx = SimpleNamespace(
        context_id="dst",
        endpoint="https://target.example.test",
        execution_context=SimpleNamespace(),
    )
    migration = SimpleNamespace(
        mode="pre_sync",
        use_same_endpoint_copy=False,
        auto_grant_source_read_for_copy=False,
        updated_at=None,
    )
    item = SimpleNamespace(
        execution_strategy=_version_aware_execution_strategy(),
        source_snapshot={"versioning": {"status": "Enabled"}},
        replication_state=None,
        objects_copied=0,
        objects_deleted=0,
        updated_at=None,
        pre_sync_done=False,
        read_only_applied=False,
    )

    first_pass_timelines = [
        (
            "doc.txt",
            [
                SimpleNamespace(
                    key="doc.txt",
                    version_id="v1",
                    is_delete_marker=False,
                    is_latest=False,
                    last_modified=datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc),
                ),
                SimpleNamespace(
                    key="doc.txt",
                    version_id="v2",
                    is_delete_marker=False,
                    is_latest=True,
                    last_modified=datetime(2026, 1, 1, 11, 0, tzinfo=timezone.utc),
                ),
            ],
        )
    ]
    second_pass_timelines = [
        (
            "doc.txt",
            [
                SimpleNamespace(
                    key="doc.txt",
                    version_id="v1",
                    is_delete_marker=False,
                    is_latest=False,
                    last_modified=datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc),
                ),
                SimpleNamespace(
                    key="doc.txt",
                    version_id="v2",
                    is_delete_marker=False,
                    is_latest=False,
                    last_modified=datetime(2026, 1, 1, 11, 0, tzinfo=timezone.utc),
                ),
                SimpleNamespace(
                    key="doc.txt",
                    version_id="v3",
                    is_delete_marker=False,
                    is_latest=True,
                    last_modified=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
                ),
            ],
        )
    ]
    source_payloads = {"v1": b"one", "v2": b"two", "v3": b"three"}

    class _SourceClient:
        def head_object(self, *, Bucket, Key, VersionId=None):
            return {"ETag": f'"etag-{VersionId}"', "ContentLength": len(source_payloads[VersionId]), "Metadata": {}}

        def get_object(self, *, Bucket, Key, VersionId=None):
            return {"Body": io.BytesIO(source_payloads[VersionId])}

        def get_object_tagging(self, *, Bucket, Key, VersionId=None):
            return {"TagSet": []}

    class _TargetClient:
        def __init__(self):
            self.upload_bodies: list[bytes] = []

        def upload_fileobj(self, body, bucket_name, key, ExtraArgs=None):
            self.upload_bodies.append(body.read())

    source_client = _SourceClient()
    target_client = _TargetClient()
    set_versioning_calls: list[bool] = []
    timeline_state = {"current": first_pass_timelines}

    service._context_client = lambda ctx: source_client if ctx.context_id == "src" else target_client  # type: ignore[method-assign]
    service._configuration = SimpleNamespace(set_versioning=lambda *_args, **kwargs: set_versioning_calls.append(bool(kwargs.get("enabled"))))  # type: ignore[assignment]
    service._iter_bucket_version_timelines = lambda *_args, **_kwargs: iter(timeline_state["current"])  # type: ignore[method-assign]
    service._compare_versioned_timelines = lambda *_args, **_kwargs: SimpleNamespace(  # type: ignore[method-assign]
        source_count=1,
        target_count=1,
        matched_count=1,
        different_count=0,
        only_source_count=0,
        only_target_count=0,
        sample={"only_source_sample": [], "only_target_sample": [], "different_sample": []},
    )
    service._purge_target_bucket_for_replay = lambda *_args, **_kwargs: (0, 0)  # type: ignore[method-assign]
    service._add_event = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    _install_in_memory_sync_checkpoints(service, migration, item)

    copied_pre, deleted_pre, _ = service._sync_bucket(
        source_ctx,
        target_ctx,
        source_bucket="bucket-a",
        target_bucket="bucket-b",
        allow_delete=False,
        parallelism_max=4,
        migration=migration,
        item=item,
        control_check=lambda: "run",
    )

    assert copied_pre == 2
    watermark = (item.replication_state or {}).get("pre_sync_watermark")
    assert watermark is not None
    item.pre_sync_done = True
    item.read_only_applied = True
    timeline_state["current"] = second_pass_timelines

    copied_cutover, deleted_cutover, _ = service._sync_bucket(
        source_ctx,
        target_ctx,
        source_bucket="bucket-a",
        target_bucket="bucket-b",
        allow_delete=True,
        parallelism_max=4,
        migration=migration,
        item=item,
        control_check=lambda: "run",
    )

    assert deleted_pre == 0
    assert copied_cutover == 1
    assert deleted_cutover == 0
    assert target_client.upload_bodies == [b"one", b"two", b"three"]
    assert set_versioning_calls == [True, True]


def test_sync_bucket_version_aware_cutover_fallbacks_purge_before_full_replay(
    db_session,
):
    cases = [
        (None, "cutover_full_missing_watermark"),
        (
            {
                "cutover_attempted": True,
                "pre_sync_watermark": {
                    "last_modified": "2026-01-01T10:00:00Z"
                }
            },
            "cutover_full_retry",
        ),
    ]

    for replication_state, expected_replay_mode in cases:
        service = BucketMigrationService(db_session)
        source_ctx = SimpleNamespace(
            context_id="src",
            endpoint="https://source.example.test",
            execution_context=SimpleNamespace(),
        )
        target_ctx = SimpleNamespace(
            context_id="dst",
            endpoint="https://target.example.test",
            execution_context=SimpleNamespace(),
        )
        migration = SimpleNamespace(
            mode="pre_sync",
            use_same_endpoint_copy=False,
            auto_grant_source_read_for_copy=False,
            updated_at=None,
        )
        item = SimpleNamespace(
            execution_strategy=_version_aware_execution_strategy(),
            source_snapshot={"versioning": {"status": "Enabled"}},
            replication_state=replication_state,
            objects_copied=0,
            objects_deleted=0,
            updated_at=None,
            pre_sync_done=True,
            read_only_applied=True,
        )
        purge_calls: list[str] = []
        replay_watermarks: list[object] = []
        event_metadata: list[dict[str, object]] = []

        service._configuration = SimpleNamespace(  # type: ignore[assignment]
            set_versioning=lambda *_args, **_kwargs: None
        )

        def purge_target(*_args, **_kwargs):
            purge_calls.append("purged")
            return 2, 1

        def replay_versions(*_args, **kwargs):
            replay_watermarks.append(kwargs["watermark"])
            return 0, None

        def compare_timelines(*_args, **_kwargs):
            return SimpleNamespace(
                source_count=0,
                target_count=0,
                matched_count=0,
                different_count=0,
                only_source_count=0,
                only_target_count=0,
                sample={
                    "only_source_sample": [],
                    "only_target_sample": [],
                    "different_sample": [],
                },
            )

        def add_event(*_args, **kwargs):
            event_metadata.append(kwargs["metadata"])

        service._purge_target_bucket_for_replay = purge_target  # type: ignore[method-assign]
        service._replay_bucket_versions = replay_versions  # type: ignore[method-assign]
        service._compare_versioned_timelines = compare_timelines  # type: ignore[method-assign]
        service._add_event = add_event  # type: ignore[method-assign]
        _install_in_memory_sync_checkpoints(service, migration, item)

        copied, deleted, _diff = service._sync_bucket(
            source_ctx,
            target_ctx,
            source_bucket="bucket-a",
            target_bucket="bucket-b",
            allow_delete=True,
            parallelism_max=4,
            migration=migration,
            item=item,
            control_check=lambda: "run",
        )

        assert (copied, deleted) == (0, 3)
        assert purge_calls == ["purged"]
        assert replay_watermarks == [None]
        assert event_metadata == [
            {
                "copied": 0,
                "deleted": 3,
                "same_endpoint_copy": False,
                "replay_mode": expected_replay_mode,
                "version_aware": True,
            }
        ]


def test_compare_versioned_timelines_streams_large_key_sets_and_limits_samples(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace(context_id="src")
    target_ctx = SimpleNamespace(context_id="target")
    source_timelines = [
        (f"common-{index:03d}", [_version_entry(f"common-{index:03d}", f"sv-{index:03d}")])
        for index in range(5)
    ]
    source_timelines.extend(
        (f"only-source-{index:03d}", [_version_entry(f"only-source-{index:03d}", f"sv-only-{index:03d}")])
        for index in range(250)
    )
    target_timelines = [
        (f"common-{index:03d}", [_version_entry(f"common-{index:03d}", f"tv-{index:03d}")])
        for index in range(5)
    ]
    target_timelines.extend(
        (f"only-target-{index:03d}", [_version_entry(f"only-target-{index:03d}", f"tv-only-{index:03d}")])
        for index in range(205)
    )
    source_timelines.sort(key=lambda item: item[0])
    target_timelines.sort(key=lambda item: item[0])
    control_checks = {"count": 0}

    service._context_client = lambda _ctx: object()  # type: ignore[method-assign]
    service._iter_bucket_version_timelines = (  # type: ignore[method-assign]
        lambda ctx, *_args, **_kwargs: iter(source_timelines if ctx.context_id == "src" else target_timelines)
    )
    service._versioned_object_details = lambda *_args, **_kwargs: _version_details(size=1)  # type: ignore[method-assign]

    def control_check() -> str:
        control_checks["count"] += 1
        return "run"

    diff = service._compare_versioned_timelines(
        source_ctx,
        target_ctx,
        source_bucket="bucket-a",
        target_bucket="bucket-b",
        control_check=control_check,
    )

    assert diff is not None
    assert diff.source_count == 255
    assert diff.target_count == 210
    assert diff.matched_count == 5
    assert diff.only_source_count == 250
    assert diff.only_target_count == 205
    assert len(diff.sample["only_source_sample"]) == 200
    assert len(diff.sample["only_target_sample"]) == 200
    assert control_checks["count"] >= 2


def test_iter_merged_version_timelines_classifies_union_keys(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace(context_id="src")
    target_ctx = SimpleNamespace(context_id="target")
    source_timelines = [
        ("a", [_version_entry("a", "sv-a")]),
        ("c", [_version_entry("c", "sv-c")]),
    ]
    target_timelines = [
        ("b", [_version_entry("b", "tv-b")]),
        ("c", [_version_entry("c", "tv-c")]),
    ]
    service._iter_bucket_version_timelines = (  # type: ignore[method-assign]
        lambda ctx, *_args, **_kwargs: iter(source_timelines if ctx.context_id == "src" else target_timelines)
    )

    merged = list(
        service._iter_merged_version_timelines(
            source_ctx,
            target_ctx,
            source_bucket="bucket-a",
            target_bucket="bucket-b",
        )
    )

    assert [
        (kind, key, source_timeline is not None, target_timeline is not None)
        for kind, key, source_timeline, target_timeline in merged
    ] == [
        ("only_source", "a", True, False),
        ("only_target", "b", False, True),
        ("both", "c", True, True),
    ]


def test_strong_verify_current_candidates_filters_and_batches_size_matches(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace(context_id="src")
    target_ctx = SimpleNamespace(context_id="target")
    source_client = object()
    target_client = object()
    entries = [
        SimpleNamespace(kind="matched", key="a", compare_by="size"),
        SimpleNamespace(kind="matched", key="etag-match", compare_by="etag"),
        SimpleNamespace(kind="only_source", key="source-only", compare_by="size"),
        SimpleNamespace(kind="matched", key="b", compare_by="size"),
    ]
    verified_batches: list[list[str]] = []

    service._context_client = (  # type: ignore[method-assign]
        lambda ctx: source_client if ctx.context_id == "src" else target_client
    )
    service._iter_bucket_diff_entries = lambda *_args, **_kwargs: iter(entries)  # type: ignore[method-assign]

    def fake_strong_verify(*_args, keys, **_kwargs):
        verified_batches.append(list(keys))
        return len(keys), [], {"head_checksum": len(keys), "stream_sha256": 0}

    service._strong_verify_size_only_objects = fake_strong_verify  # type: ignore[method-assign]

    result = service._strong_verify_size_only_candidates_streamed(
        source_ctx,
        target_ctx,
        source_bucket="bucket-a",
        target_bucket="bucket-b",
        parallelism_max=2,
        control_check=lambda: "run",
    )

    assert result == (2, 2, [], {"head_checksum": 2, "stream_sha256": 0})
    assert verified_batches == [["a", "b"]]


def test_strong_verify_current_candidates_flushes_full_and_tail_batches(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace(context_id="src")
    target_ctx = SimpleNamespace(context_id="target")
    service._context_client = lambda _ctx: object()  # type: ignore[method-assign]
    service._iter_bucket_diff_entries = lambda *_args, **_kwargs: iter(  # type: ignore[method-assign]
        [
            SimpleNamespace(kind="matched", key=key, compare_by="size")
            for key in ("a", "b", "c")
        ]
    )
    verified_batches: list[list[str]] = []

    def fake_strong_verify(*_args, keys, **_kwargs):
        verified_batches.append(list(keys))
        return len(keys), [], {"head_checksum": len(keys), "stream_sha256": 0}

    service._strong_verify_size_only_objects = fake_strong_verify  # type: ignore[method-assign]

    with patch(
        "app.services.bucket_migration.execution_object_verification.RUN_ACTIONS_CHUNK_SIZE_MULTIPLIER",
        2,
    ):
        result = service._strong_verify_size_only_candidates_streamed(
            source_ctx,
            target_ctx,
            source_bucket="bucket-a",
            target_bucket="bucket-b",
            parallelism_max=1,
            control_check=lambda: "run",
        )

    assert result == (3, 3, [], {"head_checksum": 3, "stream_sha256": 0})
    assert verified_batches == [["a", "b"], ["c"]]


def test_strong_verify_current_candidate_scan_stops_before_flushing_on_pause(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace(context_id="src")
    target_ctx = SimpleNamespace(context_id="target")
    service._context_client = lambda _ctx: object()  # type: ignore[method-assign]
    service._iter_bucket_diff_entries = lambda *_args, **_kwargs: iter(  # type: ignore[method-assign]
        [SimpleNamespace(kind="matched", key="a", compare_by="size")]
    )
    verifier = Mock(side_effect=AssertionError("verification must not run after pause"))
    service._strong_verify_size_only_objects = verifier  # type: ignore[method-assign]

    with patch(
        "app.services.bucket_migration.execution_object_verification.DIFF_CONTROL_CHECK_INTERVAL_OBJECTS",
        1,
    ):
        result = service._strong_verify_size_only_candidates_streamed(
            source_ctx,
            target_ctx,
            source_bucket="bucket-a",
            target_bucket="bucket-b",
            parallelism_max=2,
            control_check=lambda: "pause",
        )

    assert result == (-1, 0, [], {"head_checksum": 0, "stream_sha256": 0})
    verifier.assert_not_called()


def test_strong_verify_streamed_dispatches_version_aware_strategy(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace(context_id="src")
    target_ctx = SimpleNamespace(context_id="target")
    expected = (3, 2, ["failed"], {"head_checksum": 1, "stream_sha256": 1})
    verifier = Mock(return_value=expected)
    service._strong_verify_version_aware_candidates = verifier  # type: ignore[method-assign]
    control_check = lambda: "run"

    result = service._strong_verify_size_only_candidates_streamed(
        source_ctx,
        target_ctx,
        source_bucket="bucket-a",
        target_bucket="bucket-b",
        strategy="version_aware",
        parallelism_max=4,
        control_check=control_check,
    )

    assert result == expected
    verifier.assert_called_once_with(
        source_ctx,
        target_ctx,
        source_bucket="bucket-a",
        target_bucket="bucket-b",
        parallelism_max=4,
        control_check=control_check,
    )


def test_strong_verify_version_aware_candidates_streams_pairs_in_batches(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace(context_id="src")
    target_ctx = SimpleNamespace(context_id="target")
    source_timelines = [
        (f"common-{index:03d}", [_version_entry(f"common-{index:03d}", f"sv-{index:03d}")])
        for index in range(5)
    ]
    target_timelines = [
        (f"common-{index:03d}", [_version_entry(f"common-{index:03d}", f"tv-{index:03d}")])
        for index in range(5)
    ]
    verified_pairs: list[tuple[str, str | None, str | None]] = []

    service._context_client = lambda _ctx: object()  # type: ignore[method-assign]
    service._iter_bucket_version_timelines = (  # type: ignore[method-assign]
        lambda ctx, *_args, **_kwargs: iter(source_timelines if ctx.context_id == "src" else target_timelines)
    )
    service._versioned_object_details = lambda *_args, **_kwargs: _version_details(size=1)  # type: ignore[method-assign]
    service._compare_versioned_timelines = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("full diff should not be materialized"))
    )

    def fake_strong_verify(
        _source_ctx,
        _target_ctx,
        _source_bucket,
        _target_bucket,
        key,
        *,
        source_version_id=None,
        target_version_id=None,
        **_kwargs,
    ):
        verified_pairs.append((key, source_version_id, target_version_id))
        return True, "stream_sha256"

    service._strong_verify_single_object = fake_strong_verify  # type: ignore[method-assign]

    size_only_count, verified_count, failed_keys, method_counts = service._strong_verify_version_aware_candidates(
        source_ctx,
        target_ctx,
        source_bucket="bucket-a",
        target_bucket="bucket-b",
        parallelism_max=2,
        control_check=lambda: "run",
    )

    assert size_only_count == 5
    assert verified_count == 5
    assert failed_keys == []
    assert method_counts == {"head_checksum": 0, "stream_sha256": 5}
    assert sorted(verified_pairs) == [
        (f"common-{index:03d}", f"sv-{index:03d}", f"tv-{index:03d}")
        for index in range(5)
    ]


def test_strong_verify_version_aware_pause_does_not_flush_partial_batch(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace(context_id="src")
    target_ctx = SimpleNamespace(context_id="target")

    def pairs(*_args, **_kwargs):
        yield VersionTimelineDiffKey(
            key="pending",
            source_version_id="source-v1",
            target_version_id="target-v1",
        )
        raise MigrationControlRequested("pause")

    service._iter_version_aware_size_only_pairs = pairs  # type: ignore[method-assign]
    verifier = Mock(side_effect=AssertionError("partial batch must not be flushed after pause"))
    service._strong_verify_single_object = verifier  # type: ignore[method-assign]

    result = service._strong_verify_version_aware_candidates(
        source_ctx,
        target_ctx,
        source_bucket="bucket-a",
        target_bucket="bucket-b",
        parallelism_max=2,
        control_check=lambda: "run",
    )

    assert result == (-1, 0, [], {"head_checksum": 0, "stream_sha256": 0})
    verifier.assert_not_called()


def test_replay_bucket_versions_returns_incremental_watermark(db_session):
    service = BucketMigrationService(db_session)
    source_ctx = SimpleNamespace(context_id="src")
    target_ctx = SimpleNamespace(context_id="target")
    older = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
    latest = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    timelines = [
        (
            "doc.txt",
            [
                _version_entry("doc.txt", "v1", last_modified=older, is_latest=False, order_index=1),
                _version_entry("doc.txt", "v2", last_modified=latest, is_latest=False, order_index=2),
                _version_entry(
                    "doc.txt",
                    "dm",
                    last_modified=latest,
                    is_delete_marker=True,
                    is_latest=True,
                    order_index=3,
                ),
            ],
        )
    ]

    service._context_client = lambda _ctx: object()  # type: ignore[method-assign]
    service._iter_bucket_version_timelines = lambda *_args, **_kwargs: iter(timelines)  # type: ignore[method-assign]
    service._copy_object = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._replay_delete_marker = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    copied, watermark = service._replay_bucket_versions(
        source_ctx,
        target_ctx,
        source_bucket="bucket-a",
        target_bucket="bucket-b",
        same_endpoint_copy=False,
        watermark=None,
        control_check=lambda: "run",
    )

    assert copied == 3
    assert watermark == {
        "last_modified": latest.isoformat(),
        "tie_entries": [
            {"key": "doc.txt", "version_id": "v2", "is_delete_marker": False},
            {"key": "doc.txt", "version_id": "dm", "is_delete_marker": True},
        ],
    }


def test_iter_bucket_version_timelines_keeps_key_buffer_across_pages(db_session):
    service = BucketMigrationService(db_session)
    ctx = SimpleNamespace(context_id="src")
    page_1 = {
        "Versions": [
            {
                "Key": "doc.txt",
                "VersionId": "v2",
                "LastModified": datetime(2026, 1, 2, tzinfo=timezone.utc),
                "IsLatest": True,
            }
        ],
        "DeleteMarkers": [],
        "NextKeyMarker": "doc.txt",
        "NextVersionIdMarker": "v2",
    }
    page_2 = {
        "Versions": [
            {
                "Key": "doc.txt",
                "VersionId": "v1",
                "LastModified": datetime(2026, 1, 1, tzinfo=timezone.utc),
                "IsLatest": False,
            },
            {
                "Key": "other.txt",
                "VersionId": "v1",
                "LastModified": datetime(2026, 1, 1, tzinfo=timezone.utc),
                "IsLatest": True,
            },
        ],
        "DeleteMarkers": [],
        "NextKeyMarker": None,
        "NextVersionIdMarker": None,
    }
    calls: list[dict] = []

    class FakeClient:
        def list_object_versions(self, **kwargs):  # noqa: ANN001
            calls.append(kwargs)
            return page_1 if len(calls) == 1 else page_2

    service._context_client = lambda _ctx: FakeClient()  # type: ignore[method-assign]

    timelines = list(service._iter_bucket_version_timelines(ctx, "bucket-a"))

    assert [key for key, _timeline in timelines] == ["doc.txt", "other.txt"]
    assert [entry.version_id for entry in timelines[0][1]] == ["v1", "v2"]
    assert calls[1]["KeyMarker"] == "doc.txt"
    assert calls[1]["VersionIdMarker"] == "v2"


def test_iter_bucket_version_timelines_normalizes_versions_and_delete_markers(db_session):
    service = BucketMigrationService(db_session)
    ctx = SimpleNamespace(context_id="src")
    page = {
        "Versions": [
            {
                "Key": "doc.txt",
                "VersionId": "v2",
                "LastModified": datetime(2026, 1, 2, tzinfo=timezone.utc),
                "IsLatest": False,
                "Size": 20,
                "ETag": '"etag-v2"',
                "StorageClass": "STANDARD",
            },
            {
                "Key": "doc.txt",
                "VersionId": "v1",
                "LastModified": datetime(2026, 1, 1, tzinfo=timezone.utc),
                "IsLatest": False,
                "Size": 10,
            },
            {"Key": "", "VersionId": "invalid"},
        ],
        "DeleteMarkers": [
            {
                "Key": "doc.txt",
                "VersionId": "dm",
                "LastModified": datetime(2026, 1, 3, tzinfo=timezone.utc),
                "IsLatest": True,
            },
            {"Key": "doc.txt", "VersionId": None},
        ],
    }

    class FakeClient:
        def list_object_versions(self, **_kwargs):  # noqa: ANN001
            return page

    service._context_client = lambda _ctx: FakeClient()  # type: ignore[method-assign]

    timelines = list(service._iter_bucket_version_timelines(ctx, "bucket-a"))

    assert len(timelines) == 1
    key, timeline = timelines[0]
    assert key == "doc.txt"
    assert [entry.version_id for entry in timeline] == ["v1", "v2", "dm"]
    assert timeline[1].etag == "etag-v2"
    assert timeline[1].size == 20
    assert timeline[1].storage_class == "STANDARD"
    assert timeline[2].is_delete_marker is True
    assert timeline[2].size == 0
    assert timeline[2].etag is None


def test_finalize_target_versioning_state_suspends_target_for_version_aware_copy_settings(db_session):
    service = BucketMigrationService(db_session)
    migration = SimpleNamespace(copy_bucket_settings=True)
    item = SimpleNamespace(
        execution_strategy=_version_aware_execution_strategy(),
        source_snapshot={"versioning": {"status": "Suspended"}},
        replication_state=None,
    )
    set_versioning_calls: list[bool] = []
    service._configuration = SimpleNamespace(set_versioning=lambda *_args, **kwargs: set_versioning_calls.append(bool(kwargs.get("enabled"))))  # type: ignore[assignment]
    service._add_event = lambda *_args, **_kwargs: None  # type: ignore[method-assign]

    service._finalize_target_versioning_state(SimpleNamespace(), "bucket-b", migration, item)

    assert set_versioning_calls == [False]
    replication_state = item.replication_state or {}
    assert replication_state.get("target_versioning_finalized") == "suspended"


def test_finalize_releases_target_lock_policy(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    service._verify_restored_bucket_policy = lambda *_args, **_kwargs: None
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        mode="one_shot",
        buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
    )
    migration = service.create_migration(payload, user)
    item = migration.items[0]
    item.status = "completed"
    item.step = "completed"
    item.target_lock_applied = True
    item.target_policy_backup = "{}"
    db_session.commit()

    restored: list[str] = []

    def _restore_target_write_lock_policy(_target_account, target_bucket: str, _item):
        restored.append(target_bucket)

    service._restore_target_write_lock_policy = _restore_target_write_lock_policy  # type: ignore[method-assign]

    service._finalize_or_wait_cutover(
        migration,
        target_ctx=SimpleNamespace(execution_context=S3ExecutionContext.from_account(target)),
    )

    assert migration.status == "completed"
    assert restored == ["bucket-a-dst"]
    assert item.target_lock_applied is False
    assert item.target_policy_backup is None


def test_stop_migration_restores_source_and_target_policies(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        mode="one_shot",
        buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
    )
    migration = service.create_migration(payload, user)
    migration.status = "paused"
    item = migration.items[0]
    item.read_only_applied = True
    item.source_policy_backup = "{}"
    item.target_lock_applied = True
    item.target_policy_backup = "{}"
    db_session.commit()

    restored_source: list[str] = []
    restored_target: list[str] = []

    def _restore_target_write_lock_policy(_target_account, target_bucket: str, _item):
        restored_target.append(target_bucket)

    service._restore_checked_policy = lambda _account, bucket, _policy: restored_source.append(bucket)  # type: ignore[method-assign]
    service._restore_target_write_lock_policy = _restore_target_write_lock_policy  # type: ignore[method-assign]
    service._verify_restored_bucket_policy = lambda *_args, **_kwargs: None  # type: ignore[method-assign]

    updated = service.stop_migration(migration.id)
    assert updated.status == "cancel_requested"
    assert not restored_source and not restored_target
    service.run_migration(migration.id)

    db_session.refresh(updated)
    db_session.refresh(item)
    assert updated.status == "canceled"
    assert restored_source == ["bucket-a"]
    assert restored_target == ["bucket-a-dst"]
    assert item.read_only_applied is False
    assert item.source_policy_backup is None
    assert item.target_lock_applied is False
    assert item.target_policy_backup is None








def test_retry_item_queues_failed_bucket_item(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    service._revalidate_transfer_preconditions = Mock()
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        mode="one_shot",
        buckets=[
            BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst"),
            BucketMigrationBucketMapping(source_bucket="bucket-b", target_bucket="bucket-b-dst"),
        ],
    )
    migration = service.create_migration(payload, user)
    migration.status = "completed_with_errors"
    items_by_source = {item.source_bucket: item for item in migration.items}
    failed_item = items_by_source["bucket-a"]
    completed_item = items_by_source["bucket-b"]
    failed_item.status = "failed"
    failed_item.step = "verify"
    failed_item.error_message = "diff not clean"
    completed_item.status = "completed"
    completed_item.step = "completed"
    db_session.commit()

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migration_items",
    ) as statements:
        updated = service.retry_item(migration.id, failed_item.id)
    updated_by_source = {item.source_bucket: item for item in updated.items}
    item = updated_by_source["bucket-a"]

    assert len(statements) >= 2
    service._revalidate_transfer_preconditions.assert_called_once()
    assert updated.status == "queued"
    assert item.status == "pending"
    assert item.step == "sync"
    assert item.error_message is None
    assert item.finished_at is None
    assert updated_by_source["bucket-b"].status == "completed"
    retry_events = [
        event
        for event in updated.events
        if event.message == "Retry requested for bucket item."
    ]
    assert len(retry_events) == 1


def test_retry_failed_items_queues_all_failed_bucket_items(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    service._revalidate_transfer_preconditions = Mock()
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        mode="one_shot",
        buckets=[
            BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst"),
            BucketMigrationBucketMapping(source_bucket="bucket-b", target_bucket="bucket-b-dst"),
        ],
    )
    migration = service.create_migration(payload, user)
    migration.status = "completed_with_errors"
    migration.items[0].status = "failed"
    migration.items[0].step = "sync"
    migration.items[0].error_message = "sync denied"
    migration.items[1].status = "failed"
    migration.items[1].step = "apply_read_only"
    migration.items[1].error_message = "policy denied"
    db_session.commit()

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migration_items",
    ) as statements:
        updated, retried_count = service.retry_failed_items(migration.id)

    assert len(statements) >= 2
    service._revalidate_transfer_preconditions.assert_called_once()
    assert retried_count == 2
    assert updated.status == "queued"
    assert updated.items[0].status == "pending"
    assert updated.items[0].step == "sync"
    assert updated.items[1].status == "pending"
    assert updated.items[1].step == "apply_read_only"
    retry_events = [
        event
        for event in updated.events
        if event.message == "Retry requested for bucket item."
    ]
    assert len(retry_events) == 2
















def test_add_event_sanitizes_exception_text_before_persistence(db_session):
    user = _create_user(db_session)
    source = _create_account(
        db_session,
        name="source",
        endpoint_url="https://source.example.test",
        account_id="RGW001",
    )
    target = _create_account(
        db_session,
        name="target",
        endpoint_url="https://target.example.test",
        account_id="RGW002",
    )
    db_session.commit()
    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            mode="one_shot",
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )

    service._add_event(
        migration,
        level="error",
        message=(
            "request failed password=migration-secret "
            "https://rgw.example.test/path?X-Amz-Signature=deadbeef"
        ),
        metadata={"token": "metadata-secret", "error": "access_key_id=AKIA1234567890ABCDEF"},
    )
    db_session.flush()

    event = db_session.scalar(sa.select(BucketMigrationEvent).order_by(BucketMigrationEvent.id.desc()))
    assert event is not None
    persisted = f"{event.message} {event.event_metadata}"
    assert "migration-secret" not in persisted
    assert "metadata-secret" not in persisted
    assert "AKIA1234567890ABCDEF" not in persisted
    assert "rgw.example.test" not in persisted
    assert "deadbeef" not in persisted


def test_delete_migration_allows_final_statuses_and_draft(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    statuses = ("draft", "completed")
    for index, status in enumerate(statuses, start=1):
        payload = BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            mode="one_shot",
            buckets=[
                BucketMigrationBucketMapping(
                    source_bucket=f"bucket-a-{index}",
                    target_bucket=f"bucket-a-dst-{index}",
                )
            ],
        )
        migration = service.create_migration(payload, user)
        migration.status = status
        db_session.commit()
        migration_id = int(migration.id)

        service.delete_migration(migration_id)

        deleted = db_session.scalar(
            sa.select(BucketMigration).where(BucketMigration.id == migration_id)
        )
        assert deleted is None


def test_delete_migration_retries_sqlite_busy(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            mode="one_shot",
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )
    migration_id = int(migration.id)
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "DELETE FROM bucket_migrations",
    ) as statements:
        service.delete_migration(migration_id)

    assert len(statements) >= 2
    assert db_session.get(BucketMigration, migration_id) is None


def test_delete_migration_rejects_non_final_status(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    payload = BucketMigrationCreateRequest(
        source_context_id=str(source.id),
        target_context_id=str(target.id),
        mode="one_shot",
        buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
    )
    migration = service.create_migration(payload, user)
    migration.status = "running"
    db_session.commit()

    try:
        service.delete_migration(migration.id)
        assert False, "Expected delete_migration to be blocked for non-final status"
    except ValueError as exc:
        assert "can only be deleted from a final status or from draft" in str(exc)


def test_sync_bucket_updates_object_counters_incrementally(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            mode="one_shot",
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )
    item = migration.items[0]
    item.execution_strategy = _current_only_execution_strategy()
    db_session.commit()

    source_ctx = SimpleNamespace(
        context_id=str(source.id),
        execution_context=source,
        endpoint="https://source.example.test",
        region="us-east-1",
        force_path_style=False,
        verify_tls=True,
    )
    target_ctx = SimpleNamespace(
        context_id=str(target.id),
        execution_context=target,
        endpoint="https://target.example.test",
        region="us-east-1",
        force_path_style=False,
        verify_tls=True,
    )

    service._context_client = lambda *_args, **_kwargs: SimpleNamespace()  # type: ignore[method-assign]
    service._iter_bucket_diff_entries = lambda *_args, **_kwargs: iter(  # type: ignore[method-assign]
        [
            SimpleNamespace(
                kind="only_source",
                key=f"object-{index}",
                source_size=1,
                target_size=0,
                source_etag="a" * 32,
                target_etag=None,
                compare_by="presence",
            )
            for index in range(30)
        ]
    )
    service._is_same_endpoint = lambda *_args, **_kwargs: False  # type: ignore[method-assign]
    service._copy_object = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._add_event = lambda *_args, **_kwargs: None  # type: ignore[method-assign]

    commit_calls = {"count": 0}

    def _counting_commit(_connection):
        commit_calls["count"] += 1

    bind = db_session.get_bind()
    sa.event.listen(bind, "commit", _counting_commit)
    try:
        copied, deleted, _diff = service._sync_bucket(
            source_ctx,
            target_ctx,
            source_bucket="bucket-a",
            target_bucket="bucket-a-dst",
            allow_delete=False,
            parallelism_max=8,
            migration=migration,
            item=item,
            control_check=lambda: "run",
        )
    finally:
        sa.event.remove(bind, "commit", _counting_commit)

    db_session.refresh(migration)
    db_session.refresh(item)

    assert copied == 30
    assert deleted == 0
    assert item.objects_copied == 30
    # With throttled progress persistence, we keep one forced progress flush and one final sync commit.
    assert commit_calls["count"] >= 2


def test_sync_bucket_force_flushes_progress_when_pause_is_requested(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            mode="one_shot",
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )
    item = migration.items[0]
    item.execution_strategy = _current_only_execution_strategy()
    db_session.commit()

    source_ctx = SimpleNamespace(
        context_id=str(source.id),
        execution_context=source,
        endpoint="https://source.example.test",
        region="us-east-1",
        force_path_style=False,
        verify_tls=True,
    )
    target_ctx = SimpleNamespace(
        context_id=str(target.id),
        execution_context=target,
        endpoint="https://target.example.test",
        region="us-east-1",
        force_path_style=False,
        verify_tls=True,
    )

    service._context_client = lambda *_args, **_kwargs: SimpleNamespace()  # type: ignore[method-assign]
    service._iter_bucket_diff_entries = lambda *_args, **_kwargs: iter(  # type: ignore[method-assign]
        [
            SimpleNamespace(
                kind="only_source",
                key=f"object-{index}",
                source_size=1,
                target_size=0,
                source_etag="a" * 32,
                target_etag=None,
                compare_by="presence",
            )
            for index in range(5)
        ]
    )
    service._is_same_endpoint = lambda *_args, **_kwargs: False  # type: ignore[method-assign]
    service._copy_object = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._add_event = lambda *_args, **_kwargs: None  # type: ignore[method-assign]

    control_calls = {"count": 0}

    def _control_check() -> str:
        control_calls["count"] += 1
        return "pause" if control_calls["count"] >= 3 else "run"

    copied, deleted, _diff = service._sync_bucket(
        source_ctx,
        target_ctx,
        source_bucket="bucket-a",
        target_bucket="bucket-a-dst",
        allow_delete=False,
        parallelism_max=4,
        migration=migration,
        item=item,
        control_check=_control_check,
    )

    db_session.refresh(item)
    assert copied == -1
    assert deleted == -1
    # Progress already completed before pause must still be visible.
    assert item.objects_copied > 0


def test_run_precheck_executes_target_lock_probe_once_when_required(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            mode="one_shot",
            lock_target_writes=True,
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )

    probe_calls = {"count": 0}

    service._precheck_can_list_bucket = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._count_bucket_objects = lambda *_args, **_kwargs: 3  # type: ignore[method-assign]
    service._precheck_bucket_exists = lambda *_args, **_kwargs: False  # type: ignore[method-assign]
    service._precheck_policy_roundtrip = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._precheck_destination = lambda *_args, **_kwargs: None
    service._inspector.inspect_bucket_state = lambda *_args, **_kwargs: _bucket_profile_stub("bucket-a")  # type: ignore[method-assign]

    def _probe(*_args, **_kwargs):
        assert _args[0].id == migration.id
        probe_calls["count"] += 1

    service._precheck_destination = _probe  # type: ignore[method-assign]

    checked = service.run_precheck(migration.id, active_checks=True)
    assert checked.preparation_status == "ready"
    assert probe_calls["count"] == 1



def test_run_precheck_fails_when_target_lock_probe_fails_in_fail_closed_mode(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            mode="one_shot",
            lock_target_writes=True,
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )

    service._precheck_can_list_bucket = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._count_bucket_objects = lambda *_args, **_kwargs: 3  # type: ignore[method-assign]
    service._precheck_bucket_exists = lambda *_args, **_kwargs: False  # type: ignore[method-assign]
    service._precheck_policy_roundtrip = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._precheck_destination = lambda *_args, **_kwargs: None
    service._inspector.inspect_bucket_state = lambda *_args, **_kwargs: _bucket_profile_stub("bucket-a")  # type: ignore[method-assign]
    service._precheck_destination = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            MigrationPrecheckError("lock probe denied")
        )
    )

    checked = service.run_precheck(migration.id, active_checks=True)
    assert checked.preparation_status == "blocked"
    report = checked.precheck_report or {}
    assert migration_precheck_report_to_view(report).errors >= 1
    checks = report.get("items", [])[0].get("checks", [])
    assert any(
        str(message.get("code", "")) == "target_write_failed"
        for message in checks
        if isinstance(message, dict)
    )



def test_run_precheck_fails_when_target_lock_probe_cleanup_fails_in_fail_closed_mode(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            mode="one_shot",
            lock_target_writes=True,
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )

    service._precheck_can_list_bucket = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._count_bucket_objects = lambda *_args, **_kwargs: 3  # type: ignore[method-assign]
    service._precheck_bucket_exists = lambda *_args, **_kwargs: False  # type: ignore[method-assign]
    service._precheck_policy_roundtrip = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._precheck_destination = lambda *_args, **_kwargs: None
    service._inspector.inspect_bucket_state = lambda *_args, **_kwargs: _bucket_profile_stub("bucket-a")  # type: ignore[method-assign]
    service._precheck_destination = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            MigrationRecoveryError("Target write-lock precheck cleanup failed")
        )
    )

    checked = service.run_precheck(migration.id, active_checks=True)
    assert checked.preparation_status == "blocked"
    report = checked.precheck_report or {}
    assert migration_precheck_report_to_view(report).errors >= 1
    checks = report.get("items", [])[0].get("checks", [])
    assert any(
        "cleanup failed" in str(message.get("message", "")).lower()
        for message in checks
        if isinstance(message, dict)
    )



def test_apply_target_lock_fails_when_lock_cannot_be_applied(db_session):
    user = _create_user(db_session)
    source = _create_account(db_session, name="source", endpoint_url="https://source.example.test", account_id="RGW001")
    target = _create_account(db_session, name="target", endpoint_url="https://target.example.test", account_id="RGW002")
    db_session.commit()

    service = BucketMigrationService(db_session)
    service._verify_restored_bucket_policy = lambda *_args, **_kwargs: None
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            mode="pre_sync",
            lock_target_writes=True,
            buckets=[BucketMigrationBucketMapping(source_bucket="bucket-a", target_bucket="bucket-a-dst")],
        ),
        user,
    )
    item = migration.items[0]
    item.status = "running"
    item.step = "apply_target_lock"
    item.execution_strategy = _current_only_execution_strategy()
    db_session.commit()

    service._apply_target_write_lock_policy = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            MigrationPolicyApplyError("Unable to set destination bucket write-lock: lock denied")
        )
    )
    service._remove_managed_target_write_lock_statement = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._sync_bucket = lambda *_args, **_kwargs: (  # type: ignore[method-assign]
        -1,
        -1,
        SimpleNamespace(
            source_count=0,
            target_count=0,
            matched_count=0,
            different_count=0,
            only_source_count=0,
            only_target_count=0,
            sample={"only_source_sample": [], "only_target_sample": [], "different_sample": []},
        ),
    )

    source_ctx = SimpleNamespace(execution_context=S3ExecutionContext.from_account(source))
    target_ctx = SimpleNamespace(execution_context=S3ExecutionContext.from_account(target))
    control_calls = {"count": 0}

    def _control_check() -> str:
        control_calls["count"] += 1
        return "run" if control_calls["count"] == 1 else "pause"

    try:
        service._run_item(migration, item, source_ctx, target_ctx, control_check=_control_check)
        assert False, "Expected target write-lock application failure to stop the item"
    except RuntimeError as exc:
        assert "Unable to set destination bucket write-lock" in str(exc)

    db_session.refresh(item)
    assert item.status == "running"
    assert item.step == "apply_target_lock"
    assert item.target_lock_applied is False

    warning_event = db_session.scalar(
        sa.select(BucketMigrationEvent)
        .where(
            BucketMigrationEvent.migration_id == migration.id,
            BucketMigrationEvent.item_id == item.id,
            BucketMigrationEvent.level == "warning",
        )
        .order_by(BucketMigrationEvent.id.desc())
    )
    assert warning_event is None


def test_apply_target_lock_sanitizes_apply_and_restore_failures(db_session):
    user = _create_user(db_session)
    source = _create_account(
        db_session,
        name="source-lock-sanitize",
        endpoint_url="https://source.example.test",
        account_id="RGW001",
    )
    target = _create_account(
        db_session,
        name="target-lock-sanitize",
        endpoint_url="https://target.example.test",
        account_id="RGW002",
    )
    db_session.commit()

    service = BucketMigrationService(db_session)
    migration = service.create_migration(
        BucketMigrationCreateRequest(
            source_context_id=str(source.id),
            target_context_id=str(target.id),
            mode="pre_sync",
            lock_target_writes=True,
            buckets=[
                BucketMigrationBucketMapping(
                    source_bucket="bucket-a",
                    target_bucket="bucket-a-dst",
                )
            ],
        ),
        user,
    )
    item = migration.items[0]
    item.target_policy_backup = "{}"
    db_session.commit()

    def fail_after_write_lock_marker(*_args, **_kwargs):
        item.target_lock_applied = True
        raise MigrationPolicyApplyError(
            "secret_key=APPLYSECRET endpoint=https://apply.private.example.test/admin"
        )

    service._apply_target_write_lock_policy = Mock(side_effect=fail_after_write_lock_marker)
    service._restore_target_write_lock_policy = Mock(
        side_effect=RuntimeError(
            "secret_key=RESTORESECRET endpoint=https://restore.private.example.test/admin"
        )
    )

    with pytest.raises(MigrationRecoveryError) as error:
        service._run_apply_target_lock_step(
            migration,
            item,
            service._resolve_context(migration.target_context_id),
        )

    message = str(error.value)
    assert "APPLYSECRET" not in message
    assert "RESTORESECRET" not in message
    assert "apply.private.example.test" not in message
    assert "restore.private.example.test" not in message
    assert message.count("secret_key=<redacted> endpoint=<redacted-url>") == 2


def test_apply_target_lock_does_not_mask_unexpected_runtime_failure(db_session):
    service = BucketMigrationService(db_session)
    migration = SimpleNamespace(id=1, mode="pre_sync")
    item = SimpleNamespace(
        id=1,
        target_bucket="bucket-a-dst",
        target_lock_applied=False,
        target_policy_backup=None,
        updated_at=None,
    )
    target_ctx = SimpleNamespace(execution_context=object())
    removed: list[str] = []

    def fail_after_marker(*_args, **_kwargs):
        item.target_lock_applied = True
        raise RuntimeError("unexpected lock regression")

    service._apply_target_write_lock_policy = fail_after_marker  # type: ignore[method-assign]
    service._remove_managed_target_write_lock_statement = (  # type: ignore[method-assign]
        lambda bucket, _context: removed.append(bucket)
    )
    service._verify_restored_bucket_policy = lambda *_args, **_kwargs: None  # type: ignore[method-assign]
    service._commit = lambda: None  # type: ignore[method-assign]

    def persist_item_checkpoint(_migration_id, _item_id, mutate):
        mutate(migration, item)
        return migration, item

    service._persist_item_checkpoint = persist_item_checkpoint  # type: ignore[method-assign]

    with pytest.raises(RuntimeError, match="^unexpected lock regression$"):
        service._run_apply_target_lock_step(migration, item, target_ctx)

    assert removed == ["bucket-a-dst"]
    assert item.target_lock_applied is False
    assert item.target_policy_backup is None


def test_fail_migration_fatal_marks_failed_and_releases_lease(db_session, monkeypatch):
    monkeypatch.setattr("app.services.webhook_service.validate_webhook_target_url", lambda *_args, **_kwargs: None)
    webhook = WebhookService(db_session).create_endpoint(
        WebhookEndpointPayload(
            name="migration-events",
            url="https://hooks.example.test/migrations",
            enabled=True,
            event_types=[MIGRATION_EVENT_TYPE],
        )
    )
    migration = BucketMigration(
        source_context_id="10",
        target_context_id="20",
        mode="one_shot",
        copy_bucket_settings=False,
        lock_target_writes=True,
        use_same_endpoint_copy=False,
        auto_grant_source_read_for_copy=False,
        status="running",
        parallelism_max=4,
        worker_lease_owner="worker-1",
        worker_lease_until=datetime.now(timezone.utc) + timedelta(minutes=5),
    )
    db_session.add(migration)
    db_session.flush()
    item = BucketMigrationItem(
        migration_id=migration.id,
        source_bucket="bucket-a",
        target_bucket="bucket-a-dst",
        status="running",
        step="sync",
    )
    db_session.add(item)
    db_session.commit()

    service = BucketMigrationService(db_session)
    service.fail_migration_fatal(migration.id, error=RuntimeError("boom"), worker_id="worker-1")

    db_session.refresh(migration)
    db_session.refresh(item)
    assert migration.status == "failed"
    assert migration.worker_lease_owner is None
    assert migration.worker_lease_until is None
    assert migration.error_message and "Fatal migration worker error" in migration.error_message
    assert item.status == "failed"
    event = db_session.scalar(
        sa.select(BucketMigrationEvent)
        .where(BucketMigrationEvent.migration_id == migration.id, BucketMigrationEvent.level == "error")
        .order_by(BucketMigrationEvent.id.desc())
    )
    assert event is not None
    delivery = db_session.scalars(
        sa.select(WebhookDelivery).where(WebhookDelivery.endpoint_id == webhook.id)
    ).one()
    assert delivery.event_type == MIGRATION_EVENT_TYPE
    webhook_migration = delivery.payload["data"]["migration"]
    assert webhook_migration["id"] == migration.id
    assert webhook_migration["total_items"] == 1
    assert webhook_migration["failed_items"] == 1
    assert "delete_source" not in webhook_migration



def test_fail_migration_fatal_retries_sqlite_busy_snapshot(db_session):
    migration = BucketMigration(
        source_context_id="10",
        target_context_id="20",
        mode="one_shot",
        copy_bucket_settings=False,
        lock_target_writes=True,
        use_same_endpoint_copy=False,
        auto_grant_source_read_for_copy=False,
        status="running",
        parallelism_max=4,
        worker_lease_owner="worker-1",
        worker_lease_until=datetime.now(timezone.utc) + timedelta(minutes=5),
    )
    db_session.add(migration)
    db_session.flush()
    item = BucketMigrationItem(
        migration_id=migration.id,
        source_bucket="bucket-a",
        target_bucket="bucket-a-dst",
        status="running",
        step="sync",
    )
    db_session.add(item)
    db_session.commit()

    service = BucketMigrationService(db_session)
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE bucket_migrations",
    ) as statements:
        service.fail_migration_fatal(
            migration.id,
            error=RuntimeError("boom"),
            worker_id="worker-1",
        )

    assert len(statements) >= 2
    db_session.expire_all()
    stored = db_session.get(BucketMigration, migration.id)
    stored_item = db_session.get(BucketMigrationItem, item.id)
    assert stored.status == "failed"
    assert stored.worker_lease_owner is None
    assert stored_item.status == "failed"
    assert db_session.scalar(
        sa.select(sa.func.count())
        .select_from(BucketMigrationEvent)
        .where(BucketMigrationEvent.migration_id == migration.id)
    ) == 1


def test_fail_migration_fatal_is_idempotent_for_final_status(db_session):
    migration = BucketMigration(
        source_context_id="10",
        target_context_id="20",
        mode="one_shot",
        copy_bucket_settings=False,
        lock_target_writes=True,
        use_same_endpoint_copy=False,
        auto_grant_source_read_for_copy=False,
        status="completed",
        parallelism_max=4,
        worker_lease_owner="worker-1",
        worker_lease_until=datetime.now(timezone.utc) + timedelta(minutes=5),
    )
    db_session.add(migration)
    db_session.commit()

    service = BucketMigrationService(db_session)
    service.fail_migration_fatal(migration.id, error=RuntimeError("ignored"), worker_id="worker-1")

    db_session.refresh(migration)
    assert migration.status == "completed"
    assert migration.worker_lease_owner is None



def test_worker_marks_migration_failed_on_fatal_exception(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'worker.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    test_session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    worker = None

    try:
        with test_session_factory() as db:
            bootstrap_app_settings_for_db(db)
            migration = BucketMigration(
                source_context_id="10",
                target_context_id="20",
                mode="one_shot",
                copy_bucket_settings=False,
                lock_target_writes=True,
                use_same_endpoint_copy=False,
                auto_grant_source_read_for_copy=False,
                status="queued",
                parallelism_max=4,
            )
            db.add(migration)
            db.flush()
            db.add(
                BucketMigrationItem(
                    migration_id=migration.id,
                    source_bucket="bucket-a",
                    target_bucket="bucket-a-dst",
                    status="pending",
                    step="create_bucket",
                )
            )
            db.commit()
            migration_id = int(migration.id)

        def _explode_run_migration(self, migration_id: int, *, worker_id=None, lease_seconds=None):
            raise RuntimeError(f"fatal-{migration_id}")

        monkeypatch.setattr(BucketMigrationService, "run_migration", _explode_run_migration)

        worker = BucketMigrationWorker(test_session_factory, poll_interval_seconds=0.05, lease_seconds=60)
        worker.start()
        deadline = time.time() + 2.0
        last_status = None
        while time.time() < deadline:
            with test_session_factory() as db:
                row = db.scalar(sa.select(BucketMigration).where(BucketMigration.id == migration_id))
                assert row is not None
                last_status = row.status
                if row.status == "failed":
                    break
            time.sleep(0.05)
        worker.stop(timeout=1.0)

        with test_session_factory() as db:
            row = db.scalar(sa.select(BucketMigration).where(BucketMigration.id == migration_id))
            assert row is not None
            assert row.status == "failed", f"unexpected status={last_status}"
            assert row.error_message and "Fatal migration worker error" in row.error_message
    finally:
        if worker is not None:
            worker.stop(timeout=1.0)
        engine.dispose()

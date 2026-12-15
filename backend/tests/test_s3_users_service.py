# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations
from datetime import date, datetime, timezone
from types import SimpleNamespace
from typing import Optional

import pytest
from sqlalchemy import func, select

from tests.db_transaction_test_utils import (
    fail_next_sqlite_statement_with_busy_snapshot,
    fail_next_transaction_commit,
)
from tests.feature_policy_fixtures import enable_manager_features
from tests.storage_endpoint_features import persisted_endpoint_features
from app.core.domain_errors import (
    CompensationFailureError,
    S3AccessKeyNotFoundError,
    S3UserNotFoundError,
)
from app.db import (
    CostStorageDaily,
    CostUsageDaily,
    ManagerAccessKeyMetadata,
    BrowserFavorite,
    BucketMigration,
    BucketUsageStatsSnapshot,
    QuotaAlertState,
    QuotaUsageDaily,
    QuotaUsageHourly,
    S3User,
    S3UserDeletion,
    S3UserImportIntent,
    StorageEndpoint,
    User,
    UserNotification,
    UserS3User,
)
from app.core.domain_enums import StorageProvider, UserRole
from app.models.access_key_metadata import AccessKeyMetadataInput
from app.models.s3_user import (
    S3UserCreate,
    S3UserGroupLinkInput,
    S3UserImport,
    S3UserListingRequest,
    S3UserUpdate,
    S3UserUserLinkInput,
)
from app.services import (
    s3_client,
)
from app.services.rgw_admin import RGWAdminClient, RGWAdminError
from app.services.app_settings_service import load_app_settings_for_db
from app.services.s3_execution_context import S3ExecutionContext
from app.services.s3_user_access_key_service import S3UserAccessKeyService
from app.services.s3_user_key_management_service import S3UserKeyManagementService
from app.services.s3_user_metrics_service import S3UserMetricsService
from app.services.s3_user_query_service import S3UserQueryService
from app.services.s3_user_rgw_context_service import S3UserRgwContextService
from app.services.s3_user_update_service import S3UserUpdateService
from app.services.s3_users_service import S3UsersService
from app.services.tags_service import TagsService


def test_s3_user_key_management_service_composes_shared_dependencies(db_session):
    service = S3UserKeyManagementService(db_session)

    assert service.db is db_session
    assert service.repository.db is db_session
    assert service.rgw_context.db is db_session
    assert service.associations.db is db_session
    assert service.query.db is db_session
    assert service.query.repository is service.repository
    assert service.query.rgw_context is service.rgw_context
    assert service.query.associations is service.associations


class FakeRGWAdmin:
    def get_user_by_access_key(self, access_key, **kwargs):
        return {"caps": "users=read,write;accounts=read,write"}

    def __init__(self) -> None:
        self.remote_users: dict[str, dict] = {}
        self.deleted_users: list[str] = []
        self.deleted_keys: list[str] = []
        self.created_keys: list[str] = []
        self.quota_by_uid: dict[str, tuple[bool, int, int]] = {}
        self.bucket_payloads_by_uid: dict[str, dict] = {}
        self.bucket_list_calls: list[dict[str, object]] = []

    def extract_keys(self, data):  # noqa: ANN001
        return RGWAdminClient.extract_keys(self, data)

    def create_user(self, uid: str, display_name: str, email: str = "", tenant: Optional[str] = None):
        if tenant is not None:
            raise RGWAdminError("tenant not supported in fake")
        key = {"access_key": f"AK-{uid}", "secret_key": f"SK-{uid}", "status": "enabled"}
        self.remote_users[uid] = {
            "display_name": display_name,
            "email": email or None,
            "keys": [key],
            "caps": [],
        }
        return {"display_name": display_name, "keys": [dict(key)]}

    def get_user(self, uid: str, tenant: Optional[str] = None, allow_not_found: bool = False):
        if tenant is not None:
            raise RGWAdminError("tenant not supported in fake")
        payload = self.remote_users.get(uid)
        if payload is None:
            return {"not_found": True} if allow_not_found else None
        result = {
            "uid": uid,
            "display_name": payload.get("display_name"),
            "email": payload.get("email"),
            "keys": [dict(entry) for entry in payload.get("keys", [])],
        }
        caps = payload.get("caps")
        if caps:
            result["caps"] = [dict(entry) for entry in caps]
        enabled, size, objects = self.quota_by_uid.get(uid, (False, -1, -1))
        quota = payload.get("user_quota", {"enabled": enabled, "max_size": size, "max_objects": objects})
        if quota is not None:
            result["user_quota"] = dict(quota)
        if "max_buckets" in payload:
            result["max_buckets"] = payload["max_buckets"]
        return result

    def update_user(self, uid: str, *, tenant: Optional[str] = None, max_buckets: int):
        if tenant is not None:
            raise RGWAdminError("tenant not supported in fake")
        self.remote_users[uid]["max_buckets"] = max_buckets
        return {"uid": uid, "max_buckets": max_buckets}

    def create_access_key(self, uid: str, tenant: Optional[str] = None, *, access_key=None, secret_key=None):
        if tenant is not None:
            raise RGWAdminError("tenant not supported in fake")
        payload = self.remote_users.get(uid)
        if payload is None:
            raise RGWAdminError("user not found")
        idx = len(payload.get("keys", [])) + 1
        key = {
            "access_key": access_key or f"ROT-{uid}-{idx}",
            "secret_key": secret_key or f"SEC-{uid}-{idx}",
            "status": "enabled",
        }
        payload.setdefault("keys", []).append(dict(key))
        self.created_keys.append(key["access_key"])
        return {"keys": [dict(key)]}

    def delete_access_key(self, uid: str, access_key: str, tenant: Optional[str] = None):
        if tenant is not None:
            raise RGWAdminError("tenant not supported in fake")
        payload = self.remote_users.get(uid)
        if payload is None:
            raise RGWAdminError("user not found")
        keys = payload.get("keys", [])
        filtered = [entry for entry in keys if entry.get("access_key") != access_key]
        if len(filtered) == len(keys):
            raise RGWAdminError("key not found")
        payload["keys"] = filtered
        self.deleted_keys.append(access_key)

    def set_access_key_status(
        self,
        uid: str,
        access_key: str,
        active: bool,
        tenant: Optional[str] = None,
    ):
        if tenant is not None:
            raise RGWAdminError("tenant not supported in fake")
        payload = self.remote_users.get(uid)
        if payload is None:
            raise RGWAdminError("user not found")
        for key in payload.get("keys", []):
            if key.get("access_key") == access_key:
                key["status"] = "enabled" if active else "disabled"
                return {"ok": True}
        raise RGWAdminError("key not found", status_code=404)

    def set_user_quota(
        self,
        uid: str,
        max_size_bytes: Optional[int] = None,
        max_objects: Optional[int] = None,
        enabled: bool = True,
    ):
        _, previous_size, previous_objects = self.quota_by_uid.get(uid, (False, -1, -1))
        self.quota_by_uid[uid] = (
            enabled,
            previous_size if max_size_bytes is None else max_size_bytes,
            previous_objects if max_objects is None else max_objects,
        )
        return {"ok": True}

    def get_user_quota(self, uid: str, tenant: Optional[str] = None):
        if tenant is not None:
            raise RGWAdminError("tenant not supported in fake")
        enabled, size, objects = self.quota_by_uid.get(uid, (False, -1, -1))
        return (size if enabled and size > 0 else None, objects if enabled and objects > 0 else None)

    def get_all_buckets(self, account_id: Optional[str] = None, uid: Optional[str] = None, with_stats: bool = False):
        self.bucket_list_calls.append({"account_id": account_id, "uid": uid, "with_stats": with_stats})
        return self.bucket_payloads_by_uid.get(uid or "", {"buckets": []})

    def delete_user(self, uid: str, tenant: Optional[str] = None):
        if tenant is not None:
            raise RGWAdminError("tenant not supported in fake")
        if uid not in self.remote_users:
            raise RGWAdminError("user not found")
        self.deleted_users.append(uid)
        self.remote_users.pop(uid, None)


class FakeTenantedRGWAdmin(FakeRGWAdmin):
    def __init__(self):
        super().__init__()
        self.principals: dict[tuple[str, str], dict] = {}
        self.key_creations: list[tuple[str, str]] = []

    def add_principal(self, uid: str, tenant: str):
        self.principals[(tenant, uid)] = {
            "uid": uid, "tenant": tenant,
            "keys": [{"access_key": f"AK-{tenant}-{uid}", "secret_key": "SECRET"}],
        }

    def create_user(self, uid, display_name, email="", tenant=None, **_kwargs):
        normalized_tenant = tenant or ""
        key = {
            "access_key": f"AK-{normalized_tenant}-{uid}",
            "secret_key": f"SK-{normalized_tenant}-{uid}",
            "status": "enabled",
        }
        self.principals[(normalized_tenant, uid)] = {
            "uid": uid,
            "tenant": normalized_tenant,
            "display_name": display_name,
            "email": email or None,
            "keys": [key],
        }
        return {"uid": uid, "tenant": normalized_tenant, "keys": [dict(key)]}

    def get_user(self, uid, tenant=None, allow_not_found=False):
        return self.principals.get((tenant or "", uid))

    def get_user_by_access_key(self, access_key, **kwargs):
        for principal in self.principals.values():
            if any(key["access_key"] == access_key for key in principal["keys"]):
                return principal
        return super().get_user_by_access_key(access_key, **kwargs)

    def create_access_key(self, uid, tenant=None, **kwargs):
        self.key_creations.append((tenant or "", uid))
        principal = self.principals.get((tenant or "", uid))
        if principal is None:
            raise RGWAdminError("Unknown principal")
        access_key = kwargs.get("access_key") or f"NEW-{tenant}-{uid}"
        secret_key = kwargs.get("secret_key") or "NEW-SECRET"
        key = {"access_key": access_key, "secret_key": secret_key}
        principal.setdefault("keys", []).append(dict(key))
        return {"keys": [dict(key)]}

    def delete_user(self, uid, tenant=None):
        key = (tenant or "", uid)
        if key not in self.principals:
            raise RGWAdminError("Unknown principal")
        self.deleted_users.append(uid)
        self.principals.pop(key)

    def get_user_quota(self, uid, tenant=None):
        return None, None


def test_import_same_uid_across_isolated_tenants(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeTenantedRGWAdmin()
    for tenant in ("", "team_a", "team_b"):
        fake.add_principal("analyst", tenant)
    service = _build_service(db_session, monkeypatch, fake)
    settings = load_app_settings_for_db(db_session)
    settings.general.allow_managed_rgw_tenant_creation = True
    monkeypatch.setattr(
        "app.services.s3_user_import_service.load_app_settings_for_db",
        lambda _db: settings,
    )

    items = [S3UserImport(uid=f"{tenant + '$' if tenant else ''}analyst",
                          storage_endpoint_id=endpoint.id) for tenant in ("", "team_a", "team_b")]
    imported = service.import_users(items)

    assert len(imported) == 3
    assert {user.rgw_tenant for user in imported} == {"", "team_a", "team_b"}
    assert db_session.scalar(
        select(func.count())
        .select_from(S3User)
        .where(S3User.rgw_user_uid == "analyst")
    ) == 3
    assert fake.key_creations == [("", "analyst"), ("team_a", "analyst"), ("team_b", "analyst")]
    assert service.import_users(items) == []


@pytest.mark.parametrize(
    ("failure_call", "expected_phase"),
    [
        (3, "creating"),
        (4, "remote_created"),
    ],
)
def test_import_users_recovers_after_commit_failure_without_recreating_remote_key(
    db_session,
    monkeypatch,
    failure_call,
    expected_phase,
):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    fake.remote_users["import-rollback"] = {
        "display_name": "Import Rollback",
        "email": None,
        "keys": [
            {
                "access_key": "PREEXISTING",
                "secret_key": "PREEXISTING-SECRET",
                "status": "enabled",
            }
        ],
    }
    service = _build_service(db_session, monkeypatch, fake)
    settings = load_app_settings_for_db(db_session)
    monkeypatch.setattr(
        "app.services.s3_user_import_service.load_app_settings_for_db",
        lambda _db: settings,
    )
    with fail_next_transaction_commit(db_session, occurrence=failure_call):
        with pytest.raises(RuntimeError, match="commit failed"):
            service.import_users(
                [
                    S3UserImport(
                        uid="import-rollback",
                        storage_endpoint_id=endpoint.id,
                    )
                ]
            )

    intent = db_session.scalar(
        select(S3UserImportIntent).where(
            S3UserImportIntent.storage_endpoint_id == endpoint.id,
            S3UserImportIntent.rgw_user_uid == "import-rollback",
        )
    )
    assert intent is not None
    assert intent.phase == expected_phase
    intent_access_key = intent.access_key_id
    assert fake.created_keys == [intent_access_key]
    assert fake.deleted_keys == []
    assert db_session.scalar(
        select(func.count())
        .select_from(S3User)
        .where(S3User.rgw_user_uid == "import-rollback")
    ) == 0

    imported = service.import_users(
        [
            S3UserImport(
                uid="import-rollback",
                storage_endpoint_id=endpoint.id,
            )
        ]
    )

    assert len(imported) == 1
    stored = db_session.scalar(
        select(S3User).where(S3User.rgw_user_uid == "import-rollback")
    )
    assert stored is not None
    assert stored.rgw_access_key == intent_access_key
    assert fake.created_keys == [intent_access_key]
    assert db_session.scalar(
        select(func.count())
        .select_from(S3UserImportIntent)
        .where(S3UserImportIntent.rgw_user_uid == "import-rollback")
    ) == 0


def test_import_users_retries_busy_remote_checkpoint_without_recreating_key(
    db_session,
    monkeypatch,
):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    fake.remote_users["import-busy"] = {
        "display_name": "Import Busy",
        "email": None,
        "keys": [],
    }
    service = _build_service(db_session, monkeypatch, fake)
    settings = load_app_settings_for_db(db_session)
    monkeypatch.setattr(
        "app.services.s3_user_import_service.load_app_settings_for_db",
        lambda _db: settings,
    )
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE s3_user_import_intents",
        occurrence=2,
    ) as matching_statements:
        imported = service.import_users(
            [S3UserImport(uid="import-busy", storage_endpoint_id=endpoint.id)]
        )

    assert len(imported) == 1
    assert len(fake.created_keys) == 1
    assert len(matching_statements) == 3
    assert db_session.scalar(
        select(func.count())
        .select_from(S3UserImportIntent)
        .where(S3UserImportIntent.rgw_user_uid == "import-busy")
    ) == 0


def test_import_users_retries_busy_intent_claim_before_creating_remote_key(
    db_session,
    monkeypatch,
):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    fake.remote_users["import-claim-busy"] = {
        "display_name": "Import Claim Busy",
        "email": None,
        "keys": [],
    }
    service = _build_service(db_session, monkeypatch, fake)
    settings = load_app_settings_for_db(db_session)
    monkeypatch.setattr(
        "app.services.s3_user_import_service.load_app_settings_for_db",
        lambda _db: settings,
    )
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "INSERT INTO s3_user_import_intents",
    ) as matching_statements:
        imported = service.import_users(
            [S3UserImport(uid="import-claim-busy", storage_endpoint_id=endpoint.id)]
        )

    assert len(imported) == 1
    assert len(fake.created_keys) == 1
    assert len(matching_statements) == 2
    assert db_session.scalar(
        select(func.count())
        .select_from(S3User)
        .where(S3User.rgw_user_uid == "import-claim-busy")
    ) == 1
    assert db_session.scalar(
        select(func.count())
        .select_from(S3UserImportIntent)
        .where(S3UserImportIntent.rgw_user_uid == "import-claim-busy")
    ) == 0


def test_import_users_retries_busy_colliding_credential_rotation_before_remote_create(
    db_session,
    monkeypatch,
):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    fake.remote_users["import-collision-busy"] = {
        "display_name": "Import Collision Busy",
        "email": None,
        "keys": [
            {
                "access_key": "COLLIDING-KEY",
                "secret_key": "REMOTE-EXISTING-SECRET",
                "status": "enabled",
            }
        ],
    }
    service = _build_service(db_session, monkeypatch, fake)
    settings = load_app_settings_for_db(db_session)
    monkeypatch.setattr(
        "app.services.s3_user_import_service.load_app_settings_for_db",
        lambda _db: settings,
    )
    generated_credentials = iter(
        [
            ("COLLIDING-KEY", "PENDING-SECRET"),
            ("ROTATED-FIRST", "ROTATED-FIRST-SECRET"),
            ("ROTATED-RETRY", "ROTATED-RETRY-SECRET"),
        ]
    )
    monkeypatch.setattr(
        "app.services.s3_user_import_service.new_s3_import_credentials",
        lambda: next(generated_credentials),
    )
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE s3_user_import_intents",
    ) as matching_statements:
        imported = service.import_users(
            [S3UserImport(uid="import-collision-busy", storage_endpoint_id=endpoint.id)]
        )

    assert len(imported) == 1
    stored = db_session.scalar(
        select(S3User).where(S3User.rgw_user_uid == "import-collision-busy")
    )
    assert stored is not None
    assert stored.rgw_access_key == "ROTATED-FIRST"
    assert fake.created_keys == ["ROTATED-FIRST"]
    assert len(matching_statements) == 4


def test_import_users_retries_busy_local_persistence_without_recreating_key(
    db_session,
    monkeypatch,
):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    fake.remote_users["import-local-busy"] = {
        "display_name": "Import Local Busy",
        "email": None,
        "keys": [],
    }
    service = _build_service(db_session, monkeypatch, fake)
    settings = load_app_settings_for_db(db_session)
    monkeypatch.setattr(
        "app.services.s3_user_import_service.load_app_settings_for_db",
        lambda _db: settings,
    )
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "INSERT INTO s3_users",
    ) as matching_statements:
        imported = service.import_users(
            [S3UserImport(uid="import-local-busy", storage_endpoint_id=endpoint.id)]
        )

    assert len(imported) == 1
    assert len(fake.created_keys) == 1
    assert len(matching_statements) == 2
    assert db_session.scalar(
        select(func.count())
        .select_from(S3User)
        .where(S3User.rgw_user_uid == "import-local-busy")
    ) == 1
    assert db_session.scalar(
        select(func.count())
        .select_from(S3UserImportIntent)
        .where(S3UserImportIntent.rgw_user_uid == "import-local-busy")
    ) == 0


def test_import_user_rejects_pending_access_key_secret_collision(
    db_session,
    monkeypatch,
):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    fake.remote_users["import-collision"] = {
        "display_name": "Import collision",
        "email": None,
        "keys": [
            {
                "access_key": "COLLIDING-KEY",
                "secret_key": "REMOTE-SECRET",
                "status": "enabled",
            }
        ],
    }
    service = _build_service(db_session, monkeypatch, fake)
    db_session.add(
        S3UserImportIntent(
            storage_endpoint_id=endpoint.id,
            rgw_user_uid="import-collision",
            rgw_tenant="",
            requested_name=None,
            requested_email=None,
            access_key_id="COLLIDING-KEY",
            secret_access_key="PERSISTED-SECRET",
            phase="creating",
        )
    )
    db_session.commit()

    with pytest.raises(
        ValueError,
        match="collides with the pending S3 user import credential",
    ):
        service.import_users(
            [
                S3UserImport(
                    uid="import-collision",
                    storage_endpoint_id=endpoint.id,
                )
            ]
        )

    assert fake.created_keys == []
    assert db_session.scalar(
        select(func.count())
        .select_from(S3User)
        .where(S3User.rgw_user_uid == "import-collision")
    ) == 0


def test_import_users_mid_batch_failure_preserves_durable_intents_for_retry(
    db_session,
    monkeypatch,
):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    for uid in ("import-first", "import-second"):
        fake.remote_users[uid] = {
            "display_name": uid,
            "email": None,
            "keys": [
                {
                    "access_key": f"PRE-{uid}",
                    "secret_key": f"PRE-SECRET-{uid}",
                    "status": "enabled",
                }
            ],
        }
    service = _build_service(db_session, monkeypatch, fake)

    def quota_with_second_failure(uid, _tenant, _admin):
        if uid == "import-second":
            raise RuntimeError("simulated quota lookup failure")
        return None, None

    monkeypatch.setattr(
        service.importer.metrics,
        "get_quota_bytes_with_admin",
        quota_with_second_failure,
    )

    with pytest.raises(RuntimeError, match="simulated quota lookup failure"):
        service.import_users(
            [
                S3UserImport(uid="import-first", storage_endpoint_id=endpoint.id),
                S3UserImport(uid="import-second", storage_endpoint_id=endpoint.id),
            ]
        )

    intents = db_session.scalars(
        select(S3UserImportIntent).order_by(S3UserImportIntent.rgw_user_uid)
    ).all()
    assert [intent.rgw_user_uid for intent in intents] == ["import-first", "import-second"]
    assert all(intent.phase == "remote_created" for intent in intents)
    created_keys = list(fake.created_keys)
    assert len(created_keys) == 2
    assert fake.deleted_keys == []
    assert db_session.scalar(
        select(func.count())
        .select_from(S3User)
        .where(S3User.rgw_user_uid.in_(["import-first", "import-second"]))
    ) == 0

    monkeypatch.setattr(
        service.importer.metrics,
        "get_quota_bytes_with_admin",
        lambda *_args, **_kwargs: (None, None),
    )
    imported = service.import_users(
        [
            S3UserImport(uid="import-first", storage_endpoint_id=endpoint.id),
            S3UserImport(uid="import-second", storage_endpoint_id=endpoint.id),
        ]
    )

    assert len(imported) == 2
    assert fake.created_keys == created_keys
    assert db_session.scalar(select(func.count()).select_from(S3UserImportIntent)) == 0


def test_import_tenanted_user_rejects_when_managed_tenant_creation_disabled(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeTenantedRGWAdmin()
    fake.add_principal("default-user", "")
    fake.add_principal("analyst", "team_a")
    service = _build_service(db_session, monkeypatch, fake)

    with pytest.raises(ValueError, match="Managed RGW tenant creation is disabled"):
        service.import_users(
            [
                S3UserImport(uid="default-user", storage_endpoint_id=endpoint.id),
                S3UserImport(uid="team_a$analyst", storage_endpoint_id=endpoint.id),
            ]
        )

    assert fake.key_creations == []
    assert db_session.scalar(select(func.count()).select_from(S3User)) == 0


def test_pending_tenanted_import_can_finish_after_tenant_creation_is_disabled(
    db_session,
    monkeypatch,
):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeTenantedRGWAdmin()
    fake.add_principal("analyst", "team_a")
    service = _build_service(db_session, monkeypatch, fake)
    settings = load_app_settings_for_db(db_session)
    settings.general.allow_managed_rgw_tenant_creation = True
    monkeypatch.setattr(
        "app.services.s3_user_import_service.load_app_settings_for_db",
        lambda _db: settings,
    )
    with fail_next_transaction_commit(db_session, occurrence=3):
        with pytest.raises(RuntimeError, match="commit failed"):
            service.import_users(
                [S3UserImport(uid="team_a$analyst", storage_endpoint_id=endpoint.id)]
            )

    intent = db_session.scalar(
        select(S3UserImportIntent).where(
            S3UserImportIntent.storage_endpoint_id == endpoint.id,
            S3UserImportIntent.rgw_tenant == "team_a",
            S3UserImportIntent.rgw_user_uid == "analyst",
        )
    )
    assert intent is not None
    assert intent.phase == "creating"
    intent_access_key = intent.access_key_id
    assert fake.key_creations == [("team_a", "analyst")]

    settings.general.allow_managed_rgw_tenant_creation = False
    imported = service.import_users(
        [S3UserImport(uid="team_a$analyst", storage_endpoint_id=endpoint.id)]
    )

    assert len(imported) == 1
    stored = db_session.scalar(
        select(S3User).where(
            S3User.storage_endpoint_id == endpoint.id,
            S3User.rgw_tenant == "team_a",
            S3User.rgw_user_uid == "analyst",
        )
    )
    assert stored is not None
    assert stored.rgw_access_key == intent_access_key
    assert fake.key_creations == [("team_a", "analyst")]
    assert db_session.scalar(select(func.count()).select_from(S3UserImportIntent)) == 0


def test_create_managed_user_rejects_explicit_tenant_when_disabled(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeTenantedRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)

    with pytest.raises(ValueError, match="Managed RGW tenant creation is disabled"):
        service.create_user(
            S3UserCreate(
                name="Tenant blocked",
                uid="blocked-user",
                rgw_tenant="team_a",
                storage_endpoint_id=endpoint.id,
            )
        )

    assert fake.principals == {}


def test_create_managed_user_allows_explicit_tenant_when_enabled(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeTenantedRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    settings = load_app_settings_for_db(db_session)
    settings.general.allow_managed_rgw_tenant_creation = True
    monkeypatch.setattr(
        "app.services.s3_user_provisioning_service.load_app_settings_for_db",
        lambda _db: settings,
    )

    created = service.create_user(
        S3UserCreate(
            name="Tenant allowed",
            uid="tenant-user",
            rgw_tenant="team_a",
            storage_endpoint_id=endpoint.id,
        )
    )

    assert created.rgw_tenant == "team_a"
    assert ("team_a", "tenant-user") in fake.principals


def test_tenanted_key_mutation_requires_exact_remote_identity(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeTenantedRGWAdmin()
    fake.add_principal("analyst", "team_a")
    _patch_rgw_clients(monkeypatch, fake)
    key_service = S3UserKeyManagementService(db_session)
    row = S3User(name="Analyst", rgw_user_uid="analyst", rgw_tenant="team_a",
                 rgw_access_key="AK-team_a-analyst", rgw_secret_key="SECRET",
                 storage_endpoint_id=endpoint.id)
    db_session.add(row)
    db_session.commit()

    fake.principals[("team_a", "analyst")]["tenant"] = "team_b"
    with pytest.raises(ValueError, match="another tenant"):
        key_service.create_access_key_entry(row.id)
    assert fake.key_creations == []

    fake.principals[("team_a", "analyst")]["tenant"] = "team_a"
    created = key_service.create_access_key_entry(row.id)
    assert created.access_key_id == "NEW-team_a-analyst"
    assert fake.key_creations == [("team_a", "analyst")]


def test_import_allows_same_uid_in_another_tenant(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeTenantedRGWAdmin()
    fake.add_principal("analyst", "")
    fake.add_principal("analyst", "team_a")
    row = S3User(name="Default", rgw_user_uid="analyst", rgw_access_key="AK--analyst",
                 rgw_secret_key="SECRET", storage_endpoint_id=endpoint.id)
    db_session.add(row)
    db_session.commit()
    service = _build_service(db_session, monkeypatch, fake)
    settings = load_app_settings_for_db(db_session)
    settings.general.allow_managed_rgw_tenant_creation = True
    monkeypatch.setattr(
        "app.services.s3_user_import_service.load_app_settings_for_db",
        lambda _db: settings,
    )
    imported = service.import_users([S3UserImport(uid="team_a$analyst", storage_endpoint_id=endpoint.id)])
    assert len(imported) == 1
    assert imported[0].rgw_tenant == "team_a"
    assert row.rgw_tenant == ""


def _seed_ceph_endpoint(db_session, *, metrics_enabled: bool = False) -> StorageEndpoint:
    metrics_config = (
        "  metrics:\n"
        "    enabled: true\n"
        if metrics_enabled
        else ""
    )
    endpoint = StorageEndpoint(
        name="ceph-users",
        endpoint_url="https://ceph-users.example.test",
        provider=StorageProvider.CEPH.value,
        admin_access_key="AKIA-ADMIN",
        admin_secret_key="SECRET-ADMIN",
        features=persisted_endpoint_features("features:\n"
            "  admin:\n"
            "    enabled: true\n"
            f"{metrics_config}"),
        is_default=True,
        is_editable=True,
    )
    db_session.add(endpoint)
    db_session.commit()
    db_session.refresh(endpoint)
    return endpoint


def _patch_rgw_clients(monkeypatch, fake_admin: FakeRGWAdmin) -> None:
    monkeypatch.setattr(
        "app.services.s3_user_rgw_context_service.get_endpoint_admin_rgw_client",
        lambda _endpoint: fake_admin,
    )
    monkeypatch.setattr("app.services.s3_user_metrics_service.get_endpoint_runtime_rgw_client", lambda endpoint: fake_admin)
    monkeypatch.setattr("app.services.rgw_endpoint_clients.get_endpoint_admin_rgw_client", lambda endpoint: fake_admin)


def _build_service(db_session, monkeypatch, fake_admin: FakeRGWAdmin) -> S3UsersService:
    _patch_rgw_clients(monkeypatch, fake_admin)
    return S3UsersService(db_session)


def test_user_rgw_context_only_wraps_expected_client_errors(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)

    def unavailable_client(_endpoint):
        raise RGWAdminError("credentials unavailable")

    monkeypatch.setattr(
        "app.services.s3_user_rgw_context_service.get_endpoint_admin_rgw_client",
        unavailable_client,
    )
    with pytest.raises(ValueError, match="Unable to build admin client for ceph-users"):
        S3UserRgwContextService.admin_for_endpoint(endpoint)

    def broken_client(_endpoint):
        raise TypeError("unexpected client factory bug")

    monkeypatch.setattr(
        "app.services.s3_user_rgw_context_service.get_endpoint_admin_rgw_client",
        broken_client,
    )
    with pytest.raises(TypeError, match="unexpected client factory bug"):
        S3UserRgwContextService.admin_for_endpoint(endpoint)


def test_get_user_uses_typed_not_found_error(db_session):
    service = S3UserQueryService(db_session)

    with pytest.raises(S3UserNotFoundError, match="S3 user not found"):
        service.get_user(999_999)


@pytest.mark.parametrize("include_quota", [False, True])
def test_get_user_detail_reads_effective_rgw_max_buckets(db_session, monkeypatch, include_quota):
    endpoint = _seed_ceph_endpoint(db_session)
    row = S3User(
        name="Limit detail",
        rgw_user_uid="limit-detail",
        rgw_tenant="team-a",
        rgw_access_key="AK-LIMIT-DETAIL",
        rgw_secret_key="SECRET",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)

    class LimitDetailAdmin(FakeRGWAdmin):
        reads = 0

        def get_user(self, uid: str, tenant: Optional[str] = None, allow_not_found: bool = False):
            assert uid == "limit-detail"
            assert tenant == "team-a"
            assert allow_not_found is True
            self.reads += 1
            return {
                "uid": uid,
                "tenant": tenant,
                "max_buckets": 23,
                "keys": [],
                "user_quota": {"enabled": True, "max_size": 4 * 1024**3, "max_objects": 500},
            }

        def get_user_quota(self, *args, **kwargs):
            pytest.fail("quota must use the user payload")

    admin = LimitDetailAdmin()
    _patch_rgw_clients(monkeypatch, admin)

    result = S3UserQueryService(db_session).get_user(row.id, include_quota=include_quota)

    assert result.max_buckets == 23
    assert result.quota_max_size_bytes == (4 * 1024**3 if include_quota else None)
    assert result.quota_max_objects == (500 if include_quota else None)
    assert admin.reads == 1


def _seed_s3_user_derived_rows(db_session, *, endpoint: StorageEndpoint, s3_user: S3User) -> None:
    db_session.add_all(
        [
            CostUsageDaily(
                day=date(2026, 1, 1),
                storage_endpoint_id=endpoint.id,
                s3_user_id=s3_user.id,
                source="rgw_admin_usage",
            ),
            CostStorageDaily(
                day=date(2026, 1, 1),
                storage_endpoint_id=endpoint.id,
                s3_user_id=s3_user.id,
                source="rgw_admin_bucket_stats",
            ),
            QuotaUsageHourly(
                hour_ts=datetime(2026, 1, 1, 8, 0, 0, tzinfo=timezone.utc),
                storage_endpoint_id=endpoint.id,
                s3_user_id=s3_user.id,
                used_bytes=1,
                used_objects=1,
            ),
            QuotaUsageDaily(
                day=date(2026, 1, 1),
                storage_endpoint_id=endpoint.id,
                s3_user_id=s3_user.id,
                last_used_bytes=1,
                last_used_objects=1,
            ),
            QuotaAlertState(
                storage_endpoint_id=endpoint.id,
                s3_user_id=s3_user.id,
            ),
            BucketUsageStatsSnapshot(
                scope_kind="manager",
                scope_id=f"s3u-{s3_user.id}",
                scope_name=s3_user.name,
                bucket_name="s3-user-bucket",
                data_type_distribution=[],
                storage_class_distribution=[],
                size_distribution=[],
                age_distribution=[],
            ),
        ]
    )
    db_session.commit()


def _seed_local_user(
    db_session,
    *,
    name: str,
    uid: str,
    endpoint_id: int,
    created_at: datetime | None = None,
) -> S3User:
    row = S3User(
        name=name,
        rgw_user_uid=uid,
        rgw_tenant="",
        email=f"{uid}@example.com",
        rgw_access_key=f"AK-{uid}",
        rgw_secret_key=f"SK-{uid}",
        storage_endpoint_id=endpoint_id,
        created_at=created_at,
        updated_at=created_at,
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def test_user_query_reads_only_requested_page_and_endpoint_outside_transaction(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    other = StorageEndpoint(
        name="other-ceph", endpoint_url="https://other-ceph.example.test",
        provider=StorageProvider.CEPH.value,
    )
    db_session.add(other)
    db_session.commit()
    first = _seed_local_user(db_session, name="alpha", uid="same-uid", endpoint_id=endpoint.id)
    first.rgw_tenant = "team-a"
    db_session.commit()
    _seed_local_user(db_session, name="beta", uid="same-uid", endpoint_id=other.id)
    calls = []

    class ReadClient:
        def __init__(self, endpoint_name):
            self.endpoint_name = endpoint_name

        def get_user_quota(self, uid, tenant=None):
            assert not db_session.in_transaction()
            calls.append((self.endpoint_name, uid, tenant))
            return 1024, 20

    monkeypatch.setattr(
        "app.services.s3_user_metrics_service.get_endpoint_runtime_rgw_client",
        lambda endpoint: ReadClient(endpoint.name),
    )
    service = S3UserQueryService(db_session)
    result = service.list_users(include_quota=True)
    assert not db_session.in_transaction()
    assert [item.name for item in result] == ["alpha", "beta"]
    assert all(item.quota_max_objects == 20 and item.max_buckets is None for item in result)
    assert calls == [("ceph-users", "same-uid", "team-a"), ("other-ceph", "same-uid", None)]

    calls.clear()
    page = service.list_users_page(S3UserListingRequest(page_size=1, include_quota=True))
    assert not db_session.in_transaction()
    assert page.total == 2 and page.items[0].name == "alpha"
    assert calls == [("ceph-users", "same-uid", "team-a")]

    calls.clear()
    assert all(item.quota_max_objects is None for item in service.list_users())
    assert not db_session.in_transaction()
    assert not calls


def test_user_detail_update_and_rotation_enrichment_outside_transaction(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    endpoint.region = "custom-region"
    endpoint.force_path_style = True
    endpoint.verify_tls = False
    db_session.commit()
    row = _seed_local_user(db_session, name="reader", uid="reader", endpoint_id=endpoint.id)
    row.rgw_tenant = "team-a"
    db_session.commit()
    user_id = row.id
    calls = []

    class RuntimeClient:
        def get_user(self, uid, *, tenant, allow_not_found):
            assert not db_session.in_transaction()
            calls.append(("runtime", uid, tenant))
            assert allow_not_found
            return {"uid": uid, "tenant": tenant, "max_buckets": 5,
                    "user_quota": {"enabled": True, "max_size": 1024, "max_objects": 20}}

    class AdminClient:
        def get_user_quota(self, uid, *, tenant):
            assert not db_session.in_transaction()
            calls.append(("admin", uid, tenant))
            return 2048, 40

    def list_buckets(**kwargs):
        assert not db_session.in_transaction()
        assert kwargs == {
            "access_key": "AK-reader", "secret_key": "SK-reader",
            "endpoint": "https://ceph-users.example.test", "region": "custom-region",
            "force_path_style": True, "verify_tls": False,
        }
        calls.append(("s3",))
        return [{"name": "first"}, {"name": "second"}]

    monkeypatch.setattr("app.services.s3_user_metrics_service.get_endpoint_runtime_rgw_client", lambda _: RuntimeClient())
    monkeypatch.setattr("app.services.s3_user_rgw_context_service.get_endpoint_admin_rgw_client", lambda _: AdminClient())
    monkeypatch.setattr(s3_client, "list_buckets", list_buckets)
    service = S3UserQueryService(db_session)
    detail = service.get_user(user_id, include_buckets=True)
    assert not db_session.in_transaction()
    assert (detail.bucket_count, detail.max_buckets, detail.quota_max_objects) == (2, 5, None)
    assert calls == [("s3",), ("runtime", "reader", "team-a")]

    calls.clear()
    updated = S3UserUpdateService(db_session).update_user(user_id, S3UserUpdate(description="updated"))
    assert not db_session.in_transaction()
    assert (updated.description, updated.max_buckets, updated.quota_max_objects, updated.bucket_count) == ("updated", 5, 20, None)
    assert calls == [("runtime", "reader", "team-a")]

    calls.clear()
    rotated = service.get_rotated_user(user_id)
    assert not db_session.in_transaction()
    assert (rotated.quota_max_size_bytes, rotated.quota_max_objects, rotated.max_buckets, rotated.bucket_count) == (2048, 40, None, None)
    assert calls == [("admin", "reader", "team-a")]


def test_user_detail_without_runtime_still_reads_interface_buckets(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    row = _seed_local_user(db_session, name="reader", uid="reader", endpoint_id=endpoint.id)
    user_id = row.id

    def missing_runtime(_endpoint):
        raise ValueError("runtime service identity is not ready")

    def list_buckets(**kwargs):
        assert not db_session.in_transaction()
        assert kwargs["access_key"] == "AK-reader"
        return [{"name": "first"}]

    monkeypatch.setattr("app.services.s3_user_metrics_service.get_endpoint_runtime_rgw_client", missing_runtime)
    monkeypatch.setattr(s3_client, "list_buckets", list_buckets)
    detail = S3UserQueryService(db_session).get_user(user_id, include_buckets=True, include_quota=True)
    assert not db_session.in_transaction()
    assert (detail.bucket_count, detail.max_buckets, detail.quota_max_objects, detail.quota_max_size_bytes) == (1, None, None, None)


@pytest.mark.parametrize("flushed", [False, True])
def test_user_query_preserves_pending_caller_changes(db_session, flushed):
    endpoint = _seed_ceph_endpoint(db_session)
    row = _seed_local_user(db_session, name="pending", uid="pending", endpoint_id=endpoint.id)
    user_id = row.id
    row.description = "pending edit"
    if flushed:
        db_session.flush()
    with pytest.raises(RuntimeError, match="clean caller session"):
        S3UserQueryService(db_session).get_user(user_id)
    assert db_session.in_transaction()
    assert row.description == "pending edit"
    db_session.rollback()


def test_interface_bucket_count_only_suppresses_s3_operation_errors(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    s3_user = _seed_local_user(
        db_session,
        name="Bucket Count User",
        uid="bucket-count-user",
        endpoint_id=endpoint.id,
    )
    service = S3UserQueryService(db_session)

    monkeypatch.setattr(
        s3_client,
        "list_buckets",
        lambda **_kwargs: (_ for _ in ()).throw(s3_client.S3OperationError("provider unavailable")),
    )
    context = S3ExecutionContext.from_s3_user(s3_user)
    assert service.metrics.get_interface_bucket_count(context) is None

    monkeypatch.setattr(
        s3_client,
        "list_buckets",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("bucket count regression")),
    )
    with pytest.raises(RuntimeError, match="bucket count regression"):
        service.metrics.get_interface_bucket_count(context)


def test_user_metrics_usage_aggregates_live_bucket_stats(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session, metrics_enabled=True)
    s3_user = _seed_local_user(db_session, name="Usage User", uid="usage-user", endpoint_id=endpoint.id)
    fake_admin = FakeRGWAdmin()
    fake_admin.bucket_payloads_by_uid["usage-user"] = {
        "buckets": [
            {"name": "alpha", "usage": {"rgw.main": {"size_actual": 20, "num_objects": 2}}},
            {"name": "beta", "usage": {"total_bytes": 30, "total_objects": 3}},
        ]
    }
    monkeypatch.setattr(
        "app.services.s3_user_metrics_service.get_endpoint_runtime_rgw_client",
        lambda _endpoint: fake_admin,
    )

    assert S3UserMetricsService().get_usage(S3ExecutionContext.from_s3_user(s3_user)) == (50, 5, 2)
    assert fake_admin.bucket_list_calls == [
        {"account_id": None, "uid": "usage-user", "with_stats": True}
    ]


def test_user_metrics_usage_uses_runtime_when_monitoring_is_disabled(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    s3_user = _seed_local_user(db_session, name="No Metrics User", uid="no-metrics-user", endpoint_id=endpoint.id)
    fake = FakeRGWAdmin()
    fake.bucket_payloads_by_uid["no-metrics-user"] = {
        "buckets": [
            {"name": "alpha", "usage": {"total_bytes": 30, "total_objects": 3}},
        ]
    }
    monkeypatch.setattr(
        "app.services.s3_user_metrics_service.get_endpoint_runtime_rgw_client",
        lambda _endpoint: fake,
    )

    assert S3UserMetricsService().get_usage(S3ExecutionContext.from_s3_user(s3_user)) == (30, 3, 1)
    assert fake.bucket_list_calls == [
        {"account_id": None, "uid": "no-metrics-user", "with_stats": True}
    ]


def test_user_metrics_limits_read_embedded_quota_without_repeating_lookup(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    s3_user = _seed_local_user(
        db_session,
        name="Embedded Quota User",
        uid="embedded-quota-user",
        endpoint_id=endpoint.id,
    )
    fake = FakeRGWAdmin()
    fake.remote_users["embedded-quota-user"] = {
        "display_name": "Embedded Quota User",
        "email": "embedded-quota-user@example.com",
        "keys": [],
        "user_quota": {
            "enabled": True,
            "max_size": 2 * 1024**3 + 2048,
            "max_objects": 500,
        },
    }
    fake.get_user_quota = lambda *_args, **_kwargs: pytest.fail("user payload must not be loaded twice")
    monkeypatch.setattr(
        "app.services.s3_user_metrics_service.get_endpoint_runtime_rgw_client",
        lambda _endpoint: fake,
    )

    assert S3UserMetricsService().get_limits(S3ExecutionContext.from_s3_user(s3_user)) == (
        2 * 1024**3 + 2048,
        500,
        None,
    )


def test_create_user_persists_credentials(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)

    created = service.create_user(
        S3UserCreate(
            name="Standalone",
            description="  Backup automation identity  ",
            uid="standalone",
            email="standalone@example.com",
            rgw_tenant="",
            storage_endpoint_id=endpoint.id,
        )
    )

    assert created.rgw_user_uid == "standalone"
    record = db_session.scalars(
        select(S3User).where(S3User.rgw_user_uid == "standalone")
    ).one()
    assert record.rgw_access_key == "AK-standalone"
    assert record.rgw_secret_key == "SK-standalone"
    assert record.storage_endpoint_id == endpoint.id
    assert record.description == "Backup automation identity"


def test_create_and_update_user_description(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)

    created = service.create_user(
        S3UserCreate(
            name="Description lifecycle",
            uid="description-lifecycle",
            rgw_tenant="",
            storage_endpoint_id=endpoint.id,
        )
    )
    record = db_session.get(S3User, created.id)
    assert record is not None
    assert record.description is None

    updated = S3UserUpdateService(db_session).update_user(
        created.id,
        S3UserUpdate(description="  Replication service identity  "),
    )
    assert updated.description == "Replication service identity"
    db_session.refresh(record)
    assert record.description == "Replication service identity"

    cleared = S3UserUpdateService(db_session).update_user(
        created.id,
        S3UserUpdate(description=None),
    )
    assert cleared.description is None
    db_session.refresh(record)
    assert record.description is None


def test_create_user_retries_sqlite_busy_without_replaying_remote_create(
    db_session,
    monkeypatch,
):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    create_calls = 0
    quota_calls = 0
    real_create_user = fake.create_user
    real_set_user_quota = fake.set_user_quota

    def tracked_create_user(*args, **kwargs):
        nonlocal create_calls
        assert not db_session.in_transaction()
        create_calls += 1
        return real_create_user(*args, **kwargs)

    def tracked_set_user_quota(*args, **kwargs):
        nonlocal quota_calls
        assert not db_session.in_transaction()
        quota_calls += 1
        return real_set_user_quota(*args, **kwargs)

    monkeypatch.setattr(fake, "create_user", tracked_create_user)
    monkeypatch.setattr(fake, "set_user_quota", tracked_set_user_quota)

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "INSERT INTO s3_users",
    ) as matching_statements:
        created = service.create_user(
            S3UserCreate(
                name="Busy create",
                uid="busy-create",
                rgw_tenant="",
                storage_endpoint_id=endpoint.id,
                quota_max_objects=123,
            )
        )

    assert len(matching_statements) == 2
    assert create_calls == 1
    assert quota_calls == 1
    assert fake.deleted_users == []
    assert created.rgw_user_uid == "busy-create"
    assert db_session.scalar(
        select(func.count())
        .select_from(S3User)
        .where(S3User.rgw_user_uid == "busy-create")
    ) == 1


def test_create_user_commit_failure_compensates_remote_user(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)

    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            service.create_user(
                S3UserCreate(
                    name="Rollback create",
                    uid="rollback-create",
                    rgw_tenant="",
                    storage_endpoint_id=endpoint.id,
                )
            )

    assert fake.deleted_users == ["rollback-create"]
    assert "rollback-create" not in fake.remote_users
    assert db_session.scalar(
        select(func.count())
        .select_from(S3User)
        .where(S3User.rgw_user_uid == "rollback-create")
    ) == 0


def test_create_user_does_not_compensate_after_committed_reload_fails(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    original_get = db_session.get

    def fail_reload(entity, ident, **kwargs):
        if entity is S3User and kwargs.get("populate_existing"):
            raise RuntimeError("post-commit reload failed")
        return original_get(entity, ident, **kwargs)

    monkeypatch.setattr(db_session, "get", fail_reload)
    with pytest.raises(RuntimeError, match="post-commit reload failed"):
        service.create_user(S3UserCreate(
            name="Committed", uid="committed-user", rgw_tenant="", storage_endpoint_id=endpoint.id,
        ))

    assert fake.deleted_users == []
    assert "committed-user" in fake.remote_users
    assert db_session.scalar(select(func.count()).select_from(S3User).where(
        S3User.rgw_user_uid == "committed-user",
    )) == 1


def test_create_user_key_failure_compensates_remote_user(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)

    def create_without_keys(uid, display_name, email="", tenant=None):
        response = FakeRGWAdmin.create_user(
            fake,
            uid,
            display_name,
            email=email,
            tenant=tenant,
        )
        fake.remote_users[uid]["keys"] = []
        response["keys"] = []
        return response

    monkeypatch.setattr(fake, "create_user", create_without_keys)
    monkeypatch.setattr(
        fake,
        "create_access_key",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RGWAdminError("simulated key creation failure")
        ),
    )

    with pytest.raises(ValueError, match="Unable to obtain RGW access keys"):
        service.create_user(
            S3UserCreate(
                name="Missing credentials",
                uid="missing-credentials",
                rgw_tenant="",
                storage_endpoint_id=endpoint.id,
            )
        )

    assert fake.deleted_users == ["missing-credentials"]
    assert "missing-credentials" not in fake.remote_users


def test_create_tenanted_user_commit_failure_compensates_exact_remote_user(
    db_session,
    monkeypatch,
):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeTenantedRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    settings = load_app_settings_for_db(db_session)
    settings.general.allow_managed_rgw_tenant_creation = True
    monkeypatch.setattr(
        "app.services.s3_user_provisioning_service.load_app_settings_for_db",
        lambda _db: settings,
    )

    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            service.create_user(
                S3UserCreate(
                    name="Tenant rollback",
                    uid="tenant-rollback",
                    rgw_tenant="team_a",
                    storage_endpoint_id=endpoint.id,
                )
            )

    assert fake.deleted_users == ["tenant-rollback"]
    assert ("team_a", "tenant-rollback") not in fake.principals


def test_create_user_reports_remote_compensation_failure(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)

    monkeypatch.setattr(
        fake,
        "delete_user",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RGWAdminError("simulated RGW cleanup failure")
        ),
    )

    with fail_next_transaction_commit(db_session):
        with pytest.raises(
            CompensationFailureError,
            match="Local or RGW rollback also failed",
        ) as raised:
            service.create_user(
                S3UserCreate(
                    name="Cleanup failure",
                    uid="cleanup-failure",
                    rgw_tenant="",
                    storage_endpoint_id=endpoint.id,
                )
            )

    assert isinstance(raised.value.__cause__, RuntimeError)
    assert str(raised.value.__cause__) == "commit failed"
    assert "cleanup-failure" in fake.remote_users


def test_create_user_treats_blank_uid_as_automatic(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)

    created = service.create_user(
        S3UserCreate(
            name="Automatic UID",
            uid="   ",
            rgw_tenant="",
            storage_endpoint_id=endpoint.id,
        )
    )

    assert created.rgw_user_uid.startswith("bkr-s3u-")
    assert len(created.rgw_user_uid) == len("bkr-s3u-") + 32


def test_import_user_fetches_remote_and_creates_key(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    fake.remote_users["existing"] = {
        "display_name": "Existing",
        "email": "existing@example.com",
        "keys": [{"access_key": "AK-existing", "secret_key": "SK-existing", "status": "enabled"}],
        "caps": [{"type": "usage", "perm": "read"}],
    }
    service = _build_service(db_session, monkeypatch, fake)

    imported = service.import_users([S3UserImport(uid="existing", storage_endpoint_id=endpoint.id)])

    assert len(imported) == 1
    record = db_session.scalars(
        select(S3User).where(S3User.rgw_user_uid == "existing")
    ).one()
    assert len(record.rgw_access_key) == 20
    assert record.rgw_access_key == record.rgw_access_key.upper()
    assert record.rgw_access_key != "AK-existing"
    assert fake.created_keys == [record.rgw_access_key]


def test_update_links_normalizes_non_ui_roles_to_ui_user(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)

    created = service.create_user(S3UserCreate(name="Linkable", uid="linkable", rgw_tenant="", storage_endpoint_id=endpoint.id))
    actor = User(email="actor@example.test", hashed_password="x", role=UserRole.UI_NONE.value)
    db_session.add(actor)
    db_session.commit()

    updated = S3UserUpdateService(db_session).update_user(
        created.id,
        S3UserUpdate(
            user_links=[
                S3UserUserLinkInput(
                    manager_access=True,
                    user_id=actor.id,
                    allow_manager_browser_data_access=False,
                )
            ]
        ),
    )

    db_session.refresh(actor)
    assert actor.role == UserRole.UI_USER.value
    assert [link.user_id for link in updated.user_links] == [actor.id]
    link = db_session.scalars(
        select(UserS3User).where(
            UserS3User.user_id == actor.id,
            UserS3User.s3_user_id == created.id,
        )
    ).one()
    assert link is not None


def test_update_links_validates_users_before_removing_existing_links(
    db_session,
    monkeypatch,
):
    endpoint = _seed_ceph_endpoint(db_session)
    service = _build_service(db_session, monkeypatch, FakeRGWAdmin())
    created = service.create_user(
        S3UserCreate(
            name="Stable links",
            uid="stable-links",
            rgw_tenant="",
            storage_endpoint_id=endpoint.id,
        )
    )
    actor = User(
        email="stable-link@example.test",
        hashed_password="x",
        role=UserRole.UI_USER.value,
    )
    db_session.add(actor)
    db_session.flush()
    db_session.add(
        UserS3User(
            user_id=actor.id,
            s3_user_id=created.id,
            allow_manager_browser_data_access=True,
        )
    )
    db_session.commit()

    with pytest.raises(ValueError, match="Users not found"):
        S3UserUpdateService(db_session).update_user(
            created.id,
            S3UserUpdate(
                user_links=[
                    S3UserUserLinkInput(
                        manager_access=True,
                        user_id=999_999,
                        allow_manager_browser_data_access=False,
                    )
                ],
            ),
        )

    link = db_session.scalars(
        select(UserS3User).where(
            UserS3User.user_id == actor.id,
            UserS3User.s3_user_id == created.id,
        )
    ).one()
    assert link.allow_manager_browser_data_access is True


def test_update_links_validates_groups_before_mutating_user_links(
    db_session,
    monkeypatch,
):
    endpoint = _seed_ceph_endpoint(db_session)
    service = _build_service(db_session, monkeypatch, FakeRGWAdmin())
    created = service.create_user(
        S3UserCreate(
            name="Atomic links",
            uid="atomic-links",
            rgw_tenant="",
            storage_endpoint_id=endpoint.id,
        )
    )
    current_actor = User(
        email="current-link@example.test",
        hashed_password="x",
        role=UserRole.UI_USER.value,
    )
    replacement_actor = User(
        email="replacement-link@example.test",
        hashed_password="x",
        role=UserRole.UI_NONE.value,
    )
    db_session.add_all([current_actor, replacement_actor])
    db_session.flush()
    db_session.add(
        UserS3User(
            user_id=current_actor.id,
            s3_user_id=created.id,
        )
    )
    db_session.commit()

    with pytest.raises(ValueError, match="UI groups not found"):
        S3UserUpdateService(db_session).update_user(
            created.id,
            S3UserUpdate(
                user_links=[
                    S3UserUserLinkInput(
                        manager_access=True,
                        user_id=replacement_actor.id,
                        allow_manager_browser_data_access=False,
                    )
                ],
                group_links=[
                    S3UserGroupLinkInput(
                        manager_access=True,
                        group_id=999_999,
                        allow_manager_browser_data_access=False,
                    )
                ],
            ),
        )

    links = db_session.scalars(
        select(UserS3User).where(UserS3User.s3_user_id == created.id)
    ).all()
    assert [link.user_id for link in links] == [current_actor.id]
    db_session.refresh(replacement_actor)
    assert replacement_actor.role == UserRole.UI_NONE.value


def test_update_user_persists_privileged_target_grants(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)

    created = service.create_user(S3UserCreate(name="Privileged", uid="privileged-target", rgw_tenant="", storage_endpoint_id=endpoint.id))
    record = db_session.get(S3User, created.id)
    assert record is not None
    assert record.allow_bucket_quota_management is None
    assert record.allow_access_key_management is None
    assert record.allow_bucket_usage_stats is None
    assert record.allow_bucket_usage_stats_collection is None

    updated = S3UserUpdateService(db_session).update_user(
        created.id,
        S3UserUpdate(
            allow_bucket_quota_management=True,
            allow_access_key_management=True,
            allow_bucket_usage_stats=True,
            allow_bucket_usage_stats_collection=True,
        ),
    )

    assert updated.allow_bucket_quota_management is True
    assert updated.allow_access_key_management is True
    assert updated.allow_bucket_usage_stats is True
    assert updated.allow_bucket_usage_stats_collection is True
    db_session.refresh(record)
    assert record.allow_bucket_quota_management is True
    assert record.allow_access_key_management is True
    assert record.allow_bucket_usage_stats is True
    assert record.allow_bucket_usage_stats_collection is True


def test_update_user_explicit_null_clears_email(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    service = _build_service(db_session, monkeypatch, FakeRGWAdmin())
    created = service.create_user(
        S3UserCreate(
            name="Clear email",
            uid="clear-email",
            rgw_tenant="",
            email="user@example.test",
            storage_endpoint_id=endpoint.id,
        )
    )

    updated = S3UserUpdateService(db_session).update_user(
        created.id,
        S3UserUpdate(email=None),
    )

    assert updated.email is None
    record = db_session.get(S3User, created.id)
    assert record is not None
    assert record.email is None


@pytest.mark.parametrize("original_quota", [
    (True, 5 * 1024**3, 250),
    (False, 5 * 1024**3, 250),
    (True, 0, -1),
    (False, -1, 0),
])
def test_update_user_commit_failure_restores_remote_quota_and_local_fields(
    db_session,
    monkeypatch,
    original_quota,
):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    created = service.create_user(
        S3UserCreate(
            name="Quota rollback",
            uid="quota-rollback",
            rgw_tenant="",
            storage_endpoint_id=endpoint.id,
        )
    )
    fake.quota_by_uid["quota-rollback"] = original_quota

    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            S3UserUpdateService(db_session).update_user(
                created.id,
                S3UserUpdate(
                    name="Changed locally",
                    quota_max_size_bytes=12 * 1024**3,
                    quota_max_objects=900,
                ),
            )

    assert fake.quota_by_uid["quota-rollback"] == original_quota
    db_session.expire_all()
    record = db_session.get(S3User, created.id)
    assert record is not None
    assert record.name == "Quota rollback"


@pytest.mark.parametrize(("initial", "changes", "expected"), [
    ((True, 4096, 25), {"quota_max_size_bytes": None}, (True, -1, 25)),
    ((True, 4096, 25), {"quota_max_objects": None}, (True, 4096, -1)),
    ((True, 4096, 25), {"quota_max_objects": 50}, (True, 4096, 50)),
    ((True, -1, 25), {"quota_max_objects": None}, (False, -1, -1)),
    ((True, 4096, 25), {"quota_max_size_bytes": None, "quota_max_objects": None}, (False, -1, -1)),
    ((False, 4096, 25), {"quota_max_objects": 0}, (True, -1, 0)),
    ((False, 4096, 25), {"quota_max_size_bytes": None}, (False, -1, 25)),
])
def test_update_user_quota_preserves_omitted_effective_limits(db_session, monkeypatch, initial, changes, expected):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    created = service.create_user(S3UserCreate(
        name="Quota patch", uid="quota-patch", rgw_tenant="", storage_endpoint_id=endpoint.id,
    ))
    fake.quota_by_uid["quota-patch"] = initial

    S3UserUpdateService(db_session).update_user(created.id, S3UserUpdate(**changes))

    assert fake.quota_by_uid["quota-patch"] == expected


@pytest.mark.parametrize(("remote_changes", "error"), [
    ({"user_quota": None}, "complete RGW user quota"),
    ({"user_quota": {"enabled": False, "max_size": 4096}}, "complete RGW user quota"),
    ({"keys": [{"access_key": "OTHER"}]}, "stored access key"),
])
def test_update_user_quota_rejects_unverifiable_snapshot(db_session, monkeypatch, remote_changes, error):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    created = service.create_user(S3UserCreate(
        name="Quota snapshot", uid="quota-snapshot", rgw_tenant="", storage_endpoint_id=endpoint.id,
    ))
    fake.remote_users["quota-snapshot"].update(remote_changes)
    monkeypatch.setattr(fake, "set_user_quota", lambda **_kwargs: pytest.fail("must not mutate RGW"))

    with pytest.raises(ValueError, match=error):
        S3UserUpdateService(db_session).update_user(created.id, S3UserUpdate(quota_max_objects=25))

    assert fake.quota_by_uid == {}


def test_update_user_remote_quota_runs_outside_sql_transaction(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    created = service.create_user(S3UserCreate(
        name="Quota transaction", uid="quota-transaction", rgw_tenant="", storage_endpoint_id=endpoint.id,
    ))
    get_user = fake.get_user
    set_quota = fake.set_user_quota
    calls = []

    def read_user(*args, **kwargs):
        if "write" not in calls:
            assert not db_session.in_transaction()
            calls.append("read")
        return get_user(*args, **kwargs)

    def write_quota(*args, **kwargs):
        assert not db_session.in_transaction()
        calls.append("write")
        return set_quota(*args, **kwargs)

    monkeypatch.setattr(fake, "get_user", read_user)
    monkeypatch.setattr(fake, "set_user_quota", write_quota)
    updated = S3UserUpdateService(db_session).update_user(created.id, S3UserUpdate(quota_max_objects=25))

    assert calls == ["read", "write"]
    assert updated.quota_max_objects == 25


def test_update_user_rejects_local_identity_change_and_restores_quota(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    created = service.create_user(S3UserCreate(
        name="Original", uid="quota-identity", rgw_tenant="", storage_endpoint_id=endpoint.id,
    ))
    user_id = created.id
    original_quota = (False, 4096, -1)
    fake.quota_by_uid["quota-identity"] = original_quota
    set_quota = fake.set_user_quota
    calls = 0

    def write_quota(*args, **kwargs):
        nonlocal calls
        calls += 1
        result = set_quota(*args, **kwargs)
        if calls == 1:
            with type(db_session)(bind=db_session.get_bind()) as concurrent:
                user = concurrent.get(S3User, user_id)
                user.rgw_access_key = "NEW-KEY"
                concurrent.commit()
        return result

    monkeypatch.setattr(fake, "set_user_quota", write_quota)
    with pytest.raises(ValueError, match="S3 user identity changed"):
        S3UserUpdateService(db_session).update_user(user_id, S3UserUpdate(name="Changed", quota_max_objects=25))

    assert calls == 2
    assert fake.quota_by_uid["quota-identity"] == original_quota
    row = db_session.get(S3User, user_id)
    assert row.name == "Original"
    assert row.rgw_access_key == "NEW-KEY"


@pytest.mark.parametrize("field,value", [
    ("admin_access_key", "NEW-ADMIN-KEY"),
    ("admin_secret_key", "NEW-ADMIN-SECRET"),
    ("endpoint_url", "https://different.example.test"),
    ("region", "different-region"),
    ("verify_tls", False),
    ("features", {"enabled": False}),
    ("features", {"endpoint": "https://new-admin.example.test"}),
    ("name", "Renamed endpoint"),
])
def test_update_user_revalidates_admin_endpoint_configuration(db_session, monkeypatch, field, value):
    endpoint_id = _seed_ceph_endpoint(db_session).id
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    created = service.create_user(S3UserCreate(
        name="Original", uid="quota-endpoint", rgw_tenant="", storage_endpoint_id=endpoint_id,
    ))
    user_id = created.id
    original_quota = (False, 4096, -1)
    fake.quota_by_uid["quota-endpoint"] = original_quota
    set_quota = fake.set_user_quota
    calls = 0

    def write_quota(*args, **kwargs):
        nonlocal calls
        assert not db_session.in_transaction()
        calls += 1
        result = set_quota(*args, **kwargs)
        if calls == 1:
            with type(db_session)(bind=db_session.get_bind()) as concurrent:
                row = concurrent.get(StorageEndpoint, endpoint_id)
                if field == "features":
                    row.features = {**row.features, "admin": {**row.features["admin"], **value}}
                else:
                    setattr(row, field, value)
                concurrent.commit()
        return result

    monkeypatch.setattr(fake, "set_user_quota", write_quota)
    payload = S3UserUpdate(name="Changed", quota_max_objects=25)
    if field == "name":
        S3UserUpdateService(db_session).update_user(user_id, payload)
        assert calls == 1
        assert fake.quota_by_uid["quota-endpoint"][2] == 25
        assert db_session.get(S3User, user_id).name == "Changed"
    else:
        with pytest.raises(ValueError, match="Storage endpoint configuration changed"):
            S3UserUpdateService(db_session).update_user(user_id, payload)
        assert calls == 2
        assert fake.quota_by_uid["quota-endpoint"] == original_quota
        assert db_session.get(S3User, user_id).name == "Original"
    persisted = db_session.get(StorageEndpoint, endpoint_id)
    if field == "features":
        assert all(persisted.features["admin"][key] == val for key, val in value.items())
    else:
        assert getattr(persisted, field) == value


@pytest.mark.parametrize("commit_fails", [False, True])
def test_update_user_combines_verified_settings_capture_and_compensation(
    db_session,
    monkeypatch,
    commit_fails,
):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    created = service.create_user(
        S3UserCreate(
            name="Limit rollback",
            uid="limit-rollback",
            rgw_tenant="",
            storage_endpoint_id=endpoint.id,
        )
    )

    uid = "limit-rollback"
    fake.remote_users[uid]["max_buckets"] = 6
    fake.quota_by_uid[uid] = (False, 4096, -1)
    reads = []
    mutations = []
    get_user = fake.get_user
    get_admin = fake.get_user_by_access_key
    set_quota = fake.set_user_quota
    set_limit = fake.update_user

    def read_user(*args, **kwargs):
        if not mutations:
            assert not db_session.in_transaction()
            reads.append("user")
        return get_user(*args, **kwargs)

    def read_admin(*args, **kwargs):
        if not mutations:
            assert not db_session.in_transaction()
            reads.append("admin")
        return get_admin(*args, **kwargs)

    def write_quota(*args, **kwargs):
        assert not db_session.in_transaction()
        mutations.append("quota")
        return set_quota(*args, **kwargs)

    def write_limit(*args, **kwargs):
        assert not db_session.in_transaction()
        mutations.append("limit")
        return set_limit(*args, **kwargs)

    monkeypatch.setattr(fake, "get_user", read_user)
    monkeypatch.setattr(fake, "get_user_by_access_key", read_admin)
    monkeypatch.setattr(fake, "set_user_quota", write_quota)
    monkeypatch.setattr(fake, "update_user", write_limit)
    payload = S3UserUpdate(allow_bucket_usage_stats=True, max_buckets=12, quota_max_objects=25)
    if commit_fails:
        with fail_next_transaction_commit(db_session):
            with pytest.raises(RuntimeError, match="commit failed"):
                S3UserUpdateService(db_session).update_user(created.id, payload)
        assert mutations == ["quota", "limit", "limit", "quota"]
        assert fake.remote_users[uid]["max_buckets"] == 6
        assert fake.quota_by_uid[uid] == (False, 4096, -1)
    else:
        updated = S3UserUpdateService(db_session).update_user(created.id, payload)
        assert mutations == ["quota", "limit"]
        assert updated.max_buckets == 12
        assert updated.quota_max_objects == 25
        assert fake.remote_users[uid]["max_buckets"] == 12
        assert fake.quota_by_uid[uid] == (True, -1, 25)
    assert reads == ["admin", "user"]
    db_session.expire_all()
    record = db_session.get(S3User, created.id)
    assert record is not None
    assert record.allow_bucket_usage_stats is (None if commit_fails else True)


def test_update_user_combined_settings_reject_incomplete_limit_before_quota_mutation(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    created = service.create_user(S3UserCreate(
        name="Incomplete settings", uid="incomplete-settings", rgw_tenant="", storage_endpoint_id=endpoint.id,
    ))
    monkeypatch.setattr(fake, "set_user_quota", lambda **_: pytest.fail("must not mutate RGW"))
    monkeypatch.setattr(fake, "update_user", lambda *_, **__: pytest.fail("must not mutate RGW"))

    with pytest.raises(ValueError, match="max_buckets"):
        S3UserUpdateService(db_session).update_user(
            created.id, S3UserUpdate(quota_max_objects=25, max_buckets=12),
        )


def test_update_user_quota_failure_after_remote_mutation_restores_snapshot(
    db_session,
    monkeypatch,
):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    created = service.create_user(
        S3UserCreate(
            name="Quota remote failure",
            uid="quota-remote-failure",
            rgw_tenant="",
            storage_endpoint_id=endpoint.id,
        )
    )
    original_quota = (True, 3 * 1024**3, 120)
    fake.quota_by_uid["quota-remote-failure"] = original_quota
    real_set_user_quota = fake.set_user_quota
    calls = 0

    def mutate_then_fail(uid, max_size_bytes=None, max_objects=None, enabled=True):
        nonlocal calls
        calls += 1
        if calls == 1:
            fake.quota_by_uid[uid] = (
                enabled, max_size_bytes, max_objects
            )
            raise RGWAdminError("simulated response failure")
        return real_set_user_quota(
            uid,
            max_size_bytes=max_size_bytes,
            max_objects=max_objects,
            enabled=enabled,
        )

    monkeypatch.setattr(fake, "set_user_quota", mutate_then_fail)

    with pytest.raises(ValueError, match="RGW user quota update failed"):
        S3UserUpdateService(db_session).update_user(
            created.id,
            S3UserUpdate(
                name="Must roll back",
                quota_max_size_bytes=8 * 1024**3,
                quota_max_objects=500,
            ),
        )

    assert calls == 2
    assert fake.quota_by_uid["quota-remote-failure"] == original_quota
    db_session.expire_all()
    record = db_session.get(S3User, created.id)
    assert record is not None
    assert record.name == "Quota remote failure"


def test_update_user_sqlite_retry_does_not_repeat_remote_quota_update(
    db_session,
    monkeypatch,
):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    created = service.create_user(
        S3UserCreate(
            name="Quota retry",
            uid="quota-busy-retry",
            rgw_tenant="",
            storage_endpoint_id=endpoint.id,
        )
    )
    fake.quota_by_uid["quota-busy-retry"] = (True, 4 * 1024**3, 200)
    real_set_user_quota = fake.set_user_quota
    quota_update_calls = 0

    def count_quota_update(uid, max_size_bytes=None, max_objects=None, enabled=True):
        nonlocal quota_update_calls
        quota_update_calls += 1
        return real_set_user_quota(
            uid,
            max_size_bytes=max_size_bytes,
            max_objects=max_objects,
            enabled=enabled,
        )

    monkeypatch.setattr(fake, "set_user_quota", count_quota_update)

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE s3_users",
    ) as matching_statements:
        updated = S3UserUpdateService(db_session).update_user(
            created.id,
            S3UserUpdate(
                name="Quota retry persisted",
                quota_max_size_bytes=9 * 1024**3,
                quota_max_objects=600,
            ),
        )

    assert len(matching_statements) == 2
    assert quota_update_calls == 1
    assert fake.quota_by_uid["quota-busy-retry"] == (True, 9 * 1024**3, 600)
    assert updated.name == "Quota retry persisted"
    db_session.expire_all()
    record = db_session.get(S3User, created.id)
    assert record is not None
    assert record.name == "Quota retry persisted"


def test_update_user_reports_quota_compensation_failure(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    created = service.create_user(
        S3UserCreate(
            name="Quota compensation failure",
            uid="quota-compensation-failure",
            rgw_tenant="",
            storage_endpoint_id=endpoint.id,
        )
    )
    fake.quota_by_uid["quota-compensation-failure"] = (True, 2 * 1024**3, 80)
    real_set_user_quota = fake.set_user_quota
    calls = 0

    def fail_restore(uid, max_size_bytes=None, max_objects=None, enabled=True):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RGWAdminError("simulated quota restore failure")
        return real_set_user_quota(
            uid,
            max_size_bytes=max_size_bytes,
            max_objects=max_objects,
            enabled=enabled,
        )

    monkeypatch.setattr(fake, "set_user_quota", fail_restore)

    with fail_next_transaction_commit(db_session):
        with pytest.raises(
            CompensationFailureError,
            match="Local or RGW rollback also failed",
        ) as raised:
            S3UserUpdateService(db_session).update_user(
                created.id,
                S3UserUpdate(
                    quota_max_size_bytes=7 * 1024**3,
                    quota_max_objects=700,
                ),
            )

    assert calls == 2
    assert isinstance(raised.value.__cause__, RuntimeError)
    assert str(raised.value.__cause__) == "commit failed"
    assert fake.quota_by_uid["quota-compensation-failure"] == (True, 7 * 1024**3, 700)


def test_rotate_keys_replaces_old_credentials_and_deletes_previous(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    user_service = _build_service(db_session, monkeypatch, fake)
    key_service = S3UserKeyManagementService(db_session)

    created = user_service.create_user(S3UserCreate(name="Rotate", uid="rotate-me", rgw_tenant="", storage_endpoint_id=endpoint.id))
    record = db_session.get(S3User, created.id)
    assert record is not None
    previous_key = record.rgw_access_key

    get_user_quota = fake.get_user_quota

    def quota_after_rotation(uid, tenant=None):
        assert not db_session.in_transaction()
        return get_user_quota(uid, tenant=tenant)

    monkeypatch.setattr(fake, "get_user_quota", quota_after_rotation)
    monkeypatch.setattr("app.services.endpoint_service_identities.get_endpoint_bootstrap_rgw_client", lambda _: fake)
    rotated = key_service.rotate_keys(created.id)
    assert not db_session.in_transaction()

    record = db_session.get(S3User, created.id)
    assert record is not None
    assert rotated.rgw_user_uid == "rotate-me"
    assert record.rgw_access_key != previous_key
    assert any(key["access_key"] == record.rgw_access_key and key["secret_key"] == record.rgw_secret_key for key in fake.remote_users["rotate-me"]["keys"])
    assert previous_key in fake.deleted_keys


def test_list_keys_marks_ui_key(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    user_service = _build_service(db_session, monkeypatch, fake)
    key_service = S3UserKeyManagementService(db_session)

    created = user_service.create_user(S3UserCreate(name="Keys", uid="keys", rgw_tenant="", storage_endpoint_id=endpoint.id))
    extra = key_service.create_access_key_entry(created.id)

    keys = key_service.list_keys(created.id)

    assert any(key.is_ui_managed for key in keys)
    assert any(key.access_key_id == extra.access_key_id for key in keys)


def test_list_keys_types_missing_remote_user(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    user_service = _build_service(db_session, monkeypatch, fake)
    key_service = S3UserKeyManagementService(db_session)

    created = user_service.create_user(S3UserCreate(name="MissingRemote", uid="missing-remote", rgw_tenant="", storage_endpoint_id=endpoint.id))
    fake.remote_users.pop("missing-remote")

    with pytest.raises(S3UserNotFoundError, match="RGW user not found"):
        key_service.list_keys(created.id)


def test_set_key_status_types_rgw_not_found(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    user_service = _build_service(db_session, monkeypatch, fake)
    key_service = S3UserKeyManagementService(db_session)

    created = user_service.create_user(S3UserCreate(name="MissingKey", uid="missing-key", rgw_tenant="", storage_endpoint_id=endpoint.id))

    def missing_key(*_args, **_kwargs):
        raise RGWAdminError("missing", status_code=404, error_code="NoSuchKey")

    monkeypatch.setattr(fake, "set_access_key_status", missing_key, raising=False)

    with pytest.raises(S3AccessKeyNotFoundError, match="Access key not found"):
        key_service.set_key_status(created.id, "AK-MISSING", False)


def test_list_keys_uses_active_flag_when_status_is_missing(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    user_service = _build_service(db_session, monkeypatch, fake)
    key_service = S3UserKeyManagementService(db_session)

    created = user_service.create_user(S3UserCreate(name="ActiveFlag", uid="active-flag", rgw_tenant="", storage_endpoint_id=endpoint.id))
    record = db_session.get(S3User, created.id)
    assert record is not None
    fake.remote_users["active-flag"]["keys"] = [
        {"access_key": record.rgw_access_key, "secret_key": record.rgw_secret_key, "active": True},
        {"access_key": "AK-DISABLED", "secret_key": "SK-DISABLED", "active": False},
    ]

    keys = key_service.list_keys(created.id)
    indexed = {entry.access_key_id: entry for entry in keys}

    assert indexed["AK-DISABLED"].is_active is False
    assert indexed["AK-DISABLED"].status == "disabled"


def test_list_keys_defaults_missing_status_and_active_flag_to_enabled(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    user_service = _build_service(db_session, monkeypatch, fake)
    key_service = S3UserKeyManagementService(db_session)

    created = user_service.create_user(S3UserCreate(name="CanonicalKey", uid="canonical-key", rgw_tenant="", storage_endpoint_id=endpoint.id))
    fake.remote_users["canonical-key"]["keys"] = [
        {"access_key": "AK-CANONICAL", "secret_key": "SK-CANONICAL"},
    ]

    [key] = key_service.list_keys(created.id)

    assert key.is_active is True
    assert key.status == "enabled"


def test_list_keys_preserves_created_at_when_rgw_splits_key_metadata(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    user_service = _build_service(db_session, monkeypatch, fake)
    key_service = S3UserKeyManagementService(db_session)

    created = user_service.create_user(S3UserCreate(name="Dates", uid="dates", rgw_tenant="", storage_endpoint_id=endpoint.id))
    record = db_session.get(S3User, created.id)
    assert record is not None

    fake.remote_users["dates"]["keys"] = [
        {"access_key": record.rgw_access_key, "secret_key": record.rgw_secret_key},
        {"access_key": record.rgw_access_key, "create_time": "2026-03-12T10:00:00Z", "status": "enabled"},
        {"access_key": "AK-SECOND", "secret_key": "SK-SECOND"},
        {"access_key": "AK-SECOND", "created_at": "2026-03-12T11:15:00Z", "status": "disabled"},
        {"access_key": "AK-THIRD", "secret_key": "SK-THIRD", "timestamp": "1773313200"},
    ]

    keys = key_service.list_keys(created.id)
    indexed = {entry.access_key_id: entry for entry in keys}

    assert indexed[record.rgw_access_key].created_at == datetime(2026, 3, 12, 10, 0, tzinfo=timezone.utc)
    assert indexed["AK-SECOND"].created_at == datetime(2026, 3, 12, 11, 15, tzinfo=timezone.utc)
    assert indexed["AK-THIRD"].created_at == datetime.fromtimestamp(1773313200, tz=timezone.utc)


def test_create_access_key_entry_propagates_created_at_from_rgw_response(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    user_service = _build_service(db_session, monkeypatch, fake)
    key_service = S3UserKeyManagementService(db_session)

    created = user_service.create_user(S3UserCreate(name="CreateDate", uid="create-date", rgw_tenant="", storage_endpoint_id=endpoint.id))

    def create_with_split_metadata(uid: str, tenant: Optional[str] = None):
        assert uid == "create-date"
        assert tenant is None
        return {
            "keys": [
                {"access_key": "AK-NEW", "secret_key": "SK-NEW"},
                {"access_key": "AK-NEW", "create_date": "2026-03-12T14:30:00Z"},
            ]
        }

    monkeypatch.setattr(fake, "create_access_key", create_with_split_metadata)

    generated = key_service.create_access_key_entry(created.id)

    assert generated.access_key_id == "AK-NEW"
    assert generated.created_at == datetime(2026, 3, 12, 14, 30, tzinfo=timezone.utc)


def test_create_access_key_entry_selects_new_key_when_response_contains_existing_keys(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    user_service = _build_service(db_session, monkeypatch, fake)
    key_service = S3UserKeyManagementService(db_session)

    created = user_service.create_user(S3UserCreate(name="CreateSelect", uid="create-select", rgw_tenant="", storage_endpoint_id=endpoint.id))
    record = db_session.get(S3User, created.id)
    assert record is not None

    def create_with_existing_and_new(uid: str, tenant: Optional[str] = None):
        assert uid == "create-select"
        assert tenant is None
        new_key = {"access_key": "AK-NEW-SELECT", "secret_key": "SK-NEW-SELECT", "active": True}
        fake.remote_users[uid]["keys"].append(dict(new_key))
        return {
            "keys": [
                {"access_key": record.rgw_access_key, "secret_key": record.rgw_secret_key, "active": True},
                dict(new_key),
            ]
        }

    monkeypatch.setattr(fake, "create_access_key", create_with_existing_and_new)

    generated = key_service.create_access_key_entry(created.id)

    assert generated.access_key_id == "AK-NEW-SELECT"
    assert generated.secret_access_key == "SK-NEW-SELECT"


def test_create_access_key_entry_accepts_list_response(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    user_service = _build_service(db_session, monkeypatch, fake)
    key_service = S3UserKeyManagementService(db_session)

    created = user_service.create_user(S3UserCreate(name="CreateList", uid="create-list", rgw_tenant="", storage_endpoint_id=endpoint.id))

    def create_with_list_response(uid: str, tenant: Optional[str] = None):
        assert uid == "create-list"
        assert tenant is None
        new_key = {"access_key": "AK-NEW-LIST", "secret_key": "SK-NEW-LIST", "active": True}
        fake.remote_users[uid]["keys"].append(dict(new_key))
        return [dict(new_key)]

    monkeypatch.setattr(fake, "create_access_key", create_with_list_response)

    generated = key_service.create_access_key_entry(created.id)

    assert generated.access_key_id == "AK-NEW-LIST"
    assert generated.secret_access_key == "SK-NEW-LIST"


def test_create_access_key_entry_persists_metadata(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    user_service = _build_service(db_session, monkeypatch, fake)
    created = user_service.create_user(S3UserCreate(
        name="Metadata", uid="metadata", rgw_tenant="", storage_endpoint_id=endpoint.id,
    ))

    key = S3UserKeyManagementService(db_session).create_access_key_entry(
        created.id, metadata=AccessKeyMetadataInput(name="backup", notes="Nightly"),
    )

    row = db_session.scalar(select(ManagerAccessKeyMetadata))
    assert row is not None
    assert (row.s3_user_id, row.access_key_id, row.name, row.notes) == (
        created.id, key.access_key_id, "backup", "Nightly",
    )
    assert (key.name, key.notes) == ("backup", "Nightly")
    assert key.access_key_id in fake.created_keys
    assert fake.deleted_keys == []


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_create_access_key_entry_compensates_metadata_commit_failure(db_session, monkeypatch, cleanup_fails):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    user_service = _build_service(db_session, monkeypatch, fake)
    created = user_service.create_user(S3UserCreate(
        name="Metadata", uid="metadata", rgw_tenant="", storage_endpoint_id=endpoint.id,
    ))
    interface_key = fake.remote_users["metadata"]["keys"][0]["access_key"]
    original_delete = fake.delete_access_key
    cleanup_attempts = []

    def delete_key(uid, access_key, tenant=None):
        assert not db_session.in_transaction()
        cleanup_attempts.append((uid, access_key, tenant))
        if cleanup_fails:
            raise RGWAdminError("cleanup failed")
        return original_delete(uid, access_key, tenant)

    monkeypatch.setattr(fake, "delete_access_key", delete_key)
    with fail_next_transaction_commit(db_session):
        with pytest.raises(
            CompensationFailureError if cleanup_fails else RuntimeError,
            match="remote key cleanup failed" if cleanup_fails else "commit failed",
        ):
            S3UserKeyManagementService(db_session).create_access_key_entry(
                created.id, metadata=AccessKeyMetadataInput(name="backup"),
            )

    new_key = fake.created_keys[-1]
    assert new_key != interface_key
    assert cleanup_attempts == [("metadata", new_key, None)]
    assert {key["access_key"] for key in fake.remote_users["metadata"]["keys"]} == (
        {interface_key, new_key} if cleanup_fails else {interface_key}
    )
    assert db_session.scalar(select(func.count()).select_from(ManagerAccessKeyMetadata)) == 0


def test_delete_key_validations(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    user_service = _build_service(db_session, monkeypatch, fake)
    key_service = S3UserKeyManagementService(db_session)

    created = user_service.create_user(S3UserCreate(name="DeleteKey", uid="delete-key", rgw_tenant="", storage_endpoint_id=endpoint.id))
    record = db_session.get(S3User, created.id)
    assert record is not None

    with pytest.raises(ValueError):
        key_service.delete_key(created.id, record.rgw_access_key)

    extra_key = key_service.create_access_key_entry(created.id).access_key_id
    key_service.delete_key(created.id, extra_key)
    assert extra_key in fake.deleted_keys


def test_remote_key_service_rejects_mutations_without_stored_key_ownership(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    user_service = _build_service(db_session, monkeypatch, fake)
    created = user_service.create_user(S3UserCreate(
        name="Changed identity", uid="changed-identity", rgw_tenant="", storage_endpoint_id=endpoint.id,
    ))
    record = db_session.get(S3User, created.id)
    context = S3ExecutionContext.from_s3_user(record)
    remote_key = {"access_key": "FOREIGN", "secret_key": "FOREIGN-SECRET", "status": "enabled"}
    fake.remote_users["changed-identity"]["keys"] = [remote_key]
    keys = S3UserAccessKeyService()

    with pytest.raises(ValueError, match="no longer owns its stored access key"):
        keys.set_key_status(context, fake, "FOREIGN", False)
    with pytest.raises(ValueError, match="no longer owns its stored access key"):
        keys.delete_key(context, fake, "FOREIGN")
    with pytest.raises(ValueError, match="no longer owns its stored access key"):
        keys.delete_key(context, fake, "ABSENT", missing_ok=True)
    assert fake.remote_users["changed-identity"]["keys"] == [remote_key]
    assert remote_key["status"] == "enabled"
    assert fake.deleted_keys == []


def test_remote_key_service_idempotent_retirement(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    user_service = _build_service(db_session, monkeypatch, fake)
    created = user_service.create_user(S3UserCreate(
        name="Retirement", uid="retirement", rgw_tenant="", storage_endpoint_id=endpoint.id,
    ))
    context = S3ExecutionContext.from_s3_user(db_session.get(S3User, created.id))
    keys = S3UserAccessKeyService()
    key = keys.create_key(context, fake)
    keys.delete_key(context, fake, key.access_key_id, missing_ok=True)
    keys.delete_key(context, fake, key.access_key_id, missing_ok=True)
    assert fake.deleted_keys == [key.access_key_id]


def test_remote_key_mutations_do_not_commit_database_session(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    user_service = _build_service(db_session, monkeypatch, fake)
    key_service = S3UserKeyManagementService(db_session)
    created = user_service.create_user(
        S3UserCreate(
            name="Remote-only keys",
            uid="remote-only-keys",
            rgw_tenant="",
            storage_endpoint_id=endpoint.id,
        )
    )

    monkeypatch.setattr(
        db_session,
        "commit",
        lambda: pytest.fail("remote-only key operations must not commit the database"),
    )

    calls = []

    def outside_transaction(method_name):
        original = getattr(fake, method_name)

        def checked(*args, **kwargs):
            assert not db_session.in_transaction()
            calls.append(method_name)
            return original(*args, **kwargs)

        return checked

    for method in ("get_user", "create_access_key", "set_access_key_status", "delete_access_key"):
        monkeypatch.setattr(fake, method, outside_transaction(method))

    assert key_service.list_keys(created.id)
    calls.clear()
    generated = key_service.create_access_key_entry(created.id)
    assert calls == ["get_user", "create_access_key"]
    updated = key_service.set_key_status(created.id, generated.access_key_id, False)
    key_service.delete_key(created.id, generated.access_key_id)

    assert updated.is_active is False
    assert generated.access_key_id in fake.deleted_keys
    assert not db_session.in_transaction()
    assert set(calls) == {"get_user", "create_access_key", "set_access_key_status", "delete_access_key"}


def test_key_creation_rejects_existing_credentials(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    users = _build_service(db_session, monkeypatch, fake)
    created = users.create_user(S3UserCreate(
        name="Existing keys", uid="existing-keys", rgw_tenant="", storage_endpoint_id=endpoint.id,
    ))
    monkeypatch.setattr(fake, "create_access_key", lambda uid, tenant=None: fake.get_user(uid, tenant=tenant))

    with pytest.raises(ValueError, match="did not return a new access key"):
        S3UserKeyManagementService(db_session).create_access_key_entry(created.id)


@pytest.mark.parametrize("flushed", [False, True])
def test_key_operations_reject_pending_caller_changes(db_session, monkeypatch, flushed):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    user_service = _build_service(db_session, monkeypatch, fake)
    keys = S3UserKeyManagementService(db_session)
    created = user_service.create_user(S3UserCreate(
        name="Clean session", uid="clean-session", rgw_tenant="", storage_endpoint_id=endpoint.id,
    ))
    row = db_session.get(S3User, created.id)
    row.name = "Pending change"
    if flushed:
        db_session.flush()
    monkeypatch.setattr(fake, "get_user", lambda *args, **kwargs: pytest.fail("unexpected RGW request"))

    for operation in (
        lambda: keys.list_keys(created.id),
        lambda: keys.create_access_key_entry(created.id),
        lambda: keys.set_key_status(created.id, "extra", False),
        lambda: keys.delete_key(created.id, "extra"),
    ):
        with pytest.raises(RuntimeError, match="clean caller session"):
            operation()
        assert row.name == "Pending change"
        assert db_session.in_transaction()

    db_session.rollback()
    assert db_session.get(S3User, created.id).name == "Clean session"


def test_delete_user_with_delete_rgw_checks_buckets_then_deletes(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)

    created = service.create_user(S3UserCreate(name="Remote", uid="remote-user", rgw_tenant="", storage_endpoint_id=endpoint.id))

    monkeypatch.setattr(s3_client, "list_buckets", lambda **kwargs: [{"name": "owned-bucket"}])
    with pytest.raises(ValueError, match="still owns"):
        service.delete_user(created.id, delete_rgw=True)

    monkeypatch.setattr(s3_client, "list_buckets", lambda **kwargs: [])
    service.delete_user(created.id, delete_rgw=True)

    assert "remote-user" in fake.deleted_users
    assert db_session.get(S3User, created.id) is None


@pytest.mark.parametrize(
    ("fault_name", "statement_prefix"),
    [
        ("claim", "INSERT INTO s3_user_deletions"),
        ("checkpoint", "UPDATE s3_user_deletions"),
        ("local-delete", "DELETE FROM s3_users"),
    ],
)
def test_delete_remote_user_retries_sqlite_busy_without_replaying_remote_delete(
    db_session,
    monkeypatch,
    fault_name,
    statement_prefix,
):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    created = service.create_user(
        S3UserCreate(
            name="Busy delete",
            uid=f"busy-delete-{fault_name}",
            rgw_tenant="",
            storage_endpoint_id=endpoint.id,
        )
    )
    monkeypatch.setattr(s3_client, "list_buckets", lambda **_kwargs: [])
    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        statement_prefix,
    ) as matching_statements:
        service.delete_user(created.id, delete_rgw=True)

    assert len(matching_statements) == 2
    assert fake.deleted_users == [created.rgw_user_uid]
    assert db_session.get(S3User, created.id) is None
    assert db_session.scalar(
        select(S3UserDeletion).where(S3UserDeletion.s3_user_id == created.id)
    ) is None


@pytest.mark.parametrize(
    ("failure_call", "expected_remote_completed"),
    [(2, False), (3, True)],
)
def test_delete_user_key_cleanup_recovers_after_commit_failure_without_replay(
    db_session,
    monkeypatch,
    failure_call,
    expected_remote_completed,
):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    key_service = S3UserKeyManagementService(db_session)
    created = service.create_user(
        S3UserCreate(
            name="RetryableDelete",
            uid=f"retryable-delete-{failure_call}",
            rgw_tenant="",
            storage_endpoint_id=endpoint.id,
        )
    )
    s3_user = db_session.get(S3User, created.id)
    assert s3_user is not None
    access_key = s3_user.rgw_access_key
    with fail_next_transaction_commit(db_session, occurrence=failure_call):
        with pytest.raises(RuntimeError, match="commit failed"):
            service.delete_user(created.id, delete_rgw=False)

    db_session.expire_all()
    persisted = db_session.get(S3User, created.id)
    deletion = db_session.scalar(
        select(S3UserDeletion).where(S3UserDeletion.s3_user_id == created.id)
    )
    assert persisted is not None
    assert deletion is not None
    assert deletion.remote_completed is expected_remote_completed
    assert fake.deleted_keys == [access_key]
    assert access_key not in {
        entry["access_key"]
        for entry in fake.remote_users[persisted.rgw_user_uid]["keys"]
    }
    with pytest.raises(ValueError, match="deletion is pending"):
        S3UserUpdateService(db_session).update_user(
            created.id,
            S3UserUpdate(name="Must not mutate while deleting"),
        )
    with pytest.raises(ValueError, match="deletion is pending"):
        key_service.create_access_key_entry(created.id)

    service.delete_user(created.id, delete_rgw=False)

    assert fake.deleted_keys == [access_key]
    assert db_session.get(S3User, created.id) is None
    assert db_session.scalar(
        select(S3UserDeletion).where(S3UserDeletion.s3_user_id == created.id)
    ) is None


@pytest.mark.parametrize(
    ("failure_call", "expected_remote_completed"),
    [(2, False), (3, True)],
)
def test_delete_remote_user_recovers_after_commit_failure_without_replay(
    db_session,
    monkeypatch,
    failure_call,
    expected_remote_completed,
):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    created = service.create_user(
        S3UserCreate(
            name="RetryableRemoteDelete",
            uid=f"retryable-remote-delete-{failure_call}",
            rgw_tenant="",
            storage_endpoint_id=endpoint.id,
        )
    )
    original_get_user = fake.get_user

    def get_user_with_real_missing_contract(uid, tenant=None, allow_not_found=False):
        if uid in fake.remote_users:
            return original_get_user(uid, tenant=tenant, allow_not_found=allow_not_found)
        if allow_not_found:
            return None
        raise RGWAdminError("missing", status_code=404, error_code="NoSuchUser")

    monkeypatch.setattr(fake, "get_user", get_user_with_real_missing_contract)
    monkeypatch.setattr(s3_client, "list_buckets", lambda **_kwargs: [])
    with fail_next_transaction_commit(db_session, occurrence=failure_call):
        with pytest.raises(RuntimeError, match="commit failed"):
            service.delete_user(created.id, delete_rgw=True)

    db_session.expire_all()
    deletion = db_session.scalar(
        select(S3UserDeletion).where(S3UserDeletion.s3_user_id == created.id)
    )
    assert db_session.get(S3User, created.id) is not None
    assert deletion is not None
    assert deletion.remote_completed is expected_remote_completed
    assert fake.deleted_users == [created.rgw_user_uid]

    service.delete_user(created.id, delete_rgw=True)

    assert fake.deleted_users == [created.rgw_user_uid]
    assert db_session.get(S3User, created.id) is None
    assert db_session.scalar(
        select(S3UserDeletion).where(S3UserDeletion.s3_user_id == created.id)
    ) is None


@pytest.mark.parametrize("delete_rgw", [False, True])
def test_delete_user_removes_local_entry_when_remote_user_is_confirmed_missing(
    db_session,
    monkeypatch,
    delete_rgw,
):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    created = service.create_user(
        S3UserCreate(name="MissingRemote", uid="missing-remote-delete", rgw_tenant="", storage_endpoint_id=endpoint.id)
    )

    lookup_modes: list[bool] = []

    def missing_remote(uid, tenant=None, allow_not_found=False):
        assert uid == "missing-remote-delete"
        assert tenant is None
        lookup_modes.append(allow_not_found)
        if allow_not_found:
            return None
        raise RGWAdminError("missing", status_code=404, error_code="NoSuchUser")

    monkeypatch.setattr(fake, "get_user", missing_remote)
    monkeypatch.setattr(
        fake,
        "delete_access_key",
        lambda *_args, **_kwargs: pytest.fail("No remote key deletion expected for a missing RGW user"),
    )
    monkeypatch.setattr(
        fake,
        "delete_user",
        lambda *_args, **_kwargs: pytest.fail("No remote user deletion expected for a missing RGW user"),
    )

    service.delete_user(created.id, delete_rgw=delete_rgw)

    assert lookup_modes == [True, False]
    assert db_session.get(S3User, created.id) is None


def test_delete_user_keeps_local_entry_when_remote_absence_is_not_confirmed(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    created = service.create_user(
        S3UserCreate(name="UnknownRemote", uid="unknown-remote-delete", rgw_tenant="", storage_endpoint_id=endpoint.id)
    )

    def ambiguous_not_found(uid, tenant=None, allow_not_found=False):
        assert uid == "unknown-remote-delete"
        assert tenant is None
        if allow_not_found:
            return None
        raise RGWAdminError("missing endpoint", status_code=404, error_code="NoSuchKey")

    monkeypatch.setattr(fake, "get_user", ambiguous_not_found)

    with pytest.raises(ValueError, match="Unable to verify RGW user before deletion"):
        service.delete_user(created.id, delete_rgw=False)

    record = db_session.get(S3User, created.id)
    assert record is not None
    assert record.rgw_user_uid == "unknown-remote-delete"


def test_delete_user_confirms_missing_remote_in_stored_tenant(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    row = S3User(
        name="TenantMissing",
        rgw_user_uid="analyst",
        rgw_tenant="team-a",
        rgw_access_key="AK-team-a-analyst",
        rgw_secret_key="SECRET",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(row)
    db_session.commit()

    calls: list[tuple[str | None, bool]] = []

    class MissingTenantAdmin:
        def get_user(self, uid, tenant=None, allow_not_found=False):
            assert uid == "analyst"
            calls.append((tenant, allow_not_found))
            if allow_not_found:
                return None
            raise RGWAdminError("missing", status_code=404, error_code="NoSuchUser")

    service = S3UsersService(db_session)
    monkeypatch.setattr(
        service.rgw_context,
        "admin_for_context",
        lambda _context: MissingTenantAdmin(),
    )

    service.delete_user(row.id, delete_rgw=False)

    assert calls == [("team-a", True), ("team-a", False)]
    assert db_session.get(S3User, row.id) is None


def test_delete_user_purges_derived_database_rows(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    created = service.create_user(S3UserCreate(name="Derived", uid="derived-user", rgw_tenant="", storage_endpoint_id=endpoint.id))
    s3_user = db_session.get(S3User, created.id)
    assert s3_user is not None
    _seed_s3_user_derived_rows(db_session, endpoint=endpoint, s3_user=s3_user)
    favorite_owner = User(
        email="s3-user-delete-favorite@example.test",
        hashed_password="x",
        role=UserRole.UI_USER.value,
        is_active=True,
    )
    db_session.add(favorite_owner)
    db_session.flush()
    db_session.add(
        BrowserFavorite(
            id="bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
            user_id=favorite_owner.id,
            name="RGW User favorite",
            context=f"s3u-{created.id}",
            bucket="bucket-u",
            prefix="",
            revision=1,
        )
    )
    notification = UserNotification(
        user_id=favorite_owner.id,
        notification_type="quota_alert",
        severity="warning",
        title="S3 user notification",
        message="Retain this notification after S3 user deletion",
        subject_type="s3_user",
        storage_endpoint_id=endpoint.id,
        s3_user_id=created.id,
        event_key="s3-user-delete-notification",
        payload={},
    )
    db_session.add(notification)
    db_session.commit()
    notification_id = int(notification.id)

    monkeypatch.setattr(s3_client, "list_buckets", lambda **kwargs: [])
    service.delete_user(created.id, delete_rgw=True)

    assert db_session.scalar(
        select(func.count())
        .select_from(CostUsageDaily)
        .where(CostUsageDaily.s3_user_id == created.id)
    ) == 0
    assert db_session.scalar(
        select(func.count())
        .select_from(CostStorageDaily)
        .where(CostStorageDaily.s3_user_id == created.id)
    ) == 0
    assert db_session.scalar(
        select(func.count())
        .select_from(QuotaUsageHourly)
        .where(QuotaUsageHourly.s3_user_id == created.id)
    ) == 0
    assert db_session.scalar(
        select(func.count())
        .select_from(QuotaUsageDaily)
        .where(QuotaUsageDaily.s3_user_id == created.id)
    ) == 0
    assert db_session.scalar(
        select(func.count())
        .select_from(QuotaAlertState)
        .where(QuotaAlertState.s3_user_id == created.id)
    ) == 0
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(BucketUsageStatsSnapshot)
            .where(
                BucketUsageStatsSnapshot.scope_kind == "manager",
                BucketUsageStatsSnapshot.scope_id == f"s3u-{created.id}",
            )
        )
        == 0
    )
    assert db_session.scalar(
        select(func.count())
        .select_from(BrowserFavorite)
        .where(BrowserFavorite.context == f"s3u-{created.id}")
    ) == 0
    db_session.expire_all()
    retained_notification = db_session.get(UserNotification, notification_id)
    assert retained_notification is not None
    assert retained_notification.s3_user_id is None
    assert retained_notification.storage_endpoint_id == endpoint.id


def test_delete_user_rolls_back_partial_local_cleanup_on_failure(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    created = service.create_user(
        S3UserCreate(
            name="DeleteRollback",
            uid="delete-rollback-user",
            rgw_tenant="",
            storage_endpoint_id=endpoint.id,
        )
    )
    actor = User(
        email="s3-user-delete-rollback@example.test",
        hashed_password="x",
        role=UserRole.UI_USER.value,
        is_active=True,
    )
    db_session.add(actor)
    db_session.flush()
    db_session.add(UserS3User(user_id=actor.id, s3_user_id=created.id))
    db_session.commit()
    monkeypatch.setattr(fake, "delete_access_key", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        TagsService,
        "cleanup_orphan_definitions",
        lambda _self, **_kwargs: (_ for _ in ()).throw(RuntimeError("tag cleanup failed")),
    )

    with pytest.raises(RuntimeError, match="tag cleanup failed"):
        service.delete_user(created.id, delete_rgw=False)

    db_session.expire_all()
    assert db_session.get(S3User, created.id) is not None
    assert db_session.scalar(
        select(UserS3User).where(UserS3User.s3_user_id == created.id)
    ) is not None


def test_delete_user_rejects_active_bucket_migration_before_remote_delete(db_session, monkeypatch):
    endpoint = _seed_ceph_endpoint(db_session)
    fake = FakeRGWAdmin()
    service = _build_service(db_session, monkeypatch, fake)
    created = service.create_user(
        S3UserCreate(name="MigrationSource", uid="migration-source", rgw_tenant="", storage_endpoint_id=endpoint.id)
    )
    migration = BucketMigration(
        source_context_id=f"s3u-{created.id}",
        target_context_id="conn-999",
        status="running",
    )
    db_session.add(migration)
    db_session.commit()

    with pytest.raises(ValueError, match=rf"bucket migration {migration.id}"):
        service.delete_user(created.id, delete_rgw=True)

    assert fake.deleted_users == []
    assert fake.deleted_keys == []
    assert db_session.get(S3User, created.id) is not None


def test_list_users_and_paginated_are_sorted_case_insensitive_and_stable(db_session):
    endpoint = _seed_ceph_endpoint(db_session)
    _seed_local_user(db_session, name="Zulu", uid="sort-zulu", endpoint_id=endpoint.id)
    _seed_local_user(db_session, name="alpha", uid="sort-alpha", endpoint_id=endpoint.id)
    _seed_local_user(db_session, name="Beta", uid="sort-beta", endpoint_id=endpoint.id)
    same_1 = _seed_local_user(db_session, name="same", uid="sort-same-1", endpoint_id=endpoint.id)
    same_2 = _seed_local_user(db_session, name="same", uid="sort-same-2", endpoint_id=endpoint.id)

    service = S3UserQueryService(db_session)
    listed = service.list_users(include_quota=False)
    paginated = service.list_users_page(
        S3UserListingRequest(
            page=1,
            page_size=10,
            sort_by="name",
            sort_dir="asc",
            include_quota=False,
        )
    )

    listed_names = [entry.name for entry in listed]
    listed_same_ids = [entry.id for entry in listed if entry.name == "same"]
    paginated_names = [entry.name for entry in paginated.items]
    paginated_same_ids = [entry.id for entry in paginated.items if entry.name == "same"]

    assert paginated.total == 5
    assert listed_names == ["alpha", "Beta", "same", "same", "Zulu"]
    assert paginated_names == ["alpha", "Beta", "same", "same", "Zulu"]
    assert listed_same_ids == sorted([same_1.id, same_2.id])
    assert paginated_same_ids == sorted([same_1.id, same_2.id])


def test_list_users_page_name_and_non_name_sorts_are_stable(db_session):
    endpoint = _seed_ceph_endpoint(db_session)
    older_time = datetime(2025, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    same_1 = _seed_local_user(db_session, name="same", uid="page-same-1", endpoint_id=endpoint.id, created_at=older_time)
    same_2 = _seed_local_user(db_session, name="same", uid="page-same-2", endpoint_id=endpoint.id, created_at=older_time)
    _seed_local_user(db_session, name="alpha", uid="page-alpha", endpoint_id=endpoint.id, created_at=older_time)
    same_time = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    tie_1 = _seed_local_user(
        db_session,
        name="time-charlie",
        uid="page-time-1",
        endpoint_id=endpoint.id,
        created_at=same_time,
    )
    tie_2 = _seed_local_user(
        db_session,
        name="time-delta",
        uid="page-time-2",
        endpoint_id=endpoint.id,
        created_at=same_time,
    )
    _seed_local_user(
        db_session,
        name="time-bravo",
        uid="page-time-3",
        endpoint_id=endpoint.id,
        created_at=datetime(2026, 1, 2, 12, 0, 0, tzinfo=timezone.utc),
    )

    service = S3UserQueryService(db_session)

    name_desc_items = service.list_users_page(
        S3UserListingRequest(
            page=1,
            page_size=10,
            sort_by="name",
            sort_dir="desc",
            include_quota=False,
        )
    ).items
    same_desc_ids = [entry.id for entry in name_desc_items if entry.name == "same"]

    created_desc_items = service.list_users_page(
        S3UserListingRequest(
            page=1,
            page_size=10,
            sort_by="created_at",
            sort_dir="desc",
            include_quota=False,
        )
    ).items
    created_desc_ids = [entry.id for entry in created_desc_items]

    assert [entry.name for entry in name_desc_items[:3]] == ["time-delta", "time-charlie", "time-bravo"]
    assert same_desc_ids == sorted([same_1.id, same_2.id], reverse=True)
    assert created_desc_items[0].name == "time-bravo"
    assert created_desc_ids.index(tie_2.id) < created_desc_ids.index(tie_1.id)



@pytest.fixture(autouse=True)
def _available_manager_features(db_session):
    enable_manager_features(db_session)

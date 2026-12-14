# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from tests.feature_policy_fixtures import enable_manager_features
from tests.feature_policy_fixtures import manager_settings_fixture
from app.db import BucketMigration, BucketMigrationItem, User
from app.core.domain_enums import UserRole
from app.main import app
from app.services.access_context_contracts import BucketMigrationAccessScope
from app.routers import dependencies
from app.routers.dependencies_internal.feature_gates import ensure_manager_tool_allowed
from app.services.effective_access_service import EffectiveAccessService
from tests.s3_account_factory import make_s3_account


def _user(db_session, role: str, *, bucket_migration: bool = False) -> User:
    user = User(
        email=f"{role}@example.com",
        hashed_password="x",
        is_active=True,
        role=role,
        can_access_manager_bucket_migration=bucket_migration,
    )
    db_session.add(user)
    db_session.commit()
    return user


def _settings(*, enabled: bool):
    return manager_settings_fixture(
        bucket_migration=enabled,
    )


def test_bucket_migration_allowed_for_admin_with_user_tool_access(db_session, monkeypatch):
    monkeypatch.setattr("app.services.app_settings_service.load_app_settings_for_db", lambda _db: _settings(enabled=True))
    ensure_manager_tool_allowed(_user(db_session, UserRole.UI_ADMIN.value, bucket_migration=True), "bucket_migration", db_session)


def test_bucket_migration_allowed_for_ui_user_with_user_tool_access(db_session, monkeypatch):
    monkeypatch.setattr("app.services.app_settings_service.load_app_settings_for_db", lambda _db: _settings(enabled=True))
    ensure_manager_tool_allowed(_user(db_session, UserRole.UI_USER.value, bucket_migration=True), "bucket_migration", db_session)


def test_bucket_migration_forbidden_without_user_tool_access(db_session, monkeypatch):
    monkeypatch.setattr("app.services.app_settings_service.load_app_settings_for_db", lambda _db: _settings(enabled=True))
    with pytest.raises(HTTPException) as exc:
        ensure_manager_tool_allowed(_user(db_session, UserRole.UI_USER.value), "bucket_migration", db_session)
    assert exc.value.status_code == 403


def test_bucket_migration_forbidden_when_feature_disabled(db_session, monkeypatch):
    monkeypatch.setattr("app.services.app_settings_service.load_app_settings_for_db", lambda _db: _settings(enabled=False))
    with pytest.raises(HTTPException) as exc:
        ensure_manager_tool_allowed(_user(db_session, UserRole.UI_ADMIN.value, bucket_migration=True), "bucket_migration", db_session)
    assert exc.value.status_code == 403
    assert "feature is disabled" in str(exc.value.detail).lower()


def test_bucket_migration_forbidden_for_ui_none_role(db_session, monkeypatch):
    monkeypatch.setattr("app.services.app_settings_service.load_app_settings_for_db", lambda _db: _settings(enabled=True))
    with pytest.raises(HTTPException) as exc:
        ensure_manager_tool_allowed(_user(db_session, UserRole.UI_NONE.value), "bucket_migration", db_session)
    assert exc.value.status_code == 403


def _seed_migration(db_session, *, source_context_id: str, target_context_id: str, status: str = "draft") -> int:
    if db_session.get(User, 1) is None:
        db_session.add(
            User(
                id=1,
                email="migration-fixture@example.com",
                hashed_password="x",
                is_active=True,
                role=UserRole.UI_SUPERADMIN.value,
            )
        )
        db_session.flush()
    migration = BucketMigration(
        created_by_user_id=1,
        source_context_id=source_context_id,
        target_context_id=target_context_id,
        mode="one_shot",
        copy_bucket_settings=False,
        lock_target_writes=True,
        use_same_endpoint_copy=False,
        auto_grant_source_read_for_copy=False,
        status=status,
        parallelism_max=4,
    )
    db_session.add(migration)
    db_session.flush()
    db_session.add(
        BucketMigrationItem(
            migration_id=migration.id,
            source_bucket=f"src-{migration.id}",
            target_bucket=f"dst-{migration.id}",
            status="pending",
            step="create_bucket",
        )
    )
    db_session.commit()
    return int(migration.id)


def _override_migration_scope(
    *,
    user_id: int = 1,
    allowed_context_ids: set[str],
    admin_account_context_ids: set[str] | None = None,
):
    user = User(
        id=user_id,
        email=f"user-{user_id}@example.com",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_SUPERADMIN.value,
    )

    def _dep() -> BucketMigrationAccessScope:
        return BucketMigrationAccessScope(
            user=user,
            allowed_context_ids=allowed_context_ids,
            admin_account_context_ids=admin_account_context_ids or set(),
        )

    app.dependency_overrides[dependencies.get_current_bucket_migration_scope] = _dep


def test_manager_migration_list_is_scoped_to_authorized_contexts(client, db_session):
    migration_in_scope = _seed_migration(db_session, source_context_id="10", target_context_id="20")
    _seed_migration(db_session, source_context_id="10", target_context_id="30")
    _seed_migration(db_session, source_context_id="40", target_context_id="20")
    migration = db_session.get(BucketMigration, migration_in_scope)
    migration.items[0].status = "failed"
    db_session.commit()
    _override_migration_scope(allowed_context_ids={"10", "20"})
    try:
        response = client.get("/api/manager/migrations")
        assert response.status_code == 200
        payload = response.json()
        assert [entry["id"] for entry in payload["items"]] == [migration_in_scope]
        counts = {
            "total_items": 1,
            "completed_items": 0,
            "failed_items": 1,
            "canceled_items": 0,
            "awaiting_items": 0,
        }
        assert {field: payload["items"][0][field] for field in counts} == counts
        detail = client.get(f"/api/manager/migrations/{migration_in_scope}")
        assert detail.status_code == 200
        detail_payload = detail.json()
        assert {field: detail_payload[field] for field in counts} == counts
        assert set(payload["items"][0]) == {
            "id",
            "source_context_id",
            "target_context_id",
            "status",
            "precheck_checked_at",
            "preparation_status",
            "preparation_completed_items",
            "maintenance_status",
            "total_items",
            "completed_items",
            "failed_items",
            "canceled_items",
            "awaiting_items",
            "updated_at",
        }

        filtered = client.get("/api/manager/migrations", params={"context_id": "30"})
        assert filtered.status_code == 200
        assert filtered.json()["items"] == []
    finally:
        app.dependency_overrides.pop(dependencies.get_current_bucket_migration_scope, None)


def test_manager_migration_get_and_start_return_404_when_out_of_scope(client, db_session):
    migration_id = _seed_migration(db_session, source_context_id="10", target_context_id="30", status="draft")
    _override_migration_scope(allowed_context_ids={"10", "20"})
    try:
        get_response = client.get(f"/api/manager/migrations/{migration_id}")
        assert get_response.status_code == 404

        start_response = client.post(f"/api/manager/migrations/{migration_id}/start", json={"configuration_revision": 1})
        assert start_response.status_code == 404
    finally:
        app.dependency_overrides.pop(dependencies.get_current_bucket_migration_scope, None)


def test_manager_migration_create_rejects_context_out_of_scope(client):
    _override_migration_scope(allowed_context_ids={"10", "20"})
    try:
        response = client.post(
            "/api/manager/migrations",
            json={
                "source_context_id": "99",
                "target_context_id": "20",
                "buckets": [{"source_bucket": "bucket-a", "target_bucket": "bucket-a-dst"}],
            },
        )
        assert response.status_code == 403
    finally:
        app.dependency_overrides.pop(dependencies.get_current_bucket_migration_scope, None)


def test_manager_migration_create_rejects_update_revision_field(client):
    _override_migration_scope(allowed_context_ids={"10", "20"})
    try:
        response = client.post(
            "/api/manager/migrations",
            json={
                "source_context_id": "10",
                "target_context_id": "20",
                "configuration_revision": 1,
                "buckets": [{"source_bucket": "bucket-a", "target_bucket": "bucket-a-dst"}],
            },
        )
        assert response.status_code == 422
    finally:
        app.dependency_overrides.pop(dependencies.get_current_bucket_migration_scope, None)


def test_manager_migration_update_rejects_context_out_of_scope(client, db_session):
    migration_id = _seed_migration(db_session, source_context_id="10", target_context_id="20", status="draft")
    _override_migration_scope(allowed_context_ids={"10", "20"})
    try:
        response = client.put(
            f"/api/manager/migrations/{migration_id}",
            json={
                "source_context_id": "10",
                "target_context_id": "999",
                "configuration_revision": 1,
                "buckets": [{"source_bucket": "bucket-a", "target_bucket": "bucket-a-dst"}],
            },
        )
        assert response.status_code == 403
    finally:
        app.dependency_overrides.pop(dependencies.get_current_bucket_migration_scope, None)


def test_manager_migration_update_requires_configuration_revision(client, db_session):
    migration_id = _seed_migration(
        db_session,
        source_context_id="10",
        target_context_id="20",
        status="draft",
    )
    _override_migration_scope(allowed_context_ids={"10", "20"})
    try:
        response = client.put(
            f"/api/manager/migrations/{migration_id}",
            json={
                "source_context_id": "10",
                "target_context_id": "20",
                "buckets": [{"source_bucket": "bucket-a", "target_bucket": "bucket-a-dst"}],
            },
        )
        assert response.status_code == 422
    finally:
        app.dependency_overrides.pop(dependencies.get_current_bucket_migration_scope, None)


def test_manager_migration_create_rejects_cross_account_when_one_account_not_admin(client):
    _override_migration_scope(allowed_context_ids={"10", "20"}, admin_account_context_ids={"10"})
    try:
        response = client.post(
            "/api/manager/migrations",
            json={
                "source_context_id": "10",
                "target_context_id": "20",
                "buckets": [{"source_bucket": "bucket-a", "target_bucket": "bucket-a-dst"}],
            },
        )
        assert response.status_code == 403
        assert "admin access on both source and target account contexts" in response.json()["detail"].lower()
    finally:
        app.dependency_overrides.pop(dependencies.get_current_bucket_migration_scope, None)


def test_manager_migration_precheck_and_start_reject_cross_account_non_admin_scope(client, db_session):
    migration_id = _seed_migration(db_session, source_context_id="10", target_context_id="20", status="draft")
    _override_migration_scope(allowed_context_ids={"10", "20"}, admin_account_context_ids={"10"})
    try:
        precheck_response = client.post(f"/api/manager/migrations/{migration_id}/precheck")
        assert precheck_response.status_code == 403

        start_response = client.post(f"/api/manager/migrations/{migration_id}/start", json={"configuration_revision": 1})
        assert start_response.status_code == 403
    finally:
        app.dependency_overrides.pop(dependencies.get_current_bucket_migration_scope, None)


def test_bucket_migration_scope_does_not_grant_superadmin_implicit_contexts(db_session):
    user = User(
        email="super-migration@example.com",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_SUPERADMIN.value,
    )
    account_a = make_s3_account(db_session, name="scope-account-a")
    account_b = make_s3_account(db_session, name="scope-account-b")
    db_session.add_all([user, account_a, account_b])
    db_session.commit()

    scope = EffectiveAccessService(db_session).build_bucket_migration_scope(user)

    assert scope.allowed_context_ids == set()
    assert scope.admin_account_context_ids == set()


def test_bucket_migration_scope_resolves_access_once_per_request(db_session, monkeypatch):
    monkeypatch.setattr("app.services.app_settings_service.load_app_settings_for_db", lambda _db: _settings(enabled=True))
    user = _user(db_session, UserRole.UI_USER.value, bucket_migration=True)
    resolve_user = EffectiveAccessService.resolve_user

    with patch.object(EffectiveAccessService, "resolve_user", autospec=True, side_effect=resolve_user) as resolve:
        scope = dependencies.get_current_bucket_migration_scope(user=user, db=db_session)

    assert scope.user is user
    assert scope.allowed_context_ids == set()
    assert scope.admin_account_context_ids == set()
    assert resolve.call_count == 1



@pytest.fixture(autouse=True)
def _available_features(db_session):
    enable_manager_features(db_session)

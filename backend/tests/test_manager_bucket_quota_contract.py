# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations
import pytest

from app.db import S3Account, S3Connection, StorageEndpoint, User, UserS3Account
from app.core.domain_enums import ManagerAccountRole, UserRole
from app.main import app
from app.models.app_settings import AppSettings
from app.models.storage_endpoint import StorageEndpointAdminOpsPermissions
from app.routers import dependencies
from app.routers.manager import buckets as manager_buckets_router
from app.services import app_settings_service
from app.services.s3_execution_context import S3ExecutionContext
from tests.s3_connection_factory import custom_endpoint_fields
from tests.storage_endpoint_features import persisted_endpoint_features


@pytest.fixture(autouse=True)
def _enable_manager_bucket_quota(monkeypatch):
    settings = AppSettings()
    settings.manager.feature_policies.bucket_quota_management = "targeted"
    monkeypatch.setattr(app_settings_service, "load_app_settings_for_db", lambda _db: settings)


def _quota_user(db_session) -> User:
    user = User(
        email="quota-user@example.com",
        full_name="Quota User",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_ADMIN.value,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _quota_account(db_session, *, allow_target: bool = True) -> S3Account:
    endpoint = StorageEndpoint(
        name="Ceph quota endpoint",
        endpoint_url="https://s3.example.test",
        provider="ceph",
        admin_access_key="endpoint-admin-ak",
        admin_secret_key="endpoint-admin-sk",
        features=persisted_endpoint_features('{"features":{"admin":{"enabled":true,"endpoint":"https://admin.example.test"}}}'),
    )
    account = S3Account(
        name="quota-account",
        rgw_account_id="RGW00000000000000033",
        rgw_user_uid="rgw00000000000000033-admin",
        rgw_access_key="account-ak",
        rgw_secret_key="account-sk",
        allow_bucket_quota_management=allow_target,
    )
    account.storage_endpoint = endpoint
    db_session.add_all([endpoint, account])
    db_session.commit()
    db_session.refresh(account)
    return account


def _grant_manager_access(db_session, user: User, account: S3Account) -> None:
    db_session.add(
        UserS3Account(
            user_id=user.id,
            account_id=account.id,
            manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
            portal_role=None,
        )
    )
    db_session.commit()


class _FakeAuditService:
    def record_action(self, **kwargs):  # noqa: ANN003
        self.last_action = kwargs


def test_manager_bucket_quota_update_requires_effective_manager_access(client, db_session):
    user = _quota_user(db_session)
    account = _quota_account(db_session)
    app.dependency_overrides[dependencies.get_current_user] = lambda: user
    app.dependency_overrides[dependencies.get_current_actor] = lambda: user
    try:
        response = client.put(
            "/api/manager/buckets/demo-bucket/quota",
            params={"context_id": account.id},
            json={"enabled": True, "max_size_bytes": 1 * 1024**3, "max_objects": 1000},
        )
    finally:
        app.dependency_overrides.pop(dependencies.get_current_user, None)
        app.dependency_overrides.pop(dependencies.get_current_actor, None)

    assert response.status_code == 403
    assert response.json()["detail"] == "Not authorized for this account"


def test_manager_bucket_quota_update_requires_target_grant(client, db_session):
    user = _quota_user(db_session)
    account = _quota_account(db_session, allow_target=False)
    _grant_manager_access(db_session, user, account)
    app.dependency_overrides[dependencies.get_current_user] = lambda: user
    app.dependency_overrides[dependencies.get_current_actor] = lambda: user
    try:
        response = client.put(
            "/api/manager/buckets/demo-bucket/quota",
            params={"context_id": account.id},
            json={"enabled": True, "max_size_bytes": 1 * 1024**3, "max_objects": 1000},
        )
    finally:
        app.dependency_overrides.pop(dependencies.get_current_user, None)
        app.dependency_overrides.pop(dependencies.get_current_actor, None)

    assert response.status_code == 403
    assert response.json()["detail"] == "Bucket quota management is not enabled for this resource"


def test_manager_bucket_quota_update_succeeds_with_privileged_access(client, db_session, monkeypatch):
    user = _quota_user(db_session)
    account = _quota_account(db_session)
    _grant_manager_access(db_session, user, account)
    captured: dict[str, object] = {}

    class FakeBucketsService:
        def set_bucket_quota(self, name, context_arg, payload):  # noqa: ANN001
            captured["bucket"] = name
            captured["context"] = context_arg
            captured["payload"] = payload
            return {"updated": True, "bucket": name}

    app.dependency_overrides[dependencies.get_current_user] = lambda: user
    app.dependency_overrides[dependencies.get_current_actor] = lambda: user
    app.dependency_overrides[manager_buckets_router.get_bucket_quota_service] = lambda: FakeBucketsService()
    app.dependency_overrides[manager_buckets_router.get_audit_service] = lambda: _FakeAuditService()
    monkeypatch.setattr(
        "app.services.manager_ceph_management_access_service._resolve_endpoint_admin_ops_permissions",
        lambda _endpoint: StorageEndpointAdminOpsPermissions(
            users_read=False,
            users_write=False,
            buckets_read=True,
            buckets_write=True,
            accounts_read=False,
            accounts_write=False,
            usage_read=False,
            usage_write=False,
        ),
    )
    try:
        response = client.put(
            "/api/manager/buckets/demo-bucket/quota",
            params={"context_id": account.id},
            json={"enabled": True, "max_size_bytes": 2 * 1024**3 + 1024, "max_objects": 2000},
        )
    finally:
        app.dependency_overrides.pop(dependencies.get_current_user, None)
        app.dependency_overrides.pop(dependencies.get_current_actor, None)
        app.dependency_overrides.pop(manager_buckets_router.get_bucket_quota_service, None)
        app.dependency_overrides.pop(manager_buckets_router.get_audit_service, None)

    assert response.status_code == 204, response.text
    assert response.content == b""
    assert captured["bucket"] == "demo-bucket"
    assert captured["context"].id == account.id
    assert captured["payload"].max_size_bytes == 2 * 1024**3 + 1024


def test_browser_bucket_quota_route_is_not_exposed(client):
    response = client.put(
        "/api/browser/buckets/config/demo-bucket/quota",
        json={"enabled": True, "max_size_bytes": 1024**3},
    )

    assert response.status_code == 404


def test_embedded_browser_private_connection_cannot_forge_manager_quota_update(client, db_session):
    user = _quota_user(db_session)
    ceph_calls: list[str] = []

    def fail_if_ceph_service_is_resolved():
        ceph_calls.append("resolved")
        raise AssertionError("Ceph service must not be resolved for an ineligible Browser context")

    connection = S3Connection(
        id=44,
        name="private-browser",
        access_key_id="AK",
        secret_access_key="SK",
        is_shared=False,
        access_browser=True,
        **custom_endpoint_fields("https://private.example.test", force_path_style=True),
    )
    context = S3ExecutionContext.from_connection(connection)
    app.dependency_overrides[dependencies.get_current_user] = lambda: user
    app.dependency_overrides[dependencies.get_current_actor] = lambda: user
    app.dependency_overrides[dependencies.get_s3_execution_context] = lambda: context
    app.dependency_overrides[manager_buckets_router.get_bucket_quota_service] = fail_if_ceph_service_is_resolved
    try:
        response = client.put(
            "/api/manager/buckets/demo-bucket/quota",
            params={"context_id": "conn-44"},
            json={"enabled": True, "max_size_bytes": 1 * 1024**3},
        )
    finally:
        app.dependency_overrides.pop(dependencies.get_current_user, None)
        app.dependency_overrides.pop(dependencies.get_current_actor, None)
        app.dependency_overrides.pop(dependencies.get_s3_execution_context, None)
        app.dependency_overrides.pop(manager_buckets_router.get_bucket_quota_service, None)

    assert response.status_code == 403
    assert response.json()["detail"] == "Bucket quota management is not available for this context"
    assert ceph_calls == []


def test_manager_bucket_quota_update_requires_explicit_enabled(client, db_session, monkeypatch):
    user = _quota_user(db_session)
    account = _quota_account(db_session)
    _grant_manager_access(db_session, user, account)
    app.dependency_overrides[dependencies.get_current_user] = lambda: user
    app.dependency_overrides[dependencies.get_current_actor] = lambda: user
    monkeypatch.setattr(
        "app.services.manager_ceph_management_access_service._resolve_endpoint_admin_ops_permissions",
        lambda _endpoint: StorageEndpointAdminOpsPermissions(
            users_read=False,
            users_write=False,
            buckets_read=True,
            buckets_write=True,
            accounts_read=False,
            accounts_write=False,
            usage_read=False,
            usage_write=False,
        ),
    )
    try:
        response = client.put(
            "/api/manager/buckets/demo-bucket/quota",
            params={"context_id": account.id},
            json={"max_objects": 1000},
        )
    finally:
        app.dependency_overrides.pop(dependencies.get_current_user, None)
        app.dependency_overrides.pop(dependencies.get_current_actor, None)

    assert response.status_code == 422

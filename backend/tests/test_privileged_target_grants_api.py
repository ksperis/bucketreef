import pytest
from fastapi.testclient import TestClient

from tests.feature_policy_fixtures import enable_manager_features
from app.db import S3User, StorageEndpoint, User
from app.core.domain_enums import StorageProvider, UserRole
from app.main import app
from app.routers import dependencies
from tests.s3_account_factory import make_s3_account


def _ui_admin() -> User:
    return User(
        id=2001,
        email="admin-target-grants@example.com",
        full_name="Admin",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_ADMIN.value,
    )


def _s3_user_endpoint(db_session, *, name: str) -> StorageEndpoint:
    endpoint = StorageEndpoint(
        name=name,
        endpoint_url=f"https://{name}.example.test",
        provider=StorageProvider.CEPH.value,
        is_default=True,
    )
    db_session.add(endpoint)
    db_session.flush()
    return endpoint


def test_ui_admin_can_grant_account_bucket_quota_target(client: TestClient, db_session):
    account = make_s3_account(db_session, name="privileged-account", rgw_account_id="RGW00000000000000042")
    db_session.add(account)
    db_session.commit()
    db_session.refresh(account)

    app.dependency_overrides[dependencies.get_current_ui_admin] = _ui_admin

    response = client.patch(
        f"/api/admin/accounts/{account.id}",
        json={"feature_overrides": {"bucket_quota_management": True}},
    )

    assert response.status_code == 200, response.text
    db_session.refresh(account)
    assert account.feature_overrides["bucket_quota_management"] is True


def test_ui_admin_can_update_account_without_changing_privileged_target(client: TestClient, db_session):
    account = make_s3_account(db_session, name="regular-account", rgw_account_id="RGW00000000000000043")
    db_session.add(account)
    db_session.commit()
    db_session.refresh(account)

    app.dependency_overrides[dependencies.get_current_ui_admin] = _ui_admin

    response = client.patch(
        f"/api/admin/accounts/{account.id}",
        json={
            "name": "regular-account-renamed",
            "feature_overrides": {"bucket_quota_management": False},
        },
    )

    assert response.status_code == 200, response.text
    db_session.refresh(account)
    assert account.name == "regular-account-renamed"
    assert account.feature_overrides["bucket_quota_management"] is False


def test_ui_admin_can_grant_s3_user_privileged_targets(client: TestClient, db_session):
    endpoint = _s3_user_endpoint(db_session, name="privileged-user-ceph")
    s3_user = S3User(
        name="privileged-user",
        rgw_user_uid="privileged-user",
        rgw_access_key="AKIA",
        rgw_secret_key="SECRET",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(s3_user)
    db_session.commit()
    db_session.refresh(s3_user)

    app.dependency_overrides[dependencies.get_current_ui_admin] = _ui_admin

    response = client.patch(
        f"/api/admin/s3-users/{s3_user.id}",
        json={
            "feature_overrides": {
                "bucket_quota_management": True,
                "ceph_s3_user_keys": True,
            },
        },
    )

    assert response.status_code == 200, response.text
    db_session.refresh(s3_user)
    assert s3_user.feature_overrides["bucket_quota_management"] is True
    assert s3_user.feature_overrides["ceph_s3_user_keys"] is True


def test_ui_admin_can_update_s3_user_without_changing_privileged_targets(client: TestClient, db_session):
    endpoint = _s3_user_endpoint(db_session, name="regular-user-ceph")
    s3_user = S3User(
        name="regular-user",
        rgw_user_uid="regular-user",
        rgw_access_key="AKIA",
        rgw_secret_key="SECRET",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(s3_user)
    db_session.commit()
    db_session.refresh(s3_user)

    app.dependency_overrides[dependencies.get_current_ui_admin] = _ui_admin

    response = client.patch(
        f"/api/admin/s3-users/{s3_user.id}",
        json={
            "name": "regular-user-renamed",
            "feature_overrides": {
                "bucket_quota_management": False,
                "ceph_s3_user_keys": False,
            },
        },
    )

    assert response.status_code == 200, response.text
    db_session.refresh(s3_user)
    assert s3_user.name == "regular-user-renamed"
    assert s3_user.feature_overrides["bucket_quota_management"] is False
    assert s3_user.feature_overrides["ceph_s3_user_keys"] is False



@pytest.fixture(autouse=True)
def _available_manager_features(db_session):
    enable_manager_features(db_session)

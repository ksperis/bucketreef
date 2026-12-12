# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import pytest

from app.db import S3Account
from app.main import app
from app.models.app_settings import AppSettings
from app.routers.admin import s3_accounts as admin_accounts_router
from app.services.portal.exceptions import PortalOperationError
from app.services.portal import settings as portal_settings_module
from tests.s3_account_factory import make_s3_account


class _CapturingAuditService:
    def __init__(self) -> None:
        self.actions: list[dict] = []

    def record_action(self, **kwargs):  # noqa: ANN003
        self.actions.append(kwargs)


def _seed_account(db_session, *, overrides: dict | None = None) -> S3Account:
    account = make_s3_account(
        db_session,
        name="portal-admin-account",
        rgw_account_id="RGW-PORTAL-ADMIN",
        rgw_access_key="AK",
        rgw_secret_key="SK",
        portal_settings_override=overrides or None,
    )
    db_session.add(account)
    db_session.commit()
    db_session.refresh(account)
    return account


def test_admin_get_account_portal_settings_returns_account_overrides(client, db_session):
    account = _seed_account(
        db_session,
        overrides={"allow_private_storage_space_create": False},
    )

    response = client.get(f"/api/admin/accounts/{account.id}/portal-settings")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["admin_override"]["allow_private_storage_space_create"] is False
    assert "portal_manager_override" not in body
    assert "override_policy" not in body
    assert body["delegated_to_portal_managers"] is False
    assert body["portal_collaborator_role_management_delegated"] is False
    assert body["portal_collaborator_addition_delegated"] is False


def test_admin_patch_account_portal_settings_replaces_override_and_audits(client, db_session, monkeypatch):
    monkeypatch.setattr(portal_settings_module, "load_app_settings_for_db", lambda _db: AppSettings())
    audit = _CapturingAuditService()
    app.dependency_overrides[admin_accounts_router.get_audit_service] = lambda: audit
    account = _seed_account(
        db_session,
        overrides={
            "allow_portal_user_access_key_create": True,
            "bucket_defaults": {"enable_cors": True},
        },
    )

    response = client.patch(
        f"/api/admin/accounts/{account.id}/portal-settings",
        json={
            "override": {
                "cost_estimation_enabled": True,
                "allow_private_storage_space_create": False,
                "allow_portal_user_external_sharing": True,
                "bucket_defaults": {
                    "versioning": True,
                    "noncurrent_version_expiration_days": 45,
                },
            },
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["admin_override"]["cost_estimation_enabled"] is True
    assert body["effective"]["cost_estimation_enabled"] is True
    assert body["admin_override"]["allow_private_storage_space_create"] is False
    assert body["admin_override"]["allow_portal_user_external_sharing"] is True
    assert body["effective"]["allow_portal_user_external_sharing"] is True
    assert body["admin_override"]["bucket_defaults"]["versioning"] is True
    assert body["admin_override"]["bucket_defaults"]["noncurrent_version_expiration_days"] == 45
    assert body["effective"]["bucket_defaults"]["noncurrent_version_expiration_days"] == 45
    assert "portal_manager_override" not in body
    assert "override_policy" not in body

    db_session.refresh(account)
    stored = account.portal_settings_override
    assert stored["cost_estimation_enabled"] is True
    assert stored["allow_private_storage_space_create"] is False
    assert stored["allow_portal_user_external_sharing"] is True

    assert len(audit.actions) == 1
    assert audit.actions[0]["action"] == "update_account_portal_settings"
    assert audit.actions[0]["scope"] == "admin"
    assert audit.actions[0]["account"] is account
    assert audit.actions[0]["metadata"]["admin_override"]["bucket_defaults"]["versioning"] is True


def test_account_cost_override_can_disable_enabled_global_default(client, db_session, monkeypatch):
    settings = AppSettings()
    settings.portal.feature_policies.cost_estimation = "default_on"
    monkeypatch.setattr(portal_settings_module, "load_app_settings_for_db", lambda _db: settings)
    account = _seed_account(
        db_session,
        overrides={"cost_estimation_enabled": False},
    )

    response = client.get(f"/api/admin/accounts/{account.id}/portal-settings")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["admin_override"]["cost_estimation_enabled"] is False
    assert body["effective"]["cost_estimation_enabled"] is False


def test_admin_patch_account_portal_settings_rejects_non_positive_expiration_days(client, db_session):
    account = _seed_account(db_session)

    response = client.patch(
        f"/api/admin/accounts/{account.id}/portal-settings",
        json={"override": {"bucket_defaults": {"noncurrent_version_expiration_days": 0}}},
    )

    assert response.status_code == 422, response.text


def test_admin_patch_account_portal_settings_rejects_null_control_fields(client, db_session):
    account = _seed_account(db_session)

    for field in (
        "override",
        "delegated_to_portal_managers",
        "portal_collaborator_role_management_delegated",
        "portal_collaborator_addition_delegated",
    ):
        response = client.patch(
            f"/api/admin/accounts/{account.id}/portal-settings",
            json={field: None},
        )
        assert response.status_code == 422, (field, response.text)


def test_admin_patch_account_portal_settings_rejects_unknown_fields(client, db_session):
    account = _seed_account(db_session)

    response = client.patch(
        f"/api/admin/accounts/{account.id}/portal-settings",
        json={"portal_manager": {"cost_estimation_enabled": True}},
    )

    assert response.status_code == 422, response.text


def test_admin_can_delegate_shared_portal_overrides(client, db_session):
    account = _seed_account(
        db_session,
        overrides={"allow_private_storage_space_create": False},
    )

    response = client.patch(
        f"/api/admin/accounts/{account.id}/portal-settings",
        json={
            "delegated_to_portal_managers": True,
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["admin_override"]["allow_private_storage_space_create"] is False
    assert body["delegated_to_portal_managers"] is True
    db_session.refresh(account)
    assert account.portal_settings_delegated is True


def test_admin_can_explicitly_clear_shared_portal_overrides(client, db_session):
    account = _seed_account(
        db_session,
        overrides={"cost_estimation_enabled": True},
    )

    response = client.patch(
        f"/api/admin/accounts/{account.id}/portal-settings",
        json={
            "override": {},
            "delegated_to_portal_managers": True,
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["admin_override"] == {}
    assert body["delegated_to_portal_managers"] is True
    db_session.refresh(account)
    assert account.portal_settings_override is None
    assert account.portal_settings_delegated is True


def test_admin_can_update_collaborator_delegations_independently(client, db_session):
    account = _seed_account(db_session)

    addition = client.patch(
        f"/api/admin/accounts/{account.id}/portal-settings",
        json={"portal_collaborator_addition_delegated": True},
    )

    assert addition.status_code == 200, addition.text
    assert addition.json()["portal_collaborator_addition_delegated"] is True
    assert addition.json()["portal_collaborator_role_management_delegated"] is False
    db_session.refresh(account)
    assert account.portal_collaborator_addition_delegated is True
    assert account.portal_collaborator_role_management_delegated is False

    role_management = client.patch(
        f"/api/admin/accounts/{account.id}/portal-settings",
        json={
            "portal_collaborator_addition_delegated": False,
            "portal_collaborator_role_management_delegated": True,
        },
    )

    assert role_management.status_code == 200, role_management.text
    assert role_management.json()["portal_collaborator_addition_delegated"] is False
    assert role_management.json()["portal_collaborator_role_management_delegated"] is True
    db_session.refresh(account)
    assert account.portal_collaborator_addition_delegated is False
    assert account.portal_collaborator_role_management_delegated is True


def test_admin_account_portal_settings_returns_404_for_unknown_account(client):
    response = client.get("/api/admin/accounts/999999/portal-settings")

    assert response.status_code == 404


def test_admin_patch_account_portal_settings_maps_expected_operation_error(client, monkeypatch, db_session):
    constructed_with = []

    class FakeService:
        def __init__(self, db):
            constructed_with.append(db)

        def update(self, *_args, **_kwargs):
            raise PortalOperationError("Portal logging update failed")

    monkeypatch.setattr(admin_accounts_router, "AdminAccountPortalSettingsService", FakeService)

    response = client.patch(
        "/api/admin/accounts/1/portal-settings",
        json={"override": {}},
    )

    assert response.status_code == 502
    assert response.json()["detail"] == "Portal logging update failed"
    assert constructed_with == [db_session]


def test_admin_patch_account_portal_settings_propagates_unexpected_runtime_error(client, monkeypatch):
    class FakeService:
        def __init__(self, db):
            pass

        def update(self, *_args, **_kwargs):
            raise RuntimeError("unexpected portal settings regression")

    monkeypatch.setattr(admin_accounts_router, "AdminAccountPortalSettingsService", FakeService)

    with pytest.raises(RuntimeError, match="unexpected portal settings regression"):
        client.patch(
            "/api/admin/accounts/1/portal-settings",
            json={"override": {}},
        )

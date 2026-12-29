# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import base64
import json
import pytest
from sqlalchemy import func, select
from app.main import app
from app.db import AuditLog, UiAsset, UiGroup, User
from app.core.domain_enums import UserRole
from app.routers import dependencies
from fastapi.testclient import TestClient
from tests.s3_account_factory import make_s3_account
from tests.auth_test_utils import authenticate_ui_client


@pytest.fixture(autouse=True)
def interactive_admin_session(client: TestClient, db_session):
    session_user = User(
        email="route-test-session@example.com",
        full_name="Route Test Session",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_NONE.value,
    )
    db_session.add(session_user)
    db_session.commit()
    authenticate_ui_client(client, db_session, session_user, mfa_verified=True)


@pytest.fixture
def seed_user_account(db_session):
    acc = make_s3_account(db_session, name="api-acc", rgw_account_id="RGW00000000000000002")
    db_session.add(acc)
    db_session.flush()
    usr = User(
        email="api-user@example.com",
        full_name="API",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_USER.value,
    )
    db_session.add(usr)
    db_session.commit()
    return usr, acc


def _user_create_payload(
    *,
    email: str,
    password: str,
    role: str = UserRole.UI_USER.value,
    **overrides: object,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "email": email,
        "password": password,
        "role": role,
        "can_access_ceph_admin": False,
        "can_access_storage_ops": False,
        "can_create_manual_private_connections": False,
        "allow_multisite_endpoint_switching": False,
        "manager_tool_access": {},
        "browser_advanced_features_enabled": False,
    }
    payload.update(overrides)
    return payload


@pytest.mark.parametrize(
    "legacy_role",
    ["super_admin", "superadmin", "account_admin", "admin", "account_user", "user", "none"],
)
def test_admin_user_api_rejects_legacy_ui_roles(
    client: TestClient,
    seed_user_account,
    legacy_role: str,
):
    user, _ = seed_user_account

    create_response = client.post(
        "/api/admin/users",
        json=_user_create_payload(
            email=f"legacy-{legacy_role}@example.com",
            password="secret-pass-01",
            role=legacy_role,
        ),
    )
    update_response = client.patch(
        f"/api/admin/users/{user.id}",
        json={"role": legacy_role},
    )

    assert create_response.status_code == 422
    assert update_response.status_code == 422


def test_admin_user_list_rejects_retired_sort_alias(client: TestClient):
    response = client.get("/api/admin/users", params={"sort_by": "created_at"})

    assert response.status_code == 422


def test_update_user_replaces_account_links_atomically(client: TestClient, db_session, seed_user_account):
    usr, first_account = seed_user_account
    second_account = make_s3_account(
        db_session,
        name="api-acc-2",
        rgw_account_id="RGW00000000000000003",
    )
    db_session.add(second_account)
    db_session.commit()

    response = client.patch(
        f"/api/admin/users/{usr.id}",
        json={
            "account_links": [
                {
                    "account_id": second_account.id,
                    "manager_role": "account_administrator",
                    "portal_role": None,
                    "allow_manager_browser_data_access": True,
                }
            ]
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert "accounts" not in payload
    assert payload["account_links"] == [
        {
            "account_id": second_account.id,
            "name": second_account.name,
            "rgw_account_id": second_account.rgw_account_id,
            "manager_role": "account_administrator",
            "portal_role": None,
            "allow_manager_browser_data_access": True,
            "browser_mode": None,
        }
    ]
    assert first_account.id not in [link["account_id"] for link in payload["account_links"]]


@pytest.mark.parametrize(
    "invalid_link",
    [
        {"role": "portal_user"},
        {"manager_role": "account_administrator"},
        {"portal_role": "portal_user"},
        {"manager_role": None, "portal_role": None},
        {
            "manager_role": None,
            "portal_role": "portal_user",
            "allow_manager_browser_data_access": True,
        },
    ],
)
def test_update_user_rejects_invalid_account_access_contracts(
    client: TestClient,
    seed_user_account,
    invalid_link: dict[str, object],
):
    user, account = seed_user_account

    response = client.patch(
        f"/api/admin/users/{user.id}",
        json={"account_links": [{"account_id": account.id, **invalid_link}]},
    )

    assert response.status_code == 422


def test_update_user_rejects_removed_s3_user_ids_contract(
    client: TestClient,
    seed_user_account,
):
    user, _ = seed_user_account
    response = client.patch(
        f"/api/admin/users/{user.id}",
        json={"s3_user_ids": [99999]},
    )
    assert response.status_code == 422


def test_admin_cannot_create_superadmin_or_grant_ceph_admin(client: TestClient):
    admin_user = User(
        id=1001,
        email="admin@example.com",
        full_name="Admin",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_ADMIN.value,
    )
    app.dependency_overrides[dependencies.get_current_ui_admin] = lambda: admin_user

    resp = client.post(
        "/api/admin/users",
        json=_user_create_payload(
            email="new-superadmin@example.com",
            password="secret-pass-01",
            role=UserRole.UI_SUPERADMIN.value,
        ),
    )
    assert resp.status_code == 403, resp.text

    resp = client.post(
        "/api/admin/users",
        json=_user_create_payload(
            email="new-admin@example.com",
            password="secret-pass-02",
            role=UserRole.UI_ADMIN.value,
            can_access_ceph_admin=True,
        ),
    )
    assert resp.status_code == 403, resp.text


def test_admin_cannot_assign_group_that_grants_ceph_admin(
    client: TestClient,
    db_session,
):
    privileged_group = UiGroup(
        name="privileged-ceph-group",
        can_access_ceph_admin=True,
    )
    db_session.add(privileged_group)
    db_session.commit()
    db_session.refresh(privileged_group)
    admin_user = User(
        id=1012,
        email="group-admin@example.com",
        full_name="Group Admin",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_ADMIN.value,
    )
    app.dependency_overrides[dependencies.get_current_ui_admin] = (
        lambda: admin_user
    )

    response = client.post(
        "/api/admin/users",
        json=_user_create_payload(
            email="privileged-group-member@example.com",
            password="secret-pass-05",
            group_ids=[privileged_group.id],
        ),
    )

    assert response.status_code == 403, response.text
    assert "assign groups" in response.json()["detail"]


def test_create_user_applies_initial_account_links_in_same_request(
    client: TestClient,
    db_session,
):
    account = make_s3_account(
        db_session,
        name="initial-user-account",
        rgw_account_id="RGW00000000000000009",
    )
    db_session.add(account)
    db_session.commit()

    response = client.post(
        "/api/admin/users",
        json=_user_create_payload(
            email="created-with-links@example.com",
            password="secret-pass-06",
            account_links=[
                {
                    "account_id": account.id,
                    "manager_role": "account_administrator",
                    "portal_role": None,
                    "allow_manager_browser_data_access": True,
                }
            ],
        ),
    )

    assert response.status_code == 201, response.text
    assert response.json()["account_links"] == [
        {
            "account_id": account.id,
            "name": account.name,
            "rgw_account_id": account.rgw_account_id,
            "manager_role": "account_administrator",
            "portal_role": None,
            "allow_manager_browser_data_access": True,
            "browser_mode": None,
        }
    ]


def test_create_user_rolls_back_when_initial_association_is_invalid(
    client: TestClient,
    db_session,
):
    email = "invalid-initial-link@example.com"
    response = client.post(
        "/api/admin/users",
        json=_user_create_payload(
            email=email,
            password="secret-pass-07",
            account_links=[
                {
                    "account_id": 999999,
                    "manager_role": "account_administrator",
                    "portal_role": None,
                    "allow_manager_browser_data_access": False,
                }
            ],
        ),
    )

    assert response.status_code == 400, response.text
    assert db_session.scalar(select(func.count()).select_from(User).where(User.email == email)) == 0


def test_superadmin_can_create_superadmin_and_grant_ceph_admin(client: TestClient):
    super_admin_user = User(
        id=1002,
        email="superadmin@example.com",
        full_name="Super Admin",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_SUPERADMIN.value,
    )
    app.dependency_overrides[dependencies.get_current_ui_admin] = lambda: super_admin_user

    create_superadmin = client.post(
        "/api/admin/users",
        json=_user_create_payload(
            email="new-superadmin@example.com",
            password="secret-pass-03",
            role=UserRole.UI_SUPERADMIN.value,
        ),
    )
    assert create_superadmin.status_code == 201, create_superadmin.text
    assert create_superadmin.json()["role"] == UserRole.UI_SUPERADMIN.value
    assert create_superadmin.json()["can_create_manual_private_connections"] is False

    create_admin_with_ceph = client.post(
        "/api/admin/users",
        json=_user_create_payload(
            email="new-admin@example.com",
            password="secret-pass-04",
            role=UserRole.UI_ADMIN.value,
            can_access_ceph_admin=True,
            can_create_manual_private_connections=True,
        ),
    )
    assert create_admin_with_ceph.status_code == 201, create_admin_with_ceph.text
    payload = create_admin_with_ceph.json()
    assert payload["role"] == UserRole.UI_ADMIN.value
    assert payload["can_access_ceph_admin"] is True
    assert payload["can_create_manual_private_connections"] is True
    assert payload["browser_advanced_features_enabled"] is False
    assert payload["manager_tool_access"] == {
        "bucket_compare": False,
        "bucket_integrity_check": False,
        "bucket_migration": False,
        "bucket_purge": False,
        "feature_rules": False,
    }


def test_admin_can_configure_manager_tool_access_on_update(client: TestClient, db_session):
    target = User(
        email="target-manager-tools@example.com",
        full_name="Target Manager Tools",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_USER.value,
    )
    db_session.add(target)
    db_session.commit()

    admin_user = User(
        id=1007,
        email="admin-tools@example.com",
        full_name="Admin Tools",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_ADMIN.value,
    )
    app.dependency_overrides[dependencies.get_current_ui_admin] = lambda: admin_user

    response = client.patch(
        f"/api/admin/users/{target.id}",
        json={
            "manager_tool_access": {
                "bucket_compare": True,
                "bucket_integrity_check": True,
                "bucket_migration": False,
                "bucket_purge": True,
                "feature_rules": True,
            },
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["manager_tool_access"] == {
        "bucket_compare": True,
        "bucket_integrity_check": True,
        "bucket_migration": False,
        "bucket_purge": True,
        "feature_rules": True,
    }


def test_user_payload_rejects_removed_bucket_quota_permission(client: TestClient, db_session):
    target = User(
        email="target-bucket-quota@example.com",
        full_name="Target Bucket Quota",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_ADMIN.value,
    )
    db_session.add(target)
    db_session.commit()

    admin_user = User(
        id=1011,
        email="admin-bucket-quota@example.com",
        full_name="Admin Bucket Quota",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_ADMIN.value,
    )
    app.dependency_overrides[dependencies.get_current_ui_admin] = lambda: admin_user

    response = client.patch(
        f"/api/admin/users/{target.id}",
        json={
            "manager_tool_access": {
                "bucket_quota": True,
            },
        },
    )

    assert response.status_code == 422, response.text


def test_admin_can_configure_browser_advanced_features_on_update(client: TestClient, db_session):
    target = User(
        email="target-browser-advanced@example.com",
        full_name="Target Browser Advanced",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_USER.value,
    )
    db_session.add(target)
    db_session.commit()

    admin_user = User(
        id=1010,
        email="admin-browser-advanced@example.com",
        full_name="Admin Browser Advanced",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_ADMIN.value,
    )
    app.dependency_overrides[dependencies.get_current_ui_admin] = lambda: admin_user

    response = client.patch(
        f"/api/admin/users/{target.id}",
        json={"browser_advanced_features_enabled": True},
    )

    assert response.status_code == 200, response.text
    assert response.json()["browser_advanced_features_enabled"] is True
    assert response.json()["effective_access"]["browser_advanced_features_enabled"] is True


def test_admin_cannot_promote_or_grant_ceph_admin_on_update(client: TestClient, db_session):
    target = User(
        email="target@example.com",
        full_name="Target",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_USER.value,
    )
    db_session.add(target)
    db_session.commit()

    admin_user = User(
        id=1003,
        email="admin@example.com",
        full_name="Admin",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_ADMIN.value,
    )
    app.dependency_overrides[dependencies.get_current_ui_admin] = lambda: admin_user

    promote_resp = client.patch(
        f"/api/admin/users/{target.id}",
        json={"role": UserRole.UI_SUPERADMIN.value},
    )
    assert promote_resp.status_code == 403, promote_resp.text

    grant_resp = client.patch(
        f"/api/admin/users/{target.id}",
        json={"role": UserRole.UI_ADMIN.value, "can_access_ceph_admin": True},
    )
    assert grant_resp.status_code == 403, grant_resp.text


def test_superadmin_can_promote_and_grant_ceph_admin_on_update(client: TestClient, db_session):
    target = User(
        email="target-super@example.com",
        full_name="Target",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_USER.value,
    )
    db_session.add(target)
    db_session.commit()

    super_admin_user = User(
        id=1004,
        email="superadmin@example.com",
        full_name="Super Admin",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_SUPERADMIN.value,
    )
    app.dependency_overrides[dependencies.get_current_ui_admin] = lambda: super_admin_user

    promote_resp = client.patch(
        f"/api/admin/users/{target.id}",
        json={"role": UserRole.UI_SUPERADMIN.value},
    )
    assert promote_resp.status_code == 200, promote_resp.text
    assert promote_resp.json()["role"] == UserRole.UI_SUPERADMIN.value

    grant_resp = client.patch(
        f"/api/admin/users/{target.id}",
        json={"role": UserRole.UI_ADMIN.value, "can_access_ceph_admin": True},
    )
    assert grant_resp.status_code == 200, grant_resp.text
    payload = grant_resp.json()
    assert payload["role"] == UserRole.UI_ADMIN.value
    assert payload["can_access_ceph_admin"] is True


def test_admin_can_grant_and_revoke_storage_ops_on_update(client: TestClient, db_session):
    target = User(
        email="target-storage-ops@example.com",
        full_name="Target Storage Ops",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_USER.value,
    )
    db_session.add(target)
    db_session.commit()

    admin_user = User(
        id=1006,
        email="admin@example.com",
        full_name="Admin",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_ADMIN.value,
    )
    app.dependency_overrides[dependencies.get_current_ui_admin] = lambda: admin_user

    grant_resp = client.patch(
        f"/api/admin/users/{target.id}",
        json={"can_access_storage_ops": True},
    )
    assert grant_resp.status_code == 200, grant_resp.text
    assert grant_resp.json()["can_access_storage_ops"] is True

    revoke_resp = client.patch(
        f"/api/admin/users/{target.id}",
        json={"can_access_storage_ops": False},
    )
    assert revoke_resp.status_code == 200, revoke_resp.text
    assert revoke_resp.json()["can_access_storage_ops"] is False


def test_admin_create_user_rejects_short_password(client: TestClient):
    response = client.post(
        "/api/admin/users",
        json=_user_create_payload(
            email="short-password@example.com",
            password="short123",
        ),
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Password must be at least 12 characters long"


def test_admin_update_user_rejects_short_password(client: TestClient, db_session):
    target = User(
        email="update-short-password@example.com",
        full_name="Target",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_USER.value,
    )
    db_session.add(target)
    db_session.commit()

    response = client.patch(
        f"/api/admin/users/{target.id}",
        json={"password": "short123"},
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Password must be at least 12 characters long"


def test_admin_cannot_delete_own_user(client: TestClient):
    admin_user = User(
        id=1005,
        email="self-delete-admin@example.com",
        full_name="Admin",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_ADMIN.value,
    )
    app.dependency_overrides[dependencies.get_current_ui_admin] = lambda: admin_user

    response = client.delete(f"/api/admin/users/{admin_user.id}")
    assert response.status_code == 400
    assert response.json()["detail"] == "You cannot delete your own user"


PROFILE_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def test_admin_updates_account_preferences_without_changing_access_or_session_version(client, db_session, seed_user_account):
    user, _ = seed_user_account
    version = user.auth_version
    response = client.patch(f"/api/admin/users/{user.id}", json={
        "ui_language": "de", "quota_alerts_enabled": False, "avatar_preference": "initials",
    })
    assert response.status_code == 200, response.text
    assert response.json()["ui_language"] == "de"
    assert response.json()["quota_alerts_enabled"] is False
    assert response.json()["avatar"]["source"] == "initials"
    db_session.refresh(user)
    assert user.auth_version == version
    assert user.role == UserRole.UI_USER.value
    # An unrelated edit preserves preferences; explicit null restores automatic language.
    client.patch(f"/api/admin/users/{user.id}", json={"full_name": "New name"})
    db_session.refresh(user)
    assert user.ui_language == "de"
    assert user.quota_alerts_enabled is False
    asset = db_session.scalars(
        select(UiAsset).where(
            UiAsset.owner_kind == "user",
            UiAsset.owner_id == user.id,
            UiAsset.asset_kind == "avatar",
        )
    ).first()
    assert asset is not None
    assert asset.source == "initials"
    cleared = client.patch(f"/api/admin/users/{user.id}", json={"ui_language": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["ui_language"] is None
    audit = db_session.scalars(
        select(AuditLog)
        .where(
            AuditLog.action == "update_ui_user",
            AuditLog.entity_id == str(user.id),
        )
        .order_by(AuditLog.id.desc())
    ).first()
    assert audit.audit_metadata == {"ui_language": None}


@pytest.mark.parametrize("payload,status_code", [
    ({"ui_language": "es"}, 422),
    ({"avatar_preference": "provider"}, 422),
    ({"avatar_preference": "uploaded"}, 400),
    ({"quota_alerts_global_watch": True}, 400),
    ({"ui_preferences": {"theme": "dark"}}, 422),
])
def test_admin_rejects_invalid_or_out_of_scope_profile_preferences(client, seed_user_account, payload, status_code):
    user, _ = seed_user_account
    response = client.patch(f"/api/admin/users/{user.id}", json=payload)
    assert response.status_code == status_code, response.text


def test_admin_global_quota_watch_follows_the_target_role(client, db_session, seed_user_account):
    user, _ = seed_user_account
    user.role = UserRole.UI_ADMIN.value
    db_session.commit()
    response = client.patch(f"/api/admin/users/{user.id}", json={"quota_alerts_global_watch": True})
    assert response.status_code == 200, response.text
    assert response.json()["quota_alerts_global_watch"] is True
    response = client.patch(f"/api/admin/users/{user.id}", json={"role": "ui_user"})
    assert response.status_code == 200, response.text
    assert response.json()["quota_alerts_global_watch"] is False


def test_admin_avatar_upload_and_removal_reuse_validation_and_audit_the_target(client, db_session, seed_user_account):
    user, _ = seed_user_account
    version = user.auth_version
    for content, content_type in [(b"<svg/>", "image/svg+xml"), (b"x" * (1024 * 1024 + 1), "image/png")]:
        response = client.put(f"/api/admin/users/{user.id}/avatar", files={"file": ("image", content, content_type)})
        assert response.status_code == 400, response.text
    uploaded = client.put(f"/api/admin/users/{user.id}/avatar", files={"file": ("image.png", PROFILE_PNG, "image/png")})
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["avatar"]["source"] == "uploaded"
    db_session.refresh(user)
    asset = db_session.scalars(
        select(UiAsset).where(
            UiAsset.owner_kind == "user",
            UiAsset.owner_id == user.id,
            UiAsset.asset_kind == "avatar",
        )
    ).first()
    assert asset is not None
    assert asset.content == PROFILE_PNG
    assert user.auth_version == version
    audit = db_session.scalars(
        select(AuditLog).where(
            AuditLog.action == "upload_avatar",
            AuditLog.scope == "admin",
            AuditLog.entity_id == str(user.id),
        )
    ).one()
    assert audit.user_email == "admin@example.com"
    assert audit.audit_metadata == {
        "content_type": "image/png",
        "size_bytes": len(PROFILE_PNG),
    }
    removed = client.delete(f"/api/admin/users/{user.id}/avatar")
    assert removed.status_code == 200, removed.text
    assert removed.json()["avatar"]["source"] != "uploaded"
    db_session.expire_all()
    asset = db_session.scalars(
        select(UiAsset).where(
            UiAsset.owner_kind == "user",
            UiAsset.owner_id == user.id,
            UiAsset.asset_kind == "avatar",
        )
    ).first()
    assert asset is not None
    assert asset.content is None
    assert db_session.scalar(
        select(func.count())
        .select_from(AuditLog)
        .where(
            AuditLog.action == "delete_avatar",
            AuditLog.scope == "admin",
            AuditLog.entity_id == str(user.id),
        )
    ) == 1


@pytest.mark.parametrize("role", [UserRole.UI_ADMIN.value, UserRole.UI_SUPERADMIN.value])
def test_regular_admin_cannot_change_a_privileged_profile_or_avatar(client, db_session, seed_user_account, role):
    user, _ = seed_user_account
    user.role = role
    db_session.commit()
    actor = User(id=1001, email="other-admin@example.com", role=UserRole.UI_ADMIN.value, is_active=True)
    app.dependency_overrides[dependencies.get_current_ui_admin] = lambda: actor
    assert client.patch(f"/api/admin/users/{user.id}", json={"ui_language": "fr"}).status_code == 403
    assert client.put(f"/api/admin/users/{user.id}/avatar", files={"file": ("image.png", PROFILE_PNG, "image/png")}).status_code == 403
    assert client.delete(f"/api/admin/users/{user.id}/avatar").status_code == 403


def test_admin_avatar_requires_interactive_session_and_existing_target(client, seed_user_account):
    user, _ = seed_user_account
    assert client.delete("/api/admin/users/123456/avatar").status_code == 404
    client.cookies.clear()
    assert client.put(f"/api/admin/users/{user.id}/avatar", files={"file": ("image.png", PROFILE_PNG, "image/png")}).status_code == 401
    assert client.delete(f"/api/admin/users/{user.id}/avatar").status_code == 401


def test_admin_user_mutations_share_not_found_contract(client: TestClient):
    user_id = 987654321
    responses = [
        client.patch(
            f"/api/admin/users/{user_id}",
            json={"full_name": "Missing User"},
        ),
        client.put(
            f"/api/admin/users/{user_id}/avatar",
            files={"file": ("image.png", PROFILE_PNG, "image/png")},
        ),
        client.delete(f"/api/admin/users/{user_id}/avatar"),
        client.delete(f"/api/admin/users/{user_id}"),
    ]

    for response in responses:
        assert response.status_code == 404, response.text
        assert response.json()["detail"] == "User not found"

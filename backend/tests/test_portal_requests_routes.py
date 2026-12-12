# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import sqlalchemy as sa
from fastapi.testclient import TestClient

from app.services.app_settings_service import enable_onboarding_features
from app.db import PortalAdminRequest, S3Account, User, UserS3Account
from app.core.domain_enums import PortalAccountRole, UserRole
from app.main import app
from app.routers import dependencies
from app.services.access_context_contracts import AccountAccess, AccountCapabilities

from tests.s3_account_factory import make_s3_account


def _seed_account(db_session, *, name="Research Account") -> S3Account:
    account = make_s3_account(db_session, name=name, rgw_account_id="RGW00000000000000042")
    db_session.add(account)
    db_session.commit()
    db_session.refresh(account)
    return account


def _seed_user(db_session, *, email: str, role: str = UserRole.UI_USER.value) -> User:
    user = User(
        email=email,
        full_name=email.split("@")[0],
        hashed_password="x",
        is_active=True,
        role=role,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _install_portal_access_override(
    account: S3Account,
    user: User,
    *,
    portal_role: str = PortalAccountRole.PORTAL_MANAGER.value,
    can_manage: bool | None = None,
) -> None:
    def override_portal_access():
        effective_can_manage = (
            portal_role == PortalAccountRole.PORTAL_MANAGER.value
            if can_manage is None
            else can_manage
        )
        return AccountAccess(
            account=account,
            actor=user,
            membership=None,
            portal_role=portal_role,
            capabilities=AccountCapabilities(
                can_manage_buckets=effective_can_manage,
                can_manage_portal_users=effective_can_manage,
            ),
        )

    app.dependency_overrides[dependencies.get_portal_account_access] = override_portal_access
    app.dependency_overrides[dependencies.require_portal_enabled] = lambda: None


def _install_admin_override(admin: User) -> None:
    app.dependency_overrides[dependencies.get_current_ui_admin] = lambda: admin
    app.dependency_overrides[dependencies.require_portal_enabled] = lambda: None


def test_admin_portal_request_openapi_omits_single_request_route():
    paths = app.openapi()["paths"]

    assert "/api/admin/portal-requests/{request_id}" not in paths
    assert "/api/admin/portal-requests" in paths
    assert "/api/admin/portal-requests/{request_id}/approve" in paths
    assert "/api/admin/portal-requests/{request_id}/reject" in paths
    assert "/api/admin/portal-requests/{request_id}/messages" in paths


def test_portal_request_routes_create_and_isolate_by_requester(client: TestClient, db_session):
    account = _seed_account(db_session)
    requester = _seed_user(db_session, email="requester@example.org")
    other = _seed_user(db_session, email="other@example.org")
    _install_portal_access_override(account, requester)

    response = client.post(
        "/api/portal/requests",
        json={
            "request_type": "portal_user_access",
            "intent": "add",
            "target_name": "Jane Viewer",
            "target_email": "jane@example.org",
            "portal_role": "portal_user",
        },
    )

    assert response.status_code == 201
    created = response.json()
    assert created["status"] == "pending"
    assert created["payload"]["target_email"] == "jane@example.org"

    list_response = client.get("/api/portal/requests")
    assert list_response.status_code == 200
    assert [item["id"] for item in list_response.json()] == [created["id"]]

    _install_portal_access_override(account, other)
    isolated_list = client.get("/api/portal/requests")
    assert isolated_list.status_code == 200
    assert isolated_list.json() == []


def test_portal_user_access_request_requires_explicit_intent_and_role(client: TestClient, db_session):
    account = _seed_account(db_session)
    requester = _seed_user(db_session, email="requester@example.org")
    _install_portal_access_override(account, requester)
    canonical_payload = {
        "request_type": "portal_user_access",
        "intent": "add",
        "target_name": "Jane Viewer",
        "target_email": "jane@example.org",
        "portal_role": "portal_user",
    }

    for missing_field in ("intent", "portal_role"):
        payload = dict(canonical_payload)
        payload.pop(missing_field)
        response = client.post("/api/portal/requests", json=payload)
        assert response.status_code == 422


def test_portal_quota_request_requires_explicit_unit(client: TestClient, db_session):
    account = _seed_account(db_session)
    requester = _seed_user(db_session, email="requester@example.org")
    _install_portal_access_override(account, requester)

    response = client.post(
        "/api/portal/requests",
        json={
            "request_type": "account_quota_change",
            "direction": "increase",
            "target_quota_bytes": 20 * 1024**3,
        },
    )

    assert response.status_code == 422


def test_portal_request_routes_require_manager_for_creation(client: TestClient, db_session):
    account = _seed_account(db_session)
    requester = _seed_user(db_session, email="requester@example.org")
    _install_portal_access_override(account, requester, portal_role=PortalAccountRole.PORTAL_USER.value)

    response = client.post(
        "/api/portal/requests",
        json={
            "request_type": "portal_user_access",
            "intent": "add",
            "target_name": "Jane Viewer",
            "target_email": "jane@example.org",
            "portal_role": "portal_user",
        },
    )

    assert response.status_code == 403


def test_portal_manager_can_create_role_change_request(client: TestClient, db_session):
    account = _seed_account(db_session)
    requester = _seed_user(db_session, email="manager@example.org")
    target = _seed_user(db_session, email="member@example.org")
    db_session.add(
        UserS3Account(
            user_id=target.id,
            account_id=account.id,
            manager_role=None,
            portal_role=PortalAccountRole.PORTAL_USER.value,
        )
    )
    db_session.commit()
    _install_portal_access_override(account, requester)

    response = client.post(
        "/api/portal/requests",
        json={
            "request_type": "portal_user_access",
            "intent": "role_change",
            "target_user_id": target.id,
            "portal_role": "portal_manager",
        },
    )

    assert response.status_code == 201
    payload = response.json()["payload"]
    assert payload["intent"] == "role_change"
    assert payload["target_user_id"] == target.id
    assert payload["current_portal_role"] == "portal_user"
    assert payload["portal_role"] == "portal_manager"


def test_portal_request_routes_use_effective_manager_role_for_creation(client: TestClient, db_session):
    account = _seed_account(db_session)
    requester = _seed_user(db_session, email="manager@example.org")
    _install_portal_access_override(
        account,
        requester,
        portal_role=PortalAccountRole.PORTAL_MANAGER.value,
        can_manage=False,
    )

    response = client.post(
        "/api/portal/requests",
        json={
            "request_type": "account_quota_change",
            "direction": "increase",
            "target_quota_bytes": 20 * 1024**3,
            "target_quota_unit": "GiB",
        },
    )

    assert response.status_code == 201


def test_portal_setting_change_request_rejects_when_settings_are_delegated(client: TestClient, db_session):
    account = _seed_account(db_session)
    account.portal_settings_delegated = True
    db_session.add(account)
    db_session.commit()
    requester = _seed_user(db_session, email="manager@example.org")
    _install_portal_access_override(account, requester)

    response = client.post(
        "/api/portal/requests",
        json={
            "request_type": "portal_setting_change",
            "setting": "allow_portal_user_access_key_create",
            "mode": "override",
            "value": True,
        },
    )

    assert response.status_code == 400
    assert "already delegated" in response.json()["detail"]


def test_portal_setting_change_request_validates_setting_value(client: TestClient, db_session):
    account = _seed_account(db_session)
    requester = _seed_user(db_session, email="manager@example.org")
    _install_portal_access_override(account, requester)

    response = client.post(
        "/api/portal/requests",
        json={
            "request_type": "portal_setting_change",
            "setting": "bucket_defaults.noncurrent_version_expiration_days",
            "mode": "override",
            "value": False,
        },
    )

    assert response.status_code == 422


def test_admin_request_routes_approve_and_conflict(client: TestClient, db_session):
    enable_onboarding_features(db_session, ("portal_enabled",))
    account = _seed_account(db_session)
    requester = _seed_user(db_session, email="requester@example.org")
    admin = _seed_user(db_session, email="admin@example.org", role=UserRole.UI_ADMIN.value)
    _install_portal_access_override(account, requester)
    create_response = client.post(
        "/api/portal/requests",
        json={
            "request_type": "portal_user_access",
            "intent": "add",
            "target_name": "Jane Viewer",
            "target_email": "jane@example.org",
            "portal_role": "portal_user",
        },
    )
    request_id = create_response.json()["id"]
    _install_admin_override(admin)

    list_response = client.get("/api/admin/portal-requests", params={"status": "pending"})
    assert list_response.status_code == 200
    listed = list_response.json()
    assert listed["total"] == 1
    assert listed["page"] == 1
    assert listed["page_size"] == 25
    assert listed["has_next"] is False
    assert [item["id"] for item in listed["items"]] == [request_id]

    approve_response = client.post(
        f"/api/admin/portal-requests/{request_id}/approve",
        json={"message": "Approved"},
    )

    assert approve_response.status_code == 200
    approved = approve_response.json()
    assert approved["status"] == "approved"
    assert approved["messages"][0]["message"] == "Approved"
    target = db_session.scalars(sa.select(User).where(User.email == "jane@example.org")).one()
    link = db_session.scalars(
        sa.select(UserS3Account).where(
            UserS3Account.user_id == target.id,
            UserS3Account.account_id == account.id,
        )
    ).one()
    assert link.manager_role is None
    assert link.portal_role == PortalAccountRole.PORTAL_USER.value

    conflict = client.post(f"/api/admin/portal-requests/{request_id}/approve", json={})
    assert conflict.status_code == 409


def test_admin_request_route_paginates_results(client: TestClient, db_session):
    account = _seed_account(db_session)
    first_requester = _seed_user(db_session, email="first-requester@example.org")
    second_requester = _seed_user(db_session, email="second-requester@example.org")
    admin = _seed_user(db_session, email="admin-pagination@example.org", role=UserRole.UI_ADMIN.value)

    request_ids = []
    for requester, target_email in (
        (first_requester, "first-target@example.org"),
        (second_requester, "second-target@example.org"),
    ):
        _install_portal_access_override(account, requester)
        response = client.post(
            "/api/portal/requests",
            json={
                "request_type": "portal_user_access",
                "intent": "add",
                "target_name": "Target User",
                "target_email": target_email,
                "portal_role": "portal_user",
            },
        )
        assert response.status_code == 201
        request_ids.append(response.json()["id"])

    _install_admin_override(admin)
    first_page = client.get(
        "/api/admin/portal-requests",
        params={"status": "pending", "page": 1, "page_size": 1},
    )
    second_page = client.get(
        "/api/admin/portal-requests",
        params={"status": "pending", "page": 2, "page_size": 1},
    )

    assert first_page.status_code == 200
    assert first_page.json()["total"] == 2
    assert first_page.json()["has_next"] is True
    assert [item["id"] for item in first_page.json()["items"]] == [request_ids[1]]
    assert second_page.status_code == 200
    assert second_page.json()["total"] == 2
    assert second_page.json()["has_next"] is False
    assert [item["id"] for item in second_page.json()["items"]] == [request_ids[0]]


def test_admin_request_routes_approve_user_removal(client: TestClient, db_session):
    account = _seed_account(db_session)
    requester = _seed_user(db_session, email="requester@example.org")
    target = _seed_user(db_session, email="jane@example.org")
    admin = _seed_user(db_session, email="admin@example.org", role=UserRole.UI_ADMIN.value)
    db_session.add(
        UserS3Account(
            user_id=target.id,
            account_id=account.id,
            manager_role=None,
            portal_role=PortalAccountRole.PORTAL_USER.value,
        )
    )
    db_session.commit()
    _install_portal_access_override(account, requester)
    create_response = client.post(
        "/api/portal/requests",
        json={
            "request_type": "portal_user_removal",
            "target_name": "Jane Viewer",
            "target_email": "jane@example.org",
        },
    )
    request_id = create_response.json()["id"]
    _install_admin_override(admin)

    approve_response = client.post(f"/api/admin/portal-requests/{request_id}/approve", json={})

    assert approve_response.status_code == 200
    approved = approve_response.json()
    assert approved["status"] == "approved"
    assert "result" not in approved
    assert "decided_by_user_id" not in approved
    stored_request = db_session.get(PortalAdminRequest, request_id)
    assert stored_request is not None
    assert stored_request.result["target_email"] == "jane@example.org"
    assert stored_request.decided_by_user_id == admin.id
    assert db_session.scalar(
        sa.select(UserS3Account).where(
            UserS3Account.user_id == target.id,
            UserS3Account.account_id == account.id,
        )
    ) is None


def test_admin_request_routes_reject_and_message(client: TestClient, db_session):
    account = _seed_account(db_session)
    requester = _seed_user(db_session, email="requester@example.org")
    admin = _seed_user(db_session, email="admin@example.org", role=UserRole.UI_ADMIN.value)
    _install_portal_access_override(account, requester)
    create_response = client.post(
        "/api/portal/requests",
        json={
            "request_type": "account_quota_change",
            "direction": "increase",
            "target_quota_bytes": 20 * 1024**3,
            "target_quota_unit": "GiB",
        },
    )
    request_id = create_response.json()["id"]
    _install_admin_override(admin)

    message_response = client.post(
        f"/api/admin/portal-requests/{request_id}/messages",
        json={"message": "Can you add the project code?"},
    )
    reject_response = client.post(
        f"/api/admin/portal-requests/{request_id}/reject",
        json={"message": "Missing project code"},
    )

    assert message_response.status_code == 200
    assert reject_response.status_code == 200
    rejected = reject_response.json()
    assert rejected["status"] == "rejected"
    assert [message["message"] for message in rejected["messages"]] == [
        "Can you add the project code?",
        "Missing project code",
    ]

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations
from app.db import S3Account, StorageEndpoint, User, UserS3Account
from app.core.domain_enums import PortalAccountRole, StorageProvider, UserRole
from app.main import app
from app.routers import dependencies
from app.services.s3_account_metrics_service import S3AccountMetricsService
from tests.storage_endpoint_features import persisted_endpoint_features


def _seed_endpoint(db_session) -> StorageEndpoint:
    endpoint = StorageEndpoint(
        name="portal-sort-endpoint",
        endpoint_url="https://portal-sort.example.test",
        provider=StorageProvider.CEPH.value,
        admin_access_key="AKIA-ADMIN",
        admin_secret_key="SECRET-ADMIN",
        features=persisted_endpoint_features("features:\n"
            "  admin:\n"
            "    enabled: true\n"
            "  iam:\n"
            "    enabled: true\n"),
        is_default=True,
        is_editable=True,
    )
    db_session.add(endpoint)
    db_session.commit()
    db_session.refresh(endpoint)
    return endpoint


def _seed_account(db_session, *, name: str, rgw_account_id: str, endpoint_id: int) -> S3Account:
    row = S3Account(
        name=name,
        rgw_account_id=rgw_account_id,
        rgw_user_uid=f"{rgw_account_id.lower()}-admin",
        rgw_access_key=f"AK-{name}",
        rgw_secret_key="SECRET",
        storage_endpoint_id=endpoint_id,
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def test_portal_accounts_are_sorted_case_insensitive(client, db_session, monkeypatch):
    endpoint = _seed_endpoint(db_session)
    actor = User(email="portal-sort-user@example.test", hashed_password="x", role=UserRole.UI_USER.value, is_active=True)
    db_session.add(actor)
    db_session.commit()
    db_session.refresh(actor)

    accounts = [
        _seed_account(db_session, name="Zulu", rgw_account_id="RGW-PORTAL-01", endpoint_id=endpoint.id),
        _seed_account(db_session, name="alpha", rgw_account_id="RGW-PORTAL-02", endpoint_id=endpoint.id),
        _seed_account(db_session, name="Beta", rgw_account_id="RGW-PORTAL-03", endpoint_id=endpoint.id),
    ]
    roles = [
        PortalAccountRole.PORTAL_USER.value,
        PortalAccountRole.PORTAL_MANAGER.value,
        PortalAccountRole.PORTAL_USER.value,
    ]
    for account, role in zip(accounts, roles, strict=True):
        db_session.add(
            UserS3Account(
                user_id=actor.id,
                account_id=account.id,
                manager_role=None,
                portal_role=role,
            )
        )
    db_session.commit()

    monkeypatch.setattr(
        S3AccountMetricsService,
        "get_quota_bytes",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("Portal account catalog must stay local")),
    )

    previous_user_override = app.dependency_overrides.get(dependencies.get_current_account_user)
    previous_portal_override = app.dependency_overrides.get(dependencies.require_portal_enabled)
    app.dependency_overrides[dependencies.get_current_account_user] = lambda: actor
    app.dependency_overrides[dependencies.require_portal_enabled] = lambda: None
    try:
        response = client.get("/api/portal/accounts")
    finally:
        if previous_user_override is not None:
            app.dependency_overrides[dependencies.get_current_account_user] = previous_user_override
        else:
            app.dependency_overrides.pop(dependencies.get_current_account_user, None)
        if previous_portal_override is not None:
            app.dependency_overrides[dependencies.require_portal_enabled] = previous_portal_override
        else:
            app.dependency_overrides.pop(dependencies.require_portal_enabled, None)

    assert response.status_code == 200, response.text
    payload = response.json()
    assert all(isinstance(item["id"], int) for item in payload)
    assert [item["name"] for item in payload] == ["alpha", "Beta", "Zulu"]
    assert [item["portal_role"] for item in payload] == [
        PortalAccountRole.PORTAL_MANAGER.value,
        PortalAccountRole.PORTAL_USER.value,
        PortalAccountRole.PORTAL_USER.value,
    ]
    assert set(payload[0]) == {
        "id",
        "name",
        "rgw_account_id",
        "portal_role",
        "storage_endpoint_name",
        "storage_endpoint_url",
        "storage_endpoint_is_default",
        "storage_endpoint_capabilities",
    }

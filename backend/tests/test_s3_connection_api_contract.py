# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations


import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from app.core.domain_errors import S3ConnectionConflictError
from app.db import (
    AuditLog,
    ManagedPrivateAccess,
    S3Account,
    S3Connection,
    StorageEndpoint,
    User,
    UserS3Account,
    UserS3Connection,
)
from app.core.domain_enums import ManagerAccountRole, PortalAccountRole, StorageProvider, UserRole
from app.main import app
from app.routers import dependencies
from app.services.s3_connections_service import (
    ACTIVE_MANAGED_SOURCE_UPDATE_ERROR,
    S3ConnectionsService,
)
from app.services.tags_service import TagsService
from tests.auth_test_utils import authenticate_ui_client, trusted_origin_headers
from tests.s3_connection_factory import custom_endpoint_fields
from tests.storage_endpoint_features import persisted_endpoint_features


@pytest.fixture
def contract_client(db_session):
    user = User(
        email="contract-superadmin@example.com",
        full_name="Contract Superadmin",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_SUPERADMIN.value,
        can_create_manual_private_connections=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    def override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[dependencies.get_db] = override_get_db
    app.dependency_overrides[dependencies.get_current_account_user] = lambda: user
    app.dependency_overrides[dependencies.get_current_ui_admin] = lambda: user
    app.dependency_overrides[dependencies.get_current_account_admin] = lambda: user
    with TestClient(app) as test_client:
        credentials = authenticate_ui_client(test_client, db_session, user, mfa_verified=True)
        test_client.headers.update(
            trusted_origin_headers(csrf_token=credentials.csrf_token)
        )
        yield test_client, db_session, user
    app.dependency_overrides = {}


def test_private_connections_api_does_not_expose_iam_capable(monkeypatch, contract_client):
    client, _, _ = contract_client
    monkeypatch.setattr(
        "app.services.s3_connection_capabilities_service.probe_connection_can_manage_iam",
        lambda connection: True,
    )
    monkeypatch.setattr(
        "app.services.s3_connection_endpoint_planner.validate_user_supplied_s3_endpoint",
        lambda value, field_name="Endpoint URL": value.rstrip("/"),
    )

    response = client.post(
        "/api/connections",
        json={
            "name": "contract-private-connection",
            "endpoint_url": "https://contract-private.example.test",
            "access_key_id": "AKIAPRIVATECONTRACT",
            "secret_access_key": "SECRETPRIVATECONTRACT",
            "access_manager": False,
            "access_browser": True,
        },
    )

    assert response.status_code == 201
    payload = response.json()
    assert "iam_capable" not in payload
    assert payload["is_active"] is True
    assert payload["capabilities"]["can_manage_iam"] is True


def test_private_connection_create_rejects_unknown_managed_endpoint(
    contract_client,
):
    client, _, _ = contract_client

    response = client.post(
        "/api/connections",
        json={
            "name": "contract-private-missing-endpoint",
            "storage_endpoint_id": 999_999,
            "access_key_id": "AKIAPRIVATEMISSINGENDPOINT",
            "secret_access_key": "SECRETPRIVATEMISSINGENDPOINT",
            "access_manager": False,
            "access_browser": True,
        },
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Storage endpoint not found"


def test_connection_create_duplicate_names_return_conflict(monkeypatch, contract_client):
    client, _, _ = contract_client
    monkeypatch.setattr(
        "app.services.s3_connection_capabilities_service.probe_connection_can_manage_iam",
        lambda connection: False,
    )
    monkeypatch.setattr(
        "app.services.s3_connection_endpoint_planner.validate_user_supplied_s3_endpoint",
        lambda value, field_name="Endpoint URL": value.rstrip("/"),
    )

    private_payload = {
        "name": "duplicate-private-api",
        "endpoint_url": "https://duplicate-private.example.test",
        "access_key_id": "TESTDUPLICATEPRIVATE",
        "secret_access_key": "SECRETDUPLICATEPRIVATE",
        "access_manager": False,
        "access_browser": True,
    }
    assert client.post("/api/connections", json=private_payload).status_code == 201
    private_duplicate = client.post("/api/connections", json=private_payload)
    assert private_duplicate.status_code == 409
    assert private_duplicate.json()["detail"] == "An S3 connection with this name already exists"

    shared_payload = {
        "name": "duplicate-shared-api",
        "endpoint_url": "https://duplicate-shared.example.test",
        "access_key_id": "TESTDUPLICATESHARED",
        "secret_access_key": "SECRETDUPLICATESHARED",
    }
    assert client.post("/api/admin/s3-connections", json=shared_payload).status_code == 201
    shared_duplicate = client.post("/api/admin/s3-connections", json=shared_payload)
    assert shared_duplicate.status_code == 409
    assert shared_duplicate.json()["detail"] == "An S3 connection with this name already exists"


@pytest.mark.parametrize(
    ("path", "service_method", "payload"),
    [
        (
            "/api/connections",
            "create",
            {
                "name": "unexpected-private-api",
                "endpoint_url": "https://unexpected-private.example.test",
                "access_key_id": "TESTUNEXPECTEDPRIVATE",
                "secret_access_key": "SECRETUNEXPECTEDPRIVATE",
                "access_manager": False,
                "access_browser": True,
            },
        ),
        (
            "/api/admin/s3-connections",
            "create_admin_shared",
            {
                "name": "unexpected-shared-api",
                "endpoint_url": "https://unexpected-shared.example.test",
                "access_key_id": "TESTUNEXPECTEDSHARED",
                "secret_access_key": "SECRETUNEXPECTEDSHARED",
            },
        ),
    ],
)
def test_connection_create_does_not_rewrite_unexpected_errors(
    monkeypatch,
    contract_client,
    path,
    service_method,
    payload,
):
    client, _, _ = contract_client

    def fail_unexpectedly(*args, **kwargs):
        raise RuntimeError("synthetic unexpected create failure")

    monkeypatch.setattr(S3ConnectionsService, service_method, fail_unexpectedly)
    with pytest.raises(RuntimeError, match="synthetic unexpected create failure"):
        client.post(path, json=payload)


def test_connection_update_duplicate_names_return_conflict(contract_client):
    client, db_session, user = contract_client
    endpoint = StorageEndpoint(
        name="contract-duplicate-update-endpoint",
        endpoint_url="https://contract-duplicate-update.example.test",
        provider=StorageProvider.CEPH.value,
        features=persisted_endpoint_features(),
        is_default=False,
        is_editable=True,
    )
    db_session.add(endpoint)
    db_session.flush()
    private_existing = S3Connection(
        created_by_user_id=user.id,
        name="contract-private-update-existing",
        storage_endpoint_id=endpoint.id,
        is_shared=False,
        access_manager=False,
        access_browser=True,
        access_key_id="AKIAPRIVATEUPDATEEXISTING",
        secret_access_key="SECRETPRIVATEUPDATEEXISTING",
    )
    private_renamed = S3Connection(
        created_by_user_id=user.id,
        name="contract-private-update-renamed",
        storage_endpoint_id=endpoint.id,
        is_shared=False,
        access_manager=False,
        access_browser=True,
        access_key_id="AKIAPRIVATEUPDATERENAMED",
        secret_access_key="SECRETPRIVATEUPDATERENAMED",
    )
    shared_existing = S3Connection(
        created_by_user_id=user.id,
        name="contract-shared-update-existing",
        storage_endpoint_id=endpoint.id,
        is_shared=True,
        access_manager=True,
        access_browser=False,
        access_key_id="AKIASHAREDUPDATEEXISTING",
        secret_access_key="SECRETSHAREDUPDATEEXISTING",
    )
    shared_renamed = S3Connection(
        created_by_user_id=user.id,
        name="contract-shared-update-renamed",
        storage_endpoint_id=endpoint.id,
        is_shared=True,
        access_manager=True,
        access_browser=False,
        access_key_id="AKIASHAREDUPDATERENAMED",
        secret_access_key="SECRETSHAREDUPDATERENAMED",
    )
    db_session.add_all(
        [private_existing, private_renamed, shared_existing, shared_renamed]
    )
    db_session.commit()

    private_conflict = client.patch(
        f"/api/connections/{private_renamed.id}",
        json={"name": private_existing.name},
    )
    shared_conflict = client.patch(
        f"/api/admin/s3-connections/{shared_renamed.id}",
        json={"name": shared_existing.name},
    )

    assert private_conflict.status_code == 409
    assert private_conflict.json()["detail"] == "An S3 connection with this name already exists"
    assert shared_conflict.status_code == 409
    assert shared_conflict.json()["detail"] == "An S3 connection with this name already exists"


def test_admin_connections_api_does_not_expose_iam_capable(monkeypatch, contract_client):
    client, _, _ = contract_client
    monkeypatch.setattr(
        "app.services.s3_connection_capabilities_service.probe_connection_can_manage_iam",
        lambda connection: True,
    )

    response = client.post(
        "/api/admin/s3-connections",
        json={
            "name": "contract-admin-connection",
            "endpoint_url": "https://contract-admin.example.test",
            "access_key_id": "AKIAADMINCONTRACT",
            "secret_access_key": "SECRETADMINCONTRACT",
        },
    )

    assert response.status_code == 201
    payload = response.json()
    assert "iam_capable" not in payload
    assert payload["is_active"] is True
    assert payload["capabilities"]["can_manage_iam"] is True
    assert payload["execution_status"] == "ready"
    assert "is_shared" not in payload
    assert "access_manager" not in payload
    assert "access_browser" not in payload


@pytest.mark.parametrize("path", ["/api/connections", "/api/admin/s3-connections"])
def test_connections_api_rejects_legacy_rgw_user_uid_syntax(
    contract_client,
    path,
):
    client, _, _ = contract_client
    payload = {
        "name": "invalid-rgw-user-uid",
        "endpoint_url": "https://invalid-rgw-user-uid.example.test",
        "access_key_id": "AKIAINVALIDOWNERTYPE",
        "secret_access_key": "SECRETINVALIDOWNERTYPE",
        "rgw_user_uid": "iam:rgw-user",
    }
    if path == "/api/connections":
        payload.update(access_manager=False, access_browser=True)

    response = client.post(
        path,
        json=payload,
    )

    assert response.status_code == 400


def test_admin_connections_api_supports_is_active_update(monkeypatch, contract_client):
    client, _, _ = contract_client
    monkeypatch.setattr(
        "app.services.s3_connection_capabilities_service.probe_connection_can_manage_iam",
        lambda connection: True,
    )

    create_response = client.post(
        "/api/admin/s3-connections",
        json={
            "name": "contract-admin-connection-active-update",
            "endpoint_url": "https://contract-admin-active.example.test",
            "access_key_id": "AKIAADMINACTIVECONTRACT",
            "secret_access_key": "SECRETADMINACTIVECONTRACT",
        },
    )
    assert create_response.status_code == 201
    connection_id = create_response.json()["id"]

    update_response = client.patch(
        f"/api/admin/s3-connections/{connection_id}",
        json={"is_active": False},
    )
    assert update_response.status_code == 200
    assert update_response.json()["is_active"] is False


def test_admin_connections_api_updates_metadata_and_credentials_atomically(
    monkeypatch,
    contract_client,
):
    client, db_session, _ = contract_client
    monkeypatch.setattr(
        "app.services.s3_connection_capabilities_service.probe_connection_can_manage_iam",
        lambda connection: True,
    )

    create_response = client.post(
        "/api/admin/s3-connections",
        json={
            "name": "contract-admin-atomic-update",
            "endpoint_url": "https://contract-admin-atomic.example.test",
            "access_key_id": "AKIAADMINATOMICOLD",
            "secret_access_key": "SECRETADMINATOMICOLD",
        },
    )
    assert create_response.status_code == 201
    connection_id = create_response.json()["id"]

    update_response = client.patch(
        f"/api/admin/s3-connections/{connection_id}",
        json={
            "name": "contract-admin-atomic-updated",
            "credentials": {
                "access_key_id": "AKIAADMINATOMICNEW",
                "secret_access_key": "SECRETADMINATOMICNEW",
            },
        },
    )

    assert update_response.status_code == 200
    assert update_response.json()["name"] == "contract-admin-atomic-updated"
    assert "credentials" not in update_response.json()
    db_session.expire_all()
    stored = db_session.scalars(
        sa.select(S3Connection).where(S3Connection.id == connection_id)
    ).one()
    assert stored.access_key_id == "AKIAADMINATOMICNEW"
    assert stored.secret_access_key == "SECRETADMINATOMICNEW"
    audit_log = db_session.scalars(
        sa.select(AuditLog)
        .where(
            AuditLog.action == "connection.update",
            AuditLog.entity_id == str(connection_id),
        )
        .order_by(AuditLog.id.desc())
    ).one()
    audit_metadata = audit_log.audit_metadata or {}
    assert audit_metadata["credentials_updated"] is True
    assert audit_metadata["access_key_id"] == "AKIA***CNEW"
    assert "SECRETADMINATOMICNEW" not in str(audit_log.audit_metadata or {})

    incomplete_credentials = client.patch(
        f"/api/admin/s3-connections/{connection_id}",
        json={"credentials": {"access_key_id": "AKIAADMININCOMPLETE"}},
    )
    assert incomplete_credentials.status_code == 422

    removed_credentials_route = client.put(
        f"/api/admin/s3-connections/{connection_id}/credentials",
        json={
            "access_key_id": "AKIAADMINREMOVED",
            "secret_access_key": "SECRETADMINREMOVED",
        },
    )
    assert removed_credentials_route.status_code == 404


def test_admin_connections_api_requires_explicit_managed_endpoint_detachment(
    monkeypatch,
    contract_client,
):
    client, db_session, _ = contract_client
    monkeypatch.setattr(
        "app.services.s3_connection_capabilities_service.probe_connection_can_manage_iam",
        lambda _connection: True,
    )
    endpoint = StorageEndpoint(
        name="Contract managed endpoint",
        endpoint_url="https://contract-managed.example.test",
        provider=StorageProvider.CEPH.value,
        features=persisted_endpoint_features(),
        is_default=True,
        is_editable=True,
    )
    db_session.add(endpoint)
    db_session.commit()
    db_session.refresh(endpoint)

    create_response = client.post(
        "/api/admin/s3-connections",
        json={
            "name": "contract-managed-connection",
            "storage_endpoint_id": endpoint.id,
            "access_key_id": "AKIAADMINMANAGEDCONTRACT",
            "secret_access_key": "SECRETADMINMANAGEDCONTRACT",
        },
    )
    assert create_response.status_code == 201
    connection_id = create_response.json()["id"]

    ignored_custom_update = client.patch(
        f"/api/admin/s3-connections/{connection_id}",
        json={"endpoint_url": "https://must-not-be-ignored.example.test"},
    )
    assert ignored_custom_update.status_code == 400
    assert ignored_custom_update.json()["detail"] == (
        "Custom endpoint fields cannot be combined with a managed storage endpoint"
    )

    detach_response = client.patch(
        f"/api/admin/s3-connections/{connection_id}",
        json={
            "storage_endpoint_id": None,
            "endpoint_url": "https://contract-detached.example.test/",
            "region": "detached-region",
        },
    )
    assert detach_response.status_code == 200
    assert detach_response.json()["storage_endpoint_id"] is None
    assert (
        detach_response.json()["endpoint_url"]
        == "https://contract-detached.example.test"
    )
    assert detach_response.json()["region"] == "detached-region"


def test_admin_connections_api_rejects_ambiguous_endpoint_payload(contract_client):
    client, _, _ = contract_client

    response = client.post(
        "/api/admin/s3-connections",
        json={
            "name": "contract-ambiguous-endpoint",
            "storage_endpoint_id": 1,
            "endpoint_url": "https://ambiguous.example.test",
            "access_key_id": "AKIAADMINAMBIGUOUSCONTRACT",
            "secret_access_key": "SECRETADMINAMBIGUOUSCONTRACT",
        },
    )

    assert response.status_code == 422
    assert "custom endpoint fields cannot be combined with storage_endpoint_id" in str(
        response.json()["detail"]
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("visibility", "shared"),
        ("is_shared", True),
        ("access_manager", True),
        ("access_browser", True),
    ],
)
def test_admin_connections_api_rejects_visibility_and_access_fields(contract_client, field, value):
    client, _, _ = contract_client

    create_with_visibility = client.post(
        "/api/admin/s3-connections",
        json={
            "name": "contract-admin-connection-invalid-create",
            "endpoint_url": "https://contract-admin-invalid-create.example.test",
            "access_key_id": "AKIAADMININVALIDCREATE",
            "secret_access_key": "SECRETADMININVALIDCREATE",
            field: value,
        },
    )
    assert create_with_visibility.status_code == 422

    create_response = client.post(
        "/api/admin/s3-connections",
        json={
            "name": "contract-admin-connection-valid",
            "endpoint_url": "https://contract-admin-valid.example.test",
            "access_key_id": "AKIAADMINVALID",
            "secret_access_key": "SECRETADMINVALID",
        },
    )
    assert create_response.status_code == 201
    connection_id = create_response.json()["id"]

    update_with_visibility = client.patch(
        f"/api/admin/s3-connections/{connection_id}",
        json={field: value},
    )
    assert update_with_visibility.status_code == 422


def test_admin_connections_api_returns_404_for_non_shared_targets(contract_client):
    client, db_session, user = contract_client
    private_conn = S3Connection(
        created_by_user_id=user.id,
        name="contract-admin-private-hidden",
        **custom_endpoint_fields("https://private-hidden.example.test"),
        is_shared=False,
        access_manager=True,
        access_browser=True,
        access_key_id="AKIAADMINPRIVATEHIDDEN",
        secret_access_key="SECRETADMINPRIVATEHIDDEN",
    )
    another_private_conn = S3Connection(
        created_by_user_id=user.id,
        name="contract-admin-another-private-hidden",
        **custom_endpoint_fields("https://another-private-hidden.example.test"),
        is_shared=False,
        access_manager=True,
        access_browser=True,
        access_key_id="AKIAADMINANOTHERPRIVATEHIDDEN",
        secret_access_key="SECRETADMINANOTHERPRIVATEHIDDEN",
    )
    db_session.add(private_conn)
    db_session.add(another_private_conn)
    db_session.commit()
    db_session.refresh(private_conn)
    db_session.refresh(another_private_conn)

    private_update = client.patch(
        f"/api/admin/s3-connections/{private_conn.id}",
        json={"is_active": False},
    )
    public_delete = client.delete(f"/api/admin/s3-connections/{another_private_conn.id}")
    removed_users_route = client.get(
        f"/api/admin/s3-connections/{private_conn.id}/users"
    )

    assert private_update.status_code == 404
    assert public_delete.status_code == 404
    assert removed_users_route.status_code == 404


def test_admin_connection_update_replaces_user_links_atomically(contract_client):
    client, db_session, user = contract_client
    targets = [
        User(
            email=f"contract-linked-user-{index}@example.com",
            full_name=f"Contract Linked User {index}",
            hashed_password="x",
            is_active=True,
            role=UserRole.UI_USER.value,
        )
        for index in (1, 2)
    ]
    shared_connection = S3Connection(
        created_by_user_id=user.id,
        name="contract-shared-user-links",
        is_shared=True,
        access_manager=True,
        access_browser=False,
        access_key_id="AKIASHAREDUSERLINKS",
        secret_access_key="SECRETSHAREDUSERLINKS",
        **custom_endpoint_fields("https://user-links.example.test"),
    )
    db_session.add_all([*targets, shared_connection])
    db_session.commit()
    for target in targets:
        db_session.refresh(target)
    db_session.refresh(shared_connection)
    connection_path = f"/api/admin/s3-connections/{shared_connection.id}"
    users_path = f"{connection_path}/users"

    first_update = client.patch(
        connection_path,
        json={
            "name": "contract-shared-user-links-updated",
            "user_ids": [targets[1].id, targets[0].id, targets[1].id],
        },
    )
    assert first_update.status_code == 200
    assert first_update.json()["name"] == "contract-shared-user-links-updated"
    assert [detail["id"] for detail in first_update.json()["user_details"]] == [
        target.id for target in targets
    ]
    assert first_update.json()["user_count"] == 2

    replacement = client.patch(
        connection_path,
        json={"user_ids": [targets[1].id]},
    )
    assert replacement.status_code == 200
    assert [detail["id"] for detail in replacement.json()["user_details"]] == [
        targets[1].id
    ]

    rejected = client.patch(
        connection_path,
        json={
            "name": "must-not-be-committed",
            "user_ids": [targets[0].id, 999_999],
        },
    )
    assert rejected.status_code == 400
    assert rejected.json()["detail"] == "UI users not found: 999999"

    db_session.expire_all()
    persisted_connection = db_session.get(S3Connection, shared_connection.id)
    persisted_user_ids = {
        link.user_id
        for link in db_session.scalars(
            sa.select(UserS3Connection).where(
                UserS3Connection.s3_connection_id == shared_connection.id
            )
        ).all()
    }
    assert persisted_connection is not None
    assert persisted_connection.name == "contract-shared-user-links-updated"
    assert persisted_user_ids == {targets[1].id}

    assert client.get(users_path).status_code == 404
    assert client.post(users_path, json={"user_id": targets[0].id}).status_code == 404
    assert client.delete(f"{users_path}/{targets[1].id}").status_code == 404


def test_admin_connection_update_applies_remediation_action(contract_client):
    client, db_session, user = contract_client
    connection = S3Connection(
        created_by_user_id=user.id,
        name="contract-shared-remediation",
        is_shared=True,
        is_active=False,
        access_manager=False,
        access_browser=False,
        remediation_required=True,
        remediation_reason="Manager access requires explicit activation",
        access_key_id="AKIASHAREDREMEDIATION",
        secret_access_key="SECRETSHAREDREMEDIATION",
        **custom_endpoint_fields("https://remediation.example.test"),
    )
    db_session.add(connection)
    db_session.commit()
    db_session.refresh(connection)
    connection_path = f"/api/admin/s3-connections/{connection.id}"

    response = client.patch(
        connection_path,
        json={"remediation_action": "activate_manager"},
    )

    assert response.status_code == 200
    assert response.json()["execution_status"] == "ready"
    assert response.json()["is_active"] is True
    db_session.expire_all()
    persisted = db_session.get(S3Connection, connection.id)
    assert persisted is not None
    assert persisted.access_manager is True
    assert persisted.remediation_required is False
    assert persisted.remediation_reason is None
    audit_log = db_session.scalars(
        sa.select(AuditLog).where(
            AuditLog.action == "connection.remediate",
            AuditLog.entity_id == str(connection.id),
        )
    ).one()
    assert (audit_log.audit_metadata or {}) == {
        "remediation_action": "activate_manager"
    }
    assert client.post(
        f"{connection_path}/remediation",
        json={"action": "activate_manager"},
    ).status_code == 404


def test_admin_cannot_mutate_or_delete_a_connection_used_as_managed_access_source(contract_client):
    client, db_session, user = contract_client
    source = S3Connection(
        created_by_user_id=user.id,
        name="managed-access-source",
        is_shared=True,
        is_active=True,
        access_manager=True,
        access_browser=False,
        access_key_id="SOURCE-AK",
        secret_access_key="SOURCE-SK",
        **custom_endpoint_fields("https://source.example.test"),
    )
    db_session.add(source)
    db_session.flush()
    db_session.add(
        ManagedPrivateAccess(
            owner_user_id=user.id,
            source_context_type="connection",
            source_context_id=source.id,
            remote_principal_type="iam_user",
            remote_principal_identifier="bkr-private-source",
            iam_username="bkr-private-source",
            state="active",
        )
    )
    db_session.commit()

    endpoint_update = client.patch(
        f"/api/admin/s3-connections/{source.id}",
        json={"endpoint_url": "https://replacement.example.test"},
    )
    status_update = client.patch(
        f"/api/admin/s3-connections/{source.id}",
        json={"is_active": False},
    )
    credential_update = client.patch(
        f"/api/admin/s3-connections/{source.id}",
        json={
            "credentials": {
                "access_key_id": "OTHER-AK",
                "secret_access_key": "OTHER-SK",
            }
        },
    )
    deletion = client.delete(f"/api/admin/s3-connections/{source.id}")

    assert endpoint_update.status_code == 409
    assert status_update.status_code == 409
    assert credential_update.status_code == 409
    assert deletion.status_code == 409


def test_admin_connection_update_classifies_conflicts_by_type(
    contract_client,
    monkeypatch,
):
    client, db_session, user = contract_client
    connection = S3Connection(
        created_by_user_id=user.id,
        name="typed-conflict-source",
        is_shared=True,
        is_active=True,
        access_manager=True,
        access_browser=False,
        access_key_id="TYPED-CONFLICT-AK",
        secret_access_key="TYPED-CONFLICT-SK",
        **custom_endpoint_fields("https://typed-conflict.example.test"),
    )
    db_session.add(connection)
    db_session.commit()
    db_session.refresh(connection)

    def raise_plain_value_error(*args, **kwargs):
        raise ValueError(ACTIVE_MANAGED_SOURCE_UPDATE_ERROR)

    monkeypatch.setattr(
        S3ConnectionsService,
        "update_admin_shared",
        raise_plain_value_error,
    )
    plain_error = client.patch(
        f"/api/admin/s3-connections/{connection.id}",
        json={"name": "plain-error"},
    )

    def raise_typed_conflict(*args, **kwargs):
        raise S3ConnectionConflictError("Synthetic typed conflict")

    monkeypatch.setattr(
        S3ConnectionsService,
        "update_admin_shared",
        raise_typed_conflict,
    )
    typed_error = client.patch(
        f"/api/admin/s3-connections/{connection.id}",
        json={"name": "typed-error"},
    )

    assert plain_error.status_code == 400
    assert typed_error.status_code == 409
    assert typed_error.json()["detail"] == "Synthetic typed conflict"


def test_execution_contexts_api_exposes_can_manage_iam_key(contract_client):
    client, db_session, user = contract_client
    endpoint = StorageEndpoint(
        name="contract-endpoint",
        endpoint_url="https://contract-endpoint.example.test",
        provider=StorageProvider.CEPH.value,
        features=persisted_endpoint_features(),
        is_default=True,
        is_editable=True,
    )
    db_session.add(endpoint)
    db_session.flush()
    account = S3Account(
        name="contract-account",
        rgw_account_id="RGWCONTRACT0001",
        rgw_user_uid="rgwcontract0001-admin",
        rgw_access_key="AK-CONTRACT-ACCOUNT",
        rgw_secret_key="SK-CONTRACT-ACCOUNT",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(account)
    db_session.flush()
    db_session.add(
        UserS3Account(
            user_id=user.id,
            account_id=account.id,
            manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
            portal_role=None,
        )
    )
    connection = S3Connection(
        created_by_user_id=user.id,
        name="contract-execution-context-connection",
        storage_endpoint_id=endpoint.id,
        access_manager=False,
        access_browser=True,
        access_key_id="AK-CONN-CTX",
        secret_access_key="SK-CONN-CTX",
        capabilities={"can_manage_iam": False},
    )
    db_session.add(connection)
    db_session.flush()
    tags = TagsService(db_session)
    tags.replace_storage_endpoint_tags(endpoint, ["endpoint-prod", "ceph-a"])
    tags.replace_account_tags(account, ["account-finance"])
    tags.replace_connection_tags(connection, ["connection-shared"])
    db_session.commit()

    response = client.get("/api/me/execution-contexts?workspace=browser")

    assert response.status_code == 200
    payload = response.json()
    assert payload
    removed_limit_fields = {
        "quota_max_size_gb",
        "quota_max_size_bytes",
        "quota_max_objects",
        "max_buckets",
        "max_users",
        "max_roles",
        "max_groups",
    }
    for item in payload:
        assert removed_limit_fields.isdisjoint(item)
        capabilities = item.get("capabilities", {})
        assert "can_manage_iam" in capabilities
        assert "iam_capable" not in capabilities
        if item["kind"] == "account":
            assert [tag["label"] for tag in item["tags"]] == ["account-finance"]
            assert [tag["color_key"] for tag in item["tags"]] == ["neutral"]
            assert [tag["scope"] for tag in item["tags"]] == ["standard"]
            assert [tag["label"] for tag in item["endpoint_tags"]] == ["endpoint-prod", "ceph-a"]
            assert [tag["color_key"] for tag in item["endpoint_tags"]] == ["neutral", "neutral"]
            assert [tag["scope"] for tag in item["endpoint_tags"]] == ["standard", "standard"]
        if item["kind"] == "connection":
            assert [tag["label"] for tag in item["tags"]] == ["connection-shared"]
            assert [tag["color_key"] for tag in item["tags"]] == ["neutral"]
            assert [tag["label"] for tag in item["endpoint_tags"]] == ["endpoint-prod", "ceph-a"]
            assert [tag["color_key"] for tag in item["endpoint_tags"]] == ["neutral", "neutral"]

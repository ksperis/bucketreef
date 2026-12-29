# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.domain_enums import UserRole
from app.db import (
    Organization,
    S3Account,
    S3User,
    StorageAllocation,
    StorageEndpoint,
    UiGroup,
    User,
)
from tests.auth_test_utils import authenticate_ui_client, trusted_origin_headers
from tests.storage_endpoint_features import persisted_endpoint_features


@pytest.fixture(autouse=True)
def _authenticated_superadmin_session(client: TestClient, db_session):
    session_user = User(
        id=999,
        email="admin@example.com",
        full_name="Admin",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_SUPERADMIN.value,
    )
    db_session.add(session_user)
    db_session.commit()
    credentials = authenticate_ui_client(client, db_session, session_user, mfa_verified=True)
    client.headers.update(trusted_origin_headers(csrf_token=credentials.csrf_token))


@pytest.fixture
def organization_projection(db_session):
    endpoint = StorageEndpoint(
        name="RGW",
        endpoint_url="https://rgw.example.test",
        zone_id="org-zone",
        features=persisted_endpoint_features('{"features":{"admin":{"enabled":true}}}'),
    )
    research = Organization(name="Research")
    db_session.add_all([endpoint, research])
    db_session.flush()
    allocation = StorageAllocation(
        organization_id=research.id,
        storage_endpoint_id=endpoint.id,
        capacity_bytes=200,
        scope_kind="zone",
        scope_key="org-zone",
    )
    db_session.add(allocation)
    db_session.flush()
    account = S3Account(
        name="Research account",
        rgw_account_id="RGW00000000000000001",
        rgw_user_uid="root-research",
        storage_endpoint_id=endpoint.id,
        storage_allocation_id=allocation.id,
        allocated_quota_bytes=100,
    )
    s3_user = S3User(
        name="Research user",
        rgw_user_uid="native-research",
        storage_endpoint_id=endpoint.id,
        storage_allocation_id=allocation.id,
        allocated_quota_bytes=70,
        rgw_access_key="test-key",
        rgw_secret_key="test-secret",
    )
    member = User(email="member@example.test", role="ui_user", organization_id=research.id)
    global_user = User(email="global@example.test", role="ui_user")
    scoped_group = UiGroup(name="Research delegates", organization_id=research.id)
    global_group = UiGroup(name="Platform operators")
    db_session.add_all([account, s3_user, member, global_user, scoped_group, global_group])
    db_session.commit()
    return research, account, s3_user, scoped_group


def test_admin_listings_project_organization_membership(client: TestClient, organization_projection):
    research, _account, _s3_user, _scoped_group = organization_projection

    users = client.get("/api/admin/users", params={"page_size": 100})
    assert users.status_code == 200, users.text
    users_by_email = {row["email"]: row for row in users.json()["items"]}
    assert users_by_email["member@example.test"]["organization_id"] == research.id
    assert users_by_email["member@example.test"]["organization_name"] == "Research"
    assert users_by_email["global@example.test"]["organization_id"] is None
    assert users_by_email["global@example.test"]["organization_name"] is None

    groups = client.get("/api/admin/groups", params={"page_size": 100})
    assert groups.status_code == 200, groups.text
    groups_by_name = {row["name"]: row for row in groups.json()["items"]}
    assert groups_by_name["Research delegates"]["organization_id"] == research.id
    assert groups_by_name["Research delegates"]["organization_name"] == "Research"
    assert groups_by_name["Platform operators"]["organization_id"] is None
    assert groups_by_name["Platform operators"]["organization_name"] is None

    accounts = client.get("/api/admin/accounts", params={"page_size": 100})
    assert accounts.status_code == 200, accounts.text
    accounts_by_name = {row["name"]: row for row in accounts.json()["items"]}
    assert accounts_by_name["Research account"]["organization_id"] == research.id
    assert accounts_by_name["Research account"]["organization_name"] == "Research"

    s3_users = client.get("/api/admin/s3-users", params={"page_size": 100})
    assert s3_users.status_code == 200, s3_users.text
    s3_users_by_name = {row["name"]: row for row in s3_users.json()["items"]}
    assert s3_users_by_name["Research user"]["organization_id"] == research.id
    assert s3_users_by_name["Research user"]["organization_name"] == "Research"


def test_admin_listings_keep_unallocated_resources_global(client: TestClient, db_session, organization_projection):
    _research, _account, _s3_user, _scoped_group = organization_projection
    endpoint = db_session.scalar(
        select(StorageEndpoint).filter_by(zone_id="org-zone")
    )
    global_account = S3Account(
        name="Platform account",
        rgw_account_id="RGW00000000000000002",
        rgw_user_uid="root-platform",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(global_account)
    db_session.commit()

    accounts = client.get("/api/admin/accounts", params={"page_size": 100})
    assert accounts.status_code == 200, accounts.text
    accounts_by_name = {row["name"]: row for row in accounts.json()["items"]}
    assert accounts_by_name["Platform account"]["organization_id"] is None
    assert accounts_by_name["Platform account"]["organization_name"] is None
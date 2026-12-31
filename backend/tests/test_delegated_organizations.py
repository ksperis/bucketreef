# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.domain_errors import ResourceConflictError
from app.db import (
    AuditLog, AuthSession, CostModel, CostStorageDaily, CostUsageDaily, Organization, QuotaUsageHourly,
    S3Account, S3Session, S3User, StorageAllocation, StorageAllocationOperation,
    StorageEndpoint, UiAsset, UiGroup, UiGroupOrganizationAdminGrant, UiGroupS3Account, UiGroupS3User,
    UiUserInvitation, User, UserOrganizationAdminGrant, UserS3Account, UserS3User, UserUiGroup,
)
from app.main import app
from app.models.organization import DelegatedGroupListingRequest, DelegatedMemberListingRequest
from app.routers.dependencies import get_current_ui_admin
from app.services import storage_allocation_quota_service as quota_service
from app.services import storage_allocation_deletion_service as deletion_service
from app.services import storage_allocation_provisioning_service as provisioning_service
from app.services.api_token_service import ApiTokenService
from app.services.app_settings_service import load_app_settings_for_db, save_app_settings_for_db
from app.services.auth_session_service import AuthSessionService
from app.services.audit_service import AuditService
from app.services.effective_access_service import EffectiveAccessService
from app.services.organization_allocation_alert_service import OrganizationAllocationAlertService
from app.services.organization_delegation_service import OrganizationDelegationService
from app.services.organization_reporting_service import OrganizationReportingService
from app.services.smtp_mailer import SMTPMailer
from app.services.storage_allocation_ledger import allocation_budget, finish_allocation_operation
from app.utils.time import utcnow
from tests.auth_test_utils import authenticate_ui_client, clear_ui_client, trusted_origin_headers
from tests.storage_endpoint_features import persisted_endpoint_features


ACCEPT_INVITATION = "/api/auth/invitations/accept"
INVITATION_PASSWORD = "a local test password"


@pytest.fixture
def orgs(db_session):
    endpoint = StorageEndpoint(
        name="RGW", endpoint_url="https://rgw.example.test", zone_id="org-zone",
        features=persisted_endpoint_features('{"features":{"admin":{"enabled":true},"account":{"enabled":true}}}'),
    )
    a, b, c = [Organization(name=name) for name in ("Research", "Other organization", "Reserved")]
    db_session.add_all([endpoint, a, b, c])
    db_session.flush()
    alloc_a = StorageAllocation(
        organization_id=a.id, storage_endpoint_id=endpoint.id, capacity_bytes=200, scope_kind="zone", scope_key="org-zone",
    )
    alloc_b = StorageAllocation(
        organization_id=b.id, storage_endpoint_id=endpoint.id, capacity_bytes=200, scope_kind="zone", scope_key="org-zone",
    )
    db_session.add_all([alloc_a, alloc_b])
    db_session.flush()
    account_a = S3Account(
        name="Research account", rgw_account_id="RGW00000000000000001", rgw_user_uid="root-a",
        storage_endpoint_id=endpoint.id, storage_allocation_id=alloc_a.id, allocated_quota_bytes=100,
    )
    account_b = S3Account(
        name="Hidden account", rgw_account_id="RGW00000000000000002", rgw_user_uid="root-b",
        storage_endpoint_id=endpoint.id, storage_allocation_id=alloc_b.id, allocated_quota_bytes=100,
    )
    rgw_user = S3User(
        name="Research user", rgw_user_uid="native-a", storage_endpoint_id=endpoint.id,
        storage_allocation_id=alloc_a.id, allocated_quota_bytes=70, rgw_access_key="test-key", rgw_secret_key="test-secret",
    )
    delegate = User(email="delegate@example.test", role="ui_user")
    provider = User(email="provider@example.test", role="ui_admin")
    member = User(email="member@example.test", role="ui_user", organization_id=a.id)
    other = User(email="foreign@example.test", role="ui_user", organization_id=b.id)
    delegated_group = UiGroup(name="Research delegates", organization_id=a.id)
    protected_group = UiGroup(name="Research provider access", organization_id=a.id)
    db_session.add_all([account_a, account_b, rgw_user, delegate, provider, member, other, delegated_group, protected_group])
    db_session.flush()
    db_session.add_all([
        UserOrganizationAdminGrant(organization_id=a.id, user_id=delegate.id),
        UserOrganizationAdminGrant(organization_id=b.id, user_id=delegate.id),
        UiGroupOrganizationAdminGrant(organization_id=a.id, group_id=delegated_group.id),
        UiGroupS3User(group_id=protected_group.id, s3_user_id=rgw_user.id, manager_access=True, browser_mode="shared_key"),
        # A stale link must not expose a foreign principal through the grant inventory.
        UserS3Account(user_id=other.id, account_id=account_a.id, manager_role="account_administrator"),
    ])
    db_session.commit()
    settings = load_app_settings_for_db(db_session)
    settings.general.organizations_enabled = True
    settings.general.manager_enabled = True
    settings.general.browser_enabled = True
    settings.general.browser_root_enabled = True
    save_app_settings_for_db(db_session, settings)
    return a, b, c, alloc_a, alloc_b, account_a, account_b, rgw_user, delegate, provider, member, other, delegated_group, protected_group


def _session(client, db, user):
    result = authenticate_ui_client(client, db, user)
    return trusted_origin_headers(csrf_token=result.csrf_token)


@pytest.fixture
def smtp_outbox(db_session, monkeypatch):
    settings = load_app_settings_for_db(db_session)
    settings.general.quota_alerts_enabled = False
    settings.quota_notifications.smtp_host = "127.0.0.1"
    settings.quota_notifications.smtp_from_email = "bucketreef@example.com"
    save_app_settings_for_db(db_session, settings)
    monkeypatch.setattr(get_settings(), "smtp_password", None)
    outbox = []

    def capture(_mailer, *, recipients, subject, body, html_body=None):
        assert not db_session.in_transaction()
        outbox.append((recipients, subject, body, html_body))

    monkeypatch.setattr(SMTPMailer, "send", capture)
    return outbox


def _invitation_token(message):
    return parse_qs(urlsplit(message[2].splitlines()[-1]).fragment)["token"][0]


def _accept_invitation(client, token, password=INVITATION_PASSWORD):
    return client.post(ACCEPT_INVITATION, headers=trusted_origin_headers(), json={"token": token, "password": password})


def test_delegate_sees_only_granted_scopes_and_machine_tokens_are_denied(client, db_session, orgs, monkeypatch):
    a, b, c, alloc_a, alloc_b, account_a, account_b, _rgw_user, delegate, provider, member, other, _group, _protected = orgs
    url = "/api/organizations"
    assert client.get(url).status_code == 401
    token, _row = ApiTokenService(db_session).create_for_user(provider, name="Test", scopes=["admin:read"])
    assert client.get(url, headers={"Authorization": f"Bearer {token}"}).status_code == 403
    headers = _session(client, db_session, delegate)
    assert [row["id"] for row in client.get(url).json()] == [b.id, a.id]
    workspace = client.get("/api/me/workspace-access").json()
    assert workspace["organization"] == {"available": True, "context_count": 2}
    assert workspace["default_workspace"] == "organization"
    assert client.get(f"{url}/{c.id}").status_code == 404
    assert not EffectiveAccessService(db_session).resolve_user(delegate).account_links
    monkeypatch.delitem(app.dependency_overrides, get_current_ui_admin)
    assert client.get("/api/admin/organizations", headers=headers).status_code == 403
    assert client.get(f"{url}/{a.id}/allocations/{alloc_a.id}/resources/account/{account_a.id}/grants").json() == []
    assert client.get(f"{url}/{a.id}/allocations/{alloc_b.id}/resources/account/{account_b.id}/grants").status_code == 404
    assert client.get(f"{url}/{a.id}/allocations/{alloc_a.id}/resources/account/{account_b.id}/grants").status_code == 404
    assert client.put(
        f"{url}/{a.id}/allocations/{alloc_a.id}/resources/account/{account_a.id}/grants/user/{other.id}",
        headers=headers, json={"manager_role": "account_administrator", "portal_role": None, "browser_mode": None},
    ).status_code == 404
    clear_ui_client(client)
    _session(client, db_session, member)
    assert client.get(url).json() == []
    assert client.get("/api/me/workspace-access").json()["organization"]["available"] is False
    assert client.get(f"{url}/{a.id}").status_code == 404
    clear_ui_client(client)
    now = utcnow()
    s3 = S3Session(
        id="organization-s3-session", access_key_hash="test-hash", actor_type="s3_account",
        access_key_enc="test-encrypted-access", secret_key_enc="test-encrypted-secret",
        capabilities={"access_browser": True}, idle_expires_at=now + timedelta(minutes=30),
        absolute_expires_at=now + timedelta(hours=8),
    )
    db_session.add(s3)
    db_session.commit()
    credentials = AuthSessionService(db_session).create_for_s3_session(s3, ip_address=None, user_agent=None)
    client.cookies.set(get_settings().access_token_cookie_name, credentials.access_token, path="/api")
    assert client.get(url).status_code == 403


def test_delegate_manages_scoped_groups_grants_and_member_revocation(client, db_session, orgs):
    a, _b, _c, alloc_a, _alloc_b, account, _foreign_account, rgw_user, delegate, _provider, member, other, admin_group, shared_group = orgs
    headers = _session(client, db_session, delegate)
    base = f"/api/organizations/{a.id}"
    assert client.post(f"{base}/groups", json={"name": "CSRF must be verified"}).status_code == 403
    cross_scope = client.post(f"{base}/groups", headers=headers, json={"name": "Foreign group", "user_ids": [other.id]})
    assert cross_scope.status_code == 404, cross_scope.json()
    assert client.post(f"{base}/groups", headers=headers, json={"name": "Forbidden", "can_access_ceph_admin": True}).status_code == 422
    for protected in (admin_group, shared_group):
        body = {"name": protected.name, "user_ids": [member.id]}
        assert client.put(f"{base}/groups/{protected.id}", headers=headers, json=body).status_code == 409
        assert client.request("DELETE", f"{base}/groups/{protected.id}", headers=headers, json={"confirmed": True}).status_code == 409
    response = client.post(f"{base}/groups", headers=headers, json={"name": "Storage team", "user_ids": [member.id]})
    assert response.status_code == 201, response.json()
    group_id = response.json()["id"]
    assert [row["id"] for row in response.json()["members"]] == [member.id]
    foreign_base = f"/api/organizations/{other.organization_id}"
    assert client.post(f"{foreign_base}/groups", headers=headers, json={"name": "Storage team"}).status_code == 201
    response = client.put(f"{base}/groups/{group_id}", headers=headers, json={"name": "Storage team renamed"})
    assert response.status_code == 200 and [row["id"] for row in response.json()["members"]] == [member.id]
    user_path = f"{base}/allocations/{alloc_a.id}/resources/s3_user/{rgw_user.id}"
    account_path = f"{base}/allocations/{alloc_a.id}/resources/account/{account.id}"
    assert client.put(
        account_path, headers=headers, json={"name": "Renamed account", "description": "Notes"},
    ).status_code == 200
    assert client.put(
        f"{account_path}/grants/user/{member.id}", headers=headers,
        json={"manager_role": "account_administrator", "portal_role": None, "browser_mode": "account_root"},
    ).status_code == 422
    assert client.request(
        "DELETE", account_path, headers=headers, json={"confirmed": True, "request_id": str(uuid4())},
    ).status_code == 405
    result = client.put(
        f"{account_path}/grants/user/{member.id}", headers=headers,
        json={"manager_role": "account_administrator", "portal_role": None, "browser_mode": None},
    )
    assert result.status_code == 204, result.text
    result = client.put(
        f"{user_path}/grants/group/{group_id}", headers=headers, json={"manager_access": True, "browser_mode": "personal_key"},
    )
    assert result.status_code == 204, result.text
    assert EffectiveAccessService(db_session).resolve_user(member).s3_user_ids == [rgw_user.id]
    assert not EffectiveAccessService(db_session).resolve_user(delegate).s3_user_ids
    assert client.put(
        f"{user_path}/grants/group/{shared_group.id}", headers=headers, json={"manager_access": True, "browser_mode": None},
    ).status_code == 409
    assert client.request("DELETE", f"{base}/groups/{group_id}", headers=headers, json={"confirmed": True}).status_code == 204
    assert not EffectiveAccessService(db_session).resolve_user(member).s3_user_ids
    result = client.put(
        f"{account_path}/grants/user/{member.id}", headers=headers,
        json={"manager_role": None, "portal_role": None, "browser_mode": None},
    )
    assert result.status_code == 204, result.text
    assert not EffectiveAccessService(db_session).resolve_user(member).account_links

    member_session = authenticate_ui_client(client, db_session, member)
    headers = _session(client, db_session, delegate)
    assert client.post(f"{base}/users/{other.id}/disable", headers=headers, json={"confirmed": True}).status_code == 404
    assert client.post(f"{base}/users/{member.id}/disable", headers=headers, json={"confirmed": True}).json()["is_active"] is False
    assert db_session.get(AuthSession, member_session.session.id, populate_existing=True).revoked_at is not None
    logs = db_session.scalars(select(AuditLog).where(AuditLog.scope == "organization")).all()
    assert {row.audit_metadata["organization_id"] for row in logs} == {a.id, other.organization_id}
    # Member lifecycle rows carry the member entity, so the delegation trail
    # proves who deactivated whom; every other organization row keeps the
    # organization entity.
    assert all(
        row.entity_type == "ui_user" and row.entity_id == str(member.id)
        if row.action == "organization_member_disable"
        else row.entity_type == "organization" and row.entity_id == str(row.audit_metadata["organization_id"])
        for row in logs
    )
    assert all(row.user_id == delegate.id for row in logs)


def test_member_grant_aggregate_is_scoped_and_shows_group_inheritance(client, db_session, orgs):
    (a, b, c, alloc_a, _alloc_b, account_a, account_b, rgw_user,
     delegate, _provider, member, other, admin_group, protected_group) = orgs
    foreign_group = UiGroup(name="Foreign group", organization_id=b.id)
    system_group = UiGroup(name="System group", organization_id=a.id, system_key="test-managed-group")
    db_session.add_all([foreign_group, system_group])
    db_session.flush()
    db_session.add_all([
        UserUiGroup(user_id=member.id, group_id=protected_group.id),
        UserS3Account(user_id=member.id, account_id=account_a.id, manager_role="account_administrator"),
        UserS3User(user_id=member.id, s3_user_id=rgw_user.id, manager_access=False, browser_mode="personal_key"),
        UiGroupS3Account(group_id=protected_group.id, account_id=account_a.id, portal_role="portal_user"),
        # Links left by older data still have to prove their organization; the
        # allocation endpoint link itself is a database constraint.
        UserS3Account(user_id=member.id, account_id=account_b.id, manager_role="account_administrator"),
        UiGroupS3Account(group_id=protected_group.id, account_id=account_b.id, portal_role="portal_user"),
        UserUiGroup(user_id=member.id, group_id=foreign_group.id),
        UserUiGroup(user_id=member.id, group_id=system_group.id),
        UiGroupS3User(group_id=foreign_group.id, s3_user_id=rgw_user.id, manager_access=True),
        UiGroupS3User(group_id=system_group.id, s3_user_id=rgw_user.id, manager_access=True),
        UiGroupS3User(group_id=admin_group.id, s3_user_id=rgw_user.id, manager_access=True),
    ])
    db_session.commit()
    grants_url = f"/api/organizations/{a.id}/users/{member.id}/grants"
    assert client.get(grants_url).status_code == 401
    headers = _session(client, db_session, delegate)
    select_statements = []

    def capture_selects(_conn, _cursor, statement, *_args):
        if statement.startswith("SELECT"):
            select_statements.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture_selects)
    try:
        response = client.get(grants_url, headers=headers)
    finally:
        event.remove(bind, "before_cursor_execute", capture_selects)

    assert response.status_code == 200, response.text
    rows = response.json()
    assert [(row["resource_kind"], row["granted_via"], row["resource_id"]) for row in rows] == [
        ("account", "direct", account_a.id), ("account", "group", account_a.id),
        ("s3_user", "direct", rgw_user.id), ("s3_user", "group", rgw_user.id),
    ]
    account_direct, account_inherited, user_direct, user_inherited = rows
    assert account_direct["resource_name"] == account_a.name
    assert account_direct["manager_role"] == "account_administrator" and account_direct["provider_managed"] is False
    assert account_inherited["portal_role"] == "portal_user"
    assert user_direct["browser_mode"] == "personal_key" and user_direct["group_id"] is None
    assert user_inherited["resource_name"] == rgw_user.name
    for inherited in (account_inherited, user_inherited):
        assert inherited["group_id"] == protected_group.id and inherited["group_name"] == protected_group.name
    assert user_inherited["manager_access"] is True and user_inherited["browser_mode"] == "shared_key"
    assert user_inherited["provider_managed"] is True
    member_groups = f"/api/organizations/{a.id}/users/{member.id}/groups"
    assert client.get(member_groups, headers=headers).json() == [
        {"id": protected_group.id, "name": protected_group.name, "membership_editable": False},
    ]
    # Forged or out-of-scope principals and non-delegated organizations are refused.
    assert client.get(f"/api/organizations/{a.id}/users/{other.id}/grants", headers=headers).status_code == 404
    assert client.get(f"/api/organizations/{a.id}/users/{delegate.id}/grants", headers=headers).status_code == 404
    assert client.get(f"/api/organizations/{c.id}/users/{member.id}/grants", headers=headers).status_code == 404
    assert all(
        "storage_allocation_operations" not in statement and "allocated_quota_bytes" not in statement
        and "rgw_secret_key" not in statement
        for statement in select_statements
    )


def test_delegate_updates_member_group_membership_with_a_delta(client, db_session, orgs):
    (a, b, _c, _alloc_a, _alloc_b, _account_a, _account_b, _rgw_user,
     delegate, _provider, member, _other, admin_group, protected_group) = orgs
    headers = _session(client, db_session, delegate)
    base = f"/api/organizations/{a.id}"
    member_groups = f"{base}/users/{member.id}/groups"
    analysts = UiGroup(name="Research analysts", organization_id=a.id)
    readers = UiGroup(name="Research readers", organization_id=a.id)
    archivists = UiGroup(name="Research archivists", organization_id=a.id)
    foreign_group = UiGroup(name="Foreign group", organization_id=b.id)
    db_session.add_all([analysts, readers, archivists, foreign_group])
    db_session.flush()
    # The member already belongs to one editable group; deltas must keep it.
    db_session.add(UserUiGroup(user_id=member.id, group_id=readers.id))
    db_session.commit()
    # A sensitive mutation without the CSRF/origin headers is refused.
    assert client.patch(member_groups, json={"add_group_ids": [analysts.id]}).status_code == 403
    # An empty delta is a no-op that still answers with the current membership.
    assert client.patch(member_groups, headers=headers, json={}).status_code == 200
    assert client.patch(member_groups, headers=headers, json={
        "add_group_ids": [analysts.id], "remove_group_ids": [analysts.id],
    }).status_code == 422
    # Foreign and protected groups can never receive the member.
    assert client.patch(member_groups, headers=headers, json={"add_group_ids": [foreign_group.id]}).status_code == 404
    for protected in (admin_group, protected_group):
        assert client.patch(
            member_groups, headers=headers, json={"add_group_ids": [protected.id]},
        ).status_code == 409
        assert client.patch(
            member_groups, headers=headers, json={"remove_group_ids": [protected.id]},
        ).status_code == 409
    # The first delta adds a group and leaves the existing membership untouched.
    response = client.patch(member_groups, headers=headers, json={"add_group_ids": [analysts.id]})
    assert response.status_code == 200, response.text
    assert response.json() == [
        {"id": analysts.id, "name": "Research analysts", "membership_editable": True},
        {"id": readers.id, "name": "Research readers", "membership_editable": True},
    ]
    logs = db_session.scalars(select(AuditLog).where(
        AuditLog.action == "organization_member_groups_update")).all()
    assert [log.user_id for log in logs] == [delegate.id]
    assert logs[0].organization_id == a.id and logs[0].status == "success"
    assert logs[0].audit_metadata["added_group_ids"] == [analysts.id]
    assert logs[0].audit_metadata["removed_group_ids"] == []
    # A second delta swaps the membership in one shot and audits both directions.
    response = client.patch(member_groups, headers=headers, json={
        "add_group_ids": [archivists.id], "remove_group_ids": [analysts.id],
    })
    assert response.status_code == 200, response.text
    assert response.json() == [
        {"id": archivists.id, "name": "Research archivists", "membership_editable": True},
        {"id": readers.id, "name": "Research readers", "membership_editable": True},
    ]
    links = db_session.scalars(select(UserUiGroup).where(UserUiGroup.user_id == member.id)).all()
    assert {link.group_id for link in links} == {readers.id, archivists.id}
    logs = db_session.scalars(select(AuditLog).where(
        AuditLog.action == "organization_member_groups_update")).all()
    assert [log.audit_metadata["added_group_ids"] for log in logs] == [[analysts.id], [archivists.id]]
    assert [log.audit_metadata["removed_group_ids"] for log in logs] == [[], [analysts.id]]
    # The picker inventory exposes only editable groups the member does not belong to yet.
    available = client.get(f"{base}/groups", headers=headers, params={
        "available_for_member_id": member.id, "page_size": 50,
    }).json()
    assert {item["id"] for item in available["items"]} == {analysts.id}


def test_delegate_creates_local_member_with_fixed_role(client, db_session, orgs):
    (a, b, c, _alloc_a, _alloc_b, _account_a, _account_b, _rgw_user,
     delegate, _provider, _member, _other, _group, _protected) = orgs
    headers = _session(client, db_session, delegate)
    base = f"/api/organizations/{a.id}"
    payload = {"email": "new.member@example.com", "full_name": "New member", "password": "correct horse battery staple"}
    # A sensitive mutation without the CSRF/origin headers is refused.
    assert client.post(f"{base}/users", json=payload).status_code == 403
    # The payload cannot carry a role, an organization, a status, or associations.
    for index, forged in enumerate((
        {"role": "ui_admin"}, {"organization_id": b.id}, {"is_active": False},
        {"group_ids": [1]}, {"can_access_ceph_admin": True},
    )):
        body = {**payload, "email": f"forged-{index}@example.com", **forged}
        assert client.post(f"{base}/users", headers=headers, json=body).status_code == 422, forged
    # Password policy and global email uniqueness stay enforced.
    weak = client.post(f"{base}/users", headers=headers, json={**payload, "email": "weak@example.com", "password": "short"})
    assert weak.status_code == 400 and weak.json()["detail"] == "Password must be at least 12 characters long"
    taken = User(email="taken@example.com", role="ui_user", organization_id=b.id)
    db_session.add(taken)
    db_session.commit()
    duplicate = client.post(f"{base}/users", headers=headers, json={**payload, "email": taken.email})
    assert duplicate.status_code == 400 and duplicate.json()["detail"] == "User already exists"
    # Uniqueness is canonical: a case variant of the stored address is refused too.
    case_variant = client.post(f"{base}/users", headers=headers, json={**payload, "email": "TAKEN@example.com"})
    assert case_variant.status_code == 400 and case_variant.json()["detail"] == "User already exists"
    # Organizations without a delegation grant stay invisible.
    assert client.post(f"/api/organizations/{c.id}/users", headers=headers, json=payload).status_code == 404
    response = client.post(f"{base}/users", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["email"] == "new.member@example.com" and created["name"] == "New member"
    assert created["full_name"] == "New member" and created["is_active"] is True and created["can_disable"] is True
    assert created["avatar"]["initials"]
    row = db_session.scalar(select(User).where(User.email == "new.member@example.com"))
    assert row is not None and row.id == created["id"]
    assert row.role == "ui_user" and row.organization_id == a.id and row.is_active is True
    assert row.hashed_password and row.hashed_password != payload["password"]
    # A new member never inherits a group or a workspace grant.
    assert not db_session.scalars(select(UserUiGroup).where(UserUiGroup.user_id == row.id)).all()
    assert not db_session.scalars(select(UserS3Account).where(UserS3Account.user_id == row.id)).all()
    assert not db_session.scalars(select(UserS3User).where(UserS3User.user_id == row.id)).all()
    inventory = client.get(f"{base}/users", headers=headers).json()
    listed = next(item for item in inventory["items"] if item["id"] == row.id)
    assert listed["email"] == "new.member@example.com" and listed["can_disable"] is True
    logs = db_session.scalars(select(AuditLog).where(AuditLog.action == "organization_member_create")).all()
    assert [log.user_id for log in logs] == [delegate.id]
    assert logs[0].organization_id == a.id and logs[0].status == "success"
    assert logs[0].audit_metadata["principal_id"] == row.id
    assert payload["password"] not in str(logs[0].audit_metadata)


def test_delegated_provisioning_passes_extended_fields(client, db_session, orgs, monkeypatch):
    (a, _b, _c, alloc_a, _alloc_b, _account_a, _account_b, _rgw_user,
     delegate, _provider, *_rest) = orgs
    captured = []

    class FakeAccountProvisioning:
        def __init__(self, db):
            self.db = db

        def ensure_provisioned_account(self, payload, identifier, *, allocation_checkpoint=None):
            captured.append(payload)
            allocation_checkpoint.begin_creation()
            resource = S3Account(
                name=payload.name, rgw_account_id=identifier, rgw_user_uid=f"root-{identifier}",
                storage_endpoint_id=payload.storage_endpoint_id, rgw_tenant=payload.rgw_tenant,
                email=payload.email,
            )
            self.db.add(resource)
            self.db.flush()
            finish_allocation_operation(
                self.db, alloc_a.id, allocation_checkpoint.operation_id,
                resource_id=resource.id, observed_bytes=payload.quota_max_size_bytes,
            )
            self.db.commit()

    class FakeUserProvisioning:
        def __init__(self, db):
            self.db = db

        def create_user(self, payload, *, allocation_checkpoint=None):
            captured.append(payload)
            allocation_checkpoint.begin_creation()
            resource = S3User(
                name=payload.name, rgw_user_uid=payload.uid, storage_endpoint_id=payload.storage_endpoint_id,
                rgw_tenant=payload.rgw_tenant, email=payload.email,
                rgw_access_key="delegated-access-key", rgw_secret_key="delegated-secret-key",
            )
            self.db.add(resource)
            self.db.flush()
            finish_allocation_operation(
                self.db, alloc_a.id, allocation_checkpoint.operation_id,
                resource_id=resource.id, observed_bytes=payload.quota_max_size_bytes,
            )
            self.db.commit()

    monkeypatch.setattr(provisioning_service, "S3AccountProvisioningService", FakeAccountProvisioning)
    monkeypatch.setattr(provisioning_service, "S3UserProvisioningService", FakeUserProvisioning)
    headers = _session(client, db_session, delegate)
    base = f"/api/organizations/{a.id}/allocations/{alloc_a.id}"
    response = client.post(f"{base}/accounts", headers=headers, json={
        "name": "Delegated account", "description": "Extended fields", "quota_bytes": 20,
        "email": "contact@example.com", "quota_max_objects": 5, "request_id": str(uuid4()),
    })
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["state"] == "confirmed" and result["action"] == "provision" and result["rgw_tenant"] == ""
    account_payload = captured[-1]
    assert account_payload.name == "Delegated account" and account_payload.description == "Extended fields"
    assert account_payload.email == "contact@example.com" and account_payload.quota_max_objects == 5
    assert account_payload.storage_endpoint_id == alloc_a.storage_endpoint_id and account_payload.rgw_tenant == ""
    logs = db_session.scalars(select(AuditLog).where(AuditLog.action == "allocation_provision")).all()
    assert [log.user_id for log in logs] == [delegate.id]
    response = client.post(f"{base}/s3-users", headers=headers, json={
        "name": "Delegated user", "quota_bytes": 5, "email": "rgw-user@example.com",
        "quota_max_objects": 0, "request_id": str(uuid4()),
    })
    assert response.status_code == 200, response.text
    user_payload = captured[-1]
    assert user_payload.email == "rgw-user@example.com" and user_payload.quota_max_objects == 0
    # The durable intent owns the RGW user UID; the delegate only chooses a display name.
    assert user_payload.uid and user_payload.uid != "Delegated user"
    resources = client.get(f"/api/organizations/{a.id}", headers=headers).json()["allocations"][0]["resources"]
    assert {(row["kind"], row["email"]) for row in resources if row["email"]} == {
        ("account", "contact@example.com"), ("s3_user", "rgw-user@example.com"),
    }
    # A delegate can never choose the RGW identity of an allocated user.
    forged = client.post(f"{base}/s3-users", headers=headers, json={
        "name": "Forged user", "quota_bytes": 1, "uid": "custom-uid", "request_id": str(uuid4()),
    })
    assert forged.status_code == 422


@pytest.mark.parametrize("revoke_during", ["claim", "preflight"])
def test_quota_overcommit_and_revoked_delegate_cannot_rely_on_platform_role(client, db_session, orgs, monkeypatch, revoke_during):
    a, _b, _c, alloc_a, _alloc_b, account, _foreign_account, _rgw_user, _delegate, provider, *_rest = orgs
    db_session.add(UserOrganizationAdminGrant(organization_id=a.id, user_id=provider.id))
    db_session.commit()
    headers = _session(client, db_session, provider)
    url = f"/api/organizations/{a.id}/allocations/{alloc_a.id}/resources/account/{account.id}/quota"
    assert client.put(url, headers=headers, json={"quota_bytes": 140, "request_id": str(uuid4())}).status_code == 409
    original_claim = quota_service.claim_allocation_operation
    key = (a.id, provider.id)

    def remove_grant_before_claim(db, allocation_id, operation_id, **kwargs):
        db.delete(db.get(UserOrganizationAdminGrant, key))
        db.commit()
        return original_claim(db, allocation_id, operation_id, **kwargs)

    class RevokeDuringNativePreflight:
        def __init__(self, _target, *, write=False):
            assert not db_session.in_transaction()

        def read(self):
            db_session.delete(db_session.get(UserOrganizationAdminGrant, key))
            db_session.commit()
            return 100

        def write(self, _size):
            pytest.fail("The native write must not run after revocation")

    if revoke_during == "claim":
        monkeypatch.setattr(quota_service, "claim_allocation_operation", remove_grant_before_claim)
    else:
        monkeypatch.setattr(quota_service, "NativeAllocationQuota", RevokeDuringNativePreflight)
    request_id = str(uuid4())
    response = client.put(url, headers=headers, json={"quota_bytes": 120, "request_id": request_id})
    assert response.status_code == 404, response.json()
    operation = db_session.get(StorageAllocationOperation, request_id)
    assert (operation.state, operation.reserved_bytes) == ("failed", 0)
    assert allocation_budget(db_session, alloc_a).available_bytes == 30


def test_delegated_deletion_requires_grant_scope_confirmation_and_step_up(client, db_session, orgs):
    a, b, _c, alloc_a, alloc_b, account, foreign_account, _rgw_user, delegate, provider, member, _other, _group, _protected = orgs
    delete_url = f"/api/organizations/{a.id}/allocations/{alloc_a.id}/resources/account/{account.id}/delete"
    body = {"confirmed": True, "request_id": str(uuid4())}
    assert client.post(delete_url, json=body).status_code == 401
    headers = _session(client, db_session, delegate)
    assert client.post(delete_url, json=body).status_code == 403
    assert client.post(delete_url, headers=headers, json={"confirmed": False, "request_id": str(uuid4())}).status_code == 422
    credentials = authenticate_ui_client(client, db_session, delegate)
    session = db_session.get(AuthSession, credentials.session.id)
    session.created_at = utcnow() - timedelta(minutes=get_settings().mfa_recent_minutes + 1)
    db_session.commit()
    stale_headers = trusted_origin_headers(csrf_token=credentials.csrf_token)
    response = client.post(delete_url, headers=stale_headers, json=body)
    assert response.status_code == 403
    assert response.json()["detail"] == "Recent primary authentication required"
    # Resources outside the allocation or outside the delegated scope stay invisible.
    headers = _session(client, db_session, delegate)
    assert client.post(
        f"/api/organizations/{a.id}/allocations/{alloc_a.id}/resources/account/{foreign_account.id}/delete",
        headers=headers, json=body,
    ).status_code == 404
    assert client.post(
        f"/api/organizations/{b.id}/allocations/{alloc_b.id}/resources/account/{account.id}/delete",
        headers=headers, json=body,
    ).status_code == 404
    # A platform administrator without a delegation grant and a plain member cannot delete.
    admin_headers = _session(client, db_session, provider)
    assert client.post(delete_url, headers=admin_headers, json=body).status_code == 404
    member_headers = _session(client, db_session, member)
    assert client.post(delete_url, headers=member_headers, json=body).status_code == 404


def test_operation_receipt_requires_a_delegated_request_by_the_current_actor(client, db_session, orgs):
    a, _b, _c, alloc_a, _alloc_b, account, _foreign_account, _rgw_user, delegate, provider, *_rest = orgs
    own_receipt = str(uuid4())
    provider_receipt = str(uuid4())
    other_receipt = str(uuid4())
    for operation_id, actor, delegated in (
        (own_receipt, delegate, True),
        (provider_receipt, delegate, False),
        (other_receipt, provider, True),
    ):
        db_session.add(StorageAllocationOperation(
            id=operation_id, allocation_id=alloc_a.id, requested_by_user_id=actor.id,
            resource_kind="account", resource_id=account.id, rgw_identifier=account.rgw_account_id,
            rgw_tenant=account.rgw_tenant, action="quota", state="confirmed", delegated=delegated,
            target_bytes=account.allocated_quota_bytes,
        ))
    db_session.commit()
    headers = _session(client, db_session, delegate)
    receipts_url = f"/api/organizations/{a.id}/allocations/{alloc_a.id}/operations"
    assert client.get(f"{receipts_url}/{own_receipt}", headers=headers).status_code == 200
    assert client.get(f"{receipts_url}/{provider_receipt}", headers=headers).status_code == 404
    assert client.get(f"{receipts_url}/{other_receipt}", headers=headers).status_code == 404


@pytest.mark.parametrize("lost_reply", [False, True], ids=["confirmed", "uncertain"])
def test_delegated_deletion_verifies_native_removal_and_releases_capacity(
    client, db_session, orgs, monkeypatch, lost_reply,
):
    a, _b, _c, alloc_a, _alloc_b, account, _foreign_account, rgw_user, delegate, *_rest = orgs
    calls = []

    class FakeNativeQuota:
        def __init__(self, target, write=False):
            self.target = target

        def require_deleted(self, root_uid=None):
            calls.append(("require_deleted", root_uid))

    class FakeDeletion:
        def delete_account(self, resource, *, delete_rgw, admin, endpoint, verify_removal, before_remote_write):
            calls.append(("delete_account", delete_rgw))
            before_remote_write()
            if lost_reply:
                raise TimeoutError("The RGW deletion response was lost")
            verify_removal()
            db_session.delete(resource)
            db_session.commit()

        def complete_verified_deletion(self, resource):
            assert lost_reply
            db_session.delete(resource)
            db_session.commit()

    class FakeAccountsService:
        def __init__(self, db):
            self.db = db
            self.deletion = FakeDeletion()
            self.rgw_context = SimpleNamespace(
                admin_for_account=lambda resource: None,
                resolve_storage_endpoint=lambda endpoint_id: None,
            )

    monkeypatch.setattr(deletion_service, "NativeAllocationQuota", FakeNativeQuota)
    monkeypatch.setattr(deletion_service, "S3AccountsService", FakeAccountsService)
    headers = _session(client, db_session, delegate)
    base = f"/api/organizations/{a.id}/allocations/{alloc_a.id}"
    request_id = str(uuid4())
    delete_url = f"{base}/resources/account/{account.id}/delete"
    payload = {"confirmed": True, "request_id": request_id}
    response = client.post(delete_url, headers=headers, json=payload)
    assert response.status_code == (202 if lost_reply else 200), response.json()
    result = response.json()
    assert client.get(f"{base}/operations/{request_id}").json() == result
    log = db_session.scalars(select(AuditLog).where(AuditLog.action == "allocation_delete")).one()
    assert (log.user_id, log.status) == (delegate.id, "partial" if lost_reply else "success")
    if lost_reply:
        assert result["state"] == "uncertain"
        assert allocation_budget(db_session, alloc_a).assigned_bytes == 170
        replay = client.post(delete_url, headers=headers, json=payload)
        assert replay.status_code == 202 and replay.json() == result
        deletion_service.StorageAllocationDeletionService(db_session).confirm_completed_deletion(alloc_a.id, request_id)
        result = client.get(f"{base}/operations/{request_id}").json()

    assert result["state"] == "confirmed" and result["action"] == "delete"
    operation = db_session.get(StorageAllocationOperation, request_id)
    assert operation.delegated is True and operation.request_fingerprint is None
    assert db_session.get(S3Account, account.id) is None
    assert allocation_budget(db_session, alloc_a).assigned_bytes == rgw_user.allocated_quota_bytes

    replay = client.post(delete_url, headers=headers, json=payload)
    assert replay.status_code == 200 and replay.json() == result
    missing = client.post(delete_url, headers=headers, json={"confirmed": True, "request_id": str(uuid4())})
    assert missing.status_code == 404
    assert calls == [("delete_account", True), ("require_deleted", "root-a")]


def test_delegated_deletion_preflight_refusal_fails_safely(client, db_session, orgs, monkeypatch):
    a, _b, _c, alloc_a, _alloc_b, account, _foreign_account, _rgw_user, delegate, *_rest = orgs

    class RefusingService:
        def __init__(self, db):
            self.db = db
            self.deletion = self
            self.rgw_context = SimpleNamespace(
                admin_for_account=lambda resource: None,
                resolve_storage_endpoint=lambda endpoint_id: None,
            )

        def delete_account(self, resource, **kwargs):
            raise ResourceConflictError("The native account still holds buckets or topics.")

        def complete_verified_deletion(self, resource):
            pytest.fail("A refused deletion must not finalize locally")

    class FakeNativeQuota:
        def __init__(self, target, write=False):
            self.target = target

        def require_deleted(self, root_uid=None):
            pytest.fail("A refused deletion must not verify native removal")

    monkeypatch.setattr(deletion_service, "NativeAllocationQuota", FakeNativeQuota)
    monkeypatch.setattr(deletion_service, "S3AccountsService", RefusingService)
    headers = _session(client, db_session, delegate)
    request_id = str(uuid4())
    response = client.post(
        f"/api/organizations/{a.id}/allocations/{alloc_a.id}/resources/account/{account.id}/delete",
        headers=headers, json={"confirmed": True, "request_id": request_id},
    )
    assert response.status_code == 409, response.json()
    operation = db_session.get(StorageAllocationOperation, request_id)
    assert operation.state == "failed" and operation.reserved_bytes == 0
    assert db_session.get(S3Account, account.id) is not None
    assert allocation_budget(db_session, alloc_a).assigned_bytes == 170


def test_group_delegation_is_effective_and_provider_manages_other_delegates(client, db_session, orgs):
    a, _b, _c, _alloc_a, _alloc_b, _account, _foreign_account, _rgw_user, delegate, _provider, member, _, group, _ = orgs
    db_session.add(UserUiGroup(group_id=group.id, user_id=member.id))
    db_session.commit()
    _session(client, db_session, member)
    url = f"/api/organizations/{a.id}"
    assert [row["id"] for row in client.get("/api/organizations").json()] == [a.id]
    listed_member = next(
        row for row in client.get(f"{url}/users").json()["items"] if row["id"] == member.id
    )
    assert listed_member["can_disable"] is False
    headers = _session(client, db_session, delegate)
    assert client.post(f"{url}/users/{member.id}/disable", headers=headers, json={"confirmed": True}).status_code == 409
    db_session.delete(db_session.get(UiGroupOrganizationAdminGrant, (a.id, group.id)))
    db_session.commit()
    _session(client, db_session, member)
    assert client.get(url).status_code == 404


def test_feature_off_and_expired_step_up_preserve_existing_scope(client, db_session, orgs):
    a, _b, _c, _alloc_a, _alloc_b, _account, _foreign_account, _rgw_user, delegate, _provider, member, *_rest = orgs
    credentials = authenticate_ui_client(client, db_session, delegate, mfa_verified=False)
    session = db_session.get(AuthSession, credentials.session.id)
    session.created_at = utcnow() - timedelta(minutes=get_settings().mfa_recent_minutes + 1)
    db_session.commit()
    url = f"/api/organizations/{a.id}"
    headers = trusted_origin_headers(csrf_token=credentials.csrf_token)
    assert client.get(url).status_code == 200
    response = client.post(f"{url}/groups", headers=headers, json={"name": "Requires recent authentication"})
    assert response.status_code == 403
    assert response.json()["detail"] == "Recent primary authentication required"
    settings = load_app_settings_for_db(db_session)
    settings.general.organizations_enabled = False
    save_app_settings_for_db(db_session, settings)
    assert client.get(url).status_code == 403
    assert db_session.get(User, member.id).organization_id == a.id


def _record_onboarding(db, allocation, resource, actor, joined):
    kind = "account" if isinstance(resource, S3Account) else "s3_user"
    identifier = resource.rgw_account_id if isinstance(resource, S3Account) else resource.rgw_user_uid
    db.add(StorageAllocationOperation(
        id=str(uuid4()), allocation_id=allocation.id, requested_by_user_id=actor.id, action="attach",
        resource_kind=kind, resource_id=resource.id, rgw_identifier=identifier, rgw_tenant=resource.rgw_tenant,
        state="confirmed", target_bytes=resource.allocated_quota_bytes, updated_at=joined,
    ))


def test_reports_do_not_reassign_history_or_expose_other_allocations(client, db_session, orgs, monkeypatch):
    a, b, _, alloc_a, alloc_b, account, foreign, rgw_user, delegate, provider, *_ = orgs
    now = datetime(2026, 12, 14, 8, tzinfo=timezone.utc)
    monkeypatch.setattr("app.services.organization_reporting_service.utcnow", lambda: now)
    joined = datetime(2026, 12, 10, 8, tzinfo=timezone.utc)
    _record_onboarding(db_session, alloc_a, account, provider, joined)
    _record_onboarding(db_session, alloc_a, rgw_user, provider, joined)
    _record_onboarding(db_session, alloc_b, foreign, provider, joined)
    endpoint = alloc_a.storage_endpoint_id
    alias = StorageEndpoint(name="Alias", endpoint_url="https://alias.example.test")
    endpoint_row = db_session.get(StorageEndpoint, endpoint)
    endpoint_row.name = "=RGW"
    distinct = StorageEndpoint(name="Archive RGW", endpoint_url="https://archive.example.test", zone_id="archive")
    db_session.add_all([alias, distinct])
    db_session.flush()
    extra_allocation = StorageAllocation(
        organization_id=a.id, storage_endpoint_id=distinct.id, capacity_bytes=100, scope_kind="zone", scope_key="archive",
    )
    db_session.add(extra_allocation)
    db_session.flush()
    second_user = S3User(
        name="Archive member", rgw_user_uid="archive-one", storage_endpoint_id=distinct.id,
        storage_allocation_id=extra_allocation.id, allocated_quota_bytes=10, rgw_access_key="test-key", rgw_secret_key="test-secret",
    )
    db_session.add(second_user)
    db_session.flush()
    _record_onboarding(db_session, extra_allocation, second_user, provider, joined)

    def usage(used_bytes, at, **subject):
        return QuotaUsageHourly(
            hour_ts=at.replace(minute=0), collected_at=at, used_bytes=used_bytes,
            storage_endpoint_id=subject.pop("endpoint_id", endpoint), **subject,
        )

    gib = 1024**3
    db_session.add_all([
        usage(99, joined - timedelta(hours=1), s3_user_id=rgw_user.id),
        usage(10, now - timedelta(hours=3), s3_account_id=account.id),
        usage(94, now, endpoint_id=alias.id, s3_account_id=account.id),
        usage(88, now, s3_account_id=foreign.id),
        usage(20, now, endpoint_id=distinct.id, s3_user_id=second_user.id),
        CostModel(currency="EUR", storage_gb_month_price=31, ingress_gb_price=1, egress_gb_price=2, requests_per_1000_price=0),
        CostStorageDaily(day=joined.date(), total_bytes=500 * gib, storage_endpoint_id=endpoint, s3_account_id=account.id),
        CostStorageDaily(day=now.date() - timedelta(days=1), total_bytes=12 * gib,
                         storage_endpoint_id=endpoint, s3_account_id=foreign.id),
        CostStorageDaily(day=now.date() - timedelta(days=1), total_bytes=gib, source="latest",
                         collected_at=now, storage_endpoint_id=endpoint, s3_account_id=account.id),
        CostStorageDaily(day=now.date() - timedelta(days=1), total_bytes=900 * gib, source="older",
                         collected_at=now - timedelta(hours=1), storage_endpoint_id=endpoint, s3_account_id=account.id),
        CostUsageDaily(day=now.date() - timedelta(days=1), bytes_out=gib, storage_endpoint_id=endpoint,
                       s3_account_id=account.id),
    ])
    db_session.commit()
    settings = load_app_settings_for_db(db_session)
    settings.general.cost_enabled = settings.general.usage_history_enabled = True
    save_app_settings_for_db(db_session, settings)
    _session(client, db_session, delegate)
    url = f"/api/organizations/{a.id}"
    report = client.get(f"{url}/report?month=2026-12").json()
    assert report["usage"] == {
        "used_bytes": "30", "observed_resources": 2, "fresh_resources": 1, "total_resources": 3,
        "oldest_sample_at": "2026-12-14T05:00:00Z", "latest_sample_at": "2026-12-14T08:00:00Z", "state": "partial",
    }
    assert report["estimated_cost"] == pytest.approx(3)
    assert report["allocations"][0]["cost_storage_resource_days"] == 1
    assert report["allocations"][0]["cost_expected_resource_days"] == 6
    csv = client.get(f"{url}/report.csv?month=2026-12")
    assert csv.status_code == 200 and csv.headers["cache-control"] == "no-store"
    assert "'=RGW" in csv.text and "Archive RGW" in csv.text
    for path in ("report", "report.csv", "audit"):
        assert client.get(f"{url}/{path}?allocation_id={alloc_b.id}").status_code == 404
    db_session.delete(db_session.get(UserOrganizationAdminGrant, (b.id, delegate.id)))
    db_session.commit()
    assert client.get(f"/api/organizations/{b.id}/report.csv").status_code == 404
    settings.general.cost_enabled = False
    save_app_settings_for_db(db_session, settings)
    assert client.get(f"{url}/report").json()["estimated_cost"] is None


def test_report_and_csv_keep_quantities_exact_beyond_float_precision(client, db_session, monkeypatch):
    endpoint = StorageEndpoint(
        name="Exact RGW", endpoint_url="https://exact.example.test", zone_id="exact-zone",
        features=persisted_endpoint_features('{"features":{"admin":{"enabled":true}}}'),
    )
    organization = Organization(name="Exact quantities")
    db_session.add_all([endpoint, organization])
    db_session.flush()
    allocation = StorageAllocation(
        organization_id=organization.id, storage_endpoint_id=endpoint.id,
        capacity_bytes=2**63 - 1, scope_kind="zone", scope_key="exact-zone",
    )
    db_session.add(allocation)
    db_session.flush()
    account = S3Account(
        name="Exact account", rgw_account_id="RGW00000000000000009", rgw_user_uid="root-exact",
        storage_endpoint_id=endpoint.id, storage_allocation_id=allocation.id, allocated_quota_bytes=2**53 + 1,
    )
    delegate = User(email="exact-delegate@example.test", role="ui_user")
    provider = User(email="exact-provider@example.test", role="ui_admin")
    db_session.add_all([account, delegate, provider])
    db_session.flush()
    db_session.add(UserOrganizationAdminGrant(organization_id=organization.id, user_id=delegate.id))
    now = datetime(2026, 12, 14, 8, tzinfo=timezone.utc)
    monkeypatch.setattr("app.services.organization_reporting_service.utcnow", lambda: now)
    _record_onboarding(db_session, allocation, account, provider, now - timedelta(hours=3))
    db_session.add(QuotaUsageHourly(
        hour_ts=now.replace(minute=0), collected_at=now, used_bytes=2**52,
        storage_endpoint_id=endpoint.id, s3_account_id=account.id,
    ))
    db_session.commit()
    settings = load_app_settings_for_db(db_session)
    settings.general.organizations_enabled = True
    settings.general.usage_history_enabled = True
    save_app_settings_for_db(db_session, settings)

    _session(client, db_session, delegate)
    url = f"/api/organizations/{organization.id}"
    report = client.get(f"{url}/report?month=2026-12").json()
    row = report["allocations"][0]
    assert row["capacity_bytes"] == "9223372036854775807"
    assert row["assigned_bytes"] == "9007199254740993"
    assert row["reserved_bytes"] == "0"
    assert row["available_bytes"] == str(2**63 - 1 - (2**53 + 1))
    assert report["usage"]["used_bytes"] == str(2**52)

    csv = client.get(f"{url}/report.csv?month=2026-12")
    assert csv.status_code == 200
    # The CSV export keeps the exact integer quantities written by the ledger.
    assert "9223372036854775807" in csv.text and "9007199254740993" in csv.text


def test_report_usage_states_track_batched_latest_samples(db_session, orgs, monkeypatch):
    a, _b, _c, alloc_a, _alloc_b, account_a, _account_b, rgw_user, delegate, provider, *_ = orgs
    now = datetime(2026, 12, 14, 8, tzinfo=timezone.utc)
    monkeypatch.setattr("app.services.organization_reporting_service.utcnow", lambda: now)
    joined = now - timedelta(days=4)
    main_endpoint = db_session.get(StorageEndpoint, alloc_a.storage_endpoint_id)
    _record_onboarding(db_session, alloc_a, account_a, provider, joined)
    _record_onboarding(db_session, alloc_a, rgw_user, provider, joined)

    def allocation_with_account(name, serial):
        endpoint = StorageEndpoint(name=name, endpoint_url=f"https://{name.lower().replace(' ', '-')}.example.test")
        db_session.add(endpoint)
        db_session.flush()
        allocation = StorageAllocation(
            organization_id=a.id, storage_endpoint_id=endpoint.id, capacity_bytes=100,
            scope_kind="zone", scope_key=name,
        )
        db_session.add(allocation)
        db_session.flush()
        account = S3Account(
            name=f"State {name}", rgw_account_id=f"RGW{serial:017d}", rgw_user_uid=f"root-state-{serial}",
            storage_endpoint_id=endpoint.id, storage_allocation_id=allocation.id, allocated_quota_bytes=10,
        )
        db_session.add(account)
        db_session.flush()
        return endpoint, allocation, account

    def sample(at, used_bytes, endpoint, *, account=None, user=None):
        subject = {"s3_account_id": account.id} if account is not None else {"s3_user_id": user.id}
        db_session.add(QuotaUsageHourly(
            hour_ts=at.replace(minute=0), collected_at=at, used_bytes=used_bytes,
            storage_endpoint_id=endpoint.id, **subject,
        ))

    fresh_endpoint, fresh_allocation, fresh_account = allocation_with_account("Fresh zone", 101)
    _record_onboarding(db_session, fresh_allocation, fresh_account, provider, joined)
    sample(now - timedelta(minutes=30), 40, fresh_endpoint, account=fresh_account)

    missing_endpoint, missing_allocation, missing_account = allocation_with_account("Missing zone", 102)
    _record_onboarding(db_session, missing_allocation, missing_account, provider, joined)

    empty_endpoint = StorageEndpoint(name="Empty zone", endpoint_url="https://empty-zone.example.test")
    db_session.add(empty_endpoint)
    db_session.flush()
    empty_allocation = StorageAllocation(
        organization_id=a.id, storage_endpoint_id=empty_endpoint.id, capacity_bytes=100,
        scope_kind="zone", scope_key="Empty zone",
    )
    db_session.add(empty_allocation)

    # The fixture allocation keeps one fresh and one stale sample; the new
    # allocations add fresh, missing and empty observations.
    sample(now - timedelta(hours=1), 10, main_endpoint, account=account_a)
    sample(now - timedelta(hours=3), 20, main_endpoint, user=rgw_user)
    db_session.commit()
    settings = load_app_settings_for_db(db_session)
    settings.general.usage_history_enabled = True
    settings.general.cost_enabled = False
    save_app_settings_for_db(db_session, settings)

    summaries = OrganizationDelegationService(db_session, delegate.id).allocation_summaries(a.id, None)
    report = OrganizationReportingService(db_session).report(a.id, summaries, "2026-12")
    assert {row.allocation_id: row.usage.state for row in report.allocations} == {
        alloc_a.id: "stale", fresh_allocation.id: "fresh",
        missing_allocation.id: "missing", empty_allocation.id: "empty",
    }
    used = {row.allocation_id: row.usage.used_bytes for row in report.allocations}
    assert used[alloc_a.id] == 30 and used[fresh_allocation.id] == 40
    assert used[missing_allocation.id] is None and used[empty_allocation.id] is None
    # The organization rollup merges the per-allocation samples.
    assert report.usage.state == "partial"
    assert (report.usage.observed_resources, report.usage.total_resources) == (3, 4)
    assert report.usage.used_bytes == 70


def test_report_query_counts_stay_bounded_as_resource_inventory_grows(db_session, orgs, monkeypatch):
    a, _b, _c, alloc_a, _alloc_b, account_a, _account_b, rgw_user, delegate, provider, *_ = orgs
    now = datetime(2026, 12, 14, 8, tzinfo=timezone.utc)
    monkeypatch.setattr("app.services.organization_reporting_service.utcnow", lambda: now)
    joined = now - timedelta(days=4)
    endpoint_id = alloc_a.storage_endpoint_id
    _record_onboarding(db_session, alloc_a, account_a, provider, joined)
    _record_onboarding(db_session, alloc_a, rgw_user, provider, joined)
    db_session.add(CostModel(
        currency="EUR", storage_gb_month_price=31, ingress_gb_price=1, egress_gb_price=2,
        requests_per_1000_price=0,
    ))
    db_session.commit()
    settings = load_app_settings_for_db(db_session)
    settings.general.usage_history_enabled = settings.general.cost_enabled = True
    save_app_settings_for_db(db_session, settings)

    service = OrganizationDelegationService(db_session, delegate.id)
    statements: list[str] = []

    def capture_selects(_conn, _cursor, statement, *_args):
        if statement.startswith("SELECT"):
            statements.append(statement)

    def report():
        summaries = service.allocation_summaries(a.id, None)
        return OrganizationReportingService(db_session).report(a.id, summaries, "2026-12")

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture_selects)
    try:
        before = report()
        before_count = len(statements)
        statements.clear()

        # Grow the same allocation: forty more onboarded resources plus usage
        # and daily-cost telemetry for a few of them.
        bulk = []
        for index in range(20):
            bulk.append(S3Account(
                name=f"Bulk account {index}", rgw_account_id=f"RGW{200 + index:017d}",
                rgw_user_uid=f"root-bulk-{index}", storage_endpoint_id=endpoint_id,
                storage_allocation_id=alloc_a.id, allocated_quota_bytes=10,
            ))
            bulk.append(S3User(
                name=f"Bulk user {index}", rgw_user_uid=f"bulk-user-{index}", storage_endpoint_id=endpoint_id,
                storage_allocation_id=alloc_a.id, allocated_quota_bytes=10,
                rgw_access_key=f"bulk-key-{index}", rgw_secret_key="test-secret",
            ))
        db_session.add_all(bulk)
        db_session.flush()
        for resource in bulk:
            _record_onboarding(db_session, alloc_a, resource, provider, joined)
        bulk_accounts = bulk[::2]
        bulk_users = bulk[1::2]
        db_session.add_all([
            QuotaUsageHourly(
                hour_ts=now.replace(minute=0), collected_at=now - timedelta(hours=1), used_bytes=5,
                storage_endpoint_id=endpoint_id, s3_account_id=bulk_accounts[0].id,
            ),
            QuotaUsageHourly(
                hour_ts=now.replace(minute=0), collected_at=now - timedelta(hours=3), used_bytes=7,
                storage_endpoint_id=endpoint_id, s3_user_id=bulk_users[0].id,
            ),
            CostStorageDaily(
                day=now.date() - timedelta(days=1), total_bytes=1024**3,
                storage_endpoint_id=endpoint_id, s3_account_id=bulk_accounts[1].id,
            ),
        ])
        db_session.commit()
        # The growth itself refreshes expired ORM instances; only the measured
        # report call belongs to the query budget.
        statements.clear()

        after = report()
        after_count = len(statements)
    finally:
        event.remove(bind, "before_cursor_execute", capture_selects)

    # One onboarding read, one usage read and one read per cost series per
    # allocation: the query count does not grow with the resource inventory.
    assert after_count == before_count
    assert before.allocations[0].usage.state == "missing"
    row = after.allocations[0]
    assert row.usage.total_resources == 42 and row.usage.observed_resources == 2
    assert row.usage.used_bytes == 12
    assert row.cost_expected_resource_days == 42 * 3
    assert row.cost_storage_resource_days == 1


def test_scoped_alerts_and_audit_follow_effective_delegation(client, db_session, orgs):
    a, b, _, alloc_a, alloc_b, account, foreign, _, delegate, provider, member, other, group, _ = orgs
    delegate.quota_alerts_enabled = member.quota_alerts_enabled = other.quota_alerts_enabled = True
    provider.quota_alerts_enabled = provider.quota_alerts_global_watch = True
    db_session.add(UserUiGroup(group_id=group.id, user_id=member.id))
    db_session.delete(db_session.get(UserOrganizationAdminGrant, (b.id, delegate.id)))
    alloc_a.reconciliation_required = True
    alloc_b.reconciliation_required = True
    db_session.commit()
    settings = load_app_settings_for_db(db_session)
    settings.general.quota_alerts_enabled = True
    save_app_settings_for_db(db_session, settings)
    monitor = OrganizationAllocationAlertService(db_session)
    assert monitor.run() == 7
    assert monitor.run() == 0
    _session(client, db_session, delegate)
    notifications = client.get("/api/users/me/notifications").json()["items"]
    assert {row["payload"]["organization_id"] for row in notifications} == {a.id}
    assert {row["payload"]["outcome"] for row in notifications} == {"capacity", "drift"}
    _session(client, db_session, other)
    assert client.get("/api/users/me/notifications").json()["items"] == []
    _session(client, db_session, provider)
    assert {row["payload"]["organization_id"] for row in client.get("/api/users/me/notifications").json()["items"]} == {a.id, b.id}

    for org, allocation in ((a, alloc_a), (b, alloc_b)):
        AuditService(db_session).record_action(
            user=provider, scope="admin", action="allocation_quota", entity_type="organization", entity_id=str(org.id),
            organization_id=org.id, status="partial",
            metadata={"allocation_id": allocation.id, "previous_bytes": 100, "target_bytes": 125,
                      "outcome": "uncertain", "internal_only": "omit from delegate response"},
        )
    headers = _session(client, db_session, delegate)
    url = f"/api/organizations/{a.id}"
    result = client.get(f"{url}/audit?outcome=partial&allocation_id={alloc_a.id}").json()
    assert len(result) == 1
    assert result[0]["previous_bytes"] == "100" and result[0]["allocation_id"] == alloc_a.id
    assert "internal_only" not in result[0]
    assert client.get(f"/api/organizations/{b.id}/audit").status_code == 404
    assert client.get(f"{url}/audit?outcome=success").json() == []
    link = {"manager_role": "account_administrator", "portal_role": None, "browser_mode": None}
    path = f"{url}/allocations/{alloc_a.id}/resources/account/{account.id}"
    assert client.put(f"{path}/grants/group/{group.id}", headers=headers, json=link).status_code == 204
    rows = client.get(f"{url}/access-audit").json()["items"]
    assert len(rows) == 1 and rows[0]["principal"]["id"] == member.id
    assert rows[0]["rights"][0]["sources"][0]["group_id"] == group.id
    assert client.get(f"{url}/access-audit?user_id={other.id}").json()["items"] == []
    assert client.get(f"{url}/access-audit?scope=rgw_account&target_id={foreign.id}").json()["items"] == []
    db_session.delete(db_session.get(UserOrganizationAdminGrant, (a.id, delegate.id)))
    db_session.commit()
    assert client.get("/api/users/me/notifications").json()["items"] == []


def test_delegated_summary_and_inventory_query_counts_stay_constant_as_the_organization_grows(db_session, orgs):
    (
        _a, _b, _c, _alloc_a, _alloc_b, _account_a, _account_b, rgw_user,
        delegate, _provider, _member, _other, _admin_group, _protected_group,
    ) = orgs
    small = Organization(name="Small org")
    large = Organization(name="Large org")
    db_session.add_all([small, large])
    db_session.flush()
    db_session.add_all([
        UserOrganizationAdminGrant(organization_id=small.id, user_id=delegate.id),
        UserOrganizationAdminGrant(organization_id=large.id, user_id=delegate.id),
    ])
    small_members = [User(email="small-member@example.test", role="ui_user", organization_id=small.id)]
    large_members = [
        User(email=f"large-member-{index}@example.test", role="ui_user", organization_id=large.id)
        for index in range(25)
    ]
    db_session.add_all(small_members + large_members)
    db_session.flush()
    small_groups = [UiGroup(name="Small group", organization_id=small.id)]
    large_groups = [
        UiGroup(name=f"Large group {index}", organization_id=large.id) for index in range(8)
    ]
    db_session.add_all(small_groups + large_groups)
    db_session.flush()
    db_session.add_all([
        UserUiGroup(user_id=small_members[0].id, group_id=small_groups[0].id),
        UserUiGroup(user_id=large_members[0].id, group_id=large_groups[0].id),
        UserUiGroup(user_id=large_members[1].id, group_id=large_groups[1].id),
    ])
    db_session.add(UiAsset(
        owner_user_id=large_members[0].id,
        asset_kind="avatar",
        source="uploaded",
        content=b"\x89PNG\r\n\x1a\n",
        content_type="image/png",
        updated_at=utcnow(),
    ))
    # Provider-managed members: a direct grant on the small organization and
    # an inherited group grant on the large one. The protected large group
    # mirrors the fixture's provider browser access.
    db_session.add_all([
        UserOrganizationAdminGrant(organization_id=small.id, user_id=small_members[0].id),
        UiGroupOrganizationAdminGrant(organization_id=large.id, group_id=large_groups[0].id),
        UiGroupS3User(
            group_id=large_groups[1].id, s3_user_id=rgw_user.id,
            manager_access=True, browser_mode="shared_key",
        ),
    ])
    db_session.commit()

    service = OrganizationDelegationService(db_session, delegate.id)

    def with_query_count(call):
        statements: list[str] = []

        def capture_selects(_conn, _cursor, statement, *_args):
            if statement.startswith("SELECT"):
                statements.append(statement)

        bind = db_session.get_bind()
        event.listen(bind, "before_cursor_execute", capture_selects)
        try:
            result = call()
        finally:
            event.remove(bind, "before_cursor_execute", capture_selects)
        return len(statements), result

    # The detail is a space summary: aggregate counts instead of member and
    # group rows, and a query count that does not grow with their number.
    small_detail_count, small_detail = with_query_count(lambda: service.detail(small.id))
    large_detail_count, large_detail = with_query_count(lambda: service.detail(large.id))
    assert small_detail.user_count == 1 and small_detail.group_count == 1
    assert large_detail.user_count == 25 and large_detail.group_count == 8
    assert small_detail.active_user_count == 1 and large_detail.active_user_count == 25
    assert small_detail.membership_count == 1 and large_detail.membership_count == 2
    assert small_detail_count == large_detail_count

    small_member_count, small_member_page = with_query_count(
        lambda: service.members(small.id, DelegatedMemberListingRequest(page_size=200))
    )
    large_member_count, large_member_page = with_query_count(
        lambda: service.members(large.id, DelegatedMemberListingRequest(page_size=200))
    )
    assert small_member_page.total == 1 and large_member_page.total == 25
    assert small_member_count == large_member_count

    small_group_count, small_group_page = with_query_count(
        lambda: service.groups(small.id, DelegatedGroupListingRequest(page_size=200))
    )
    large_group_count, large_group_page = with_query_count(
        lambda: service.groups(large.id, DelegatedGroupListingRequest(page_size=200))
    )
    assert small_group_page.total == 1 and large_group_page.total == 8
    assert small_group_count == large_group_count

    # The batched resolutions match the per-user semantics.
    small_admin = small_member_page.items[0]
    assert small_admin.can_disable is False
    assert small_group_page.items[0].membership_editable is True
    assert [row.id for row in small_group_page.items[0].members] == [small_admin.id]

    large_by_id = {row.id: row for row in large_member_page.items}
    inherited_admin = large_by_id[large_members[0].id]
    assert inherited_admin.can_disable is False
    assert inherited_admin.avatar is not None and inherited_admin.avatar.source == "uploaded"
    assert large_by_id[large_members[1].id].can_disable is True
    assert all(row.can_disable for row in large_member_page.items[2:])
    protected_group = next(group for group in large_group_page.items if group.id == large_groups[1].id)
    assert protected_group.membership_editable is False
    assert [row.id for row in protected_group.members] == [large_members[1].id]


def test_delegated_detail_reports_counts_without_inventory_rows(client, db_session, orgs):
    a, _b, _c, _alloc_a, _alloc_b, _account_a, _account_b, _rgw_user, delegate = orgs[:9]
    headers = _session(client, db_session, delegate)
    detail = client.get(f"/api/organizations/{a.id}", headers=headers).json()
    assert "users" not in detail and "groups" not in detail
    assert detail["user_count"] == 1 and detail["active_user_count"] == 1
    assert detail["group_count"] == 2 and detail["membership_count"] == 0
    assert [row["id"] for row in detail["allocations"]] == [_alloc_a.id]


def test_delegated_member_inventory_paginates_searches_and_scopes(client, db_session, orgs):
    a, b, _c, _alloc_a, _alloc_b, _account_a, _account_b, _rgw_user, delegate, _provider, member, other = orgs[:12]
    headers = _session(client, db_session, delegate)
    base = f"/api/organizations/{a.id}"
    db_session.add_all([
        User(email="zeta@example.test", full_name="Zeta Alpha", role="ui_user", organization_id=a.id),
        User(email="alpha@example.test", full_name="Alpha Beta", role="ui_user", organization_id=a.id),
        User(email="mid@example.test", full_name=None, role="ui_user", organization_id=a.id, is_active=False),
    ])
    db_session.commit()

    page_one = client.get(f"{base}/users", params={"page": 1, "page_size": 2}, headers=headers).json()
    assert page_one["total"] == 4 and page_one["page"] == 1 and page_one["page_size"] == 2
    assert page_one["has_next"] is True
    assert [row["email"] for row in page_one["items"]] == ["alpha@example.test", "member@example.test"]
    page_two = client.get(f"{base}/users", params={"page": 2, "page_size": 2}, headers=headers).json()
    assert [row["email"] for row in page_two["items"]] == ["mid@example.test", "zeta@example.test"]
    assert page_two["has_next"] is False

    by_name = client.get(f"{base}/users", params={"sort_by": "name", "sort_dir": "desc"}, headers=headers).json()
    # "name" is the display name: full name when present, email otherwise.
    assert [row["name"] for row in by_name["items"]] == [
        "Zeta Alpha", "mid@example.test", "member@example.test", "Alpha Beta",
    ]

    search = client.get(f"{base}/users", params={"search": "ALPHA"}, headers=headers).json()
    assert {row["email"] for row in search["items"]} == {"alpha@example.test", "zeta@example.test"}
    email_search = client.get(f"{base}/users", params={"search": "member@"}, headers=headers).json()
    assert [row["email"] for row in email_search["items"]] == ["member@example.test"]

    inactive = next(row for row in page_two["items"] if row["email"] == "mid@example.test")
    assert inactive["is_active"] is False and inactive["can_disable"] is False
    assert inactive["invitation"] is None

    # One member row keeps the delegated detail view alive across pages.
    single = client.get(f"{base}/users/{member.id}", headers=headers).json()
    assert single["email"] == "member@example.test" and single["can_disable"] is True
    # Members of another organization stay invisible, including by id.
    assert client.get(f"{base}/users/{other.id}", headers=headers).status_code == 404
    foreign = client.get(f"/api/organizations/{b.id}/users", headers=headers).json()
    assert [row["email"] for row in foreign["items"]] == ["foreign@example.test"]


def test_delegated_group_inventory_paginates_and_resolves_member_names(client, db_session, orgs):
    a, _b, _c, _alloc_a, _alloc_b, _account_a, _account_b, _rgw_user, delegate, _provider, member = orgs[:11]
    delegated_group, protected_group = orgs[12], orgs[13]
    headers = _session(client, db_session, delegate)
    base = f"/api/organizations/{a.id}"
    open_group = UiGroup(name="Research readers", organization_id=a.id, description="Reading list")
    named = User(email="named@example.test", full_name="Named Member", role="ui_user", organization_id=a.id)
    db_session.add_all([open_group, named])
    db_session.flush()
    db_session.add_all([
        UserUiGroup(user_id=member.id, group_id=open_group.id),
        UserUiGroup(user_id=member.id, group_id=delegated_group.id),
        UserUiGroup(user_id=named.id, group_id=open_group.id),
        UiGroup(name="System managed", organization_id=a.id, system_key="test-managed-group"),
    ])
    db_session.commit()

    first = client.get(f"{base}/groups", params={"page": 1, "page_size": 2}, headers=headers).json()
    assert first["total"] == 3 and first["has_next"] is True
    assert [row["name"] for row in first["items"]] == ["Research delegates", "Research provider access"]
    second = client.get(f"{base}/groups", params={"page": 2, "page_size": 2}, headers=headers).json()
    assert [row["name"] for row in second["items"]] == ["Research readers"]
    assert second["has_next"] is False

    everything = client.get(f"{base}/groups", headers=headers).json()
    groups_by_name = {row["name"]: row for row in everything["items"]}
    readers = groups_by_name["Research readers"]
    # Member identities resolve server side: full name when present, email otherwise.
    assert {row["name"] for row in readers["members"]} == {"Named Member", "member@example.test"}
    assert readers["membership_editable"] is True
    # The fixture's admin-granted and browser-access groups stay provider-managed.
    assert groups_by_name["Research delegates"]["membership_editable"] is False
    assert groups_by_name["Research provider access"]["membership_editable"] is False

    search = client.get(f"{base}/groups", params={"search": "reading"}, headers=headers).json()
    assert [row["name"] for row in search["items"]] == ["Research readers"]


def test_delegated_member_rename_and_open_invitation_email_correction(
    client, db_session, orgs, smtp_outbox, monkeypatch,
):
    a, _b, _c, _alloc_a, _alloc_b, _account_a, _account_b, _rgw_user, delegate = orgs[:9]
    headers = _session(client, db_session, delegate)
    base = f"/api/organizations/{a.id}"
    invited = client.post(f"{base}/users/invitations", headers=headers, json={
        "email": "Typo@Example.com", "full_name": "Typo Member",
    })
    assert invited.status_code == 201, invited.json()
    member_id = invited.json()["id"]
    assert invited.json()["email"] == "typo@example.com"
    assert invited.json()["invitation"]["state"] == "pending"
    assert invited.json()["can_update"] is True and invited.json()["can_enable"] is False
    old_token = _invitation_token(smtp_outbox[-1])

    renamed = client.put(f"{base}/users/{member_id}", headers=headers, json={"full_name": "Renamed Member"})
    assert renamed.status_code == 200, renamed.json()
    assert renamed.json()["name"] == "Renamed Member" and renamed.json()["full_name"] == "Renamed Member"
    # A rename leaves the open invitation untouched: the same link still works.
    assert renamed.json()["invitation"]["state"] == "pending"
    assert len(smtp_outbox) == 1
    taken = client.post(f"{base}/users/invitations", headers=headers, json={"email": "taken@example.com"})
    assert taken.status_code == 201, taken.json()
    duplicate = client.put(f"{base}/users/{member_id}", headers=headers, json={"email": "taken@example.com"})
    assert duplicate.status_code == 409
    assert client.get(f"{base}/users/{member_id}", headers=headers).json()["email"] == "typo@example.com"

    def reject_delivery(*_args, **_kwargs):
        raise ConnectionRefusedError()

    with monkeypatch.context() as smtp:
        smtp.setattr(SMTPMailer, "send", reject_delivery)
        corrected = client.put(f"{base}/users/{member_id}", headers=headers, json={
            "email": "FIXED@example.com",
        })
    assert corrected.status_code == 200, corrected.json()
    assert corrected.json()["email"] == "fixed@example.com"
    assert corrected.json()["invitation"]["state"] == "pending"
    assert corrected.json()["invitation"]["delivery"] == "failed"
    assert corrected.json()["invitation"]["can_resend"] is True

    resent = client.post(f"{base}/users/{member_id}/invitation/resend", headers=headers)
    assert resent.status_code == 200, resent.json()
    assert smtp_outbox[-1][0] == ["fixed@example.com"]
    new_token = _invitation_token(smtp_outbox[-1])
    persisted = db_session.get(UiUserInvitation, member_id, populate_existing=True)
    assert persisted.email == "fixed@example.com" and persisted.token_digest is not None

    # The retired address link stops working; the corrected one activates.
    clear_ui_client(client)
    stale = _accept_invitation(client, old_token)
    assert stale.status_code == 404 and stale.json()["detail"]["code"] == "invitation_unavailable"
    assert _accept_invitation(client, new_token).status_code == 204

    # Once the identity is established, only the display name stays editable.
    headers = _session(client, db_session, delegate)
    renamed_again = client.put(f"{base}/users/{member_id}", headers=headers, json={"full_name": "Established Member"})
    assert renamed_again.status_code == 200 and renamed_again.json()["name"] == "Established Member"
    locked = client.put(f"{base}/users/{member_id}", headers=headers, json={"email": "again@example.com"})
    assert locked.status_code == 409
    cleared = client.put(f"{base}/users/{member_id}", headers=headers, json={"full_name": None})
    assert cleared.status_code == 200 and cleared.json()["name"] == "fixed@example.com"


def test_delegated_member_reenable_requires_a_delegated_disable(client, db_session, orgs, monkeypatch):
    a, _b, _c, _alloc_a, _alloc_b, _account_a, _account_b, _rgw_user, delegate, provider, member = orgs[:11]
    legacy = User(email="legacy@example.test", role="ui_user", organization_id=a.id, is_active=False)
    db_session.add(legacy)
    db_session.commit()
    headers = _session(client, db_session, delegate)
    base = f"/api/organizations/{a.id}"
    rows = {row["email"]: row for row in client.get(f"{base}/users", headers=headers).json()["items"]}
    # A deactivation reason that delegation never established stays with the provider.
    assert rows["legacy@example.test"]["can_enable"] is False
    assert rows["legacy@example.test"]["can_update"] is True
    assert client.post(f"{base}/users/{legacy.id}/enable", headers=headers, json={"confirmed": True}).status_code == 409

    monkeypatch.delitem(app.dependency_overrides, get_current_ui_admin)
    provider_headers = _session(client, db_session, provider)
    assert client.patch(f"/api/admin/users/{member.id}", headers=provider_headers, json={"is_active": False}).status_code == 200
    headers = _session(client, db_session, delegate)
    rows = {row["email"]: row for row in client.get(f"{base}/users", headers=headers).json()["items"]}
    assert rows["member@example.test"]["can_enable"] is False
    assert client.post(f"{base}/users/{member.id}/disable", headers=headers, json={"confirmed": True}).status_code == 409
    assert client.post(f"{base}/users/{member.id}/enable", headers=headers, json={"confirmed": True}).status_code == 409

    created = client.post(f"{base}/users", headers=headers, json={
        "email": "joiner@example.com", "full_name": "Joiner", "password": INVITATION_PASSWORD,
    })
    assert created.status_code == 201, created.json()
    joiner_id = created.json()["id"]
    disabled = client.post(f"{base}/users/{joiner_id}/disable", headers=headers, json={"confirmed": True})
    assert disabled.status_code == 200 and disabled.json()["can_enable"] is True
    enabled = client.post(f"{base}/users/{joiner_id}/enable", headers=headers, json={"confirmed": True})
    assert enabled.status_code == 200 and enabled.json()["is_active"] is True and enabled.json()["can_enable"] is False
    assert client.post(f"{base}/users/{joiner_id}/enable", headers=headers, json={"confirmed": True}).status_code == 409

    assert client.post(f"{base}/users/{joiner_id}/disable", headers=headers, json={"confirmed": True}).status_code == 200
    # A provider touch after the delegated disable refreshes the trail and re-locks the member.
    provider_headers = _session(client, db_session, provider)
    assert client.patch(
        f"/api/admin/users/{joiner_id}", headers=provider_headers, json={"full_name": "Renamed by provider"},
    ).status_code == 200
    headers = _session(client, db_session, delegate)
    assert client.post(f"{base}/users/{joiner_id}/enable", headers=headers, json={"confirmed": True}).status_code == 409
    # A repeat disable must not create new provenance for an already-inactive member.
    assert client.post(f"{base}/users/{joiner_id}/disable", headers=headers, json={"confirmed": True}).status_code == 409
    assert client.post(f"{base}/users/{joiner_id}/enable", headers=headers, json={"confirmed": True}).status_code == 409


def test_concurrent_delegated_disables_create_one_version_bound_audit(db_session, orgs):
    a, _, _, _, _, _, _, _, delegate, _, member, *_ = orgs
    member.hashed_password = "local-credential"
    db_session.commit()
    organization_id, actor_id, user_id = a.id, delegate.id, member.id
    bind = db_session.get_bind()
    start = Barrier(2, timeout=10)

    def disable():
        with Session(bind=bind, autoflush=False) as db:
            start.wait()
            try:
                return OrganizationDelegationService(db, actor_id).set_member_active(
                    organization_id, user_id, active=False,
                )
            except ResourceConflictError:
                return None

    db_session.rollback()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: disable(), range(2)))
    assert [row.can_enable for row in results if row is not None] == [True]
    audit = db_session.scalars(select(AuditLog).where(AuditLog.action == "organization_member_disable")).one()
    user = db_session.get(User, user_id, populate_existing=True)
    assert audit.audit_metadata["auth_version"] == user.auth_version
    assert audit.organization_id == organization_id

    # The audit remains the latest but a later credential invalidation supersedes its proof.
    AuthSessionService(db_session).revoke_all_for_user(user, "test_credential_invalidation")
    service = OrganizationDelegationService(db_session, actor_id)
    assert not service.member(organization_id, user_id).can_enable
    with pytest.raises(ResourceConflictError, match="The provider manages the status"):
        service.set_member_active(organization_id, user_id, active=True)


def test_delegated_member_status_guards(client, db_session, orgs, smtp_outbox, monkeypatch):
    a, _b, _c, _alloc_a, _alloc_b, _account_a, _account_b, _rgw_user, delegate, provider = orgs[:10]
    other = orgs[11]
    headers = _session(client, db_session, delegate)
    base = f"/api/organizations/{a.id}"
    invited = client.post(f"{base}/users/invitations", headers=headers, json={"email": "pending@example.com"})
    assert invited.status_code == 201, invited.json()
    pending_id = invited.json()["id"]
    # Neither a pending nor a revoked invitation is a real deactivation.
    assert client.post(f"{base}/users/{pending_id}/disable", headers=headers, json={"confirmed": True}).status_code == 409
    revoked = client.post(f"{base}/users/{pending_id}/invitation/revoke", headers=headers, json={"confirmed": True})
    assert revoked.status_code == 200
    assert client.post(f"{base}/users/{pending_id}/disable", headers=headers, json={"confirmed": True}).status_code == 409
    assert client.post(f"{base}/users/{pending_id}/enable", headers=headers, json={"confirmed": True}).status_code == 409

    # Foreign-organization members stay invisible for identity and status writes.
    assert client.put(f"{base}/users/{other.id}", headers=headers, json={"full_name": "Nope"}).status_code == 404
    assert client.post(f"{base}/users/{other.id}/enable", headers=headers, json={"confirmed": True}).status_code == 404

    # Organization administrators stay provider-managed, active or not.
    admin_member = User(email="admin.member@example.test", role="ui_user", organization_id=a.id)
    db_session.add(admin_member)
    db_session.flush()
    db_session.add(UserOrganizationAdminGrant(organization_id=a.id, user_id=admin_member.id))
    db_session.commit()
    headers = _session(client, db_session, delegate)
    rows = {row["id"]: row for row in client.get(f"{base}/users", headers=headers).json()["items"]}
    assert rows[admin_member.id]["can_update"] is False and rows[admin_member.id]["can_disable"] is False
    assert client.put(f"{base}/users/{admin_member.id}", headers=headers, json={"full_name": "Nope"}).status_code == 409
    assert client.post(f"{base}/users/{admin_member.id}/disable", headers=headers, json={"confirmed": True}).status_code == 409
    monkeypatch.delitem(app.dependency_overrides, get_current_ui_admin)
    provider_headers = _session(client, db_session, provider)
    assert client.patch(f"/api/admin/users/{admin_member.id}", headers=provider_headers, json={"is_active": False}).status_code == 200
    headers = _session(client, db_session, delegate)
    rows = {row["id"]: row for row in client.get(f"{base}/users", headers=headers).json()["items"]}
    assert rows[admin_member.id]["can_enable"] is False
    assert client.post(f"{base}/users/{admin_member.id}/enable", headers=headers, json={"confirmed": True}).status_code == 409


def test_delegated_group_grant_inventory_matches_resource_writes(client, db_session, orgs):
    a, b, _c, alloc_a, _alloc_b, account_a, _account_b, rgw_user, delegate = orgs[:9]
    protected_group = orgs[13]
    headers = _session(client, db_session, delegate)
    base = f"/api/organizations/{a.id}"
    created = client.post(f"{base}/groups", headers=headers, json={"name": "Storage readers"})
    assert created.status_code == 201, created.json()
    group_id = created.json()["id"]
    account_path = f"{base}/allocations/{alloc_a.id}/resources/account/{account_a.id}"
    user_path = f"{base}/allocations/{alloc_a.id}/resources/s3_user/{rgw_user.id}"
    assert client.get(f"{base}/groups/{group_id}/grants", headers=headers).json() == []
    assert client.put(
        f"{account_path}/grants/group/{group_id}", headers=headers,
        json={"manager_role": "account_administrator", "portal_role": None, "browser_mode": None},
    ).status_code == 204
    assert client.put(
        f"{user_path}/grants/group/{group_id}", headers=headers,
        json={"manager_access": True, "browser_mode": None},
    ).status_code == 204
    inventory = client.get(f"{base}/groups/{group_id}/grants", headers=headers).json()
    assert {(row["resource_kind"], row["resource_id"]) for row in inventory} == {
        ("account", account_a.id), ("s3_user", rgw_user.id),
    }
    by_kind = {row["resource_kind"]: row for row in inventory}
    assert by_kind["account"]["manager_role"] == "account_administrator"
    assert by_kind["account"]["provider_managed"] is False
    assert by_kind["s3_user"]["manager_access"] is True
    # The fixture's protected group exposes its browser grant as provider-managed.
    protected_inventory = client.get(f"{base}/groups/{protected_group.id}/grants", headers=headers).json()
    assert protected_inventory == [{
        "resource_kind": "s3_user", "resource_id": rgw_user.id, "resource_name": rgw_user.name,
        "manager_role": None, "manager_access": True, "portal_role": None, "browser_mode": "shared_key",
        "provider_managed": True,
    }]
    assert client.put(
        f"{user_path}/grants/group/{protected_group.id}", headers=headers,
        json={"manager_access": False, "browser_mode": None},
    ).status_code == 409
    # A foreign organization cannot read the inventory of this group.
    assert client.get(f"/api/organizations/{b.id}/groups/{group_id}/grants", headers=headers).status_code == 404

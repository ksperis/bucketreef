# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from uuid import uuid4

from app.db import S3Account, S3User, StorageAllocation, StorageEndpoint, UiGroup, UiGroupS3Account, User
from app.main import app
from app.routers.admin import organizations
from app.routers.admin import users as admin_users
from app.routers.dependencies import get_current_ui_admin
from app.services.s3_account_rgw_context_service import S3AccountRgwContextService
from tests.storage_endpoint_features import persisted_endpoint_features


def test_provider_configures_two_allocations_and_checks_attachment_impact(client, db_session, monkeypatch):
    class FakeRGW:
        def __init__(self, endpoint):
            self.endpoint = endpoint

        def server_release(self):
            return "Ceph Object Gateway (umbrella)"

        def get_user_by_access_key(self, *_args, **_kwargs):
            assert not db_session.in_transaction()
            return {"caps": [{"type": kind, "perm": "*"} for kind in ("users", "accounts", "buckets")]}

        def get_account(self, identifier, **_kwargs):
            return {"id": identifier, "tenant": "", "quota": {"enabled": True, "max_size": 60}}

        def get_user(self, uid, **_kwargs):
            assert uid == "legacy-account-member"
            return {"user_id": uid, "tenant": "", "account_id": "RGW00000000000000001"}

    monkeypatch.setattr(S3AccountRgwContextService, "admin_for_endpoint", staticmethod(FakeRGW))
    monkeypatch.setattr(organizations, "require_admin_sensitive_action", lambda *_: None)
    monkeypatch.setattr(admin_users, "require_admin_interactive_session", lambda *_: None)
    provider = User(email="provider@example.test", role="ui_admin")
    member = User(email="member@example.test", role="ui_user")
    group = UiGroup(name="Legacy group")
    endpoints = [
        StorageEndpoint(
            name=f"Ceph {suffix}", endpoint_url=f"https://{suffix}.example.test", zone_id=suffix,
            features=persisted_endpoint_features('{"features":{"admin":{"enabled":true}}}'),
        ) for suffix in ("a", "b")
    ]
    db_session.add_all([provider, member, group, *endpoints])
    db_session.flush()
    account = S3Account(
        name="Existing account", rgw_account_id="RGW00000000000000001", rgw_user_uid="root",
        storage_endpoint_id=endpoints[0].id,
    )
    db_session.add(account)
    db_session.flush()
    association = UiGroupS3Account(group_id=group.id, account_id=account.id, manager_role="account_administrator")
    db_session.add(association)
    db_session.commit()
    actor_id, group_id, member_id = provider.id, group.id, member.id
    account_id, endpoint_ids, association_id = account.id, [endpoint.id for endpoint in endpoints], association.id
    db_session.rollback()
    monkeypatch.setitem(app.dependency_overrides, get_current_ui_admin, lambda: db_session.get(User, actor_id))

    prefix = "/api/admin/organizations"
    response = client.post(prefix, json={"name": "Research"})
    assert response.status_code == 201, response.json()
    org_id = response.json()["id"]
    org_url = f"{prefix}/{org_id}"
    for endpoint_id in endpoint_ids:
        response = client.post(
            f"{org_url}/allocations", json={"storage_endpoint_id": endpoint_id, "capacity_bytes": 100},
        )
        assert response.status_code == 201, response.json()
    detail = client.get(org_url).json()
    assert len(detail["allocations"]) == 2
    allocation_url = f"{org_url}/allocations/{detail['allocations'][0]['id']}"
    resource_url = f"{allocation_url}/resources/account/{account_id}"
    preview = client.get(f"{resource_url}/preview")
    assert preview.status_code == 200 and preview.json()["blockers"] == [
        "Remove direct and group workspace grants outside the organization.",
    ]
    blocked = client.post(f"{resource_url}/attach", json={"request_id": str(uuid4()), "expected_quota_bytes": 60})
    assert blocked.status_code == 400
    db_session.delete(db_session.get(UiGroupS3Account, association_id))
    legacy = S3User(
        name="Legacy account member", rgw_user_uid="legacy-account-member", storage_endpoint_id=endpoint_ids[1],
        rgw_access_key="test-key", rgw_secret_key="test-secret",
    )
    db_session.add(legacy)
    db_session.commit()
    legacy_id = legacy.id
    assert client.get(f"{resource_url}/preview").json()["blockers"] == [
        "Verify that no standalone RGW User record belongs to this account.",
    ]
    assert client.post(f"{resource_url}/attach", json={
        "request_id": str(uuid4()), "expected_quota_bytes": 60,
    }).status_code == 400
    db_session.delete(db_session.get(S3User, legacy_id))
    db_session.commit()

    assert client.get(f"{resource_url}/preview").json() == {
        "blockers": [], "quota_bytes": "60", "available_bytes": "100",
    }
    attachment = {"request_id": str(uuid4()), "expected_quota_bytes": 60}
    for _ in range(2):
        response = client.post(f"{resource_url}/attach", json=attachment)
        assert response.status_code == 200 and response.json()["state"] == "confirmed", response.json()
    assert client.get(org_url).json()["allocations"][0]["available_bytes"] == "40"
    assert client.delete(allocation_url).status_code == 400
    assert client.delete(org_url).status_code == 400
    assert client.put(allocation_url, json={"capacity_bytes": 59}).status_code == 400
    for target, principal_id in (("user", member_id), ("group", group_id)):
        assert client.get(f"{org_url}/principals/{target}/{principal_id}/preview").json()["blockers"] == []
        assert client.put(f"{org_url}/principals/{target}/{principal_id}").status_code == 204
        assert client.put(f"{org_url}/administrators/{target}/{principal_id}").status_code == 204
    detail = client.get(org_url).json()
    assert [row["id"] for row in detail["user_admins"]] == [member_id]
    assert [row["id"] for row in detail["group_admins"]] == [group_id]
    user_member = next(row for row in detail["users"] if row["id"] == member_id)
    assert user_member["email"] == "member@example.test" and user_member["avatar"]["initials"]
    assert detail["user_admins"][0]["email"] == "member@example.test"
    group_member = next(row for row in detail["groups"] if row["id"] == group_id)
    assert group_member["description"] is None and group_member["avatar"]["initials"] == "LG"
    for path in ("users", "groups", "accounts", "s3-users"):
        matching = client.get(f"/api/admin/{path}?organization_id={org_id}")
        assert matching.status_code == 200, matching.json()
        assert matching.json()["total"] == (0 if path == "s3-users" else 1)
        assert client.get(f"/api/admin/{path}?organization_id=999").json()["total"] == 0


def test_realm_allocations_are_unique_per_organization_per_realm(client, db_session, monkeypatch):
    class FakeRGW:
        def __init__(self, endpoint):
            self.endpoint = endpoint

        def get_user_by_access_key(self, *_args, **_kwargs):
            assert not db_session.in_transaction()
            return {"caps": [{"type": kind, "perm": "*"} for kind in ("users", "accounts", "buckets")]}

    monkeypatch.setattr(S3AccountRgwContextService, "admin_for_endpoint", staticmethod(FakeRGW))
    monkeypatch.setattr(organizations, "require_admin_sensitive_action", lambda *_: None)
    provider = User(email="provider@example.test", role="ui_admin")
    member_endpoints = [
        StorageEndpoint(
            name=f"Ceph z{index}", endpoint_url=f"https://z{index}.example.test", realm_id="realm-one",
            zonegroup_id="group-one", zone_id=f"z{index}",
            features=persisted_endpoint_features('{"features":{"admin":{"enabled":true}}}'),
        ) for index in (1, 2)
    ]
    partial = StorageEndpoint(
        name="Partial", endpoint_url="https://partial.example.test", realm_id="realm-two", zone_id="z9",
        features=persisted_endpoint_features('{"features":{"admin":{"enabled":true}}}'),
    )
    db_session.add_all([provider, *member_endpoints, partial])
    db_session.commit()
    actor_id = provider.id
    z1_id, z2_id, partial_id = (row.id for row in [*member_endpoints, partial])
    db_session.rollback()
    monkeypatch.setitem(app.dependency_overrides, get_current_ui_admin, lambda: db_session.get(User, actor_id))

    prefix = "/api/admin/organizations"
    research = client.post(prefix, json={"name": "Research"})
    assert research.status_code == 201, research.json()
    research_url = f"{prefix}/{research.json()['id']}"
    response = client.post(
        f"{research_url}/allocations", json={"storage_endpoint_id": z1_id, "capacity_bytes": 100},
    )
    assert response.status_code == 201, response.json()
    assert response.json()["scope_kind"] == "realm" and response.json()["scope_key"] == "realm-one"

    duplicate = client.post(
        f"{research_url}/allocations", json={"storage_endpoint_id": z2_id, "capacity_bytes": 100},
    )
    assert duplicate.status_code == 400
    assert "storage scope" in duplicate.json()["detail"]

    other = client.post(prefix, json={"name": "Other"})
    assert other.status_code == 201, other.json()
    allowed = client.post(
        f"{prefix}/{other.json()['id']}/allocations", json={"storage_endpoint_id": z2_id, "capacity_bytes": 100},
    )
    assert allowed.status_code == 201, allowed.json()
    assert allowed.json()["scope_key"] == "realm-one"

    partial_response = client.post(
        f"{research_url}/allocations", json={"storage_endpoint_id": partial_id, "capacity_bytes": 100},
    )
    assert partial_response.status_code == 400
    assert "realm, zonegroup, and zone identities together" in partial_response.json()["detail"]


def test_organization_list_reports_allocation_counts_per_organization(client, db_session, monkeypatch):
    provider = User(email="provider@example.test", role="ui_admin")
    endpoint = StorageEndpoint(
        name="Ceph a", endpoint_url="https://a.example.test", zone_id="a",
        features=persisted_endpoint_features('{"features":{"admin":{"enabled":true}}}'),
    )
    db_session.add_all([provider, endpoint])
    db_session.commit()
    actor_id, endpoint_id = provider.id, endpoint.id
    monkeypatch.setattr(organizations, "require_admin_sensitive_action", lambda *_: None)
    monkeypatch.setitem(app.dependency_overrides, get_current_ui_admin, lambda: db_session.get(User, actor_id))

    prefix = "/api/admin/organizations"
    empty = client.post(prefix, json={"name": "Empty org"})
    assert empty.status_code == 201, empty.json()
    allocated = client.post(prefix, json={"name": "Allocated org"})
    assert allocated.status_code == 201, allocated.json()
    db_session.add(StorageAllocation(
        organization_id=allocated.json()["id"], storage_endpoint_id=endpoint_id, capacity_bytes=100,
        scope_kind="zone", scope_key="a",
    ))
    db_session.commit()

    listing = client.get(prefix)
    assert listing.status_code == 200, listing.json()
    payload = listing.json()
    assert payload["total"] == 2 and payload["page"] == 1 and payload["has_next"] is False
    assert {row["name"]: row["allocation_count"] for row in payload["items"]} == {
        "Allocated org": 1, "Empty org": 0,
    }


def test_organization_list_supports_search_sort_and_pagination(client, db_session, monkeypatch):
    provider = User(email="provider@example.test", role="ui_admin")
    db_session.add(provider)
    db_session.commit()
    actor_id = provider.id
    monkeypatch.setattr(organizations, "require_admin_sensitive_action", lambda *_: None)
    monkeypatch.setitem(app.dependency_overrides, get_current_ui_admin, lambda: db_session.get(User, actor_id))

    prefix = "/api/admin/organizations"
    for name, is_active in (("Zeta", True), ("Beta", True), ("Alpha", False)):
        created = client.post(prefix, json={"name": name, "is_active": is_active})
        assert created.status_code == 201, created.json()

    search = client.get(prefix, params={"search": "Zet"})
    assert search.status_code == 200, search.json()
    assert [row["name"] for row in search.json()["items"]] == ["Zeta"]

    descending = client.get(prefix, params={"sort_by": "name", "sort_dir": "desc"})
    assert descending.status_code == 200, descending.json()
    assert [row["name"] for row in descending.json()["items"]] == ["Zeta", "Beta", "Alpha"]

    active_first = client.get(prefix, params={"sort_by": "is_active", "sort_dir": "desc"})
    assert active_first.status_code == 200, active_first.json()
    assert [row["name"] for row in active_first.json()["items"]] == ["Beta", "Zeta", "Alpha"]

    first_page = client.get(prefix, params={"page": 1, "page_size": 2, "sort_by": "name"})
    assert first_page.status_code == 200, first_page.json()
    first_payload = first_page.json()
    assert [row["name"] for row in first_payload["items"]] == ["Alpha", "Beta"]
    assert first_payload["total"] == 3 and first_payload["has_next"] is True

    second_page = client.get(prefix, params={"page": 2, "page_size": 2, "sort_by": "name"})
    assert second_page.status_code == 200, second_page.json()
    second_payload = second_page.json()
    assert [row["name"] for row in second_payload["items"]] == ["Zeta"]
    assert second_payload["has_next"] is False


def test_organization_options_list_powers_filter_choices(client, db_session, monkeypatch):
    provider = User(email="provider@example.test", role="ui_admin")
    db_session.add(provider)
    db_session.commit()
    actor_id = provider.id
    monkeypatch.setattr(organizations, "require_admin_sensitive_action", lambda *_: None)
    monkeypatch.setitem(app.dependency_overrides, get_current_ui_admin, lambda: db_session.get(User, actor_id))

    prefix = "/api/admin/organizations"
    research = client.post(prefix, json={"name": "Research"})
    assert research.status_code == 201, research.json()
    assert client.post(prefix, json={"name": "Engineering"}).status_code == 201

    options = client.get(f"{prefix}/options", params={"search": "resea"})
    assert options.status_code == 200, options.json()
    payload = options.json()
    assert payload["total"] == 1
    assert [(row["id"], row["name"]) for row in payload["items"]] == [(research.json()["id"], "Research")]


def test_org_governance_requires_a_platform_admin_and_interactive_session(client, monkeypatch):
    assert client.post("/api/admin/organizations", json={"name": "Research"}).status_code in (401, 403)
    monkeypatch.setitem(
        app.dependency_overrides, get_current_ui_admin, lambda: User(email="member@example.test", role="ui_user"),
    )
    assert client.get("/api/admin/organizations").status_code == 403


def test_allocation_quantities_round_trip_as_exact_decimal_strings(client, db_session, monkeypatch):
    """Byte quantities survive JSON, edits and the attach precondition exactly.

    The values above 2**53 are the regression target: a JavaScript ``number``
    would round them, so the API carries exact decimal strings while Python
    keeps the integer quantities.
    """
    class FakeRGW:
        max_size = 2**53 + 1

        def __init__(self, endpoint):
            self.endpoint = endpoint

        def server_release(self):
            return "Ceph Object Gateway (umbrella)"

        def get_user_by_access_key(self, *_args, **_kwargs):
            assert not db_session.in_transaction()
            return {"caps": [{"type": kind, "perm": "*"} for kind in ("users", "accounts", "buckets")]}

        def get_account(self, identifier, **_kwargs):
            return {"id": identifier, "tenant": "", "quota": {"enabled": True, "max_size": FakeRGW.max_size}}

    monkeypatch.setattr(S3AccountRgwContextService, "admin_for_endpoint", staticmethod(FakeRGW))
    monkeypatch.setattr(organizations, "require_admin_sensitive_action", lambda *_: None)
    provider = User(email="provider@example.test", role="ui_admin")
    endpoint = StorageEndpoint(
        name="Ceph a", endpoint_url="https://a.example.test", zone_id="a",
        features=persisted_endpoint_features('{"features":{"admin":{"enabled":true}}}'),
    )
    db_session.add_all([provider, endpoint])
    db_session.flush()
    account = S3Account(
        name="Exact account", rgw_account_id="RGW00000000000000001", rgw_user_uid="root",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(account)
    db_session.commit()
    actor_id, endpoint_id, account_id = provider.id, endpoint.id, account.id
    db_session.rollback()
    monkeypatch.setitem(app.dependency_overrides, get_current_ui_admin, lambda: db_session.get(User, actor_id))

    prefix = "/api/admin/organizations"
    org_id = client.post(prefix, json={"name": "Exact"}).json()["id"]
    org_url = f"{prefix}/{org_id}"
    allocations_url = f"{org_url}/allocations"

    # The canonical JSON form is a decimal string; the SQL BIGINT bound passes.
    created = client.post(
        allocations_url, json={"storage_endpoint_id": endpoint_id, "capacity_bytes": "9223372036854775807"},
    )
    assert created.status_code == 201, created.json()
    assert created.json()["capacity_bytes"] == "9223372036854775807"
    assert created.json()["assigned_bytes"] == "0" and created.json()["reserved_bytes"] == "0"
    assert created.json()["available_bytes"] == "9223372036854775807"
    allocation_url = f"{allocations_url}/{created.json()['id']}"

    # Exact integers remain accepted on input; non-canonical forms are rejected.
    for payload in (
        {"capacity_bytes": "0"}, {"capacity_bytes": "-1"}, {"capacity_bytes": "abc"},
        {"capacity_bytes": "1.5"}, {"capacity_bytes": "9223372036854775808"},
        {"capacity_bytes": 1.5}, {"capacity_bytes": True},
    ):
        assert client.put(allocation_url, json=payload).status_code == 422, payload

    resized = client.put(allocation_url, json={"capacity_bytes": 2**53 + 1})
    assert resized.status_code == 200, resized.json()
    assert resized.json()["capacity_bytes"] == "9007199254740993"

    resource_url = f"{allocation_url}/resources/account/{account_id}"
    preview = client.get(f"{resource_url}/preview").json()
    assert preview == {"blockers": [], "quota_bytes": "9007199254740993", "available_bytes": "9007199254740993"}

    # The precondition carries the exact stored quantity: once the native quota
    # drifts, the stale preview value is refused instead of rounding through.
    monkeypatch.setattr(FakeRGW, "max_size", 2**53)
    stale = client.post(
        f"{resource_url}/attach", json={"request_id": str(uuid4()), "expected_quota_bytes": "9007199254740993"},
    )
    assert stale.status_code == 400 and "native quota changed" in stale.json()["detail"]

    attached = client.post(
        f"{resource_url}/attach", json={"request_id": str(uuid4()), "expected_quota_bytes": "9007199254740992"},
    )
    assert attached.status_code == 200 and attached.json()["state"] == "confirmed", attached.json()
    assert attached.json()["target_bytes"] == "9007199254740992"
    assert attached.json()["reserved_bytes"] == "0"

    allocation = client.get(org_url).json()["allocations"][0]
    assert allocation["assigned_bytes"] == "9007199254740992"
    assert allocation["available_bytes"] == str(2**53 + 1 - 2**53)
    assert allocation["resources"][0]["quota_bytes"] == "9007199254740992"

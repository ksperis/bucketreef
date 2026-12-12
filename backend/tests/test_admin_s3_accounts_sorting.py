# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import pytest
import sqlalchemy as sa

from app.services import app_settings_service
from app.services.app_settings_service import enable_onboarding_features
from app.db import S3Account, UiGroup, UiGroupS3Account, User, UserS3Account
from app.core.domain_enums import ManagerAccountRole, PortalAccountRole, UserRole
from app.core.domain_errors import CompensationFailureError
from app.main import app
from app.routers.admin import s3_accounts as s3_accounts_router
from app.services.s3_account_metrics_service import S3AccountMetricsService
from app.services.s3_account_rgw_context_service import S3AccountRgwContextService
from app.services.tags_service import TagsService
from tests.s3_account_factory import make_s3_account


def _seed_account(
    db_session,
    *,
    name: str,
    rgw_account_id: str | None,
    description: str | None = None,
) -> S3Account:
    row = make_s3_account(
        db_session,
        name=name,
        description=description,
        rgw_account_id=rgw_account_id,
        rgw_user_uid=f"{rgw_account_id.lower()}-admin",
        rgw_access_key=f"AK-{name}",
        rgw_secret_key="SECRET",
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def test_admin_accounts_default_sort_is_name_case_insensitive(client, db_session):
    _seed_account(db_session, name="Zulu", rgw_account_id="RGW-SORT-A")
    _seed_account(db_session, name="alpha", rgw_account_id="RGW-SORT-B")
    _seed_account(db_session, name="Beta", rgw_account_id="RGW-SORT-C")

    response = client.get("/api/admin/accounts")
    assert response.status_code == 200, response.text
    payload = response.json()

    assert [item["name"] for item in payload["items"]] == ["alpha", "Beta", "Zulu"]
    assert all("is_s3_user" not in item for item in payload["items"])


def test_disabled_managed_accounts_keep_reads_and_block_direct_management(client, db_session):
    settings = app_settings_service.load_app_settings_for_db(db_session)
    settings.general.managed_rgw_accounts_enabled = False
    app_settings_service.save_app_settings_for_db(db_session, settings)

    listing = client.get("/api/admin/accounts")
    deletion = client.delete("/api/admin/accounts/999999")

    assert listing.status_code == 200, listing.text
    assert deletion.status_code == 403
    assert deletion.json()["detail"] == "Managed RGW Accounts feature is disabled"


def test_admin_account_error_status_does_not_depend_on_message_text(client):
    class FakeService:
        def get_account_detail(self, account_id, *, include_usage=False):
            raise ValueError("Upstream account metadata was not found in a valid format")

    dependency = s3_accounts_router.get_admin_account_query_service
    previous_service = app.dependency_overrides.get(dependency)
    app.dependency_overrides[dependency] = FakeService
    try:
        response = client.get("/api/admin/accounts/999999")
    finally:
        if previous_service is None:
            app.dependency_overrides.pop(dependency, None)
        else:
            app.dependency_overrides[dependency] = previous_service

    assert response.status_code == 400, response.text


def test_admin_account_missing_resource_is_not_found(client):
    response = client.get("/api/admin/accounts/999999")

    assert response.status_code == 404, response.text


def test_admin_account_delete_maps_compensation_failure_to_bad_gateway(client):
    class FakeService:
        def delete_account(self, account_id, *, delete_rgw=False):
            raise CompensationFailureError(
                "Unable to delete S3 account. RGW account state could not be verified after root-user deletion."
            )

    dependency = s3_accounts_router.get_admin_accounts_service
    previous_service = app.dependency_overrides.get(dependency)
    app.dependency_overrides[dependency] = FakeService
    try:
        response = client.delete("/api/admin/accounts/7?delete_rgw=true")
    finally:
        if previous_service is None:
            app.dependency_overrides.pop(dependency, None)
        else:
            app.dependency_overrides[dependency] = previous_service

    assert response.status_code == 502, response.text
    assert response.json() == {
        "detail": (
            "Unable to delete S3 account. RGW account state could not be verified "
            "after root-user deletion."
        )
    }


def test_admin_accounts_sort_by_name_desc_is_case_insensitive(client, db_session):
    _seed_account(db_session, name="same", rgw_account_id="RGW-SAME-01")
    _seed_account(db_session, name="Same", rgw_account_id="RGW-SAME-02")
    _seed_account(db_session, name="alpha", rgw_account_id="RGW-SAME-03")

    response = client.get("/api/admin/accounts?sort_by=name&sort_dir=desc")
    assert response.status_code == 200, response.text
    payload = response.json()

    names = [item["name"] for item in payload["items"]]
    assert names == ["same", "Same", "alpha"]


def test_admin_accounts_non_name_sort_keeps_behavior_with_stable_id_tiebreak(client, db_session):
    case_1 = _seed_account(db_session, name="case-1", rgw_account_id="RGWCASE")
    case_2 = _seed_account(db_session, name="case-2", rgw_account_id="rgwcase")
    _seed_account(db_session, name="higher", rgw_account_id="RGWZZZ")

    response = client.get("/api/admin/accounts?sort_by=rgw_account_id&sort_dir=desc")
    assert response.status_code == 200, response.text
    payload = response.json()

    ids = [item["id"] for item in payload["items"]]
    names = [item["name"] for item in payload["items"]]
    assert names[0] == "higher"
    assert ids.index(case_2.id) < ids.index(case_1.id)


@pytest.mark.parametrize(
    "params",
    [
        {"page": 0},
        {"page_size": 201},
        {"sort_by": "created_at"},
        {"sort_dir": "sideways"},
    ],
)
def test_admin_accounts_reject_invalid_listing_query(client, params):
    response = client.get("/api/admin/accounts", params=params)

    assert response.status_code == 422, response.text


def test_admin_accounts_page_enriches_only_selected_rows(client, db_session, monkeypatch):
    _seed_account(db_session, name="page-a", rgw_account_id="RGW-PAGE-A")
    _seed_account(db_session, name="page-b", rgw_account_id="RGW-PAGE-B")
    _seed_account(db_session, name="page-c", rgw_account_id="RGW-PAGE-C")
    enriched_account_ids: list[int] = []

    def fake_admin_for_account(self, account, allow_missing=False):
        enriched_account_ids.append(account.id)
        return object()

    monkeypatch.setattr(S3AccountRgwContextService, "admin_for_account", fake_admin_for_account)
    monkeypatch.setattr(
        S3AccountMetricsService,
        "get_quota_bytes",
        lambda self, account, admin=None: (None, None),
    )

    response = client.get(
        "/api/admin/accounts",
        params={"page_size": 1, "include_quota": True},
    )
    assert response.status_code == 200, response.text
    assert len(response.json()["items"]) == 1
    assert len(enriched_account_ids) == 1


def test_admin_accounts_list_is_sorted_case_insensitive(client, db_session):
    _seed_account(db_session, name="Zulu", rgw_account_id="RGW-MIN-A")
    _seed_account(db_session, name="alpha", rgw_account_id="RGW-MIN-B")
    _seed_account(db_session, name="Beta", rgw_account_id="RGW-MIN-C")

    response = client.get("/api/admin/accounts", params={"page_size": 200})
    assert response.status_code == 200, response.text
    payload = response.json()["items"]

    assert [item["name"] for item in payload] == ["alpha", "Beta", "Zulu"]
    assert all("is_s3_user" not in item for item in payload)


def test_admin_accounts_search_matches_tag_labels(client, db_session):
    tagged = _seed_account(db_session, name="finance-account", rgw_account_id="RGW-TAG-ACCOUNT")
    _seed_account(db_session, name="plain-account", rgw_account_id="RGW-PLAIN-ACCOUNT")
    TagsService(db_session).replace_account_tags(tagged, [{"label": "prod", "color_key": "emerald"}])
    db_session.commit()

    response = client.get("/api/admin/accounts", params={"search": "prod"})
    assert response.status_code == 200, response.text
    payload = response.json()

    assert [item["name"] for item in payload["items"]] == ["finance-account"]


def test_admin_accounts_exact_search_is_server_side_and_case_insensitive(client, db_session):
    exact = _seed_account(db_session, name="exact-account", rgw_account_id="RGW-EXACT-ACCOUNT")
    contains = _seed_account(db_session, name="contains-account", rgw_account_id="RGW-CONTAINS-ACCOUNT")
    TagsService(db_session).replace_account_tags(exact, [{"label": "prod", "color_key": "emerald"}])
    TagsService(db_session).replace_account_tags(contains, [{"label": "production", "color_key": "slate"}])
    db_session.commit()

    response = client.get(
        "/api/admin/accounts",
        params={"search": " PROD ", "search_exact": True},
    )
    assert response.status_code == 200, response.text
    assert [item["name"] for item in response.json()["items"]] == ["exact-account"]


def test_admin_accounts_search_matches_description_contains_and_exact(client, db_session):
    _seed_account(
        db_session,
        name="analytics-account",
        rgw_account_id="RGW-DESCRIPTION-ACCOUNT",
        description="Primary analytics workspace",
    )
    _seed_account(
        db_session,
        name="other-account",
        rgw_account_id="RGW-DESCRIPTION-OTHER",
        description="Primary analytics workspace archive",
    )

    contains = client.get("/api/admin/accounts", params={"search": "analytics workspace"})
    assert contains.status_code == 200, contains.text
    assert [item["name"] for item in contains.json()["items"]] == [
        "analytics-account",
        "other-account",
    ]

    exact = client.get(
        "/api/admin/accounts",
        params={"search": " PRIMARY ANALYTICS WORKSPACE ", "search_exact": True},
    )
    assert exact.status_code == 200, exact.text
    assert [item["name"] for item in exact.json()["items"]] == ["analytics-account"]
    assert exact.json()["items"][0]["description"] == "Primary analytics workspace"


def test_admin_accounts_search_matches_direct_group_links(client, db_session):
    linked = _seed_account(db_session, name="group-linked-account", rgw_account_id="RGW-GROUP-LINKED")
    _seed_account(db_session, name="plain-account", rgw_account_id="RGW-GROUP-PLAIN")
    group = UiGroup(name="Analytics Team")
    db_session.add(group)
    db_session.flush()
    db_session.add(
        UiGroupS3Account(
            account_id=linked.id,
            group_id=group.id,
            manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
            portal_role=None,
        )
    )
    db_session.commit()

    response = client.get("/api/admin/accounts", params={"search": "analytics"})
    assert response.status_code == 200, response.text
    payload = response.json()

    assert [item["name"] for item in payload["items"]] == ["group-linked-account"]
    assert "group_ids" not in payload["items"][0]
    group_link = payload["items"][0]["group_links"][0]
    assert group_link["group_id"] == group.id
    assert group_link["group_name"] == "Analytics Team"
    assert group_link["manager_role"] == ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value
    assert group_link["portal_role"] is None
    assert group_link["group_avatar"]["initials"] == "AT"


def test_admin_accounts_search_matches_linked_user_email_and_exposes_avatar(client, db_session):
    linked = _seed_account(db_session, name="user-linked-account", rgw_account_id="RGW-USER-LINKED")
    user = User(
        email="specific.member@example.test",
        full_name="Specific Member",
        hashed_password="x",
        role=UserRole.UI_USER.value,
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    db_session.add(
        UserS3Account(
            account_id=linked.id,
            user_id=user.id,
            manager_role=None,
            portal_role=PortalAccountRole.PORTAL_USER.value,
        )
    )
    db_session.commit()

    response = client.get("/api/admin/accounts", params={"search": "specific.member"})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert [item["name"] for item in payload["items"]] == ["user-linked-account"]
    user_link = payload["items"][0]["user_links"][0]
    assert user_link["user_email"] == user.email
    assert user_link["user_full_name"] == "Specific Member"
    assert user_link["user_avatar"]["initials"] == "SM"

    full_name_response = client.get(
        "/api/admin/accounts",
        params={"search": "specific member"},
    )
    assert full_name_response.status_code == 200, full_name_response.text
    assert [item["name"] for item in full_name_response.json()["items"]] == [
        "user-linked-account"
    ]


@pytest.mark.parametrize("search", ["research", "rgw-search-id"])
def test_admin_accounts_search_matches_account_identity(client, db_session, search):
    _seed_account(
        db_session,
        name="Research Archive",
        rgw_account_id="RGW-SEARCH-ID",
    )
    _seed_account(
        db_session,
        name="Unrelated Account",
        rgw_account_id="RGW-OTHER-ID",
    )

    response = client.get("/api/admin/accounts", params={"search": search})
    assert response.status_code == 200, response.text
    assert [item["name"] for item in response.json()["items"]] == [
        "Research Archive"
    ]


def test_admin_accounts_search_treats_sql_wildcards_as_literal_text(client, db_session):
    _seed_account(db_session, name="percent%account", rgw_account_id="RGW-PERCENT")
    _seed_account(db_session, name="plain-account", rgw_account_id="RGW-PLAIN")

    response = client.get("/api/admin/accounts", params={"search": "%"})
    assert response.status_code == 200, response.text
    assert [item["name"] for item in response.json()["items"]] == [
        "percent%account"
    ]


def test_admin_accounts_update_replaces_direct_group_links(client, db_session):
    enable_onboarding_features(db_session, ("portal_enabled",))
    account = _seed_account(db_session, name="group-edit-account", rgw_account_id="RGW-GROUP-EDIT")
    old_group = UiGroup(name="Old Account Group")
    new_group = UiGroup(name="New Account Group")
    db_session.add_all([old_group, new_group])
    db_session.flush()
    db_session.add(
        UiGroupS3Account(
            account_id=account.id,
            group_id=old_group.id,
            manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
            portal_role=None,
        )
    )
    db_session.commit()

    response = client.patch(
        f"/api/admin/accounts/{account.id}",
        json={
            "group_links": [
                {
                    "group_id": new_group.id,
                    "manager_role": None,
                    "portal_role": PortalAccountRole.PORTAL_MANAGER.value,
                    "allow_manager_browser_data_access": False,
                }
            ]
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()

    assert "group_ids" not in payload
    group_link = payload["group_links"][0]
    assert group_link["group_id"] == new_group.id
    assert group_link["group_name"] == "New Account Group"
    assert group_link["manager_role"] is None
    assert group_link["portal_role"] == PortalAccountRole.PORTAL_MANAGER.value
    assert group_link["group_avatar"]["initials"] == "NG"
    rows = db_session.scalars(
        sa.select(UiGroupS3Account).where(UiGroupS3Account.account_id == account.id)
    ).all()
    assert [(row.group_id, row.manager_role, row.portal_role) for row in rows] == [
        (new_group.id, None, PortalAccountRole.PORTAL_MANAGER.value)
    ]


def test_admin_accounts_update_rejects_legacy_principal_id_fields(client, db_session):
    account = _seed_account(db_session, name="strict-account", rgw_account_id="RGW-STRICT")

    for legacy_field in ("user_ids", "group_ids"):
        response = client.patch(
            f"/api/admin/accounts/{account.id}",
            json={legacy_field: []},
        )

        assert response.status_code == 422, response.text


def test_admin_accounts_update_rejects_null_principal_links(client, db_session):
    account = _seed_account(db_session, name="strict-links-account", rgw_account_id="RGW-STRICT-LINKS")

    for link_field in ("user_links", "group_links"):
        response = client.patch(
            f"/api/admin/accounts/{account.id}",
            json={link_field: None},
        )

        assert response.status_code == 422, response.text

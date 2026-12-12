# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from app.db import S3User, StorageEndpoint, UiGroup, UiGroupS3User, User, UserS3User
from app.core.domain_enums import StorageProvider, UserRole
from app.main import app
from app.routers.admin import s3_users as s3_users_router
from app.services import app_settings_service
from app.services.tags_service import TagsService
from tests.storage_endpoint_features import persisted_endpoint_features


@pytest.fixture(autouse=True)
def _enable_managed_rgw_users(db_session):
    settings = app_settings_service.load_app_settings_for_db(db_session)
    settings.general.managed_rgw_users_enabled = True
    app_settings_service.save_app_settings_for_db(db_session, settings)


def _seed_s3_user(
    db_session,
    *,
    name: str,
    uid: str,
    created_at: datetime | None = None,
    description: str | None = None,
) -> S3User:
    endpoint = db_session.scalar(sa.select(StorageEndpoint).order_by(StorageEndpoint.id.asc()))
    if endpoint is None:
        endpoint = StorageEndpoint(
            name="sorting-ceph",
            endpoint_url="https://sorting-ceph.example.test",
            provider=StorageProvider.CEPH.value,
            features=persisted_endpoint_features(),
            is_default=True,
        )
        db_session.add(endpoint)
        db_session.flush()
    row = S3User(
        name=name,
        description=description,
        rgw_user_uid=uid,
        email=f"{uid}@example.test",
        rgw_access_key=f"AK-{uid}",
        rgw_secret_key="SECRET",
        created_at=created_at,
        updated_at=created_at,
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def test_admin_s3_users_default_sort_is_name_case_insensitive(client, db_session):
    _seed_s3_user(db_session, name="Zulu", uid="uid-zulu")
    _seed_s3_user(db_session, name="alpha", uid="uid-alpha")
    _seed_s3_user(db_session, name="Beta", uid="uid-beta")

    response = client.get("/api/admin/s3-users")
    assert response.status_code == 200, response.text
    payload = response.json()

    assert [item["name"] for item in payload["items"]] == ["alpha", "Beta", "Zulu"]


def test_admin_s3_users_route_rejects_when_feature_disabled(client, db_session):
    settings = app_settings_service.load_app_settings_for_db(db_session)
    settings.general.managed_rgw_users_enabled = False
    app_settings_service.save_app_settings_for_db(db_session, settings)

    response = client.get("/api/admin/s3-users")

    assert response.status_code == 403
    assert response.json()["detail"] == "Managed RGW Users feature is disabled"


def test_admin_s3_user_error_status_does_not_depend_on_message_text(client):
    class FakeService:
        def get_user(self, user_id, *, include_buckets=False, include_quota=False):
            raise ValueError("Upstream metadata was not found in a valid format")

    dependency = s3_users_router.get_admin_s3_user_query_service
    previous_service = app.dependency_overrides.get(dependency)
    app.dependency_overrides[dependency] = FakeService
    try:
        response = client.get("/api/admin/s3-users/999999")
    finally:
        if previous_service is None:
            app.dependency_overrides.pop(dependency, None)
        else:
            app.dependency_overrides[dependency] = previous_service

    assert response.status_code == 400, response.text


def test_admin_s3_user_missing_resource_is_not_found(client):
    response = client.get("/api/admin/s3-users/999999")

    assert response.status_code == 404, response.text


def test_admin_s3_users_sort_by_name_desc_is_stable_by_id(client, db_session):
    first_same = _seed_s3_user(db_session, name="same", uid="uid-same-1")
    second_same = _seed_s3_user(db_session, name="same", uid="uid-same-2")
    _seed_s3_user(db_session, name="alpha", uid="uid-alpha-2")

    response = client.get("/api/admin/s3-users?sort_by=name&sort_dir=desc")
    assert response.status_code == 200, response.text
    payload = response.json()

    names = [item["name"] for item in payload["items"]]
    same_ids = [item["id"] for item in payload["items"] if item["name"] == "same"]
    assert names == ["same", "same", "alpha"]
    assert same_ids == sorted([first_same.id, second_same.id], reverse=True)


def test_admin_s3_users_non_name_sort_still_applies(client, db_session):
    base_time = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
    _seed_s3_user(db_session, name="alpha", uid="uid-time-alpha", created_at=base_time)
    _seed_s3_user(
        db_session,
        name="bravo",
        uid="uid-time-bravo",
        created_at=datetime(2026, 1, 2, 12, 0, 0, tzinfo=UTC),
    )
    same_time_1 = _seed_s3_user(db_session, name="charlie", uid="uid-time-charlie", created_at=base_time)
    same_time_2 = _seed_s3_user(db_session, name="delta", uid="uid-time-delta", created_at=base_time)

    response = client.get("/api/admin/s3-users?sort_by=created_at&sort_dir=desc")
    assert response.status_code == 200, response.text
    payload = response.json()

    ids = [item["id"] for item in payload["items"]]
    names = [item["name"] for item in payload["items"]]
    assert names[0] == "bravo"
    assert ids.index(same_time_2.id) < ids.index(same_time_1.id)


@pytest.mark.parametrize(
    "params",
    [
        {"page": 0},
        {"page_size": 201},
        {"sort_by": "rgw_account_id"},
        {"sort_dir": "sideways"},
    ],
)
def test_admin_s3_users_reject_invalid_listing_query(client, params):
    response = client.get("/api/admin/s3-users", params=params)

    assert response.status_code == 422, response.text


def test_admin_s3_users_list_is_sorted_case_insensitive(client, db_session):
    _seed_s3_user(db_session, name="Zulu", uid="uid-min-zulu")
    _seed_s3_user(db_session, name="alpha", uid="uid-min-alpha")
    _seed_s3_user(db_session, name="Beta", uid="uid-min-beta")

    response = client.get("/api/admin/s3-users", params={"page_size": 200})
    assert response.status_code == 200, response.text
    payload = response.json()["items"]

    assert [item["name"] for item in payload] == ["alpha", "Beta", "Zulu"]


def test_admin_s3_users_search_matches_tag_labels(client, db_session):
    tagged = _seed_s3_user(db_session, name="tagged-user", uid="uid-tagged")
    _seed_s3_user(db_session, name="plain-user", uid="uid-plain")
    TagsService(db_session).replace_s3_user_tags(tagged, [{"label": "prod", "color_key": "emerald"}])
    db_session.commit()

    response = client.get("/api/admin/s3-users", params={"search": "prod"})
    assert response.status_code == 200, response.text
    payload = response.json()

    assert [item["name"] for item in payload["items"]] == ["tagged-user"]


def test_admin_s3_users_exact_search_is_server_side_and_case_insensitive(client, db_session):
    exact = _seed_s3_user(db_session, name="exact-user", uid="uid-exact")
    contains = _seed_s3_user(db_session, name="contains-user", uid="uid-contains")
    TagsService(db_session).replace_s3_user_tags(exact, [{"label": "prod", "color_key": "emerald"}])
    TagsService(db_session).replace_s3_user_tags(contains, [{"label": "production", "color_key": "slate"}])
    db_session.commit()

    response = client.get(
        "/api/admin/s3-users",
        params={"search": " PROD ", "search_exact": True},
    )
    assert response.status_code == 200, response.text
    assert [item["name"] for item in response.json()["items"]] == ["exact-user"]


def test_admin_s3_users_search_matches_description_contains_and_exact(client, db_session):
    _seed_s3_user(
        db_session,
        name="replication-user",
        uid="uid-description-replication",
        description="Replication service identity",
    )
    _seed_s3_user(
        db_session,
        name="replication-archive",
        uid="uid-description-archive",
        description="Replication service identity archive",
    )

    contains = client.get("/api/admin/s3-users", params={"search": "service identity"})
    assert contains.status_code == 200, contains.text
    assert [item["name"] for item in contains.json()["items"]] == [
        "replication-archive",
        "replication-user",
    ]

    exact = client.get(
        "/api/admin/s3-users",
        params={"search": " REPLICATION SERVICE IDENTITY ", "search_exact": True},
    )
    assert exact.status_code == 200, exact.text
    assert [item["name"] for item in exact.json()["items"]] == ["replication-user"]
    assert exact.json()["items"][0]["description"] == "Replication service identity"


def test_admin_s3_users_search_and_detail_include_direct_group_links(client, db_session):
    linked = _seed_s3_user(db_session, name="group-linked-user", uid="uid-group-linked")
    _seed_s3_user(db_session, name="plain-user", uid="uid-group-plain")
    group = UiGroup(name="Ops Readers")
    db_session.add(group)
    db_session.flush()
    db_session.add(UiGroupS3User(group_id=group.id, s3_user_id=linked.id))
    db_session.commit()

    response = client.get("/api/admin/s3-users", params={"search": "ops readers"})
    assert response.status_code == 200, response.text
    payload = response.json()

    assert [item["name"] for item in payload["items"]] == ["group-linked-user"]
    assert "group_ids" not in payload["items"][0]
    assert "group_details" not in payload["items"][0]
    assert payload["items"][0]["group_links"][0]["group_id"] == group.id
    assert payload["items"][0]["group_links"][0]["group_name"] == "Ops Readers"
    assert payload["items"][0]["group_links"][0]["group_avatar"]["initials"] == "OR"

    detail = client.get(f"/api/admin/s3-users/{linked.id}")
    assert detail.status_code == 200, detail.text
    detail_payload = detail.json()
    assert "group_ids" not in detail_payload
    assert "group_details" not in detail_payload
    assert detail_payload["group_links"][0]["group_id"] == group.id
    assert detail_payload["group_links"][0]["group_name"] == "Ops Readers"
    assert detail_payload["group_links"][0]["group_avatar"]["initials"] == "OR"
    assert detail_payload["max_buckets"] is None


def test_admin_s3_users_search_matches_linked_ui_user_email(client, db_session):
    linked = _seed_s3_user(db_session, name="email-linked-user", uid="uid-email-linked")
    user = User(
        email="linked.search@example.test",
        full_name="Linked Search Person",
        hashed_password="x",
        role=UserRole.UI_USER.value,
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    db_session.add(UserS3User(user_id=user.id, s3_user_id=linked.id))
    db_session.commit()

    response = client.get("/api/admin/s3-users", params={"search": "linked.search"})
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert [item["name"] for item in items] == ["email-linked-user"]
    assert "user_ids" not in items[0]
    assert "user_details" not in items[0]
    assert items[0]["user_links"][0]["user_id"] == user.id
    assert items[0]["user_links"][0]["user_email"] == "linked.search@example.test"
    assert items[0]["user_links"][0]["user_avatar"]["initials"] == "LP"

    full_name_response = client.get(
        "/api/admin/s3-users",
        params={"search": " linked search person ", "search_exact": True},
    )
    assert full_name_response.status_code == 200, full_name_response.text
    assert [item["name"] for item in full_name_response.json()["items"]] == ["email-linked-user"]


def test_admin_s3_users_search_paginates_distinct_resources(client, db_session):
    first = _seed_s3_user(db_session, name="alpha", uid="uid-alpha-search")
    second = _seed_s3_user(db_session, name="bravo", uid="uid-bravo-search")
    _seed_s3_user(db_session, name="charlie", uid="uid-charlie-search")
    users = [
        User(email=f"match-{index}@example.test", hashed_password="x", role=UserRole.UI_USER.value)
        for index in range(2)
    ]
    group = UiGroup(name="match group")
    db_session.add_all([*users, group])
    db_session.flush()
    db_session.add_all([
        UserS3User(user_id=users[0].id, s3_user_id=first.id),
        UserS3User(user_id=users[1].id, s3_user_id=first.id),
        UiGroupS3User(group_id=group.id, s3_user_id=first.id),
        UiGroupS3User(group_id=group.id, s3_user_id=second.id),
    ])
    db_session.commit()

    for page, expected_id in enumerate((first.id, second.id), start=1):
        response = client.get(
            "/api/admin/s3-users",
            params={"search": "match", "page_size": 1, "page": page},
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["total"] == 2
        assert payload["has_next"] is (page == 1)
        assert [item["id"] for item in payload["items"]] == [expected_id]


def test_admin_s3_users_update_replaces_direct_group_links(client, db_session):
    s3_user = _seed_s3_user(db_session, name="group-edit-user", uid="uid-group-edit")
    old_group = UiGroup(name="Old User Group")
    new_group = UiGroup(name="New User Group")
    linked_user = User(
        email="manager-browser-link@example.test",
        hashed_password="x",
        role=UserRole.UI_USER.value,
        is_active=True,
    )
    db_session.add_all([old_group, new_group, linked_user])
    db_session.flush()
    db_session.add(UiGroupS3User(group_id=old_group.id, s3_user_id=s3_user.id))
    db_session.commit()

    response = client.patch(
        f"/api/admin/s3-users/{s3_user.id}",
        json={
            "user_links": [
                {
                    "user_id": linked_user.id,
                    "manager_access": True,
                    "allow_manager_browser_data_access": True,
                }
            ],
            "group_links": [
                {
                    "group_id": new_group.id,
                    "manager_access": True,
                    "allow_manager_browser_data_access": True,
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()

    assert "group_ids" not in payload
    assert "group_details" not in payload
    assert payload["user_links"][0]["user_id"] == linked_user.id
    assert payload["user_links"][0]["manager_access"] is True
    assert payload["user_links"][0]["allow_manager_browser_data_access"] is True
    assert payload["group_links"][0]["group_id"] == new_group.id
    assert payload["group_links"][0]["group_name"] == "New User Group"
    assert payload["group_links"][0]["group_avatar"]["initials"] == "NG"
    assert payload["group_links"][0]["manager_access"] is True
    assert payload["group_links"][0]["allow_manager_browser_data_access"] is True
    assert payload["max_buckets"] is None
    rows = db_session.scalars(
        sa.select(UiGroupS3User).where(UiGroupS3User.s3_user_id == s3_user.id)
    ).all()
    assert [row.group_id for row in rows] == [new_group.id]

    removed_contract = client.patch(
        f"/api/admin/s3-users/{s3_user.id}",
        json={"user_ids": [linked_user.id], "group_ids": [new_group.id]},
    )
    assert removed_contract.status_code == 422

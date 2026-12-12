# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from datetime import UTC, datetime
import json

import pytest
import sqlalchemy as sa

from app.db import S3Connection, StorageEndpoint, UiGroup, UiGroupS3Connection, User, UserS3Connection
from app.core.domain_enums import UserRole
from app.models.s3_connection_admin import S3ConnectionAdminListingRequest
from app.services import app_settings_service
from app.services.admin_s3_connections_read_service import AdminS3ConnectionsReadService
from app.services.tags_service import TagsService
from tests.auth_test_utils import authenticate_ui_client
from tests.s3_connection_factory import custom_endpoint_fields


@pytest.fixture(autouse=True)
def _enable_shared_s3_connections(db_session):
    settings = app_settings_service.load_app_settings_for_db(db_session)
    settings.general.shared_s3_connections_enabled = True
    app_settings_service.save_app_settings_for_db(db_session, settings)


def _seed_connection(
    db_session,
    *,
    name: str,
    is_shared: bool = True,
    created_by_user_id: int | None = None,
    created_at: datetime | None = None,
) -> S3Connection:
    creator_id = created_by_user_id
    if creator_id is None:
        creator = User(
            email=f"conn-{name}-{int(datetime.now().timestamp() * 1000000)}@example.test",
            hashed_password="x",
            role=UserRole.UI_USER.value,
            is_active=True,
        )
        db_session.add(creator)
        db_session.flush()
        creator_id = creator.id
    row = S3Connection(
        name=name,
        created_by_user_id=creator_id,
        is_shared=is_shared,
        access_manager=True,
        access_browser=True,
        **custom_endpoint_fields(f"https://{name}.example.test"),
        access_key_id=f"AK-{name}-{creator_id}",
        secret_access_key="SECRET",
        created_at=created_at,
        updated_at=created_at,
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def test_admin_s3_connections_default_sort_is_name_case_insensitive(client, db_session):
    _seed_connection(db_session, name="Zulu")
    _seed_connection(db_session, name="alpha")
    _seed_connection(db_session, name="Beta")

    response = client.get("/api/admin/s3-connections")
    assert response.status_code == 200, response.text
    payload = response.json()

    assert [item["name"] for item in payload["items"]] == ["alpha", "Beta", "Zulu"]


def test_admin_s3_connections_route_rejects_when_feature_disabled(client, db_session):
    settings = app_settings_service.load_app_settings_for_db(db_session)
    settings.general.shared_s3_connections_enabled = False
    app_settings_service.save_app_settings_for_db(db_session, settings)

    response = client.get("/api/admin/s3-connections")

    assert response.status_code == 403
    assert response.json()["detail"] == "Shared S3 Connections feature is disabled"


def test_admin_s3_connections_sort_by_name_desc(client, db_session):
    _seed_connection(db_session, name="same-a")
    _seed_connection(db_session, name="same-b")
    _seed_connection(db_session, name="alpha")

    response = client.get("/api/admin/s3-connections?sort_by=name&sort_dir=desc")
    assert response.status_code == 200, response.text
    payload = response.json()

    names = [item["name"] for item in payload["items"]]
    assert names == ["same-b", "same-a", "alpha"]


def test_admin_s3_connections_non_name_sort_still_applies(client, db_session):
    base_time = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
    _seed_connection(db_session, name="alpha", created_at=base_time)
    _seed_connection(
        db_session,
        name="bravo",
        created_at=datetime(2026, 1, 2, 12, 0, 0, tzinfo=UTC),
    )
    same_time_1 = _seed_connection(db_session, name="charlie", created_at=base_time)
    same_time_2 = _seed_connection(db_session, name="delta", created_at=base_time)

    response = client.get("/api/admin/s3-connections?sort_by=created_at&sort_dir=desc")
    assert response.status_code == 200, response.text
    payload = response.json()

    ids = [item["id"] for item in payload["items"]]
    names = [item["name"] for item in payload["items"]]
    assert names[0] == "bravo"
    assert ids.index(same_time_2.id) < ids.index(same_time_1.id)


def test_admin_s3_connections_rejects_unsupported_sort_contract(client):
    invalid_field = client.get(
        "/api/admin/s3-connections",
        params={"sort_by": "updated_at"},
    )
    invalid_direction = client.get(
        "/api/admin/s3-connections",
        params={"sort_dir": "sideways"},
    )

    assert invalid_field.status_code == 422, invalid_field.text
    assert invalid_direction.status_code == 422, invalid_direction.text


def test_admin_s3_connections_list_is_sorted_case_insensitive(client, db_session):
    _seed_connection(db_session, name="Zulu")
    _seed_connection(db_session, name="alpha")
    _seed_connection(db_session, name="Beta")

    response = client.get("/api/admin/s3-connections", params={"page_size": 200})
    assert response.status_code == 200, response.text
    payload = response.json()["items"]

    assert [item["name"] for item in payload] == ["alpha", "Beta", "Zulu"]


def test_admin_s3_connections_lists_shared_only(client, db_session):
    _seed_connection(db_session, name="shared-visible", is_shared=True)
    _seed_connection(db_session, name="private-hidden", is_shared=False)

    response = client.get("/api/admin/s3-connections")
    assert response.status_code == 200, response.text
    payload = response.json()

    names = [item["name"] for item in payload["items"]]
    assert names == ["shared-visible"]
    assert "is_shared" not in payload["items"][0]
    assert "access_manager" not in payload["items"][0]
    assert "access_browser" not in payload["items"][0]
    assert payload["items"][0]["execution_status"] == "ready"
    assert payload["items"][0]["created_by_avatar"]["source"] == "gravatar"
    assert payload["items"][0]["created_by_avatar"]["url"].startswith("https://gravatar.com/avatar/")


def test_admin_s3_connections_batch_endpoint_and_creator_projection(db_session):
    manual = _seed_connection(db_session, name="manual")
    creator_id = manual.created_by_user_id
    creator_email = manual.created_by.email
    endpoints = [
        StorageEndpoint(name=name, endpoint_url=f"https://{name}.example.test", region=name)
        for name in ("managed-a", "managed-b")
    ]
    db_session.add_all(endpoints)
    db_session.flush()
    for endpoint in endpoints:
        db_session.add(S3Connection(
            name=endpoint.name,
            created_by_user_id=creator_id,
            is_shared=True,
            storage_endpoint_id=endpoint.id,
            access_key_id="AK",
            secret_access_key="SECRET",
        ))
    db_session.commit()
    expected_endpoint_ids = [endpoint.id for endpoint in endpoints]
    db_session.expunge_all()

    selects = []

    def capture_sql(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            selects.append(statement)

    sa.event.listen(db_session.bind, "before_cursor_execute", capture_sql)
    try:
        result = AdminS3ConnectionsReadService(db_session).list(S3ConnectionAdminListingRequest())
    finally:
        sa.event.remove(db_session.bind, "before_cursor_execute", capture_sql)

    assert result.total == 3
    assert not result.has_next
    assert [(item.name, item.storage_endpoint_id, item.region) for item in result.items] == [
        ("managed-a", expected_endpoint_ids[0], "managed-a"),
        ("managed-b", expected_endpoint_ids[1], "managed-b"),
        ("manual", None, None),
    ]
    assert all(item.created_by_email == creator_email for item in result.items)
    assert [item.endpoint_url for item in result.items] == [
        "https://managed-a.example.test",
        "https://managed-b.example.test",
        "https://manual.example.test",
    ]
    assert not any("\nFROM storage_endpoints " in statement for statement in selects), selects
    assert sum("\nFROM users " in statement for statement in selects) == 1, selects


def test_admin_s3_connections_search_matches_tag_labels(client, db_session):
    tagged = _seed_connection(db_session, name="tagged-connection", is_shared=True)
    _seed_connection(db_session, name="plain-connection", is_shared=True)
    TagsService(db_session).replace_connection_tags(tagged, [{"label": "prod", "color_key": "emerald"}])
    db_session.commit()

    response = client.get("/api/admin/s3-connections", params={"search": "prod"})
    assert response.status_code == 200, response.text
    payload = response.json()

    assert [item["name"] for item in payload["items"]] == ["tagged-connection"]


def test_admin_s3_connections_exact_search_is_server_side_and_case_insensitive(client, db_session):
    exact = _seed_connection(db_session, name="exact-connection", is_shared=True)
    contains = _seed_connection(db_session, name="contains-connection", is_shared=True)
    TagsService(db_session).replace_connection_tags(exact, [{"label": "prod", "color_key": "emerald"}])
    TagsService(db_session).replace_connection_tags(contains, [{"label": "production", "color_key": "slate"}])
    db_session.commit()

    response = client.get(
        "/api/admin/s3-connections",
        params={"search": " PROD ", "search_exact": True},
    )
    assert response.status_code == 200, response.text
    assert [item["name"] for item in response.json()["items"]] == ["exact-connection"]


def test_admin_s3_connections_search_matches_direct_group_links(client, db_session):
    linked = _seed_connection(db_session, name="group-linked-connection", is_shared=True)
    _seed_connection(db_session, name="plain-connection", is_shared=True)
    group = UiGroup(name="Connection Operators")
    db_session.add(group)
    db_session.flush()
    db_session.add(UiGroupS3Connection(group_id=group.id, s3_connection_id=linked.id))
    db_session.commit()

    response = client.get("/api/admin/s3-connections", params={"search": "operators"})
    assert response.status_code == 200, response.text
    payload = response.json()

    assert [item["name"] for item in payload["items"]] == ["group-linked-connection"]
    assert "group_ids" not in payload["items"][0]
    assert payload["items"][0]["group_details"][0]["id"] == group.id
    assert payload["items"][0]["group_details"][0]["name"] == "Connection Operators"
    assert payload["items"][0]["group_details"][0]["avatar"]["initials"] == "CO"


def test_admin_s3_connections_search_matches_linked_ui_user_email(client, db_session):
    linked = _seed_connection(db_session, name="email-linked-connection", is_shared=True)
    private = _seed_connection(db_session, name="private-email-linked-connection", is_shared=False)
    user = User(
        email="connection.member@example.test",
        hashed_password="x",
        role=UserRole.UI_USER.value,
        is_active=True,
    )
    other_user = User(
        email="other@example.test",
        hashed_password="x",
        role=UserRole.UI_USER.value,
        is_active=True,
    )
    db_session.add_all([user, other_user])
    db_session.flush()
    db_session.add_all([
        UserS3Connection(user_id=user.id, s3_connection_id=linked.id),
        UserS3Connection(user_id=other_user.id, s3_connection_id=linked.id),
        UserS3Connection(user_id=user.id, s3_connection_id=private.id),
    ])
    db_session.commit()

    response = client.get("/api/admin/s3-connections", params={"search": "connection.member", "page_size": 1})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["total"] == 1
    assert payload["has_next"] is False
    items = payload["items"]
    assert [item["name"] for item in items] == ["email-linked-connection"]
    assert "user_ids" not in items[0]
    assert items[0]["user_count"] == 2
    assert {detail["id"] for detail in items[0]["user_details"]} == {user.id, other_user.id}
    assert items[0]["user_details"][0]["id"] == user.id
    assert items[0]["user_details"][0]["email"] == "connection.member@example.test"
    assert items[0]["user_details"][0]["avatar"]["initials"] == "CM"


def test_admin_s3_connections_update_replaces_direct_group_links(client, db_session):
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
    authenticate_ui_client(client, db_session, session_user, mfa_verified=True)

    connection = _seed_connection(db_session, name="group-edit-connection", is_shared=True)
    old_group = UiGroup(name="Old Connection Group")
    new_group = UiGroup(name="New Connection Group")
    db_session.add_all([old_group, new_group])
    db_session.flush()
    db_session.add(UiGroupS3Connection(group_id=old_group.id, s3_connection_id=connection.id))
    db_session.commit()

    response = client.patch(f"/api/admin/s3-connections/{connection.id}", json={"group_ids": [new_group.id]})
    assert response.status_code == 200, response.text
    payload = response.json()

    assert "group_ids" not in payload
    assert payload["group_details"][0]["id"] == new_group.id
    assert payload["group_details"][0]["name"] == "New Connection Group"
    assert payload["group_details"][0]["avatar"]["initials"] == "NG"
    rows = db_session.scalars(
        sa.select(UiGroupS3Connection).where(UiGroupS3Connection.s3_connection_id == connection.id)
    ).all()
    assert [row.group_id for row in rows] == [new_group.id]

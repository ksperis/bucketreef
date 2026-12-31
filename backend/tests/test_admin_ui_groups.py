# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

import base64
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select, update

from tests.feature_policy_fixtures import enable_manager_features
from app.db import (
    S3Account,
    S3Connection,
    S3User,
    StorageEndpoint,
    UiAsset,
    User,
    UserS3Account,
    UserS3Connection,
    UserS3User,
    UiGroup,
    UiGroupS3Connection,
)
from app.core.domain_enums import ManagerAccountRole, PortalAccountRole, StorageProvider, UserRole
from app.core.domain_errors import UiGroupNotFoundError
from app.db.openstack import OpenStackCloud
from app.main import app
from app.models.ui_group import UiGroupCreate, UiGroupListingRequest
from app.models.user import AdminUserListingRequest
from app.routers import dependencies, execution_contexts
from app.services import app_settings_service
from app.services.effective_access_service import EffectiveAccessService
from app.services.asset_service import AssetService
from app.services.ui_group_query_service import UiGroupQueryService
from app.services.ui_groups_service import UiGroupsService
from app.services.user_output_service import UserOutputService
from app.services.user_query_service import UserQueryService
from tests.auth_test_utils import authenticate_ui_client, trusted_origin_headers
from tests.db_transaction_test_utils import (
    fail_next_sqlite_statement_with_busy_snapshot,
    fail_next_transaction_commit,
)
from tests.s3_account_factory import make_s3_account
from tests.s3_connection_factory import custom_endpoint_fields
from tests.storage_endpoint_features import persisted_endpoint_features


PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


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


def _user(db_session, *, email: str = "group-user@example.com", role: str = UserRole.UI_USER.value) -> User:
    user = User(
        email=email,
        hashed_password="x",
        is_active=True,
        role=role,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _account(db_session, *, name: str = "group-account") -> S3Account:
    account = make_s3_account(
        db_session,
        name=name,
        rgw_account_id=f"RGW-{name}",
        rgw_access_key=f"AK-{name}",
        rgw_secret_key=f"SK-{name}",
    )
    db_session.add(account)
    db_session.commit()
    db_session.refresh(account)
    return account


def _s3_user(db_session, *, name: str = "group-s3-user") -> S3User:
    endpoint = StorageEndpoint(
        name=f"{name}-endpoint",
        endpoint_url=f"https://{name}-endpoint.example.test",
        provider=StorageProvider.CEPH.value,
        features=persisted_endpoint_features(),
        is_default=True,
    )
    s3_user = S3User(
        name=name,
        rgw_user_uid=f"uid-{name}",
        rgw_access_key=f"AK-{name}",
        rgw_secret_key=f"SK-{name}",
        storage_endpoint=endpoint,
    )
    db_session.add_all([endpoint, s3_user])
    db_session.commit()
    db_session.refresh(s3_user)
    return s3_user


def _connection(
    db_session,
    *,
    creator_id: int,
    name: str = "group-connection",
    shared: bool = True,
    access_manager: bool = True,
) -> S3Connection:
    connection = S3Connection(
        created_by_user_id=creator_id,
        name=name,
        is_shared=shared,
        is_active=True,
        access_manager=access_manager,
        access_browser=True,
        **custom_endpoint_fields(f"https://{name}.example.test"),
        capabilities={"can_manage_iam": True},
        access_key_id=f"AK-{name}",
        secret_access_key=f"SK-{name}",
    )
    db_session.add(connection)
    db_session.commit()
    db_session.refresh(connection)
    return connection


def _group_create_payload(**overrides):
    payload = {
        "name": "Test group",
        "can_access_ceph_admin": False,
        "can_access_storage_ops": False,
        "can_create_manual_private_connections": False,
        "allow_multisite_endpoint_switching": False,
        "manager_tool_access": {},
        "browser_advanced_features_enabled": False,
    }
    payload.update(overrides)
    return payload


def test_ui_group_crud_defaults_and_rejects_private_connections(client: TestClient, db_session):
    user = _user(db_session)
    account = _account(db_session)
    s3_user = _s3_user(db_session)
    shared_connection = _connection(db_session, creator_id=user.id, shared=True)
    private_connection = _connection(db_session, creator_id=user.id, name="private-connection", shared=False)

    create_resp = client.post(
        "/api/admin/groups",
        json={
            "name": "Storage operators",
            "description": "Shared UI access",
            "can_access_ceph_admin": False,
            "can_access_storage_ops": False,
            "can_create_manual_private_connections": False,
            "allow_multisite_endpoint_switching": False,
            "manager_tool_access": {},
            "browser_advanced_features_enabled": False,
            "user_ids": [user.id],
            "account_links": [
                {
                    "account_id": account.id,
                    "manager_role": ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
                    "portal_role": None,
                    "allow_manager_browser_data_access": True,
                }
            ],
            "s3_user_links": [
                {
                    "s3_user_id": s3_user.id,
                    "manager_access": True,
                    "allow_manager_browser_data_access": True,
                }
            ],
            "s3_connection_ids": [shared_connection.id],
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    payload = create_resp.json()
    assert payload["name"] == "Storage operators"
    assert payload["can_access_ceph_admin"] is False
    assert payload["can_access_storage_ops"] is False
    assert payload["browser_advanced_features_enabled"] is False
    assert payload["can_create_manual_private_connections"] is False
    assert payload["manager_tool_access"] == {
        "bucket_compare": False,
        "bucket_integrity_check": False,
        "bucket_migration": False,
        "bucket_purge": False,
        "feature_rules": False,
    }
    assert "user_ids" not in payload
    assert [details["id"] for details in payload["user_details"]] == [user.id]
    assert "accounts" not in payload
    assert payload["account_links"] == [
        {
            "account_id": account.id,
            "name": "group-account",
            "rgw_account_id": "RGW-group-account",
            "manager_role": ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
            "portal_role": None,
            "allow_manager_browser_data_access": True,
            "browser_mode": None,
        }
    ]
    assert "account_details" not in payload
    assert "s3_users" not in payload
    assert payload["s3_user_links"] == [
        {
            "s3_user_id": s3_user.id,
            "name": "group-s3-user",
            "allow_manager_browser_data_access": True,
            "manager_access": True,
            "browser_mode": None,
        }
    ]
    assert "s3_user_details" not in payload
    assert "s3_connections" not in payload
    assert payload["s3_connection_details"] == [
        {
            "id": shared_connection.id,
            "name": "group-connection",
            "manager_access": True,
            "browser_access": False,
        }
    ]

    missing_access = client.post(
        "/api/admin/groups",
        json={"name": "Implicit access"},
    )
    assert missing_access.status_code == 422

    removed_ids_contract = client.patch(
        f"/api/admin/groups/{payload['id']}",
        json={"s3_user_ids": [s3_user.id]},
    )
    assert removed_ids_contract.status_code == 422

    reject_resp = client.patch(
        f"/api/admin/groups/{payload['id']}",
        json={"s3_connection_ids": [private_connection.id]},
    )
    assert reject_resp.status_code == 400
    assert "Only shared S3 connections can be linked" in reject_resp.json()["detail"]


def test_ui_group_create_rolls_back_when_commit_fails(db_session, monkeypatch):
    monkeypatch.setattr(
        db_session,
        "commit",
        lambda: (_ for _ in ()).throw(RuntimeError("group commit failed")),
    )

    with pytest.raises(RuntimeError, match="group commit failed"):
        UiGroupsService(db_session).create_group(
            UiGroupCreate(
                name="Rollback group",
                can_access_ceph_admin=False,
                can_access_storage_ops=False,
                can_create_manual_private_connections=False,
                allow_multisite_endpoint_switching=False,
                manager_tool_access={},
                browser_advanced_features_enabled=False,
            )
        )

    assert db_session.scalar(
        select(func.count()).select_from(UiGroup).where(UiGroup.name == "Rollback group")
    ) == 0


def test_ui_group_create_retries_sqlite_write_intent_before_mutation(db_session):
    payload = UiGroupCreate(
        name="Busy group",
        can_access_ceph_admin=False,
        can_access_storage_ops=False,
        can_create_manual_private_connections=False,
        allow_multisite_endpoint_switching=False,
        manager_tool_access={},
        browser_advanced_features_enabled=False,
    )

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE users SET id =",
    ) as statements:
        group = UiGroupsService(db_session).create_group(payload)

    assert len(statements) == 2
    assert db_session.get(UiGroup, group.id) is not None


def test_ui_groups_service_get_group_raises_typed_not_found(db_session):
    with pytest.raises(UiGroupNotFoundError, match="UI group not found"):
        UiGroupsService(db_session).get_group(987654321)


def test_ui_group_mutations_share_typed_not_found_contract(client: TestClient):
    group_id = 987654321
    responses = [
        client.patch(
            f"/api/admin/groups/{group_id}",
            json={"description": "missing"},
        ),
        client.put(
            f"/api/admin/groups/{group_id}/avatar",
            files={"file": ("group.png", PNG_1X1, "image/png")},
        ),
        client.delete(f"/api/admin/groups/{group_id}/avatar"),
        client.delete(f"/api/admin/groups/{group_id}"),
    ]

    for response in responses:
        assert response.status_code == 404, response.text
        assert response.json()["detail"] == "UI group not found"


def test_system_ui_group_cannot_be_renamed_or_deleted(client: TestClient, db_session):
    group = UiGroup(
        name="All users",
        system_key="all_users",
        description="Built-in group containing every active BucketReef UI user.",
    )
    db_session.add(group)
    db_session.commit()
    db_session.refresh(group)

    renamed = client.patch(
        f"/api/admin/groups/{group.id}",
        json={"name": "Everyone"},
    )
    assert renamed.status_code == 400, renamed.text
    assert renamed.json()["detail"] == "System groups cannot be renamed"

    deleted = client.delete(f"/api/admin/groups/{group.id}")
    assert deleted.status_code == 400, deleted.text
    assert deleted.json()["detail"] == "System groups cannot be deleted"

    db_session.expire_all()
    persisted = db_session.get(UiGroup, group.id)
    assert persisted is not None
    assert persisted.name == "All users"


def test_ui_group_projection_and_search_hide_private_connection_links(
    client: TestClient,
    db_session,
):
    user = _user(db_session, email="private-group-link@example.com")
    private_connection = _connection(
        db_session,
        creator_id=user.id,
        name="private-group-secret-name",
        shared=False,
    )
    created = client.post(
        "/api/admin/groups",
        json=_group_create_payload(name="Private legacy link holder"),
    )
    assert created.status_code == 201, created.text
    group_id = created.json()["id"]
    db_session.add(
        UiGroupS3Connection(
            group_id=group_id,
            s3_connection_id=private_connection.id,
        )
    )
    db_session.commit()

    listed = client.get(
        "/api/admin/groups",
        params={"search": "Private legacy link holder"},
    )
    assert listed.status_code == 200, listed.text
    group_payload = listed.json()["items"][0]
    assert "s3_connections" not in group_payload
    assert group_payload["s3_connection_details"] == []

    hidden_search = client.get(
        "/api/admin/groups",
        params={"search": "private-group-secret-name"},
    )
    assert hidden_search.status_code == 200, hidden_search.text
    assert hidden_search.json()["total"] == 0


def test_ui_group_page_batches_direct_associations(client: TestClient, db_session):
    settings = app_settings_service.load_app_settings_for_db(db_session)
    settings.general.openstack_enabled = True
    app_settings_service.save_app_settings_for_db(db_session, settings)
    user = _user(db_session)
    other_user = _user(db_session, email="other@example.com")
    account = _account(db_session)
    s3_user = _s3_user(db_session)
    connection = _connection(db_session, creator_id=user.id)
    clouds = [
        OpenStackCloud(name=name, auth_url="https://keystone.example.test/v3")
        for name in ("Zulu", "Alpha")
    ]
    db_session.add_all(clouds)
    db_session.commit()
    payloads = [
        _group_create_payload(
            name="Batch A",
            user_ids=[user.id],
            account_links=[{
                "account_id": account.id,
                "manager_role": "account_administrator",
                "portal_role": None,
                "allow_manager_browser_data_access": False,
            }],
            openstack_cloud_ids=[cloud.id for cloud in clouds],
        ),
        _group_create_payload(
            name="Batch B",
            user_ids=[other_user.id],
            s3_user_links=[{
                "s3_user_id": s3_user.id,
                "manager_access": True,
                "allow_manager_browser_data_access": True,
            }],
            s3_connection_ids=[connection.id],
        ),
        _group_create_payload(name="Batch C"),
    ]
    created = []
    for payload in payloads:
        response = client.post("/api/admin/groups", json=payload)
        assert response.status_code == 201, response.text
        created.append(response.json())

    queries = []

    def capture_sql(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            queries.append(statement)

    service = UiGroupQueryService(db_session)
    event.listen(db_session.bind, "before_cursor_execute", capture_sql)
    try:
        single = service.list_groups_page(UiGroupListingRequest(page_size=1))
        single_query_count = len(queries)
        queries.clear()
        page = service.list_groups_page(UiGroupListingRequest(page_size=10))
        page_query_count = len(queries)
    finally:
        event.remove(db_session.bind, "before_cursor_execute", capture_sql)

    assert single.total == page.total == 3
    # 7 base queries plus one batched ui_assets read for the listed groups and
    # one for their members; the count stays constant across page sizes.
    assert single_query_count == page_query_count == 9
    assert [item.model_dump(mode="json") for item in page.items] == created
    assert [cloud.name for cloud in page.items[0].openstack_cloud_details] == ["Alpha", "Zulu"]
    assert page.items[0].account_links[0].manager_role == "account_administrator"
    assert not page.items[0].s3_user_links
    assert page.items[1].s3_user_links[0].allow_manager_browser_data_access
    assert not page.items[1].account_links
    assert not page.items[2].user_details
    assert not page.items[2].openstack_cloud_details


def test_admin_principal_search_matches_direct_associations_without_duplicate_rows(
    client: TestClient, db_session
):
    settings = app_settings_service.load_app_settings_for_db(db_session)
    settings.general.openstack_enabled = True
    app_settings_service.save_app_settings_for_db(db_session, settings)
    alice = _user(db_session, email="alice@example.com")
    bob = _user(db_session, email="bob@example.com")
    account = _account(db_session, name="storage-match-account")
    second_account = _account(db_session, name="storage-match-secondary")
    inherited_account = _account(db_session, name="inherited-only-account")
    s3_user = _s3_user(db_session, name="storage-match-rgw")
    connection = _connection(db_session, creator_id=alice.id, name="storage-match-connection")
    cloud = OpenStackCloud(name="cloud-only", auth_url="https://keystone.example.test/v3")
    db_session.add(cloud)
    db_session.commit()

    account_links = [
        {
            "account_id": linked_account.id,
            "manager_role": "account_administrator",
            "portal_role": None,
            "allow_manager_browser_data_access": False,
        }
        for linked_account in (account, inherited_account, second_account)
    ]
    first = client.post(
        "/api/admin/groups",
        json=_group_create_payload(
            name="Operators A",
            description="description-only",
            user_ids=[alice.id],
            account_links=account_links,
            s3_user_links=[{
                "s3_user_id": s3_user.id,
                "manager_access": True,
                "allow_manager_browser_data_access": False,
            }],
            s3_connection_ids=[connection.id],
            openstack_cloud_ids=[cloud.id],
        ),
    )
    second = client.post(
        "/api/admin/groups",
        json=_group_create_payload(
            name="Operators B",
            user_ids=[bob.id],
            account_links=account_links[:1],
        ),
    )
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    group_a, group_b = first.json()["id"], second.json()["id"]
    db_session.add_all(
        [
            UserS3Account(
                user_id=user.id,
                account_id=linked_account.id,
                manager_role="account_administrator",
            )
            for user, linked_account in (
                (alice, account), (alice, second_account), (bob, account)
            )
        ]
        + [
            UserS3User(user_id=alice.id, s3_user_id=s3_user.id),
            UserS3Connection(user_id=alice.id, s3_connection_id=connection.id),
        ]
    )
    db_session.commit()

    groups = UiGroupQueryService(db_session)
    users = UserQueryService(db_session)
    for service, request_type, expected in (
        (groups.list_groups_page, UiGroupListingRequest, [group_a, group_b]),
        (users.list_users_page, AdminUserListingRequest, [alice.id, bob.id]),
    ):
        page_one = service(request_type(search="STORAGE-MATCH", page=1, page_size=1))
        page_two = service(request_type(search="STORAGE-MATCH", page=2, page_size=1))
        assert page_one.total == page_two.total == 2
        assert page_one.has_next and not page_two.has_next
        assert [page_one.items[0].id, page_two.items[0].id] == expected

    for term in (account.name, account.rgw_account_id):
        assert {item.id for item in groups.list_groups_page(UiGroupListingRequest(search=term)).items} == {
            group_a, group_b
        }
        assert {item.id for item in users.list_users_page(AdminUserListingRequest(search=term)).items} == {
            alice.id, bob.id
        }
    for term in (second_account.name, s3_user.name, s3_user.rgw_user_uid, connection.name):
        assert [item.id for item in groups.list_groups_page(UiGroupListingRequest(search=term)).items] == [group_a]
        assert [item.id for item in users.list_users_page(AdminUserListingRequest(search=term)).items] == [alice.id]
    for term in (inherited_account.name, cloud.name, "description-only", alice.email):
        assert [item.id for item in groups.list_groups_page(UiGroupListingRequest(search=term)).items] == [group_a]
    for term in (inherited_account.name, cloud.name):
        assert users.list_users_page(AdminUserListingRequest(search=term)).total == 0
    assert [item.id for item in users.list_users_page(
        AdminUserListingRequest(search="Operators A")
    ).items] == [alice.id]
    assert groups.list_groups_page(UiGroupListingRequest(search="unknown-resource")).total == 0
    assert users.list_users_page(AdminUserListingRequest(search="unknown-resource")).total == 0


def test_ui_group_listings_share_stable_case_insensitive_order(client: TestClient, db_session):
    created = [
        client.post("/api/admin/groups", json=_group_create_payload(name=name)).json()
        for name in ("Zulu", "alpha", "Beta")
    ]
    tied_at = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    db_session.execute(
        update(UiGroup)
        .where(UiGroup.id.in_([item["id"] for item in created]))
        .values(created_at=tied_at)
        .execution_options(synchronize_session=False)
    )
    db_session.commit()

    options = client.get(
        "/api/admin/groups/options",
        params={"page_size": 10},
    )
    paginated = client.get(
        "/api/admin/groups",
        params={"sort_by": "name", "sort_dir": "asc", "page_size": 10},
    )
    paginated_desc = client.get(
        "/api/admin/groups",
        params={"sort_by": "name", "sort_dir": "desc", "page_size": 10},
    )
    created_desc = client.get(
        "/api/admin/groups",
        params={"sort_by": "created_at", "sort_dir": "desc", "page_size": 10},
    )

    assert options.status_code == paginated.status_code == paginated_desc.status_code == created_desc.status_code == 200
    assert [item["name"] for item in options.json()["items"]] == ["alpha", "Beta", "Zulu"]
    assert [item["name"] for item in paginated.json()["items"]] == ["alpha", "Beta", "Zulu"]
    assert [item["name"] for item in paginated_desc.json()["items"]] == ["Zulu", "Beta", "alpha"]
    assert [item["id"] for item in created_desc.json()["items"]] == sorted(
        [item["id"] for item in created],
        reverse=True,
    )


@pytest.mark.parametrize(
    "params",
    [
        {"sort_by": "members"},
        {"sort_dir": "sideways"},
    ],
)
def test_ui_group_listing_rejects_unsupported_sort_contract(
    client: TestClient,
    params: dict[str, str],
):
    response = client.get("/api/admin/groups", params=params)

    assert response.status_code == 422, response.text


def test_ui_group_avatar_supports_presets_upload_and_initials_fallback(client: TestClient, db_session):
    created = client.post(
        "/api/admin/groups",
        json=_group_create_payload(
            name="Research Operators",
            avatar_source="preset",
            avatar_icon="academic",
        ),
    )
    assert created.status_code == 201, created.text
    group_id = created.json()["id"]
    assert created.json()["avatar"] == {
        "source": "preset",
        "initials": "RO",
        "icon": "academic",
        "url": None,
        "updated_at": created.json()["avatar"]["updated_at"],
    }

    options = client.get("/api/admin/groups/options", params={"page_size": 100})
    assert options.status_code == 200, options.text
    assert next(item for item in options.json()["items"] if item["id"] == group_id)["avatar"]["icon"] == "academic"

    uploaded = client.put(
        f"/api/admin/groups/{group_id}/avatar",
        files={"file": ("group.png", PNG_1X1, "image/png")},
    )
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["avatar"]["source"] == "uploaded"
    assert uploaded.json()["avatar"]["url"].startswith(f"/admin/groups/{group_id}/avatar?v=")

    image = client.get(f"/api/admin/groups/{group_id}/avatar")
    assert image.status_code == 200
    assert image.content == PNG_1X1
    assert image.headers["content-type"] == "image/png"

    deleted = client.delete(f"/api/admin/groups/{group_id}/avatar")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["avatar"]["source"] == "initials"
    assert deleted.json()["avatar"]["initials"] == "RO"
    assert client.get(f"/api/admin/groups/{group_id}/avatar").status_code == 404


def test_ui_group_avatar_upload_rolls_back_when_commit_fails(
    client: TestClient,
    db_session,
):
    created = client.post(
        "/api/admin/groups",
        json=_group_create_payload(name="Rollback Avatar Group"),
    )
    assert created.status_code == 201, created.text
    group = db_session.get(UiGroup, created.json()["id"])
    assert group is not None
    with fail_next_transaction_commit(db_session):
        with pytest.raises(RuntimeError, match="commit failed"):
            AssetService(db_session).store_group_avatar_image(
                group,
                PNG_1X1,
                "image/png",
            )

    db_session.expire_all()
    asset = db_session.scalars(
        select(UiAsset).where(
            UiAsset.owner_ui_group_id == group.id,
        )
    ).first()
    assert asset is not None
    assert asset.content is None
    assert asset.content_type is None
    assert asset.source == "initials"


def test_ui_group_avatar_upload_retries_sqlite_busy_snapshot(
    client: TestClient,
    db_session,
):
    created = client.post(
        "/api/admin/groups",
        json=_group_create_payload(name="Busy Avatar Group"),
    )
    assert created.status_code == 201, created.text
    group = db_session.get(UiGroup, created.json()["id"])
    assert group is not None

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE ui_assets SET",
    ) as statements:
        AssetService(db_session).store_group_avatar_image(
            group,
            PNG_1X1,
            "image/png",
        )

    assert len(statements) == 2
    asset = db_session.scalars(
        select(UiAsset).where(
            UiAsset.owner_ui_group_id == group.id,
        )
    ).first()
    assert asset is not None
    assert asset.content == PNG_1X1
    assert asset.content_type == "image/png"
    assert asset.source == "uploaded"


def test_ui_group_patch_clears_nullable_description_and_stale_avatar_icon(client: TestClient, db_session):
    created = client.post(
        "/api/admin/groups",
        json=_group_create_payload(
            name="Nullable group fields",
            description="Temporary description",
            avatar_source="preset",
            avatar_icon="academic",
        ),
    )
    assert created.status_code == 201, created.text
    group_id = created.json()["id"]

    updated = client.patch(
        f"/api/admin/groups/{group_id}",
        json={"description": None, "avatar_source": "initials", "avatar_icon": None},
    )

    assert updated.status_code == 200, updated.text
    assert updated.json()["description"] is None
    assert updated.json()["avatar"]["source"] == "initials"
    assert updated.json()["avatar"]["icon"] is None
    group = db_session.get(UiGroup, group_id)
    assert group is not None
    assert group.description is None
    asset = db_session.scalars(
        select(UiAsset).where(
            UiAsset.owner_ui_group_id == group_id,
        )
    ).first()
    assert asset is not None
    assert asset.preset is None


def test_ui_group_avatar_rejects_unsupported_content(client: TestClient):
    created = client.post(
        "/api/admin/groups",
        json=_group_create_payload(name="Unsafe Image Group"),
    )
    group_id = created.json()["id"]
    response = client.put(
        f"/api/admin/groups/{group_id}/avatar",
        files={"file": ("group.svg", b"<svg/>", "image/svg+xml")},
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Avatar image must be a PNG or JPEG file."


def test_ui_group_effective_access_is_inherited_without_overwriting_direct_user_fields(client: TestClient, db_session):
    user = _user(db_session, role=UserRole.UI_USER.value)
    account = _account(db_session)
    s3_user = _s3_user(db_session)
    connection = _connection(db_session, creator_id=user.id, shared=True, access_manager=True)
    db_session.add(
            UserS3Account(
                user_id=user.id,
                account_id=account.id,
                manager_role=None,
                portal_role=PortalAccountRole.PORTAL_USER.value,
            )
    )
    db_session.commit()

    response = client.post(
        "/api/admin/groups",
        json=_group_create_payload(**{
            "name": "Inherited operators",
            "can_access_storage_ops": True,
            "browser_advanced_features_enabled": True,
            "can_create_manual_private_connections": True,
            "allow_multisite_endpoint_switching": True,
            "manager_tool_access": {
                "bucket_compare": True,
                "bucket_integrity_check": False,
                "bucket_migration": True,
                "bucket_purge": True,
                "feature_rules": True,
            },
            "user_ids": [user.id],
            "account_links": [
                {
                    "account_id": account.id,
                    "manager_role": ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
                    "portal_role": None,
                        "allow_manager_browser_data_access": False,
                }
            ],
                "s3_user_links": [
                    {
                        "s3_user_id": s3_user.id,
                        "manager_access": True,
                        "allow_manager_browser_data_access": False,
                    }
                ],
            "s3_connection_ids": [connection.id],
        }),
    )
    assert response.status_code == 201, response.text

    out = UserOutputService(db_session).to_out(user)
    assert out.can_access_storage_ops is False
    assert out.browser_advanced_features_enabled is False
    assert out.can_create_manual_private_connections is False
    assert out.allow_multisite_endpoint_switching is False
    assert out.manager_tool_access.bucket_compare is False
    assert out.effective_access is not None
    assert out.effective_access.can_access_storage_ops is True
    assert out.effective_access.browser_advanced_features_enabled is True
    assert out.effective_access.can_create_manual_private_connections is True
    assert out.effective_access.allow_multisite_endpoint_switching is True
    assert out.effective_access.group_can_access_storage_ops is True
    assert out.effective_access.group_can_create_manual_private_connections is True
    assert out.effective_access.group_allow_multisite_endpoint_switching is True
    assert out.effective_access.group_browser_advanced_features_enabled is True
    assert out.effective_access.manager_tool_access.bucket_compare is True
    assert out.effective_access.manager_tool_access.bucket_migration is True
    assert out.effective_access.manager_tool_access.bucket_purge is True
    assert out.effective_access.manager_tool_access.feature_rules is True
    assert out.effective_access.group_manager_tool_access.bucket_compare is True
    assert out.effective_access.group_manager_tool_access.bucket_migration is True
    assert out.effective_access.group_manager_tool_access.bucket_purge is True
    assert out.effective_access.group_manager_tool_access.feature_rules is True
    assert "bucket_quota" not in out.effective_access.manager_tool_access.model_dump()
    assert "ceph_s3_user_keys" not in out.effective_access.manager_tool_access.model_dump()
    effective_payload = out.effective_access.model_dump()
    assert "accounts" not in effective_payload
    assert "s3_users" not in effective_payload
    assert "manager_browser_s3_users" not in effective_payload
    assert "s3_connections" not in effective_payload
    effective_account = out.effective_access.account_links[0]
    assert "browser_mode" not in effective_account.model_dump()
    assert effective_account.manager_role == ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value
    assert effective_account.portal_role == PortalAccountRole.PORTAL_USER.value
    assert effective_account.provenance.direct_manager_role is None
    assert effective_account.provenance.direct_portal_role == PortalAccountRole.PORTAL_USER.value
    assert effective_account.provenance.direct_determines_effective_manager_role is False
    assert effective_account.provenance.direct_determines_effective_portal_role is True
    assert len(effective_account.provenance.groups) == 1
    assert effective_account.provenance.groups[0].manager_role == ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value
    assert effective_account.provenance.groups[0].portal_role is None
    assert effective_account.provenance.groups[0].determines_effective_manager_role is True
    assert effective_account.provenance.groups[0].determines_effective_portal_role is False
    assert [details.id for details in out.effective_access.s3_user_associations] == [s3_user.id]
    assert [details.id for details in out.effective_access.s3_connection_associations] == [connection.id]
    # The canonical account projection merges the direct and inherited axes:
    # the group grants the Manager role, the direct link the Portal role.
    assert [
        (item.account_id, item.name, item.manager_role, item.portal_role)
        for item in out.effective_access.account_associations
    ] == [(account.id, account.name, ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value, PortalAccountRole.PORTAL_USER.value)]

    account_ctx = dependencies.get_s3_execution_context(
        request=SimpleNamespace(
            url=SimpleNamespace(path="/api/manager/buckets"), headers={}, state=SimpleNamespace()
        ),
        context_ref=str(account.id),
        actor=user,
        db=db_session,
    )
    assert account_ctx.id == account.id

    contexts = execution_contexts.list_execution_contexts(workspace="manager", user=user, db=db_session)
    context_ids = {context.id for context in contexts}
    assert str(account.id) in context_ids
    assert f"s3u-{s3_user.id}" in context_ids
    assert f"conn-{connection.id}" in context_ids


def test_group_ceph_admin_grant_requires_superadmin(client: TestClient, db_session):
    admin_user = User(
        id=7001,
        email="admin-ui-group@example.com",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_ADMIN.value,
    )
    app.dependency_overrides[dependencies.get_current_ui_admin] = lambda: admin_user

    response = client.post(
        "/api/admin/groups",
        json=_group_create_payload(name="Ceph admins", can_access_ceph_admin=True),
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "Only superadmin users can grant privileged Ceph access"


def test_group_payload_rejects_removed_bucket_quota_permission(client: TestClient, db_session):
    admin_user = User(
        id=7002,
        email="admin-ui-group-quota@example.com",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_ADMIN.value,
    )
    app.dependency_overrides[dependencies.get_current_ui_admin] = lambda: admin_user

    response = client.post(
        "/api/admin/groups",
        json=_group_create_payload(
            name="Quota operators",
            manager_tool_access={"bucket_quota": True},
        ),
    )

    assert response.status_code == 422


def test_effective_ceph_admin_requires_user_admin_role(client: TestClient, db_session):
    ui_user = _user(db_session, email="plain-ui-user@example.com", role=UserRole.UI_USER.value)
    ui_admin = _user(db_session, email="admin-ui-user@example.com", role=UserRole.UI_ADMIN.value)

    response = client.post(
        "/api/admin/groups",
        json=_group_create_payload(
            name="Ceph group",
            can_access_ceph_admin=True,
            user_ids=[ui_user.id, ui_admin.id],
        ),
    )
    assert response.status_code == 201, response.text

    service = EffectiveAccessService(db_session)
    assert service.resolve_user(ui_user).can_access_ceph_admin is False
    assert service.resolve_user(ui_admin).can_access_ceph_admin is True
    ui_user_out = UserOutputService(db_session).to_out(ui_user)
    ui_admin_out = UserOutputService(db_session).to_out(ui_admin)
    assert ui_user_out.effective_access.group_can_access_ceph_admin is False
    assert ui_admin_out.effective_access.group_can_access_ceph_admin is True

    with_dependencies = dependencies.get_current_ceph_admin(user=ui_admin, db=db_session)
    assert with_dependencies.id == ui_admin.id
    try:
        dependencies.get_current_ceph_admin(user=ui_user, db=db_session)
    except HTTPException as exc:
        assert exc.status_code == 403
    else:
        raise AssertionError("plain UI user should not inherit effective Ceph Admin access")



@pytest.fixture(autouse=True)
def _available_manager_features(db_session):
    enable_manager_features(db_session)

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import sqlalchemy as sa

from app.db import (
    S3Account,
    S3Connection,
    S3User,
    StorageEndpoint,
    TagDefinition,
    User,
    UserS3Account,
    UserS3Connection,
    UserS3User,
)
from app.core.domain_enums import ManagerAccountRole, StorageProvider, UserRole
from app.main import app
from app.models.app_settings import AppSettings, GeneralSettings
from app.models.s3_account import S3AccountListingRequest
from app.models.s3_connection_admin import S3ConnectionAdminListingRequest
from app.models.s3_user import S3UserListingRequest
from app.routers import dependencies
from app.services.admin_s3_connections_read_service import AdminS3ConnectionsReadService
from app.services import app_settings_service
from app.services.ceph_admin_endpoint_service import CephAdminEndpointService
from app.services.execution_context_catalog_service import ExecutionContextCatalogService
from app.services.s3_account_query_service import S3AccountQueryService
from app.services.s3_connection_query_service import S3ConnectionQueryService
from app.services.s3_user_query_service import S3UserQueryService
from app.services.storage_endpoint_query_service import StorageEndpointQueryService
from app.services.tags_service import TagsService
from app.utils.tagging import TAG_DOMAIN_ADMIN_MANAGED, TAG_DOMAIN_ENDPOINT, TAG_DOMAIN_PRIVATE_CONNECTION_USER
from fastapi.testclient import TestClient
from tests.s3_connection_factory import custom_endpoint_fields
from tests.service_identity_helpers import service_identity
from tests.storage_endpoint_features import persisted_endpoint_features


def _ui_admin(user_id: int, email: str) -> User:
    return User(
        id=user_id,
        email=email,
        full_name=email.split("@", 1)[0],
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_ADMIN.value,
    )


def _endpoint(db_session, name: str = "tags-endpoint") -> StorageEndpoint:
    endpoint = StorageEndpoint(
        name=name,
        endpoint_url=f"https://{name}.example.test",
        provider=StorageProvider.CEPH.value,
        features=persisted_endpoint_features(),
        is_default=False,
        is_editable=True,
    )
    db_session.add(endpoint)
    db_session.commit()
    db_session.refresh(endpoint)
    return endpoint


def _account(db_session, endpoint_id: int, name: str = "tags-account") -> S3Account:
    account = S3Account(
        name=name,
        rgw_account_id=f"RGW-{name.upper()}",
        rgw_user_uid=f"rgw-{name.lower()}-admin",
        rgw_access_key=f"AK-{name.upper()}",
        rgw_secret_key=f"SK-{name.upper()}",
        storage_endpoint_id=endpoint_id,
    )
    db_session.add(account)
    db_session.commit()
    db_session.refresh(account)
    return account


def _s3_user(db_session, endpoint_id: int, name: str = "tags-user") -> S3User:
    s3_user = S3User(
        name=name,
        rgw_user_uid=f"{name}-uid",
        rgw_access_key=f"AK-{name.upper()}",
        rgw_secret_key=f"SK-{name.upper()}",
        storage_endpoint_id=endpoint_id,
    )
    db_session.add(s3_user)
    db_session.commit()
    db_session.refresh(s3_user)
    return s3_user


def _private_connection(db_session, owner_user_id: int, name: str) -> S3Connection:
    row = S3Connection(
        created_by_user_id=owner_user_id,
        name=name,
        is_shared=False,
        is_active=True,
        access_manager=False,
        access_browser=True,
        **custom_endpoint_fields(f"https://{name}.example.test"),
        access_key_id=f"AK-{name.upper()}",
        secret_access_key=f"SK-{name.upper()}",
        capabilities={"can_manage_iam": False},
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def test_tags_service_propagates_admin_managed_color_updates_across_entities(db_session):
    endpoint = _endpoint(db_session, name="admin-managed-endpoint")
    account = _account(db_session, endpoint.id, name="admin-managed-account")
    s3_user = _s3_user(db_session, endpoint.id, name="admin-managed-user")
    service = TagsService(db_session)

    service.replace_account_tags(account, [{"label": "prod", "color_key": "amber"}])
    service.replace_s3_user_tags(s3_user, [{"label": "prod", "color_key": "blue"}])

    assert [tag.label for tag in service.get_tags(account)] == ["prod"]
    assert [tag.color_key for tag in service.get_tags(account)] == ["blue"]
    assert [tag.scope for tag in service.get_tags(account)] == ["standard"]
    assert [tag.color_key for tag in service.get_tags(s3_user)] == ["blue"]
    assert [tag.scope for tag in service.get_tags(s3_user)] == ["standard"]

    definitions = service.list_definitions(domain_kind=TAG_DOMAIN_ADMIN_MANAGED, owner_user_id=None)
    assert len(definitions) == 1
    assert definitions[0].label == "prod"
    assert definitions[0].color_key == "blue"
    assert definitions[0].scope == "standard"


def test_tags_service_isolates_private_tag_colors_per_owner(db_session):
    owner_a = _ui_admin(4101, "owner-a@example.test")
    owner_b = _ui_admin(4102, "owner-b@example.test")
    db_session.add_all([owner_a, owner_b])
    db_session.commit()

    connection_a = _private_connection(db_session, owner_a.id, "private-a")
    connection_b = _private_connection(db_session, owner_b.id, "private-b")
    service = TagsService(db_session)

    service.replace_connection_tags(connection_a, [{"label": "prod", "color_key": "amber"}])
    service.replace_connection_tags(connection_b, [{"label": "prod", "color_key": "blue"}])

    assert [tag.color_key for tag in service.get_tags(connection_a)] == ["amber"]
    assert [tag.color_key for tag in service.get_tags(connection_b)] == ["blue"]

    owner_a_catalog = service.list_definitions(domain_kind=TAG_DOMAIN_PRIVATE_CONNECTION_USER, owner_user_id=owner_a.id)
    owner_b_catalog = service.list_definitions(domain_kind=TAG_DOMAIN_PRIVATE_CONNECTION_USER, owner_user_id=owner_b.id)
    assert [(item.label, item.color_key, item.scope) for item in owner_a_catalog] == [("prod", "amber", "standard")]
    assert [(item.label, item.color_key, item.scope) for item in owner_b_catalog] == [("prod", "blue", "standard")]
    assert db_session.scalar(
        sa.select(sa.func.count()).select_from(TagDefinition).where(
            TagDefinition.domain_kind == TAG_DOMAIN_PRIVATE_CONNECTION_USER
        )
    ) == 2


def test_storage_list_tag_projections_use_one_query_per_batch(db_session):
    owner = _ui_admin(4101, "batch-owner@example.test")
    other_owner = _ui_admin(4102, "batch-other@example.test")
    db_session.add_all([owner, other_owner])
    db_session.commit()
    owner_id = owner.id
    service = TagsService(db_session)
    expected = []
    for index in range(3):
        name = f"batch-{index}"
        endpoint = _endpoint(db_session, name=name)
        endpoint.ceph_admin_allowed = True
        endpoint.service_identities.append(
            service_identity("ceph_admin", "AK-CEPH-ADMIN", "SK-CEPH-ADMIN")
        )
        account = _account(db_session, endpoint.id, name=name)
        s3_user = _s3_user(db_session, endpoint.id, name=name)
        private = _private_connection(db_session, owner_id, name=name)
        shared = _private_connection(db_session, other_owner.id, name=name)
        shared.is_shared = True
        tags = [{"label": f"{name}-z"}, {"label": f"{name}-a"}]
        service.replace_storage_endpoint_tags(endpoint, tags)
        service.replace_account_tags(account, tags)
        service.replace_s3_user_tags(s3_user, tags)
        service.replace_connection_tags(private, tags)
        service.replace_connection_tags(shared, tags)
        expected.append((name, [f"{name}-z", f"{name}-a"]))
    hidden = _private_connection(db_session, other_owner.id, name="hidden")
    service.replace_connection_tags(hidden, [{"label": "hidden"}])
    db_session.commit()

    readers = (
        lambda: S3AccountQueryService(db_session).list_accounts(
            include_usage_stats=False, include_quota=False, include_rgw_details=False,
        ),
        lambda: S3AccountQueryService(db_session).list_accounts_page(S3AccountListingRequest()).items,
        lambda: S3UserQueryService(db_session).list_users(),
        lambda: S3UserQueryService(db_session).list_users_page(S3UserListingRequest()).items,
        lambda: AdminS3ConnectionsReadService(db_session).list(S3ConnectionAdminListingRequest()).items,
        lambda: S3ConnectionQueryService(db_session).list_owned_private(owner_id),
        lambda: StorageEndpointQueryService(db_session).list_endpoints(),
        lambda: CephAdminEndpointService(db_session).list_endpoints(),
    )
    tag_queries = []

    def capture_sql(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT") and any(
            table in statement
            for table in ("tag_definitions", "storage_endpoint_tags", "s3_account_tags", "s3_user_tags", "s3_connection_tags")
        ):
            tag_queries.append(statement)

    sa.event.listen(db_session.bind, "before_cursor_execute", capture_sql)
    try:
        for read in readers:
            db_session.expunge_all()
            tag_queries.clear()
            items = read()
            assert [(item.name, [tag.label for tag in item.tags]) for item in items] == expected
            assert len(tag_queries) == 1, tag_queries
    finally:
        sa.event.remove(db_session.bind, "before_cursor_execute", capture_sql)


def test_admin_tag_definitions_api_respects_domain_permissions(client: TestClient, db_session):
    endpoint = _endpoint(db_session, name="catalog-endpoint")
    account = _account(db_session, endpoint.id, name="catalog-account")
    service = TagsService(db_session)

    service.replace_storage_endpoint_tags(endpoint, [{"label": "rgw-a", "color_key": "violet"}])
    service.replace_account_tags(account, [{"label": "finance", "color_key": "emerald"}])
    db_session.commit()

    admin_managed_resp = client.get("/api/admin/tag-definitions", params={"domain": "admin_managed"})
    assert admin_managed_resp.status_code == 200, admin_managed_resp.text
    assert [(item["label"], item["color_key"], item["scope"]) for item in admin_managed_resp.json()["items"]] == [
        ("finance", "emerald", "standard")
    ]

    endpoint_resp = client.get("/api/admin/tag-definitions", params={"domain": "endpoint"})
    assert endpoint_resp.status_code == 200, endpoint_resp.text
    assert [(item["label"], item["color_key"], item["scope"]) for item in endpoint_resp.json()["items"]] == [
        ("rgw-a", "violet", "standard")
    ]

    app.dependency_overrides[dependencies.get_current_ui_admin] = lambda: _ui_admin(5001, "admin@example.test")
    admin_endpoint_resp = client.get("/api/admin/tag-definitions", params={"domain": "endpoint"})
    assert admin_endpoint_resp.status_code == 403, admin_endpoint_resp.text

    admin_managed_as_admin_resp = client.get("/api/admin/tag-definitions", params={"domain": "admin_managed"})
    assert admin_managed_as_admin_resp.status_code == 200, admin_managed_as_admin_resp.text
    assert [(item["label"], item["color_key"], item["scope"]) for item in admin_managed_as_admin_resp.json()["items"]] == [
        ("finance", "emerald", "standard")
    ]


def test_private_connection_tag_definitions_api_isolated_by_owner(client: TestClient, db_session):
    owner_a = _ui_admin(6101, "private-owner-a@example.test")
    owner_b = _ui_admin(6102, "private-owner-b@example.test")
    db_session.add_all([owner_a, owner_b])
    db_session.commit()

    connection_a = _private_connection(db_session, owner_a.id, "private-catalog-a")
    connection_b = _private_connection(db_session, owner_b.id, "private-catalog-b")
    service = TagsService(db_session)
    service.replace_connection_tags(connection_a, [{"label": "ops", "color_key": "orange"}])
    service.replace_connection_tags(connection_b, [{"label": "ops", "color_key": "sky"}])
    db_session.commit()

    app.dependency_overrides[dependencies.get_current_account_user] = lambda: owner_a
    owner_a_resp = client.get("/api/connections/tag-definitions")
    assert owner_a_resp.status_code == 200, owner_a_resp.text
    assert [(item["label"], item["color_key"], item["scope"]) for item in owner_a_resp.json()["items"]] == [
        ("ops", "orange", "standard")
    ]

    app.dependency_overrides[dependencies.get_current_account_user] = lambda: owner_b
    owner_b_resp = client.get("/api/connections/tag-definitions")
    assert owner_b_resp.status_code == 200, owner_b_resp.text
    assert [(item["label"], item["color_key"], item["scope"]) for item in owner_b_resp.json()["items"]] == [
        ("ops", "sky", "standard")
    ]


def test_execution_contexts_selector_hides_administrative_tags(client: TestClient, db_session, monkeypatch):
    user = _ui_admin(7101, "selector-user@example.test")
    db_session.add(user)
    db_session.commit()

    endpoint = _endpoint(db_session, name="selector-endpoint")
    account = _account(db_session, endpoint.id, name="selector-account")
    db_session.add(
        UserS3Account(
            user_id=user.id,
            account_id=account.id,
            manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
            portal_role=None,
        )
    )
    db_session.commit()

    service = TagsService(db_session)
    service.replace_storage_endpoint_tags(
        endpoint,
        [
            {"label": "ceph", "color_key": "slate", "scope": "standard"},
            {"label": "internal", "color_key": "rose", "scope": "administrative"},
        ],
    )
    service.replace_account_tags(
        account,
        [
            {"label": "finance", "color_key": "emerald", "scope": "standard"},
            {"label": "cost", "color_key": "amber", "scope": "administrative"},
        ],
    )
    db_session.commit()

    app.dependency_overrides[dependencies.get_current_account_user] = lambda: user
    monkeypatch.setattr(
        "app.services.s3_account_metrics_service.S3AccountMetricsService.get_limits",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("Execution context catalog must stay local")),
    )
    response = client.get("/api/me/execution-contexts", params={"workspace": "manager"})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert len(payload) == 1
    assert [(item["label"], item["scope"]) for item in payload[0]["tags"]] == [("finance", "standard")]
    assert [(item["label"], item["scope"]) for item in payload[0]["endpoint_tags"]] == [("ceph", "standard")]


def test_execution_context_catalogue_batches_resource_and_endpoint_tags(db_session, monkeypatch):
    settings = AppSettings(general=GeneralSettings(
        managed_rgw_users_enabled=True,
        shared_s3_connections_enabled=True,
        private_s3_connections_enabled=True,
        allow_shared_identity_access=True,
    ))
    monkeypatch.setattr(app_settings_service, "load_app_settings_for_db", lambda _db: settings)
    user = _ui_admin(7301, "catalogue-owner@example.test")
    other_owner = _ui_admin(7302, "catalogue-other@example.test")
    db_session.add_all([user, other_owner])
    db_session.commit()
    user_id = user.id
    tags_service = TagsService(db_session)
    expected = {}

    def add_tags(parent, replace_tags, context_id, endpoint=None):
        replace_tags(parent, [
            {"label": "z-visible"},
            {"label": "hidden", "scope": "administrative"},
            {"label": "a-visible"},
        ])
        endpoint_labels = []
        if endpoint is not None:
            endpoint_labels = [f"{endpoint.name}-visible"]
            tags_service.replace_storage_endpoint_tags(endpoint, [
                {"label": endpoint_labels[0]},
                {"label": "endpoint-hidden", "scope": "administrative"},
            ])
        expected[context_id] = (["z-visible", "a-visible"], endpoint_labels)

    for index in range(3):
        endpoint = _endpoint(db_session, f"account-endpoint-{index}")
        account = _account(db_session, endpoint.id, f"catalogue-account-{index}")
        db_session.add(UserS3Account(
            user_id=user_id, account_id=account.id,
            manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
            browser_mode="account_root",
        ))
        add_tags(account, tags_service.replace_account_tags, str(account.id), endpoint)

        endpoint = _endpoint(db_session, f"user-endpoint-{index}")
        s3_user = _s3_user(db_session, endpoint.id, f"catalogue-user-{index}")
        db_session.add(UserS3User(
            user_id=user_id, s3_user_id=s3_user.id,
            manager_access=True, browser_mode="shared_key",
        ))
        add_tags(s3_user, tags_service.replace_s3_user_tags, f"s3u-{s3_user.id}", endpoint)

        endpoint = _endpoint(db_session, f"connection-endpoint-{index}")
        connection = S3Connection(
            created_by_user_id=other_owner.id, name=f"catalogue-shared-{index}",
            storage_endpoint_id=endpoint.id, is_shared=True, access_manager=True,
            access_key_id="AK", secret_access_key="SK",
        )
        db_session.add(connection)
        db_session.flush()
        db_session.add(UserS3Connection(
            user_id=user_id, s3_connection_id=connection.id,
            manager_access=True, browser_access=True,
        ))
        add_tags(connection, tags_service.replace_connection_tags, f"conn-{connection.id}", endpoint)

    private = _private_connection(db_session, user_id, "catalogue-private")
    private.access_manager = True
    # Private tags belong to their owner and custom endpoints have no endpoint tags.
    tags_service.replace_connection_tags(private, [{"label": "private-visible"}])
    expected[f"conn-{private.id}"] = (["private-visible"], [])
    hidden = _private_connection(db_session, other_owner.id, "catalogue-hidden")
    hidden.access_manager = True
    tags_service.replace_connection_tags(hidden, [{"label": "private-hidden"}])
    db_session.commit()

    tag_tables = ("s3_account_tags", "s3_user_tags", "s3_connection_tags", "storage_endpoint_tags")
    tag_queries = []

    def capture_sql(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT") and any(
            table in statement for table in (*tag_tables, "tag_definitions")
        ):
            tag_queries.append(statement)

    sa.event.listen(db_session.bind, "before_cursor_execute", capture_sql)
    try:
        for workspace in ("manager", "browser"):
            db_session.expunge_all()
            actor = db_session.get(User, user_id)
            tag_queries.clear()
            contexts = ExecutionContextCatalogService(db_session).list_contexts(actor, workspace=workspace)
            assert {
                context.id: ([tag.label for tag in context.tags], [tag.label for tag in context.endpoint_tags])
                for context in contexts
            } == expected
            assert len(tag_queries) == 6, tag_queries
            assert [sum(table in query for query in tag_queries) for table in tag_tables] == [1, 1, 1, 3]
    finally:
        sa.event.remove(db_session.bind, "before_cursor_execute", capture_sql)


def test_ceph_admin_endpoint_selector_hides_administrative_tags(client: TestClient, db_session):
    admin = User(
        id=7201,
        email="ceph-admin@example.test",
        full_name="ceph-admin",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_SUPERADMIN.value,
    )
    db_session.add(admin)
    db_session.commit()
    endpoint = _endpoint(db_session, name="ceph-selector-endpoint")
    endpoint.ceph_admin_allowed = True
    endpoint.service_identities.append(
        service_identity("ceph_admin", "AK-CEPH-ADMIN", "SK-CEPH-ADMIN")
    )
    service = TagsService(db_session)
    service.replace_storage_endpoint_tags(
        endpoint,
        [
            {"label": "rgw-a", "color_key": "violet", "scope": "standard"},
            {"label": "ops-note", "color_key": "orange", "scope": "administrative"},
        ],
    )
    db_session.commit()

    app.dependency_overrides[dependencies.get_current_ceph_admin] = lambda: admin
    app.dependency_overrides[dependencies.require_ceph_admin_enabled] = lambda: None
    response = client.get("/api/ceph-admin/endpoints")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert len(payload) == 1
    assert [(item["label"], item["scope"]) for item in payload[0]["tags"]] == [("rgw-a", "standard")]

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations


import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.core.domain_errors import S3ConnectionConflictError, S3ConnectionNotFoundError
from pydantic import ValidationError

from app.db import (
    BrowserFavorite,
    BucketMigration,
    BucketUsageStatsSnapshot,
    ManagedPrivateAccess,
    S3Connection,
    StorageEndpoint,
    TagDefinition,
    UiGroup,
    UiGroupS3Connection,
    User,
    UserS3Connection,
)
from app.core.domain_enums import StorageProvider, UserRole
from app.models.s3_connection import (
    S3ConnectionCreate,
    S3ConnectionCredentialsUpdate,
    S3ConnectionCredentialsValidationRequest,
    S3ConnectionUpdate,
)
from app.models.s3_connection_admin import S3ConnectionAdminCreate, S3ConnectionAdminUpdate
from app.services.effective_access_service import EffectiveAccessService
from app.services.s3_connection_query_service import S3ConnectionQueryService
from app.services.s3_connections_service import (
    S3_CONNECTION_NAME_CONFLICT_ERROR,
    S3ConnectionsService,
)
from app.services.tags_service import TagsService
from tests.db_transaction_test_utils import fail_next_sqlite_statement_with_busy_snapshot
from tests.feature_policy_fixtures import enable_manager_features
from tests.s3_connection_factory import custom_endpoint_fields
from tests.storage_endpoint_features import persisted_endpoint_features


def _user(db_session, email: str) -> User:
    user = User(email=email, hashed_password="x", role=UserRole.UI_USER.value, is_active=True)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _endpoint(db_session) -> StorageEndpoint:
    endpoint = StorageEndpoint(
        name="conn-endpoint",
        endpoint_url="https://s3-endpoint.example.test",
        region="eu-west-1",
        provider=StorageProvider.OTHER.value,
        features=persisted_endpoint_features(provider=StorageProvider.OTHER, region="eu-west-1"),
        verify_tls=False,
        is_default=False,
        is_editable=True,
    )
    db_session.add(endpoint)
    db_session.commit()
    db_session.refresh(endpoint)
    return endpoint


def _create_row(db_session, **kwargs) -> S3Connection:
    endpoint_fields = (
        custom_endpoint_fields("https://existing.example.test", region="eu-west-1")
        if kwargs.get("storage_endpoint_id") is None
        else {}
    )
    for field in (
        "custom_endpoint_url",
        "custom_region",
        "custom_force_path_style",
        "custom_verify_tls",
        "custom_provider",
    ):
        if field in kwargs:
            endpoint_fields[field] = kwargs[field]
    row = S3Connection(
        created_by_user_id=kwargs["created_by_user_id"],
        name=kwargs.get("name", "conn"),
        is_shared=kwargs.get("is_shared", False),
        is_active=kwargs.get("is_active", True),
        access_manager=kwargs.get("access_manager", False),
        access_browser=kwargs.get("access_browser", True),
        storage_endpoint_id=kwargs.get("storage_endpoint_id"),
        **endpoint_fields,
        access_key_id=kwargs.get("access_key_id", "AKIA-CONN-001"),
        secret_access_key=kwargs.get("secret_access_key", "SECRET-CONN-001"),
        rgw_user_uid=kwargs.get("rgw_user_uid"),
        rgw_tenant=kwargs.get("rgw_tenant"),
        rgw_account_id=kwargs.get("rgw_account_id"),
        capabilities=kwargs.get("capabilities", {"can_manage_iam": False}),
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def _update_admin_shared(
    service: S3ConnectionsService,
    row: S3Connection,
    payload: S3ConnectionAdminUpdate,
) -> S3Connection:
    plan = service.prepare_admin_shared_update(row, payload)
    return service.update_admin_shared(row, payload, plan=plan)


@pytest.mark.parametrize("principal_type", ["user", "group"])
@pytest.mark.parametrize("unchanged_axis", ["manager", "browser"])
def test_admin_shared_update_does_not_replay_unchanged_association_axis(
    db_session, principal_type, unchanged_axis,
):
    owner = _user(db_session, "association-owner@example.test")
    if principal_type == "user":
        principal = _user(db_session, "association-user@example.test")
        model = UserS3Connection
    else:
        principal = UiGroup(name="Association group")
        db_session.add(principal)
        db_session.flush()
        model = UiGroupS3Connection
    row = _create_row(db_session, created_by_user_id=owner.id, is_shared=True)
    link = model(
        **{f"{principal_type}_id": principal.id},
        s3_connection_id=row.id,
        manager_access=True,
        browser_access=True,
    )
    db_session.add(link)
    db_session.commit()
    principal_id = principal.id
    manager_ids = [principal_id, principal_id] if unchanged_axis == "manager" else []
    browser_ids = [principal_id, principal_id] if unchanged_axis == "browser" else []
    payload = S3ConnectionAdminUpdate(**{
        f"{principal_type}_ids": manager_ids,
        f"browser_{principal_type}_ids": browser_ids,
    })
    service = S3ConnectionsService(db_session)
    plan = service.prepare_admin_shared_update(row, payload)

    # A grant was revoked after authorization, while the other axis still
    # requires the requested update. The unchanged axis must not be replayed.
    setattr(link, f"{unchanged_axis}_access", False)
    db_session.commit()
    service.update_admin_shared(row, payload, plan=plan)

    assert db_session.scalar(select(model).where(model.s3_connection_id == row.id)) is None


def test_workspace_connections_and_owned_private_filter_scopes(db_session):
    enable_manager_features(db_session)
    owner = _user(db_session, "owner@example.test")
    shared_user = _user(db_session, "shared@example.test")
    other = _user(db_session, "other@example.test")

    owned_private = _create_row(
        db_session,
        created_by_user_id=owner.id,
        name="owned-private",
        access_manager=True,
    )
    _create_row(db_session, created_by_user_id=owner.id, name="inactive-private", is_active=False, access_manager=True)
    shared_row = _create_row(db_session, created_by_user_id=other.id, name="shared", is_shared=True, access_manager=True)
    _create_row(db_session, created_by_user_id=other.id, name="hidden-private", access_manager=True)
    db_session.add(UserS3Connection(user_id=shared_user.id, s3_connection_id=shared_row.id))
    db_session.commit()

    access = EffectiveAccessService(db_session)
    owner_visible = [item.name for item in access.list_workspace_connections(owner, workspace="manager")]
    assert owner_visible == ["owned-private"]
    assert access.connection_is_allowed(owner, owned_private, workspace="manager")
    assert not access.connection_is_allowed(shared_user, owned_private, workspace="manager")

    shared_visible = [item.name for item in access.list_workspace_connections(shared_user, workspace="manager")]
    assert shared_visible == ["shared"]
    assert access.connection_is_allowed(shared_user, shared_row, workspace="manager")

    queries = S3ConnectionQueryService(db_session)
    owned_private_list = [item.name for item in queries.list_owned_private(owner.id)]
    assert owned_private_list == ["inactive-private", "owned-private"]
    assert queries.list_owned_private(shared_user.id) == []


def test_historical_managed_connections_follow_standard_workspace_access_after_upgrade(db_session):
    enable_manager_features(db_session)
    owner = _user(db_session, "historical-owner@example.test")
    other = _user(db_session, "historical-other@example.test")
    source = _create_row(db_session, created_by_user_id=owner.id, name="source", access_manager=True)
    records = {}
    for kind in ("connection", "account", "s3_user"):
        # These are the persisted workspace flags after revision 0286.
        visible = kind == "connection"
        row = _create_row(
            db_session, created_by_user_id=owner.id, name=kind,
            access_manager=visible, access_browser=visible, access_key_id=f"AK-{kind}",
        )
        row.server_managed = True
        db_session.add(ManagedPrivateAccess(
            owner_user_id=owner.id, source_context_type=kind,
            source_context_id=source.id, s3_connection_id=row.id,
            remote_principal_type="rgw_user" if kind == "s3_user" else "iam_user",
            remote_principal_identifier=f"principal-{kind}", access_key_id=row.access_key_id,
            state="active", created_access_key=True,
        ))
        db_session.commit()
        records[kind] = row

    access = EffectiveAccessService(db_session)
    queries = S3ConnectionQueryService(db_session)
    for workspace in ("manager", "browser"):
        assert {row.id for row in access.list_workspace_connections(owner, workspace=workspace)} == {
            source.id, records["connection"].id,
        }
        assert access.list_workspace_connections(other, workspace=workspace) == []
    assert {row.id for row in queries.list_owned_private(owner.id)} == {source.id, records["connection"].id}
    assert queries.list_owned_private(other.id) == []

    service = S3ConnectionsService(db_session)
    connection = records["connection"]
    assert service.update(owner.id, connection.id, S3ConnectionUpdate(name="renamed")).name == "renamed"
    with pytest.raises(S3ConnectionConflictError, match="immutable"):
        service.update(owner.id, connection.id, S3ConnectionUpdate(endpoint_url="https://other.example.test"))
    for kind in ("account", "s3_user"):
        with pytest.raises(S3ConnectionConflictError, match="native S3 access"):
            service.update(owner.id, records[kind].id, S3ConnectionUpdate(access_manager=True))
    assert all(row.secret_access_key == "SECRET-CONN-001" for row in records.values())


def test_private_inventory_flag_matches_owned_private_listing(db_session):
    native = _user(db_session, "native-only@example.test")
    legacy = _user(db_session, "legacy-only@example.test")
    inactive = _user(db_session, "inactive-only@example.test")
    shared = _user(db_session, "shared-only@example.test")
    empty = _user(db_session, "empty@example.test")
    _create_row(db_session, created_by_user_id=inactive.id, name="inactive", is_active=False)
    _create_row(db_session, created_by_user_id=shared.id, name="shared", is_shared=True)
    for user, kind in ((native, "account"), (native, "s3_user"), (legacy, "connection")):
        row = _create_row(db_session, created_by_user_id=user.id, name=kind)
        row.server_managed = True
        db_session.add(ManagedPrivateAccess(
            owner_user_id=user.id, source_context_type=kind,
            source_context_id=1, s3_connection_id=row.id,
            remote_principal_type="rgw_user" if kind == "s3_user" else "iam_user",
            remote_principal_identifier=f"principal-{kind}", access_key_id=row.access_key_id,
            state="active", created_access_key=True,
        ))
    db_session.commit()

    users = [native, legacy, inactive, shared, empty]
    access = EffectiveAccessService(db_session).to_users_effective_access(users)
    queries = S3ConnectionQueryService(db_session)
    for user, expected in zip(users, (False, True, True, False, False)):
        assert access[user.id].has_owned_private_connections is expected
        assert bool(queries.list_owned_private(user.id)) is expected


def test_list_owned_private_is_sorted_case_insensitive(db_session):
    owner = _user(db_session, "owner-sort@example.test")
    other = _user(db_session, "other-sort@example.test")

    _create_row(db_session, created_by_user_id=owner.id, name="Beta")
    _create_row(db_session, created_by_user_id=owner.id, name="alpha")
    _create_row(db_session, created_by_user_id=owner.id, name="Shared", is_shared=True)
    _create_row(db_session, created_by_user_id=other.id, name="Hidden")

    queries = S3ConnectionQueryService(db_session)

    owned_private_names = [item.name for item in queries.list_owned_private(owner.id)]

    assert owned_private_names == ["alpha", "Beta"]


def test_get_owned_enforces_owner_access(db_session):
    owner = _user(db_session, "owner2@example.test")
    other = _user(db_session, "other2@example.test")
    private_row = _create_row(db_session, created_by_user_id=owner.id, name="private")
    db_session.commit()

    queries = S3ConnectionQueryService(db_session)
    assert queries.get_owned(owner.id, private_row.id).id == private_row.id

    with pytest.raises(S3ConnectionNotFoundError):
        queries.get_owned(other.id, private_row.id)


def test_create_connection_custom_endpoint_and_storage_endpoint_paths(db_session, monkeypatch):
    user = _user(db_session, "creator@example.test")
    endpoint = _endpoint(db_session)
    service = S3ConnectionsService(db_session)
    monkeypatch.setattr(
        "app.services.s3_connection_endpoint_planner.validate_user_supplied_s3_endpoint",
        lambda value, field_name="Endpoint URL": value.rstrip("/"),
    )

    monkeypatch.setattr(
        "app.services.s3_connection_capabilities_service.probe_connection_iam_options",
        lambda *_: True,
    )

    custom = service.create(
        user.id,
        S3ConnectionCreate(
            name="custom-conn",
            endpoint_url="https://custom.example.test/",
            region=" us-east-1 ",
            force_path_style=True,
            verify_tls=True,
            access_key_id="AKIA-CUSTOM-1234",
            secret_access_key="SECRET-CUSTOM",
            access_manager=True,
            access_browser=True,
            provider_hint=" other ",
        ),
    )
    assert custom.is_shared is False
    assert custom.endpoint_url == "https://custom.example.test"
    assert custom.region == "us-east-1"
    assert custom.provider_hint == "other"
    assert custom.force_path_style is True
    assert custom.verify_tls is True
    assert custom.capabilities["can_manage_iam"] is True
    assert custom.access_key_id.startswith("AKIA***")

    endpoint.force_path_style = True
    db_session.add(endpoint)
    db_session.commit()
    db_session.refresh(endpoint)

    preset_conn = service.create(
        user.id,
        S3ConnectionCreate(
            name="preset-conn",
            storage_endpoint_id=endpoint.id,
            access_key_id="AKIA-PRESET-9876",
            secret_access_key="SECRET-PRESET",
            access_manager=False,
            access_browser=True,
        ),
    )
    assert preset_conn.is_shared is False
    assert preset_conn.storage_endpoint_id == endpoint.id
    assert preset_conn.endpoint_url == endpoint.endpoint_url
    assert preset_conn.force_path_style is True
    assert preset_conn.verify_tls is False


def test_create_connection_rolls_back_service_owned_transaction_on_failure(
    db_session,
    monkeypatch,
):
    user = _user(db_session, "creator-rollback@example.test")
    endpoint = _endpoint(db_session)
    service = S3ConnectionsService(db_session)
    monkeypatch.setattr("app.services.s3_connection_capabilities_service.probe_connection_iam_options", lambda *_: False)
    monkeypatch.setattr(
        TagsService,
        "replace_connection_tags",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("tag write failed")),
    )

    with pytest.raises(RuntimeError, match="tag write failed"):
        service.create(
            user.id,
            S3ConnectionCreate(
                name="rollback-private",
                storage_endpoint_id=endpoint.id,
                access_key_id="AKIA-ROLLBACK-PRIVATE",
                secret_access_key="SECRET-ROLLBACK-PRIVATE",
                access_manager=False,
                access_browser=True,
            ),
        )

    assert db_session.scalar(
        select(func.count()).select_from(S3Connection).where(S3Connection.name == "rollback-private")
    ) == 0
    assert db_session.get(User, user.id) is not None


def test_create_admin_shared_rolls_back_service_owned_transaction_on_failure(
    db_session,
    monkeypatch,
):
    user = _user(db_session, "admin-rollback@example.test")
    endpoint = _endpoint(db_session)
    service = S3ConnectionsService(db_session)
    monkeypatch.setattr("app.services.s3_connection_capabilities_service.probe_connection_iam_options", lambda *_: False)
    monkeypatch.setattr(
        TagsService,
        "replace_connection_tags",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("tag write failed")),
    )

    with pytest.raises(RuntimeError, match="tag write failed"):
        service.create_admin_shared(
            user.id,
            S3ConnectionAdminCreate(
                name="rollback-shared",
                storage_endpoint_id=endpoint.id,
                access_key_id="AKIA-ROLLBACK-SHARED",
                secret_access_key="SECRET-ROLLBACK-SHARED",
            ),
        )

    assert db_session.scalar(
        select(func.count()).select_from(S3Connection).where(S3Connection.name == "rollback-shared")
    ) == 0
    assert db_session.get(User, user.id) is not None


def test_create_private_duplicate_name_raises_typed_conflict_without_rolling_back_outer_transaction(
    db_session,
    monkeypatch,
):
    user = _user(db_session, "duplicate-private@example.test")
    endpoint = _endpoint(db_session)
    service = S3ConnectionsService(db_session)
    monkeypatch.setattr("app.services.s3_connection_capabilities_service.probe_connection_iam_options", lambda *_: False)
    payload = S3ConnectionCreate(
        name="duplicate-private",
        storage_endpoint_id=endpoint.id,
        access_key_id="AKIA-DUPLICATE-PRIVATE",
        secret_access_key="SECRET-DUPLICATE-PRIVATE",
        access_manager=False,
        access_browser=True,
    )
    plan = service.prepare_private_create(user.id, payload)
    service.create(user.id, payload)

    user.full_name = "Outer transaction remains usable"
    with pytest.raises(S3ConnectionConflictError, match=S3_CONNECTION_NAME_CONFLICT_ERROR):
        service.persist_prepared_create(plan)

    db_session.commit()
    db_session.refresh(user)
    assert user.full_name == "Outer transaction remains usable"


def test_create_admin_shared_duplicate_name_raises_typed_conflict_across_creators(
    db_session,
    monkeypatch,
):
    first_admin = _user(db_session, "duplicate-shared-first@example.test")
    second_admin = _user(db_session, "duplicate-shared-second@example.test")
    endpoint = _endpoint(db_session)
    service = S3ConnectionsService(db_session)
    monkeypatch.setattr("app.services.s3_connection_capabilities_service.probe_connection_iam_options", lambda *_: False)
    payload = S3ConnectionAdminCreate(
        name="duplicate-shared",
        storage_endpoint_id=endpoint.id,
        access_key_id="AKIA-DUPLICATE-SHARED",
        secret_access_key="SECRET-DUPLICATE-SHARED",
    )
    service.create_admin_shared(first_admin.id, payload)

    with pytest.raises(S3ConnectionConflictError, match=S3_CONNECTION_NAME_CONFLICT_ERROR):
        service.create_admin_shared(second_admin.id, payload)


def test_update_admin_shared_clears_identity_when_endpoint_changes(
    db_session,
    monkeypatch,
):
    owner = _user(db_session, "admin-endpoint-identity@example.test")
    row = _create_row(
        db_session,
        created_by_user_id=owner.id,
        name="shared-endpoint-identity",
        is_shared=True,
        access_manager=True,
        access_browser=False,
        rgw_user_uid="alice",
        rgw_tenant="tenant-a",
        rgw_account_id="RGW00000000000000001",
    )
    service = S3ConnectionsService(db_session)
    monkeypatch.setattr(
        "app.services.s3_connection_endpoint_planner.validate_user_supplied_s3_endpoint",
        lambda value, field_name="Endpoint URL": value.rstrip("/"),
    )
    monkeypatch.setattr("app.services.s3_connection_capabilities_service.probe_connection_iam_options", lambda *_: False)

    updated = _update_admin_shared(
        service,
        row,
        S3ConnectionAdminUpdate(endpoint_url="https://replacement.example.test"),
    )

    assert updated.rgw_user_uid is None
    assert updated.rgw_tenant is None
    assert updated.rgw_account_id is None


def test_update_admin_shared_clears_identity_when_access_key_changes(
    db_session,
    monkeypatch,
):
    owner = _user(db_session, "admin-credential-identity@example.test")
    row = _create_row(
        db_session,
        created_by_user_id=owner.id,
        name="shared-credential-identity",
        is_shared=True,
        access_manager=True,
        access_browser=False,
        rgw_user_uid="alice",
        rgw_tenant="tenant-a",
        rgw_account_id="RGW00000000000000001",
    )
    service = S3ConnectionsService(db_session)
    monkeypatch.setattr("app.services.s3_connection_capabilities_service.probe_connection_iam_options", lambda *_: False)

    updated = _update_admin_shared(
        service,
        row,
        S3ConnectionAdminUpdate(
            credentials=S3ConnectionCredentialsUpdate(
                access_key_id="AKIA-REPLACEMENT",
                secret_access_key="SECRET-REPLACEMENT",
            )
        ),
    )

    assert updated.rgw_user_uid is None
    assert updated.rgw_tenant is None
    assert updated.rgw_account_id is None


def test_update_admin_shared_keeps_explicit_identity_on_source_change(
    db_session,
    monkeypatch,
):
    owner = _user(db_session, "admin-explicit-identity@example.test")
    row = _create_row(
        db_session,
        created_by_user_id=owner.id,
        name="shared-explicit-identity",
        is_shared=True,
        access_manager=True,
        access_browser=False,
        rgw_user_uid="alice",
        rgw_tenant="tenant-a",
    )
    service = S3ConnectionsService(db_session)
    monkeypatch.setattr(
        "app.services.s3_connection_endpoint_planner.validate_user_supplied_s3_endpoint",
        lambda value, field_name="Endpoint URL": value.rstrip("/"),
    )
    monkeypatch.setattr("app.services.s3_connection_capabilities_service.probe_connection_iam_options", lambda *_: False)

    updated = _update_admin_shared(
        service,
        row,
        S3ConnectionAdminUpdate(
            endpoint_url="https://replacement-explicit.example.test",
            rgw_user_uid="bob",
            rgw_tenant="tenant_b",
        ),
    )

    assert updated.rgw_user_uid == "bob"
    assert updated.rgw_tenant == "tenant_b"


def test_update_admin_shared_supports_active_flag(db_session):
    owner = _user(db_session, "admin-active-flag@example.test")
    row = _create_row(
        db_session,
        created_by_user_id=owner.id,
        name="shared-active-flag",
        is_shared=True,
        is_active=True,
        access_manager=True,
        access_browser=False,
    )

    updated = _update_admin_shared(
        S3ConnectionsService(db_session),
        row,
        S3ConnectionAdminUpdate(is_active=False),
    )

    assert updated.is_active is False
    db_session.refresh(row)
    assert row.is_active is False


def test_touch_usage_rolls_back_failed_commit(db_session, monkeypatch):
    user = _user(db_session, "touch-rollback@example.test")
    row = _create_row(
        db_session,
        created_by_user_id=user.id,
        name="touch-rollback",
    )
    service = S3ConnectionsService(db_session)
    original_commit = db_session.commit

    monkeypatch.setattr(
        db_session,
        "commit",
        lambda: (_ for _ in ()).throw(RuntimeError("commit failed")),
    )
    with pytest.raises(RuntimeError, match="commit failed"):
        service.touch_usage(row)

    monkeypatch.setattr(db_session, "commit", original_commit)
    db_session.expire_all()
    persisted = db_session.get(S3Connection, row.id)
    assert persisted is not None
    assert persisted.last_used_at is None


def test_touch_usage_retries_sqlite_write_intent_before_update(db_session):
    user = _user(db_session, "touch-busy@example.test")
    row = _create_row(
        db_session,
        created_by_user_id=user.id,
        name="touch-busy",
    )
    service = S3ConnectionsService(db_session)

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "UPDATE s3_connections SET id = id WHERE 0",
    ) as matching_statements:
        service.touch_usage(row)

    assert len(matching_statements) == 2
    db_session.refresh(row)
    assert row.last_used_at is not None


@pytest.mark.parametrize("is_shared", [False, True])
@pytest.mark.parametrize("flush", [False, True])
def test_create_preserves_pending_caller_changes(db_session, monkeypatch, is_shared, flush):
    user = _user(db_session, "create-pending@example.test")
    user_id = user.id
    user.email = "create-pending-updated@example.test"
    if flush:
        db_session.flush()
    service = S3ConnectionsService(db_session)

    def unexpected_probe(*_):
        pytest.fail("Connection creation must not probe with pending caller changes")

    monkeypatch.setattr("app.services.s3_connection_capabilities_service.probe_connection_iam_options", unexpected_probe)
    values = dict(
        name="create-pending",
        endpoint_url="https://create-pending.example.test",
        access_key_id="CREATE-PENDING-AK",
        secret_access_key="CREATE-PENDING-SK",
    )
    with pytest.raises(RuntimeError, match="requires a clean caller session"):
        if is_shared:
            service.create_admin_shared(user_id, S3ConnectionAdminCreate(**values))
        else:
            service.create(user_id, S3ConnectionCreate(**values, access_manager=True, access_browser=False))

    assert user.email == "create-pending-updated@example.test"
    db_session.commit()
    db_session.refresh(user)
    assert user.email == "create-pending-updated@example.test"


@pytest.mark.parametrize("is_shared", [False, True])
def test_create_retries_sqlite_insert_without_replaying_capability_probe(
    db_session,
    monkeypatch,
    is_shared,
):
    user = _user(db_session, "create-busy@example.test")
    endpoint = _endpoint(db_session)
    service = S3ConnectionsService(db_session)
    probes = {"count": 0}

    def probe(*_):
        assert not db_session.in_transaction()
        probes["count"] += 1
        return True

    monkeypatch.setattr("app.services.s3_connection_capabilities_service.probe_connection_iam_options", probe)

    values = dict(
        name="create-busy",
        storage_endpoint_id=endpoint.id,
        access_key_id="CREATE-BUSY-AK",
        secret_access_key="CREATE-BUSY-SK",
    )

    with fail_next_sqlite_statement_with_busy_snapshot(
        db_session,
        "INSERT INTO s3_connections",
    ) as matching_statements:
        if is_shared:
            created = service.create_admin_shared(user.id, S3ConnectionAdminCreate(**values))
        else:
            created = service.create(user.id, S3ConnectionCreate(**values, access_manager=True, access_browser=False))

    assert len(matching_statements) == 2
    assert probes["count"] == 1
    assert created.name == "create-busy"
    assert created.capabilities["can_manage_iam"] is True
    assert created.is_shared is is_shared


@pytest.mark.parametrize("is_shared", [False, True])
def test_create_rejects_managed_endpoint_drift_during_probe(db_session, monkeypatch, is_shared):
    user = _user(db_session, "create-endpoint-drift@example.test")
    endpoint = _endpoint(db_session)
    service = S3ConnectionsService(db_session)

    def probe(*_):
        assert not db_session.in_transaction()
        endpoint.verify_tls = True
        db_session.commit()
        return True

    monkeypatch.setattr("app.services.s3_connection_capabilities_service.probe_connection_iam_options", probe)
    values = dict(
        name="create-drift",
        storage_endpoint_id=endpoint.id,
        access_key_id="CREATE-DRIFT-AK",
        secret_access_key="CREATE-DRIFT-SK",
    )
    with pytest.raises(ValueError, match="Storage endpoint configuration changed"):
        if is_shared:
            service.create_admin_shared(user.id, S3ConnectionAdminCreate(**values))
        else:
            service.create(user.id, S3ConnectionCreate(**values, access_manager=True, access_browser=False))

    assert db_session.scalar(select(S3Connection).where(S3Connection.name == values["name"])) is None
    assert endpoint.verify_tls is True


def _rotate_connection(service, row, is_shared, **values):
    credentials = dict(access_key_id="ROTATED-AK", secret_access_key="ROTATED-SK")
    if is_shared:
        return _update_admin_shared(service, row, S3ConnectionAdminUpdate(
            credentials=S3ConnectionCredentialsUpdate(**credentials), **values,
        ))
    return service.update(row.created_by_user_id, row.id, S3ConnectionUpdate(**credentials, **values))


@pytest.mark.parametrize("is_shared", [False, True])
def test_update_retries_sqlite_write_without_replaying_probe(db_session, monkeypatch, is_shared):
    user = _user(db_session, "update-busy@example.test")
    endpoint = _endpoint(db_session)
    row = _create_row(db_session, created_by_user_id=user.id, is_shared=is_shared)
    row_id, endpoint_id = row.id, endpoint.id
    probes = []

    def probe(*args):
        assert not db_session.in_transaction()
        probes.append(args)
        return True

    monkeypatch.setattr("app.services.s3_connection_capabilities_service.probe_connection_iam_options", probe)
    with fail_next_sqlite_statement_with_busy_snapshot(db_session, "UPDATE s3_connections") as statements:
        result = _rotate_connection(S3ConnectionsService(db_session), row, is_shared, storage_endpoint_id=endpoint_id)

    assert len(statements) == 2
    assert len(probes) == 1
    assert probes[0][:2] == ("ROTATED-AK", "ROTATED-SK")
    assert probes[0][2][2] is False
    assert result.storage_endpoint_id == endpoint_id
    assert result.capabilities["can_manage_iam"] is True
    persisted = db_session.get(S3Connection, row_id)
    assert persisted.access_key_id == "ROTATED-AK"
    assert persisted.secret_access_key == "ROTATED-SK"
    assert persisted.storage_endpoint_id == endpoint_id
    assert persisted.storage_endpoint.endpoint_url == endpoint.endpoint_url


@pytest.mark.parametrize("is_shared", [False, True])
@pytest.mark.parametrize("drift", ["endpoint", "credentials", "identity", "activation"])
def test_update_rejects_source_drift_during_probe(db_session, monkeypatch, is_shared, drift):
    user = _user(db_session, "update-drift@example.test")
    endpoint = _endpoint(db_session)
    row = _create_row(db_session, created_by_user_id=user.id, is_shared=is_shared,
                      storage_endpoint_id=endpoint.id)
    row_id = row.id

    def probe(*_):
        assert not db_session.in_transaction()
        if drift == "endpoint":
            endpoint.verify_tls = True
        elif drift == "credentials":
            row.secret_access_key = "CONCURRENT-SK"
        elif drift == "identity":
            row.rgw_user_uid = "concurrent-user"
        else:
            row.is_active = False
        db_session.commit()
        return True

    monkeypatch.setattr("app.services.s3_connection_capabilities_service.probe_connection_iam_options", probe)
    with pytest.raises(S3ConnectionConflictError, match="(Storage endpoint configuration|Connection source) changed"):
        _rotate_connection(S3ConnectionsService(db_session), row, is_shared, name="changed-name")

    persisted = db_session.get(S3Connection, row_id)
    db_session.refresh(persisted)
    assert persisted.name == "conn"
    assert persisted.access_key_id == "AKIA-CONN-001"
    assert persisted.secret_access_key == ("CONCURRENT-SK" if drift == "credentials" else "SECRET-CONN-001")
    assert persisted.rgw_user_uid == ("concurrent-user" if drift == "identity" else None)
    assert persisted.is_active is (drift != "activation")
    assert persisted.capabilities["can_manage_iam"] is False


@pytest.mark.parametrize("is_shared", [False, True])
def test_update_provider_hint_reprobes_iam_but_metadata_does_not(db_session, monkeypatch, is_shared):
    user = _user(db_session, "update-provider@example.test")
    row = _create_row(db_session, created_by_user_id=user.id, is_shared=is_shared)
    service = S3ConnectionsService(db_session)
    probes = []
    monkeypatch.setattr(
        "app.services.s3_connection_endpoint_planner.validate_user_supplied_s3_endpoint",
        lambda value, field_name="Endpoint URL": value.rstrip("/"),
    )

    def probe(*args):
        assert not db_session.in_transaction()
        probes.append(args)
        return True

    monkeypatch.setattr("app.services.s3_connection_capabilities_service.probe_connection_iam_options", probe)
    if is_shared:
        _update_admin_shared(service, row, S3ConnectionAdminUpdate(name="renamed"))
        result = _update_admin_shared(service, row, S3ConnectionAdminUpdate(provider_hint="aws"))
    else:
        service.update(user.id, row.id, S3ConnectionUpdate(name="renamed"))
        result = service.update(user.id, row.id, S3ConnectionUpdate(provider_hint="aws"))

    assert len(probes) == 1
    assert probes[0][2][0] != "https://existing.example.test"
    assert result.capabilities["can_manage_iam"] is True


def test_touch_usage_best_effort_ignores_database_errors(db_session, monkeypatch):
    user = _user(db_session, "touch-best-effort-db@example.test")
    row = _create_row(
        db_session,
        created_by_user_id=user.id,
        name="touch-best-effort-db",
    )
    service = S3ConnectionsService(db_session)

    def fail_touch_usage(_row):
        raise SQLAlchemyError("database unavailable")

    monkeypatch.setattr(service, "touch_usage", fail_touch_usage)

    service.touch_usage_best_effort(row)


def test_touch_usage_best_effort_does_not_hide_programming_errors(
    db_session,
    monkeypatch,
):
    user = _user(db_session, "touch-best-effort-bug@example.test")
    row = _create_row(
        db_session,
        created_by_user_id=user.id,
        name="touch-best-effort-bug",
    )
    service = S3ConnectionsService(db_session)

    def fail_touch_usage(_row):
        raise RuntimeError("unexpected bug")

    monkeypatch.setattr(service, "touch_usage", fail_touch_usage)

    with pytest.raises(RuntimeError, match="unexpected bug"):
        service.touch_usage_best_effort(row)


def test_create_and_update_connection_normalize_tags(db_session, monkeypatch):
    owner = _user(db_session, "owner-tags@example.test")
    service = S3ConnectionsService(db_session)
    monkeypatch.setattr(
        "app.services.s3_connection_endpoint_planner.validate_user_supplied_s3_endpoint",
        lambda value, field_name="Endpoint URL": value.rstrip("/"),
    )

    monkeypatch.setattr(
        "app.services.s3_connection_capabilities_service.probe_connection_iam_options",
        lambda *_: False,
    )

    created = service.create(
        owner.id,
        S3ConnectionCreate(
            name="tagged-conn",
            endpoint_url="https://tags.example.test",
            access_key_id="AKIA-TAGS-0001",
            secret_access_key="SECRET-TAGS-0001",
            access_manager=True,
            access_browser=True,
            tags=["prod", "prod", "  finance  ", ""],
        ),
    )

    assert [tag.label for tag in created.tags] == ["prod", "finance"]
    assert [tag.color_key for tag in created.tags] == ["neutral", "neutral"]

    updated = service.update(
        owner.id,
        created.id,
        S3ConnectionUpdate(tags=["finance", "archive", "archive", "  prod  "]),
    )

    assert [tag.label for tag in updated.tags] == ["finance", "archive", "prod"]
    assert [tag.color_key for tag in updated.tags] == ["neutral", "neutral", "neutral"]
    db_session.expire_all()
    persisted = db_session.get(S3Connection, created.id)
    assert persisted is not None
    assert [
        tag.label for tag in service.tags.get_tags(persisted)
    ] == ["finance", "archive", "prod"]


def test_connection_models_reject_non_string_tags():
    with pytest.raises(ValidationError, match="tags must be a list of tag definitions"):
        S3ConnectionCreate(
            name="invalid-tags",
            endpoint_url="https://invalid-tags.example.test",
            access_key_id="AKIA-INVALID-TAGS",
            secret_access_key="SECRET-INVALID-TAGS",
            access_manager=False,
            access_browser=True,
            tags=["ok", 123],
        )


@pytest.mark.parametrize(
    "factory",
    [
        lambda: S3ConnectionCreate(
            name="ambiguous-create-endpoint",
            storage_endpoint_id=1,
            endpoint_url="https://ambiguous-create.example.test",
            access_key_id="AKIA-AMBIGUOUS-CREATE",
            secret_access_key="SECRET-AMBIGUOUS-CREATE",
            access_manager=False,
            access_browser=True,
        ),
        lambda: S3ConnectionUpdate(
            storage_endpoint_id=1,
            region="ambiguous-region",
        ),
        lambda: S3ConnectionCredentialsValidationRequest(
            storage_endpoint_id=1,
            verify_tls=True,
            access_key_id="AKIA-AMBIGUOUS-VALIDATION",
            secret_access_key="SECRET-AMBIGUOUS-VALIDATION",
        ),
        lambda: S3ConnectionAdminCreate(
            name="ambiguous-admin-create-endpoint",
            storage_endpoint_id=1,
            endpoint_url="https://ambiguous-admin-create.example.test",
            access_key_id="AKIA-AMBIGUOUS-ADMIN-CREATE",
            secret_access_key="SECRET-AMBIGUOUS-ADMIN-CREATE",
        ),
        lambda: S3ConnectionAdminUpdate(
            storage_endpoint_id=1,
            region="ambiguous-admin-region",
        ),
    ],
)
def test_connection_models_reject_managed_and_custom_endpoint_fields(factory):
    with pytest.raises(ValidationError, match="custom endpoint fields"):
        factory()


@pytest.mark.parametrize("field", ["access_manager", "access_browser"])
def test_private_connection_create_requires_explicit_workspace_access(field):
    payload = {
        "name": "explicit-workspace-access",
        "endpoint_url": "https://explicit-workspace.example.test",
        "access_key_id": "AKIA-EXPLICIT-WORKSPACE",
        "secret_access_key": "SECRET-EXPLICIT-WORKSPACE",
        "access_manager": False,
        "access_browser": True,
    }

    missing = dict(payload)
    missing.pop(field)
    with pytest.raises(ValidationError):
        S3ConnectionCreate.model_validate(missing)

    null_value = {**payload, field: None}
    with pytest.raises(ValidationError):
        S3ConnectionCreate.model_validate(null_value)


def test_update_connection_updates_private_connection(db_session, monkeypatch):
    owner = _user(db_session, "owner3@example.test")
    row = _create_row(
        db_session,
        created_by_user_id=owner.id,
        name="private-conn",
        custom_endpoint_url="https://old.example.test",
        custom_region="eu-west-3",
        access_manager=False,
        access_browser=True,
    )
    service = S3ConnectionsService(db_session)
    monkeypatch.setattr(
        "app.services.s3_connection_endpoint_planner.validate_user_supplied_s3_endpoint",
        lambda value, field_name="Endpoint URL": value.rstrip("/"),
    )

    probes: list[tuple] = []

    def probe(*args):
        assert not db_session.in_transaction()
        probes.append(args)
        return True

    monkeypatch.setattr("app.services.s3_connection_capabilities_service.probe_connection_iam_options", probe)

    updated = service.update(
        owner.id,
        row.id,
        S3ConnectionUpdate(
            endpoint_url="https://new.example.test/",
            region="us-east-2",
            verify_tls=True,
            force_path_style=True,
            access_key_id="AKIA-UPDATED-7777",
            secret_access_key="SECRET-UPDATED",
            access_manager=True,
            access_browser=True,
            rgw_user_uid="user-42",
            rgw_tenant="tenant_a",
        ),
    )
    assert updated.endpoint_url == "https://new.example.test"
    assert updated.region == "us-east-2"
    assert updated.verify_tls is True
    assert updated.force_path_style is True
    assert updated.access_manager is True
    assert updated.rgw_user_uid == "user-42"
    assert updated.rgw_tenant == "tenant_a"
    assert probes == [("AKIA-UPDATED-7777", "SECRET-UPDATED", ("https://new.example.test", "us-east-2", True))]
    assert updated.capabilities["can_manage_iam"] is True


def test_update_connection_clears_optional_custom_endpoint_metadata(
    db_session,
    monkeypatch,
):
    owner = _user(db_session, "clear-custom-metadata@example.test")
    row = _create_row(
        db_session,
        created_by_user_id=owner.id,
        name="clear-custom-metadata",
        custom_region="eu-west-3",
        custom_provider="other",
    )
    service = S3ConnectionsService(db_session)
    monkeypatch.setattr(
        "app.services.s3_connection_endpoint_planner.validate_user_supplied_s3_endpoint",
        lambda value, field_name="Endpoint URL": value.rstrip("/"),
    )
    monkeypatch.setattr("app.services.s3_connection_capabilities_service.probe_connection_iam_options", lambda *_: False)

    updated = service.update(
        owner.id,
        row.id,
        S3ConnectionUpdate(region=None, provider_hint=None),
    )

    assert updated.region is None
    assert updated.provider_hint is None
    db_session.refresh(row)
    assert row.custom_region is None
    assert row.custom_provider is None


def test_update_connection_clears_persisted_identity_when_endpoint_changes(
    db_session,
    monkeypatch,
):
    owner = _user(db_session, "identity-endpoint-change@example.test")
    row = _create_row(
        db_session,
        created_by_user_id=owner.id,
        name="identity-endpoint-change",
        rgw_user_uid="alice",
        rgw_tenant="tenant_a",
        rgw_account_id="RGW00000000000000001",
    )
    service = S3ConnectionsService(db_session)
    monkeypatch.setattr(
        "app.services.s3_connection_endpoint_planner.validate_user_supplied_s3_endpoint",
        lambda value, field_name="Endpoint URL": value.rstrip("/"),
    )
    monkeypatch.setattr("app.services.s3_connection_capabilities_service.probe_connection_iam_options", lambda *_: False)

    updated = service.update(
        owner.id,
        row.id,
        S3ConnectionUpdate(endpoint_url="https://replacement.example.test"),
    )

    assert updated.rgw_user_uid is None
    assert updated.rgw_tenant is None
    assert updated.rgw_account_id is None


def test_update_private_connection_requires_explicit_managed_detachment(
    db_session,
    monkeypatch,
):
    owner = _user(db_session, "private-detachment@example.test")
    endpoint = _endpoint(db_session)
    row = _create_row(
        db_session,
        created_by_user_id=owner.id,
        name="private-managed-detachment",
        storage_endpoint_id=endpoint.id,
    )
    service = S3ConnectionsService(db_session)
    monkeypatch.setattr(
        "app.services.s3_connection_endpoint_planner.validate_user_supplied_s3_endpoint",
        lambda value, field_name="Endpoint URL": value.rstrip("/"),
    )
    monkeypatch.setattr(
        "app.services.s3_connection_capabilities_service.probe_connection_iam_options",
        lambda *_: False,
    )

    with pytest.raises(ValueError, match="Custom endpoint fields"):
        service.update(
            owner.id,
            row.id,
            S3ConnectionUpdate(
                endpoint_url="https://must-not-be-ignored.example.test"
            ),
        )

    updated = service.update(
        owner.id,
        row.id,
        S3ConnectionUpdate(
            storage_endpoint_id=None,
            endpoint_url="https://private-detached.example.test/",
            region="private-detached-region",
        ),
    )

    assert updated.storage_endpoint_id is None
    assert updated.endpoint_url == "https://private-detached.example.test"
    assert updated.region == "private-detached-region"


def test_create_connection_rejects_manual_endpoint_without_tls_verification(db_session):
    owner = _user(db_session, "owner-no-tls@example.test")
    service = S3ConnectionsService(db_session)

    with pytest.raises(ValueError, match="TLS verification"):
        service.create(
            owner.id,
            S3ConnectionCreate(
                name="custom-no-tls",
                endpoint_url="https://custom.example.test",
                access_key_id="AKIA-NO-TLS",
                secret_access_key="SECRET-NO-TLS",
                verify_tls=False,
                access_manager=True,
                access_browser=True,
            ),
        )


def test_create_connection_rejects_manual_private_endpoint(db_session, monkeypatch):
    owner = _user(db_session, "owner-private-endpoint@example.test")
    service = S3ConnectionsService(db_session)
    monkeypatch.setattr(
        "app.services.s3_connection_endpoint_planner.validate_user_supplied_s3_endpoint",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            ValueError("Endpoint URL resolves to a private or local network address")
        ),
    )

    with pytest.raises(ValueError, match="private or local network address"):
        service.create(
            owner.id,
            S3ConnectionCreate(
                name="custom-private",
                endpoint_url="https://10.0.0.12",
                access_key_id="AKIA-PRIVATE-ENDPOINT",
                secret_access_key="SECRET-PRIVATE-ENDPOINT",
                verify_tls=True,
                access_manager=True,
                access_browser=True,
            ),
        )


def test_update_connection_rejects_existing_manual_endpoint_without_tls_verification(db_session, monkeypatch):
    owner = _user(db_session, "owner-update-no-tls@example.test")
    row = _create_row(
        db_session,
        created_by_user_id=owner.id,
        name="existing-no-tls",
        custom_endpoint_url="https://old.example.test",
        custom_region="eu-west-3",
        custom_verify_tls=False,
        access_manager=False,
        access_browser=True,
    )
    service = S3ConnectionsService(db_session)
    monkeypatch.setattr(
        "app.services.s3_connection_endpoint_planner.validate_user_supplied_s3_endpoint",
        lambda value, field_name="Endpoint URL": value.rstrip("/"),
    )

    with pytest.raises(ValueError, match="TLS verification"):
        service.update(owner.id, row.id, S3ConnectionUpdate(name="still-invalid"))


def test_update_connection_rejects_invalid_access_flags(db_session, monkeypatch):
    owner = _user(db_session, "owner4@example.test")
    row = _create_row(db_session, created_by_user_id=owner.id, name="invalid-flags")
    service = S3ConnectionsService(db_session)
    monkeypatch.setattr(
        "app.services.s3_connection_endpoint_planner.validate_user_supplied_s3_endpoint",
        lambda value, field_name="Endpoint URL": value.rstrip("/"),
    )

    with pytest.raises(ValueError, match="At least one access flag"):
        service.update(owner.id, row.id, S3ConnectionUpdate(access_manager=False, access_browser=False))


def test_update_connection_supports_active_flag_and_keeps_inactive_visible_in_management_lists(db_session, monkeypatch):
    owner = _user(db_session, "owner-active-flag@example.test")
    row = _create_row(db_session, created_by_user_id=owner.id, name="active-flag-conn", is_active=True)
    service = S3ConnectionsService(db_session)
    monkeypatch.setattr(
        "app.services.s3_connection_endpoint_planner.validate_user_supplied_s3_endpoint",
        lambda value, field_name="Endpoint URL": value.rstrip("/"),
    )

    updated = service.update(owner.id, row.id, S3ConnectionUpdate(is_active=False))
    assert updated.is_active is False

    db_session.refresh(row)
    assert row.is_active is False

    owned_private_names = [item.name for item in S3ConnectionQueryService(db_session).list_owned_private(owner.id)]
    assert "active-flag-conn" in owned_private_names


def test_update_private_duplicate_name_raises_typed_conflict(db_session):
    owner = _user(db_session, "duplicate-private-update@example.test")
    endpoint = _endpoint(db_session)
    existing = _create_row(
        db_session,
        created_by_user_id=owner.id,
        name="private-update-existing",
        storage_endpoint_id=endpoint.id,
    )
    renamed = _create_row(
        db_session,
        created_by_user_id=owner.id,
        name="private-update-renamed",
        storage_endpoint_id=endpoint.id,
    )
    service = S3ConnectionsService(db_session)

    with pytest.raises(S3ConnectionConflictError, match=S3_CONNECTION_NAME_CONFLICT_ERROR):
        service.update(
            owner.id,
            renamed.id,
            S3ConnectionUpdate(name=existing.name),
        )

    db_session.refresh(renamed)
    assert renamed.name == "private-update-renamed"


def test_update_admin_shared_duplicate_name_raises_typed_conflict(db_session):
    first_admin = _user(db_session, "duplicate-shared-update-first@example.test")
    second_admin = _user(db_session, "duplicate-shared-update-second@example.test")
    endpoint = _endpoint(db_session)
    existing = _create_row(
        db_session,
        created_by_user_id=first_admin.id,
        name="shared-update-existing",
        is_shared=True,
        storage_endpoint_id=endpoint.id,
        access_manager=True,
        access_browser=False,
    )
    renamed = _create_row(
        db_session,
        created_by_user_id=second_admin.id,
        name="shared-update-renamed",
        is_shared=True,
        storage_endpoint_id=endpoint.id,
        access_manager=True,
        access_browser=False,
    )
    service = S3ConnectionsService(db_session)

    with pytest.raises(S3ConnectionConflictError, match=S3_CONNECTION_NAME_CONFLICT_ERROR):
        _update_admin_shared(
            service,
            renamed,
            S3ConnectionAdminUpdate(name=existing.name),
        )

    db_session.refresh(renamed)
    assert renamed.name == "shared-update-renamed"


def test_update_private_rolls_back_mutation_when_capability_refresh_fails(
    db_session,
    monkeypatch,
):
    owner = _user(db_session, "private-update-rollback@example.test")
    endpoint = _endpoint(db_session)
    row = _create_row(
        db_session,
        created_by_user_id=owner.id,
        name="private-update-rollback",
        storage_endpoint_id=endpoint.id,
        access_key_id="AKIA-UPDATE-ROLLBACK-OLD",
    )
    service = S3ConnectionsService(db_session)
    monkeypatch.setattr(
        "app.services.s3_connection_capabilities_service.probe_connection_iam_options",
        lambda *_: (_ for _ in ()).throw(RuntimeError("capability refresh failed")),
    )

    with pytest.raises(RuntimeError, match="capability refresh failed"):
        service.update(
            owner.id,
            row.id,
            S3ConnectionUpdate(access_key_id="AKIA-UPDATE-ROLLBACK-NEW"),
        )

    db_session.expire_all()
    persisted = db_session.get(S3Connection, row.id)
    assert persisted is not None
    assert persisted.access_key_id == "AKIA-UPDATE-ROLLBACK-OLD"


def test_update_connection_rejects_endpoint_and_credentials_for_active_managed_source(
    db_session,
    monkeypatch,
):
    owner = _user(db_session, "managed-source-update@example.test")
    row = _create_row(
        db_session,
        created_by_user_id=owner.id,
        name="managed-source-update",
    )
    service = S3ConnectionsService(db_session)
    monkeypatch.setattr(
        "app.services.s3_connection_endpoint_planner.validate_user_supplied_s3_endpoint",
        lambda value, field_name="Endpoint URL": value.rstrip("/"),
    )
    monkeypatch.setattr(
        service.managed_private_access_queries,
        "has_active_source",
        lambda source_kind, source_id: source_kind == "connection" and source_id == row.id,
    )

    with pytest.raises(S3ConnectionConflictError, match="endpoint and credentials are locked"):
        service.update(
            owner.id,
            row.id,
            S3ConnectionUpdate(access_key_id="AKIA-REPLACEMENT"),
        )

    renamed = service.update(
        owner.id,
        row.id,
        S3ConnectionUpdate(name="managed-source-renamed"),
    )
    assert renamed.name == "managed-source-renamed"


def test_delete(db_session):
    owner = _user(db_session, "owner5@example.test")
    row = _create_row(
        db_session,
        created_by_user_id=owner.id,
        name="caps-conn",
    )
    db_session.add_all(
        [
            BrowserFavorite(
                id="cccccccc-cccc-cccc-cccc-cccccccccccc",
                user_id=owner.id,
                name="Connection favorite",
                context=f"conn-{row.id}",
                bucket="bucket-c",
                prefix="",
                revision=1,
            ),
            BucketUsageStatsSnapshot(
                scope_kind="manager",
                scope_id=f"conn-{row.id}",
                bucket_name="bucket-c",
                data_type_distribution=[],
                storage_class_distribution=[],
                size_distribution=[],
                age_distribution=[],
            ),
        ]
    )
    db_session.commit()
    service = S3ConnectionsService(db_session)

    service.delete(owner.id, row.id)
    assert db_session.get(S3Connection, row.id) is None
    assert db_session.scalar(
        select(func.count()).select_from(BrowserFavorite).where(
            BrowserFavorite.context == f"conn-{row.id}"
        )
    ) == 0
    assert db_session.scalar(
        select(func.count()).select_from(BucketUsageStatsSnapshot).where(
            BucketUsageStatsSnapshot.scope_kind == "manager",
            BucketUsageStatsSnapshot.scope_id == f"conn-{row.id}",
        )
    ) == 0


def test_delete_rejects_active_bucket_migration(db_session):
    owner = _user(db_session, "owner-active-migration@example.test")
    row = _create_row(
        db_session,
        created_by_user_id=owner.id,
        name="active-migration-conn",
    )
    migration = BucketMigration(
        source_context_id=f"conn-{row.id}",
        target_context_id="conn-999",
        status="running",
    )
    db_session.add(migration)
    db_session.commit()

    with pytest.raises(S3ConnectionConflictError, match=rf"bucket migration {migration.id}"):
        S3ConnectionsService(db_session).delete(owner.id, row.id)

    assert db_session.get(S3Connection, row.id) is not None


def test_delete_admin_shared_cleans_links_and_orphan_tags(db_session):
    owner = _user(db_session, "shared-delete-owner@example.test")
    linked_user = _user(db_session, "shared-delete-linked@example.test")
    group = UiGroup(name="Shared delete group")
    row = _create_row(
        db_session,
        created_by_user_id=owner.id,
        name="shared-delete",
        is_shared=True,
    )
    db_session.add_all(
        [
            group,
            UserS3Connection(user_id=linked_user.id, s3_connection_id=row.id),
        ]
    )
    db_session.flush()
    db_session.add(
        UiGroupS3Connection(group_id=group.id, s3_connection_id=row.id)
    )
    service = S3ConnectionsService(db_session)
    service.tags.replace_connection_tags(row, ["orphan-after-shared-delete"])
    db_session.commit()

    service.delete_admin_shared(row)

    assert db_session.get(S3Connection, row.id) is None
    assert db_session.scalar(
        select(UserS3Connection).where(UserS3Connection.s3_connection_id == row.id)
    ) is None
    assert db_session.scalar(
        select(UiGroupS3Connection).where(UiGroupS3Connection.s3_connection_id == row.id)
    ) is None
    assert db_session.scalar(
        select(TagDefinition).where(TagDefinition.label_key == "orphan-after-shared-delete")
    ) is None


def test_delete_admin_shared_rolls_back_partial_cleanup_on_failure(
    db_session,
    monkeypatch,
):
    owner = _user(db_session, "shared-delete-rollback-owner@example.test")
    linked_user = _user(db_session, "shared-delete-rollback-linked@example.test")
    group = UiGroup(name="Shared delete rollback group")
    row = _create_row(
        db_session,
        created_by_user_id=owner.id,
        name="shared-delete-rollback",
        is_shared=True,
    )
    db_session.add_all(
        [
            group,
            UserS3Connection(user_id=linked_user.id, s3_connection_id=row.id),
        ]
    )
    db_session.flush()
    db_session.add(
        UiGroupS3Connection(group_id=group.id, s3_connection_id=row.id)
    )
    db_session.commit()
    service = S3ConnectionsService(db_session)
    monkeypatch.setattr(
        service.tags,
        "cleanup_orphan_definitions",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("tag cleanup failed")),
    )

    with pytest.raises(RuntimeError, match="tag cleanup failed"):
        service.delete_admin_shared(row)

    db_session.expire_all()
    assert db_session.get(S3Connection, row.id) is not None
    assert db_session.scalar(
        select(UserS3Connection).where(UserS3Connection.s3_connection_id == row.id)
    ) is not None
    assert db_session.scalar(
        select(UiGroupS3Connection).where(UiGroupS3Connection.s3_connection_id == row.id)
    ) is not None


def test_delete_admin_shared_rejects_active_managed_source(
    db_session,
    monkeypatch,
):
    owner = _user(db_session, "shared-delete-blocked@example.test")
    row = _create_row(
        db_session,
        created_by_user_id=owner.id,
        name="shared-delete-blocked",
        is_shared=True,
    )
    service = S3ConnectionsService(db_session)
    monkeypatch.setattr(
        service.managed_private_access_queries,
        "has_active_source",
        lambda source_kind, source_id: source_kind == "connection" and source_id == row.id,
    )

    with pytest.raises(S3ConnectionConflictError, match="managed private accesses"):
        service.delete_admin_shared(row)

    assert db_session.get(S3Connection, row.id) is not None

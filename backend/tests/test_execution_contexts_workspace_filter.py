# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Request

from app.db import (
    ManagedPrivateAccess,
    S3Account,
    S3Connection,
    S3User,
    StorageEndpoint,
    UiGroup,
    UiGroupS3Account,
    User,
    UserS3Account,
    UserS3Connection,
    UserS3User,
    UserUiGroup,
)
from app.core.domain_enums import ManagerAccountRole, PortalAccountRole, UserRole
from app.routers import execution_contexts
from app.routers.dependencies_internal.execution_context import resolve_s3_execution_context
from app.models.app_settings import AppSettings, GeneralSettings
from app.models.user import AccountMembership
from app.models.execution_context import ExecutionContext, WorkspaceAccess, WorkspaceAvailability
from app.services import app_settings_service, execution_context_catalog_service
from app.services.portal import settings as portal_settings_module
from app.services.portal_service import PortalService
from app.services.effective_access_service import EffectiveAccessService
from app.services.user_associations_service import UserAssociationsService
from app.services.native_s3_access_service import NativeS3AccessService
from app.utils.time import utcnow
from tests.s3_account_factory import make_s3_account
from tests.s3_connection_factory import custom_endpoint_fields
from tests.storage_endpoint_features import persisted_endpoint_features


def test_execution_context_api_models_require_complete_payloads() -> None:
    execution_schema = ExecutionContext.model_json_schema()
    assert set(execution_schema["required"]) == {
        "kind",
        "id",
        "display_name",
        "connection_scope",
        "manager_role",
        "portal_role",
        "rgw_account_id",
        "endpoint_id",
        "endpoint_name",
        "endpoint_is_default",
        "endpoint_provider",
        "endpoint_url",
        "storage_endpoint_capabilities",
        "destination_switching_allowed",
        "execution_destinations",
        "tags",
        "endpoint_tags",
        "capabilities",
    }
    assert set(WorkspaceAvailability.model_json_schema()["required"]) == {
        "available",
        "context_count",
    }
    assert set(WorkspaceAccess.model_json_schema()["required"]) == {
        "admin",
        "ceph_admin",
        "storage_ops",
        "manager",
        "browser",
        "portal",
        "default_workspace",
    }


def _create_user(db_session) -> User:
    user = User(
        email="workspace-filter@example.com",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_USER.value,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _create_account(
    db_session,
    *,
    name: str,
    rgw_account_id: str,
    storage_endpoint: StorageEndpoint | None = None,
) -> S3Account:
    account = make_s3_account(
        db_session,
        name=name,
        rgw_account_id=rgw_account_id,
        rgw_access_key=f"AK-{name}",
        rgw_secret_key=f"SK-{name}",
        storage_endpoint=storage_endpoint,
        storage_endpoint_id=storage_endpoint.id if storage_endpoint else None,
    )
    db_session.add(account)
    db_session.commit()
    db_session.refresh(account)
    return account


def _create_connection(
    db_session,
    *,
    created_by_user_id: int,
    name: str,
    can_manage_iam: bool,
    access_manager: bool = False,
    access_browser: bool = True,
    is_active: bool = True,
    is_shared: bool = False,
    expires_at=None,
    storage_endpoint: StorageEndpoint | None = None,
) -> S3Connection:
    connection = S3Connection(
        created_by_user_id=created_by_user_id,
        name=name,
        is_active=is_active,
        access_manager=access_manager,
        access_browser=access_browser,
        is_shared=is_shared,
        expires_at=expires_at,
        storage_endpoint=storage_endpoint,
        storage_endpoint_id=storage_endpoint.id if storage_endpoint else None,
        **({} if storage_endpoint else custom_endpoint_fields(f"https://{name}.example.test")),
        capabilities={"can_manage_iam": bool(can_manage_iam)},
        access_key_id=f"CONN-AK-{name}",
        secret_access_key=f"CONN-SK-{name}",
    )
    db_session.add(connection)
    db_session.commit()
    db_session.refresh(connection)
    return connection


def _create_s3_user(db_session, *, name: str, uid: str) -> S3User:
    endpoint = _create_endpoint(db_session, name=f"{name}-endpoint")
    s3_user = S3User(
        name=name,
        rgw_user_uid=uid,
        rgw_access_key=f"S3U-AK-{name}",
        rgw_secret_key=f"S3U-SK-{name}",
        storage_endpoint_id=endpoint.id,
    )
    db_session.add(s3_user)
    db_session.commit()
    db_session.refresh(s3_user)
    return s3_user


def _create_endpoint(
    db_session,
    *,
    name: str,
    provider: str = "ceph",
    realm_id: str | None = None,
    zonegroup_id: str | None = None,
    zone_id: str | None = None,
) -> StorageEndpoint:
    raw_features = "features: {}"
    if provider == "ceph":
        raw_features = (
            "features:\n"
            "  iam:\n"
            "    enabled: true\n"
            "  admin:\n"
            "    enabled: true\n"
            "  metrics:\n"
            "    enabled: true\n"
            "  usage:\n"
            "    enabled: true\n"
        )
    endpoint = StorageEndpoint(
        name=name,
        endpoint_url=f"https://{name}.example.test",
        provider=provider,
        realm_id=realm_id,
        zonegroup_id=zonegroup_id,
        zone_id=zone_id,
        features=persisted_endpoint_features(
            raw_features,
            provider=provider,
        ),
    )
    db_session.add(endpoint)
    db_session.commit()
    db_session.refresh(endpoint)
    return endpoint


def test_manager_workspace_returns_allowed_contexts_including_s3_users(db_session):
    user = _create_user(db_session)
    admin_account = _create_account(db_session, name="admin-account", rgw_account_id="RGWADMIN0001")
    portal_manager_account = _create_account(db_session, name="pm-account", rgw_account_id="RGWPM0001")
    s3_user = _create_s3_user(db_session, name="s3-user", uid="s3-user-uid-1")
    manager_connection = _create_connection(
        db_session,
        created_by_user_id=user.id,
        name="mgr-conn",
        can_manage_iam=True,
        access_manager=True,
    )
    browser_only_connection = _create_connection(
        db_session,
        created_by_user_id=user.id,
        name="browser-conn",
        can_manage_iam=False,
        access_manager=False,
    )

    db_session.add_all(
        [
            UserS3Account(
                user_id=user.id,
                account_id=admin_account.id,
                manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
                portal_role=None,
            ),
            UserS3Account(
                user_id=user.id,
                account_id=portal_manager_account.id,
                manager_role=None,
                portal_role=PortalAccountRole.PORTAL_MANAGER.value,
            ),
            UserS3User(user_id=user.id, s3_user_id=s3_user.id),
        ]
    )
    db_session.commit()

    contexts = execution_contexts.list_execution_contexts(workspace="manager", user=user, db=db_session)
    context_ids = {context.id for context in contexts}

    assert str(admin_account.id) in context_ids
    assert str(portal_manager_account.id) not in context_ids
    assert f"s3u-{s3_user.id}" in context_ids
    assert f"conn-{manager_connection.id}" in context_ids
    assert f"conn-{browser_only_connection.id}" not in context_ids
    assert any(context.kind == "s3_user" for context in contexts)
    assert next(
        context for context in contexts if context.id == f"conn-{manager_connection.id}"
    ).connection_scope == "private"


def test_manager_workspace_catalog_omits_dynamic_quota_limits(db_session):
    user = _create_user(db_session)
    account = _create_account(db_session, name="quota-account", rgw_account_id="RGWQUOTA0001")
    s3_user = _create_s3_user(db_session, name="quota-user", uid="quota-user-uid")
    manager_connection = _create_connection(
        db_session,
        created_by_user_id=user.id,
        name="quota-connection",
        can_manage_iam=True,
        access_manager=True,
    )

    db_session.add_all(
        [
            UserS3Account(
                user_id=user.id,
                account_id=account.id,
                manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
                portal_role=None,
            ),
            UserS3User(user_id=user.id, s3_user_id=s3_user.id),
        ]
    )
    db_session.commit()

    contexts = execution_contexts.list_execution_contexts(workspace="manager", user=user, db=db_session)
    account_context = next(context for context in contexts if context.id == str(account.id))
    s3_user_context = next(context for context in contexts if context.id == f"s3u-{s3_user.id}")
    connection_context = next(context for context in contexts if context.id == f"conn-{manager_connection.id}")

    removed_limit_fields = {
        "quota_max_size_gb",
        "quota_max_objects",
        "max_buckets",
        "max_users",
        "max_roles",
        "max_groups",
    }
    for context in (account_context, s3_user_context, connection_context):
        assert removed_limit_fields.isdisjoint(context.model_dump())


def test_browser_workspace_returns_only_owned_private_connections(db_session):
    user = _create_user(db_session)
    account = _create_account(db_session, name="browser-account", rgw_account_id="RGWBROWSER0001")
    s3_user = _create_s3_user(db_session, name="browser-legacy", uid="legacy-uid-2")
    connection_a = _create_connection(db_session, created_by_user_id=user.id, name="browser-conn-a", can_manage_iam=False)
    connection_b = _create_connection(db_session, created_by_user_id=user.id, name="browser-conn-b", can_manage_iam=True)

    db_session.add_all(
        [
            UserS3Account(
                user_id=user.id,
                account_id=account.id,
                manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
                portal_role=None,
            ),
            UserS3User(user_id=user.id, s3_user_id=s3_user.id),
        ]
    )
    db_session.commit()

    contexts = execution_contexts.list_execution_contexts(workspace="browser", user=user, db=db_session)
    context_ids = {context.id for context in contexts}

    assert context_ids == {f"conn-{connection_a.id}", f"conn-{connection_b.id}"}
    assert {context.kind for context in contexts} == {"connection"}
    assert {context.connection_scope for context in contexts} == {"private"}

    access = EffectiveAccessService(db_session)
    assert access.connection_is_allowed(user, connection_a, workspace="browser")
    assert access.connection_is_allowed(user, connection_b, workspace="browser")


def test_browser_workspace_rejects_shared_and_expired_connections(db_session):
    user = _create_user(db_session)
    shared = _create_connection(
        db_session,
        created_by_user_id=user.id,
        name="legacy-shared-browser",
        can_manage_iam=False,
        access_manager=True,
        access_browser=True,
        is_shared=True,
    )
    expired = _create_connection(
        db_session,
        created_by_user_id=user.id,
        name="expired-private-browser",
        can_manage_iam=False,
        access_browser=True,
        expires_at=utcnow() - timedelta(minutes=1),
    )
    db_session.add(UserS3Connection(user_id=user.id, s3_connection_id=shared.id))
    db_session.commit()

    context_ids = {
        context.id
        for context in execution_contexts.list_execution_contexts(
            workspace="browser",
            user=user,
            db=db_session,
        )
    }

    assert f"conn-{shared.id}" not in context_ids
    assert f"conn-{expired.id}" not in context_ids

    access = EffectiveAccessService(db_session)
    assert not access.connection_is_allowed(user, shared, workspace="browser")
    assert not access.connection_is_allowed(user, expired, workspace="browser")


def _configure_portal_browser_catalog(monkeypatch, *, enabled: bool) -> AppSettings:
    settings = AppSettings(
        general=GeneralSettings(
            browser_enabled=True,
            browser_root_enabled=True,
            portal_enabled=True,
            browser_portal_enabled=enabled,
        )
    )
    monkeypatch.setattr(app_settings_service, "load_app_settings_for_db", lambda _db: settings)
    return settings


def test_browser_workspace_omits_portal_account_when_project_access_is_disabled(db_session, monkeypatch):
    user = _create_user(db_session)
    endpoint = _create_endpoint(db_session, name="portal-browser-endpoint")
    account = _create_account(
        db_session,
        name="portal-browser-account",
        rgw_account_id="RGWPORTALBROWSER0001",
        storage_endpoint=endpoint,
    )
    db_session.add(
        UserS3Account(
            user_id=user.id,
            account_id=account.id,
            manager_role=None,
            portal_role=PortalAccountRole.PORTAL_USER.value,
        )
    )
    db_session.commit()

    _configure_portal_browser_catalog(monkeypatch, enabled=False)

    contexts = execution_contexts.list_execution_contexts(workspace="browser", user=user, db=db_session)

    assert contexts == []


@pytest.mark.parametrize(
    ("manager_role", "portal_role", "expected_portal_role"),
    [
        (None, PortalAccountRole.PORTAL_USER.value, PortalAccountRole.PORTAL_USER.value),
        (None, PortalAccountRole.PORTAL_MANAGER.value, PortalAccountRole.PORTAL_MANAGER.value),
        (
            ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
            PortalAccountRole.PORTAL_MANAGER.value,
            PortalAccountRole.PORTAL_MANAGER.value,
        ),
    ],
)
def test_browser_workspace_returns_enabled_portal_account_roles(
    db_session,
    monkeypatch,
    manager_role,
    portal_role,
    expected_portal_role,
):
    user = _create_user(db_session)
    endpoint = _create_endpoint(db_session, name=f"portal-browser-{portal_role}")
    account = _create_account(
        db_session,
        name=f"portal-browser-{portal_role}",
        rgw_account_id=f"RGW-{portal_role}-{bool(manager_role)}",
        storage_endpoint=endpoint,
    )
    db_session.add(
        UserS3Account(
            user_id=user.id,
            account_id=account.id,
            manager_role=manager_role,
            portal_role=portal_role,
            browser_mode="portal",
        )
    )
    db_session.commit()
    _configure_portal_browser_catalog(monkeypatch, enabled=True)

    contexts = execution_contexts.list_execution_contexts(workspace="browser", user=user, db=db_session)

    assert len(contexts) == 1
    context = contexts[0]
    assert context.id == str(account.id)
    assert context.kind == "portal_account"
    assert context.portal_role == expected_portal_role
    assert context.manager_role is None
    assert context.capabilities.can_manage_iam is False
    assert context.capabilities.admin_api_capable is False


def test_browser_workspace_returns_enabled_group_portal_account(db_session, monkeypatch):
    user = _create_user(db_session)
    endpoint = _create_endpoint(db_session, name="portal-browser-group")
    account = _create_account(
        db_session,
        name="portal-browser-group",
        rgw_account_id="RGW-PORTAL-GROUP",
        storage_endpoint=endpoint,
    )
    group = UiGroup(name="Portal Browser members")
    db_session.add(group)
    db_session.flush()
    db_session.add_all(
        [
            UserUiGroup(user_id=user.id, group_id=group.id),
            UiGroupS3Account(
                group_id=group.id,
                account_id=account.id,
                manager_role=None,
                portal_role=PortalAccountRole.PORTAL_USER.value,
                browser_mode="portal",
            ),
        ]
    )
    db_session.commit()
    _configure_portal_browser_catalog(monkeypatch, enabled=True)

    contexts = execution_contexts.list_execution_contexts(workspace="browser", user=user, db=db_session)

    assert [(context.id, context.kind, context.portal_role) for context in contexts] == [
        (str(account.id), "portal_account", PortalAccountRole.PORTAL_USER.value)
    ]


@pytest.mark.parametrize(
    ("portal_enabled", "browser_mode", "expected"),
    [(False, "portal", False), (True, None, False), (True, "portal", True)],
)
def test_browser_workspace_requires_an_explicit_portal_grant(db_session, monkeypatch, portal_enabled, browser_mode, expected):
    user = _create_user(db_session)
    endpoint = _create_endpoint(db_session, name="portal-grant")
    account = _create_account(db_session, name="portal-grant", rgw_account_id="RGW-GRANT", storage_endpoint=endpoint)
    db_session.add(UserS3Account(
        user_id=user.id, account_id=account.id, manager_role=None,
        portal_role=PortalAccountRole.PORTAL_USER.value, browser_mode=browser_mode,
    ))
    db_session.commit()
    _configure_portal_browser_catalog(monkeypatch, enabled=portal_enabled)
    contexts = execution_contexts.list_execution_contexts(workspace="browser", user=user, db=db_session)
    assert (str(account.id) in {context.id for context in contexts}) is expected


@pytest.mark.parametrize(
    "disabled_gate",
    ["browser_enabled", "browser_root_enabled", "portal_enabled", "browser_portal_enabled"],
)
def test_browser_workspace_global_gates_override_enabled_project(
    db_session,
    monkeypatch,
    disabled_gate,
):
    user = _create_user(db_session)
    endpoint = _create_endpoint(db_session, name=f"portal-gate-{disabled_gate}")
    account = _create_account(
        db_session,
        name="portal-gated-account",
        rgw_account_id="RGW-PORTAL-GATED",
        storage_endpoint=endpoint,
    )
    grant = UserS3Account(
        user_id=user.id,
        account_id=account.id,
        manager_role=None,
        portal_role=PortalAccountRole.PORTAL_USER.value,
        browser_mode="portal",
    )
    db_session.add(grant)
    db_session.commit()
    settings = _configure_portal_browser_catalog(monkeypatch, enabled=True)
    assert [context.id for context in execution_contexts.list_execution_contexts(workspace="browser", user=user, db=db_session)] == [str(account.id)]

    setattr(settings.general, disabled_gate, False)
    def unexpected_credentials(*_args):
        pytest.fail("A disabled Browser mode must be rejected before credentials are resolved")

    monkeypatch.setattr(PortalService, "get_portal_credentials", unexpected_credentials)
    assert execution_contexts.list_execution_contexts(workspace="browser", user=user, db=db_session) == []
    with pytest.raises(HTTPException) as unavailable:
        resolve_s3_execution_context(_browser_request("buckets/search"), str(account.id), user, db_session)
    assert unavailable.value.status_code == 403
    assert grant.browser_mode == "portal"

    setattr(settings.general, disabled_gate, True)
    context = resolve_s3_execution_context(
        _browser_request("buckets/search"), str(account.id), user, db_session, metadata_only=True,
    )
    assert context.browser_mode == "portal"


def test_browser_workspace_never_reuses_manager_account_context(db_session, monkeypatch):
    user = _create_user(db_session)
    endpoint = _create_endpoint(db_session, name="portal-manager-endpoint")
    account = _create_account(
        db_session,
        name="portal-manager-account",
        rgw_account_id="RGWPORTALMANAGER0001",
        storage_endpoint=endpoint,
    )
    db_session.add(
        UserS3Account(
            user_id=user.id,
            account_id=account.id,
            manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
            portal_role=None,
        )
    )
    db_session.commit()

    _configure_portal_browser_catalog(monkeypatch, enabled=True)

    contexts = execution_contexts.list_execution_contexts(workspace="browser", user=user, db=db_session)

    assert contexts == []


def test_standalone_browser_selects_only_granted_modes_and_preserves_group_fallback(db_session, monkeypatch):
    settings = _configure_portal_browser_catalog(monkeypatch, enabled=True)
    user = _create_user(db_session)
    endpoint = _create_endpoint(db_session, name="browser-modes")
    account = _create_account(db_session, name="browser-modes", rgw_account_id="RGW-MODES", storage_endpoint=endpoint)
    group = UiGroup(name="Root Browser access")
    db_session.add(group)
    db_session.flush()
    db_session.add_all([
        UserS3Account(user_id=user.id, account_id=account.id, browser_mode="personal_iam"),
        UiGroupS3Account(group_id=group.id, account_id=account.id, browser_mode="account_root"),
        UserUiGroup(user_id=user.id, group_id=group.id),
    ])
    db_session.commit()
    service = EffectiveAccessService(db_session)
    decision = service.resolve_user(user).browser_access[("account", account.id)]
    assert decision.mode == "personal_iam"
    assert decision.blocked_modes == {"account_root": "shared_identity_disabled"}
    assert {(grant.mode, grant.source.kind) for grant in decision.grants} == {
        ("personal_iam", "direct"), ("account_root", "group"),
    }

    settings.general.allow_shared_identity_access = True
    contexts = execution_contexts.list_execution_contexts(workspace="browser", user=user, db=db_session)
    assert [(context.id, context.browser_mode) for context in contexts] == [(str(account.id), "account_root")]
    assert "previous_context_ids" not in contexts[0].model_dump()
    assert execution_contexts.list_execution_contexts(workspace="manager", user=user, db=db_session) == []
    assert service.list_portal_accounts(user) == []


def test_hidden_browser_only_association_survives_manager_replacement(db_session, monkeypatch):
    settings = _configure_portal_browser_catalog(monkeypatch, enabled=True)
    user = _create_user(db_session)
    account = _create_account(db_session, name="hidden-browser", rgw_account_id="RGW-HIDDEN")
    grant = UserS3Account(
        user_id=user.id,
        account_id=account.id,
        manager_role="account_administrator",
        browser_mode="personal_iam",
    )
    db_session.add(grant)
    db_session.commit()
    settings.general.browser_root_enabled = False
    UserAssociationsService(db_session).set_account_links(user, [])
    db_session.commit()
    assert grant.manager_role is None
    assert grant.browser_mode == "personal_iam"
    assert execution_contexts.list_execution_contexts(workspace="browser", user=user, db=db_session) == []
    settings.general.browser_root_enabled = True
    assert EffectiveAccessService(db_session).resolve_user(user).browser_mode("account", account.id) == "personal_iam"


def test_disabled_shared_identity_refuses_new_api_assignment(db_session, monkeypatch):
    _configure_portal_browser_catalog(monkeypatch, enabled=True)
    user = _create_user(db_session)
    account = _create_account(db_session, name="disabled-root", rgw_account_id="RGW-NOROOT")
    with pytest.raises(ValueError, match="Shared identity access is disabled"):
        UserAssociationsService(db_session).set_account_links(user, [
            AccountMembership(account_id=account.id, manager_role=None, portal_role=None,
                              allow_manager_browser_data_access=False, browser_mode="account_root"),
        ])


def test_standalone_s3_user_and_shared_connection_do_not_grant_manager(db_session, monkeypatch):
    settings = _configure_portal_browser_catalog(monkeypatch, enabled=True)
    settings.general.managed_rgw_users_enabled = True
    settings.general.shared_s3_connections_enabled = True
    user = _create_user(db_session)
    s3_user = _create_s3_user(db_session, name="browser-native-user", uid="native-uid")
    connection = _create_connection(
        db_session, name="shared-browser", created_by_user_id=user.id,
        is_shared=True, access_manager=True, access_browser=False, can_manage_iam=False,
    )
    db_session.add_all([
        UserS3User(user_id=user.id, s3_user_id=s3_user.id, manager_access=False, browser_mode="personal_key"),
        UserS3Connection(user_id=user.id, s3_connection_id=connection.id, manager_access=False, browser_access=True),
    ])
    db_session.commit()
    contexts = execution_contexts.list_execution_contexts(workspace="browser", user=user, db=db_session)
    assert {context.browser_mode for context in contexts} == {"personal_key", "connection"}
    assert execution_contexts.list_execution_contexts(workspace="manager", user=user, db=db_session) == []


def _browser_request(path: str, surface: str | None = None):
    headers = [] if surface is None else [(b"x-s3-workspace", surface.encode())]
    return Request({"type": "http", "method": "GET", "path": f"/api/browser/{path}", "headers": headers})


def test_browser_portal_only_uses_storage_profile_and_cannot_open_embedded_portal(db_session, monkeypatch):
    _configure_portal_browser_catalog(monkeypatch, enabled=True)
    user = _create_user(db_session)
    endpoint = _create_endpoint(db_session, name="browser-portal-only")
    account = _create_account(db_session, name="browser-portal-only", rgw_account_id="RGW-PO", storage_endpoint=endpoint)
    db_session.add(UserS3Account(user_id=user.id, account_id=account.id, browser_mode="portal"))
    db_session.commit()
    credential_roles = []

    def credentials(_self, _user, _account, role):
        credential_roles.append(role)
        return "TEST-PORTAL-KEY", "TEST-PORTAL-SECRET"

    monkeypatch.setattr(PortalService, "get_portal_credentials", credentials)
    monkeypatch.setattr(PortalService, "list_storage_spaces", lambda *_args: [])
    context = resolve_s3_execution_context(_browser_request("buckets/search"), str(account.id), user, db_session)
    assert context.browser_mode == "portal"
    assert context.portal_browser_access.portal_role is None
    assert context.portal_allowed_buckets == set()
    assert credential_roles == ["browser_portal"]
    with pytest.raises(HTTPException) as unavailable:
        resolve_s3_execution_context(_browser_request("buckets/search", "portal"), str(account.id), user, db_session)
    assert unavailable.value.status_code == 403
    with pytest.raises(HTTPException) as restricted:
        resolve_s3_execution_context(_browser_request("sts/credentials"), str(account.id), user, db_session)
    assert restricted.value.status_code == 403
    assert credential_roles == ["browser_portal"]


def test_profile_withdrawal_retains_last_native_identity_and_policy(db_session, monkeypatch):
    settings = _configure_portal_browser_catalog(monkeypatch, enabled=True)
    settings.general.private_s3_connections_enabled = True
    user = _create_user(db_session)
    endpoint = _create_endpoint(db_session, name="retained-key")
    account = _create_account(db_session, name="retained-key", rgw_account_id="RGW-RETAIN", storage_endpoint=endpoint)
    connection = _create_connection(
        db_session, name="retained-managed", created_by_user_id=user.id,
        access_manager=True, access_browser=True, can_manage_iam=False, storage_endpoint=endpoint,
    )
    connection.server_managed = True
    connection.rgw_account_id = account.rgw_account_id
    username = f"bkr-private-u{user.id}-acc{account.id}"
    original_key = connection.access_key_id
    deleted = []
    monkeypatch.setattr(
        "app.services.managed_private_access_iam_service.ManagedPrivateAccessIAMService.for_context",
        lambda *_: SimpleNamespace(delete_access_key=lambda name, key: deleted.append((name, key))),
    )
    access = ManagedPrivateAccess(
        owner_user_id=user.id, source_context_type="account", source_context_id=account.id,
        s3_connection_id=connection.id, state="active", browser_self_service=True,
        remote_principal_type="iam_user", remote_principal_identifier=username, iam_username=username,
        created_remote_principal=True, created_access_key=True,
        access_key_id=connection.access_key_id, iam_inline_policy_names=["CustomizedPolicy"],
    )
    db_session.add(access)
    db_session.commit()
    service = EffectiveAccessService(db_session)
    assert service.resolve_user(user).browser_mode("account", account.id) == "personal_iam"
    assert NativeS3AccessService(db_session).remove_self_service(user, user.id, provisioning_id=access.id)
    assert service.resolve_user(user).browser_mode("account", account.id) is None
    db_session.refresh(access)
    db_session.refresh(connection)
    assert deleted == [(username, original_key)]
    assert access.state == "active" and access.key_state == "revoked"
    assert access.iam_inline_policy_names == ["CustomizedPolicy"]
    assert not (connection.is_active or connection.access_manager or connection.access_browser)
    assert not connection.access_key_id and not connection.secret_access_key
    assert NativeS3AccessService(db_session).list(user)[0].state == "retained"


def test_connection_context_includes_endpoint_capabilities_when_bound_to_endpoint(db_session):
    user = _create_user(db_session)
    endpoint = _create_endpoint(db_session, name="ceph-conn-caps")
    connection = _create_connection(
        db_session,
        created_by_user_id=user.id,
        name="endpoint-backed-conn",
        can_manage_iam=True,
        access_manager=True,
        storage_endpoint=endpoint,
    )

    contexts = execution_contexts.list_execution_contexts(workspace="manager", user=user, db=db_session)
    connection_context = next((context for context in contexts if context.id == f"conn-{connection.id}"), None)

    assert connection_context is not None
    assert connection_context.endpoint_id == endpoint.id
    assert connection_context.storage_endpoint_capabilities is not None
    assert connection_context.storage_endpoint_capabilities.get("metrics") is True
    assert connection_context.storage_endpoint_capabilities.get("usage") is True
    assert connection_context.storage_endpoint_capabilities.get("iam") is True


def test_manager_catalog_exposes_only_compatible_multisite_execution_destinations(db_session):
    user = _create_user(db_session)
    user.allow_multisite_endpoint_switching = True
    origin = _create_endpoint(
        db_session,
        name="multisite-zone-a",
        realm_id="realm-a",
        zonegroup_id="zonegroup-a",
        zone_id="zone-a",
    )
    destination = _create_endpoint(
        db_session,
        name="multisite-zone-b",
        realm_id="realm-a",
        zonegroup_id="zonegroup-a",
        zone_id="zone-b",
    )
    _create_endpoint(
        db_session,
        name="other-zonegroup",
        realm_id="realm-a",
        zonegroup_id="zonegroup-b",
        zone_id="zone-c",
    )
    _create_endpoint(
        db_session,
        name="other-provider",
        provider="aws",
        realm_id="realm-a",
        zonegroup_id="zonegroup-a",
    )
    account = _create_account(
        db_session,
        name="multisite-account",
        rgw_account_id="RGWMULTISITE0001",
        storage_endpoint=origin,
    )
    s3_user = S3User(
        name="multisite-user",
        rgw_user_uid="multisite-user",
        rgw_access_key="MULTISITE-AK",
        rgw_secret_key="MULTISITE-SK",
        storage_endpoint_id=origin.id,
    )
    db_session.add(s3_user)
    db_session.flush()
    connection = _create_connection(
        db_session,
        created_by_user_id=user.id,
        name="multisite-connection",
        can_manage_iam=True,
        access_manager=True,
        storage_endpoint=origin,
    )
    shared_connection = _create_connection(
        db_session,
        created_by_user_id=user.id,
        name="multisite-shared-connection",
        can_manage_iam=True,
        access_manager=True,
        access_browser=False,
        is_shared=True,
        storage_endpoint=origin,
    )
    db_session.add_all(
        [
            UserS3Account(
                user_id=user.id,
                account_id=account.id,
                manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
                portal_role=None,
            ),
            UserS3User(user_id=user.id, s3_user_id=s3_user.id),
            UserS3Connection(user_id=user.id, s3_connection_id=shared_connection.id),
        ]
    )
    db_session.commit()

    contexts = execution_contexts.list_execution_contexts(workspace="manager", user=user, db=db_session)
    compatible_ids = [origin.id, destination.id]
    for context_id in (str(account.id), f"s3u-{s3_user.id}"):
        context = next(item for item in contexts if item.id == context_id)
        assert context.destination_switching_allowed is True
        assert [item.endpoint_id for item in context.execution_destinations] == compatible_ids
        assert [item.zone_id for item in context.execution_destinations] == ["zone-a", "zone-b"]

    connection_context = next(item for item in contexts if item.id == f"conn-{connection.id}")
    assert connection_context.destination_switching_allowed is True
    assert [item.endpoint_id for item in connection_context.execution_destinations] == compatible_ids
    shared_context = next(item for item in contexts if item.id == f"conn-{shared_connection.id}")
    assert shared_context.destination_switching_allowed is True
    assert [item.endpoint_id for item in shared_context.execution_destinations] == compatible_ids

    user.allow_multisite_endpoint_switching = False
    db_session.commit()
    contexts = execution_contexts.list_execution_contexts(workspace="manager", user=user, db=db_session)
    account_context = next(item for item in contexts if item.id == str(account.id))
    assert account_context.destination_switching_allowed is False
    assert account_context.execution_destinations == []


def test_browser_catalog_exposes_multisite_destinations_for_endpoint_backed_connections(db_session):
    user = _create_user(db_session)
    user.allow_multisite_endpoint_switching = True
    origin = _create_endpoint(
        db_session,
        name="browser-multisite-zone-a",
        realm_id="realm-browser",
        zonegroup_id="zonegroup-browser",
        zone_id="zone-a",
    )
    destination = _create_endpoint(
        db_session,
        name="browser-multisite-zone-b",
        realm_id="realm-browser",
        zonegroup_id="zonegroup-browser",
        zone_id="zone-b",
    )
    connection = _create_connection(
        db_session,
        created_by_user_id=user.id,
        name="browser-multisite-connection",
        can_manage_iam=False,
        access_manager=False,
        access_browser=True,
        storage_endpoint=origin,
    )

    contexts = execution_contexts.list_execution_contexts(workspace="browser", user=user, db=db_session)
    context = next(item for item in contexts if item.id == f"conn-{connection.id}")

    assert context.destination_switching_allowed is True
    assert [item.endpoint_id for item in context.execution_destinations] == [origin.id, destination.id]


def test_browser_catalog_does_not_offer_multisite_destinations_for_custom_connections(db_session):
    user = _create_user(db_session)
    user.allow_multisite_endpoint_switching = True
    connection = _create_connection(
        db_session,
        created_by_user_id=user.id,
        name="browser-custom-connection",
        can_manage_iam=False,
        access_manager=False,
        access_browser=True,
    )

    contexts = execution_contexts.list_execution_contexts(workspace="browser", user=user, db=db_session)
    context = next(item for item in contexts if item.id == f"conn-{connection.id}")

    assert context.destination_switching_allowed is False
    assert context.execution_destinations == []


def test_execution_contexts_exclude_inactive_connections(db_session):
    user = _create_user(db_session)
    active_connection = _create_connection(
        db_session,
        created_by_user_id=user.id,
        name="active-conn",
        can_manage_iam=False,
        access_manager=True,
        access_browser=True,
        is_active=True,
    )
    inactive_connection = _create_connection(
        db_session,
        created_by_user_id=user.id,
        name="inactive-conn",
        can_manage_iam=False,
        access_manager=True,
        access_browser=True,
        is_active=False,
    )

    browser_contexts = execution_contexts.list_execution_contexts(workspace="browser", user=user, db=db_session)
    browser_ids = {context.id for context in browser_contexts}
    assert f"conn-{active_connection.id}" in browser_ids
    assert f"conn-{inactive_connection.id}" not in browser_ids

    manager_contexts = execution_contexts.list_execution_contexts(workspace="manager", user=user, db=db_session)
    manager_ids = {context.id for context in manager_contexts}
    assert f"conn-{active_connection.id}" in manager_ids
    assert f"conn-{inactive_connection.id}" not in manager_ids


def test_workspace_access_defaults_to_browser_for_private_connection_only(db_session, monkeypatch):
    user = _create_user(db_session)
    _create_connection(
        db_session,
        created_by_user_id=user.id,
        name="private-browser-only",
        can_manage_iam=False,
        access_manager=False,
        access_browser=True,
    )
    monkeypatch.setattr(
        app_settings_service,
        "load_app_settings",
        lambda: AppSettings(
            general=GeneralSettings(
                manager_enabled=True,
                browser_enabled=True,
                browser_root_enabled=True,
                portal_enabled=True,
            )
        ),
    )

    access = execution_contexts.get_workspace_access(user=user, db=db_session)

    assert access.manager.available is False
    assert access.browser.available is True
    assert access.browser.context_count == 1
    assert access.portal.available is False
    assert access.default_workspace == "browser"


def test_workspace_access_hides_admin_when_runtime_surface_is_disabled(db_session, monkeypatch):
    user = _create_user(db_session)
    user.role = UserRole.UI_ADMIN.value
    db_session.commit()
    monkeypatch.setattr(
        app_settings_service,
        "load_app_settings",
        lambda: AppSettings(
            general=GeneralSettings(
                manager_enabled=True,
                browser_enabled=True,
                browser_root_enabled=True,
                portal_enabled=True,
                ceph_admin_enabled=True,
                storage_ops_enabled=True,
            )
        ),
    )
    monkeypatch.setattr(
        execution_context_catalog_service,
        "get_runtime_settings",
        lambda: SimpleNamespace(
            runtime_surfaces=["manager", "portal", "browser"],
        ),
    )

    access = execution_contexts.get_workspace_access(user=user, db=db_session)

    assert access.admin.available is False
    assert access.admin.context_count == 0
    assert access.default_workspace is None


def test_workspace_access_counts_enabled_portal_project_and_keeps_portal_default(db_session, monkeypatch):
    user = _create_user(db_session)
    endpoint = _create_endpoint(db_session, name="portal-workspace-access")
    account = _create_account(
        db_session,
        name="portal-workspace-access",
        rgw_account_id="RGW-PORTAL-WORKSPACE",
        storage_endpoint=endpoint,
    )
    db_session.add(
        UserS3Account(
            user_id=user.id,
            account_id=account.id,
            manager_role=None,
            portal_role=PortalAccountRole.PORTAL_USER.value,
            browser_mode="portal",
        )
    )
    db_session.commit()
    settings = _configure_portal_browser_catalog(monkeypatch, enabled=True)
    monkeypatch.setattr(app_settings_service, "load_app_settings_for_db", lambda _db: settings)

    access = execution_contexts.get_workspace_access(user=user, db=db_session)

    assert access.portal.available is True
    assert access.browser.available is True
    assert access.browser.context_count == 1
    assert access.default_workspace == "portal"


def test_workspace_access_excludes_portal_role_on_incompatible_account(db_session, monkeypatch):
    user = _create_user(db_session)
    account = _create_account(
        db_session,
        name="portal-without-endpoint",
        rgw_account_id="RGWINCOMPATIBLEPORTAL0001",
    )
    db_session.add(
        UserS3Account(
            user_id=user.id,
            account_id=account.id,
            manager_role=ManagerAccountRole.ACCOUNT_ADMINISTRATOR.value,
            portal_role=None,
        )
    )
    db_session.commit()
    settings = _configure_portal_browser_catalog(monkeypatch, enabled=True)
    settings.general.manager_enabled = False
    monkeypatch.setattr(app_settings_service, "load_app_settings_for_db", lambda _db: settings)

    access = execution_contexts.get_workspace_access(user=user, db=db_session)

    assert access.portal.available is False
    assert access.portal.context_count == 0
    assert access.browser.available is False
    assert access.browser.context_count == 0
    assert access.default_workspace is None

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from importlib import util
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from pydantic import ValidationError
import sqlalchemy as sa
from sqlalchemy import create_engine, select, text

from app.core.config import OIDCProviderSettings, Settings
from app.db import AuditLog, OidcLoginState, OidcProvider, User
from app.core.domain_enums import UserRole
from app.main import app
from app.models.oidc import OIDCProviderAdminPayload
from app.routers import dependencies
from app.services.oidc_provider_settings_service import (
    _validate_production_payload,
    list_effective_oidc_providers,
    resolve_oidc_provider_map,
)
from app.services.oidc_service import OidcService
from tests.auth_test_utils import authenticate_ui_client


def _provider_settings(*, enabled: bool = True, display_name: str = "Google") -> OIDCProviderSettings:
    return OIDCProviderSettings(
        display_name=display_name,
        discovery_url="https://issuer.example.test/.well-known/openid-configuration",
        client_id="client-id",
        client_secret="env-secret",
        redirect_uri="https://app.example.test/auth/callback",
        scopes=["openid", "email", "profile"],
        enabled=enabled,
    )


def _admin_payload(**overrides) -> OIDCProviderAdminPayload:
    payload = {
        "provider_id": "ui",
        "display_name": "UI Provider",
        "discovery_url": "https://issuer.example.test/.well-known/openid-configuration",
        "client_id": "client-id",
        "redirect_uri": "https://app.example.test/auth/callback",
        "scopes": ["openid", "email"],
        "prompt": None,
        "enabled": True,
        "icon_url": None,
        "use_pkce": True,
        "use_nonce": True,
        "linking_policy": "manual",
        "trusted_email_domains": [],
    }
    payload.update(overrides)
    return OIDCProviderAdminPayload.model_validate(payload)


def test_production_oidc_payload_uses_shared_security_policy():
    settings = Settings(
        _env_file=None,
        app_env="production",
        public_origins=["https://app.example.test"],
    )

    _validate_production_payload(_admin_payload(), settings)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"discovery_url": "http://issuer.example.test/.well-known/openid-configuration"}, "discovery must use HTTPS"),
        ({"redirect_uri": "http://app.example.test/auth/callback"}, "redirect must use a configured PUBLIC_ORIGIN"),
        ({"redirect_uri": "https://other.example.test/auth/callback"}, "redirect must use a configured PUBLIC_ORIGIN"),
        ({"use_pkce": False}, "PKCE and nonce are mandatory"),
        ({"use_nonce": False}, "PKCE and nonce are mandatory"),
    ],
)
def test_production_oidc_payload_rejects_insecure_settings(overrides, message):
    settings = Settings(
        _env_file=None,
        app_env="production",
        public_origins=["https://app.example.test"],
    )

    with pytest.raises(ValueError, match=message):
        _validate_production_payload(_admin_payload(**overrides), settings)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("scopes", "openid,email"),
        ("scopes", None),
        ("trusted_email_domains", "example.com"),
        ("trusted_email_domains", None),
    ],
)
def test_admin_oidc_payload_requires_list_collection_fields(field: str, value: object):
    payload = {
        "provider_id": "ui",
        "display_name": "UI Provider",
        "discovery_url": "https://issuer.example.test/.well-known/openid-configuration",
        "client_id": "client-id",
        "redirect_uri": "https://app.example.test/auth/callback",
        "scopes": ["openid", "email"],
        "prompt": None,
        "enabled": True,
        "icon_url": None,
        "use_pkce": True,
        "use_nonce": True,
        "linking_policy": "manual",
        "trusted_email_domains": ["example.com"],
    }
    payload[field] = value

    with pytest.raises(ValidationError):
        OIDCProviderAdminPayload.model_validate(payload)


def test_admin_oidc_payload_requires_complete_configuration_but_not_secret_controls():
    payload = {
        "provider_id": "ui",
        "display_name": "UI Provider",
        "discovery_url": "https://issuer.example.test/.well-known/openid-configuration",
        "client_id": "client-id",
        "redirect_uri": "https://app.example.test/auth/callback",
        "scopes": ["openid", "email"],
        "prompt": None,
        "enabled": True,
        "icon_url": None,
        "use_pkce": True,
        "use_nonce": True,
        "linking_policy": "manual",
        "trusted_email_domains": [],
    }

    OIDCProviderAdminPayload.model_validate(payload)

    incomplete = dict(payload)
    incomplete.pop("enabled")
    with pytest.raises(ValidationError):
        OIDCProviderAdminPayload.model_validate(incomplete)


def test_environment_oidc_provider_rejects_unknown_fields():
    payload = _provider_settings().model_dump()
    payload["obsolete_field"] = True

    with pytest.raises(ValidationError, match="obsolete_field"):
        Settings(oidc_providers={"google": payload})


def test_settings_normalizes_oidc_provider_ids_and_rejects_invalid_or_duplicate_keys():
    settings = Settings(_env_file=None, oidc_providers={"  Google  ": _provider_settings()})
    assert list(settings.oidc_providers) == ["google"]

    with pytest.raises(ValidationError, match="OIDC provider keys"):
        Settings(_env_file=None, oidc_providers={"google/prod": _provider_settings()})
    with pytest.raises(ValidationError, match="Duplicate OIDC provider key"):
        Settings(
            _env_file=None,
            oidc_providers={
                "Google": _provider_settings(),
                "google": _provider_settings(),
            }
        )


def test_environment_oidc_provider_parses_security_lists_from_nested_env(monkeypatch):
    variables = {
        "OIDC_PROVIDERS__google__display_name": "Google",
        "OIDC_PROVIDERS__google__discovery_url": (
            "https://accounts.google.com/.well-known/openid-configuration"
        ),
        "OIDC_PROVIDERS__google__client_id": "client-id",
        "OIDC_PROVIDERS__google__redirect_uri": "http://localhost:5173/oidc/google/callback",
        "OIDC_PROVIDERS__google__scopes": '["openid","email","profile"]',
        "OIDC_PROVIDERS__google__allowed_algorithms": '["RS256"]',
        "OIDC_PROVIDERS__google__allowed_hosts": (
            '["accounts.google.com","oauth2.googleapis.com","www.googleapis.com",'
            '"openidconnect.googleapis.com"]'
        ),
        "OIDC_PROVIDERS__google__linking_policy": "trusted_email",
        "OIDC_PROVIDERS__google__trusted_email_domains": '["Example.COM","example.com"]',
    }
    for name, value in variables.items():
        monkeypatch.setenv(name, value)

    provider = Settings(_env_file=None).oidc_providers["google"]

    assert provider.allowed_algorithms == ["RS256"]
    assert provider.allowed_hosts == [
        "accounts.google.com",
        "oauth2.googleapis.com",
        "www.googleapis.com",
        "openidconnect.googleapis.com",
    ]
    assert provider.linking_policy == "trusted_email"
    assert provider.trusted_email_domains == ["example.com"]


@pytest.mark.parametrize(
    ("field", "expected_error"),
    [
        ("scopes", "Unable to parse scopes JSON"),
        ("allowed_hosts", "Unable to parse OIDC security list JSON"),
    ],
)
def test_environment_oidc_provider_preserves_list_json_errors(field: str, expected_error: str):
    payload = _provider_settings().model_dump()
    payload[field] = "[invalid"

    with pytest.raises(ValidationError, match=expected_error):
        OIDCProviderSettings.model_validate(payload)


def _ui_provider(provider_id: str, *, enabled: bool = True, display_name: str | None = None) -> OidcProvider:
    return OidcProvider(
        provider_id=provider_id,
        display_name=display_name or provider_id.title(),
        discovery_url=f"https://{provider_id}.example.test/.well-known/openid-configuration",
        client_id=f"{provider_id}-client",
        client_secret=f"{provider_id}-secret",
        redirect_uri=f"https://app.example.test/auth/{provider_id}/callback",
        scopes=["openid", "email"],
        enabled=enabled,
        use_pkce=True,
        use_nonce=True,
    )


def _superadmin_user() -> User:
    return User(
        id=4001,
        email="superadmin@example.com",
        full_name="Super Admin",
        hashed_password="x",
        is_active=True,
        role=UserRole.UI_SUPERADMIN.value,
    )


def _authenticate_superadmin(client, db_session) -> None:
    actor = _superadmin_user()
    db_session.add(actor)
    db_session.commit()
    authenticate_ui_client(client, db_session, actor, mfa_verified=True)


def test_oidc_providers_migration_creates_and_drops_table(monkeypatch):
    migration_path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0054_oidc_providers.py"
    spec = util.spec_from_file_location("migration_0054_oidc_providers", migration_path)
    assert spec is not None and spec.loader is not None
    migration = util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        operations = Operations(MigrationContext.configure(connection))
        monkeypatch.setattr(migration, "op", operations)

        migration.upgrade()
        inspector = sa.inspect(connection)
        assert "oidc_providers" in inspector.get_table_names()
        columns = {column["name"] for column in inspector.get_columns("oidc_providers")}
        assert {
            "provider_id",
            "display_name",
            "discovery_url",
            "client_id",
            "client_secret",
            "redirect_uri",
            "scopes_json",
            "prompt",
            "enabled",
            "icon_url",
            "use_pkce",
            "use_nonce",
            "created_at",
            "updated_at",
        } <= columns

        migration.downgrade()
        assert "oidc_providers" not in sa.inspect(connection).get_table_names()


def test_oidc_resolver_merges_env_and_ui_with_env_precedence(db_session):
    settings = Settings(
        oidc_state_ttl_seconds=60,
        oidc_providers={"google": _provider_settings(display_name="Env Google")},
    )
    db_session.add_all(
        [
            _ui_provider("google", display_name="Shadow Google"),
            _ui_provider("ui", display_name="UI Provider"),
            _ui_provider("disabled", enabled=False, display_name="Disabled Provider"),
        ]
    )
    db_session.commit()

    effective = list_effective_oidc_providers(db_session, settings)
    by_id = {item.provider_id: item for item in effective}
    assert by_id["google"].source == "environment"
    assert by_id["google"].display_name == "Env Google"
    assert by_id["google"].editable is False
    assert by_id["google"].field_locks["client_id"].source == "OIDC_PROVIDERS__GOOGLE__CLIENT_ID"
    assert by_id["ui"].source == "ui"
    assert by_id["ui"].editable is True
    assert "disabled" in by_id

    runtime = resolve_oidc_provider_map(db_session, settings)
    assert runtime["google"].display_name == "Env Google"
    assert runtime["ui"].display_name == "UI Provider"

    service = OidcService(db_session, settings=settings)
    assert [provider.model_dump() for provider in service.list_providers()] == [
        {"id": "google", "display_name": "Env Google", "icon_url": None},
        {"id": "ui", "display_name": "UI Provider", "icon_url": None},
    ]


def test_oidc_service_start_login_uses_ui_defined_provider(db_session, monkeypatch):
    db_session.add(_ui_provider("ui", display_name="UI Provider"))
    db_session.commit()
    service = OidcService(
        db_session,
        settings=Settings(oidc_state_ttl_seconds=60, oidc_providers={}),
    )
    monkeypatch.setattr(
        service,
        "_get_metadata",
        lambda *args, **kwargs: {
            "issuer": "https://ui.example.test",
            "authorization_endpoint": "https://ui.example.test/auth",
        },
    )

    result = service.start_login("ui", "/admin")

    assert result["provider"] == "ui"
    assert result["authorization_url"].startswith("https://ui.example.test/auth?")
    stored = db_session.scalars(
        select(OidcLoginState).where(OidcLoginState.state == result["state"])
    ).one()
    assert stored.provider == "ui"
    assert stored.issuer == "https://ui.example.test"
    assert stored.redirect_path == "/admin"


def test_admin_oidc_api_never_returns_secret_and_preserves_replaces_clears_it(client, db_session, monkeypatch):
    monkeypatch.setattr(
        "app.services.oidc_provider_settings_service.get_settings",
        lambda: Settings(oidc_providers={}, oidc_state_ttl_seconds=60),
    )
    app.dependency_overrides[dependencies.get_current_user] = _superadmin_user
    app.dependency_overrides.pop(dependencies.get_current_ui_superadmin, None)
    _authenticate_superadmin(client, db_session)

    payload = {
        "provider_id": "ui",
        "display_name": "UI Provider",
        "discovery_url": "https://issuer.example.test/.well-known/openid-configuration",
        "client_id": "client-id",
        "client_secret": "first-secret",
        "redirect_uri": "https://app.example.test/auth/callback",
        "scopes": ["openid", "email"],
        "prompt": "login",
        "enabled": True,
        "icon_url": "https://issuer.example.test/icon.svg",
        "use_pkce": True,
        "use_nonce": True,
        "linking_policy": "trusted_email",
        "trusted_email_domains": ["Example.COM"],
    }
    response = client.post("/api/admin/settings/oidc/providers", json=payload)
    assert response.status_code == 201, response.text
    body = response.json()
    assert "client_secret" not in body
    assert body["has_client_secret"] is True
    assert body["linking_policy"] == "trusted_email"
    assert body["trusted_email_domains"] == ["example.com"]

    raw_secret = db_session.execute(
        text("select client_secret from oidc_providers where provider_id = 'ui'")
    ).scalar_one()
    assert raw_secret != "first-secret"
    assert db_session.scalars(
        select(OidcProvider).where(OidcProvider.provider_id == "ui")
    ).one().client_secret == "first-secret"
    provider = db_session.scalars(
        select(OidcProvider).where(OidcProvider.provider_id == "ui")
    ).one()
    assert provider.linking_policy == "trusted_email"
    assert provider.trusted_email_domains == ["example.com"]

    listed = client.get("/api/admin/settings/oidc/providers")
    assert listed.status_code == 200, listed.text
    assert "client_secret" not in listed.json()[0]
    assert "first-secret" not in listed.text

    preserve_payload = {**payload, "display_name": "Updated Provider", "client_secret": ""}
    response = client.put("/api/admin/settings/oidc/providers/ui", json=preserve_payload)
    assert response.status_code == 200, response.text
    provider = db_session.scalars(
        select(OidcProvider).where(OidcProvider.provider_id == "ui")
    ).one()
    assert provider.display_name == "Updated Provider"
    assert provider.client_secret == "first-secret"

    replace_payload = {**preserve_payload, "client_secret": "second-secret"}
    response = client.put("/api/admin/settings/oidc/providers/ui", json=replace_payload)
    assert response.status_code == 200, response.text
    assert db_session.scalars(
        select(OidcProvider).where(OidcProvider.provider_id == "ui")
    ).one().client_secret == "second-secret"

    clear_payload = {**preserve_payload, "client_secret": "", "clear_client_secret": True}
    response = client.put("/api/admin/settings/oidc/providers/ui", json=clear_payload)
    assert response.status_code == 200, response.text
    assert db_session.scalars(
        select(OidcProvider).where(OidcProvider.provider_id == "ui")
    ).one().client_secret is None

    audit_payload = "\n".join(
        str(log.audit_metadata or {})
        for log in db_session.scalars(select(AuditLog)).all()
    )
    assert "first-secret" not in audit_payload
    assert "second-secret" not in audit_payload
    assert "oidc_provider.create" in {
        log.action for log in db_session.scalars(select(AuditLog)).all()
    }
    assert "oidc_provider.update" in {
        log.action for log in db_session.scalars(select(AuditLog)).all()
    }

    response = client.delete("/api/admin/settings/oidc/providers/ui")
    assert response.status_code == 200, response.text
    assert response.json() == {"status": "deleted"}
    assert db_session.scalars(
        select(OidcProvider).where(OidcProvider.provider_id == "ui")
    ).one_or_none() is None
    assert "oidc_provider.delete" in {
        log.action for log in db_session.scalars(select(AuditLog)).all()
    }


def test_admin_oidc_api_locks_environment_managed_provider(client, db_session, monkeypatch):
    monkeypatch.setattr(
        "app.services.oidc_provider_settings_service.get_settings",
        lambda: Settings(
            oidc_state_ttl_seconds=60,
            oidc_providers={"google": _provider_settings(display_name="Env Google")},
        ),
    )
    app.dependency_overrides[dependencies.get_current_user] = _superadmin_user
    app.dependency_overrides.pop(dependencies.get_current_ui_superadmin, None)
    _authenticate_superadmin(client, db_session)

    response = client.get("/api/admin/settings/oidc/providers")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body[0]["provider_id"] == "google"
    assert body[0]["source"] == "environment"
    assert body[0]["editable"] is False
    assert body[0]["field_locks"]["display_name"]["source"] == "OIDC_PROVIDERS__GOOGLE__DISPLAY_NAME"
    assert "client_secret" not in body[0]

    mutation = {
        "provider_id": "google",
        "display_name": "Blocked",
        "discovery_url": "https://issuer.example.test/.well-known/openid-configuration",
        "client_id": "client-id",
        "redirect_uri": "https://app.example.test/auth/callback",
        "scopes": ["openid"],
        "prompt": None,
        "enabled": True,
        "icon_url": None,
        "use_pkce": True,
        "use_nonce": True,
        "linking_policy": "manual",
        "trusted_email_domains": [],
    }
    assert client.post("/api/admin/settings/oidc/providers", json=mutation).status_code == 409
    assert client.put("/api/admin/settings/oidc/providers/google", json=mutation).status_code == 409
    assert client.delete("/api/admin/settings/oidc/providers/google").status_code == 409


def test_admin_oidc_api_maps_persisted_provider_conflicts_and_missing_updates(
    client,
    db_session,
    monkeypatch,
):
    monkeypatch.setattr(
        "app.services.oidc_provider_settings_service.get_settings",
        lambda: Settings(oidc_providers={}, oidc_state_ttl_seconds=60),
    )
    app.dependency_overrides[dependencies.get_current_user] = _superadmin_user
    app.dependency_overrides.pop(dependencies.get_current_ui_superadmin, None)
    _authenticate_superadmin(client, db_session)

    payload = {
        "provider_id": "ui",
        "display_name": "UI Provider",
        "discovery_url": "https://issuer.example.test/.well-known/openid-configuration",
        "client_id": "client-id",
        "redirect_uri": "https://app.example.test/auth/callback",
        "scopes": ["openid", "email"],
        "prompt": None,
        "enabled": True,
        "icon_url": None,
        "use_pkce": True,
        "use_nonce": True,
        "linking_policy": "manual",
        "trusted_email_domains": [],
    }
    assert client.post("/api/admin/settings/oidc/providers", json=payload).status_code == 201
    assert client.post("/api/admin/settings/oidc/providers", json=payload).status_code == 409

    missing_payload = {**payload, "provider_id": "missing"}
    response = client.put("/api/admin/settings/oidc/providers/missing", json=missing_payload)
    assert response.status_code == 404, response.text

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def _valid_production_settings(**overrides):
    values = {
        "app_env": "production",
        "public_origin": "https://s3.example.test",
        "webauthn_origin": "https://s3.example.test",
        "webauthn_rp_id": "s3.example.test",
        "refresh_token_cookie_secure": True,
        "refresh_token_cookie_samesite": "lax",
        "refresh_token_cookie_domain": None,
        "require_registered_s3_login_endpoints": True,
        "allowed_hosts": ["s3.example.test"],
        "trusted_proxy_cidrs": ["10.42.7.15/32"],
        "cors_origins": ["https://s3.example.test"],
        "ui_jwt_keys": ["ui-jwt-key-that-is-distinct-and-at-least-32-bytes"],
        "api_jwt_keys": ["api-jwt-key-that-is-distinct-and-at-least-32-bytes"],
        "credential_keys": ["credential-key-that-is-at-least-32-bytes"],
        "internal_cron_token": "internal-cron-token-that-is-at-least-32-bytes",
        "seed_s3_endpoint": "https://s3-storage.example.test",
        "seed_s3_secret_key": "seed-s3-secret-that-is-at-least-32-bytes",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def _oidc_provider(**overrides):
    values = {
        "display_name": "Corporate OIDC",
        "discovery_url": "https://idp.example.test/.well-known/openid-configuration",
        "client_id": "bucketreef",
        "redirect_uri": "https://s3.example.test/api/auth/oidc/corporate/callback",
    }
    values.update(overrides)
    return {"corporate": values}


def _ldap_provider(**overrides):
    values = {
        "display_name": "Corporate LDAP",
        "url": "ldaps://ldap.example.test",
        "user_base_dn": "ou=users,dc=example,dc=test",
    }
    values.update(overrides)
    return {"corporate": values}


def test_api_prefix_contract_accepts_the_canonical_values(monkeypatch):
    from app.core.config import _check_api_prefix_contract

    monkeypatch.delenv("API_PREFIX", raising=False)
    monkeypatch.delenv("REFRESH_TOKEN_COOKIE_PATH", raising=False)
    _check_api_prefix_contract()

    monkeypatch.setenv("API_PREFIX", "/api")
    monkeypatch.setenv("REFRESH_TOKEN_COOKIE_PATH", "/api/auth")
    _check_api_prefix_contract()

    monkeypatch.setenv("API_PREFIX", "/api/")
    monkeypatch.setenv("REFRESH_TOKEN_COOKIE_PATH", "/api/auth/")
    _check_api_prefix_contract()


def test_api_prefix_contract_rejects_inconsistent_values_without_echoing_them(monkeypatch):
    from app.core.config import _check_api_prefix_contract

    monkeypatch.delenv("REFRESH_TOKEN_COOKIE_PATH", raising=False)
    monkeypatch.setenv("API_PREFIX", "/custom-api-boundary")
    with pytest.raises(ValueError, match="API_PREFIX only supports") as error:
        _check_api_prefix_contract()
    assert "custom-api-boundary" not in str(error.value)

    monkeypatch.setenv("API_PREFIX", "/api")
    monkeypatch.setenv("REFRESH_TOKEN_COOKIE_PATH", "/elsewhere/auth")
    with pytest.raises(ValueError, match="REFRESH_TOKEN_COOKIE_PATH only supports") as error:
        _check_api_prefix_contract()
    assert "elsewhere" not in str(error.value)


def test_settings_load_external_identity_browser_settings(monkeypatch):
    monkeypatch.setenv("EXTERNAL_IDENTITY_LINK_ATTEMPT_TTL_SECONDS", "900")
    monkeypatch.setenv("EXTERNAL_IDENTITY_BROWSER_COOKIE_NAME", "external-link-binding")

    settings = Settings(_env_file=None)

    assert settings.external_identity_link_attempt_ttl_seconds == 900
    assert settings.external_identity_browser_cookie_name == "external-link-binding"


def test_settings_load_json_keyrings(monkeypatch):
    monkeypatch.setenv("UI_JWT_KEYS", '["ui-primary", "ui-previous"]')
    monkeypatch.setenv("API_JWT_KEYS", '["api-primary", "api-previous"]')
    monkeypatch.setenv("CREDENTIAL_KEYS", '["credential-primary", "credential-previous"]')

    settings = Settings(_env_file=None)

    assert settings.ui_jwt_keys == ["ui-primary", "ui-previous"]
    assert settings.api_jwt_keys == ["api-primary", "api-previous"]
    assert settings.credential_keys == ["credential-primary", "credential-previous"]


def test_settings_parse_outbound_host_allowlists(monkeypatch):
    monkeypatch.setenv(
        "USER_SUPPLIED_S3_ENDPOINT_ALLOWED_HOSTS",
        '["s3.example.test", "*.storage.example.test"]',
    )
    monkeypatch.setenv("WEBHOOK_ALLOWED_HOSTS", '["hooks.example.test", "*.events.example.test"]')

    settings = Settings(_env_file=None)

    assert settings.user_supplied_s3_endpoint_allowed_hosts == [
        "s3.example.test",
        "*.storage.example.test",
    ]
    assert settings.webhook_allowed_hosts == [
        "hooks.example.test",
        "*.events.example.test",
    ]


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("healthcheck_timeout_seconds", 0),
        ("healthcheck_interval_seconds", 0),
        ("healthcheck_retention_days", -1),
        ("healthcheck_degraded_latency_ms", -1),
        ("healthcheck_latency_baseline_window_days", 0),
        ("healthcheck_baseline_sample_size", 4),
        ("healthcheck_relative_degraded_ratio", -0.1),
        ("healthcheck_relative_degraded_min_delta_ms", -1),
        ("healthcheck_incident_recent_minutes", 0),
    ],
)
def test_settings_reject_healthcheck_values_below_runtime_minimums(setting, value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{setting: value})


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("bucket_migration_poll_interval_seconds", 0.19),
        ("bucket_migration_parallelism_max", 0),
        ("bucket_migration_parallelism_max", 129),
        ("bucket_migration_max_active_per_endpoint", 0),
        ("bucket_migration_max_active_per_endpoint", 65),
        ("bucket_migration_worker_lease_seconds", 14),
    ],
)
def test_settings_reject_bucket_migration_values_outside_runtime_limits(setting, value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{setting: value})


@pytest.mark.parametrize("variable", ["UI_JWT_KEYS", "API_JWT_KEYS", "CREDENTIAL_KEYS"])
def test_settings_reject_empty_keyrings(monkeypatch, variable):
    monkeypatch.setenv(variable, "[]")

    with pytest.raises(ValidationError, match="must contain at least one key"):
        Settings(_env_file=None)


def test_valid_production_authentication_configuration_is_accepted():
    settings = _valid_production_settings()
    assert settings.app_env == "production"


def test_valid_production_multi_origin_webauthn_configuration_is_accepted():
    settings = _valid_production_settings(
        public_origin="https://admin.example.test",
        public_origins=["https://app.example.test"],
        webauthn_origin="https://admin.example.test",
        webauthn_origins=["https://app.example.test"],
        webauthn_rp_id="example.test",
        allowed_hosts=["admin.example.test", "app.example.test"],
        cors_origins=["https://admin.example.test", "https://app.example.test"],
    )
    assert settings.effective_public_origins() == ["https://admin.example.test", "https://app.example.test"]
    assert settings.effective_webauthn_origins() == ["https://admin.example.test", "https://app.example.test"]


def test_valid_production_external_identity_configuration_is_accepted():
    settings = _valid_production_settings(
        oidc_providers=_oidc_provider(),
        ldap_providers=_ldap_provider(),
    )

    assert settings.oidc_providers["corporate"].enabled is True
    assert settings.ldap_providers["corporate"].tls_verify is True


def test_disabled_external_identity_providers_do_not_apply_production_security_policy():
    settings = _valid_production_settings(
        oidc_providers=_oidc_provider(
            enabled=False,
            use_pkce=False,
            use_nonce=False,
            discovery_url="http://idp.example.test/.well-known/openid",
            redirect_uri="http://other.example.test/callback",
        ),
        ldap_providers=_ldap_provider(enabled=False, allow_legacy_tls=True),
    )

    assert settings.oidc_providers["corporate"].enabled is False
    assert settings.ldap_providers["corporate"].enabled is False


@pytest.mark.parametrize(
    "override",
    [
        {"public_origin": "http://s3.example.test"},
        {"webauthn_origin": "https://other.example.test"},
        {"webauthn_rp_id": "other.example.test"},
        {"refresh_token_cookie_secure": False},
        {"refresh_token_cookie_domain": ".example.test"},
        {"refresh_token_cookie_samesite": "strict"},
        {"require_registered_s3_login_endpoints": False},
        {"allowed_hosts": ["other.example.test"]},
        {"allowed_hosts": ["*"]},
        {"cors_origins": ["https://other.example.test"]},
        {"trusted_proxy_cidrs": []},
        {"trusted_proxy_cidrs": ["0.0.0.0/0"]},
        {"ui_jwt_keys": ["change-me"]},
        {"api_jwt_keys": ["change-me"]},
        {"credential_keys": ["change-me"]},
        {"api_jwt_keys": ["ui-jwt-key-that-is-distinct-and-at-least-32-bytes"]},
        {"credential_keys": ["ui-jwt-key-that-is-distinct-and-at-least-32-bytes"]},
        {"seed_s3_endpoint": "http://s3-storage.example.test"},
        {"seed_s3_secret_key": "minio123"},
        {"internal_cron_token": "change-me"},
        {"internal_cron_token": None},
        {"oidc_providers": _oidc_provider(use_pkce=False)},
        {"oidc_providers": _oidc_provider(use_nonce=False)},
        {"oidc_providers": _oidc_provider(discovery_url="http://idp.example.test/.well-known/openid")},
        {"oidc_providers": _oidc_provider(redirect_uri="https://other.example.test/callback")},
        {"ldap_providers": _ldap_provider(tls_verify=False)},
        {"ldap_providers": _ldap_provider(allow_legacy_tls=True)},
    ],
)
def test_production_policy_risks_are_parsed_before_the_readiness_engine_classifies_them(override):
    settings = _valid_production_settings(**override)

    assert settings.app_env == "production"


def test_production_allows_webauthn_origin_outside_public_origins_for_readiness_diagnostics():
    settings = _valid_production_settings(
        webauthn_origins=["https://passkeys.example.test"],
        webauthn_rp_id="example.test",
    )

    assert settings.webauthn_origins == ["https://passkeys.example.test"]

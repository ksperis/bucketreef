# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import json
import ipaddress
import os
from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import urlparse

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings

from app.core.runtime_surfaces import RuntimeSurface, validate_runtime_surfaces

from app.core.domain_enums import LDAPLinkingPolicy, OIDCLinkingPolicy
from app.utils.identity_provider_ids import normalize_identity_provider_map
from app.utils.ldap_validation import (
    LDAPImportSearchFilter,
    LDAPOptionalString,
    LDAP_PROVIDER_DEFAULT_USER_FILTER,
    LDAPRequiredString,
    LDAPUrl,
    LDAPUserFilter,
)
from app.utils.oidc_validation import normalize_trusted_email_domains


DeploymentProfile = Literal["full", "admin", "user"]


def _parse_string_list(value, *, json_error: str):
    if not isinstance(value, str):
        return value
    text = value.strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(json_error) from exc
    return [item.strip() for item in text.split(",") if item.strip()]


class OIDCProviderSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str
    discovery_url: str
    client_id: str
    client_secret: Optional[str] = None
    redirect_uri: str
    scopes: list[str] = Field(default_factory=lambda: ["openid", "email", "profile"])
    prompt: Optional[str] = None
    enabled: bool = True
    icon_url: Optional[str] = None
    use_pkce: bool = True
    use_nonce: bool = True
    linking_policy: OIDCLinkingPolicy = "manual"
    trusted_email_domains: list[str] = Field(default_factory=list)
    allowed_algorithms: list[str] = Field(default_factory=lambda: ["RS256"])
    allowed_hosts: list[str] = Field(default_factory=list)

    @field_validator("scopes", mode="before")
    @classmethod
    def parse_scopes(cls, value):
        return _parse_string_list(value, json_error="Unable to parse scopes JSON")

    @field_validator("allowed_algorithms", "allowed_hosts", "trusted_email_domains", mode="before")
    @classmethod
    def parse_security_lists(cls, value):
        return _parse_string_list(value, json_error="Unable to parse OIDC security list JSON")

    @field_validator("trusted_email_domains")
    @classmethod
    def normalize_trusted_domains(cls, value: list[str]) -> list[str]:
        return normalize_trusted_email_domains(value)

    @field_validator("allowed_algorithms")
    @classmethod
    def validate_allowed_algorithms(cls, value: list[str]) -> list[str]:
        allowed = {"RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "PS256", "PS384", "PS512"}
        normalized = [str(item).strip().upper() for item in value]
        if not normalized or any(item not in allowed for item in normalized):
            raise ValueError("OIDC allowed_algorithms must contain supported asymmetric signature algorithms")
        return normalized


class LDAPProviderSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: LDAPRequiredString
    url: LDAPUrl
    bind_dn: LDAPOptionalString = None
    bind_password: LDAPOptionalString = None
    user_base_dn: LDAPRequiredString
    user_filter: LDAPUserFilter = LDAP_PROVIDER_DEFAULT_USER_FILTER
    import_search_filter: LDAPImportSearchFilter = None
    email_attribute: LDAPRequiredString = "mail"
    name_attribute: LDAPOptionalString = "displayName"
    subject_attribute: LDAPOptionalString = None
    start_tls: bool = False
    tls_verify: bool = True
    tls_ca_file: LDAPOptionalString = None
    allow_legacy_tls: bool = False
    timeout_seconds: float = Field(5.0, gt=0, le=60)
    enabled: bool = True
    allow_insecure: bool = False
    linking_policy: LDAPLinkingPolicy = "manual"

    @model_validator(mode="after")
    def validate_transport(self):
        if bool(self.bind_dn) != bool(self.bind_password):
            raise ValueError("LDAP provider bind_dn and bind_password must be configured together")
        parsed = urlparse(self.url)
        if parsed.scheme == "ldaps" and self.start_tls:
            raise ValueError("LDAP provider start_tls cannot be used with ldaps:// URLs")
        if parsed.scheme == "ldap" and not self.start_tls and not self.allow_insecure:
            raise ValueError("LDAP provider requires LDAPS or START_TLS unless allow_insecure=true")
        return self


AppEnvironment = Literal["development", "test", "production"]

ENV_FILE_PATH = Path(__file__).resolve().parents[2] / ".env"
DEFAULT_SQLITE_DB_PATH = ENV_FILE_PATH.parent / "app.db"
MIN_SECRET_LENGTH = 32
# The application API prefix is a fixed deployment contract: the bundled nginx
# template, the Helm Ingress and CronJobs, the browser transfer worker and the
# session cookie paths are all pinned to it, so it is not a runtime knob.
API_PREFIX = "/api"
REFRESH_TOKEN_COOKIE_PATH = f"{API_PREFIX}/auth"
DEFAULT_INSECURE_SECRET_VALUES = {
    "",
    "change-me",
    "changeme",
    "default",
    "password",
    "secret",
}
def _default_sqlite_database_url() -> str:
    return f"sqlite:///{DEFAULT_SQLITE_DB_PATH.resolve().as_posix()}"


def _normalize_sqlite_database_url(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return text
    for prefix in ("sqlite:///", "sqlite+pysqlite:///"):
        if not text.startswith(prefix):
            continue
        remainder = text[len(prefix) :]
        if not remainder or remainder.startswith(":memory:") or remainder.startswith("/") or remainder.startswith("file:"):
            return text
        path_part, separator, suffix = remainder.partition("?")
        resolved = (ENV_FILE_PATH.parent / Path(path_part)).resolve()
        normalized = f"{prefix}{resolved.as_posix()}"
        return f"{normalized}?{suffix}" if separator else normalized
    return text

class Settings(BaseSettings):
    model_config = ConfigDict(
        env_file=ENV_FILE_PATH,
        env_nested_delimiter="__",
        extra="ignore",
    )

    app_name: str = Field("BucketReef", description="Application name")
    app_env: AppEnvironment = Field("development", description="Runtime security profile")
    onboarding_source: Literal["standard", "quickstart"] = Field(
        "standard", description="Informational onboarding hint; never changes security or feature defaults"
    )
    credential_keys: list[str] = Field(
        default_factory=lambda: ["change-me"],
        description="Credential key ring (JSON list)",
    )
    ui_jwt_keys: list[str] = Field(
        default_factory=lambda: ["change-me"],
        description="UI JWT key ring (JSON list)",
    )
    api_jwt_keys: list[str] = Field(
        default_factory=lambda: ["change-me"],
        description="API JWT key ring (JSON list)",
    )
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    jwt_issuer: str = "bucketreef"
    ui_jwt_audience: str = "bucketreef-ui"
    api_jwt_audience: str = "bucketreef-api"
    pre_auth_jwt_audience: str = "bucketreef-pre-auth"
    access_token_expire_minutes: int = Field(5, ge=1, le=15)
    refresh_token_expire_minutes: int = Field(60 * 24 * 7, description="Absolute refresh lifetime (minutes)")
    ui_session_idle_minutes: int = Field(60 * 12, ge=5)
    ui_session_absolute_minutes: int = Field(60 * 24 * 7, ge=5)
    s3_session_idle_minutes: int = Field(30, ge=5)
    s3_session_absolute_minutes: int = Field(60 * 8, ge=5)
    pre_auth_expire_minutes: int = Field(5, ge=1, le=10)
    mfa_recent_minutes: int = Field(15, ge=1, le=60)
    log_level: str = Field("INFO", description="Root log level")
    login_rate_limit_window_seconds: int = Field(
        300,
        ge=1,
        description="Sliding window for login failure rate limiting (seconds)",
    )
    login_rate_limit_max_attempts: int = Field(
        10,
        ge=1,
        description="Maximum failed login attempts allowed in rate-limit window",
    )
    api_token_default_expire_days: int = Field(
        30,
        description="Default API token expiry (days)",
    )
    api_token_max_expire_days: int = Field(
        90,
        description="Maximum API token expiry (days)",
    )
    refresh_token_cookie_name: str = Field("refresh_token", description="Cookie name for refresh token")
    access_token_cookie_name: str = Field("ui_access", description="Cookie name for UI access token")
    csrf_cookie_name: str = Field("csrf_token", description="Readable CSRF cookie name")
    pre_auth_cookie_name: str = Field("pre_auth", description="Cookie name for pre-authentication")
    refresh_token_cookie_domain: Optional[str] = Field(None, description="Cookie domain for refresh token")
    refresh_token_cookie_secure: bool = Field(False, description="Secure flag for refresh cookie")
    refresh_token_cookie_samesite: str = Field("lax", description="SameSite policy for refresh cookie")
    public_origin: str = Field("http://localhost:5173", description="Canonical browser origin")
    public_origins: list[str] = Field(
        default_factory=list,
        description="Additional trusted browser origins sharing the deployment boundary",
    )
    ui_invitation_origin: Optional[str] = Field(
        None, description="Trusted public origin for standard UI account invitation links"
    )
    allowed_hosts: list[str] = Field(default_factory=lambda: ["localhost", "127.0.0.1", "testserver"])
    trusted_proxy_cidrs: list[str] = Field(default_factory=list)
    user_supplied_s3_endpoint_allowed_hosts: list[str] = Field(
        default_factory=list,
        description=(
            "Production allow-list for user-supplied S3 endpoint hosts; subdomains require an explicit wildcard "
            "(USER_SUPPLIED_S3_ENDPOINT_ALLOWED_HOSTS)"
        ),
    )
    require_registered_s3_login_endpoints: bool = False
    openstack_allowed_hosts: list[str] = Field(default_factory=list)
    openstack_allow_private_targets: bool = False
    openstack_ca_file: Optional[str] = None
    webauthn_rp_id: str = "localhost"
    webauthn_rp_name: str = "BucketReef"
    webauthn_origin: str = "http://localhost:5173"
    webauthn_origins: list[str] = Field(
        default_factory=list,
        description="Additional WebAuthn origins accepted for the shared RP ID",
    )
    content_security_policy: str = (
        "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; "
        "img-src 'self' data: blob: https:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
        "worker-src 'self'; connect-src 'self'"
    )

    database_url: str = Field(
        _default_sqlite_database_url(),
        description="Database connection string (default sqlite)",
    )
    app_settings_path: Optional[str] = Field(
        None,
        description="Optional path to an app_settings.json bootstrap import",
    )

    seed_s3_endpoint: str = Field(
        "http://localhost:9000",
        description="Seed RGW/S3 endpoint",
    )
    seed_s3_endpoint_features: Optional[str] = Field(
        None,
        description="Seed default endpoint features (YAML or JSON)",
    )
    seed_s3_access_key: str = Field(
        "minio",
        description="Seed access key for RGW/S3",
    )
    seed_s3_secret_key: str = Field(
        "minio123",
        description="Seed secret key for RGW/S3",
    )
    seed_s3_region: str = Field(
        "us-east-1",
        description="Seed default S3 region",
    )
    storage_interactive_connect_timeout_seconds: float = Field(
        2.0,
        gt=0,
        description="Connection timeout for interactive S3-compatible API calls",
    )
    storage_interactive_read_timeout_seconds: float = Field(
        5.0,
        gt=0,
        description="Socket read timeout for interactive S3-compatible API calls",
    )
    storage_interactive_max_attempts: int = Field(
        2,
        ge=1,
        le=5,
        description="Maximum attempts for interactive S3-compatible API calls",
    )
    storage_long_running_read_timeout_seconds: float = Field(
        60.0,
        gt=0,
        description="Socket read timeout for long-running S3-compatible API calls",
    )

    seed_rgw_admin_access_key: Optional[str] = Field(
        None,
        description="Seed admin ops access key (defaults to seed_s3_access_key)",
    )
    seed_rgw_admin_secret_key: Optional[str] = Field(
        None,
        description="Seed admin ops secret key (defaults to seed_s3_secret_key)",
    )
    rgw_admin_timeout_seconds: float = Field(
        10.0,
        gt=0,
        description="HTTP timeout for RGW Admin Ops requests in seconds (RGW_ADMIN_TIMEOUT_SECONDS)",
    )
    rgw_admin_probe_timeout_seconds: float = Field(
        3.0,
        gt=0,
        description="HTTP timeout for explicit RGW Admin availability probes",
    )
    ceph_multisite_timeout_seconds: float = Field(8.0, gt=0, le=30)
    ceph_multisite_deadline_seconds: float = Field(20.0, gt=0, le=60)
    ceph_multisite_call_budget: int = Field(32, ge=1, le=64)
    rgw_admin_bucket_list_stats_timeout_seconds: float = Field(
        120.0,
        gt=0,
        description=(
            "HTTP timeout for RGW Admin Ops bucket listing with stats in seconds "
            "(RGW_ADMIN_BUCKET_LIST_STATS_TIMEOUT_SECONDS)"
        ),
    )
    seed_service_identity_mode: str = Field(default="managed", description="Endpoint service identities: managed or external")
    seed_runtime_access_key: Optional[str] = None
    seed_runtime_secret_key: Optional[str] = None
    seed_supervision_access_key: Optional[str] = Field(
        None,
        description="Seed access key dedicated to supervision usage stats",
    )
    seed_supervision_secret_key: Optional[str] = Field(
        None,
        description="Seed secret key dedicated to supervision usage stats",
    )

    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])
    oidc_providers: dict[str, OIDCProviderSettings] = Field(default_factory=dict)
    oidc_state_ttl_seconds: int = Field(600, description="Validity of OIDC login state (seconds)")
    external_identity_link_attempt_ttl_seconds: int = Field(
        600,
        ge=60,
        le=1800,
        description="Validity of an external-identity account-linking transaction (seconds)",
    )
    external_identity_browser_cookie_name: str = Field(
        "external_identity_browser_binding",
        description="HttpOnly cookie binding external-identity authentication and account-linking transactions to a browser",
    )
    ldap_providers: dict[str, LDAPProviderSettings] = Field(default_factory=dict)
    scheduled_jobs_enabled: bool = Field(
        True,
        description="Mount internal scheduled-job endpoints on this backend instance",
    )
    deployment_profile: DeploymentProfile = Field(
        "full",
        description="Deployment profile for this backend runtime (DEPLOYMENT_PROFILE)",
    )
    runtime_surfaces: list[RuntimeSurface] | None = Field(
        None,
        description="Local surfaces exposed by this runtime (RUNTIME_SURFACES, JSON array)",
    )
    internal_cron_token: Optional[str] = Field(
        None,
        description="Shared secret for internal cron endpoints (INTERNAL_CRON_TOKEN)",
    )
    backend_replicas: int = Field(
        1,
        ge=1,
        description="Expected number of backend replicas for startup safety warnings (BACKEND_REPLICAS)",
    )
    operation_lease_ttl_seconds: int = Field(
        1800,
        ge=15,
        description="Default backend operation lease TTL in seconds (OPERATION_LEASE_TTL_SECONDS)",
    )
    cost_operation_lease_ttl_seconds: int = Field(
        7200,
        ge=60,
        description="Cost collection operation lease TTL in seconds (COST_OPERATION_LEASE_TTL_SECONDS)",
    )
    storage_allocation_operation_lease_seconds: int = Field(
        300,
        ge=30,
        description=(
            "Processing lease renewed at the checkpoints of a claimed storage allocation operation (STORAGE_ALLOCATION_OPERATION_LEASE_SECONDS)"
        ),
    )
    cost_daily_retention_days: int = Field(
        365,
        ge=0,
        description="Retention in days for cost daily tables; 0 disables purge (COST_DAILY_RETENTION_DAYS)",
    )
    quota_history_hourly_retention_days: int = Field(
        30,
        ge=0,
        description="Retention in days for quota_usage_hourly; 0 disables purge (QUOTA_HISTORY_HOURLY_RETENTION_DAYS)",
    )
    quota_history_daily_retention_days: int = Field(
        365,
        ge=0,
        description="Retention in days for quota_usage_daily; 0 disables purge (QUOTA_HISTORY_DAILY_RETENTION_DAYS)",
    )
    history_purge_batch_size: int = Field(
        1000,
        ge=1,
        description="Rows deleted per transactional batch by the history retention purge (HISTORY_PURGE_BATCH_SIZE)",
    )
    history_purge_max_rows_per_pass: int = Field(
        50000,
        ge=1,
        description="Maximum rows deleted per history series by one history retention purge pass (HISTORY_PURGE_MAX_ROWS_PER_PASS)",
    )
    user_notifications_retention_days: int = Field(
        90,
        ge=0,
        description="Retention in days for user notifications; 0 disables purge (USER_NOTIFICATIONS_RETENTION_DAYS)",
    )
    auth_session_retention_days: int = Field(
        30,
        ge=0,
        description="Retention in days for revoked or expired authentication sessions; 0 disables purge (AUTH_SESSION_RETENTION_DAYS)",
    )
    smtp_password: Optional[str] = Field(
        None,
        description="SMTP password used for quota notifications (SMTP_PASSWORD)",
    )

    healthcheck_timeout_seconds: int = Field(
        5,
        ge=1,
        description="HTTP timeout for endpoint healthchecks in seconds (HEALTHCHECK_TIMEOUT_SECONDS)",
    )
    healthcheck_interval_seconds: int = Field(
        300,
        ge=1,
        description="Expected healthcheck interval in seconds (HEALTHCHECK_INTERVAL_SECONDS)",
    )
    healthcheck_retention_days: int = Field(
        30,
        ge=0,
        description="Retention for raw healthcheck rows in days; 0 disables purge (HEALTHCHECK_RETENTION_DAYS)",
    )
    healthcheck_degraded_latency_ms: int = Field(
        2000,
        ge=0,
        description="Latency threshold (ms) for degraded status, 0 disables (HEALTHCHECK_DEGRADED_LATENCY_MS)",
    )
    healthcheck_verify_ssl: bool = Field(
        True,
        description="Verify TLS certificates for healthchecks (HEALTHCHECK_VERIFY_SSL)",
    )
    healthcheck_latency_baseline_window_days: int = Field(
        7,
        ge=1,
        description="Window (days) used to compute latency baseline per endpoint/mode (HEALTHCHECK_LATENCY_BASELINE_WINDOW_DAYS)",
    )
    healthcheck_baseline_sample_size: int = Field(
        80,
        ge=5,
        description="Maximum number of recent UP checks used for latency baseline (HEALTHCHECK_BASELINE_SAMPLE_SIZE)",
    )
    healthcheck_relative_degraded_ratio: float = Field(
        1.8,
        ge=0,
        description="Relative ratio over baseline latency that marks a check degraded (HEALTHCHECK_RELATIVE_DEGRADED_RATIO)",
    )
    healthcheck_relative_degraded_min_delta_ms: int = Field(
        200,
        ge=0,
        description="Minimum absolute latency delta over baseline to mark degraded (HEALTHCHECK_RELATIVE_DEGRADED_MIN_DELTA_MS)",
    )
    healthcheck_incident_recent_minutes: int = Field(
        720,
        ge=1,
        description="Minutes window to highlight recently ended incidents (HEALTHCHECK_INCIDENT_RECENT_MINUTES)",
    )
    bucket_migration_worker_enabled: bool = Field(
        True,
        description="Enable background bucket migration worker (BUCKET_MIGRATION_WORKER_ENABLED)",
    )
    bucket_migration_poll_interval_seconds: float = Field(
        2.0,
        ge=0.2,
        description="Polling interval for bucket migration worker (BUCKET_MIGRATION_POLL_INTERVAL_SECONDS)",
    )
    bucket_migration_parallelism_max: int = Field(
        16,
        ge=1,
        le=128,
        description="Global maximum parallel copy/delete workers for bucket migration (BUCKET_MIGRATION_PARALLELISM_MAX)",
    )
    bucket_migration_max_active_per_endpoint: int = Field(
        2,
        ge=1,
        le=64,
        description=(
            "Maximum number of concurrently claimed bucket migrations that can use the same source or target endpoint "
            "(BUCKET_MIGRATION_MAX_ACTIVE_PER_ENDPOINT)"
        ),
    )
    bucket_migration_worker_lease_seconds: int = Field(
        120,
        ge=15,
        description="Duration of worker lease on a migration before takeover is allowed (BUCKET_MIGRATION_WORKER_LEASE_SECONDS)",
    )
    webhook_worker_enabled: bool = Field(
        True,
        description="Enable durable webhook delivery worker (WEBHOOK_WORKER_ENABLED)",
    )
    webhook_poll_interval_seconds: float = Field(
        1.0,
        ge=0.2,
        description="Polling interval for durable webhook deliveries (WEBHOOK_POLL_INTERVAL_SECONDS)",
    )
    webhook_worker_lease_seconds: int = Field(
        120,
        ge=15,
        description="Global webhook dispatcher lease duration (WEBHOOK_WORKER_LEASE_SECONDS)",
    )
    webhook_timeout_seconds: float = Field(
        5.0,
        ge=0.1,
        description="HTTP timeout for webhook deliveries (WEBHOOK_TIMEOUT_SECONDS)",
    )
    webhook_allow_private_targets: bool = Field(
        False,
        description="Allow webhook targets on private/local networks (WEBHOOK_ALLOW_PRIVATE_TARGETS)",
    )
    webhook_allowed_hosts: list[str] = Field(
        default_factory=list,
        description="Production allow-list for webhook target hosts (WEBHOOK_ALLOWED_HOSTS)",
    )
    webhook_workers: int = Field(
        4,
        ge=1,
        le=16,
        description="Maximum parallel webhook deliveries (WEBHOOK_WORKERS)",
    )
    webhook_max_attempts: int = Field(
        8,
        ge=1,
        le=32,
        description="Maximum webhook delivery attempts (WEBHOOK_MAX_ATTEMPTS)",
    )
    webhook_retry_initial_seconds: int = Field(
        30,
        ge=1,
        description="Initial webhook retry delay (WEBHOOK_RETRY_INITIAL_SECONDS)",
    )
    webhook_retry_max_seconds: int = Field(
        3600,
        ge=1,
        description="Maximum webhook retry delay (WEBHOOK_RETRY_MAX_SECONDS)",
    )
    webhook_retention_days: int = Field(
        30,
        ge=0,
        description="Retention for terminal webhook deliveries; 0 disables purge (WEBHOOK_RETENTION_DAYS)",
    )

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value):
        return _normalize_sqlite_database_url(value)

    @field_validator(
        "webhook_allowed_hosts",
        "user_supplied_s3_endpoint_allowed_hosts",
        "openstack_allowed_hosts",
        mode="before",
    )
    @classmethod
    def parse_outbound_host_list(cls, value):
        if value is None:
            return []
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return []
            if text.startswith("["):
                try:
                    parsed = json.loads(text)
                except json.JSONDecodeError as exc:
                    raise ValueError("Unable to parse outbound allowed hosts JSON") from exc
                if not isinstance(parsed, list):
                    raise ValueError("Outbound allowed hosts must be a list")
                return [str(item).strip().lower() for item in parsed if str(item).strip()]
            return [item.strip().lower() for item in text.split(",") if item.strip()]
        if isinstance(value, list):
            return [str(item).strip().lower() for item in value if str(item).strip()]
        return value

    @field_validator("oidc_providers", "ldap_providers")
    @classmethod
    def normalize_identity_provider_ids(cls, value, info: ValidationInfo):
        provider_type = "OIDC" if info.field_name == "oidc_providers" else "LDAP"
        return normalize_identity_provider_map(value, provider_type=provider_type)

    @field_validator("log_level", mode="before")
    @classmethod
    def normalize_log_level(cls, value):
        text = str(value or "INFO").strip().upper()
        allowed = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}
        if text not in allowed:
            raise ValueError(f"log_level must be one of: {', '.join(sorted(allowed))}")
        return text

    @model_validator(mode="after")
    def validate_settings(self):
        validate_runtime_surfaces(self.deployment_profile, self.runtime_surfaces)
        if not self.ui_jwt_keys:
            raise ValueError("ui_jwt_keys must contain at least one key")
        if not self.api_jwt_keys:
            raise ValueError("api_jwt_keys must contain at least one key")
        if not self.credential_keys:
            raise ValueError("credential_keys must contain at least one key")
        if self.api_token_default_expire_days < 1:
            raise ValueError("api_token_default_expire_days must be >= 1")
        if self.api_token_max_expire_days < 1:
            raise ValueError("api_token_max_expire_days must be >= 1")
        if self.api_token_default_expire_days > self.api_token_max_expire_days:
            raise ValueError("api_token_default_expire_days must be <= api_token_max_expire_days")
        if self.ui_session_idle_minutes > self.ui_session_absolute_minutes:
            raise ValueError("ui_session_idle_minutes must be <= ui_session_absolute_minutes")
        if self.s3_session_idle_minutes > self.s3_session_absolute_minutes:
            raise ValueError("s3_session_idle_minutes must be <= s3_session_absolute_minutes")
        for value in self.trusted_proxy_cidrs:
            try:
                ipaddress.ip_network(value, strict=False)
            except ValueError as exc:
                raise ValueError(f"Invalid trusted proxy CIDR: {value}") from exc
        return self

    def effective_public_origins(self) -> list[str]:
        return _deduplicate_origins([self.public_origin, *self.public_origins])

    def effective_webauthn_origins(self) -> list[str]:
        return _deduplicate_origins([self.webauthn_origin, *self.webauthn_origins])

def is_weak_secret_value(value: Optional[str]) -> bool:
    if value is None:
        return True
    normalized = str(value).strip()
    if normalized.lower() in DEFAULT_INSECURE_SECRET_VALUES:
        return True
    return len(normalized) < MIN_SECRET_LENGTH


def _deduplicate_origins(origins: list[str]) -> list[str]:
    normalized: list[str] = []
    for raw_origin in origins:
        origin = str(raw_origin or "").strip().rstrip("/")
        if origin and origin not in normalized:
            normalized.append(origin)
    return normalized


def is_local_origin(origin: str) -> bool:
    text = str(origin or "").strip()
    if not text:
        return True
    if text == "*":
        return False
    parsed = urlparse(text)
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    return host in {"localhost", "127.0.0.1", "::1"}


_RETIRED_DEPLOYMENT_SETTINGS = frozenset({
    "ENV_STORAGE_ENDPOINTS",
    "FEATURE_ADMIN_ENABLED",
    "FEATURE_MANAGER_ENABLED",
    "FEATURE_OPENSTACK_ENABLED",
    "FEATURE_BROWSER_ENABLED",
    "FEATURE_PORTAL_ENABLED",
    "FEATURE_CEPH_ADMIN_ENABLED",
    "FEATURE_STORAGE_OPS_ENABLED",
    "FEATURE_COST_ENABLED",
    "FEATURE_ENDPOINT_STATUS_ENABLED",
})


def _deployment_setting_values() -> dict[str, str]:
    sources = dotenv_values(ENV_FILE_PATH, interpolate=False) if ENV_FILE_PATH.is_file() else {}
    values = {key.upper(): value for key, value in sources.items()}
    values.update({key.upper(): value for key, value in os.environ.items()})
    return values


def _check_retired_deployment_settings() -> None:
    values = _deployment_setting_values()
    compose_settings = (values.get("BUCKETREEF_RETIRED_DEPLOYMENT_SETTINGS") or "").split()
    retired = sorted(
        name for name in _RETIRED_DEPLOYMENT_SETTINGS
        if (values.get(name) or "").strip() or name in compose_settings
    )
    if retired:
        raise ValueError(
            f"Retired deployment settings: {', '.join(retired)}. "
            "Migrate to RUNTIME_SURFACES and a DEPLOYMENT_CONFIG manifest before startup."
        )


def _check_api_prefix_contract() -> None:
    values = _deployment_setting_values()
    prefix = (values.get("API_PREFIX") or "").strip()
    if prefix and prefix.rstrip("/") != API_PREFIX:
        raise ValueError(
            "API_PREFIX only supports '/api': the bundled nginx template, the Helm Ingress and CronJobs, "
            "the browser transfer worker and the session cookie paths are pinned to it. "
            "Remove API_PREFIX or set it to '/api' before startup."
        )
    cookie_path = (values.get("REFRESH_TOKEN_COOKIE_PATH") or "").strip()
    if cookie_path and cookie_path.rstrip("/") != REFRESH_TOKEN_COOKIE_PATH:
        raise ValueError(
            "REFRESH_TOKEN_COOKIE_PATH only supports '/api/auth': the refresh cookie must stay scoped to "
            "the API auth routes. Remove REFRESH_TOKEN_COOKIE_PATH or set it to '/api/auth' before startup."
        )


@lru_cache
def get_settings() -> Settings:
    _check_retired_deployment_settings()
    _check_api_prefix_contract()
    return Settings()

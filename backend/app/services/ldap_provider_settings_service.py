# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session

from app.core.config import LDAPProviderSettings, Settings, get_settings
from app.core.domain_enums import IdentityProviderSource
from app.db import LdapProvider
from app.models.identity_provider import IdentityProviderFieldLock
from app.models.ldap import (
    LDAP_PROVIDER_CONFIG_FIELDS,
    LDAPProviderAdminItem,
    LDAPProviderAdminPayload,
)
from app.services.identity_provider_repository import IdentityProviderRepository
from app.services.identity_provider_settings_service import IdentityProviderSettingsService
from app.utils.identity_provider_ids import (
    identity_provider_environment_source,
    normalize_identity_provider_id,
)
from app.utils.ldap_validation import ldap_transport_is_secure


LDAP_PROVIDER_FIELDS = (
    "provider_id",
    *LDAP_PROVIDER_CONFIG_FIELDS,
    "bind_password",
)


def normalize_ldap_provider_id(provider_id: str) -> str:
    try:
        return normalize_identity_provider_id(provider_id)
    except ValueError as exc:
        raise ValueError("Invalid LDAP provider id") from exc


def _validate_production_payload(payload: LDAPProviderAdminPayload, settings: Optional[Settings] = None) -> None:
    settings = settings or get_settings()
    if settings.app_env != "production" or not payload.enabled:
        return
    if not ldap_transport_is_secure(
        payload.url,
        start_tls=payload.start_tls,
        allow_insecure=payload.allow_insecure,
        tls_verify=payload.tls_verify,
    ) or payload.allow_legacy_tls:
        raise ValueError("LDAP provider violates the production TLS policy")


def list_effective_ldap_providers(
    db: Session,
    settings: Optional[Settings] = None,
) -> list[LDAPProviderAdminItem]:
    return _provider_service(db, settings).list_effective()


def resolve_ldap_provider_map(
    db: Session,
    settings: Optional[Settings] = None,
) -> dict[str, LDAPProviderSettings]:
    return _provider_service(db, settings).resolve_map()


def create_ldap_provider(db: Session, payload: LDAPProviderAdminPayload) -> LDAPProviderAdminItem:
    _validate_production_payload(payload)
    return _provider_service(db).create(
        payload.provider_id,
        apply=lambda current: _apply_payload(current, payload),
    )


def update_ldap_provider(
    db: Session,
    provider_id: str,
    payload: LDAPProviderAdminPayload,
) -> LDAPProviderAdminItem:
    _validate_production_payload(payload)
    return _provider_service(db).update(
        provider_id,
        payload.provider_id,
        apply=lambda current: _apply_payload(current, payload),
    )


def delete_ldap_provider(db: Session, provider_id: str) -> None:
    _provider_service(db).delete(provider_id)


def _provider_service(
    db: Session,
    settings: Optional[Settings] = None,
) -> IdentityProviderSettingsService[LdapProvider, LDAPProviderSettings, LDAPProviderAdminItem]:
    environment_providers = dict((settings or get_settings()).ldap_providers)
    return IdentityProviderSettingsService(
        IdentityProviderRepository(db, LdapProvider, environment_providers, "LDAP"),
        environment_providers,
        normalize_provider_id=normalize_ldap_provider_id,
        environment_item=_environment_provider_item,
        persisted_item=_ui_provider_item,
        persisted_to_settings=_ui_provider_to_settings,
    )


def _apply_payload(provider: LdapProvider, payload: LDAPProviderAdminPayload) -> None:
    if payload.bind_dn is None or payload.clear_bind_password:
        candidate_secret = None
    elif payload.bind_password is not None:
        candidate_secret = payload.bind_password
    else:
        candidate_secret = provider.bind_password
    config = payload.model_dump(include=set(LDAP_PROVIDER_CONFIG_FIELDS))
    LDAPProviderSettings(**config, bind_password=candidate_secret)

    for field, value in config.items():
        setattr(provider, field, value)
    provider.bind_password = candidate_secret


def _ui_provider_to_settings(provider: LdapProvider) -> LDAPProviderSettings:
    return LDAPProviderSettings(
        **{field: getattr(provider, field) for field in LDAP_PROVIDER_CONFIG_FIELDS},
        bind_password=provider.bind_password,
    )


def _ui_provider_item(provider: LdapProvider) -> LDAPProviderAdminItem:
    return _provider_item(
        provider.provider_id,
        _ui_provider_to_settings(provider),
        source="ui",
    )


def _provider_item(
    provider_id: str,
    provider: LDAPProviderSettings,
    *,
    source: IdentityProviderSource,
    field_locks: Optional[dict[str, IdentityProviderFieldLock]] = None,
) -> LDAPProviderAdminItem:
    return LDAPProviderAdminItem(
        provider_id=provider_id,
        **provider.model_dump(include=set(LDAP_PROVIDER_CONFIG_FIELDS)),
        source=source,
        editable=source == "ui",
        field_locks=field_locks or {},
        has_bind_password=bool(provider.bind_password),
    )


def _environment_provider_item(provider_id: str, provider: LDAPProviderSettings) -> LDAPProviderAdminItem:
    return _provider_item(
        provider_id,
        provider,
        source="environment",
        field_locks={
            field: IdentityProviderFieldLock(
                forced=True,
                source=identity_provider_environment_source("LDAP_PROVIDERS", provider_id, field),
            )
            for field in LDAP_PROVIDER_FIELDS
        },
    )

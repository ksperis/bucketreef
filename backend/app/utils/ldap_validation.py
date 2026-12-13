# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from typing import Annotated
from urllib.parse import urlparse

from pydantic import AfterValidator, BeforeValidator


LDAP_PROVIDER_DEFAULT_USER_FILTER = (
    "(|(mail={username})(uid={username})(sAMAccountName={username})"
    "(userPrincipalName={username}))"
)


def normalize_required_ldap_string(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("LDAP provider fields must be strings")
    normalized = value.strip()
    if not normalized:
        raise ValueError("LDAP provider fields cannot be empty")
    return normalized


def normalize_optional_ldap_string(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("LDAP provider fields must be strings")
    normalized = value.strip()
    return normalized or None


def validate_ldap_url(value: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme not in {"ldap", "ldaps"} or not parsed.hostname:
        raise ValueError("LDAP provider url must be an ldap:// or ldaps:// URL")
    return value


def ldap_transport_is_secure(
    url: str,
    *,
    start_tls: bool,
    allow_insecure: bool,
    tls_verify: bool,
) -> bool:
    scheme = urlparse(url).scheme
    encrypted = scheme == "ldaps" or (scheme == "ldap" and start_tls)
    return encrypted and not allow_insecure and tls_verify


def validate_ldap_user_filter(value: str) -> str:
    if "{username}" not in value:
        raise ValueError("LDAP provider user_filter must contain {username}")
    return value


def validate_ldap_import_search_filter(value: str | None) -> str | None:
    if value is None:
        return None
    if "{query}" not in value:
        raise ValueError("LDAP provider import_search_filter must contain {query}")
    return value


LDAPRequiredString = Annotated[
    str,
    BeforeValidator(normalize_required_ldap_string),
]
LDAPOptionalString = Annotated[
    str | None,
    BeforeValidator(normalize_optional_ldap_string),
]
LDAPUrl = Annotated[
    str,
    BeforeValidator(normalize_required_ldap_string),
    AfterValidator(validate_ldap_url),
]
LDAPUserFilter = Annotated[
    str,
    BeforeValidator(normalize_required_ldap_string),
    AfterValidator(validate_ldap_user_filter),
]
LDAPImportSearchFilter = Annotated[
    str | None,
    BeforeValidator(normalize_optional_ldap_string),
    AfterValidator(validate_ldap_import_search_filter),
]

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import re
from urllib.parse import urlparse


def oidc_discovery_uses_https(discovery_url: str) -> bool:
    discovery = urlparse(discovery_url)
    return discovery.scheme == "https" and bool(discovery.hostname)


def oidc_redirect_uses_https(redirect_uri: str) -> bool:
    return urlparse(redirect_uri).scheme == "https"


def oidc_redirect_uses_trusted_origin(redirect_uri: str, trusted_origins: set[str]) -> bool:
    redirect = urlparse(redirect_uri)
    redirect_origin = f"{redirect.scheme}://{redirect.netloc}".rstrip("/")
    return redirect_origin in trusted_origins


def oidc_requires_pkce_and_nonce(*, use_pkce: bool, use_nonce: bool) -> bool:
    return use_pkce and use_nonce


def normalize_trusted_email_domains(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        items = value.replace("\n", ",").split(",")
    elif isinstance(value, list):
        items = value
    else:
        raise ValueError("trusted_email_domains must be a list or comma-separated string")

    normalized: list[str] = []
    for item in items:
        domain = str(item or "").strip().lower().lstrip("@")
        if not domain:
            continue
        if len(domain) > 253 or "." not in domain or not re.fullmatch(r"[a-z0-9.-]+", domain):
            raise ValueError("trusted_email_domains must contain exact DNS domains")
        if domain not in normalized:
            normalized.append(domain)
    return normalized

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.db import StorageEndpoint
from app.services.rgw_admin import RGWAdminClient, get_rgw_admin_client
from app.utils.storage_endpoint_features import resolve_admin_endpoint, resolve_rgw_admin_api_endpoint


@dataclass(frozen=True, repr=False)
class AdminRgwEndpointConfiguration:
    endpoint_id: int
    identity_namespace: str
    provider: str
    admin_url: str | None
    region: str | None
    verify_tls: bool
    access_key: str | None
    secret_key: str | None

    @classmethod
    def capture(cls, endpoint: StorageEndpoint) -> AdminRgwEndpointConfiguration:
        return cls(
            endpoint.id, endpoint.identity_namespace, endpoint.provider,
            resolve_admin_endpoint(endpoint), endpoint.region, endpoint.verify_tls,
            endpoint.admin_access_key, endpoint.admin_secret_key,
        )


def require_unchanged_admin_rgw_endpoints(
    db: Session, configurations: Iterable[AdminRgwEndpointConfiguration],
) -> None:
    """Lock and revalidate the Admin Ops configuration used outside the transaction."""
    for expected in sorted(configurations, key=lambda config: config.endpoint_id):
        current = db.get(
            StorageEndpoint, expected.endpoint_id, with_for_update=True, populate_existing=True,
        )
        if current is None or AdminRgwEndpointConfiguration.capture(current) != expected:
            raise ValueError("Storage endpoint configuration changed during update; retry the operation")


def get_endpoint_runtime_rgw_client(endpoint: StorageEndpoint) -> RGWAdminClient:
    identity = endpoint.service_identity("runtime")
    if identity is None or identity.status != "ready" or not identity.access_key or not identity.secret_key:
        raise ValueError("runtime service identity is not ready for this endpoint")
    return get_rgw_admin_client(
        access_key=identity.access_key, secret_key=identity.secret_key,
        endpoint=resolve_rgw_admin_api_endpoint(endpoint), region=endpoint.region,
        verify_tls=endpoint.verify_tls,
    )


def get_endpoint_bootstrap_rgw_client(endpoint: StorageEndpoint) -> RGWAdminClient:
    return get_rgw_admin_client(access_key=endpoint.admin_access_key, secret_key=endpoint.admin_secret_key,
                                endpoint=resolve_rgw_admin_api_endpoint(endpoint), region=endpoint.region,
                                verify_tls=endpoint.verify_tls)


def get_endpoint_admin_rgw_client(
    endpoint: StorageEndpoint,
    *,
    access_key: str | None = None,
    secret_key: str | None = None,
) -> RGWAdminClient:
    return get_rgw_admin_client(
        access_key=endpoint.admin_access_key if access_key is None else access_key,
        secret_key=endpoint.admin_secret_key if secret_key is None else secret_key,
        endpoint=resolve_admin_endpoint(endpoint),
        region=endpoint.region,
        verify_tls=endpoint.verify_tls,
    )

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Admission rules for a standalone RGW backend in the allocation pilot."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.domain_enums import StorageProvider
from app.db import StorageEndpoint
from app.services.rgw_admin import RGWAdminClient
from app.utils.storage_endpoint_features import resolve_admin_endpoint


def require_canonical_allocation_endpoint(db: Session, endpoint: StorageEndpoint) -> None:
    if (
        endpoint.provider != StorageProvider.CEPH
        or not endpoint.zone_id
        or endpoint.realm_id
        or resolve_admin_endpoint(endpoint) != endpoint.endpoint_url
    ):
        raise ValueError("An allocation requires a canonical standalone Ceph endpoint with a configured zone ID.")
    if db.scalar(select(StorageEndpoint.id).where(
        StorageEndpoint.id != endpoint.id,
        StorageEndpoint.zone_id == endpoint.zone_id,
    ).limit(1)) is not None:
        raise ValueError("More than one registered endpoint identifies the allocation's Ceph zone.")


def verify_allocation_zone(
    endpoint: StorageEndpoint, admin: RGWAdminClient, *, account_quota: bool = False,
) -> None:
    # Squid ignores the Account quota subresource and Tentacle can truncate
    # byte limits to 32 bits. Do not send a quota write to either release.
    zone = admin.get_zone_configuration(required_release="umbrella" if account_quota else None)
    if not endpoint.zone_id or zone["id"] != endpoint.zone_id or zone["realm_id"] is not None:
        raise ValueError("RGW could not confirm the allocation's standalone Ceph zone.")

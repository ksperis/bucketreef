# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Admission rules for the Ceph backends admitted by the allocation pilot."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.domain_enums import StorageProvider
from app.db import StorageEndpoint
from app.utils.storage_endpoint_features import resolve_admin_endpoint


def allocation_scope(endpoint: StorageEndpoint) -> tuple[str, str]:
    """Resolve the (kind, key) scope admitted by an allocation endpoint.

    A standalone endpoint carries a single zone identity and scopes by zone;
    a fully qualified multisite endpoint (realm, zonegroup and zone together)
    scopes by realm. Partial multisite identities are rejected.
    """
    if endpoint.provider != StorageProvider.CEPH:
        raise ValueError("An allocation requires a Ceph storage backend endpoint.")
    if endpoint.realm_id:
        if not endpoint.zonegroup_id or not endpoint.zone_id:
            raise ValueError(
                "A multisite allocation endpoint requires its realm, zonegroup, and zone identities together."
            )
        return "realm", endpoint.realm_id
    if endpoint.zone_id:
        if endpoint.zonegroup_id:
            raise ValueError("A standalone allocation endpoint cannot declare a zonegroup.")
        return "zone", endpoint.zone_id
    raise ValueError("An allocation requires a Ceph endpoint with a configured zone identity.")


def require_canonical_allocation_endpoint(db: Session, endpoint: StorageEndpoint) -> tuple[str, str]:
    """Validate the allocation-eligible endpoint shape and return its scope.

    The declared realm, zonegroup and zone identities are authoritative: like
    the multisite switching feature, BucketReef trusts the topology the provider
    registered instead of reading RGW multisite configuration. Two registered
    endpoints may never claim the same zone, so a duplicated or ambiguous
    declaration is refused here.
    """
    scope = allocation_scope(endpoint)
    if resolve_admin_endpoint(endpoint) != endpoint.endpoint_url:
        raise ValueError("An allocation requires the canonical S3 endpoint for its Admin Ops configuration.")
    if db.scalar(select(StorageEndpoint.id).where(
        StorageEndpoint.id != endpoint.id,
        StorageEndpoint.zone_id == endpoint.zone_id,
    ).limit(1)) is not None:
        raise ValueError("More than one registered endpoint identifies the allocation's Ceph zone.")
    return scope

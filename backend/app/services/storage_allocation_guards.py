# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Keep unmanaged Admin Ops paths away from allocated native identities."""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
from typing import TYPE_CHECKING

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.domain_enums import ALLOCATION_PENDING_STATES
from app.db import S3Account, S3User, StorageAllocation, StorageAllocationOperation, StorageEndpoint
from app.services.operation_lease_service import OperationLeaseService
from app.services.rgw_account_root_service import RgwAccountRootService
from app.services.storage_allocation_ledger import ResourceKind
from app.utils.rgw_payloads import rgw_qualified_uid
from app.utils.storage_endpoint_features import resolve_admin_endpoint

if TYPE_CHECKING:
    from app.services.storage_endpoint_normalization import NormalizedEndpointState


class AllocatedResourceMutationError(ValueError):
    """This path cannot enforce an existing allocation."""


@contextmanager
def hold_rgw_identity_mutation(
    db: Session, kind: ResourceKind, identifier: str, tenant: str | None = None, *, legacy: bool = False,
):
    """Prevent attachment from racing an in-flight legacy identity mutation."""
    if legacy and db.scalar(select(StorageEndpoint.id).where(
        StorageEndpoint.provider == "ceph",
        StorageEndpoint.zone_id.is_not(None),
        StorageEndpoint.realm_id.is_(None),
    ).limit(1)) is None:
        # A standalone zone must already be registered before admission. Keep
        # the historical transaction boundaries on installations without one.
        yield
        return
    identity = identifier.strip() if kind == "account" else rgw_qualified_uid(identifier, tenant)
    key = sha256(identity.encode("utf-8")).hexdigest()
    # End the request's read snapshot before it rechecks the allocation guard.
    db.rollback()
    with Session(bind=db.get_bind()) as lease_db:
        with OperationLeaseService(lease_db).hold(f"rgw-mutation:{kind}:{key}", ttl_seconds=900) as lease:
            if lease is None:
                raise AllocatedResourceMutationError("Another mutation is already running for this RGW resource.")
            yield


def endpoint_has_allocations(db: Session, endpoint_id: int) -> bool:
    return db.scalar(select(StorageAllocation.id).where(
        StorageAllocation.storage_endpoint_id == endpoint_id,
    ).limit(1)) is not None


def require_unchanged_allocation_backend(
    db: Session, endpoint: StorageEndpoint, next_state: NormalizedEndpointState,
) -> None:
    if not endpoint_has_allocations(db, endpoint.id):
        return
    coordinates = ("provider", "endpoint_url", "region", "realm_id", "zonegroup_id", "zone_id")
    if (
        any(getattr(endpoint, field) != getattr(next_state, field) for field in coordinates)
        or resolve_admin_endpoint(endpoint) != resolve_admin_endpoint(next_state)
    ):
        raise AllocatedResourceMutationError("Cannot change a storage backend while allocations reference it.")


def require_unallocated_rgw_identity(
    db: Session, kind: ResourceKind, identifier: str, tenant: str | None = None,
) -> None:
    # Native IDs can arrive through endpoint aliases. Fail closed on a known
    # allocated identity even if the request uses a different registered URL.
    if kind == "account":
        identifier = identifier.strip()
        resources = select(S3Account.id).where(
            S3Account.rgw_account_id == identifier, S3Account.storage_allocation_id.is_not(None),
        ).exists()
    else:
        qualified = rgw_qualified_uid(identifier, tenant)
        scope, separator, uid = qualified.partition("$")
        identifier, tenant = (uid, scope) if separator else (scope, "")
        resources = or_(
            select(S3User.id).where(
                S3User.rgw_user_uid == identifier, S3User.rgw_tenant == tenant,
                S3User.storage_allocation_id.is_not(None),
            ).exists(),
            select(S3Account.id).where(
                S3Account.rgw_user_uid == identifier, S3Account.rgw_tenant == tenant,
                S3Account.storage_allocation_id.is_not(None),
            ).exists(),
        )
    pending = select(StorageAllocationOperation.id).where(
        StorageAllocationOperation.resource_kind == kind,
        StorageAllocationOperation.rgw_identifier == identifier,
        StorageAllocationOperation.state.in_(ALLOCATION_PENDING_STATES),
    )
    if kind == "s3_user":
        pending = pending.where(StorageAllocationOperation.rgw_tenant == tenant)
    if db.scalar(select(or_(resources, pending.exists()))):
        raise AllocatedResourceMutationError("Use the storage allocation workflow for this RGW resource.")
    if kind == "s3_user":
        pending_accounts = db.scalars(select(StorageAllocationOperation.rgw_identifier).where(
            StorageAllocationOperation.resource_kind == "account",
            StorageAllocationOperation.action == "provision",
            StorageAllocationOperation.rgw_tenant == tenant,
            StorageAllocationOperation.state.in_(ALLOCATION_PENDING_STATES),
        ))
        roots = RgwAccountRootService()
        if any(roots.root_uid(account_id) == identifier for account_id in pending_accounts):
            raise AllocatedResourceMutationError("Use the storage allocation workflow for this RGW resource.")

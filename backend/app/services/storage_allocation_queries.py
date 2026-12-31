# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Shared allocation inventory for authorized Admin and delegated views."""
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session, lazyload, load_only

from app.core.domain_errors import ResourceNotFoundError
from app.db import S3Account, S3User, StorageAllocation, StorageAllocationOperation, StorageEndpoint
from app.models.organization import OrganizationResource, StorageAllocationSummary
from app.services.storage_allocation_ledger import AllocationBudget, allocation_reservations


def allocation_resource_summary(resource: S3Account | S3User) -> OrganizationResource:
    is_account = isinstance(resource, S3Account)
    return OrganizationResource(
        kind="account" if is_account else "s3_user", id=resource.id, name=resource.name,
        description=resource.description, rgw_tenant=resource.rgw_tenant, quota_bytes=resource.allocated_quota_bytes,
        rgw_identifier=resource.rgw_account_id if is_account else resource.rgw_user_uid,
        email=resource.email,
    )


def list_allocation_summaries(
    db: Session, organization_id: int, *, allocation_id: int | None = None,
) -> list[StorageAllocationSummary]:
    scope = select(StorageAllocation).where(StorageAllocation.organization_id == organization_id)
    if allocation_id is not None:
        scope = scope.where(StorageAllocation.id == allocation_id)
    allocations = db.execute(
        scope.add_columns(StorageEndpoint.name).join(StorageAllocation.storage_endpoint).order_by(StorageAllocation.id),
    ).all()
    if not allocations:
        return []

    allocation_ids = scope.with_only_columns(StorageAllocation.id)
    assigned: defaultdict[int, int] = defaultdict(int)
    resources: defaultdict[int, list[OrganizationResource]] = defaultdict(list)
    for model, identifier in ((S3Account, S3Account.rgw_account_id), (S3User, S3User.rgw_user_uid)):
        rows = db.scalars(select(model).options(
            lazyload("*"),
            load_only(
                model.storage_allocation_id, model.name, model.description,
                model.rgw_tenant, model.allocated_quota_bytes, identifier, model.email,
            ),
        ).where(model.storage_allocation_id.in_(allocation_ids)).order_by(model.name, model.id))
        for resource in rows:
            owner_id = resource.storage_allocation_id
            # The endpoint link is a database constraint: every allocated
            # resource belongs to its allocation's endpoint inventory.
            assigned[owner_id] += resource.allocated_quota_bytes
            resources[owner_id].append(allocation_resource_summary(resource))

    reservations = allocation_reservations(db, StorageAllocationOperation.allocation_id.in_(allocation_ids))
    summaries = []
    for allocation, endpoint_name in allocations:
        pending = reservations[allocation.id]
        budget = AllocationBudget(allocation.capacity_bytes, assigned[allocation.id], pending.reserved_bytes)
        summaries.append(StorageAllocationSummary(
            id=allocation.id, storage_endpoint_id=allocation.storage_endpoint_id, storage_endpoint_name=endpoint_name,
            scope_kind=allocation.scope_kind, scope_key=allocation.scope_key, capacity_bytes=budget.capacity_bytes,
            assigned_bytes=budget.assigned_bytes, reserved_bytes=budget.reserved_bytes, available_bytes=budget.available_bytes,
            reconciliation_required=allocation.reconciliation_required or pending.has_uncertain_operation,
            resources=resources[allocation.id],
        ))
    return summaries


def get_allocation_summary(db: Session, organization_id: int, allocation_id: int) -> StorageAllocationSummary:
    summaries = list_allocation_summaries(db, organization_id, allocation_id=allocation_id)
    if not summaries:
        raise ResourceNotFoundError("Storage allocation not found.")
    return summaries[0]

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Local allocation reservations. No RGW calls are made in ledger transactions."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session
from sqlalchemy.sql import ColumnElement

from app.core.config import get_settings
from app.core.db_transactions import run_replayable_db_unit
from app.core.domain_enums import ALLOCATION_PENDING_STATES
from app.core.domain_errors import ResourceConflictError, ResourceNotFoundError
from app.db import S3Account, S3AccountDeletion, S3User, S3UserDeletion, StorageAllocation, StorageAllocationOperation, StorageEndpoint
from app.db.organization import quota_increase_bytes
from app.services.storage_allocation_backend import require_canonical_allocation_endpoint
from app.utils.rgw_payloads import split_rgw_tenant_uid
from app.utils.time import utcnow

ResourceKind = Literal["account", "s3_user"]
AllocationAction = Literal["attach", "provision", "quota", "delete"]
_RESOURCE_MODELS = {"account": S3Account, "s3_user": S3User}


@dataclass(frozen=True)
class AllocationBudget:
    capacity_bytes: int
    assigned_bytes: int
    reserved_bytes: int

    @property
    def available_bytes(self) -> int:
        return self.capacity_bytes - self.assigned_bytes - self.reserved_bytes


@dataclass
class AllocationReservations:
    reserved_bytes: int = 0
    has_uncertain_operation: bool = False


@dataclass(frozen=True)
class AllocationOperationRequest:
    id: UUID
    allocation_id: int
    actor_id: int
    kind: ResourceKind
    action: AllocationAction
    target_bytes: int | None
    resource_id: int | None = None
    rgw_identifier: str | None = None
    rgw_tenant: str = ""
    request_fingerprint: str | None = None
    delegated: bool = False


def lock_storage_allocation(db: Session, allocation_id: int) -> StorageAllocation:
    if db.get_bind().dialect.name == "sqlite":
        db.execute(update(StorageAllocation).where(StorageAllocation.id == allocation_id).values(
            capacity_bytes=StorageAllocation.capacity_bytes,
            updated_at=StorageAllocation.updated_at,
        ))
    else:
        endpoint_id = db.scalar(select(StorageAllocation.storage_endpoint_id).where(
            StorageAllocation.id == allocation_id,
        ))
        # A native identity is unique across allocations of this registered backend.
        db.scalar(select(StorageEndpoint.id).where(StorageEndpoint.id == endpoint_id).with_for_update())
    allocation = db.get(StorageAllocation, allocation_id, populate_existing=True, with_for_update=True)
    if allocation is None:
        raise ValueError("Storage allocation not found.")
    return allocation


def allocation_reservations(
    db: Session, scope: ColumnElement[bool],
) -> defaultdict[int, AllocationReservations]:
    pending = db.execute(select(
        StorageAllocationOperation.allocation_id, StorageAllocationOperation.state,
        StorageAllocationOperation.target_bytes, StorageAllocationOperation.expected_bytes,
    ).where(scope, StorageAllocationOperation.state.in_(ALLOCATION_PENDING_STATES)))
    reservations: defaultdict[int, AllocationReservations] = defaultdict(AllocationReservations)
    for allocation_id, state, target, expected in pending:
        reservation = reservations[allocation_id]
        reservation.reserved_bytes += quota_increase_bytes(target, expected)
        if state == "uncertain":
            reservation.has_uncertain_operation = True
    return reservations


def allocation_budget(db: Session, allocation: StorageAllocation) -> AllocationBudget:
    assigned = sum(
        amount
        for model in _RESOURCE_MODELS.values()
        for amount in db.scalars(select(model.allocated_quota_bytes).where(model.storage_allocation_id == allocation.id))
    )
    reservations = allocation_reservations(db, StorageAllocationOperation.allocation_id == allocation.id)
    return AllocationBudget(allocation.capacity_bytes, assigned, reservations[allocation.id].reserved_bytes)


def _require_capacity_available_for_changes(db: Session, allocation: StorageAllocation) -> None:
    if allocation.reconciliation_required or db.scalar(
        select(StorageAllocationOperation.id).where(
            StorageAllocationOperation.allocation_id == allocation.id,
            StorageAllocationOperation.state == "uncertain",
        ).limit(1)
    ) is not None:
        raise ResourceConflictError("The allocation requires reconciliation before committing more capacity.")


def _resource_identity(resource: S3Account | S3User) -> tuple[str, str]:
    return (
        resource.rgw_account_id if isinstance(resource, S3Account) else resource.rgw_user_uid,
        resource.rgw_tenant,
    )


def _load_resource(db: Session, kind: ResourceKind, resource_id: int | None) -> S3Account | S3User:
    model = _RESOURCE_MODELS[kind]
    resource = db.get(model, resource_id, populate_existing=True, with_for_update={"of": model})
    if resource is None:
        raise ResourceNotFoundError("Storage resource not found.")
    return resource


def _same_operation(operation: StorageAllocationOperation, request: AllocationOperationRequest) -> bool:
    return (
        operation.allocation_id == request.allocation_id
        and operation.requested_by_user_id == request.actor_id
        and operation.resource_kind == request.kind
        and operation.action == request.action
        and operation.target_bytes == request.target_bytes
        and operation.delegated == request.delegated
        and operation.request_fingerprint == request.request_fingerprint
        and (
            operation.rgw_tenant == request.rgw_tenant
            if request.action == "provision"
            else operation.resource_id == request.resource_id
        )
    )


def reserve_allocation_operation(db: Session, request: AllocationOperationRequest) -> str:
    """Reserve new capacity once; a retried request never silently changes its parameters."""
    if request.action == "delete":
        if request.target_bytes is not None:
            raise ValueError("A deletion does not set a quota.")
    elif (
        type(request.target_bytes) is not int or request.target_bytes <= 0 or request.target_bytes > 2**63 - 1
    ):
        raise ValueError("Allocated storage requires a finite, positive byte quota.")

    operation_id = str(request.id)

    def reserve(write_db: Session) -> str:
        allocation = lock_storage_allocation(write_db, request.allocation_id)
        # A retry returns the saved outcome even if the native resource was
        # removed by the original request.
        current = write_db.get(StorageAllocationOperation, operation_id, populate_existing=True)
        if current is not None:
            if not _same_operation(current, request):
                raise ValueError("Operation identifier is already in use.")
            return operation_id

        if request.action in ("attach", "provision"):
            require_canonical_allocation_endpoint(write_db, write_db.get(StorageEndpoint, allocation.storage_endpoint_id))
        if request.action == "provision":
            if not request.rgw_identifier or request.resource_id is not None:
                raise ValueError("Provisioning requires a stable RGW identifier.")
            identifier, tenant = request.rgw_identifier, request.rgw_tenant
            expected = None
        else:
            resource = _load_resource(write_db, request.kind, request.resource_id)
            required_allocation = None if request.action == "attach" else allocation.id
            if resource.storage_endpoint_id != allocation.storage_endpoint_id \
                    or resource.storage_allocation_id != required_allocation:
                if request.action == "attach":
                    raise ValueError("The resource is outside this allocation or backend.")
                raise ResourceNotFoundError("Storage resource not found.")
            identifier, tenant = _resource_identity(resource)
            expected = resource.allocated_quota_bytes
        if request.kind == "s3_user" and request.action in ("attach", "provision"):
            if split_rgw_tenant_uid(identifier, tenant) != (identifier, tenant):
                raise ValueError("The RGW user identity is not canonical.")
            if write_db.scalar(select(S3User.id).where(
                S3User.rgw_user_uid == identifier,
                S3User.rgw_tenant == tenant,
                S3User.id.is_distinct_from(request.resource_id),
            ).limit(1)) is not None or write_db.scalar(select(S3Account.id).where(
                S3Account.rgw_user_uid == identifier, S3Account.rgw_tenant == tenant,
            ).limit(1)) is not None:
                raise ValueError("This RGW user is recorded under another resource or endpoint.")
        if request.kind == "account" and request.action == "provision" and write_db.scalar(
            select(S3Account.id).where(S3Account.rgw_account_id == identifier)
        ) is not None:
            raise ValueError("This RGW account identifier is already registered.")

        pending = write_db.scalar(
            select(StorageAllocationOperation.id)
            .join(StorageAllocation, StorageAllocation.id == StorageAllocationOperation.allocation_id)
            .where(
                StorageAllocation.storage_endpoint_id == allocation.storage_endpoint_id,
                StorageAllocationOperation.resource_kind == request.kind,
                StorageAllocationOperation.rgw_identifier == identifier,
                StorageAllocationOperation.rgw_tenant == tenant,
                StorageAllocationOperation.state.in_(ALLOCATION_PENDING_STATES),
            )
            .limit(1)
        )
        if pending is not None:
            raise ResourceConflictError("An allocation operation is already pending for this resource.")
        reserved = quota_increase_bytes(request.target_bytes, expected)
        if reserved > 0:
            _require_capacity_available_for_changes(write_db, allocation)
            if reserved > allocation_budget(write_db, allocation).available_bytes:
                raise ResourceConflictError("Insufficient available storage allocation.")

        write_db.add(StorageAllocationOperation(
            id=operation_id, allocation_id=allocation.id, requested_by_user_id=request.actor_id,
            resource_kind=request.kind, resource_id=request.resource_id, rgw_identifier=identifier,
            rgw_tenant=tenant, action=request.action, state="reserved", expected_bytes=expected,
            target_bytes=request.target_bytes, request_fingerprint=request.request_fingerprint,
            delegated=request.delegated,
        ))
        return operation_id

    return run_replayable_db_unit(db, reserve)


def _operation_lease_seconds() -> int:
    return max(30, int(get_settings().storage_allocation_operation_lease_seconds))


def claim_allocation_operation(
    db: Session, allocation_id: int, operation_id: str, *,
    authorize: Callable[[Session, StorageAllocation, StorageAllocationOperation], None],
) -> str | None:
    """Claim a reserved operation for processing and return its lease owner.

    The returned owner is the processing possession of the operation: the
    worker renews it at its checkpoints and only an expired lease marks the
    operation as interrupted for the reconciler. ``None`` means the operation
    was not claimed (already claimed, resolved, or refused).
    """
    def claim(write_db: Session) -> tuple[str | None, ValueError | None]:
        allocation = lock_storage_allocation(write_db, allocation_id)
        operation = get_allocation_operation(write_db, allocation_id, operation_id)
        if operation.state != "reserved":
            return None, None
        try:
            authorize(write_db, allocation, operation)
            if operation.reserved_bytes > 0:
                _require_capacity_available_for_changes(write_db, allocation)
            if operation.action == "attach":
                if operation.resource_kind == "account":
                    deletion = select(S3AccountDeletion.id).where(S3AccountDeletion.account_id == operation.resource_id)
                else:
                    deletion = select(S3UserDeletion.id).where(S3UserDeletion.s3_user_id == operation.resource_id)
                if write_db.scalar(deletion) is not None:
                    raise ValueError("A native deletion is already pending for the resource.")
        except ValueError as exc:
            operation.state = "failed"
            return None, exc
        operation.state = "applying"
        owner = uuid4().hex
        operation.lease_owner = owner
        operation.lease_until = utcnow() + timedelta(seconds=_operation_lease_seconds())
        return owner, None

    owner, error = run_replayable_db_unit(db, claim)
    if error is not None:
        raise error
    return owner


def renew_allocation_operation_lease(
    db: Session, allocation_id: int, operation_id: str, owner: str,
) -> bool:
    """Renew processing possession at a checkpoint between bounded remote steps.

    Renewal is refused once the operation left the applying state or another
    worker holds the possession: a demoted operation is resolved through
    native verification, never by reviving possession. The lease records
    progress only — no SQL lease cancels an in-flight RGW call.
    """
    def renew(write_db: Session) -> bool:
        lock_storage_allocation(write_db, allocation_id)
        operation = get_allocation_operation(write_db, allocation_id, operation_id)
        if operation.state != "applying" or operation.lease_owner != owner:
            return False
        operation.lease_until = utcnow() + timedelta(seconds=_operation_lease_seconds())
        return True

    return run_replayable_db_unit(db, renew)


def get_allocation_operation(db: Session, allocation_id: int, operation_id: str) -> StorageAllocationOperation:
    operation = db.get(StorageAllocationOperation, operation_id, populate_existing=True)
    if operation is None or operation.allocation_id != allocation_id:
        raise ValueError("Allocation operation not found.")
    return operation


def finish_allocation_operation(
    db: Session, allocation_id: int, operation_id: str, *, resource_id: int | None, observed_bytes: int | None,
) -> None:
    """Finalize only after the caller has verified the native result.

    An operation already demoted to ``uncertain`` still accepts the final
    confirmation: the caller proved the native outcome by reading it back,
    which is the revalidation of the attempt state, whatever the possession
    lease recorded in the meantime.
    """
    allocation = lock_storage_allocation(db, allocation_id)
    operation = get_allocation_operation(db, allocation_id, operation_id)
    if operation.state == "confirmed":
        return
    if operation.state not in {"applying", "uncertain"} or operation.target_bytes != observed_bytes:
        raise ValueError("The native quota outcome does not confirm the allocation operation.")

    if operation.action == "delete":
        if db.get(_RESOURCE_MODELS[operation.resource_kind], operation.resource_id) is not None:
            raise ValueError("The allocated resource has not been removed.")
    else:
        resource = _load_resource(db, operation.resource_kind, resource_id)
        required_allocation = allocation.id if operation.action == "quota" else None
        if (
            (operation.resource_id is not None and resource.id != operation.resource_id)
            or resource.storage_endpoint_id != allocation.storage_endpoint_id
            or resource.storage_allocation_id != required_allocation
            or resource.allocated_quota_bytes != operation.expected_bytes
            or _resource_identity(resource) != (operation.rgw_identifier, operation.rgw_tenant)
        ):
            raise ValueError("The resource changed during the allocation operation.")
        resource.storage_allocation_id = allocation.id
        resource.allocated_quota_bytes = observed_bytes
        operation.resource_id = resource.id
    operation.state = "confirmed"


def record_allocation_failure(
    db: Session, allocation_id: int, operation_id: str, *, effect_possible: bool, drift: bool = False,
) -> None:
    """Record an interrupted attempt while the operation still applies.

    Only an applying operation records a failure. Once the reconciler demoted
    the operation to ``uncertain``, a late failure from the interrupted worker
    is dropped: without a native verification it must not release the
    reservation, which stays retained until reconciliation or an operator
    verification resolves the outcome.
    """
    def fail(write_db: Session) -> None:
        allocation = lock_storage_allocation(write_db, allocation_id)
        operation = get_allocation_operation(write_db, allocation_id, operation_id)
        if operation.state != "applying":
            return
        operation.state = "uncertain" if effect_possible else "failed"
        if drift:
            allocation.reconciliation_required = True

    run_replayable_db_unit(db, fail)

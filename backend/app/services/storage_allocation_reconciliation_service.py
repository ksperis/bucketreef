# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Reconcile confirmed reservations with RGW without repeating ambiguous writes."""
from __future__ import annotations

from datetime import timedelta
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db_transactions import run_replayable_db_unit
from app.core.domain_enums import ALLOCATION_PENDING_STATES
from app.db import S3Account, S3User, StorageAllocation, StorageAllocationOperation, StorageEndpoint
from app.services.audit_service import AuditService
from app.services.rgw_admin import RGWAdminError
from app.services.rgw_account_root_service import RgwAccountRootService
from app.services.rgw_endpoint_clients import AdminRgwEndpointConfiguration, require_unchanged_admin_rgw_endpoints
from app.services.storage_allocation_deletion_service import StorageAllocationDeletionService
from app.services.storage_allocation_ledger import ResourceKind, get_allocation_operation, lock_storage_allocation
from app.services.storage_allocation_quota_service import (
    AllocationQuotaTarget, NativeAllocationQuota, StorageAllocationQuotaService, prepare_native_allocation_target,
)
from app.utils.time import utcnow


logger = logging.getLogger(__name__)
_STALE_OPERATION = timedelta(minutes=15)
_Subjects = tuple[tuple[ResourceKind, str, str, int], ...]


def _observed_subjects(db: Session, allocation_id: int) -> _Subjects:
    accounts = db.execute(select(
        S3Account.rgw_account_id, S3Account.rgw_tenant, S3Account.allocated_quota_bytes,
    ).where(S3Account.storage_allocation_id == allocation_id).order_by(S3Account.id)).all()
    users = db.execute(select(
        S3User.rgw_user_uid, S3User.rgw_tenant, S3User.allocated_quota_bytes,
    ).where(S3User.storage_allocation_id == allocation_id).order_by(S3User.id)).all()
    return (
        *(("account", identifier, tenant, quota) for identifier, tenant, quota in accounts),
        *(("s3_user", identifier, tenant, quota) for identifier, tenant, quota in users),
    )


class StorageAllocationReconciliationService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def run(self) -> None:
        allocation_ids = list(self.db.scalars(select(StorageAllocation.id).order_by(StorageAllocation.id)))
        self.db.rollback()
        for allocation_id in allocation_ids:
            try:
                self.reconcile(allocation_id)
            except (ValueError, RGWAdminError, TimeoutError):
                self.db.rollback()
                logger.warning("Unable to reconcile storage allocation %s", allocation_id)

    def reconcile(self, allocation_id: int) -> None:
        def find_uncertain_operations(write_db: Session) -> dict[str, str]:
            lock_storage_allocation(write_db, allocation_id)
            operations = list(write_db.scalars(select(StorageAllocationOperation).where(
                StorageAllocationOperation.allocation_id == allocation_id,
                StorageAllocationOperation.state.in_(ALLOCATION_PENDING_STATES),
            )))
            previous = {operation.id: operation.state for operation in operations}
            now = utcnow()
            stale_before = now - _STALE_OPERATION
            for operation in operations:
                if operation.state == "reserved":
                    # Nobody took possession: the staleness window alone
                    # detects an abandoned reservation.
                    if operation.updated_at < stale_before:
                        operation.state = "failed"
                    continue
                if operation.lease_until is not None:
                    # The processing lease is the liveness signal: a worker
                    # renewing at its checkpoints keeps possession, and only
                    # an expired lease means the operation was interrupted.
                    interrupted = operation.lease_until <= now
                else:
                    # Legacy rows claimed before the lease recorded
                    # possession fall back to the staleness window.
                    interrupted = operation.updated_at < stale_before
                if not interrupted:
                    continue
                if operation.action == "attach":
                    # Attach issues no native write: an interrupted claim is
                    # simply failed.
                    operation.state = "failed"
                elif operation.state == "applying":
                    operation.state = "uncertain"
            return previous

        previous = run_replayable_db_unit(self.db, find_uncertain_operations)
        for operation_id, state in previous.items():
            try:
                operation = get_allocation_operation(self.db, allocation_id, operation_id)
                if operation.state == "uncertain" and operation.action == "quota":
                    StorageAllocationQuotaService(self.db).reconcile_change(allocation_id, operation_id)
                elif operation.state == "uncertain" and operation.action == "delete":
                    StorageAllocationDeletionService(self.db).confirm_completed_deletion(allocation_id, operation_id)
            except (ValueError, RGWAdminError, TimeoutError):
                self.db.rollback()
            operation = self.db.get(StorageAllocationOperation, operation_id, populate_existing=True)
            if operation is not None and operation.state != state:
                self._audit_reconciliation(
                    allocation_id, "allocation_operation_reconciled", outcome=operation.state, previous_state=state,
                    operation_id=operation.id, resource_id=operation.resource_id, resource_kind=operation.resource_kind,
                    previous_bytes=operation.expected_bytes, target_bytes=operation.target_bytes,
                )
        self._check_committed_quotas(allocation_id)

    def _audit_reconciliation(self, allocation_id: int, action: str, *, outcome: str, **metadata) -> None:
        allocation = self.db.get(StorageAllocation, allocation_id)
        if allocation is None:
            return
        organization_id = allocation.organization_id
        AuditService(self.db).record_action(
            user=None, user_email="scheduler", scope="internal", action=action, entity_type="organization",
            entity_id=str(organization_id), organization_id=organization_id, request_id=metadata.get("operation_id"),
            status={"failed": "failure", "uncertain": "partial", "drift": "partial"}.get(outcome, "success"),
            metadata={"organization_id": organization_id, "allocation_id": allocation_id, "outcome": outcome, **metadata},
        )

    def resolve_reverted_operation(self, allocation_id: int, operation_id: str) -> StorageAllocationOperation:
        """Verify that an operator's external remediation restored the pre-operation state."""
        operation = get_allocation_operation(self.db, allocation_id, operation_id)
        if operation.action not in ("provision", "quota") or operation.state not in ("failed", "uncertain"):
            raise ValueError("Only uncertain provisioning and quota operations can be resolved this way.")
        if operation.state == "failed":
            return operation
        previous = operation.expected_bytes
        action = operation.action
        target, configuration = prepare_native_allocation_target(self.db, allocation_id, operation)
        native = NativeAllocationQuota(target)
        if action == "provision":
            native.require_deleted()
            if target.kind == "account":
                root = RgwAccountRootService().root_uid(target.identifier)
                try:
                    native.admin.get_user(root, tenant=target.tenant or None)
                except RGWAdminError as exc:
                    if exc.status_code != 404 or exc.error_code != "NoSuchUser":
                        raise
                else:
                    raise ValueError("The RGW account root still exists.")
        elif native.read() != previous:
            raise ValueError("RGW does not match the previously confirmed quota.")

        def finish(db: Session) -> None:
            lock_storage_allocation(db, allocation_id)
            require_unchanged_admin_rgw_endpoints(db, [configuration])
            row = get_allocation_operation(db, allocation_id, operation_id)
            if row.state != "uncertain":
                raise ValueError("The operation changed while RGW state was checked.")
            row.state = "failed"

        run_replayable_db_unit(self.db, finish)
        return get_allocation_operation(self.db, allocation_id, operation_id)

    def _check_committed_quotas(self, allocation_id: int) -> None:
        subjects = _observed_subjects(self.db, allocation_id)
        if not subjects:
            def clear_empty_allocation(db: Session) -> None:
                allocation = lock_storage_allocation(db, allocation_id)
                if not _observed_subjects(db, allocation_id):
                    allocation.reconciliation_required = False

            run_replayable_db_unit(self.db, clear_empty_allocation)
            return
        endpoint = self.db.scalar(select(StorageEndpoint).join(
            StorageAllocation, StorageAllocation.storage_endpoint_id == StorageEndpoint.id,
        ).where(StorageAllocation.id == allocation_id))
        if endpoint is None:
            self.db.rollback()
            return
        configuration = AdminRgwEndpointConfiguration.capture(endpoint)
        self.db.expunge(endpoint)
        self.db.rollback()

        drift = False
        for kind, identifier, tenant, quota in subjects:
            try:
                if NativeAllocationQuota(AllocationQuotaTarget(endpoint, kind, identifier, tenant)).read() != quota:
                    drift = True
            except (ValueError, RGWAdminError, TimeoutError):
                drift = True

        def update_status(write_db: Session) -> bool:
            allocation = lock_storage_allocation(write_db, allocation_id)
            require_unchanged_admin_rgw_endpoints(write_db, [configuration])
            running = write_db.scalar(select(StorageAllocationOperation.id).where(
                StorageAllocationOperation.allocation_id == allocation_id,
                StorageAllocationOperation.state.in_(("reserved", "applying")),
            ).limit(1))
            if running is None and _observed_subjects(write_db, allocation_id) == subjects:
                changed = allocation.reconciliation_required != drift
                allocation.reconciliation_required = drift
                return changed
            return False

        if run_replayable_db_unit(self.db, update_status):
            self._audit_reconciliation(allocation_id, "allocation_quota_observed", outcome="drift" if drift else "confirmed")

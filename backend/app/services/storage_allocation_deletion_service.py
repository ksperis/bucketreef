# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Delete allocated identities only through verified native deletion workflows."""
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.db_transactions import run_replayable_db_unit
from app.core.domain_errors import ResourceNotFoundError
from app.db import S3Account, S3User, StorageAllocation, StorageAllocationOperation
from app.services.rgw_endpoint_clients import AdminRgwEndpointConfiguration, require_unchanged_admin_rgw_endpoints
from app.services.s3_accounts_service import S3AccountsService
from app.services.s3_users_service import S3UsersService
from app.services.storage_allocation_ledger import (
    DELEGATED_REQUEST_PREFIX, AllocationOperationRequest, ResourceKind, claim_allocation_operation,
    finish_allocation_operation, get_allocation_operation, record_allocation_failure, reserve_allocation_operation,
)
from app.services.storage_allocation_quota_service import (
    NativeAllocationQuota, prepare_native_allocation_target, require_allocation_actor,
)


class StorageAllocationDeletionService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def delete(
        self, allocation_id: int, kind: ResourceKind, resource_id: int, actor_id: int, request_id: UUID,
        *, delegated: bool = False,
    ) -> StorageAllocationOperation:
        allocation = self.db.get(StorageAllocation, allocation_id, populate_existing=True)
        if allocation is None:
            raise ResourceNotFoundError("Storage allocation not found.")
        require_allocation_actor(self.db, allocation, actor_id, "delete", delegated=delegated)
        operation_id = reserve_allocation_operation(self.db, AllocationOperationRequest(
            request_id, allocation_id, actor_id, kind, "delete", None, resource_id,
            request_fingerprint=DELEGATED_REQUEST_PREFIX if delegated else None,
        ))

        def revalidate(write_db, _allocation, operation):
            require_allocation_actor(write_db, _allocation, operation.requested_by_user_id, "delete", delegated=delegated)

        if not claim_allocation_operation(self.db, allocation_id, operation_id, authorize=revalidate):
            return get_allocation_operation(self.db, allocation_id, operation_id)

        effect_possible = False
        try:
            operation = get_allocation_operation(self.db, allocation_id, operation_id)
            target, configuration = prepare_native_allocation_target(self.db, allocation_id, operation)
            native = NativeAllocationQuota(target)

            def mark_effect_possible() -> None:
                nonlocal effect_possible
                effect_possible = True

            def verify_removal(root_uid: str | None = None) -> None:
                self.db.rollback()
                native.require_deleted(root_uid=root_uid)
                mark_effect_possible()

            if kind == "account":
                service = S3AccountsService(self.db)
                resource = self.db.get(S3Account, resource_id)
                root_uid = resource.rgw_user_uid
                service.deletion.delete_account(
                    resource, delete_rgw=True, admin=service.rgw_context.admin_for_account(resource),
                    endpoint=service.rgw_context.resolve_storage_endpoint(resource.storage_endpoint_id),
                    verify_removal=lambda: verify_removal(root_uid), before_remote_write=mark_effect_possible,
                )
            else:
                service = S3UsersService(self.db)
                resource = self.db.get(S3User, resource_id)
                service.deletion.delete_user(
                    resource, delete_rgw=True, verify_removal=verify_removal, before_remote_write=mark_effect_possible,
                )
            self._confirm(allocation_id, operation_id, configuration)
        except Exception:
            record_allocation_failure(self.db, allocation_id, operation_id, effect_possible=effect_possible)
            if not delegated or not effect_possible:
                raise
        return get_allocation_operation(self.db, allocation_id, operation_id)

    def confirm_completed_deletion(self, allocation_id: int, operation_id: str) -> None:
        operation = get_allocation_operation(self.db, allocation_id, operation_id)
        if operation.action != "delete":
            raise ValueError("The operation does not represent a deletion.")
        if operation.state == "confirmed":
            return
        if operation.state not in ("applying", "uncertain"):
            raise ValueError("The deletion has not started.")
        resource_id = operation.resource_id
        target, configuration = prepare_native_allocation_target(self.db, allocation_id, operation)
        model = S3Account if target.kind == "account" else S3User
        resource = self.db.get(model, resource_id, populate_existing=True)
        if resource is not None:
            identifier = resource.rgw_account_id if isinstance(resource, S3Account) else resource.rgw_user_uid
            if (
                resource.storage_allocation_id != allocation_id or resource.storage_endpoint_id != target.endpoint.id
                or identifier != target.identifier or resource.rgw_tenant != target.tenant
            ):
                raise ValueError("The resource changed during the allocation operation.")
        root_uid = resource.rgw_user_uid if isinstance(resource, S3Account) else None
        self.db.rollback()
        NativeAllocationQuota(target).require_deleted(root_uid=root_uid)
        if resource is not None:
            if isinstance(resource, S3Account):
                S3AccountsService(self.db).deletion.complete_verified_deletion(resource)
            else:
                S3UsersService(self.db).deletion.complete_verified_deletion(resource)

        self._confirm(allocation_id, operation_id, configuration)

    def _confirm(
        self, allocation_id: int, operation_id: str, configuration: AdminRgwEndpointConfiguration,
    ) -> None:
        def confirm(write_db: Session) -> None:
            require_unchanged_admin_rgw_endpoints(write_db, [configuration])
            finish_allocation_operation(
                write_db, allocation_id, operation_id, resource_id=None, observed_bytes=None,
            )

        run_replayable_db_unit(self.db, confirm)

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Verify and write a managed resource quota using the backend's native Admin Ops."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db_transactions import run_replayable_db_unit
from app.core.domain_enums import is_admin_ui_role
from app.core.domain_errors import ResourceConflictError, ResourceNotFoundError
from app.db import S3Account, S3User, StorageAllocation, StorageAllocationOperation, StorageEndpoint, User
from app.services.allocated_storage_usage import verified_allocated_usage
from app.services.effective_access_service import EffectiveAccessService
from app.services.rgw_admin import RGWAdminError
from app.services.rgw_endpoint_clients import AdminRgwEndpointConfiguration, require_unchanged_admin_rgw_endpoints
from app.services.rgw_quota_update import execute_rgw_quota_update
from app.services.s3_account_rgw_context_service import S3AccountRgwContextService
from app.services.storage_allocation_backend import require_canonical_allocation_endpoint
from app.services.storage_allocation_guards import hold_rgw_identity_mutation
from app.services.storage_allocation_ledger import (
    DELEGATED_REQUEST_PREFIX, AllocationAction, AllocationOperationRequest, ResourceKind, claim_allocation_operation,
    finish_allocation_operation, get_allocation_operation, record_allocation_failure, reserve_allocation_operation,
)
from app.services.storage_endpoint_admin_permissions import require_endpoint_permissions
from app.utils.quota_stats import extract_rgw_account_quota_state, extract_rgw_user_quota_state
from app.utils.rgw_payloads import (
    extract_rgw_account_ids, extract_rgw_account_tenant, require_rgw_user_identity, require_standalone_rgw_user,
)


@dataclass(frozen=True)
class AllocationQuotaTarget:
    endpoint: StorageEndpoint
    kind: ResourceKind
    identifier: str
    tenant: str


class AllocationQuotaDrift(ResourceConflictError):
    """RGW no longer proves the quota recorded in the ledger."""


class NativeAllocationQuota:
    def __init__(self, target: AllocationQuotaTarget, *, write: bool = False):
        self.target = target
        self.admin = S3AccountRgwContextService.admin_for_endpoint(target.endpoint)
        if target.kind == "account":
            permissions = ("accounts_read", "accounts_write") if write else ("accounts_read",)
        else:
            permissions = ("users_read", "users_write") if write else ("users_read",)
        require_endpoint_permissions(target.endpoint, *permissions, client=self.admin)
        if target.kind == "account":
            # Squid ignores the Account quota subresource and Tentacle can truncate
            # byte limits to 32 bits. Do not send a quota write to either release.
            server = self.admin.server_release()
            if server != "Ceph Object Gateway (umbrella)":
                raise ValueError(f"RGW did not identify itself as the qualified umbrella release: {server}")

    def require_deleted(self, *, root_uid: str | None = None) -> None:
        target = self.target
        try:
            if target.kind == "account":
                self.admin.get_account(target.identifier)
            else:
                self.admin.get_user(target.identifier, tenant=target.tenant or None)
        except RGWAdminError as exc:
            missing = "NoSuchKey" if target.kind == "account" else "NoSuchUser"
            if exc.status_code != 404 or exc.error_code != missing:
                raise
        else:
            raise ValueError("RGW has not confirmed deletion of the allocated resource.")

        if target.kind == "account" and root_uid:
            require_endpoint_permissions(target.endpoint, "users_read", client=self.admin)
            try:
                self.admin.get_user(root_uid, tenant=target.tenant or None)
            except RGWAdminError as exc:
                if exc.status_code == 404 and exc.error_code == "NoSuchUser":
                    return
                raise
            raise ValueError("RGW has not confirmed deletion of the allocated account root.")

    def read_state(self) -> tuple[bool | None, int | None, int | None]:
        target = self.target
        if target.kind == "account":
            payload = self.admin.get_account(target.identifier, allow_not_found=True, allow_not_implemented=True)
            if extract_rgw_account_ids(payload) != {target.identifier} or extract_rgw_account_tenant(payload) != target.tenant:
                raise AllocationQuotaDrift("RGW could not confirm the allocated account.")
            return extract_rgw_account_quota_state(payload)
        else:
            payload = self.admin.get_user(target.identifier, tenant=target.tenant or None, allow_not_found=True)
            try:
                require_rgw_user_identity(payload, target.identifier, target.tenant)
                require_standalone_rgw_user(payload)
            except ValueError as exc:
                raise AllocationQuotaDrift("RGW could not confirm the allocated standalone user.") from exc
            return extract_rgw_user_quota_state(payload)

    def read(self) -> int:
        enabled, size, _objects = self.read_state()
        if enabled is not True or size is None or size <= 0:
            raise AllocationQuotaDrift("RGW did not report an enabled and finite quota.")
        return size

    def verify_usage_for_reduction(self, limit: int) -> None:
        target = self.target
        require_endpoint_permissions(target.endpoint, "buckets_read", client=self.admin)
        try:
            total, _, _ = verified_allocated_usage(
                self.admin, account_id=target.identifier if target.kind == "account" else None,
                uid=target.identifier, tenant=target.tenant,
            )
        except ValueError as exc:
            raise ValueError("RGW usage could not be verified before reducing the quota.") from exc
        if limit < total:
            raise ResourceConflictError("The quota is lower than current RGW usage.")

    def write(self, size: int, max_objects: int | None = None) -> None:
        target = self.target
        if target.kind == "account":
            def operation():
                return self.admin.set_account_quota(
                    target.identifier, max_size_bytes=size, max_objects=max_objects, enabled=True,
                )
        else:
            def operation():
                return self.admin.set_user_quota(
                    target.identifier, tenant=target.tenant or None, max_size_bytes=size,
                    max_objects=max_objects, enabled=True,
                )
        execute_rgw_quota_update(operation, subject=target.kind, identifier=target.identifier)


def require_allocation_actor(
    db: Session, allocation: StorageAllocation, actor_id: int | None, action: AllocationAction, *, delegated: bool = False,
) -> None:
    actor = db.get(User, actor_id, populate_existing=True) if actor_id else None
    if actor is not None and actor.is_active:
        if not delegated and actor.organization_id is None and is_admin_ui_role(actor.role):
            return
        if delegated and action != "attach" and allocation.organization_id in EffectiveAccessService(db).organization_admin_ids(actor):
            return
    raise ResourceNotFoundError("Storage allocation not found.")


def authorize_allocation_operation(
    db: Session, allocation: StorageAllocation, operation: StorageAllocationOperation, *, delegated: bool = False,
) -> None:
    require_allocation_actor(db, allocation, operation.requested_by_user_id, operation.action, delegated=delegated)


def revalidate_before_native_write(
    db: Session, allocation_id: int, operation_id: str,
    authorize: Callable[[Session, StorageAllocation, StorageAllocationOperation], None],
) -> None:
    """Recheck a claimed request after remote preflight, without holding locks during I/O."""
    try:
        allocation = db.get(StorageAllocation, allocation_id, populate_existing=True)
        operation = get_allocation_operation(db, allocation_id, operation_id)
        if operation.state != "applying":
            raise ResourceConflictError("This allocation operation is no longer applying.")
        authorize(db, allocation, operation)
    finally:
        db.rollback()


@dataclass
class AllocatedProvisioningCheckpoint:
    allocation_id: int
    operation_id: str
    target_bytes: int
    before_create: Callable[[], None] | None = None
    effect_possible: bool = False

    def verify_backend(self, target: AllocationQuotaTarget) -> None:
        NativeAllocationQuota(target, write=True)

    def begin_creation(self) -> None:
        if self.before_create is not None:
            self.before_create()
        self.effect_possible = True

    def apply_initial_quota(
        self, target: AllocationQuotaTarget, max_objects: int | None,
    ) -> Callable[[Session, int], None]:
        configuration = AdminRgwEndpointConfiguration.capture(target.endpoint)
        native = NativeAllocationQuota(target, write=True)
        native.write(self.target_bytes, max_objects)
        if native.read() != self.target_bytes:
            raise AllocationQuotaDrift("RGW did not confirm the requested initial quota.")

        def finish(write_db: Session, resource_id: int) -> None:
            require_unchanged_admin_rgw_endpoints(write_db, [configuration])
            finish_allocation_operation(
                write_db, self.allocation_id, self.operation_id,
                resource_id=resource_id, observed_bytes=self.target_bytes,
            )

        return finish


class StorageAllocationQuotaService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def attach(
        self, *, allocation_id: int, kind: ResourceKind, resource_id: int, actor_id: int,
        request_id: UUID, validate_attachment: Callable[[Session, StorageAllocationOperation], None],
        expected_quota_bytes: int | None = None,
        validate_native: Callable[[NativeAllocationQuota], None] | None = None,
    ) -> StorageAllocationOperation:
        allocation = self.db.get(StorageAllocation, allocation_id)
        if allocation is None:
            raise ValueError("Storage allocation not found or not authorized.")
        require_allocation_actor(self.db, allocation, actor_id, "attach")
        existing = self.db.get(StorageAllocationOperation, str(request_id))
        if existing is not None:
            if (
                existing.allocation_id != allocation_id or existing.requested_by_user_id != actor_id
                or existing.action != "attach" or existing.resource_kind != kind or existing.resource_id != resource_id
                or (expected_quota_bytes is not None and existing.target_bytes != expected_quota_bytes)
            ):
                raise ValueError("Operation identifier is already in use.")
            if existing.state != "reserved":
                return existing
        else:
            model = S3Account if kind == "account" else S3User
            resource = self.db.get(model, resource_id)
            if (
                resource is None or resource.storage_endpoint_id != allocation.storage_endpoint_id
                or resource.storage_allocation_id is not None
            ):
                raise ValueError("This resource cannot be attached to the allocation.")
            identifier = resource.rgw_account_id if isinstance(resource, S3Account) else resource.rgw_user_uid
            probe = StorageAllocationOperation(resource_kind=kind, rgw_identifier=identifier, rgw_tenant=resource.rgw_tenant)
            target, _configuration = prepare_native_allocation_target(self.db, allocation_id, probe)
            target_bytes = NativeAllocationQuota(target).read()
            if expected_quota_bytes is not None and target_bytes != expected_quota_bytes:
                raise ValueError("The native quota changed since the attachment preview.")
            reserve_allocation_operation(self.db, AllocationOperationRequest(
                request_id, allocation_id, actor_id, kind, "attach", target_bytes, resource_id,
            ))

        operation_id = str(request_id)
        operation = get_allocation_operation(self.db, allocation_id, operation_id)
        with hold_rgw_identity_mutation(self.db, kind, operation.rgw_identifier, operation.rgw_tenant):
            if claim_allocation_operation(self.db, allocation_id, operation_id, authorize=authorize_allocation_operation):
                operation = get_allocation_operation(self.db, allocation_id, operation_id)
                try:
                    target, configuration = prepare_native_allocation_target(self.db, allocation_id, operation)
                    native = NativeAllocationQuota(target)
                    observed = native.read()
                    if validate_native is not None:
                        validate_native(native)
                    self._confirm(
                        allocation_id, operation_id, resource_id, observed, configuration, validate_attachment,
                    )
                except Exception:
                    record_allocation_failure(self.db, allocation_id, operation_id, effect_possible=False)
                    raise
        return get_allocation_operation(self.db, allocation_id, operation_id)

    def change(
        self, *, allocation_id: int, kind: ResourceKind, resource_id: int,
        target_bytes: int, actor_id: int, request_id: UUID, restore_confirmed: bool = False, delegated: bool = False,
    ) -> StorageAllocationOperation:
        fingerprint = "restore_confirmed" if restore_confirmed else None
        if delegated:
            fingerprint = DELEGATED_REQUEST_PREFIX
        request = AllocationOperationRequest(
            request_id, allocation_id, actor_id, kind, "quota", target_bytes, resource_id,
            request_fingerprint=fingerprint,
        )
        allocation = self.db.get(StorageAllocation, allocation_id)
        if allocation is None:
            raise ValueError("Storage allocation not found or not authorized.")
        if restore_confirmed:
            actor = self.db.get(User, actor_id, populate_existing=True)
            resource = self.db.get(S3Account if kind == "account" else S3User, resource_id, populate_existing=True)
            if (
                actor is None or not actor.is_active or actor.organization_id is not None or not is_admin_ui_role(actor.role)
                or resource is None or resource.storage_allocation_id != allocation_id
                or resource.allocated_quota_bytes != target_bytes
            ):
                raise ValueError("Only a platform administrator can restore the recorded quota.")
        require_allocation_actor(self.db, allocation, actor_id, "quota", delegated=delegated)
        operation_id = reserve_allocation_operation(self.db, request)

        def authorize(db: Session, allocation: StorageAllocation, operation: StorageAllocationOperation) -> None:
            authorize_allocation_operation(db, allocation, operation, delegated=delegated)
            if restore_confirmed:
                actor = db.get(User, actor_id, populate_existing=True)
                if actor.organization_id is not None or not is_admin_ui_role(actor.role) or operation.expected_bytes != target_bytes:
                    raise ValueError("The provider or the recorded quota changed.")

        if not claim_allocation_operation(self.db, allocation_id, operation_id, authorize=authorize):
            return get_allocation_operation(self.db, allocation_id, operation_id)

        operation = get_allocation_operation(self.db, allocation_id, operation_id)
        expected = operation.expected_bytes
        effect_possible = False
        try:
            target, configuration = prepare_native_allocation_target(self.db, allocation_id, operation)
            native = NativeAllocationQuota(target, write=True)
            if restore_confirmed:
                enabled, size, _objects = native.read_state()
                current = size if enabled is True and size is not None and size > 0 else None
            else:
                current = native.read()
                if expected is None or current != expected:
                    raise AllocationQuotaDrift("The native quota changed outside the allocation.")
            if current is None or target_bytes < current:
                native.verify_usage_for_reduction(target_bytes)
            if delegated:
                revalidate_before_native_write(self.db, allocation_id, operation_id, authorize)
            if target_bytes != current:
                effect_possible = True
                native.write(target_bytes)
            if native.read() != target_bytes:
                raise AllocationQuotaDrift("RGW did not confirm the requested quota.")
            self._confirm(allocation_id, operation_id, resource_id, target_bytes, configuration)
        except Exception as exc:
            record_allocation_failure(
                self.db, allocation_id, operation_id, effect_possible=effect_possible,
                drift=isinstance(exc, AllocationQuotaDrift),
            )
            if not delegated or not effect_possible:
                raise
        return get_allocation_operation(self.db, allocation_id, operation_id)

    def reconcile_change(self, allocation_id: int, operation_id: str) -> bool:
        operation = get_allocation_operation(self.db, allocation_id, operation_id)
        if operation.action != "quota" or operation.state != "uncertain":
            return False
        target_bytes, resource_id = operation.target_bytes, operation.resource_id
        target, configuration = prepare_native_allocation_target(self.db, allocation_id, operation)
        if NativeAllocationQuota(target).read() != target_bytes:
            return False
        self._confirm(allocation_id, operation_id, resource_id, target_bytes, configuration)
        return True

    def _confirm(
        self, allocation_id: int, operation_id: str, resource_id: int, observed_bytes: int,
        configuration: AdminRgwEndpointConfiguration,
        validate_attachment: Callable[[Session, StorageAllocationOperation], None] | None = None,
    ) -> None:
        def finish(write_db: Session) -> None:
            require_unchanged_admin_rgw_endpoints(write_db, [configuration])
            if validate_attachment is not None:
                validate_attachment(write_db, get_allocation_operation(write_db, allocation_id, operation_id))
            finish_allocation_operation(
                write_db, allocation_id, operation_id, resource_id=resource_id, observed_bytes=observed_bytes,
            )

        run_replayable_db_unit(self.db, finish)


def prepare_native_allocation_target(
    db: Session, allocation_id: int, operation: StorageAllocationOperation,
) -> tuple[AllocationQuotaTarget, AdminRgwEndpointConfiguration]:
    endpoint = db.scalar(select(StorageEndpoint).join(
        StorageAllocation, StorageAllocation.storage_endpoint_id == StorageEndpoint.id,
    ).where(StorageAllocation.id == allocation_id))
    if endpoint is None:
        raise ValueError("Storage allocation backend not found.")
    require_canonical_allocation_endpoint(db, endpoint)
    target = AllocationQuotaTarget(endpoint, operation.resource_kind, operation.rgw_identifier, operation.rgw_tenant)
    configuration = AdminRgwEndpointConfiguration.capture(endpoint)
    db.expunge(endpoint)
    db.rollback()
    return target, configuration

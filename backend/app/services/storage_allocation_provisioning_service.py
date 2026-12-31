# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Provision native identities under an allocation without publishing an unverified quota."""
from __future__ import annotations

from hashlib import sha256
from uuid import UUID

from sqlalchemy.orm import Session

from app.db import StorageAllocation, StorageAllocationOperation
from app.models.s3_account import S3AccountCreate
from app.models.s3_user import S3UserCreate
from app.services.app_settings_service import load_app_settings_for_db
from app.services.managed_resource_naming import managed_s3_user_uid
from app.services.s3_account_provisioning_service import S3AccountProvisioningService
from app.services.s3_user_provisioning_service import S3UserProvisioningService
from app.services.storage_allocation_ledger import (
    AllocationOperationRequest, claim_allocation_operation, get_allocation_operation,
    record_allocation_failure, renew_allocation_operation_lease, reserve_allocation_operation,
)
from app.services.storage_allocation_quota_service import (
    AllocatedProvisioningCheckpoint, authorize_allocation_operation, require_allocation_actor, revalidate_before_native_write,
)
from app.utils.rgw_identifiers import generate_rgw_account_id


class StorageAllocationProvisioningService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def create(
        self, allocation_id: int, actor_id: int, request_id: UUID, payload: S3AccountCreate | S3UserCreate,
        *, delegated: bool = False,
    ) -> StorageAllocationOperation:
        general = load_app_settings_for_db(self.db).general
        is_account = isinstance(payload, S3AccountCreate)
        resource_enabled = general.managed_rgw_accounts_enabled if is_account else general.managed_rgw_users_enabled
        if not general.organizations_enabled or not resource_enabled:
            raise ValueError("Provisioning this type of allocated resource is disabled.")

        allocation = self.db.get(StorageAllocation, allocation_id)
        if allocation is None or allocation.storage_endpoint_id != payload.storage_endpoint_id:
            raise ValueError("Storage allocation not found or not authorized.")
        if not allocation.organization.is_active:
            raise ValueError("The organization is inactive.")
        require_allocation_actor(self.db, allocation, actor_id, "provision", delegated=delegated)
        if is_account:
            identifier = generate_rgw_account_id(general.rgw_account_id_prefix)
        else:
            identifier = managed_s3_user_uid()
        fingerprint = sha256(payload.model_dump_json().encode("utf-8")).hexdigest()
        if delegated:
            # Keep the recorded fingerprint of existing delegated provisioning requests.
            fingerprint = fingerprint[:60]
        request = AllocationOperationRequest(
            id=request_id, allocation_id=allocation_id, actor_id=actor_id,
            kind="account" if is_account else "s3_user", action="provision",
            target_bytes=payload.quota_max_size_bytes, rgw_identifier=identifier, rgw_tenant=payload.rgw_tenant,
            request_fingerprint=fingerprint, delegated=delegated,
        )
        operation_id = reserve_allocation_operation(self.db, request)

        def authorize(db, allocation, operation):
            authorize_allocation_operation(db, allocation, operation)
            if not allocation.organization.is_active:
                raise ValueError("The organization is inactive.")
            settings = load_app_settings_for_db(db).general
            enabled = settings.managed_rgw_accounts_enabled if is_account else settings.managed_rgw_users_enabled
            if not settings.organizations_enabled or not enabled:
                raise ValueError("Provisioning this type of allocated resource is disabled.")

        owner = claim_allocation_operation(self.db, allocation_id, operation_id, authorize=authorize)
        if owner is None:
            return get_allocation_operation(self.db, allocation_id, operation_id)

        operation = get_allocation_operation(self.db, allocation_id, operation_id)
        identifier = operation.rgw_identifier
        checkpoint = AllocatedProvisioningCheckpoint(
            allocation_id, operation_id, operation.target_bytes,
            before_create=lambda: revalidate_before_native_write(self.db, allocation_id, operation_id, authorize),
            renew_lease=lambda: renew_allocation_operation_lease(self.db, allocation_id, operation_id, owner),
        )
        try:
            if isinstance(payload, S3AccountCreate):
                S3AccountProvisioningService(self.db).ensure_provisioned_account(
                    payload, identifier, allocation_checkpoint=checkpoint,
                )
            else:
                # The durable intent owns the UID; delegated callers choose a display name only.
                S3UserProvisioningService(self.db).create_user(
                    payload.model_copy(update={"uid": identifier}), allocation_checkpoint=checkpoint,
                )
        except Exception:
            record_allocation_failure(self.db, allocation_id, operation_id, effect_possible=checkpoint.effect_possible)
            # A local publication may already be durable if only response hydration failed.
            outcome = get_allocation_operation(self.db, allocation_id, operation_id)
            if outcome.state != "confirmed" and not (delegated and outcome.state == "uncertain"):
                raise
            return outcome
        return get_allocation_operation(self.db, allocation_id, operation_id)

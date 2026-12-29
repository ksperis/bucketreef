# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.domain_enums import is_admin_ui_role
from app.db import StorageAllocationOperation, User
from app.models.admin_listing import AdminOptionListingRequest
from app.models.organization import (
    AllocationAttachment, AllocationCapacityWrite, AllocationCreate, AllocationDeletion,
    AllocationMutation, AllocationOperationOut, AllocationQuotaWrite, AttachmentPreview, NativeResourceKind,
    OrganizationDetail, OrganizationListingRequest, OrganizationPrincipalKind, OrganizationSummary,
    OrganizationWrite, PaginatedAdminOrganizationsResponse, PaginatedOrganizationOptionsResponse,
    ProviderAllocationProvision, StorageAllocationSummary,
)
from app.models.s3_account import S3AccountCreate
from app.models.s3_user import S3UserCreate
from app.routers.dependencies import get_audit_service, get_current_ui_admin
from app.routers.identity_security_policy import require_admin_sensitive_action
from app.services.audit_service import AuditService
from app.services.organization_admin_service import OrganizationAdminService
from app.services.rgw_admin import RGWAdminError
from app.services.storage_allocation_deletion_service import StorageAllocationDeletionService
from app.services.storage_allocation_ledger import PENDING_STATES
from app.services.storage_allocation_provisioning_service import StorageAllocationProvisioningService
from app.services.storage_allocation_quota_service import StorageAllocationQuotaService
from app.services.storage_allocation_reconciliation_service import StorageAllocationReconciliationService
from app.utils.http_errors import raise_bad_gateway_from_runtime, raise_http_error_from_value_error


router = APIRouter(prefix="/admin/organizations", tags=["admin-organizations"])
Db = Annotated[Session, Depends(get_db)]


def _provider(actor: User = Depends(get_current_ui_admin)) -> User:
    if actor.organization_id is not None or not is_admin_ui_role(actor.role):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a platform administrator can manage organizations.")
    return actor


Provider = Annotated[User, Depends(_provider)]


@contextmanager
def _errors():
    try:
        yield
    except ValueError as exc:
        raise_http_error_from_value_error(exc)
    except (RGWAdminError, TimeoutError) as exc:
        raise_bad_gateway_from_runtime(exc)


@dataclass(frozen=True)
class ProviderMutation:
    actor: User
    audit: AuditService

    def record(self, action: str, organization_id: int, **metadata) -> None:
        self.audit.record_action(
            user=self.actor, scope="admin", action=action, entity_type="organization",
            entity_id=str(organization_id), metadata={"organization_id": organization_id, **metadata},
            organization_id=organization_id if action != "organization_delete" else None,
        )

    def operation(self, organization_id: int, outcome: StorageAllocationOperation) -> AllocationOperationOut:
        result = AllocationOperationOut.model_validate(outcome)
        self.record(
            f"allocation_{result.action}", organization_id, allocation_id=outcome.allocation_id,
            operation_id=outcome.id, resource_id=result.resource_id, resource_kind=result.resource_kind,
            previous_bytes=outcome.expected_bytes, target_bytes=result.target_bytes, outcome=result.state,
        )
        return result


def _write_provider(
    request: Request, db: Db, actor: Provider, audit: AuditService = Depends(get_audit_service),
) -> ProviderMutation:
    require_admin_sensitive_action(request, db, actor)
    return ProviderMutation(actor, audit)


Write = Annotated[ProviderMutation, Depends(_write_provider)]


@router.get("", response_model=PaginatedAdminOrganizationsResponse)
def list_organizations(
    query: Annotated[OrganizationListingRequest, Query()], db: Db, _: Provider,
) -> PaginatedAdminOrganizationsResponse:
    return OrganizationAdminService(db).list_page(query)


@router.get("/options", response_model=PaginatedOrganizationOptionsResponse)
def list_organization_options(
    query: Annotated[AdminOptionListingRequest, Query()], db: Db, _: Provider,
) -> PaginatedOrganizationOptionsResponse:
    return OrganizationAdminService(db).list_options_page(query)


@router.get("/{organization_id}", response_model=OrganizationDetail)
def get_organization(organization_id: int, db: Db, _: Provider):
    with _errors():
        return OrganizationAdminService(db).detail(organization_id)


@router.post("", response_model=OrganizationSummary, status_code=status.HTTP_201_CREATED)
def create_organization(payload: OrganizationWrite, db: Db, write: Write):
    with _errors():
        organization = OrganizationAdminService(db).save(payload)
        write.record("organization_create", organization.id, is_active=organization.is_active)
        return organization


@router.put("/{organization_id}", response_model=OrganizationSummary)
def update_organization(organization_id: int, payload: OrganizationWrite, db: Db, write: Write):
    with _errors():
        organization = OrganizationAdminService(db).save(payload, organization_id)
        write.record("organization_update", organization.id, is_active=organization.is_active)
        return organization


@router.delete("/{organization_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_organization(organization_id: int, db: Db, write: Write):
    with _errors():
        OrganizationAdminService(db).delete(organization_id)
        write.record("organization_delete", organization_id)


@router.get("/{organization_id}/principals/{kind}/{principal_id}/preview", response_model=AttachmentPreview)
def preview_principal(organization_id: int, kind: OrganizationPrincipalKind, principal_id: int, db: Db, _: Provider):
    with _errors():
        return OrganizationAdminService(db).principal_impact(organization_id, kind, principal_id)


@router.put("/{organization_id}/principals/{kind}/{principal_id}", status_code=status.HTTP_204_NO_CONTENT)
def assign_principal(organization_id: int, kind: OrganizationPrincipalKind, principal_id: int, db: Db, write: Write):
    with _errors():
        OrganizationAdminService(db).assign_principal(organization_id, kind, principal_id)
        write.record("organization_principal_attach", organization_id, principal_kind=kind, principal_id=principal_id)


@router.put("/{organization_id}/administrators/{kind}/{principal_id}", status_code=status.HTTP_204_NO_CONTENT)
def grant_admin(organization_id: int, kind: OrganizationPrincipalKind, principal_id: int, db: Db, write: Write):
    with _errors():
        OrganizationAdminService(db).set_admin_grant(organization_id, kind, principal_id, True)
        write.record("organization_admin_grant", organization_id, principal_kind=kind, principal_id=principal_id)


@router.delete("/{organization_id}/administrators/{kind}/{principal_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_admin(organization_id: int, kind: OrganizationPrincipalKind, principal_id: int, db: Db, write: Write):
    with _errors():
        OrganizationAdminService(db).set_admin_grant(organization_id, kind, principal_id, False)
        write.record("organization_admin_revoke", organization_id, principal_kind=kind, principal_id=principal_id)


@router.post("/{organization_id}/allocations", response_model=StorageAllocationSummary, status_code=status.HTTP_201_CREATED)
def create_allocation(organization_id: int, payload: AllocationCreate, db: Db, write: Write):
    with _errors():
        result = OrganizationAdminService(db).add_allocation(organization_id, payload.storage_endpoint_id, payload.capacity_bytes)
        write.record("allocation_create", organization_id, allocation_id=result.id, capacity_bytes=result.capacity_bytes)
        return result


@router.put("/{organization_id}/allocations/{allocation_id}", response_model=StorageAllocationSummary)
def resize_allocation(organization_id: int, allocation_id: int, payload: AllocationCapacityWrite, db: Db, write: Write):
    with _errors():
        result = OrganizationAdminService(db).resize_allocation(organization_id, allocation_id, payload.capacity_bytes)
        write.record("allocation_resize", organization_id, allocation_id=allocation_id, capacity_bytes=result.capacity_bytes)
        return result


@router.delete("/{organization_id}/allocations/{allocation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_allocation(organization_id: int, allocation_id: int, db: Db, write: Write):
    with _errors():
        OrganizationAdminService(db).delete_allocation(organization_id, allocation_id)
        write.record("allocation_delete", organization_id, allocation_id=allocation_id)


@router.get(
    "/{organization_id}/allocations/{allocation_id}/resources/{kind}/{resource_id}/preview",
    response_model=AttachmentPreview,
)
def preview_resource(
    organization_id: int, allocation_id: int, kind: NativeResourceKind, resource_id: int, db: Db, _: Provider,
):
    with _errors():
        return OrganizationAdminService(db).resource_impact(organization_id, allocation_id, kind, resource_id)


@router.post(
    "/{organization_id}/allocations/{allocation_id}/resources/{kind}/{resource_id}/attach",
    response_model=AllocationOperationOut,
)
def attach_resource(
    organization_id: int, allocation_id: int, kind: NativeResourceKind, resource_id: int,
    payload: AllocationAttachment, db: Db, write: Write,
):
    with _errors():
        outcome = OrganizationAdminService(db).attach_resource(
            organization_id, allocation_id, kind, resource_id, write.actor.id, payload,
        )
        return write.operation(organization_id, outcome)


def _provision(
    organization_id: int, allocation_id: int, operation: AllocationMutation, payload: S3AccountCreate | S3UserCreate,
    db: Session, write: ProviderMutation,
):
    with _errors():
        OrganizationAdminService(db).allocation(organization_id, allocation_id)
        outcome = StorageAllocationProvisioningService(db).create(allocation_id, write.actor.id, operation.request_id, payload)
        return write.operation(organization_id, outcome)


@router.post("/{organization_id}/allocations/{allocation_id}/accounts", response_model=AllocationOperationOut)
def provision_account(
    organization_id: int, allocation_id: int, request: ProviderAllocationProvision[S3AccountCreate], db: Db, write: Write,
):
    return _provision(organization_id, allocation_id, request.operation, request.payload, db, write)


@router.post("/{organization_id}/allocations/{allocation_id}/s3-users", response_model=AllocationOperationOut)
def provision_user(
    organization_id: int, allocation_id: int, request: ProviderAllocationProvision[S3UserCreate], db: Db, write: Write,
):
    return _provision(organization_id, allocation_id, request.operation, request.payload, db, write)


@router.put(
    "/{organization_id}/allocations/{allocation_id}/resources/{kind}/{resource_id}/quota",
    response_model=AllocationOperationOut,
)
def change_quota(
    organization_id: int, allocation_id: int, kind: NativeResourceKind, resource_id: int,
    payload: AllocationQuotaWrite, db: Db, write: Write,
):
    with _errors():
        OrganizationAdminService(db).allocation(organization_id, allocation_id)
        outcome = StorageAllocationQuotaService(db).change(
            allocation_id=allocation_id, kind=kind, resource_id=resource_id, target_bytes=payload.quota_bytes,
            actor_id=write.actor.id, request_id=payload.request_id,
        )
        return write.operation(organization_id, outcome)


@router.post(
    "/{organization_id}/allocations/{allocation_id}/resources/{kind}/{resource_id}/restore-quota",
    response_model=AllocationOperationOut,
)
def restore_quota(
    organization_id: int, allocation_id: int, kind: NativeResourceKind, resource_id: int,
    payload: AllocationQuotaWrite, db: Db, write: Write,
):
    with _errors():
        OrganizationAdminService(db).allocation(organization_id, allocation_id)
        outcome = StorageAllocationQuotaService(db).change(
            allocation_id=allocation_id, kind=kind, resource_id=resource_id, target_bytes=payload.quota_bytes,
            actor_id=write.actor.id, request_id=payload.request_id, restore_confirmed=True,
        )
        return write.operation(organization_id, outcome)


@router.post(
    "/{organization_id}/allocations/{allocation_id}/resources/{kind}/{resource_id}/delete",
    response_model=AllocationOperationOut,
)
def delete_resource(
    organization_id: int, allocation_id: int, kind: NativeResourceKind, resource_id: int,
    payload: AllocationDeletion, db: Db, write: Write,
):
    with _errors():
        OrganizationAdminService(db).allocation(organization_id, allocation_id)
        outcome = StorageAllocationDeletionService(db).delete(
            allocation_id, kind, resource_id, write.actor.id, payload.request_id,
        )
        return write.operation(organization_id, outcome)


@router.get("/{organization_id}/allocations/{allocation_id}/operations", response_model=list[AllocationOperationOut])
def pending_operations(organization_id: int, allocation_id: int, db: Db, _: Provider):
    with _errors():
        OrganizationAdminService(db).allocation(organization_id, allocation_id)
        return list(db.scalars(select(StorageAllocationOperation).where(
            StorageAllocationOperation.allocation_id == allocation_id, StorageAllocationOperation.state.in_(PENDING_STATES),
        ).order_by(StorageAllocationOperation.updated_at.desc())))


@router.post("/{organization_id}/allocations/{allocation_id}/reconcile", status_code=status.HTTP_204_NO_CONTENT)
def reconcile_allocation(organization_id: int, allocation_id: int, db: Db, write: Write):
    with _errors():
        OrganizationAdminService(db).allocation(organization_id, allocation_id)
        StorageAllocationReconciliationService(db).reconcile(allocation_id)
        write.record("allocation_reconcile", organization_id, allocation_id=allocation_id)


@router.post(
    "/{organization_id}/allocations/{allocation_id}/operations/{operation_id}/verify-reverted",
    response_model=AllocationOperationOut,
)
def verify_reverted(
    organization_id: int, allocation_id: int, operation_id: UUID,
    payload: AllocationDeletion, db: Db, write: Write,
):
    with _errors():
        if payload.request_id != operation_id:
            raise ValueError("Confirm the identifier of the operation to resolve.")
        OrganizationAdminService(db).allocation(organization_id, allocation_id)
        outcome = StorageAllocationReconciliationService(db).resolve_reverted_operation(allocation_id, str(operation_id))
        write.record("allocation_verify_reverted", organization_id, allocation_id=allocation_id, operation_id=str(operation_id))
        return AllocationOperationOut.model_validate(outcome)

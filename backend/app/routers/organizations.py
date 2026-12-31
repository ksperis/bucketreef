# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Interactive, organization-scoped administration API."""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.domain_enums import ALLOCATION_PENDING_STATES
from app.db import StorageAllocationOperation, User
from app.models.access_audit import AccessAuditListingRequest, PaginatedAccessAuditResponse
from app.models.organization import (
    AllocationDeletion, AllocationOperationOut, AllocationQuotaWrite, DelegatedAccountGrant, DelegatedGroupListingRequest,
    DelegatedGroupWrite, DelegatedMemberCreate, DelegatedMemberGroupsUpdate, DelegatedMemberInvite,
    DelegatedMemberListingRequest, DelegatedMemberUpdate, DelegatedOrganizationDetail, DelegatedProvision, DelegatedResourceWrite,
    DelegatedUserGrant, NativeResourceKind, OrganizationActionConfirmation, OrganizationGroup, OrganizationMember,
    OrganizationMemberGrant, OrganizationMemberGroup, OrganizationPrincipalKind, OrganizationResource, OrganizationResourceGrant,
    OrganizationSummary, OrganizationWorkspaceGrant, PaginatedDelegatedGroupsResponse,
    PaginatedDelegatedMembersResponse,
)
from app.models.organization_reporting import OrganizationAuditEvent, OrganizationReport
from app.models.s3_account import S3AccountCreate
from app.models.s3_user import S3UserCreate
from app.models.user_invitation import InvitationRevocation
from app.routers.dependencies import get_current_account_user
from app.routers.dependencies_internal.auth_session import current_auth_session
from app.routers.identity_security_policy import require_self_service_security_action
from app.routers.organization_errors import organization_route_errors
from app.routers.organization_operation_audit import allocation_operation_audit
from app.routers.user_invitation_errors import invitation_route_errors
from app.routers.user_password_reset_errors import password_reset_route_errors
from app.services.app_settings_service import load_app_settings_for_db
from app.services.access_audit_service import AccessAuditService
from app.services.audit_service import AuditService
from app.services.organization_delegation_service import OrganizationDelegationService
from app.services.organization_reporting_service import OrganizationReportingService
from app.services.storage_allocation_deletion_service import StorageAllocationDeletionService
from app.services.storage_allocation_provisioning_service import StorageAllocationProvisioningService
from app.services.storage_allocation_quota_service import StorageAllocationQuotaService
from app.utils.http_headers import build_attachment_content_disposition


router = APIRouter(prefix="/organizations", tags=["organizations"])
Db = Annotated[Session, Depends(get_db)]


def _session_user(request: Request, db: Db, actor: User = Depends(get_current_account_user)) -> User:
    current_auth_session(request, db)
    if not load_app_settings_for_db(db).general.organizations_enabled:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Organization administration is disabled.")
    return actor


Actor = Annotated[User, Depends(_session_user)]


def _sensitive_actor(request: Request, db: Db, actor: Actor) -> User:
    require_self_service_security_action(request, db, actor)
    return actor


SensitiveActor = Annotated[User, Depends(_sensitive_actor)]


def _audit(
    db: Session, actor: User, organization_id: int, action: str, *, member_id: int | None = None, **data,
) -> None:
    if member_id is not None:
        data.update(principal_kind="user", principal_id=member_id)
    AuditService(db).record_action(
        user=actor, scope="organization", action=action,
        entity_type="ui_user" if member_id is not None else "organization",
        entity_id=str(member_id if member_id is not None else organization_id),
        organization_id=organization_id, metadata={"organization_id": organization_id, **data},
        request_id=data.get("operation_id"),
        status={"failed": "failure", "uncertain": "partial", "applying": "partial", "reserved": "partial"}.get(
            data.get("outcome"), "success",
        ),
    )


def _operation(
    db: Session, actor: User, organization_id: int, outcome: StorageAllocationOperation, response: Response,
) -> AllocationOperationOut:
    result, action, metadata = allocation_operation_audit(outcome)
    _audit(db, actor, organization_id, action, **metadata)
    if result.state in ALLOCATION_PENDING_STATES:
        response.status_code = status.HTTP_202_ACCEPTED
    return result


@router.get("", response_model=list[OrganizationSummary])
def list_organizations(db: Db, actor: Actor):
    with organization_route_errors():
        return OrganizationDelegationService(db, actor.id).list()


@router.get("/{organization_id}", response_model=DelegatedOrganizationDetail)
def get_organization(organization_id: int, db: Db, actor: Actor):
    with organization_route_errors():
        return OrganizationDelegationService(db, actor.id).detail(organization_id)


@router.get("/{organization_id}/users", response_model=PaginatedDelegatedMembersResponse)
def list_members(
    organization_id: int,
    query: Annotated[DelegatedMemberListingRequest, Query()],
    db: Db, actor: Actor,
) -> PaginatedDelegatedMembersResponse:
    with organization_route_errors():
        return OrganizationDelegationService(db, actor.id).members(organization_id, query)


@router.get("/{organization_id}/users/{user_id}", response_model=OrganizationMember)
def get_member(organization_id: int, user_id: int, db: Db, actor: Actor) -> OrganizationMember:
    with organization_route_errors():
        return OrganizationDelegationService(db, actor.id).member(organization_id, user_id)


@router.get("/{organization_id}/users/{user_id}/groups", response_model=list[OrganizationMemberGroup])
def list_member_groups(organization_id: int, user_id: int, db: Db, actor: Actor):
    with organization_route_errors():
        return OrganizationDelegationService(db, actor.id).member_groups(organization_id, user_id)


@router.patch("/{organization_id}/users/{user_id}/groups", response_model=list[OrganizationMemberGroup])
def update_member_groups(
    organization_id: int, user_id: int, payload: DelegatedMemberGroupsUpdate, db: Db, actor: SensitiveActor,
):
    with organization_route_errors():
        OrganizationDelegationService(db, actor.id).update_member_groups(organization_id, user_id, payload)
        return OrganizationDelegationService(db, actor.id).member_groups(organization_id, user_id)


@router.get("/{organization_id}/groups", response_model=PaginatedDelegatedGroupsResponse)
def list_groups(
    organization_id: int,
    query: Annotated[DelegatedGroupListingRequest, Query()],
    db: Db, actor: Actor,
) -> PaginatedDelegatedGroupsResponse:
    with organization_route_errors():
        return OrganizationDelegationService(db, actor.id).groups(organization_id, query)


@router.get("/{organization_id}/groups/{group_id}", response_model=OrganizationGroup)
def get_group(organization_id: int, group_id: int, db: Db, actor: Actor) -> OrganizationGroup:
    with organization_route_errors():
        return OrganizationDelegationService(db, actor.id).group(organization_id, group_id)


@router.get("/{organization_id}/allocations/{allocation_id}/operations/{operation_id}", response_model=AllocationOperationOut)
def get_operation(organization_id: int, allocation_id: int, operation_id: UUID, db: Db, actor: Actor):
    with organization_route_errors():
        return OrganizationDelegationService(db, actor.id).operation(organization_id, allocation_id, operation_id)


def _report(db: Session, actor: User, organization_id: int, allocation_id: int | None, month: str | None) -> OrganizationReport:
    allocations = OrganizationDelegationService(db, actor.id).allocation_summaries(organization_id, allocation_id)
    return OrganizationReportingService(db).report(organization_id, allocations, month)


@router.get("/{organization_id}/report", response_model=OrganizationReport)
def get_report(
    organization_id: int, db: Db, actor: Actor,
    allocation_id: Annotated[int | None, Query(gt=0)] = None,
    month: Annotated[str | None, Query(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")] = None,
):
    with organization_route_errors():
        return _report(db, actor, organization_id, allocation_id, month)


@router.get("/{organization_id}/report.csv")
def export_report(
    organization_id: int, db: Db, actor: Actor,
    allocation_id: Annotated[int | None, Query(gt=0)] = None,
    month: Annotated[str | None, Query(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")] = None,
):
    with organization_route_errors():
        report = _report(db, actor, organization_id, allocation_id, month)
        return Response(
            content=OrganizationReportingService.export_csv(report), media_type="text/csv",
            headers={"Content-Disposition": build_attachment_content_disposition("organization-report.csv"),
                     "Cache-Control": "no-store"},
        )


@router.get("/{organization_id}/access-audit", response_model=PaginatedAccessAuditResponse)
def list_effective_access(
    organization_id: int, query: Annotated[AccessAuditListingRequest, Query()], db: Db, actor: Actor,
):
    with organization_route_errors():
        allocations = OrganizationDelegationService(db, actor.id).allocation_summaries(organization_id, None)
        targets = {
            ("rgw_account" if resource.kind == "account" else "rgw_user", resource.id)
            for allocation in allocations for resource in allocation.resources
        }
        return AccessAuditService(db).paginate(query, organization_id=organization_id, native_targets=targets)


@router.get("/{organization_id}/audit", response_model=list[OrganizationAuditEvent])
def list_audit(
    organization_id: int, db: Db, actor: Actor,
    allocation_id: Annotated[int | None, Query(gt=0)] = None,
    cursor: Annotated[int | None, Query(gt=0)] = None,
    outcome: Literal["success", "failure", "partial"] | None = None,
    limit: Annotated[int, Query(gt=0, le=100)] = 25,
):
    with organization_route_errors():
        service = OrganizationDelegationService(db, actor.id)
        if allocation_id is None:
            service.organization(organization_id)
        else:
            service.allocation(organization_id, allocation_id)
        events = AuditService(db).list_logs(
            organization_id=organization_id, allocation_id=allocation_id, cursor=cursor, limit=limit, status=outcome,
        )
        return [
            OrganizationAuditEvent(
                id=row.id, created_at=row.created_at, action=row.action, actor_id=row.user_id, status=row.status,
                actor_kind=(
                    "recipient" if row.action == "ui_user_invitation_accepted"
                    else {"admin": "provider", "internal": "scheduler"}.get(row.scope, "delegate")
                ),
                **{field: (row.audit_metadata or {}).get(field) for field in (
                    "allocation_id", "principal_id", "principal_kind", "resource_id", "resource_kind",
                    "operation_id", "previous_bytes", "target_bytes", "previous_state", "outcome",
                )},
            )
            for row in events
        ]


@router.post("/{organization_id}/groups", response_model=OrganizationGroup, status_code=status.HTTP_201_CREATED)
def create_group(organization_id: int, payload: DelegatedGroupWrite, db: Db, actor: SensitiveActor):
    with organization_route_errors():
        group = OrganizationDelegationService(db, actor.id).save_group(organization_id, payload)
        _audit(db, actor, organization_id, "organization_group_create", principal_kind="group", principal_id=group.id)
        return group


@router.put("/{organization_id}/groups/{group_id}", response_model=OrganizationGroup)
def update_group(organization_id: int, group_id: int, payload: DelegatedGroupWrite, db: Db, actor: SensitiveActor):
    with organization_route_errors():
        group = OrganizationDelegationService(db, actor.id).save_group(organization_id, payload, group_id)
        _audit(
            db, actor, organization_id, "organization_group_update",
            principal_kind="group", principal_id=group.id, user_ids=[row.id for row in group.members],
        )
        return group


@router.delete("/{organization_id}/groups/{group_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_group(organization_id: int, group_id: int, payload: OrganizationActionConfirmation, db: Db, actor: SensitiveActor):
    with organization_route_errors():
        OrganizationDelegationService(db, actor.id).delete_group(organization_id, group_id)
        _audit(db, actor, organization_id, "organization_group_delete", principal_kind="group", principal_id=group_id)


@router.post("/{organization_id}/users", response_model=OrganizationMember, status_code=status.HTTP_201_CREATED)
def create_member(organization_id: int, payload: DelegatedMemberCreate, db: Db, actor: SensitiveActor):
    with organization_route_errors():
        member = OrganizationDelegationService(db, actor.id).create_member(organization_id, payload)
        _audit(db, actor, organization_id, "organization_member_create", principal_kind="user", principal_id=member.id)
        return member


@router.put("/{organization_id}/users/{user_id}", response_model=OrganizationMember)
def update_member(
    organization_id: int, user_id: int, payload: DelegatedMemberUpdate, db: Db, actor: SensitiveActor,
):
    with organization_route_errors(), invitation_route_errors():
        service = OrganizationDelegationService(db, actor.id)
        service.update_member(organization_id, user_id, payload)
        _audit(
            db, actor, organization_id, "organization_member_update",
            member_id=user_id, fields=sorted(payload.model_fields_set),
        )
        return service.member(organization_id, user_id)


@router.post("/{organization_id}/users/{user_id}/disable", response_model=OrganizationMember)
def disable_user(organization_id: int, user_id: int, payload: OrganizationActionConfirmation, db: Db, actor: SensitiveActor):
    with organization_route_errors():
        return OrganizationDelegationService(db, actor.id).set_member_active(organization_id, user_id, active=False)


@router.post("/{organization_id}/users/{user_id}/enable", response_model=OrganizationMember)
def enable_user(organization_id: int, user_id: int, payload: OrganizationActionConfirmation, db: Db, actor: SensitiveActor):
    with organization_route_errors():
        return OrganizationDelegationService(db, actor.id).set_member_active(organization_id, user_id, active=True)


@router.post("/{organization_id}/users/invitations", response_model=OrganizationMember, status_code=status.HTTP_201_CREATED)
def invite_member(organization_id: int, payload: DelegatedMemberInvite, db: Db, actor: SensitiveActor):
    with invitation_route_errors():
        return OrganizationDelegationService(db, actor.id).invite_member(organization_id, payload)


@router.post("/{organization_id}/users/{user_id}/invitation/resend", response_model=OrganizationMember)
def resend_member_invitation(organization_id: int, user_id: int, db: Db, actor: SensitiveActor):
    with invitation_route_errors():
        return OrganizationDelegationService(db, actor.id).change_member_invitation(organization_id, user_id, revoke=False)


@router.post("/{organization_id}/users/{user_id}/invitation/revoke", response_model=OrganizationMember)
def revoke_member_invitation(
    organization_id: int, user_id: int, payload: InvitationRevocation, db: Db, actor: SensitiveActor,
):
    with invitation_route_errors():
        return OrganizationDelegationService(db, actor.id).change_member_invitation(organization_id, user_id, revoke=True)


@router.post("/{organization_id}/users/{user_id}/password-reset", response_model=OrganizationMember)
def request_member_password_reset(organization_id: int, user_id: int, db: Db, actor: SensitiveActor):
    with password_reset_route_errors():
        return OrganizationDelegationService(db, actor.id).change_member_password_reset(
            organization_id, user_id, revoke=False,
        )


@router.post("/{organization_id}/users/{user_id}/password-reset/revoke", response_model=OrganizationMember)
def revoke_member_password_reset(
    organization_id: int, user_id: int, payload: InvitationRevocation, db: Db, actor: SensitiveActor,
):
    with password_reset_route_errors():
        return OrganizationDelegationService(db, actor.id).change_member_password_reset(
            organization_id, user_id, revoke=True,
        )


@router.get("/{organization_id}/users/{user_id}/grants", response_model=list[OrganizationMemberGrant])
def list_member_grants(organization_id: int, user_id: int, db: Db, actor: Actor):
    with organization_route_errors():
        return OrganizationDelegationService(db, actor.id).member_grants(organization_id, user_id)


@router.get("/{organization_id}/groups/{group_id}/grants", response_model=list[OrganizationResourceGrant])
def list_group_grants(organization_id: int, group_id: int, db: Db, actor: Actor):
    with organization_route_errors():
        return OrganizationDelegationService(db, actor.id).group_grants(organization_id, group_id)


def _provision(
    organization_id: int, allocation_id: int, payload: DelegatedProvision, db: Session, actor: User,
    schema: type[S3AccountCreate] | type[S3UserCreate], response: Response,
):
    with organization_route_errors():
        allocation = OrganizationDelegationService(db, actor.id).allocation(organization_id, allocation_id)
        # The endpoint and the empty tenant stay derived from the allocation:
        # the delegate never chooses where or under which tenant it provisions.
        create = schema(
            name=payload.name, description=payload.description, quota_max_size_bytes=payload.quota_bytes,
            email=payload.email, quota_max_objects=payload.quota_max_objects,
            storage_endpoint_id=allocation.storage_endpoint_id, rgw_tenant="",
        )
        outcome = StorageAllocationProvisioningService(db).create(
            allocation_id, actor.id, payload.request_id, create, delegated=True,
        )
        return _operation(db, actor, organization_id, outcome, response)


@router.post("/{organization_id}/allocations/{allocation_id}/accounts", response_model=AllocationOperationOut)
def create_account(
    organization_id: int, allocation_id: int, payload: DelegatedProvision, db: Db, actor: SensitiveActor, response: Response,
):
    return _provision(organization_id, allocation_id, payload, db, actor, S3AccountCreate, response)


@router.post("/{organization_id}/allocations/{allocation_id}/s3-users", response_model=AllocationOperationOut)
def create_s3_user(
    organization_id: int, allocation_id: int, payload: DelegatedProvision, db: Db, actor: SensitiveActor, response: Response,
):
    return _provision(organization_id, allocation_id, payload, db, actor, S3UserCreate, response)


resource_path = "/{organization_id}/allocations/{allocation_id}/resources/{kind}/{resource_id}"


@router.put(resource_path, response_model=OrganizationResource)
def update_resource(
    organization_id: int, allocation_id: int, kind: NativeResourceKind, resource_id: int,
    payload: DelegatedResourceWrite, db: Db, actor: SensitiveActor,
):
    with organization_route_errors():
        result = OrganizationDelegationService(db, actor.id).update_resource(
            organization_id, allocation_id, kind, resource_id, payload,
        )
        _audit(db, actor, organization_id, "organization_resource_update", allocation_id=allocation_id,
               resource_kind=kind, resource_id=resource_id)
        return result


@router.put(f"{resource_path}/quota", response_model=AllocationOperationOut)
def change_quota(
    organization_id: int, allocation_id: int, kind: NativeResourceKind, resource_id: int,
    payload: AllocationQuotaWrite, db: Db, actor: SensitiveActor, response: Response,
):
    with organization_route_errors():
        OrganizationDelegationService(db, actor.id).allocation(organization_id, allocation_id)
        outcome = StorageAllocationQuotaService(db).change(
            allocation_id=allocation_id, kind=kind, resource_id=resource_id, target_bytes=payload.quota_bytes,
            actor_id=actor.id, request_id=payload.request_id, delegated=True,
        )
        return _operation(db, actor, organization_id, outcome, response)


@router.post(f"{resource_path}/delete", response_model=AllocationOperationOut)
def delete_resource(
    organization_id: int, allocation_id: int, kind: NativeResourceKind, resource_id: int,
    payload: AllocationDeletion, db: Db, actor: SensitiveActor, response: Response,
):
    with organization_route_errors():
        OrganizationDelegationService(db, actor.id).allocation(organization_id, allocation_id)
        outcome = StorageAllocationDeletionService(db).delete(
            allocation_id, kind, resource_id, actor.id, payload.request_id, delegated=True,
        )
        return _operation(db, actor, organization_id, outcome, response)


@router.get(f"{resource_path}/grants", response_model=list[OrganizationWorkspaceGrant])
def list_grants(
    organization_id: int, allocation_id: int, kind: NativeResourceKind, resource_id: int, db: Db, actor: Actor,
):
    with organization_route_errors():
        return OrganizationDelegationService(db, actor.id).grants(organization_id, allocation_id, kind, resource_id)


@router.put(f"{resource_path}/grants/{{principal_kind}}/{{principal_id}}", status_code=status.HTTP_204_NO_CONTENT)
def set_grant(
    organization_id: int, allocation_id: int, kind: NativeResourceKind, resource_id: int,
    principal_kind: OrganizationPrincipalKind, principal_id: int, payload: DelegatedAccountGrant | DelegatedUserGrant,
    db: Db, actor: SensitiveActor,
):
    with organization_route_errors():
        OrganizationDelegationService(db, actor.id).set_grant(
            organization_id, allocation_id, kind, resource_id, principal_kind, principal_id, payload,
        )
        _audit(db, actor, organization_id, "organization_workspace_grant", allocation_id=allocation_id,
               resource_kind=kind, resource_id=resource_id, principal_kind=principal_kind, principal_id=principal_id,
               grant=payload.model_dump())

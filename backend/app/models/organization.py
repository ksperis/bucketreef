# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import ConfigDict, EmailStr, Field, StringConstraints

from app.models.admin_listing import AdminSortableListingRequest
from app.models.base import ApiModel
from app.models.pagination import PaginatedResponse
from app.models.ui_group import UiGroupAvatar
from app.models.user import UserAvatar
from app.utils.account_roles import ManagerAccountRoleValue, PortalAccountRoleValue


OrganizationName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
ByteQuota = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
NativeResourceKind = Literal["account", "s3_user"]
OrganizationPrincipalKind = Literal["user", "group"]


class OrganizationWrite(ApiModel):
    model_config = ConfigDict(extra="forbid")

    name: OrganizationName
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None = None
    is_active: bool = True


class OrganizationSummary(OrganizationWrite):
    model_config = ConfigDict(from_attributes=True)

    id: int


class AdminOrganizationSummary(OrganizationSummary):
    """Provider list row carrying the organization allocation count."""

    allocation_count: int = 0


OrganizationSortBy = Literal["name", "is_active"]


class OrganizationListingRequest(AdminSortableListingRequest):
    sort_by: OrganizationSortBy = "name"


class OrganizationOption(ApiModel):
    id: int
    name: str


class PaginatedOrganizationOptionsResponse(PaginatedResponse):
    items: list[OrganizationOption]


class PaginatedAdminOrganizationsResponse(PaginatedResponse):
    items: list[AdminOrganizationSummary]


class OrganizationResource(ApiModel):
    kind: NativeResourceKind
    id: int
    name: str
    description: str | None
    rgw_identifier: str
    rgw_tenant: str
    quota_bytes: int


class StorageAllocationSummary(ApiModel):
    id: int
    storage_endpoint_id: int
    storage_endpoint_name: str
    capacity_bytes: int
    scope_kind: Literal["zone", "realm"]
    scope_key: str
    assigned_bytes: int
    reserved_bytes: int
    available_bytes: int
    reconciliation_required: bool
    resources: list[OrganizationResource]


class OrganizationPrincipal(ApiModel):
    id: int
    name: str


class OrganizationUserPrincipal(OrganizationPrincipal):
    """Member or administrator UI user with the identity needed by association tables."""

    full_name: str | None = None
    email: str | None = None
    avatar: UserAvatar | None = None


class OrganizationGroupPrincipal(OrganizationPrincipal):
    """Member or administrator UI group with the identity needed by association tables."""

    description: str | None = None
    avatar: UiGroupAvatar | None = None


class OrganizationDetail(OrganizationSummary):
    allocations: list[StorageAllocationSummary]
    users: list[OrganizationUserPrincipal]
    groups: list[OrganizationGroupPrincipal]
    user_admins: list[OrganizationUserPrincipal]
    group_admins: list[OrganizationGroupPrincipal]


class OrganizationMember(OrganizationPrincipal):
    email: str
    full_name: str | None = None
    avatar: UserAvatar | None = None
    is_active: bool
    can_disable: bool


class OrganizationGroup(OrganizationPrincipal):
    description: str | None
    user_ids: list[int]
    membership_editable: bool


class OrganizationActionConfirmation(ApiModel):
    confirmed: Literal[True]


class DelegatedOrganizationDetail(OrganizationSummary):
    allocations: list[StorageAllocationSummary]
    users: list[OrganizationMember]
    groups: list[OrganizationGroup]
    can_provision_accounts: bool
    can_provision_s3_users: bool


class DelegatedGroupWrite(ApiModel):
    name: OrganizationName
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None = None
    user_ids: list[Annotated[int, Field(gt=0)]] | None = None


class DelegatedMemberCreate(ApiModel):
    """Delegated local member creation: the role stays fixed to ``ui_user``.

    The provider remains the only authority for identity reactivation and for
    federated or privileged identities, so the payload cannot carry a role,
    an organization, or any association (ApiModel rejects unknown fields).
    """

    email: EmailStr
    full_name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)] | None = None
    password: str


class DelegatedAccountGrant(ApiModel):
    manager_role: ManagerAccountRoleValue | None
    portal_role: PortalAccountRoleValue | None
    browser_mode: Literal["portal", "personal_iam"] | None


class DelegatedUserGrant(ApiModel):
    manager_access: bool
    browser_mode: Literal["personal_key"] | None


class OrganizationWorkspaceGrant(ApiModel):
    principal_kind: OrganizationPrincipalKind
    principal_id: int
    manager_role: ManagerAccountRoleValue | None = None
    manager_access: bool = False
    portal_role: PortalAccountRoleValue | None = None
    browser_mode: Literal["portal", "personal_iam", "personal_key", "account_root", "shared_key"] | None = None
    provider_managed: bool = False


class OrganizationMemberGrant(ApiModel):
    """Workspace access a delegated member received, directly or through a group."""

    resource_kind: NativeResourceKind
    resource_id: int
    resource_name: str
    manager_role: ManagerAccountRoleValue | None = None
    manager_access: bool = False
    portal_role: PortalAccountRoleValue | None = None
    browser_mode: Literal["portal", "personal_iam", "personal_key", "account_root", "shared_key"] | None = None
    provider_managed: bool = False
    granted_via: Literal["direct", "group"] = "direct"
    group_id: int | None = None
    group_name: str | None = None


class AllocationCapacityWrite(ApiModel):
    model_config = ConfigDict(extra="forbid")

    capacity_bytes: ByteQuota


class AllocationCreate(AllocationCapacityWrite):
    storage_endpoint_id: Annotated[int, Field(gt=0)]


class AttachmentPreview(ApiModel):
    blockers: list[str]
    quota_bytes: int | None = None
    available_bytes: int | None = None


class AllocationMutation(ApiModel):
    model_config = ConfigDict(extra="forbid")

    request_id: UUID


class AllocationAttachment(AllocationMutation):
    expected_quota_bytes: ByteQuota


class AllocationQuotaWrite(AllocationMutation):
    quota_bytes: ByteQuota


class DelegatedProvision(AllocationQuotaWrite):
    name: OrganizationName
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None = None
    email: EmailStr | None = None
    # The delegated s3 user UID stays system-owned (ApiModel rejects a uid);
    # only display-level metadata may come from the delegate payload.
    quota_max_objects: Annotated[int, Field(strict=True, ge=0)] | None = None


class DelegatedResourceWrite(ApiModel):
    name: OrganizationName
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None = None


class AllocationDeletion(AllocationMutation):
    confirmed: Literal[True]


class AllocationOperationOut(ApiModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    resource_id: int | None
    resource_kind: NativeResourceKind
    rgw_identifier: str
    rgw_tenant: str
    action: Literal["attach", "provision", "quota", "delete"]
    state: Literal["reserved", "applying", "uncertain", "confirmed", "failed"]
    target_bytes: int | None
    reserved_bytes: int
    updated_at: datetime

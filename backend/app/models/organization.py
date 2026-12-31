# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import re
from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    BeforeValidator, ConfigDict, EmailStr, Field, PlainSerializer, StringConstraints, WithJsonSchema, model_validator,
)

from app.models.admin_listing import AdminPaginatedListingRequest, AdminSortableListingRequest
from app.models.base import ApiModel, reject_explicit_null_fields
from app.models.pagination import PaginatedResponse
from app.models.ui_group import UiGroupAvatar
from app.models.user import UserAvatar
from app.models.user_invitation import InvitationDetails, InvitationPreferences
from app.models.user_password_reset import PasswordResetDetails
from app.utils.account_roles import ManagerAccountRoleValue, PortalAccountRoleValue


OrganizationName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
NativeResourceKind = Literal["account", "s3_user"]
OrganizationPrincipalKind = Literal["user", "group"]


def _canonical_byte_quantity(value: object) -> object:
    """Normalize the canonical JSON form of a byte quantity: a decimal string.

    Exact integers stay accepted on input; both forms survive JSON without the
    rounding a JavaScript ``number`` would apply above 2**53.
    """
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
        return int(value)
    return value


def _serialize_byte_quantity(value: int) -> str:
    return str(value)


#: Byte quantity carried as an exact decimal string over JSON. Python callers
#: keep working with ``int``; only the serialized API form is a string.
ByteQuantity = Annotated[
    int,
    BeforeValidator(_canonical_byte_quantity),
    PlainSerializer(_serialize_byte_quantity, return_type=str, when_used="json"),
]

#: Positive allocation byte quantity, bounded by the SQL BIGINT column range.
ByteQuota = Annotated[
    int,
    BeforeValidator(_canonical_byte_quantity),
    Field(strict=True, gt=0, le=2**63 - 1),
    PlainSerializer(_serialize_byte_quantity, return_type=str, when_used="json"),
    WithJsonSchema(
        {"anyOf": [{"type": "integer"}, {"type": "string", "pattern": "^[0-9]+$"}]},
        mode="validation",
    ),
]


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
    quota_bytes: ByteQuantity
    email: str | None = None


class StorageAllocationSummary(ApiModel):
    id: int
    storage_endpoint_id: int
    storage_endpoint_name: str
    capacity_bytes: ByteQuantity
    scope_kind: Literal["zone", "realm"]
    scope_key: str
    assigned_bytes: ByteQuantity
    reserved_bytes: ByteQuantity
    available_bytes: ByteQuantity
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
    has_local_password: bool
    can_disable: bool
    can_update: bool
    can_enable: bool
    can_receive_grants: bool
    invitation: InvitationDetails | None = None
    password_reset: PasswordResetDetails | None = None


class OrganizationGroup(OrganizationPrincipal):
    description: str | None
    members: list[OrganizationPrincipal]
    membership_editable: bool


class OrganizationMemberGroup(OrganizationPrincipal):
    membership_editable: bool


class OrganizationActionConfirmation(ApiModel):
    confirmed: Literal[True]


class DelegatedOrganizationDetail(OrganizationSummary):
    allocations: list[StorageAllocationSummary]
    user_count: int
    active_user_count: int
    group_count: int
    membership_count: int
    can_provision_accounts: bool
    can_provision_s3_users: bool


class DelegatedMemberListingRequest(AdminSortableListingRequest):
    """Pagination and search controls for the delegated member inventory."""

    sort_by: Literal["email", "name"] = "email"


class DelegatedGroupListingRequest(AdminPaginatedListingRequest):
    """Pagination and search controls for the delegated group inventory."""

    available_for_member_id: Annotated[int, Field(gt=0)] | None = None


class PaginatedDelegatedMembersResponse(PaginatedResponse):
    items: list[OrganizationMember]


class PaginatedDelegatedGroupsResponse(PaginatedResponse):
    items: list[OrganizationGroup]


class DelegatedGroupWrite(ApiModel):
    name: OrganizationName
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None = None
    user_ids: list[Annotated[int, Field(gt=0)]] | None = None


class DelegatedMemberGroupsUpdate(ApiModel):
    add_group_ids: list[Annotated[int, Field(strict=True, gt=0)]] = Field(default_factory=list)
    remove_group_ids: list[Annotated[int, Field(strict=True, gt=0)]] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_changes(self) -> Self:
        if set(self.add_group_ids).intersection(self.remove_group_ids):
            raise ValueError("A group cannot be added and removed in the same update.")
        return self


class DelegatedMemberIdentity(ApiModel):
    email: EmailStr
    full_name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)] | None = None


class DelegatedMemberCreate(DelegatedMemberIdentity):
    password: str


class DelegatedMemberUpdate(ApiModel):
    """Patch the display name, or correct the sign-in address of an open invitation."""

    full_name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)] | None = None
    email: EmailStr | None = None

    @model_validator(mode="after")
    def reject_null_email(self) -> Self:
        reject_explicit_null_fields(self, ("email",))
        return self


class DelegatedMemberInvite(DelegatedMemberIdentity, InvitationPreferences):
    pass


class DelegatedAccountGrant(ApiModel):
    manager_role: ManagerAccountRoleValue | None
    portal_role: PortalAccountRoleValue | None
    browser_mode: Literal["portal", "personal_iam"] | None


class DelegatedUserGrant(ApiModel):
    manager_access: bool
    browser_mode: Literal["personal_key"] | None


class OrganizationGrantAccess(ApiModel):
    manager_role: ManagerAccountRoleValue | None = None
    manager_access: bool = False
    portal_role: PortalAccountRoleValue | None = None
    browser_mode: Literal["portal", "personal_iam", "personal_key", "account_root", "shared_key"] | None = None
    provider_managed: bool = False


class OrganizationWorkspaceGrant(OrganizationGrantAccess):
    principal_kind: OrganizationPrincipalKind
    principal_id: int
    principal_name: str
    can_receive_grants: bool


class OrganizationResourceGrant(OrganizationGrantAccess):
    resource_kind: NativeResourceKind
    resource_id: int
    resource_name: str


class OrganizationMemberGrant(OrganizationResourceGrant):
    """Workspace access a delegated member received, directly or through a group."""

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
    quota_bytes: ByteQuantity | None = None
    available_bytes: ByteQuantity | None = None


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
    target_bytes: ByteQuantity | None
    reserved_bytes: ByteQuantity
    updated_at: datetime

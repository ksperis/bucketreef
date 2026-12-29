# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from datetime import datetime
from typing import Literal, Optional, Self

from pydantic import Field, model_validator

from app.models.admin_listing import AdminSortableListingRequest
from app.models.base import ApiModel, reject_explicit_null_fields
from app.models.pagination import PaginatedResponse
from app.models.ui_principal_access import (
    ManagerToolAccess,
    UI_PRINCIPAL_ACCESS_FIELD_NAMES,
    UiPrincipalAccessFields,
    UiPrincipalAccessPatchFields,
)
from app.models.user import (
    UiPrincipalCreateStorageAssociationsPayload,
    UiPrincipalStorageAssociationsOut,
    UiPrincipalStorageAssociationsPayload,
    UserSummary,
)

UiGroupAvatarSource = Literal["initials", "preset", "uploaded"]
UiGroupAvatarIcon = Literal["users", "building", "shield", "briefcase", "academic"]
UiGroupSortBy = Literal["name", "created_at", "updated_at"]


class UiGroupListingRequest(AdminSortableListingRequest):
    organization_id: int | None = Field(default=None, gt=0)
    sort_by: UiGroupSortBy = "name"


class UiGroupAvatar(ApiModel):
    source: UiGroupAvatarSource
    initials: str
    icon: Optional[UiGroupAvatarIcon]
    url: Optional[str]
    updated_at: Optional[datetime]


class UiGroupCreate(UiPrincipalAccessFields, UiPrincipalCreateStorageAssociationsPayload):
    name: str
    description: Optional[str] = None
    avatar_source: UiGroupAvatarSource = "initials"
    avatar_icon: Optional[UiGroupAvatarIcon] = None
    user_ids: list[int] = Field(default_factory=list)


class UiGroupUpdate(UiPrincipalAccessPatchFields, UiPrincipalStorageAssociationsPayload):
    name: Optional[str] = None
    description: Optional[str] = None
    avatar_source: Optional[UiGroupAvatarSource] = None
    avatar_icon: Optional[UiGroupAvatarIcon] = None
    user_ids: Optional[list[int]] = None

    @model_validator(mode="after")
    def reject_non_nullable_nulls(self) -> Self:
        reject_explicit_null_fields(
            self,
            (
                "name",
                "avatar_source",
                *UI_PRINCIPAL_ACCESS_FIELD_NAMES,
                "user_ids",
            ),
        )
        return self


class UiGroupSummary(ApiModel):
    id: int
    name: str
    system_key: Optional[str] = None
    description: Optional[str] = None
    avatar: UiGroupAvatar


class UiGroupOut(UiPrincipalAccessFields, UiPrincipalStorageAssociationsOut):
    id: int
    name: str
    system_key: Optional[str]
    description: Optional[str]
    organization_id: Optional[int]
    organization_name: Optional[str]
    avatar: UiGroupAvatar
    user_details: list[UserSummary]
    created_at: Optional[datetime]
    updated_at: Optional[datetime]


class PaginatedUiGroupsResponse(PaginatedResponse):
    items: list[UiGroupOut]


class PaginatedUiGroupSummariesResponse(PaginatedResponse):
    items: list[UiGroupSummary]

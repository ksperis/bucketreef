# Copyright (c) 2025 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from datetime import datetime
from typing import Literal, Optional, Self

from pydantic import EmailStr, Field, field_validator, model_validator

from app.models.account_access import AccountAccessGrant, AccountRoleGrant, ConnectionAccessGrant, S3UserAccessGrant
from app.models.admin_listing import AdminPaginatedListingRequest, AdminSortDir
from app.models.base import ApiModel, reject_explicit_null_fields
from app.models.pagination import PaginatedResponse
from app.core.domain_enums import AccountBrowserMode, S3UserBrowserMode
from app.models.openstack import LinkedOpenStackCloud
from app.models.ui_principal_access import (
    ManagerToolAccess,
    UI_PRINCIPAL_ACCESS_FIELD_NAMES,
    UiPrincipalAccessFields,
    UiPrincipalAccessPatchFields,
)
from app.models.user_invitation import InvitationDetails, InvitationPreferences
from app.utils.account_roles import ManagerAccountRoleValue, PortalAccountRoleValue
from app.utils.identity_provider_ids import normalize_identity_provider_id, normalize_oidc_issuer

UiLanguage = Literal["en", "fr", "de", "zh"]
UiThemePreference = Literal["light", "dark"]
UiRole = Literal["ui_superadmin", "ui_admin", "ui_user", "ui_none"]
UserAvatarPreference = Literal["auto", "uploaded", "gravatar", "initials"]
UserAvatarSource = Literal["uploaded", "provider", "gravatar", "initials"]
AdminUserSortBy = Literal["name", "role", "accounts", "last_login_at"]
MIN_PASSWORD_LENGTH = 12
PASSWORD_POLICY_ERROR = f"Password must be at least {MIN_PASSWORD_LENGTH} characters long"


def validate_password_policy(password: str) -> None:
    value = str(password or "")
    if len(value) < MIN_PASSWORD_LENGTH or not value.strip():
        raise ValueError(PASSWORD_POLICY_ERROR)


class LinkedS3Connection(ApiModel):
    id: int
    name: str


class LinkedS3ConnectionGrant(LinkedS3Connection, ConnectionAccessGrant):
    pass


class LinkedUiGroup(ApiModel):
    id: int
    name: str


class AccountMembership(AccountAccessGrant):
    account_id: int


class S3UserMembership(S3UserAccessGrant):
    s3_user_id: int


class AccountMembershipOut(AccountMembership):
    name: str
    rgw_account_id: str


class S3UserMembershipOut(S3UserMembership):
    name: str


class UiPrincipalStorageAssociationsOut(ApiModel):
    account_links: list[AccountMembershipOut]
    s3_user_links: list[S3UserMembershipOut]
    s3_connection_details: list[LinkedS3ConnectionGrant]
    openstack_cloud_details: list[LinkedOpenStackCloud]


class UiPrincipalStorageAssociationsPayload(ApiModel):
    account_links: Optional[list[AccountMembership]] = None
    s3_user_links: Optional[list[S3UserMembership]] = None
    s3_connection_ids: Optional[list[int]] = None
    browser_s3_connection_ids: Optional[list[int]] = None
    openstack_cloud_ids: Optional[list[int]] = None

    @model_validator(mode="after")
    def reject_null_storage_associations(self) -> Self:
        reject_explicit_null_fields(
            self,
            (
                "account_links",
                "s3_user_links",
                "s3_connection_ids",
                "browser_s3_connection_ids",
                "openstack_cloud_ids",
            ),
        )
        return self


class UiPrincipalCreateStorageAssociationsPayload(UiPrincipalStorageAssociationsPayload):
    account_links: list[AccountMembership] = Field(default_factory=list)
    s3_user_links: list[S3UserMembership] = Field(default_factory=list)
    s3_connection_ids: list[int] = Field(default_factory=list)
    browser_s3_connection_ids: list[int] = Field(default_factory=list)
    openstack_cloud_ids: list[int] = Field(default_factory=list)


class UserAssociationsPayload(UiPrincipalStorageAssociationsPayload):
    group_ids: Optional[list[int]] = None


class UserCreateAssociationsPayload(
    UiPrincipalCreateStorageAssociationsPayload, UserAssociationsPayload
):
    group_ids: list[int] = Field(default_factory=list)


class EffectiveAccountGroupSource(ApiModel):
    group_id: int
    group_name: str
    manager_role: Optional[ManagerAccountRoleValue]
    portal_role: Optional[PortalAccountRoleValue]
    determines_effective_manager_role: bool
    determines_effective_portal_role: bool
    allow_manager_browser_data_access: bool


class EffectiveAccountRoleProvenance(ApiModel):
    direct_manager_role: Optional[ManagerAccountRoleValue]
    direct_portal_role: Optional[PortalAccountRoleValue]
    direct_determines_effective_manager_role: bool
    direct_determines_effective_portal_role: bool
    direct_allow_manager_browser_data_access: bool
    groups: list[EffectiveAccountGroupSource]


class EffectiveAccountMembership(AccountRoleGrant):
    account_id: int
    provenance: EffectiveAccountRoleProvenance

    @model_validator(mode="after")
    def _validate_effective_roles(self) -> "EffectiveAccountMembership":
        if self.manager_role is None and self.portal_role is None:
            raise ValueError("At least one account role is required")
        return self


class EffectiveAccountAssociation(ApiModel):
    """Canonical read projection of one effective account association.

    One entry per account ID merging the Manager/Portal membership axes and
    the persisted Browser grants, with the resource name resolved server-side.
    Authorization decisions and provenance stay in :class:`EffectiveAccountMembership`.
    """

    account_id: int
    name: str
    manager_role: Optional[ManagerAccountRoleValue] = None
    portal_role: Optional[PortalAccountRoleValue] = None
    allow_manager_browser_data_access: bool = False
    browser_mode: Optional[AccountBrowserMode] = None


class EffectiveS3UserAssociation(ApiModel):
    """Canonical read projection of one effective S3 user association."""

    id: int
    name: str
    manager_access: bool = False
    allow_manager_browser_data_access: bool = False
    browser_mode: Optional[S3UserBrowserMode] = None


class EffectiveS3ConnectionAssociation(ApiModel):
    """Canonical read projection of one effective S3 connection association.

    Only shared connections are projected: private connection identifiers
    never appear in Admin listing views.
    """

    id: int
    name: str
    manager_access: bool = False
    browser_access: bool = False


class UserCreateAccessPayload(UiPrincipalAccessFields, UserCreateAssociationsPayload):
    role: UiRole


class UiPreferences(ApiModel):
    theme: Optional[UiThemePreference] = None
    selected_portal_account_id: Optional[str] = None

    @field_validator("selected_portal_account_id")
    @classmethod
    def normalize_selected_portal_account_id(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = str(value).strip()
        return cleaned or None


class UserAvatar(ApiModel):
    preference: UserAvatarPreference
    source: UserAvatarSource
    url: Optional[str]
    initials: str
    updated_at: Optional[datetime]


class UserRoleIdentity(ApiModel):
    id: int
    email: str
    full_name: Optional[str]
    role: UiRole


class UserSummary(UserRoleIdentity):
    email: EmailStr
    avatar: Optional[UserAvatar]


class UserAssociationDetail(ApiModel):
    id: int
    email: str
    full_name: Optional[str]
    avatar: Optional[UserAvatar]


class UserCreateIdentity(UserCreateAccessPayload):
    email: EmailStr
    full_name: Optional[str] = None


class UserCreate(UserCreateIdentity):
    password: str


class UserInvitationCreate(UserCreateIdentity, InvitationPreferences):
    # "local" stages an inactive account awaiting activation; "oidc" creates an
    # active account with a pre-possession identity and a welcome message.
    identity_source: Literal["local", "oidc"] = "local"
    oidc_provider_id: Optional[str] = Field(default=None, min_length=1, max_length=255)
    oidc_issuer: Optional[str] = Field(default=None, min_length=1, max_length=2048)
    oidc_subject: Optional[str] = Field(default=None, min_length=1, max_length=2048)

    @field_validator("oidc_provider_id", mode="before")
    @classmethod
    def normalize_oidc_provider_id(cls, value: object) -> Optional[str]:
        return None if value is None else normalize_identity_provider_id(value)

    @field_validator("oidc_subject", mode="before")
    @classmethod
    def normalize_oidc_subject(cls, value: object) -> Optional[str]:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("OIDC subject must be a string")
        return value.strip() or None

    @model_validator(mode="after")
    def validate_identity_source(self) -> Self:
        if self.identity_source == "local":
            if self.oidc_provider_id or self.oidc_issuer or self.oidc_subject:
                raise ValueError("OIDC identity fields are only valid for oidc invitations")
            return self
        missing = [
            name
            for name, value in (
                ("oidc_provider_id", self.oidc_provider_id),
                ("oidc_issuer", self.oidc_issuer),
                ("oidc_subject", self.oidc_subject),
            )
            if not value
        ]
        if missing:
            raise ValueError("oidc invitations require oidc_provider_id, oidc_issuer and oidc_subject")
        self.oidc_issuer = normalize_oidc_issuer(self.oidc_issuer)
        return self


class UserProfilePreferencesUpdate(ApiModel):
    avatar_preference: Optional[UserAvatarPreference] = None
    ui_language: Optional[UiLanguage] = None
    quota_alerts_enabled: Optional[bool] = None
    quota_alerts_global_watch: Optional[bool] = None

    @model_validator(mode="after")
    def reject_non_nullable_profile_nulls(self) -> Self:
        reject_explicit_null_fields(
            self,
            (
                "avatar_preference",
                "quota_alerts_enabled",
                "quota_alerts_global_watch",
            ),
        )
        return self


class UserUpdate(
    UiPrincipalAccessPatchFields,
    UserProfilePreferencesUpdate,
    UserAssociationsPayload,
):
    email: Optional[EmailStr] = None
    full_name: Optional[str] = None
    password: Optional[str] = None
    role: Optional[UiRole] = None
    is_active: Optional[bool] = None

    @model_validator(mode="after")
    def reject_non_nullable_nulls(self) -> Self:
        reject_explicit_null_fields(
            self,
            (
                "email",
                "password",
                "role",
                "is_active",
                *UI_PRINCIPAL_ACCESS_FIELD_NAMES,
                "group_ids",
            ),
        )
        return self


class UserSelfUpdate(UserProfilePreferencesUpdate):
    full_name: Optional[str] = None
    ui_preferences: Optional[UiPreferences] = None
    current_password: Optional[str] = None
    new_password: Optional[str] = None

    @model_validator(mode="after")
    def reject_non_nullable_nulls(self) -> Self:
        reject_explicit_null_fields(
            self,
            (
                "ui_preferences",
                "current_password",
                "new_password",
            ),
        )
        return self


class EffectiveUserAccess(UiPrincipalAccessFields, ApiModel):
    group_can_access_ceph_admin: bool
    group_can_access_storage_ops: bool
    group_can_create_manual_private_connections: bool
    group_allow_multisite_endpoint_switching: bool
    group_browser_advanced_features_enabled: bool
    has_owned_private_connections: bool
    group_manager_tool_access: ManagerToolAccess
    account_links: list[EffectiveAccountMembership]
    account_associations: list[EffectiveAccountAssociation]
    s3_user_associations: list[EffectiveS3UserAssociation]
    s3_connection_associations: list[EffectiveS3ConnectionAssociation]


class UserOut(UiPrincipalAccessFields, UiPrincipalStorageAssociationsOut):
    id: int
    email: str
    full_name: Optional[str]
    picture_url: Optional[str]
    avatar: UserAvatar
    has_local_password: bool
    is_active: bool
    is_admin: bool
    role: UiRole
    organization_id: Optional[int]
    organization_name: Optional[str]
    ui_language: Optional[UiLanguage]
    quota_alerts_enabled: bool
    quota_alerts_global_watch: bool
    ui_preferences: UiPreferences
    group_details: list[LinkedUiGroup]
    effective_access: EffectiveUserAccess
    last_login_at: Optional[datetime]
    invitation: InvitationDetails | None = None


class PaginatedUsersResponse(PaginatedResponse):
    items: list[UserOut]


class AdminUserListingRequest(AdminPaginatedListingRequest):
    organization_id: int | None = Field(default=None, gt=0)
    sort_by: AdminUserSortBy = "name"
    sort_dir: AdminSortDir = "asc"


class PaginatedUserSummariesResponse(PaginatedResponse):
    items: list[UserSummary]

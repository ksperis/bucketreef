# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Organization-scoped administration through the existing UI and RGW domains."""
from __future__ import annotations

from uuid import UUID

from sqlalchemy import null, or_, select
from sqlalchemy.orm import Session

from app.core.db_transactions import run_replayable_db_unit
from app.core.domain_enums import ALLOCATION_PENDING_STATES, UserRole
from app.core.domain_errors import ResourceConflictError, ResourceNotFoundError
from app.core.security import get_password_hash
from app.db import (
    Organization, S3Account, S3User, StorageAllocation, StorageAllocationOperation, UiGroup,
    UiGroupOrganizationAdminGrant, UiGroupS3Account, UiGroupS3User, User, UserS3Account, UserS3User, UserUiGroup,
)
from app.models.account_access import AccountAccessGrant, S3UserAccessGrant
from app.models.organization import (
    DelegatedAccountGrant, DelegatedGroupWrite, DelegatedMemberCreate, DelegatedMemberInvite, DelegatedOrganizationDetail,
    DelegatedResourceWrite, DelegatedUserGrant, NativeResourceKind, OrganizationGroup, OrganizationMember,
    OrganizationMemberGrant, OrganizationPrincipalKind, OrganizationResource, OrganizationSummary,
    OrganizationWorkspaceGrant, StorageAllocationSummary,
)
from app.models.ui_group import UiGroupCreate, UiGroupUpdate
from app.models.ui_principal_access import ManagerToolAccess, UI_PRINCIPAL_BOOLEAN_ACCESS_FIELD_NAMES
from app.models.user import UserCreateIdentity, UserUpdate, validate_password_policy
from app.models.user_invitation import InvitationDetails
from app.services.app_settings_service import load_app_settings_for_db
from app.services.association_sync import update_workspace_access_link
from app.services.effective_access_service import EffectiveAccessService, standalone_browser_enabled
from app.services.organization_scope import native_resource_in_scope
from app.services.personal_key_service import PersonalKeyService, capture_personal_keys, stage_personal_key_revocations
from app.services.portal_role_sync import (
    acquire_portal_role_write_transaction, capture_effective_portal_roles, commit_portal_role_changes,
    require_portal_for_promotion,
)
from app.services.s3_account_repository import S3AccountRepository
from app.services.storage_allocation_queries import allocation_resource_summary, get_allocation_summary, list_allocation_summaries
from app.services.ui_groups_service import UiGroupsService
from app.services.asset_service import AssetService
from app.services.user_update_service import UserUpdateService
from app.services.user_provisioning_service import UserProvisioningService
from app.services.user_invitation_service import UserInvitationService
from app.utils.normalize import normalize_optional_email
from app.services.user_invitation_state import invitation_details
from app.utils.account_roles import portal_account_role_rank
from app.utils.rgw_identifiers import validate_rgw_account_name


_RESOURCES = {"account": S3Account, "s3_user": S3User}
_LINKS = {
    ("account", "user"): (UserS3Account, "account_id", "user_id"),
    ("account", "group"): (UiGroupS3Account, "account_id", "group_id"),
    ("s3_user", "user"): (UserS3User, "s3_user_id", "user_id"),
    ("s3_user", "group"): (UiGroupS3User, "s3_user_id", "group_id"),
}
_PROTECTED_BROWSERS = ("account_root", "shared_key")


def _protected_grant(row) -> bool:
    return bool(row and (row.allow_manager_browser_data_access or row.browser_mode in _PROTECTED_BROWSERS))


def _workspace_grant_fields(row) -> dict:
    return {
        "manager_role": getattr(row, "manager_role", None),
        "manager_access": getattr(row, "manager_access", False),
        "portal_role": getattr(row, "portal_role", None),
        "browser_mode": row.browser_mode,
        "provider_managed": _protected_grant(row),
    }


def _member_identity(payload: DelegatedMemberCreate | DelegatedMemberInvite) -> UserCreateIdentity:
    return UserCreateIdentity(
        email=payload.email, full_name=payload.full_name, role=UserRole.UI_USER,
        manager_tool_access=ManagerToolAccess(),
        **dict.fromkeys(UI_PRINCIPAL_BOOLEAN_ACCESS_FIELD_NAMES, False),
    )


class OrganizationDelegationService:
    def __init__(self, db: Session, actor_id: int) -> None:
        self.db = db
        self.actor_id = actor_id

    def _actor(self) -> User:
        actor = self.db.get(User, self.actor_id, populate_existing=True)
        if actor is None or not actor.is_active:
            raise ResourceNotFoundError("Organization not found.")
        return actor

    def list(self) -> list[OrganizationSummary]:
        organization_ids = EffectiveAccessService(self.db).organization_admin_ids(self._actor())
        return [
            OrganizationSummary.model_validate(organization)
            for organization in self.db.scalars(select(Organization).where(
                Organization.id.in_(organization_ids),
            ).order_by(Organization.name, Organization.id))
        ]

    def organization(self, organization_id: int, *, locked: bool = False) -> Organization:
        organization = self.db.get(Organization, organization_id, populate_existing=True, with_for_update=locked)
        if organization is None or organization_id not in EffectiveAccessService(self.db).organization_admin_ids(self._actor()):
            raise ResourceNotFoundError("Organization not found.")
        return organization

    def detail(self, organization_id: int) -> DelegatedOrganizationDetail:
        organization = self.organization(organization_id)
        settings = load_app_settings_for_db(self.db).general
        users = list(self.db.scalars(select(User).where(User.organization_id == organization_id).order_by(User.email, User.id)))
        invitations = invitation_details(self.db, users)
        groups = self.db.scalars(select(UiGroup).where(
            UiGroup.organization_id == organization_id, UiGroup.system_key.is_(None),
        ).order_by(UiGroup.name, UiGroup.id))
        return DelegatedOrganizationDetail(
            **OrganizationSummary.model_validate(organization).model_dump(),
            allocations=list_allocation_summaries(self.db, organization_id),
            users=[self._member_out(user, organization_id, invitations.get(user.id)) for user in users],
            groups=[self._group_out(group, organization_id) for group in groups],
            can_provision_accounts=settings.managed_rgw_accounts_enabled,
            can_provision_s3_users=settings.managed_rgw_users_enabled,
        )

    def allocation_summaries(self, organization_id: int, allocation_id: int | None) -> list[StorageAllocationSummary]:
        self.organization(organization_id)
        if allocation_id is not None:
            return [get_allocation_summary(self.db, organization_id, allocation_id)]
        return list_allocation_summaries(self.db, organization_id)

    def allocation(self, organization_id: int, allocation_id: int) -> StorageAllocation:
        self.organization(organization_id)
        allocation = self.db.get(StorageAllocation, allocation_id, populate_existing=True)
        if allocation is None or allocation.organization_id != organization_id:
            raise ResourceNotFoundError("Storage allocation not found.")
        return allocation

    def operation(self, organization_id: int, allocation_id: int, operation_id: UUID) -> StorageAllocationOperation:
        self.allocation(organization_id, allocation_id)
        operation = self.db.scalar(select(StorageAllocationOperation).where(
            StorageAllocationOperation.id == str(operation_id),
            StorageAllocationOperation.allocation_id == allocation_id,
            StorageAllocationOperation.requested_by_user_id == self.actor_id,
            StorageAllocationOperation.delegated.is_(True),
        ))
        if operation is None:
            raise ResourceNotFoundError("Allocation operation not found.")
        return operation

    def _principal(self, organization_id: int, kind: OrganizationPrincipalKind, principal_id: int):
        model = User if kind == "user" else UiGroup
        row = self.db.get(model, principal_id, populate_existing=True)
        if row is None or row.organization_id != organization_id or (kind == "group" and row.system_key is not None):
            raise ResourceNotFoundError("UI principal not found.")
        return row

    def resource(self, organization_id: int, allocation_id: int, kind: NativeResourceKind, resource_id: int, *, locked=False):
        model = _RESOURCES[kind]
        statement = select(model).where(
            model.id == resource_id, model.storage_allocation_id == allocation_id,
            native_resource_in_scope(model, organization_id),
        ).execution_options(populate_existing=True)
        if locked:
            statement = statement.with_for_update(of=model)
        resource = self.db.scalar(statement)
        if resource is None:
            raise ResourceNotFoundError("Storage resource not found.")
        return resource

    def _ensure_no_pending_deletion(self, allocation_id: int, kind: NativeResourceKind, resource_id: int) -> None:
        operation = self.db.scalar(select(StorageAllocationOperation.id).where(
            StorageAllocationOperation.allocation_id == allocation_id, StorageAllocationOperation.resource_kind == kind,
            StorageAllocationOperation.resource_id == resource_id, StorageAllocationOperation.action == "delete",
            StorageAllocationOperation.state.in_(ALLOCATION_PENDING_STATES),
        ).limit(1))
        if operation is not None:
            raise ResourceConflictError("Deletion is pending for this resource.")

    def update_resource(
        self, organization_id: int, allocation_id: int, kind: NativeResourceKind, resource_id: int,
        payload: DelegatedResourceWrite,
    ) -> OrganizationResource:
        def persist(db: Session) -> OrganizationResource:
            service = OrganizationDelegationService(db, self.actor_id)
            service.organization(organization_id, locked=True)
            resource = service.resource(organization_id, allocation_id, kind, resource_id, locked=True)
            service._ensure_no_pending_deletion(allocation_id, kind, resource_id)
            if isinstance(resource, S3Account):
                validate_rgw_account_name(payload.name)
                S3AccountRepository(db).ensure_name_available(
                    storage_endpoint_id=resource.storage_endpoint_id, rgw_tenant=resource.rgw_tenant,
                    name=payload.name, exclude_account_id=resource.id, error_message="Account name is unavailable.",
                )
            resource.name = payload.name
            resource.description = payload.description
            return allocation_resource_summary(resource)

        return run_replayable_db_unit(self.db, persist)

    def _group_protected(self, group_id: int) -> bool:
        admin_grant = select(UiGroupOrganizationAdminGrant.group_id).where(
            UiGroupOrganizationAdminGrant.group_id == group_id,
        )
        return bool(self.db.scalar(select(or_(
            admin_grant.exists(),
            select(UiGroupS3Account.id).where(UiGroupS3Account.group_id == group_id, or_(
                UiGroupS3Account.allow_manager_browser_data_access.is_(True),
                UiGroupS3Account.browser_mode == "account_root",
            )).exists(),
            select(UiGroupS3User.id).where(UiGroupS3User.group_id == group_id, or_(
                UiGroupS3User.allow_manager_browser_data_access.is_(True),
                UiGroupS3User.browser_mode == "shared_key",
            )).exists(),
        ))))

    def _group_member_ids(self, group_id: int, organization_id: int) -> list[int]:
        return list(self.db.scalars(select(UserUiGroup.user_id).join(User).where(
            UserUiGroup.group_id == group_id, User.organization_id == organization_id,
        ).order_by(UserUiGroup.user_id)))

    def _group_out(self, group: UiGroup, organization_id: int) -> OrganizationGroup:
        return OrganizationGroup(
            id=group.id, name=group.name, description=group.description,
            user_ids=self._group_member_ids(group.id, organization_id), membership_editable=not self._group_protected(group.id),
        )

    def save_group(self, organization_id: int, payload: DelegatedGroupWrite, group_id: int | None = None) -> OrganizationGroup:
        self.organization(organization_id)
        if group_id is not None:
            self._principal(organization_id, "group", group_id)

        def authorize(group: UiGroup | None) -> None:
            self.organization(organization_id, locked=True)
            if group is not None:
                self.db.refresh(group, with_for_update={"of": UiGroup})
            if group is not None and (group.organization_id != organization_id or group.system_key is not None):
                raise ResourceNotFoundError("UI group not found.")
            if payload.user_ids is None:
                return
            if group is not None and self._group_protected(group.id):
                raise ResourceConflictError("The provider manages membership of this group.")
            for user_id in set(payload.user_ids):
                self._principal(organization_id, "user", user_id)

        service = UiGroupsService(self.db)
        fields = payload.model_dump(exclude_none=True)
        if group_id is None:
            access = {key: False for key in UI_PRINCIPAL_BOOLEAN_ACCESS_FIELD_NAMES}
            group = service.create_group(
                UiGroupCreate(**fields, **access, manager_tool_access=ManagerToolAccess()),
                organization_id=organization_id, authorize=authorize,
            )
        else:
            fields["description"] = payload.description
            group = service.update_group(group_id, UiGroupUpdate(**fields), authorize=authorize)
        return self._group_out(group, organization_id)

    def delete_group(self, organization_id: int, group_id: int) -> None:
        self.organization(organization_id)
        self._principal(organization_id, "group", group_id)

        def authorize(group: UiGroup) -> None:
            self.organization(organization_id, locked=True)
            self.db.refresh(group, with_for_update={"of": UiGroup})
            if group.organization_id != organization_id:
                raise ResourceNotFoundError("UI group not found.")
            if self._group_protected(group.id):
                raise ResourceConflictError("The provider manages this group.")

        UiGroupsService(self.db).delete_group(group_id, authorize=authorize)

    def _provider_manages_member(self, member: User, organization_id: int) -> bool:
        return member.id == self.actor_id or organization_id in EffectiveAccessService(self.db).organization_admin_ids(member)

    def _can_manage_invitation(self, user: User, organization_id: int) -> bool:
        return (
            user.role == UserRole.UI_USER and user.id != self.actor_id
            and organization_id not in EffectiveAccessService(self.db).configured_organization_admin_ids(user)
        )

    def _member_out(
        self, user: User, organization_id: int, invitation: InvitationDetails | None = None,
    ) -> OrganizationMember:
        if invitation and invitation.can_revoke and not self._can_manage_invitation(user, organization_id):
            invitation = invitation.model_copy(update={"can_resend": False, "can_revoke": False})
        return OrganizationMember(
            id=user.id, name=user.full_name or user.email, email=user.email, full_name=user.full_name,
            avatar=AssetService(self.db).user_avatar_descriptor(user), is_active=user.is_active,
            can_disable=user.is_active and user.role in (UserRole.UI_USER, UserRole.UI_NONE)
            and not self._provider_manages_member(user, organization_id),
            invitation=invitation,
        )

    def _active_organization(self, organization_id: int, *, locked: bool = False) -> Organization:
        organization = self.organization(organization_id, locked=locked)
        if not organization.is_active:
            raise ResourceConflictError("The organization is inactive.")
        return organization

    def create_member(self, organization_id: int, payload: DelegatedMemberCreate) -> OrganizationMember:
        """Create a local ``ui_user`` member owned by the delegated organization.

        The delegate chooses the identity and the initial password only: the
        role is fixed, the organization comes from the delegated scope, and no
        group or workspace association is applied. Email uniqueness stays
        global so a delegate can never claim an existing platform identity.
        """
        self._active_organization(organization_id)
        validate_password_policy(payload.password)
        password_hash = get_password_hash(payload.password)
        identity = _member_identity(payload)

        def persist(db: Session) -> OrganizationMember:
            service = OrganizationDelegationService(db, self.actor_id)
            service._active_organization(organization_id, locked=True)
            if db.scalar(
                select(User.id).where(User.email == normalize_optional_email(payload.email))
            ) is not None:
                raise ValueError("User already exists")
            user = UserProvisioningService(db).stage_local_user(
                identity, password_hash=password_hash, organization_id=organization_id,
            )
            return service._member_out(user, organization_id)

        return run_replayable_db_unit(self.db, persist)

    def invite_member(self, organization_id: int, payload: DelegatedMemberInvite) -> OrganizationMember:
        def authorize(db: Session) -> Organization:
            return OrganizationDelegationService(db, self.actor_id)._active_organization(organization_id, locked=True)

        user_id = UserInvitationService(self.db).create(
            _member_identity(payload), language=payload.language, actor_id=self.actor_id, authorize=authorize,
        )
        return self._invited_member_out(organization_id, user_id)

    def change_member_invitation(
        self, organization_id: int, user_id: int, *, revoke: bool,
    ) -> OrganizationMember:
        self.organization(organization_id)

        def authorize(db: Session, user: User) -> None:
            service = OrganizationDelegationService(db, self.actor_id)
            service.organization(organization_id)
            if not service._can_manage_invitation(user, organization_id):
                raise ResourceConflictError("The provider manages invitations for this UI user.")

        invitations = UserInvitationService(self.db)
        change = invitations.revoke if revoke else invitations.resend
        change(user_id, actor_id=self.actor_id, authorize=authorize, organization_id=organization_id)
        return self._invited_member_out(organization_id, user_id)

    def _invited_member_out(self, organization_id: int, user_id: int) -> OrganizationMember:
        self.organization(organization_id)
        user = self._principal(organization_id, "user", user_id)
        return self._member_out(user, organization_id, invitation_details(self.db, [user]).get(user_id))

    def disable_member(self, organization_id: int, user_id: int) -> OrganizationMember:
        self.organization(organization_id)
        self._principal(organization_id, "user", user_id)

        def authorize(member: User) -> None:
            self.organization(organization_id, locked=True)
            self.db.refresh(member, with_for_update={"of": User})
            if member.organization_id != organization_id or member.role not in (UserRole.UI_USER, UserRole.UI_NONE):
                raise ResourceNotFoundError("UI user not found.")
            if self._provider_manages_member(member, organization_id):
                raise ResourceConflictError("The provider manages the status of organization administrators.")

        member = UserUpdateService(self.db).update_user(user_id, UserUpdate(is_active=False), authorize=authorize)
        return self._member_out(member, organization_id)

    def grants(self, organization_id: int, allocation_id: int, kind: NativeResourceKind, resource_id: int):
        self.allocation(organization_id, allocation_id)
        self.resource(organization_id, allocation_id, kind, resource_id)
        grants = []
        for principal_kind, principal_model in (("user", User), ("group", UiGroup)):
            model, target_key, owner_key = _LINKS[(kind, principal_kind)]
            owner = getattr(model, owner_key)
            statement = select(model).join(principal_model, principal_model.id == owner).where(
                getattr(model, target_key) == resource_id, principal_model.organization_id == organization_id,
            ).order_by(owner)
            if principal_kind == "group":
                statement = statement.where(UiGroup.system_key.is_(None))
            for row in self.db.scalars(statement):
                grants.append(OrganizationWorkspaceGrant(
                    principal_kind=principal_kind, principal_id=getattr(row, owner_key),
                    **_workspace_grant_fields(row),
                ))
        return grants

    def member_grants(self, organization_id: int, user_id: int) -> list[OrganizationMemberGrant]:
        self.organization(organization_id)
        self._principal(organization_id, "user", user_id)
        grants: list[OrganizationMemberGrant] = []
        for (kind, principal_kind), (link, target_key, owner_key) in _LINKS.items():
            resource = _RESOURCES[kind]
            owner_id = getattr(link, owner_key)
            statement = (
                select(link, resource.id, resource.name)
                .join(resource, resource.id == getattr(link, target_key))
                .where(native_resource_in_scope(resource, organization_id))
                .order_by(resource.id, link.id)
            )
            if principal_kind == "group":
                granted_via = "group"
                statement = (
                    statement.add_columns(UiGroup.id, UiGroup.name)
                    .join(UiGroup, UiGroup.id == owner_id)
                    .join(UserUiGroup, UserUiGroup.group_id == UiGroup.id)
                    .where(
                        UserUiGroup.user_id == user_id,
                        UiGroup.organization_id == organization_id,
                        UiGroup.system_key.is_(None),
                    )
                )
            else:
                granted_via = "direct"
                statement = statement.add_columns(null(), null()).where(owner_id == user_id)

            for row, resource_id, resource_name, group_id, group_name in self.db.execute(statement):
                grants.append(OrganizationMemberGrant(
                    resource_kind=kind, resource_id=resource_id, resource_name=resource_name,
                    granted_via=granted_via, group_id=group_id, group_name=group_name,
                    **_workspace_grant_fields(row),
                ))
        return grants

    def set_grant(
        self, organization_id: int, allocation_id: int, kind: NativeResourceKind, resource_id: int,
        principal_kind: OrganizationPrincipalKind, principal_id: int, payload: DelegatedAccountGrant | DelegatedUserGrant,
    ) -> None:
        if (kind == "account") != isinstance(payload, DelegatedAccountGrant):
            raise ValueError("The workspace grant does not match the resource type.")
        acquire_portal_role_write_transaction(self.db)
        self.organization(organization_id, locked=True)
        self.resource(organization_id, allocation_id, kind, resource_id, locked=True)
        self._ensure_no_pending_deletion(allocation_id, kind, resource_id)
        principal = self._principal(organization_id, principal_kind, principal_id)
        model, target_key, owner_key = _LINKS[(kind, principal_kind)]
        row = self.db.scalar(select(model).where(
            getattr(model, target_key) == resource_id, getattr(model, owner_key) == principal_id,
        ).with_for_update(of=model))
        if _protected_grant(row):
            raise ResourceConflictError("The provider manages this workspace grant.")

        general = load_app_settings_for_db(self.db).general
        manager = payload.manager_role if isinstance(payload, DelegatedAccountGrant) else payload.manager_access
        if manager and not general.manager_enabled:
            raise ResourceConflictError("Manager is disabled.")
        if payload.browser_mode and not standalone_browser_enabled(general):
            raise ResourceConflictError("Browser is disabled.")
        if payload.browser_mode == "portal" and not general.portal_enabled:
            raise ResourceConflictError("Portal is disabled.")
        access_present = any(payload.model_dump().values())
        if isinstance(principal, User) and access_present and (principal.role != UserRole.UI_USER or not principal.is_active):
            raise ResourceConflictError("Only active UI users can receive delegated workspace access.")
        user_ids = [principal_id] if principal_kind == "user" else self._group_member_ids(principal_id, organization_id)
        account_ids = [resource_id] if kind == "account" else []
        before_roles = capture_effective_portal_roles(self.db, user_ids=user_ids, account_ids=account_ids)
        before_keys = capture_personal_keys(self.db, resource=(kind, resource_id))
        if access_present:
            if isinstance(payload, DelegatedAccountGrant):
                if portal_account_role_rank(payload.portal_role) > portal_account_role_rank(row.portal_role if row else None):
                    require_portal_for_promotion(self.db)
                grant = AccountAccessGrant(**payload.model_dump(), allow_manager_browser_data_access=False)
            else:
                grant = S3UserAccessGrant(**payload.model_dump(), allow_manager_browser_data_access=False)
            if row is None:
                row = model(**{target_key: resource_id, owner_key: principal_id})
                self.db.add(row)
            update_workspace_access_link(row, grant)
        elif row is not None:
            self.db.delete(row)
        self.db.flush()
        retire = stage_personal_key_revocations(self.db, before_keys)
        commit_portal_role_changes(self.db, before=before_roles, user_ids=user_ids, account_ids=account_ids)
        PersonalKeyService(self.db).finish(retire)

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Organization-scoped administration through the existing UI and RGW domains."""
from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import func, null, or_, select
from sqlalchemy.orm import Session, load_only

from app.core.db_transactions import run_replayable_db_unit
from app.core.domain_enums import ALLOCATION_PENDING_STATES, UserRole
from app.core.domain_errors import ResourceConflictError, ResourceNotFoundError
from app.core.security import get_password_hash
from app.db import (
    AuditLog, ExternalIdentity, Organization, S3Account, S3User, StorageAllocation, StorageAllocationOperation, UiGroup,
    UiGroupOrganizationAdminGrant, UiGroupS3Account, UiGroupS3User, User,
    UserOrganizationAdminGrant, UserS3Account, UserS3User, UserUiGroup,
)
from app.models.account_access import AccountAccessGrant, S3UserAccessGrant
from app.models.organization import (
    DelegatedAccountGrant, DelegatedGroupListingRequest, DelegatedGroupWrite, DelegatedMemberCreate,
    DelegatedMemberGroupsUpdate, DelegatedMemberInvite, DelegatedMemberListingRequest, DelegatedMemberUpdate,
    DelegatedOrganizationDetail, DelegatedResourceWrite, DelegatedUserGrant, NativeResourceKind,
    OrganizationGroup, OrganizationMember, OrganizationMemberGrant, OrganizationMemberGroup,
    OrganizationPrincipal, OrganizationPrincipalKind, OrganizationResource,
    OrganizationResourceGrant, OrganizationSummary, OrganizationWorkspaceGrant,
    PaginatedDelegatedGroupsResponse, PaginatedDelegatedMembersResponse, StorageAllocationSummary,
)
from app.models.ui_group import UiGroupCreate, UiGroupUpdate
from app.models.ui_principal_access import ManagerToolAccess, UI_PRINCIPAL_BOOLEAN_ACCESS_FIELD_NAMES
from app.models.user import UserCreateIdentity, UserUpdate, validate_password_policy
from app.services.app_settings_service import load_app_settings_for_db
from app.services.association_sync import update_workspace_access_link
from app.services.audit_service import AuditService
from app.services.effective_access_service import EffectiveAccessService, standalone_browser_enabled
from app.services.manager_tool_access import MANAGER_TOOL_ROLES
from app.services.organization_scope import native_resource_in_scope
from app.services.personal_key_service import PersonalKeyService, capture_personal_keys, stage_personal_key_revocations
from app.services.portal_role_sync import (
    acquire_portal_role_write_transaction, capture_effective_portal_roles, commit_portal_role_changes,
    require_portal_for_promotion,
)
from app.services.s3_account_repository import S3AccountRepository
from app.services.sqlalchemy_pagination import paginate_scalars
from app.services.storage_allocation_queries import allocation_resource_summary, get_allocation_summary, list_allocation_summaries
from app.services.ui_groups_service import UiGroupsService
from app.services.asset_service import AssetService
from app.services.user_associations_service import UserAssociationsService
from app.services.user_update_service import UserUpdateService
from app.services.user_provisioning_service import UserProvisioningService
from app.services.user_invitation_service import UserInvitationService
from app.services.user_password_reset_service import UserPasswordResetService
from app.utils.name_ordering import name_order_by
from app.utils.normalize import normalize_optional_email
from app.services.user_invitation_state import has_external_identity, invitation_details
from app.services.user_password_reset_state import password_reset_details
from app.utils.account_roles import portal_account_role_rank
from app.utils.rgw_identifiers import validate_rgw_account_name
from app.utils.sql_search import text_search_predicate


_RESOURCES = {"account": S3Account, "s3_user": S3User}
_LINKS = {
    ("account", "user"): (UserS3Account, "account_id", "user_id"),
    ("account", "group"): (UiGroupS3Account, "account_id", "group_id"),
    ("s3_user", "user"): (UserS3User, "s3_user_id", "user_id"),
    ("s3_user", "group"): (UiGroupS3User, "s3_user_id", "group_id"),
}
_PROTECTED_BROWSERS = ("account_root", "shared_key")
_DELEGATED_DISABLE_ACTION = "organization_member_disable"
_MEMBER_ROLES = (UserRole.UI_USER, UserRole.UI_NONE)


def _protected_grant(row) -> bool:
    return bool(row and (row.allow_manager_browser_data_access or row.browser_mode in _PROTECTED_BROWSERS))


def _can_receive_workspace_grants(user: User) -> bool:
    return user.is_active and user.role == UserRole.UI_USER


def _protected_group_membership():
    return or_(
        select(UiGroupOrganizationAdminGrant.group_id).where(
            UiGroupOrganizationAdminGrant.group_id == UiGroup.id,
        ).exists(),
        select(UiGroupS3Account.id).where(UiGroupS3Account.group_id == UiGroup.id, or_(
            UiGroupS3Account.allow_manager_browser_data_access.is_(True),
            UiGroupS3Account.browser_mode == "account_root",
        )).exists(),
        select(UiGroupS3User.id).where(UiGroupS3User.group_id == UiGroup.id, or_(
            UiGroupS3User.allow_manager_browser_data_access.is_(True),
            UiGroupS3User.browser_mode == "shared_key",
        )).exists(),
    )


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
        user_count, active_user_count = self.db.execute(
            select(func.count(User.id), func.count().filter(User.is_active.is_(True)))
            .where(User.organization_id == organization_id)
        ).one()
        group_count = int(self.db.scalar(
            select(func.count(UiGroup.id)).where(
                UiGroup.organization_id == organization_id, UiGroup.system_key.is_(None),
            )
        ) or 0)
        membership_count = int(self.db.scalar(
            select(func.count()).select_from(
                select(UserUiGroup.id)
                .join(User, User.id == UserUiGroup.user_id)
                .join(UiGroup, UiGroup.id == UserUiGroup.group_id)
                .where(
                    User.organization_id == organization_id,
                    UiGroup.organization_id == organization_id,
                    UiGroup.system_key.is_(None),
                )
                .subquery()
            )
        ) or 0)
        return DelegatedOrganizationDetail(
            **OrganizationSummary.model_validate(organization).model_dump(),
            allocations=list_allocation_summaries(self.db, organization_id),
            user_count=int(user_count),
            active_user_count=int(active_user_count),
            group_count=group_count,
            membership_count=membership_count,
            can_provision_accounts=settings.managed_rgw_accounts_enabled,
            can_provision_s3_users=settings.managed_rgw_users_enabled,
        )

    def members(
        self, organization_id: int, request: DelegatedMemberListingRequest,
    ) -> PaginatedDelegatedMembersResponse:
        """Paginated member inventory with the same rows the detail used to embed."""
        organization = self.organization(organization_id)
        statement = select(User).where(User.organization_id == organization_id)
        search = (request.search or "").strip()
        if search:
            statement = statement.where(or_(
                text_search_predicate(User.email, search, exact=False),
                text_search_predicate(User.full_name, search, exact=False),
            ))
        direction = "desc" if request.sort_dir == "desc" else "asc"
        primary = (
            func.lower(func.coalesce(func.nullif(User.full_name, ""), User.email))
            if request.sort_by == "name" else func.lower(User.email)
        )
        rows, total, has_next = paginate_scalars(
            self.db,
            statement,
            order_by=(getattr(primary, direction)(), getattr(User.email, direction)(), getattr(User.id, direction)()),
            page=request.page,
            page_size=request.page_size,
        )
        return PaginatedDelegatedMembersResponse(
            items=self._members_out(organization, rows),
            total=total,
            page=request.page,
            page_size=request.page_size,
            has_next=has_next,
        )

    def member(self, organization_id: int, user_id: int) -> OrganizationMember:
        """One member row, so the delegated detail view survives inventory pagination."""
        organization = self.organization(organization_id)
        user = self._principal(organization_id, "user", user_id)
        return self._members_out(organization, [user])[0]

    def member_groups(self, organization_id: int, user_id: int) -> list[OrganizationMemberGroup]:
        self.organization(organization_id)
        self._principal(organization_id, "user", user_id)
        return [
            OrganizationMemberGroup(id=group_id, name=name, membership_editable=not protected)
            for group_id, name, protected in self.db.execute(
                select(UiGroup.id, UiGroup.name, _protected_group_membership().label("protected"))
                .join(UserUiGroup, UserUiGroup.group_id == UiGroup.id)
                .join(User, User.id == UserUiGroup.user_id)
                .where(
                    User.id == user_id, User.organization_id == organization_id,
                    UiGroup.organization_id == organization_id, UiGroup.system_key.is_(None),
                )
                .order_by(func.lower(UiGroup.name), UiGroup.id),
            )
        ]

    def update_member_groups(
        self, organization_id: int, user_id: int, payload: DelegatedMemberGroupsUpdate,
    ) -> None:
        """Apply a delta against one member; leave all other associations in place."""
        acquire_portal_role_write_transaction(self.db)
        self.organization(organization_id, locked=True)
        user = self._principal(organization_id, "user", user_id, locked=True)
        add_ids = set(payload.add_group_ids)
        remove_ids = set(payload.remove_group_ids)
        group_ids = add_ids | remove_ids
        if not group_ids:
            self.db.commit()
            return
        groups = self.db.scalars(
            select(UiGroup.id)
            .where(UiGroup.id.in_(group_ids), UiGroup.organization_id == organization_id, UiGroup.system_key.is_(None))
            .order_by(UiGroup.id)
            .with_for_update(of=UiGroup)
        ).all()
        if len(groups) != len(group_ids):
            raise ResourceNotFoundError("UI group not found.")
        if self._protected_group_ids(groups):
            raise ResourceConflictError("The provider manages membership of this group.")

        associations = UserAssociationsService(self.db)
        account_ids = associations.group_account_ids(group_ids)
        before_roles = capture_effective_portal_roles(self.db, user_ids=[user_id], account_ids=account_ids)
        before_keys = capture_personal_keys(self.db, owner_ids=[user_id])
        changed = associations.set_group_links(user, sorted(add_ids), within_group_ids=group_ids)
        if not changed:
            self.db.commit()
            return
        self.db.flush()
        retire = stage_personal_key_revocations(self.db, before_keys)
        AuditService(self.db).record_action(
            user=self._actor(), scope="organization", action="organization_member_groups_update",
            entity_type="ui_user", entity_id=str(user_id), organization_id=organization_id,
            metadata={
                "organization_id": organization_id, "principal_kind": "user", "principal_id": user_id,
                "added_group_ids": sorted(changed & add_ids), "removed_group_ids": sorted(changed & remove_ids),
            },
            commit=False,
        )
        commit_portal_role_changes(self.db, before=before_roles, user_ids=[user_id], account_ids=account_ids)
        PersonalKeyService(self.db).finish(retire)

    def groups(
        self, organization_id: int, request: DelegatedGroupListingRequest,
    ) -> PaginatedDelegatedGroupsResponse:
        """Paginated group inventory with member identities resolved server side."""
        self.organization(organization_id)
        statement = select(UiGroup).where(
            UiGroup.organization_id == organization_id, UiGroup.system_key.is_(None),
        )
        if request.available_for_member_id is not None:
            self._principal(organization_id, "user", request.available_for_member_id)
            existing = select(UserUiGroup.id).where(
                UserUiGroup.user_id == request.available_for_member_id, UserUiGroup.group_id == UiGroup.id,
            )
            statement = statement.where(~_protected_group_membership(), ~existing.exists())
        search = (request.search or "").strip()
        if search:
            statement = statement.where(or_(
                text_search_predicate(UiGroup.name, search, exact=False),
                text_search_predicate(UiGroup.description, search, exact=False),
            ))
        rows, total, has_next = paginate_scalars(
            self.db,
            statement,
            order_by=name_order_by(UiGroup),
            page=request.page,
            page_size=request.page_size,
        )
        return PaginatedDelegatedGroupsResponse(
            items=self._groups_out(rows, organization_id),
            total=total,
            page=request.page,
            page_size=request.page_size,
            has_next=has_next,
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

    def _principal(self, organization_id: int, kind: OrganizationPrincipalKind, principal_id: int, *, locked: bool = False):
        model = User if kind == "user" else UiGroup
        row = self.db.get(
            model, principal_id, populate_existing=True,
            with_for_update={"key_share": True} if locked else None,
        )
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
        return group_id in self._protected_group_ids([group_id])

    def _protected_group_ids(self, group_ids: Sequence[int]) -> set[int]:
        """Batch form of the provider-protection check for one or more groups."""
        if not group_ids:
            return set()
        return set(self.db.scalars(select(UiGroup.id).where(UiGroup.id.in_(group_ids), _protected_group_membership())))

    def _group_member_id_map(self, group_ids: Sequence[int], organization_id: int) -> dict[int, list[int]]:
        """Batch form of the per-group membership read, ordered by user id."""
        memberships: dict[int, list[int]] = {int(group_id): [] for group_id in group_ids}
        for group_id, user_id in self.db.execute(
            select(UserUiGroup.group_id, UserUiGroup.user_id).join(User, User.id == UserUiGroup.user_id).where(
                UserUiGroup.group_id.in_(group_ids), User.organization_id == organization_id,
            ).order_by(UserUiGroup.group_id, UserUiGroup.user_id)
        ):
            memberships[int(group_id)].append(int(user_id))
        return memberships

    def _member_display_names(self, user_ids: set[int]) -> dict[int, str]:
        if not user_ids:
            return {}
        return {
            int(user_id): full_name or email
            for user_id, full_name, email in self.db.execute(
                select(User.id, User.full_name, User.email).where(User.id.in_(user_ids))
            )
        }

    def _group_out(self, group: UiGroup, organization_id: int) -> OrganizationGroup:
        return self._groups_out([group], organization_id)[0]

    def group(self, organization_id: int, group_id: int) -> OrganizationGroup:
        self.organization(organization_id)
        return self._group_out(self._principal(organization_id, "group", group_id), organization_id)

    def _groups_out(self, groups: Sequence[UiGroup], organization_id: int) -> list[OrganizationGroup]:
        if not groups:
            return []
        group_ids = [int(group.id) for group in groups]
        memberships = self._group_member_id_map(group_ids, organization_id)
        protected_group_ids = self._protected_group_ids(group_ids)
        names = self._member_display_names({user_id for ids in memberships.values() for user_id in ids})
        return [
            OrganizationGroup(
                id=group.id, name=group.name, description=group.description,
                members=[
                    OrganizationPrincipal(id=user_id, name=names.get(user_id, str(user_id)))
                    for user_id in memberships[int(group.id)]
                ],
                membership_editable=int(group.id) not in protected_group_ids,
            )
            for group in groups
        ]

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

    def _admin_member_ids(
        self,
        users: Sequence[User],
        organization_id: int,
        *,
        organization_is_active: bool,
        organizations_enabled: bool,
    ) -> set[int]:
        """Members holding a configured admin grant for this organization.

        Mirrors ``EffectiveAccessService.configured_organization_admin_ids``
        for members whose ``organization_id`` is this organization: that
        resolution filters direct and inherited grants to the user's own
        organization, so only this organization's grants can qualify. The
        organization-active and feature-enabled gates match as well.
        """
        if not (organization_is_active and organizations_enabled):
            return set()
        candidate_ids = {int(user.id) for user in users if user.role in MANAGER_TOOL_ROLES}
        if not candidate_ids:
            return set()
        direct_ids = set(self.db.scalars(
            select(UserOrganizationAdminGrant.user_id).where(
                UserOrganizationAdminGrant.user_id.in_(candidate_ids),
                UserOrganizationAdminGrant.organization_id == organization_id,
            )
        ).all())
        inherited_ids = set(self.db.scalars(
            select(UserUiGroup.user_id)
            .join(UiGroup, UiGroup.id == UserUiGroup.group_id)
            .join(UiGroupOrganizationAdminGrant, UiGroupOrganizationAdminGrant.group_id == UiGroup.id)
            .where(
                UserUiGroup.user_id.in_(candidate_ids),
                UiGroup.system_key.is_(None),
                UiGroup.organization_id == organization_id,
                UiGroupOrganizationAdminGrant.organization_id == organization_id,
            )
        ).all())
        return direct_ids | inherited_ids

    def _member_admin_ids(self, user: User, organization_id: int) -> set[int]:
        organization = self.db.get(Organization, organization_id)
        organizations_enabled = load_app_settings_for_db(self.db).general.organizations_enabled
        return self._admin_member_ids(
            [user],
            organization_id,
            organization_is_active=bool(organization is not None and organization.is_active),
            organizations_enabled=organizations_enabled,
        )

    def _provider_manages_member(self, member: User, organization_id: int) -> bool:
        return member.id == self.actor_id or member.id in self._member_admin_ids(member, organization_id)

    def _can_manage_invitation(self, user: User, organization_id: int) -> bool:
        return self._can_manage_invitation_with(user, self._member_admin_ids(user, organization_id))

    def _can_manage_invitation_with(self, user: User, provider_managed_ids: set[int]) -> bool:
        return (
            user.role == UserRole.UI_USER and user.id != self.actor_id
            and int(user.id) not in provider_managed_ids
        )

    def _delegated_disables(self, organization_id: int, users: Sequence[User]) -> set[int]:
        # A previous credential version, past organization or superseded audit
        # entry cannot authorize this transition. Read only one entry per member.
        versions = {str(user.id): user.auth_version for user in users}
        if not versions:
            return set()
        latest = (
            select(func.max(AuditLog.id))
            .where(AuditLog.entity_type == "ui_user", AuditLog.entity_id.in_(list(versions)))
            .group_by(AuditLog.entity_id)
        )
        return {
            int(entry.entity_id)
            for entry in self.db.scalars(select(AuditLog).where(
                AuditLog.id.in_(latest), AuditLog.action == _DELEGATED_DISABLE_ACTION,
                AuditLog.organization_id == organization_id, AuditLog.scope == "organization",
                AuditLog.status == "success",
            ))
            if isinstance(entry.audit_metadata, dict)
            and entry.audit_metadata.get("auth_version") == versions[entry.entity_id]
        }

    def _members_out(self, organization: Organization, users: list[User]) -> list[OrganizationMember]:
        if not users:
            return []
        invitations = invitation_details(self.db, users)
        password_resets = password_reset_details(self.db, users)
        avatars = AssetService(self.db).user_avatar_descriptors(users)
        admin_ids = self._admin_member_ids(
            users, organization.id, organization_is_active=organization.is_active,
            organizations_enabled=load_app_settings_for_db(self.db).general.organizations_enabled,
        )
        federated_ids = set(self.db.scalars(select(ExternalIdentity.user_id).where(
            ExternalIdentity.user_id.in_([user.id for user in users]),
        ).distinct()))
        manageable_ids = {
            user.id for user in users if organization.is_active and user.role in _MEMBER_ROLES
            and user.id != self.actor_id and user.id not in admin_ids
        }
        editable_ids = manageable_ids - federated_ids
        enable_ids = self._delegated_disables(organization.id, [
            user for user in users if user.id in editable_ids and not user.is_active and user.hashed_password is not None
        ])
        members = []
        for user in users:
            invitation = invitations.get(user.id)
            if invitation and not self._can_manage_invitation_with(user, admin_ids):
                invitation = invitation.model_copy(update={"can_resend": False, "can_revoke": False})
            password_reset = password_resets.get(user.id)
            if password_reset and not self._can_manage_invitation_with(user, admin_ids):
                password_reset = password_reset.model_copy(update={"can_resend": False, "can_revoke": False})
            members.append(OrganizationMember(
                id=user.id, name=user.full_name or user.email, email=user.email, full_name=user.full_name,
                avatar=avatars.get(user.id), is_active=user.is_active,
                has_local_password=bool(user.hashed_password),
                can_disable=user.is_active and user.id in manageable_ids,
                can_update=user.id in editable_ids,
                can_enable=user.id in enable_ids,
                can_receive_grants=_can_receive_workspace_grants(user),
                invitation=invitation,
                password_reset=password_reset,
            ))
        return members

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
            organization = service._active_organization(organization_id, locked=True)
            if db.scalar(
                select(User.id).where(User.email == normalize_optional_email(payload.email))
            ) is not None:
                raise ValueError("User already exists")
            user = UserProvisioningService(db).stage_local_user(
                identity, password_hash=password_hash, organization_id=organization_id,
            )
            return service._members_out(organization, [user])[0]

        return run_replayable_db_unit(self.db, persist)

    def invite_member(self, organization_id: int, payload: DelegatedMemberInvite) -> OrganizationMember:
        def authorize(db: Session) -> Organization:
            return OrganizationDelegationService(db, self.actor_id)._active_organization(organization_id, locked=True)

        user_id = UserInvitationService(self.db).create(
            _member_identity(payload), language=payload.language, actor_id=self.actor_id, authorize=authorize,
        )
        return self.member(organization_id, user_id)

    def change_member_invitation(
        self, organization_id: int, user_id: int, *, revoke: bool,
    ) -> OrganizationMember:
        self.organization(organization_id)

        invitations = UserInvitationService(self.db)
        change = invitations.revoke if revoke else invitations.resend
        change(
            user_id, actor_id=self.actor_id, organization_id=organization_id,
            authorize=lambda db, user: self._authorize_member_invitation(db, user, organization_id),
        )
        return self.member(organization_id, user_id)

    def change_member_password_reset(
        self, organization_id: int, user_id: int, *, revoke: bool,
    ) -> OrganizationMember:
        self.organization(organization_id)

        resets = UserPasswordResetService(self.db)
        change = resets.revoke if revoke else resets.request
        change(
            user_id, actor_id=self.actor_id, organization_id=organization_id,
            authorize=lambda db, user: self._authorize_member_password_reset(db, user, organization_id),
        )
        return self.member(organization_id, user_id)

    def _lock_member(self, organization_id: int, member: User) -> None:
        self._active_organization(organization_id, locked=True)
        self.db.refresh(member, with_for_update={"of": User})
        if member.organization_id != organization_id or member.role not in _MEMBER_ROLES:
            raise ResourceNotFoundError("UI user not found.")

    def update_member(
        self, organization_id: int, user_id: int, payload: DelegatedMemberUpdate,
    ) -> None:
        self._active_organization(organization_id)
        self._principal(organization_id, "user", user_id)
        update = UserUpdate(**payload.model_dump(exclude_unset=True))

        if payload.email is not None:
            UserInvitationService(self.db).resend(
                user_id, actor_id=self.actor_id, organization_id=organization_id, identity_update=update,
                authorize=lambda db, user: self._authorize_member_invitation(db, user, organization_id),
            )
            return

        def authorize(member: User) -> None:
            self._lock_member(organization_id, member)
            if self._provider_manages_member(member, organization_id) or self.db.scalar(
                select(has_external_identity(member.id)),
            ):
                raise ResourceConflictError("The provider manages the identity of this member.")

        UserUpdateService(self.db).update_user(user_id, update, authorize=authorize)

    def _authorize_member_invitation(self, db: Session, user: User, organization_id: int) -> None:
        service = OrganizationDelegationService(db, self.actor_id)
        service.organization(organization_id)
        if not service._can_manage_invitation(user, organization_id):
            raise ResourceConflictError("The provider manages invitations for this UI user.")

    def _authorize_member_password_reset(self, db: Session, user: User, organization_id: int) -> None:
        service = OrganizationDelegationService(db, self.actor_id)
        organization = service.organization(organization_id)
        if not organization.is_active:
            raise ResourceConflictError("The organization is inactive.")
        if not service._can_manage_invitation(user, organization_id):
            raise ResourceConflictError("The provider manages the credentials of this UI user.")

    def set_member_active(self, organization_id: int, user_id: int, *, active: bool) -> OrganizationMember:
        self._active_organization(organization_id)
        self._principal(organization_id, "user", user_id)

        def authorize(member: User) -> None:
            self._lock_member(organization_id, member)
            if self._provider_manages_member(member, organization_id):
                raise ResourceConflictError("The provider manages the status of organization administrators.")
            if member.is_active == active:
                raise ResourceConflictError("This member is already active." if active else "This member is already inactive.")
            if active and (
                member.hashed_password is None or self.db.scalar(select(has_external_identity(member.id)))
                or not self._delegated_disables(organization_id, [member])
            ):
                raise ResourceConflictError("The provider manages the status of this member.")

        def audit_transition(member: User) -> None:
            AuditService(self.db).record_action(
                user=self._actor(), scope="organization",
                action="organization_member_enable" if active else _DELEGATED_DISABLE_ACTION,
                entity_type="ui_user", entity_id=str(member.id), organization_id=organization_id,
                metadata={
                    "organization_id": organization_id, "principal_kind": "user", "principal_id": member.id,
                    "auth_version": member.auth_version,
                },
                commit=False,
            )

        UserUpdateService(self.db).update_user(
            user_id, UserUpdate(is_active=active), authorize=authorize, stage_related_changes=audit_transition,
        )
        return self.member(organization_id, user_id)

    def grants(
        self, organization_id: int, allocation_id: int, kind: NativeResourceKind, resource_id: int,
    ) -> list[OrganizationWorkspaceGrant]:
        self.allocation(organization_id, allocation_id)
        self.resource(organization_id, allocation_id, kind, resource_id)
        grants: list[OrganizationWorkspaceGrant] = []
        for principal_kind, principal_model in (("user", User), ("group", UiGroup)):
            model, target_key, owner_key = _LINKS[(kind, principal_kind)]
            owner = getattr(model, owner_key)
            fields = (
                (User.full_name, User.email, User.is_active, User.role)
                if principal_kind == "user" else (UiGroup.name,)
            )
            statement = select(model, principal_model).options(load_only(*fields, raiseload=True)).join(
                principal_model, principal_model.id == owner,
            ).where(
                getattr(model, target_key) == resource_id, principal_model.organization_id == organization_id,
            ).order_by(owner)
            if principal_kind == "group":
                statement = statement.where(UiGroup.system_key.is_(None))
            for row, principal in self.db.execute(statement):
                grants.append(OrganizationWorkspaceGrant(
                    principal_kind=principal_kind, principal_id=getattr(row, owner_key),
                    principal_name=(principal.full_name or principal.email) if isinstance(principal, User) else principal.name,
                    can_receive_grants=_can_receive_workspace_grants(principal) if isinstance(principal, User) else True,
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

    def group_grants(self, organization_id: int, group_id: int) -> list[OrganizationResourceGrant]:
        """Workspace grants held directly by one delegated group."""
        self.organization(organization_id)
        self._principal(organization_id, "group", group_id)
        grants: list[OrganizationResourceGrant] = []
        for kind, resource in _RESOURCES.items():
            link, target_key, owner_key = _LINKS[(kind, "group")]
            statement = (
                select(link, resource.id, resource.name)
                .join(resource, resource.id == getattr(link, target_key))
                .where(
                    getattr(link, owner_key) == group_id,
                    native_resource_in_scope(resource, organization_id),
                )
                .order_by(resource.id, link.id)
            )
            for row, resource_id, resource_name in self.db.execute(statement):
                grants.append(OrganizationResourceGrant(
                    resource_kind=kind, resource_id=resource_id, resource_name=resource_name,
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
        if isinstance(principal, User) and access_present and not _can_receive_workspace_grants(principal):
            raise ResourceConflictError("Only active UI users can receive delegated workspace access.")
        user_ids = (
            [principal_id]
            if principal_kind == "user"
            else self._group_member_id_map([int(principal_id)], organization_id)[int(principal_id)]
        )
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

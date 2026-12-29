# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Provider governance for organizations and their native allocations."""
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.db_transactions import run_replayable_db_unit
from app.core.domain_enums import ALLOCATION_PENDING_STATES, UserRole
from app.core.domain_errors import ResourceNotFoundError
from app.db import (
    Organization, S3Account, S3User, StorageAllocation, StorageAllocationOperation, StorageEndpoint,
    UiGroup, UiGroupOrganizationAdminGrant, User, UserOrganizationAdminGrant,
)
from app.models.admin_listing import AdminOptionListingRequest
from app.models.ui_group import UiGroupAvatar
from app.models.user import UserAvatar
from app.models.organization import (
    AdminOrganizationSummary, AttachmentPreview, OrganizationDetail, OrganizationGroupPrincipal,
    OrganizationListingRequest, OrganizationOption, OrganizationResource, OrganizationSummary,
    OrganizationUserPrincipal, OrganizationWrite, PaginatedAdminOrganizationsResponse,
    PaginatedOrganizationOptionsResponse, StorageAllocationSummary,
)
from app.services.auth_session_service import AuthSessionService
from app.services.organization_attachment_service import (
    account_attachment_user_uids, principal_attachment_blockers, resource_attachment_blockers,
)
from app.services.rgw_admin import RGWAdminError
from app.services.rgw_endpoint_clients import AdminRgwEndpointConfiguration, require_unchanged_admin_rgw_endpoints
from app.services.s3_account_rgw_context_service import S3AccountRgwContextService
from app.services.sqlalchemy_pagination import paginate_scalars
from app.services.storage_allocation_backend import require_canonical_allocation_endpoint
from app.services.storage_allocation_ledger import allocation_budget, lock_storage_allocation
from app.services.storage_allocation_quota_service import (
    NativeAllocationQuota, StorageAllocationQuotaService, prepare_native_allocation_target,
)
from app.services.storage_endpoint_admin_permissions import require_endpoint_permissions
from app.services.asset_service import AssetService
from app.utils.name_ordering import name_order_by
from app.utils.rgw_payloads import extract_rgw_user_account_aliases, require_rgw_user_identity
from app.utils.sql_search import text_search_predicate


_PRINCIPALS = {"user": User, "group": UiGroup}
_RESOURCES = {"account": S3Account, "s3_user": S3User}


def _user_principal(user: User, avatar: UserAvatar) -> OrganizationUserPrincipal:
    return OrganizationUserPrincipal(
        id=user.id, name=user.full_name or user.email,
        full_name=user.full_name, email=user.email,
        avatar=avatar,
    )


def _group_principal(group: UiGroup, avatar: UiGroupAvatar) -> OrganizationGroupPrincipal:
    return OrganizationGroupPrincipal(
        id=group.id, name=group.name, description=group.description,
        avatar=avatar,
    )


def _organization(db: Session, organization_id: int, *, locked: bool = False) -> Organization:
    organization = db.get(Organization, organization_id, populate_existing=locked, with_for_update=locked)
    if organization is None:
        raise ResourceNotFoundError("Organization not found.")
    return organization


def _resource(db: Session, kind, resource_id: int, *, locked: bool = False) -> S3Account | S3User:
    model = _RESOURCES[kind]
    resource = db.get(model, resource_id, populate_existing=locked, with_for_update={"of": model} if locked else None)
    if resource is None:
        raise ResourceNotFoundError("Storage resource not found.")
    return resource


def allocation_resource_summary(resource: S3Account | S3User) -> OrganizationResource:
    is_account = isinstance(resource, S3Account)
    return OrganizationResource(
        kind="account" if is_account else "s3_user", id=resource.id, name=resource.name,
        description=resource.description, rgw_tenant=resource.rgw_tenant, quota_bytes=resource.allocated_quota_bytes,
        rgw_identifier=resource.rgw_account_id if is_account else resource.rgw_user_uid,
    )


def allocation_summary(db: Session, allocation: StorageAllocation) -> StorageAllocationSummary:
    budget = allocation_budget(db, allocation)
    resources = []
    for model in _RESOURCES.values():
        rows = db.scalars(select(model).where(
            model.storage_allocation_id == allocation.id,
            model.storage_endpoint_id == allocation.storage_endpoint_id,
        ).order_by(model.name, model.id))
        resources.extend(allocation_resource_summary(row) for row in rows)
    uncertain = db.scalar(select(StorageAllocationOperation.id).where(
        StorageAllocationOperation.allocation_id == allocation.id, StorageAllocationOperation.state == "uncertain",
    ).limit(1)) is not None
    return StorageAllocationSummary(
        id=allocation.id, storage_endpoint_id=allocation.storage_endpoint_id,
        storage_endpoint_name=allocation.storage_endpoint.name, capacity_bytes=budget.capacity_bytes,
        scope_kind=allocation.scope_kind, scope_key=allocation.scope_key,
        assigned_bytes=budget.assigned_bytes, reserved_bytes=budget.reserved_bytes,
        available_bytes=budget.available_bytes, reconciliation_required=allocation.reconciliation_required or uncertain,
        resources=resources,
    )


def _verify_account_attachment_users(native: NativeAllocationQuota, uids: frozenset[str]) -> None:
    target = native.target
    for uid in sorted(uids):
        try:
            data = native.admin.get_user(uid, tenant=target.tenant or None)
        except RGWAdminError as exc:
            if exc.status_code == 404 and exc.error_code == "NoSuchUser":
                continue
            raise
        require_rgw_user_identity(data, uid, target.tenant)
        if target.identifier in extract_rgw_user_account_aliases(data):
            raise ValueError("Remove standalone inventory entries for users of this RGW account.")


class OrganizationAdminService:
    def __init__(self, db: Session):
        self.db = db

    def _allocation_counts(self, organization_ids: list[int]) -> dict[int, int]:
        if not organization_ids:
            return {}
        return dict(self.db.execute(
            select(StorageAllocation.organization_id, func.count(StorageAllocation.id))
            .where(StorageAllocation.organization_id.in_(organization_ids))
            .group_by(StorageAllocation.organization_id),
        ).all())

    def _organization_search(self, search_value: str):
        if not search_value:
            return select(Organization)
        return select(Organization).where(or_(
            text_search_predicate(Organization.name, search_value, exact=False),
            text_search_predicate(Organization.description, search_value, exact=False),
        ))

    def list_page(self, request: OrganizationListingRequest) -> PaginatedAdminOrganizationsResponse:
        statement = self._organization_search(request.search.strip() if isinstance(request.search, str) else "")
        descending = request.sort_dir == "desc"
        order_by = (
            name_order_by(Organization, descending=descending)
            if request.sort_by == "name"
            else (
                Organization.is_active.desc() if descending else Organization.is_active.asc(),
                Organization.id.desc() if descending else Organization.id.asc(),
            )
        )
        rows, total, has_next = paginate_scalars(
            self.db,
            statement,
            order_by=order_by,
            page=request.page,
            page_size=request.page_size,
        )
        counts = self._allocation_counts([row.id for row in rows])
        return PaginatedAdminOrganizationsResponse(
            items=[
                AdminOrganizationSummary.model_validate(row).model_copy(update={"allocation_count": counts.get(row.id, 0)})
                for row in rows
            ],
            total=total,
            page=request.page,
            page_size=request.page_size,
            has_next=has_next,
        )

    def list_options_page(self, request: AdminOptionListingRequest) -> PaginatedOrganizationOptionsResponse:
        search_value = request.search.strip() if isinstance(request.search, str) else ""
        statement = select(Organization)
        if search_value:
            statement = statement.where(text_search_predicate(Organization.name, search_value, exact=False))
        rows, total, has_next = paginate_scalars(
            self.db,
            statement,
            order_by=name_order_by(Organization),
            page=request.page,
            page_size=request.page_size,
        )
        return PaginatedOrganizationOptionsResponse(
            items=[OrganizationOption(id=row.id, name=row.name) for row in rows],
            total=total,
            page=request.page,
            page_size=request.page_size,
            has_next=has_next,
        )

    def detail(self, organization_id: int) -> OrganizationDetail:
        organization = _organization(self.db, organization_id)
        allocations = self.db.scalars(select(StorageAllocation).where(
            StorageAllocation.organization_id == organization_id,
        ).order_by(StorageAllocation.id)).all()
        org_users = list(self.db.scalars(select(User).where(
            User.organization_id == organization_id,
        ).order_by(User.email, User.id)))
        org_groups = list(self.db.scalars(select(UiGroup).where(
            UiGroup.organization_id == organization_id,
        ).order_by(UiGroup.name, UiGroup.id)))
        admin_users = list(self.db.scalars(select(User).join(
            UserOrganizationAdminGrant,
        ).where(
            UserOrganizationAdminGrant.organization_id == organization_id,
        ).order_by(User.email, User.id)))
        admin_groups = list(self.db.scalars(select(UiGroup).join(
            UiGroupOrganizationAdminGrant,
        ).where(
            UiGroupOrganizationAdminGrant.organization_id == organization_id,
        ).order_by(UiGroup.name, UiGroup.id)))
        avatars = AssetService(self.db)
        user_avatars = avatars.user_avatar_descriptors([*org_users, *admin_users])
        group_avatars = avatars.group_avatar_descriptors([*org_groups, *admin_groups])
        return OrganizationDetail(
            **OrganizationSummary.model_validate(organization).model_dump(),
            allocations=[allocation_summary(self.db, allocation) for allocation in allocations],
            users=[_user_principal(row, user_avatars[int(row.id)]) for row in org_users],
            groups=[_group_principal(row, group_avatars[int(row.id)]) for row in org_groups],
            user_admins=[_user_principal(row, user_avatars[int(row.id)]) for row in admin_users],
            group_admins=[_group_principal(row, group_avatars[int(row.id)]) for row in admin_groups],
        )

    def save(self, payload: OrganizationWrite, organization_id: int | None = None) -> OrganizationSummary:
        def persist(db: Session) -> OrganizationSummary:
            row = _organization(db, organization_id, locked=True) if organization_id is not None else Organization()
            for name, value in payload.model_dump().items():
                setattr(row, name, value)
            db.add(row)
            db.flush()
            return OrganizationSummary.model_validate(row)

        try:
            return run_replayable_db_unit(self.db, persist)
        except IntegrityError as exc:
            raise ValueError("An organization with that name already exists.") from exc

    def delete(self, organization_id: int) -> None:
        def remove(db: Session) -> None:
            organization = _organization(db, organization_id, locked=True)
            for model in (User, UiGroup, StorageAllocation, UserOrganizationAdminGrant, UiGroupOrganizationAdminGrant):
                if db.scalar(select(model.organization_id).where(model.organization_id == organization_id).limit(1)):
                    raise ValueError("Only an empty organization can be deleted. Suspend it to retain its resources.")
            db.delete(organization)

        run_replayable_db_unit(self.db, remove)

    def allocation(self, organization_id: int, allocation_id: int) -> StorageAllocation:
        allocation = self.db.get(StorageAllocation, allocation_id)
        if allocation is None or allocation.organization_id != organization_id:
            raise ResourceNotFoundError("Storage allocation not found.")
        return allocation

    def add_allocation(self, organization_id: int, endpoint_id: int, capacity: int) -> StorageAllocationSummary:
        organization = _organization(self.db, organization_id)
        endpoint = self.db.get(StorageEndpoint, endpoint_id)
        if endpoint is None:
            raise ResourceNotFoundError("Storage endpoint not found.")
        if not organization.is_active:
            raise ValueError("Activate the organization before provisioning an allocation.")
        scope_kind, scope_key = require_canonical_allocation_endpoint(self.db, endpoint)
        configuration = AdminRgwEndpointConfiguration.capture(endpoint)
        self.db.expunge(endpoint)
        self.db.rollback()
        admin = S3AccountRgwContextService.admin_for_endpoint(endpoint)
        require_endpoint_permissions(endpoint, "users_read", "users_write", "buckets_read", client=admin)

        def create(db: Session) -> int:
            require_unchanged_admin_rgw_endpoints(db, [configuration])
            if not _organization(db, organization_id, locked=True).is_active:
                raise ValueError("Activate the organization before provisioning an allocation.")
            require_canonical_allocation_endpoint(db, db.get(StorageEndpoint, endpoint_id))
            if db.scalar(select(StorageAllocation.id).where(
                StorageAllocation.organization_id == organization_id,
                StorageAllocation.scope_kind == scope_kind,
                StorageAllocation.scope_key == scope_key,
            ).limit(1)) is not None:
                raise ValueError("An allocation already exists for this organization and storage scope.")
            allocation = StorageAllocation(
                organization_id=organization_id, storage_endpoint_id=endpoint_id, capacity_bytes=capacity,
                scope_kind=scope_kind, scope_key=scope_key,
            )
            db.add(allocation)
            db.flush()
            return allocation.id

        try:
            allocation_id = run_replayable_db_unit(self.db, create)
        except IntegrityError as exc:
            raise ValueError("An allocation already exists for this organization and storage backend.") from exc
        return allocation_summary(self.db, self.allocation(organization_id, allocation_id))

    def resize_allocation(self, organization_id: int, allocation_id: int, capacity: int) -> StorageAllocationSummary:
        self.allocation(organization_id, allocation_id)

        def resize(db: Session) -> None:
            allocation = lock_storage_allocation(db, allocation_id)
            budget = allocation_budget(db, allocation)
            if capacity < budget.assigned_bytes + budget.reserved_bytes:
                raise ValueError("The allocation cannot be reduced below its assigned and reserved capacity.")
            allocation.capacity_bytes = capacity

        run_replayable_db_unit(self.db, resize)
        return allocation_summary(self.db, self.allocation(organization_id, allocation_id))

    def delete_allocation(self, organization_id: int, allocation_id: int) -> None:
        self.allocation(organization_id, allocation_id)

        def remove(db: Session) -> None:
            allocation = lock_storage_allocation(db, allocation_id)
            budget = allocation_budget(db, allocation)
            pending = db.scalar(select(StorageAllocationOperation.id).where(
                StorageAllocationOperation.allocation_id == allocation_id,
                StorageAllocationOperation.state.in_(ALLOCATION_PENDING_STATES),
            ).limit(1))
            if budget.assigned_bytes or pending is not None:
                raise ValueError("Only an empty allocation without pending operations can be deleted.")
            db.execute(delete(StorageAllocationOperation).where(StorageAllocationOperation.allocation_id == allocation_id))
            db.delete(allocation)

        run_replayable_db_unit(self.db, remove)

    def principal_impact(self, organization_id, kind, principal_id) -> AttachmentPreview:
        _organization(self.db, organization_id)
        principal = self.db.get(_PRINCIPALS[kind], principal_id)
        if principal is None:
            raise ResourceNotFoundError("UI principal not found.")
        return AttachmentPreview(blockers=principal_attachment_blockers(self.db, principal, organization_id))

    def assign_principal(self, organization_id, kind, principal_id) -> None:
        def assign(db: Session) -> None:
            if not _organization(db, organization_id, locked=True).is_active:
                raise ValueError("The organization is inactive.")
            principal = db.get(_PRINCIPALS[kind], principal_id, populate_existing=True, with_for_update=True)
            if principal is None:
                raise ResourceNotFoundError("UI principal not found.")
            if principal.organization_id == organization_id:
                return
            blockers = principal_attachment_blockers(db, principal, organization_id)
            if blockers:
                raise ValueError(" ".join(blockers))
            principal.organization_id = organization_id
            if isinstance(principal, User):
                AuthSessionService(db).revoke_all_for_user_in_transaction(principal, "organization_assignment")

        run_replayable_db_unit(self.db, assign)

    def set_admin_grant(self, organization_id, kind, principal_id, granted: bool) -> None:
        def apply(db: Session) -> None:
            _organization(db, organization_id, locked=True)
            model = UserOrganizationAdminGrant if kind == "user" else UiGroupOrganizationAdminGrant
            identity = (organization_id, principal_id)
            existing = db.get(model, identity)
            if not granted:
                if existing is not None:
                    db.delete(existing)
                return
            principal = db.get(_PRINCIPALS[kind], principal_id, populate_existing=True, with_for_update=True)
            if principal is None:
                raise ResourceNotFoundError("UI principal not found.")
            if kind == "user":
                valid = principal.is_active and principal.role != UserRole.UI_NONE and principal.organization_id in (
                    None, organization_id,
                )
            else:
                valid = principal.system_key is None and principal.organization_id == organization_id
            if not valid:
                raise ValueError("The UI principal is ineligible for this delegation.")
            if existing is None:
                key = "user_id" if kind == "user" else "group_id"
                db.add(model(organization_id=organization_id, **{key: principal_id}))

        run_replayable_db_unit(self.db, apply)

    def resource_impact(self, organization_id, allocation_id, kind, resource_id) -> AttachmentPreview:
        allocation = self.allocation(organization_id, allocation_id)
        resource = _resource(self.db, kind, resource_id)
        blockers = resource_attachment_blockers(self.db, resource, organization_id)
        if resource.storage_endpoint_id != allocation.storage_endpoint_id:
            blockers.append("Resource belongs to a different storage endpoint.")
        available = allocation_budget(self.db, allocation).available_bytes
        quota = None
        if not blockers:
            candidates = account_attachment_user_uids(self.db, resource.rgw_tenant) if kind == "account" else frozenset()
            probe = StorageAllocationOperation(
                resource_kind=kind, rgw_tenant=resource.rgw_tenant,
                rgw_identifier=resource.rgw_account_id if kind == "account" else resource.rgw_user_uid,
            )
            try:
                target, _configuration = prepare_native_allocation_target(self.db, allocation_id, probe)
                native = NativeAllocationQuota(target)
                quota = native.read()
            except (ValueError, RGWAdminError):
                blockers.append("RGW could not verify an enabled finite quota on this canonical resource.")
            else:
                try:
                    _verify_account_attachment_users(native, candidates)
                except (ValueError, RGWAdminError):
                    blockers.append("Verify that no standalone RGW User record belongs to this account.")
        if quota is not None and quota > available:
            blockers.append("The existing quota is larger than the unassigned allocation capacity.")
        return AttachmentPreview(blockers=blockers, quota_bytes=quota, available_bytes=available)

    def attach_resource(self, organization_id, allocation_id, kind, resource_id, actor_id, payload):
        self.allocation(organization_id, allocation_id)
        resource = self.db.get(S3Account, resource_id) if kind == "account" else None
        candidates = account_attachment_user_uids(self.db, resource.rgw_tenant) if resource else frozenset()

        def validate(db: Session, operation: StorageAllocationOperation) -> None:
            if not _organization(db, organization_id, locked=True).is_active:
                raise ValueError("The organization is inactive.")
            resource = _resource(db, kind, operation.resource_id, locked=True)
            blockers = resource_attachment_blockers(db, resource, organization_id)
            if blockers:
                raise ValueError(" ".join(blockers))
            if kind == "account" and account_attachment_user_uids(db, resource.rgw_tenant) != candidates:
                raise ValueError("The RGW User inventory changed since verification; preview the attachment again.")

        return StorageAllocationQuotaService(self.db).attach(
            allocation_id=allocation_id, kind=kind, resource_id=resource_id, actor_id=actor_id,
            request_id=payload.request_id, expected_quota_bytes=payload.expected_quota_bytes,
            validate_attachment=validate,
            validate_native=lambda native: _verify_account_attachment_users(native, candidates),
        )

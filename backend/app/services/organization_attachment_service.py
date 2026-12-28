# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Impact checks for provider-controlled onboarding of existing records."""
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.domain_enums import MANAGED_PRIVATE_ACCESS_ACTIVE_STATES, UserRole
from app.db import (
    AccountIAMUser, BucketMigration, ManagedPrivateAccess, PortalAdminRequest, PortalExternalAccessCredential,
    PortalIAMRevocation, PortalPublicLink, PortalStorageSpaceGrant, PortalStorageSpaceMetadata,
    S3Account, S3AccountDeletion, S3Connection, S3User, S3UserDeletion, S3UserImportIntent, UiGroup, UiGroupS3Account,
    UiGroupS3Connection, UiGroupS3User, User, UserOrganizationAdminGrant, UserS3Account,
    UserS3Connection, UserS3User, UserUiGroup,
)
from app.db.openstack import cloud_groups, cloud_users
from app.services.organization_scope import native_resource_in_scope
from app.utils.time import utcnow


_ACTIVE_JOBS = BucketMigration.status.not_in(("completed", "canceled"))


def _found(db: Session, *queries) -> bool:
    return bool(db.scalar(select(or_(*(query.exists() for query in queries)))))


def principal_attachment_blockers(db: Session, principal: User | UiGroup, organization_id: int) -> list[str]:
    blockers: list[str] = []
    if principal.organization_id is not None:
        return ["Principal is already assigned to an organization."]
    if principal.can_access_ceph_admin or principal.can_access_storage_ops:
        blockers.append("Remove privileged platform access before assigning this principal.")

    principal_id = principal.id
    if isinstance(principal, User):
        if principal.role not in (UserRole.UI_USER, UserRole.UI_NONE):
            blockers.append("Platform administrators cannot be assigned to an organization.")
        if _found(
            db, select(UserOrganizationAdminGrant.user_id).where(
                UserOrganizationAdminGrant.user_id == principal_id,
                UserOrganizationAdminGrant.organization_id != organization_id,
            ),
        ):
            blockers.append("Remove organization admin grants for other organizations.")
        if _found(
            db, select(S3Connection.id).where(
                S3Connection.created_by_user_id == principal_id, S3Connection.is_shared.is_(False),
            ),
            select(UserS3Connection.id).where(UserS3Connection.user_id == principal_id),
            select(cloud_users.c.user_id).where(cloud_users.c.user_id == principal_id),
        ):
            blockers.append("Remove legacy connection and OpenStack access.")
        if _found(
            db, select(UserUiGroup.id).join(UiGroup).where(
                UserUiGroup.user_id == principal_id, UiGroup.organization_id.is_distinct_from(organization_id),
            ),
        ):
            blockers.append("Remove membership of groups outside the organization.")
        if _found(
            db, select(UserS3Account.id).join(S3Account).where(
                UserS3Account.user_id == principal_id, ~native_resource_in_scope(S3Account, organization_id),
            ),
            select(UserS3User.id).join(S3User).where(
                UserS3User.user_id == principal_id, ~native_resource_in_scope(S3User, organization_id),
            ),
        ):
            blockers.append("Remove direct storage grants outside the organization.")
        if _found(
            db, select(BucketMigration.id).where(BucketMigration.created_by_user_id == principal_id, _ACTIVE_JOBS),
            select(ManagedPrivateAccess.id).where(
                ManagedPrivateAccess.owner_user_id == principal_id,
                ManagedPrivateAccess.state.in_(MANAGED_PRIVATE_ACCESS_ACTIVE_STATES),
            ),
            select(PortalStorageSpaceMetadata.id).where(PortalStorageSpaceMetadata.owner_user_id == principal_id),
            select(PortalStorageSpaceGrant.id).where(PortalStorageSpaceGrant.user_id == principal_id),
        ):
            blockers.append("Resolve existing jobs, personal storage identities, and Portal access.")
    else:
        if principal.system_key is not None:
            blockers.append("System groups cannot be assigned to an organization.")
        if _found(db, select(UiGroup.id).where(
            UiGroup.organization_id == organization_id, func.lower(UiGroup.name) == principal.name.lower(),
        )):
            blockers.append("A group in the organization already uses this name.")
        if _found(
            db, select(UserUiGroup.id).join(User).where(
                UserUiGroup.group_id == principal_id, User.organization_id.is_distinct_from(organization_id),
            ),
            select(UiGroupS3Connection.id).where(UiGroupS3Connection.group_id == principal_id),
            select(cloud_groups.c.group_id).where(cloud_groups.c.group_id == principal_id),
        ):
            blockers.append("Remove incompatible members, shared connections, and OpenStack grants.")
        if _found(
            db, select(UiGroupS3Account.id).join(S3Account).where(
                UiGroupS3Account.group_id == principal_id, ~native_resource_in_scope(S3Account, organization_id),
            ),
            select(UiGroupS3User.id).join(S3User).where(
                UiGroupS3User.group_id == principal_id, ~native_resource_in_scope(S3User, organization_id),
            ),
        ):
            blockers.append("Remove group storage grants outside the organization.")
    return blockers


def resource_attachment_blockers(
    db: Session, resource: S3Account | S3User, organization_id: int,
) -> list[str]:
    blockers: list[str] = []
    if resource.storage_allocation_id is not None:
        return ["Resource is already attached to an allocation."]

    is_account = isinstance(resource, S3Account)
    resource_id = resource.id
    connections = []
    if resource.rgw_access_key:
        connections.append(S3Connection.access_key_id == resource.rgw_access_key)
    if is_account:
        connections.append(S3Connection.rgw_account_id == resource.rgw_account_id)
    if resource.rgw_user_uid:
        connections.append(
            (S3Connection.rgw_user_uid == resource.rgw_user_uid) & (S3Connection.rgw_tenant == resource.rgw_tenant),
        )
    if connections and _found(db, select(S3Connection.id).where(or_(*connections))):
        blockers.append("Remove legacy connections tied to the native identity.")
    direct, group, reference = (UserS3Account, UiGroupS3Account, "account_id") if is_account else (
        UserS3User, UiGroupS3User, "s3_user_id",
    )
    if _found(
        db, select(direct.id).join(User).where(
            getattr(direct, reference) == resource_id, User.organization_id.is_distinct_from(organization_id),
        ),
        select(group.id).join(UiGroup).where(
            getattr(group, reference) == resource_id, UiGroup.organization_id.is_distinct_from(organization_id),
        ),
    ):
        blockers.append("Remove direct and group workspace grants outside the organization.")
    kind, context = ("account", str(resource_id)) if is_account else ("s3_user", f"s3u-{resource_id}")
    if _found(
        db, select(BucketMigration.id).where(
            or_(BucketMigration.source_context_id == context, BucketMigration.target_context_id == context), _ACTIVE_JOBS,
        ),
        select(ManagedPrivateAccess.id).where(
            ManagedPrivateAccess.source_context_type == kind, ManagedPrivateAccess.source_context_id == resource_id,
            ManagedPrivateAccess.state.in_(MANAGED_PRIVATE_ACCESS_ACTIVE_STATES),
        ),
    ):
        blockers.append("Resolve active jobs and managed personal storage access.")
    if is_account:
        now = utcnow()
        if _found(
            db, select(AccountIAMUser.id).where(AccountIAMUser.account_id == resource_id),
            select(PortalIAMRevocation.id).where(PortalIAMRevocation.account_id == resource_id),
            select(PortalPublicLink.id).where(
                PortalPublicLink.account_id == resource_id, PortalPublicLink.revoked_at.is_(None),
                or_(PortalPublicLink.expires_at.is_(None), PortalPublicLink.expires_at > now),
            ),
            select(PortalExternalAccessCredential.id).where(
                PortalExternalAccessCredential.account_id == resource_id,
                PortalExternalAccessCredential.status == "Active",
            ),
            select(PortalStorageSpaceGrant.id).join(PortalStorageSpaceMetadata).where(
                PortalStorageSpaceMetadata.account_id == resource_id,
            ),
            select(PortalStorageSpaceMetadata.id).where(
                PortalStorageSpaceMetadata.account_id == resource_id,
                PortalStorageSpaceMetadata.owner_user_id.is_not(None),
            ),
            select(PortalAdminRequest.id).where(
                PortalAdminRequest.account_id == resource_id, PortalAdminRequest.status.in_(("pending", "processing")),
            ),
        ):
            blockers.append("Resolve Portal identities, public links, space grants, and pending requests.")
        pending = select(S3AccountDeletion.id).where(S3AccountDeletion.account_id == resource_id)
    else:
        pending = select(S3UserDeletion.id).where(S3UserDeletion.s3_user_id == resource_id)
    if _found(db, pending):
        blockers.append("Complete the existing native deletion workflow.")
    return blockers


def account_attachment_user_uids(db: Session, tenant: str) -> frozenset[str]:
    """Include in-flight imports and identities registered through endpoint aliases."""
    statement = select(S3User.rgw_user_uid).where(S3User.rgw_tenant == tenant).union(
        select(S3UserImportIntent.rgw_user_uid).where(S3UserImportIntent.rgw_tenant == tenant),
    )
    return frozenset(db.scalars(statement))

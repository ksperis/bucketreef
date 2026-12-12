# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import (
    S3Account,
    S3Connection,
    S3User,
    UiGroup,
    UiGroupS3Account,
    UiGroupS3Connection,
    UiGroupS3User,
    User,
    UserS3Account,
    UserS3Connection,
    UserS3User,
)
from app.db.openstack import OpenStackCloud, cloud_groups, cloud_users
from app.models.openstack import LinkedOpenStackCloud
from app.models.user import (
    AccountMembership,
    LinkedS3Account,
    LinkedS3ConnectionGrant,
    LinkedS3User,
    S3UserMembership,
    UiPrincipalStorageAssociationsOut,
)


def load_principal_storage_associations(
    db: Session,
    principal: type[User] | type[UiGroup],
    principal_ids: list[int],
) -> dict[int, UiPrincipalStorageAssociationsOut]:
    """Project explicit storage associations in batches, retaining their grant axes."""
    projections = {
        principal_id: UiPrincipalStorageAssociationsOut(
            account_links=[],
            account_details=[],
            s3_user_links=[],
            s3_user_details=[],
            s3_connection_details=[],
            openstack_cloud_details=[],
        )
        for principal_id in principal_ids
    }
    if not projections:
        return projections

    if principal is User:
        account_link, account_owner = UserS3Account, UserS3Account.user_id
        s3_user_link, s3_user_owner = UserS3User, UserS3User.user_id
        connection_link, connection_owner = UserS3Connection, UserS3Connection.user_id
        cloud_link, cloud_owner = cloud_users, cloud_users.c.user_id
        account_order = UserS3Account.id
        connection_order = UserS3Connection.id
    else:
        account_link, account_owner = UiGroupS3Account, UiGroupS3Account.group_id
        s3_user_link, s3_user_owner = UiGroupS3User, UiGroupS3User.group_id
        connection_link, connection_owner = UiGroupS3Connection, UiGroupS3Connection.group_id
        cloud_link, cloud_owner = cloud_groups, cloud_groups.c.group_id
        account_order = UiGroupS3Account.account_id
        connection_order = UiGroupS3Connection.s3_connection_id

    accounts = db.execute(
        select(account_owner, account_link, S3Account.name, S3Account.rgw_account_id)
        .join(S3Account, S3Account.id == account_link.account_id)
        .where(account_owner.in_(principal_ids))
        .order_by(account_owner, account_order)
    ).all()
    for owner_id, link, name, rgw_account_id in accounts:
        projection = projections[owner_id]
        projection.account_links.append(
            AccountMembership(
                account_id=link.account_id,
                manager_role=link.manager_role,
                portal_role=link.portal_role,
                browser_mode=link.browser_mode,
                allow_manager_browser_data_access=link.allow_manager_browser_data_access,
            )
        )
        projection.account_details.append(
            LinkedS3Account(id=link.account_id, name=name, rgw_account_id=rgw_account_id)
        )

    s3_users = db.execute(
        select(s3_user_owner, s3_user_link, S3User.name)
        .outerjoin(S3User, S3User.id == s3_user_link.s3_user_id)
        .where(s3_user_owner.in_(principal_ids))
        .order_by(s3_user_owner, s3_user_link.id)
    ).all()
    for owner_id, link, name in s3_users:
        projection = projections[owner_id]
        projection.s3_user_links.append(
            S3UserMembership(
                s3_user_id=link.s3_user_id,
                manager_access=link.manager_access,
                browser_mode=link.browser_mode,
                allow_manager_browser_data_access=link.allow_manager_browser_data_access,
            )
        )
        projection.s3_user_details.append(
            LinkedS3User(id=link.s3_user_id, name=name or f"S3 User #{link.s3_user_id}")
        )
    if principal is UiGroup:
        for projection in projections.values():
            projection.s3_user_details.sort(key=lambda detail: detail.id)

    connections = db.execute(
        select(connection_owner, connection_link, S3Connection.name)
        .join(S3Connection, S3Connection.id == connection_link.s3_connection_id)
        .where(connection_owner.in_(principal_ids), S3Connection.is_shared.is_(True))
        .order_by(connection_owner, connection_order)
    ).all()
    for owner_id, link, name in connections:
        projections[owner_id].s3_connection_details.append(
            LinkedS3ConnectionGrant(
                id=link.s3_connection_id,
                name=name,
                manager_access=link.manager_access,
                browser_access=link.browser_access,
            )
        )

    clouds = db.execute(
        select(cloud_owner, OpenStackCloud.id, OpenStackCloud.name)
        .select_from(cloud_link)
        .join(OpenStackCloud, OpenStackCloud.id == cloud_link.c.cloud_id)
        .where(cloud_owner.in_(principal_ids))
        .order_by(cloud_owner, OpenStackCloud.name, OpenStackCloud.id)
    ).all()
    for owner_id, cloud_id, name in clouds:
        projections[owner_id].openstack_cloud_details.append(
            LinkedOpenStackCloud(id=cloud_id, name=name)
        )

    return projections

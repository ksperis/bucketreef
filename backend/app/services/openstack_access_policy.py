# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""OpenStack cloud admission policy for UI users."""

from sqlalchemy import Select, and_, exists, or_, select

from app.db import UiGroup, User, UserUiGroup
from app.db.openstack import OpenStackCloud, cloud_groups, cloud_users
from app.db.ui_group import ALL_USERS_SYSTEM_KEY


def admitted_openstack_clouds(user_id: int) -> Select[tuple[OpenStackCloud]]:
    """Select enabled clouds the current UI user may connect to."""
    eligible_user = exists().where(
        User.id == user_id,
        User.is_active.is_(True),
        User.organization_id.is_(None),
        User.role.in_(("ui_user", "ui_admin", "ui_superadmin")),
    )
    direct_grant = exists().where(
        cloud_users.c.cloud_id == OpenStackCloud.id,
        cloud_users.c.user_id == user_id,
    ).correlate(OpenStackCloud)
    group_grant = (
        select(cloud_groups.c.group_id)
        .join(UiGroup, UiGroup.id == cloud_groups.c.group_id)
        .outerjoin(
            UserUiGroup,
            and_(
                UserUiGroup.group_id == cloud_groups.c.group_id,
                UserUiGroup.user_id == user_id,
            ),
        )
        .where(
            cloud_groups.c.cloud_id == OpenStackCloud.id,
            UiGroup.organization_id.is_(None),
            or_(
                UiGroup.system_key == ALL_USERS_SYSTEM_KEY,
                UserUiGroup.user_id == user_id,
            ),
        )
        .correlate(OpenStackCloud)
        .exists()
    )
    return select(OpenStackCloud).where(
        OpenStackCloud.enabled.is_(True),
        eligible_user,
        or_(direct_grant, group_grant),
    ).execution_options(populate_existing=True)

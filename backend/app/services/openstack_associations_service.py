# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from typing import TypeVar

from sqlalchemy import Column, Table, select
from sqlalchemy.orm import Session

from app.db import UiGroup, User, UserUiGroup
from app.db.openstack import OpenStackCloud, cloud_groups, cloud_users
from app.db.ui_group import ALL_USERS_SYSTEM_KEY
from app.models.user import UiPrincipalStorageAssociationsPayload
from app.services.association_sync import sync_table_association_links, table_association_ids
from app.services.association_validation import ensure_association_ids_exist, normalize_association_ids


Payload = TypeVar("Payload", bound=UiPrincipalStorageAssociationsPayload)


def _association_table(principal: User | UiGroup) -> tuple[Table, Column[int]]:
    if isinstance(principal, User):
        return cloud_users, cloud_users.c.user_id
    return cloud_groups, cloud_groups.c.group_id


def omit_unchanged_openstack_cloud_links(
    db: Session,
    principal: User | UiGroup,
    payload: Payload,
) -> Payload:
    """Keep a confirmed no-op out of the subsequent authorization and write."""
    if payload.openstack_cloud_ids is None:
        return payload
    table, owner_column = _association_table(principal)
    existing_ids = table_association_ids(
        db, owner_column=owner_column, owner_id=principal.id, target_column=table.c.cloud_id,
    )
    if normalize_association_ids(payload.openstack_cloud_ids) != existing_ids:
        return payload

    from app.services.openstack_service import OpenStackService

    OpenStackService(db).require_enabled()
    # Omit the field from the actual write as well. A concurrent change after
    # this read must not turn an authorized no-op into an unverified mutation.
    return type(payload).model_validate(
        payload.model_dump(exclude_unset=True, exclude={"openstack_cloud_ids"})
    )


def sync_openstack_cloud_links(db: Session, principal: User | UiGroup, target_ids: list[int]) -> None:
    from app.services.openstack_service import OpenStackService

    service = OpenStackService(db)
    service.require_enabled()
    desired_ids = normalize_association_ids(target_ids)
    if desired_ids and principal.organization_id is not None:
        raise ValueError("OpenStack clouds are outside the organization scope.")
    ensure_association_ids_exist(db, OpenStackCloud.id, desired_ids, entity_label="OpenStack clouds")
    table, owner_column = _association_table(principal)
    changed_ids = sync_table_association_links(
        db, table=table, owner_column=owner_column, owner_id=principal.id,
        target_column=table.c.cloud_id, desired_ids=desired_ids,
    )
    if not changed_ids:
        return
    if isinstance(principal, User):
        service.invalidate_user_access({principal.id}, changed_ids)
    elif principal.system_key == ALL_USERS_SYSTEM_KEY:
        service.invalidate_cloud_access(changed_ids)
    else:
        user_ids = set(db.scalars(
            select(UserUiGroup.user_id).where(UserUiGroup.group_id == principal.id)
        ))
        service.invalidate_user_access(user_ids, changed_ids)

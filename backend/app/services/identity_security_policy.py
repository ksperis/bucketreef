# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from collections.abc import Iterable
from typing import TypeVar

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.domain_errors import (
    IdentitySecurityAuthorizationError,
    IdentitySecuritySelfActionError,
)
from app.db import (
    S3Connection,
    UiGroup,
    UiGroupS3Connection,
    User,
)
from app.core.domain_enums import UserRole, is_superadmin_ui_role
from app.models.s3_connection_admin import S3ConnectionAdminUpdate
from app.models.ui_group import UiGroupCreate, UiGroupUpdate
from app.models.user import (
    AccountMembership,
    S3UserMembership,
    UserUpdate,
)
from app.services.association_sync import (
    WorkspaceAccessLink,
    workspace_access_changes,
    workspace_access_removal_changes,
)
from app.services.identity_security_requirements import STANDARD_UI_ROLES
from app.services.s3_connection_endpoint_planner import S3ConnectionEndpointPlan
from app.services.ui_principal_access import principal_access_column_values
from app.utils.connection_rgw_identity import S3ConnectionRgwIdentityPlan


def _workspace_links_changed(
    persisted: Iterable[WorkspaceAccessLink],
    requested: list[AccountMembership] | list[S3UserMembership],
    target_field: str,
    *,
    preserve_hidden_browser: bool = False,
) -> bool:
    by_id = {int(getattr(link, target_field)): link for link in persisted}
    desired = {int(getattr(grant, target_field)): grant for grant in requested}
    if set(desired) - set(by_id):
        return True
    for target_id in set(by_id) - set(desired):
        changes = workspace_access_removal_changes(
            by_id[target_id], preserve_hidden_browser=preserve_hidden_browser,
        )
        if changes is None or changes:
            return True
    return any(workspace_access_changes(by_id[target_id], grant) for target_id, grant in desired.items())


Payload = TypeVar("Payload", UserUpdate, UiGroupUpdate)


def omit_unchanged_workspace_links(
    db: Session, principal: User | UiGroup, payload: Payload,
) -> Payload:
    """Exclude unchanged grants from both step-up authorization and persistence."""
    if payload.account_links is None and payload.s3_user_links is None:
        return payload

    from app.services.app_settings_service import load_app_settings_for_db
    from app.services.effective_access_service import standalone_browser_enabled

    preserve_hidden_browser = not standalone_browser_enabled(load_app_settings_for_db(db).general)
    # A nonempty account replacement also promotes a user whose resulting
    # UI role is ui_none. Keep that operation even when the grants match.
    promotes_user = (
        isinstance(principal, User)
        and isinstance(payload, UserUpdate)
        and bool(payload.account_links)
        and (payload.role or principal.role) == UserRole.UI_NONE.value
    )
    unchanged = set()
    if payload.account_links is not None and not promotes_user and not _workspace_links_changed(
        principal.account_links, payload.account_links, "account_id",
        preserve_hidden_browser=preserve_hidden_browser,
    ):
        unchanged.add("account_links")
    if payload.s3_user_links is not None and not _workspace_links_changed(
        principal.s3_user_links, payload.s3_user_links, "s3_user_id",
        preserve_hidden_browser=preserve_hidden_browser,
    ):
        unchanged.add("s3_user_links")
    if not unchanged:
        return payload
    # Never replay a no-op replacement after a concurrent grant or feature
    # gate change, as that could otherwise mutate access without step-up.
    return type(payload).model_validate(payload.model_dump(exclude_unset=True, exclude=unchanged))


def _principal_access_changed(entity: User | UiGroup, payload: UserUpdate | UiGroupUpdate) -> bool:
    return any(
        requested != bool(getattr(entity, field))
        for field, requested in principal_access_column_values(payload).items()
    )


def _requested_ids_changed(requested, persisted) -> bool:
    if requested is None:
        return False
    return {int(value) for value in requested} != {int(value) for value in persisted}


def _admin_user_scalar_security_changed(user: User, payload: UserUpdate) -> bool:
    return any(
        (
            bool(payload.password),
            payload.email is not None
            and str(payload.email).strip() != str(user.email).strip(),
            payload.role is not None and payload.role != user.role,
            payload.is_active is not None
            and payload.is_active != user.is_active,
        )
    )


def _admin_user_memberships_changed(user: User, payload: UserUpdate) -> bool:
    return _requested_ids_changed(
        payload.s3_connection_ids,
        (link.s3_connection_id for link in user.s3_connection_links if link.manager_access),
    ) or _requested_ids_changed(
        payload.browser_s3_connection_ids,
        (link.s3_connection_id for link in user.s3_connection_links if link.browser_access),
    ) or _requested_ids_changed(
        payload.group_ids,
        (link.group_id for link in user.ui_group_links),
    )


def _principal_workspace_links_changed(
    principal: User | UiGroup,
    payload: UserUpdate | UiGroupUpdate,
) -> bool:
    if (
        isinstance(principal, User)
        and payload.account_links
        and principal.role == UserRole.UI_NONE.value
    ):
        # The association service promotes ui_none to ui_user when account
        # access is persisted, even when the submitted links are unchanged.
        return True
    return (
        payload.account_links is not None
        and _workspace_links_changed(principal.account_links, payload.account_links, "account_id")
    ) or (
        payload.s3_user_links is not None
        and _workspace_links_changed(principal.s3_user_links, payload.s3_user_links, "s3_user_id")
    )


def admin_user_update_requires_step_up(user: User, payload: UserUpdate) -> bool:
    """Return whether an update would change persisted identity or access state."""
    return any(
        (
            _admin_user_scalar_security_changed(user, payload),
            _principal_access_changed(user, payload),
            _principal_workspace_links_changed(user, payload),
            _admin_user_memberships_changed(user, payload),
            payload.openstack_cloud_ids is not None,
        )
    )


def admin_group_create_requires_step_up(payload: UiGroupCreate) -> bool:
    """Return whether group creation introduces access-bearing state."""
    if payload.user_ids or payload.account_links or payload.s3_user_links or payload.s3_connection_ids or payload.browser_s3_connection_ids or payload.openstack_cloud_ids:
        return True
    return any(principal_access_column_values(payload).values())


def admin_group_update_requires_step_up(group: UiGroup, payload: UiGroupUpdate) -> bool:
    """Return whether a group update changes effective access or security state."""
    if _principal_access_changed(group, payload):
        return True
    if _requested_ids_changed(
        payload.user_ids,
        (link.user_id for link in group.user_links),
    ):
        return True
    if _principal_workspace_links_changed(group, payload):
        return True
    if payload.openstack_cloud_ids is not None:
        return True
    return _requested_ids_changed(
        payload.s3_connection_ids,
        (link.s3_connection_id for link in group.s3_connection_links if link.manager_access),
    ) or _requested_ids_changed(
        payload.browser_s3_connection_ids,
        (link.s3_connection_id for link in group.s3_connection_links if link.browser_access),
    )


def _s3_connection_assignments_changed(
    db: Session,
    connection: S3Connection,
    payload: S3ConnectionAdminUpdate,
) -> bool:
    if _requested_ids_changed(
        payload.user_ids,
        (link.user_id for link in connection.user_links if link.manager_access),
    ) or _requested_ids_changed(
        payload.browser_user_ids,
        (link.user_id for link in connection.user_links if link.browser_access),
    ):
        return True
    if payload.group_ids is None and payload.browser_group_ids is None:
        return False
    persisted_group_ids = db.scalars(
        select(UiGroupS3Connection).where(
            UiGroupS3Connection.s3_connection_id == connection.id
        )
    ).all()
    return _requested_ids_changed(
        payload.group_ids, (link.group_id for link in persisted_group_ids if link.manager_access),
    ) or _requested_ids_changed(
        payload.browser_group_ids, (link.group_id for link in persisted_group_ids if link.browser_access),
    )


def admin_s3_connection_update_requires_step_up(
    db: Session,
    connection: S3Connection,
    payload: S3ConnectionAdminUpdate,
    *,
    endpoint_plan: S3ConnectionEndpointPlan | None,
    rgw_identity_plan: S3ConnectionRgwIdentityPlan | None,
) -> bool:
    """Return whether a shared-connection update expands or changes sensitive access state."""
    if payload.remediation_action is not None or payload.credentials is not None:
        return True
    if payload.is_active is True and not connection.is_active:
        return True
    if rgw_identity_plan is not None and not rgw_identity_plan.matches(connection):
        return True
    return _s3_connection_assignments_changed(
        db,
        connection,
        payload,
    ) or (endpoint_plan is not None and not endpoint_plan.matches(connection))


def ensure_actor_can_manage_user(actor: User, target: User, *, allow_self: bool = False) -> None:
    if actor.id == target.id and not allow_self:
        raise IdentitySecuritySelfActionError(
            "You cannot perform this administrative action on your own account"
        )
    if is_superadmin_ui_role(actor.role):
        return
    if target.role not in STANDARD_UI_ROLES:
        raise IdentitySecurityAuthorizationError(
            "Administrators can manage only standard users"
        )


def ensure_actor_can_assign_role(actor: User, role: str) -> None:
    if not is_superadmin_ui_role(actor.role) and role not in STANDARD_UI_ROLES:
        raise IdentitySecurityAuthorizationError(
            "Administrators can assign only standard user roles"
        )


def _active_superadmin_count(db: Session, actor: User) -> int:
    count = db.scalar(
        select(func.count())
        .select_from(User)
        .where(
            User.role == UserRole.UI_SUPERADMIN.value,
            User.is_active.is_(True),
        )
    ) or 0
    actor_is_persisted = db.scalar(
        select(User.id).where(User.id == actor.id).limit(1)
    )
    if (
        actor_is_persisted is None
        and actor.role == UserRole.UI_SUPERADMIN.value
        and actor.is_active
    ):
        count += 1
    return count


def validate_superadmin_update(
    db: Session,
    actor: User,
    target: User,
    payload: UserUpdate,
) -> None:
    next_role = payload.role or target.role
    next_active = target.is_active if payload.is_active is None else payload.is_active
    removes_active_superadmin = (
        target.role == UserRole.UI_SUPERADMIN.value
        and target.is_active
        and (next_role != UserRole.UI_SUPERADMIN.value or not next_active)
    )
    if actor.id == target.id and removes_active_superadmin:
        raise ValueError("A superadmin cannot deactivate or demote their own account")
    if removes_active_superadmin and _active_superadmin_count(db, actor) <= 1:
        raise ValueError("The last active superadmin cannot be deactivated or demoted")


def validate_superadmin_delete(db: Session, actor: User, target: User) -> None:
    if (
        target.role == UserRole.UI_SUPERADMIN.value
        and target.is_active
        and _active_superadmin_count(db, actor) <= 1
    ):
        raise ValueError("The last active superadmin cannot be deleted")

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, TypeVar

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
    UserS3Connection,
    UserUiGroup,
)
from app.core.domain_enums import UserRole, is_superadmin_ui_role
from app.models.s3_connection_admin import S3ConnectionAdminUpdate
from app.models.ui_group import UiGroupCreate, UiGroupUpdate
from app.models.ui_principal_access import UI_PRINCIPAL_ACCESS_FIELD_NAMES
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
from app.services.association_validation import (
    ensure_association_ids_exist,
    ensure_explicit_group_membership,
    ensure_shared_s3_connections,
    normalize_association_ids,
)
from app.services.s3_connection_associations_service import prepare_connection_access
from app.services.identity_security_requirements import STANDARD_UI_ROLES
from app.services.manager_tool_access import MANAGER_TOOL_COLUMNS
from app.services.ui_principal_access import principal_access_column_values, user_access_column_values

if TYPE_CHECKING:
    from app.services.s3_connections_service import S3ConnectionAdminUpdatePlan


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


def _changed_principal_access_fields(entity: User | UiGroup, payload: UserUpdate | UiGroupUpdate) -> set[str]:
    if isinstance(entity, User) and isinstance(payload, UserUpdate):
        requested_values = user_access_column_values(
            payload, role=payload.role or entity.role, reset_role_scoped=False,
        )
    else:
        requested_values = principal_access_column_values(payload)
    changed = {
        field
        for field, requested in requested_values.items()
        if requested != bool(getattr(entity, field))
    }
    tool_columns = set(MANAGER_TOOL_COLUMNS.values())
    if changed & tool_columns:
        # The nested API object replaces all Manager tool grants together.
        changed.difference_update(tool_columns)
        changed.add("manager_tool_access")
    return changed


def omit_unchanged_memberships(
    db: Session, principal: User | UiGroup, payload: Payload,
) -> Payload:
    """Validate memberships and exclude no-op replacements from the write."""
    unchanged = set()
    if isinstance(principal, User):
        membership_field = "group_ids"
        owner_column, target_column = UserUiGroup.user_id, UserUiGroup.group_id
        connection_owner, connection_target = UserS3Connection.user_id, UserS3Connection.s3_connection_id
    else:
        membership_field = "user_ids"
        owner_column, target_column = UserUiGroup.group_id, UserUiGroup.user_id
        connection_owner, connection_target = UiGroupS3Connection.group_id, UiGroupS3Connection.s3_connection_id

    requested = getattr(payload, membership_field)
    if requested is not None:
        desired = normalize_association_ids(requested)
        if isinstance(principal, User):
            ensure_explicit_group_membership(db, desired)
        else:
            if principal.system_key:
                raise ValueError("System groups use implicit membership")
            ensure_association_ids_exist(db, User.id, desired, entity_label="Users")
        existing = set(db.scalars(select(target_column).where(owner_column == principal.id)).all())
        if desired == existing:
            unchanged.add(membership_field)

    ensure_shared_s3_connections(
        db, set(payload.s3_connection_ids or ()) | set(payload.browser_s3_connection_ids or ()),
    )
    manager_ids, browser_ids = prepare_connection_access(
        db, owner_column=connection_owner, owner_id=principal.id, target_column=connection_target,
        manager_ids=payload.s3_connection_ids, browser_ids=payload.browser_s3_connection_ids,
    )
    if payload.s3_connection_ids is not None and manager_ids is None:
        unchanged.add("s3_connection_ids")
    if payload.browser_s3_connection_ids is not None and browser_ids is None:
        unchanged.add("browser_s3_connection_ids")

    if not unchanged:
        return payload
    return type(payload).model_validate(payload.model_dump(exclude_unset=True, exclude=unchanged))


_USER_SECURITY_FIELDS = ("email", "role", "is_active", "password")


def _changed_user_security_fields(user: User, payload: UserUpdate) -> set[str]:
    changed = {
        field for field in ("email", "role", "is_active")
        if getattr(payload, field) is not None and getattr(payload, field) != getattr(user, field)
    }
    if payload.password:
        changed.add("password")
    return changed


def omit_unchanged_security_fields(principal: User | UiGroup, payload: Payload) -> Payload:
    """Keep the same explicit security changes for step-up and persistence."""
    fields = set(UI_PRINCIPAL_ACCESS_FIELD_NAMES)
    changed = _changed_principal_access_fields(principal, payload)
    if isinstance(principal, User) and isinstance(payload, UserUpdate):
        fields.update(_USER_SECURITY_FIELDS)
        changed.update(_changed_user_security_fields(principal, payload))
    unchanged = (fields - changed) & payload.model_fields_set
    if not unchanged:
        return payload
    return type(payload).model_validate(payload.model_dump(exclude_unset=True, exclude=unchanged))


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
            _changed_user_security_fields(user, payload),
            _changed_principal_access_fields(user, payload),
            _principal_workspace_links_changed(user, payload),
            payload.group_ids is not None,
            payload.s3_connection_ids is not None,
            payload.browser_s3_connection_ids is not None,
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
    return any((
        _changed_principal_access_fields(group, payload),
        _principal_workspace_links_changed(group, payload),
        payload.user_ids is not None,
        payload.openstack_cloud_ids is not None,
        payload.s3_connection_ids is not None,
        payload.browser_s3_connection_ids is not None,
    ))


def admin_s3_connection_update_requires_step_up(
    connection: S3Connection,
    payload: S3ConnectionAdminUpdate,
    *,
    plan: S3ConnectionAdminUpdatePlan,
) -> bool:
    """Return whether a shared-connection update expands or changes sensitive access state."""
    if payload.remediation_action is not None or payload.credentials is not None:
        return True
    if payload.is_active is True and not connection.is_active:
        return True
    if plan.rgw_identity is not None and not plan.rgw_identity.matches(connection):
        return True
    return plan.associations.has_changes or (
        plan.endpoint is not None and not plan.endpoint.matches(connection)
    )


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

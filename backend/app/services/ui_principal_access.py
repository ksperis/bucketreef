# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Map explicit UI principal grants between API payloads and persisted columns."""

from app.core.domain_enums import is_admin_ui_role
from app.db import UiGroup, User
from app.models.ui_principal_access import (
    ManagerToolAccess,
    UI_PRINCIPAL_BOOLEAN_ACCESS_FIELD_NAMES,
    UiPrincipalAccessFields,
    UiPrincipalAccessPatchFields,
)
from app.services.manager_tool_access import (
    MANAGER_TOOL_COLUMNS,
    MANAGER_TOOL_ROLES,
    manager_tool_column_values,
    read_manager_tool_access,
)


_MANAGER_ROLE_SCOPED_FIELDS = (
    "can_access_storage_ops",
    "can_create_manual_private_connections",
    "can_provision_managed_private_connections",
    "allow_multisite_endpoint_switching",
)


def principal_access_column_values(
    payload: UiPrincipalAccessFields | UiPrincipalAccessPatchFields,
) -> dict[str, bool]:
    values = {
        field: value
        for field in UI_PRINCIPAL_BOOLEAN_ACCESS_FIELD_NAMES
        if (value := getattr(payload, field)) is not None
    }
    if payload.manager_tool_access is not None:
        values.update(manager_tool_column_values(payload.manager_tool_access))
    return values


def user_access_column_values(
    payload: UiPrincipalAccessFields | UiPrincipalAccessPatchFields,
    *,
    role: str,
    reset_role_scoped: bool = True,
) -> dict[str, bool]:
    values = principal_access_column_values(payload)
    ineligible = set()
    if not is_admin_ui_role(role):
        ineligible.add("can_access_ceph_admin")
    if role not in MANAGER_TOOL_ROLES:
        ineligible.update(_MANAGER_ROLE_SCOPED_FIELDS)
        ineligible.update(MANAGER_TOOL_COLUMNS.values())
    if not reset_role_scoped:
        ineligible.intersection_update(values)
    values.update(dict.fromkeys(ineligible, False))
    return values


def read_principal_access(source: User | UiGroup) -> dict[str, bool | ManagerToolAccess]:
    return {
        **{field: getattr(source, field) for field in UI_PRINCIPAL_BOOLEAN_ACCESS_FIELD_NAMES},
        "manager_tool_access": read_manager_tool_access(source),
    }

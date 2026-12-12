# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

import pytest
from pydantic import ValidationError

from tests.feature_policy_fixtures import enable_manager_features
from app.db import UiGroup, User
from app.core.domain_enums import UserRole
from app.models.ui_group import UiGroupCreate, UiGroupUpdate
from app.models.user import ManagerToolAccess, UserCreate, UserUpdate
from app.services.effective_access_service import EffectiveAccessService
from app.services.identity_security_policy import admin_user_update_requires_step_up
from app.services.manager_tool_access import MANAGER_TOOL_COLUMNS
from app.services.ui_groups_service import UiGroupsService
from app.services.ui_group_query_service import UiGroupQueryService
from app.services.user_output_service import UserOutputService
from app.services.user_provisioning_service import UserProvisioningService
from app.services.user_update_service import UserUpdateService


_TOOLS = ("bucket_compare", "bucket_integrity_check", "bucket_migration", "feature_rules", "bucket_purge")
_GRANTS = [(), _TOOLS, *((tool,) for tool in _TOOLS)]
_PLATFORM_GRANTS = {
    "can_access_ceph_admin": True,
    "can_access_storage_ops": True,
    "can_create_manual_private_connections": True,
    "can_provision_managed_private_connections": True,
    "allow_multisite_endpoint_switching": True,
    "browser_advanced_features_enabled": True,
}


def _access(enabled) -> ManagerToolAccess:
    return ManagerToolAccess(**{tool: tool in enabled for tool in _TOOLS})


def _user_create(**overrides) -> UserCreate:
    payload = {
        "email": "tools@example.com",
        "password": "valid-test-password",
        "role": UserRole.UI_USER.value,
        "can_access_ceph_admin": False,
        "can_access_storage_ops": False,
        "can_create_manual_private_connections": False,
        "can_provision_managed_private_connections": False,
        "allow_multisite_endpoint_switching": False,
        "manager_tool_access": _access(()),
        "browser_advanced_features_enabled": False,
    }
    payload.update(overrides)
    return UserCreate(**payload)


def _group_create(**overrides) -> UiGroupCreate:
    payload = {
        "name": "Tool operators",
        "can_access_ceph_admin": False,
        "can_access_storage_ops": False,
        "can_create_manual_private_connections": False,
        "can_provision_managed_private_connections": False,
        "allow_multisite_endpoint_switching": False,
        "manager_tool_access": _access(()),
        "browser_advanced_features_enabled": False,
    }
    payload.update(overrides)
    return UiGroupCreate(**payload)


def test_manager_tool_contract_covers_exactly_the_persisted_user_and_group_columns():
    assert set(ManagerToolAccess.model_fields) == set(_TOOLS)
    assert MANAGER_TOOL_COLUMNS == {tool: f"can_access_manager_{tool}" for tool in _TOOLS}
    for entity in (User, UiGroup):
        columns = {
            column.name for column in entity.__table__.columns
            if column.name.startswith("can_access_manager_")
        }
        assert columns == set(MANAGER_TOOL_COLUMNS.values())


@pytest.mark.parametrize("entity", ["user", "group"])
@pytest.mark.parametrize("enabled", _GRANTS)
def test_manager_tool_grants_round_trip_create_update_and_output(db_session, entity, enabled):
    initial = _access(enabled)
    if entity == "user":
        service = UserProvisioningService(db_session)
        subject = service.create_user(_user_create(manager_tool_access=initial))
        to_out = UserOutputService(db_session).to_out
        update = UserUpdateService(db_session).update_user
        payload_type = UserUpdate
    else:
        service = UiGroupsService(db_session)
        subject = service.create_group(_group_create(manager_tool_access=initial))
        to_out = UiGroupQueryService(db_session).group_to_out
        update = service.update_group
        payload_type = UiGroupUpdate

    def assert_grants(expected):
        db_session.refresh(subject)
        assert {tool: getattr(subject, f"can_access_manager_{tool}") for tool in _TOOLS} == expected.model_dump()
        assert to_out(subject).manager_tool_access == expected

    assert_grants(initial)
    # Omission preserves persisted grants; explicit null is rejected.
    update(subject.id, payload_type())
    assert_grants(initial)
    with pytest.raises(ValidationError, match="manager_tool_access cannot be null"):
        payload_type(manager_tool_access=None)

    replacement = _access(set(_TOOLS) - set(enabled))
    update(subject.id, payload_type(manager_tool_access=replacement))
    assert_grants(replacement)
    # An explicit empty object resets every tool to its false schema default.
    update(subject.id, payload_type(manager_tool_access={}))
    assert_grants(_access(()))


@pytest.mark.parametrize("role", [role.value for role in UserRole])
def test_user_role_controls_persisted_and_effective_manager_tools(db_session, role):
    requested = _access(_TOOLS)
    service = UserProvisioningService(db_session)
    user = service.create_user(_user_create(
        email="role-tools@example.com", role=role, manager_tool_access=requested,
    ))
    output = UserOutputService(db_session)
    expected = _access(()) if role == UserRole.UI_NONE.value else requested
    assert output.to_out(user).manager_tool_access == expected
    assert EffectiveAccessService(db_session).resolve_user(user).manager_tool_access == expected

    UserUpdateService(db_session).update_user(user.id, UserUpdate(role=UserRole.UI_NONE.value))
    assert output.to_out(user).manager_tool_access == _access(())
    # Promotion does not restore direct grants cleared during demotion.
    UserUpdateService(db_session).update_user(user.id, UserUpdate(role=UserRole.UI_USER.value))
    assert output.to_out(user).manager_tool_access == _access(())


def test_role_masking_does_not_rewrite_group_grants(db_session):
    group_service = UiGroupsService(db_session)
    group = group_service.create_group(_group_create(name="Shared tools", manager_tool_access=_access(_TOOLS)))
    service = UserProvisioningService(db_session)
    user = service.create_user(_user_create(
        email="role-mask@example.com", password="valid-test-password",
        role=UserRole.UI_NONE.value, group_ids=[group.id], manager_tool_access=_access(_TOOLS),
    ))
    output = UserOutputService(db_session)
    assert output.to_out(user).manager_tool_access == _access(())
    assert output.to_out(user).effective_access.manager_tool_access == _access(())
    assert UiGroupQueryService(db_session).group_to_out(group).manager_tool_access == _access(_TOOLS)

    UserUpdateService(db_session).update_user(user.id, UserUpdate(role=UserRole.UI_USER.value))
    assert output.to_out(user).manager_tool_access == _access(())
    assert output.to_out(user).effective_access.manager_tool_access == _access(_TOOLS)


@pytest.mark.parametrize("role", [role.value for role in UserRole])
def test_platform_grants_have_the_same_role_scope_on_create_and_update(db_session, role):
    service = UserProvisioningService(db_session)
    subject = service.create_user(_user_create(role=role, **_PLATFORM_GRANTS))
    output = UserOutputService(db_session)
    update = UserUpdateService(db_session).update_user
    expected = {
        field: role != UserRole.UI_NONE.value for field in _PLATFORM_GRANTS
    }
    expected["can_access_ceph_admin"] = role in (UserRole.UI_ADMIN.value, UserRole.UI_SUPERADMIN.value)
    expected["browser_advanced_features_enabled"] = True

    def assert_grants(grants):
        db_session.refresh(subject)
        assert {field: getattr(subject, field) for field in grants} == grants
        result = output.to_out(subject)
        assert {field: getattr(result, field) for field in grants} == grants

    assert_grants(expected)
    update(subject.id, UserUpdate(**dict.fromkeys(_PLATFORM_GRANTS, False)))
    assert_grants(dict.fromkeys(_PLATFORM_GRANTS, False))
    update(subject.id, UserUpdate(**_PLATFORM_GRANTS))
    assert_grants(expected)
    update(subject.id, UserUpdate(role=UserRole.UI_NONE.value))
    cleared = dict.fromkeys(_PLATFORM_GRANTS, False)
    cleared["browser_advanced_features_enabled"] = True
    assert_grants(cleared)
    update(subject.id, UserUpdate(role=UserRole.UI_SUPERADMIN.value))
    assert_grants(cleared)


def test_group_platform_grants_are_independent_and_preserve_omitted_fields(db_session):
    service = UiGroupsService(db_session)
    group = service.create_group(_group_create(**_PLATFORM_GRANTS))
    output = UiGroupQueryService(db_session).group_to_out
    assert {field: getattr(output(group), field) for field in _PLATFORM_GRANTS} == _PLATFORM_GRANTS

    service.update_group(group.id, UiGroupUpdate(can_access_storage_ops=False))
    expected = {**_PLATFORM_GRANTS, "can_access_storage_ops": False}
    result = output(group)
    assert {field: getattr(result, field) for field in expected} == expected


@pytest.mark.parametrize("role", [UserRole.UI_USER.value, UserRole.UI_NONE.value])
def test_ineligible_direct_grant_requests_are_noops(db_session, role):
    from app.services.identity_security_policy import omit_unchanged_security_fields

    subject = UserProvisioningService(db_session).create_user(_user_create(role=role))
    grants = {"can_access_ceph_admin": True}
    if role == UserRole.UI_NONE.value:
        grants.update({field: True for field in _PLATFORM_GRANTS if field != "browser_advanced_features_enabled"})
        grants["manager_tool_access"] = _access(_TOOLS)
    payload = UserUpdate(**grants)

    assert admin_user_update_requires_step_up(subject, payload) is False
    assert omit_unchanged_security_fields(subject, payload).model_fields_set == set()
    UserUpdateService(db_session).update_user(subject.id, payload)
    db_session.refresh(subject)
    assert subject.can_access_ceph_admin is False
    if role == UserRole.UI_NONE.value:
        assert not any(getattr(subject, field) for field in grants if field != "manager_tool_access")
        assert not any(getattr(subject, column) for column in MANAGER_TOOL_COLUMNS.values())


@pytest.mark.parametrize("tool", _TOOLS)
def test_effective_tools_preserve_direct_and_group_provenance(db_session, tool):
    service = UserProvisioningService(db_session)
    user = service.create_user(_user_create(email="group-tools@example.com"))
    output = UserOutputService(db_session)
    group_service = UiGroupsService(db_session)
    group = group_service.create_group(_group_create(
        name="Tool group", user_ids=[user.id], manager_tool_access=_access((tool,)),
    ))
    inherited = output.to_out(user)
    assert inherited.manager_tool_access == _access(())
    assert inherited.effective_access.manager_tool_access == _access((tool,))
    assert inherited.effective_access.group_manager_tool_access == _access((tool,))

    # Matching an inherited grant still changes the user's persisted direct access.
    grant = UserUpdate(manager_tool_access=_access((tool,)))
    assert admin_user_update_requires_step_up(user, grant) is True
    UserUpdateService(db_session).update_user(user.id, grant)
    assert admin_user_update_requires_step_up(user, grant) is False

    group_service.update_group(group.id, UiGroupUpdate(manager_tool_access={}))
    direct = output.to_out(user)
    assert direct.manager_tool_access == _access((tool,))
    assert direct.effective_access.manager_tool_access == _access((tool,))
    assert direct.effective_access.group_manager_tool_access == _access(())
    UserUpdateService(db_session).update_user(user.id, UserUpdate(manager_tool_access={}))
    assert output.to_out(user).effective_access.manager_tool_access == _access(())


@pytest.mark.parametrize("tool", _TOOLS)
@pytest.mark.parametrize("current", [False, True])
def test_each_tool_change_requires_step_up_but_identical_payload_does_not(db_session, tool, current):
    user = User(email="step-up-tools@example.com", hashed_password="x", role=UserRole.UI_USER.value)
    setattr(user, f"can_access_manager_{tool}", current)
    db_session.add(user)
    db_session.commit()
    same = _access((tool,) if current else ())
    changed = _access(() if current else (tool,))

    assert admin_user_update_requires_step_up(user, UserUpdate()) is False
    assert admin_user_update_requires_step_up(user, UserUpdate(manager_tool_access=same)) is False
    assert admin_user_update_requires_step_up(user, UserUpdate(manager_tool_access=changed)) is True



@pytest.fixture(autouse=True)
def _available_manager_features(db_session):
    enable_manager_features(db_session)

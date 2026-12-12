# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

import pytest

from app.core.domain_errors import (
    IdentitySecurityAuthorizationError,
    IdentitySecuritySelfActionError,
)
from app.db import UiGroup, UiGroupS3Account, UiGroupS3User, User, UserS3Account, UserS3User
from app.core.domain_enums import UserRole
from app.models.ui_group import UiGroupUpdate
from app.models.user import AccountMembership, S3UserMembership, UserUpdate
from app.services.association_sync import update_workspace_access_link
from app.services.identity_security_policy import (
    admin_group_update_requires_step_up,
    admin_user_update_requires_step_up,
    ensure_actor_can_assign_role,
    ensure_actor_can_manage_user,
)


def test_identity_management_policy_uses_domain_errors():
    admin = User(id=1, email="admin@example.test", role=UserRole.UI_ADMIN.value)
    standard = User(id=2, email="user@example.test", role=UserRole.UI_USER.value)
    privileged = User(id=3, email="privileged@example.test", role=UserRole.UI_ADMIN.value)

    ensure_actor_can_manage_user(admin, standard)

    with pytest.raises(
        IdentitySecurityAuthorizationError,
        match="Administrators can manage only standard users",
    ):
        ensure_actor_can_manage_user(admin, privileged)

    with pytest.raises(
        IdentitySecurityAuthorizationError,
        match="Administrators can assign only standard user roles",
    ):
        ensure_actor_can_assign_role(admin, UserRole.UI_ADMIN.value)

    with pytest.raises(
        IdentitySecuritySelfActionError,
        match="You cannot perform this administrative action on your own account",
    ):
        ensure_actor_can_manage_user(admin, admin)


def test_s3_user_browser_access_change_requires_step_up_for_users_and_groups():
    user = User(
        email="policy-user@example.test",
        hashed_password="x",
        role=UserRole.UI_USER.value,
    )
    user.s3_user_links = [
        UserS3User(
            s3_user_id=41,
            allow_manager_browser_data_access=False,
            manager_access=True,
        )
    ]
    group = UiGroup(name="Policy group")
    group.s3_user_links = [
        UiGroupS3User(
            s3_user_id=41,
            allow_manager_browser_data_access=False,
            manager_access=True,
        )
    ]

    unchanged = [
        S3UserMembership(
            manager_access=True,
            s3_user_id=41,
            allow_manager_browser_data_access=False,
        )
    ]
    expanded = [
        S3UserMembership(
            manager_access=True,
            s3_user_id=41,
            allow_manager_browser_data_access=True,
        )
    ]

    assert admin_user_update_requires_step_up(
        user,
        UserUpdate(s3_user_links=unchanged),
    ) is False
    assert admin_group_update_requires_step_up(
        group,
        UiGroupUpdate(s3_user_links=unchanged),
    ) is False
    assert admin_user_update_requires_step_up(
        user,
        UserUpdate(s3_user_links=expanded),
    ) is True
    assert admin_group_update_requires_step_up(
        group,
        UiGroupUpdate(s3_user_links=expanded),
    ) is True


def test_account_browser_access_change_requires_step_up_for_users_and_groups():
    user = User(
        email="policy-account-user@example.test",
        hashed_password="x",
        role=UserRole.UI_USER.value,
    )
    user.account_links = [
        UserS3Account(
            account_id=51,
            manager_role="account_administrator",
            portal_role=None,
            allow_manager_browser_data_access=False,
        )
    ]
    group = UiGroup(name="Policy account group")
    group.account_links = [
        UiGroupS3Account(
            account_id=51,
            manager_role="account_administrator",
            portal_role=None,
            allow_manager_browser_data_access=False,
        )
    ]

    unchanged = [
        AccountMembership(
            account_id=51,
            manager_role="account_administrator",
            portal_role=None,
            allow_manager_browser_data_access=False,
        )
    ]
    expanded = [
        AccountMembership(
            account_id=51,
            manager_role="account_administrator",
            portal_role=None,
            allow_manager_browser_data_access=True,
        )
    ]

    assert admin_user_update_requires_step_up(
        user,
        UserUpdate(account_links=unchanged),
    ) is False
    assert admin_group_update_requires_step_up(
        group,
        UiGroupUpdate(account_links=unchanged),
    ) is False
    assert admin_user_update_requires_step_up(
        user,
        UserUpdate(account_links=expanded),
    ) is True
    assert admin_group_update_requires_step_up(
        group,
        UiGroupUpdate(account_links=expanded),
    ) is True


@pytest.mark.parametrize("principal_type", ["user", "group"])
@pytest.mark.parametrize("association_type", ["account", "s3_user"])
def test_omitted_browser_mode_preserves_access_without_step_up(principal_type, association_type):
    if principal_type == "user":
        principal = User(role=UserRole.UI_USER.value)
        payload_model = UserUpdate
        requires_step_up = admin_user_update_requires_step_up
        account_link_model = UserS3Account
        s3_user_link_model = UserS3User
    else:
        principal = UiGroup()
        payload_model = UiGroupUpdate
        requires_step_up = admin_group_update_requires_step_up
        account_link_model = UiGroupS3Account
        s3_user_link_model = UiGroupS3User

    if association_type == "account":
        membership = AccountMembership
        link_model = account_link_model
        link_field = "account_links"
        mode = "personal_iam"
        other_mode = "account_root"
        values = {"account_id": 51, "manager_role": "account_administrator", "portal_role": None}
    else:
        membership = S3UserMembership
        link_model = s3_user_link_model
        link_field = "s3_user_links"
        mode = "personal_key"
        other_mode = "shared_key"
        values = {"s3_user_id": 41, "manager_access": True}

    values["allow_manager_browser_data_access"] = False
    link = link_model(**values, browser_mode=mode)
    setattr(principal, link_field, [link])

    def update(**changes):
        return payload_model(**{link_field: [membership(**(values | changes))]})

    assert requires_step_up(principal, update()) is False
    assert requires_step_up(principal, update(browser_mode=mode)) is False
    assert requires_step_up(principal, update(browser_mode=other_mode)) is True
    assert requires_step_up(principal, update(browser_mode=None)) is True
    assert requires_step_up(principal, update(allow_manager_browser_data_access=True)) is True
    assert requires_step_up(principal, payload_model(**{link_field: []})) is True

    update_workspace_access_link(link, membership(**values))
    assert link.browser_mode == mode
    update_workspace_access_link(link, membership(**values, browser_mode=None))
    assert link.browser_mode is None

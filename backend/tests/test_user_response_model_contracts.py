# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

import pytest
from pydantic import ValidationError

from app.models.account_access import AccountAccessGrant, S3UserAccessGrant
from app.models.ui_group import UiGroupAvatar, UiGroupOut
from app.models.user import (
    EffectiveAccountGroupSource,
    EffectiveAccountMembership,
    EffectiveAccountRoleProvenance,
    EffectiveUserAccess,
    LinkedS3Connection,
    LinkedS3ConnectionGrant,
    UserAssociationDetail,
    UserAvatar,
    UserOut,
    UserSummary,
)


def test_s3_user_grant_requires_explicit_manager_access() -> None:
    with pytest.raises(ValidationError, match="manager_access"):
        S3UserAccessGrant.model_validate({"allow_manager_browser_data_access": False})

    grant = S3UserAccessGrant.model_validate({
        "manager_access": False,
        "browser_mode": "personal_key",
        "allow_manager_browser_data_access": False,
    })
    assert grant.manager_access is False


def test_shared_connection_grants_require_both_flags() -> None:
    assert set(LinkedS3Connection.model_json_schema()["required"]) == {"id", "name"}
    assert set(LinkedS3ConnectionGrant.model_json_schema()["required"]) == {
        "id", "name", "manager_access", "browser_access",
    }
    with pytest.raises(ValidationError):
        LinkedS3ConnectionGrant(id=1, name="shared")
    grant = LinkedS3ConnectionGrant(
        id=1, name="shared", manager_access=False, browser_access=True,
    )
    assert grant.manager_access is False
    assert grant.browser_access is True


def test_user_avatar_requires_complete_canonical_payload() -> None:
    assert set(UserAvatar.model_json_schema()["required"]) == {
        "preference",
        "source",
        "url",
        "initials",
        "updated_at",
    }


def test_ui_group_avatar_requires_complete_canonical_payload() -> None:
    assert set(UiGroupAvatar.model_json_schema()["required"]) == {
        "source",
        "initials",
        "icon",
        "url",
        "updated_at",
    }


def test_user_association_detail_requires_complete_canonical_payload() -> None:
    schema = UserAssociationDetail.model_json_schema()

    assert set(schema["required"]) == {
        "id",
        "email",
        "full_name",
        "avatar",
    }
    assert "allow_manager_browser_data_access" not in schema["properties"]


def test_user_summary_requires_complete_canonical_payload() -> None:
    schema = UserSummary.model_json_schema()

    assert set(schema["required"]) == {
        "id",
        "email",
        "full_name",
        "avatar",
        "role",
    }
    assert "iam_username" not in schema["properties"]


def test_effective_account_group_source_requires_complete_canonical_payload() -> None:
    assert set(EffectiveAccountGroupSource.model_json_schema()["required"]) == {
        "group_id",
        "group_name",
        "manager_role",
        "portal_role",
        "determines_effective_manager_role",
        "determines_effective_portal_role",
        "allow_manager_browser_data_access",
    }


def test_effective_account_membership_exposes_roles_without_standalone_browser_mode() -> None:
    schema = EffectiveAccountMembership.model_json_schema()
    assert set(schema["required"]) == {
        "account_id", "manager_role", "portal_role", "allow_manager_browser_data_access", "provenance",
    }
    assert "browser_mode" not in schema["properties"]
    grant = AccountAccessGrant(
        manager_role=None,
        portal_role=None,
        allow_manager_browser_data_access=False,
        browser_mode="personal_iam",
    )
    assert grant.browser_mode == "personal_iam"


def test_effective_account_role_provenance_requires_complete_canonical_payload() -> None:
    assert set(EffectiveAccountRoleProvenance.model_json_schema()["required"]) == {
        "direct_manager_role",
        "direct_portal_role",
        "direct_determines_effective_manager_role",
        "direct_determines_effective_portal_role",
        "direct_allow_manager_browser_data_access",
        "groups",
    }


def test_effective_user_access_requires_complete_canonical_payload() -> None:
    assert set(EffectiveUserAccess.model_json_schema()["required"]) == {
        "can_access_ceph_admin",
        "can_access_storage_ops",
        "can_create_manual_private_connections",
        "can_provision_managed_private_connections",
        "group_can_access_ceph_admin",
        "group_can_access_storage_ops",
        "group_can_create_manual_private_connections",
        "group_can_provision_managed_private_connections",
        "group_allow_multisite_endpoint_switching",
        "group_browser_advanced_features_enabled",
        "has_owned_private_connections",
        "manager_tool_access",
        "group_manager_tool_access",
        "browser_advanced_features_enabled",
        "allow_multisite_endpoint_switching",
        "account_links",
        "s3_user_details",
        "s3_connection_details",
    }


def test_user_output_requires_complete_canonical_payload() -> None:
    assert set(UserOut.model_json_schema()["required"]) == {
        "id",
        "email",
        "full_name",
        "picture_url",
        "avatar",
        "has_local_password",
        "is_active",
        "is_admin",
        "role",
        "can_access_ceph_admin",
        "can_access_storage_ops",
        "can_create_manual_private_connections",
        "can_provision_managed_private_connections",
        "manager_tool_access",
        "browser_advanced_features_enabled",
        "allow_multisite_endpoint_switching",
        "ui_language",
        "quota_alerts_enabled",
        "quota_alerts_global_watch",
        "ui_preferences",
        "account_details",
        "account_links",
        "group_details",
        "s3_user_links",
        "s3_user_details",
        "s3_connection_details",
        "openstack_cloud_details",
        "effective_access",
        "last_login_at",
    }


def test_ui_group_output_requires_complete_canonical_payload() -> None:
    assert set(UiGroupOut.model_json_schema()["required"]) == {
        "id",
        "name",
        "system_key",
        "description",
        "avatar",
        "can_access_ceph_admin",
        "can_access_storage_ops",
        "can_create_manual_private_connections",
        "can_provision_managed_private_connections",
        "manager_tool_access",
        "browser_advanced_features_enabled",
        "allow_multisite_endpoint_switching",
        "user_details",
        "account_details",
        "account_links",
        "s3_user_links",
        "s3_user_details",
        "s3_connection_details",
        "openstack_cloud_details",
        "created_at",
        "updated_at",
    }

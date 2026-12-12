# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

import pytest
from pydantic import ValidationError

from app.models.ui_group import UiGroupCreate, UiGroupUpdate
from app.models.user import UserCreate, UserSelfUpdate, UserUpdate


_STORAGE_ASSOCIATION_FIELDS = (
    "account_links",
    "s3_user_links",
    "s3_connection_ids",
    "browser_s3_connection_ids",
    "openstack_cloud_ids",
)

_CREATE_ACCESS = {
    "can_access_ceph_admin": False,
    "can_access_storage_ops": False,
    "can_create_manual_private_connections": False,
    "can_provision_managed_private_connections": False,
    "allow_multisite_endpoint_switching": False,
    "manager_tool_access": {},
    "browser_advanced_features_enabled": False,
}


@pytest.mark.parametrize(
    ("model", "required"),
    [
        (
            UserCreate,
            {
                "email": "create-contract@example.com",
                "password": "valid-test-password",
                "role": "ui_user",
            },
        ),
        (UiGroupCreate, {"name": "create-contract"}),
    ],
)
def test_principal_create_defaults_storage_associations_to_empty(model, required) -> None:
    payload = {**required, **_CREATE_ACCESS}
    created = model.model_validate(payload)
    for field in _STORAGE_ASSOCIATION_FIELDS:
        assert getattr(created, field) == []
        assert field not in created.model_fields_set
        with pytest.raises(ValidationError):
            model.model_validate({**payload, field: None})


@pytest.mark.parametrize("model", [UserUpdate, UiGroupUpdate])
@pytest.mark.parametrize("field", _STORAGE_ASSOCIATION_FIELDS)
def test_principal_patch_distinguishes_omitted_and_empty_storage_associations(model, field) -> None:
    omitted = model.model_validate({})
    assert getattr(omitted, field) is None
    assert field not in omitted.model_fields_set

    updated = model.model_validate({field: []})
    assert getattr(updated, field) == []
    assert updated.model_fields_set == {field}
    with pytest.raises(ValidationError, match=rf"{field} cannot be null"):
        model.model_validate({field: None})


@pytest.mark.parametrize(
    "field",
    [
        "email",
        "avatar_preference",
        "quota_alerts_enabled",
        "quota_alerts_global_watch",
        "password",
        "role",
        "is_active",
        "can_access_ceph_admin",
        "can_access_storage_ops",
        "can_create_manual_private_connections",
        "can_provision_managed_private_connections",
        "allow_multisite_endpoint_switching",
        "manager_tool_access",
        "browser_advanced_features_enabled",
        "group_ids",
    ],
)
def test_user_update_rejects_null_for_concrete_mutations(field: str) -> None:
    with pytest.raises(ValidationError, match=rf"{field} cannot be null"):
        UserUpdate.model_validate({field: None})


@pytest.mark.parametrize("field", ["full_name", "ui_language"])
def test_user_update_preserves_explicit_nullable_resets(field: str) -> None:
    payload = UserUpdate.model_validate({field: None})

    assert field in payload.model_fields_set
    assert getattr(payload, field) is None


@pytest.mark.parametrize(
    "field",
    [
        "avatar_preference",
        "quota_alerts_enabled",
        "quota_alerts_global_watch",
        "ui_preferences",
        "current_password",
        "new_password",
    ],
)
def test_self_update_rejects_null_for_concrete_mutations(field: str) -> None:
    with pytest.raises(ValidationError, match=rf"{field} cannot be null"):
        UserSelfUpdate.model_validate({field: None})


@pytest.mark.parametrize("field", ["full_name", "ui_language"])
def test_self_update_preserves_explicit_nullable_resets(field: str) -> None:
    payload = UserSelfUpdate.model_validate({field: None})

    assert field in payload.model_fields_set
    assert getattr(payload, field) is None


@pytest.mark.parametrize(
    "field",
    [
        "name",
        "avatar_source",
        "can_access_ceph_admin",
        "can_access_storage_ops",
        "can_create_manual_private_connections",
        "can_provision_managed_private_connections",
        "allow_multisite_endpoint_switching",
        "manager_tool_access",
        "browser_advanced_features_enabled",
        "user_ids",
    ],
)
def test_group_update_rejects_null_for_concrete_mutations(field: str) -> None:
    with pytest.raises(ValidationError, match=rf"{field} cannot be null"):
        UiGroupUpdate.model_validate({field: None})


@pytest.mark.parametrize("field", ["description", "avatar_icon"])
def test_group_update_preserves_explicit_nullable_resets(field: str) -> None:
    payload = UiGroupUpdate.model_validate({field: None})

    assert field in payload.model_fields_set
    assert getattr(payload, field) is None

# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

import pytest
from pydantic import ValidationError

from app.models.s3_account import (
    AccountGroupLink,
    AccountGroupLinkInput,
    AccountUserLink,
    AccountUserLinkInput,
    S3Account,
    S3AccountCreate,
    S3AccountSummary,
    S3AccountUpdate,
)


def test_s3_account_responses_require_complete_canonical_payloads() -> None:
    assert set(AccountUserLink.model_json_schema()["required"]) == {
        "manager_role",
        "portal_role",
        "allow_manager_browser_data_access",
        "user_id",
        "user_email",
        "user_full_name",
        "user_avatar",
    }
    assert set(AccountGroupLink.model_json_schema()["required"]) == {
        "manager_role",
        "portal_role",
        "allow_manager_browser_data_access",
        "group_id",
        "group_name",
        "group_description",
        "group_avatar",
    }
    assert set(S3Account.model_json_schema()["required"]) == {
        "id",
        "name",
        "description",
        "rgw_account_id",
        "rgw_tenant",
        "organization_id",
        "organization_name",
        "quota_max_size_bytes",
        "quota_max_objects",
        "max_buckets",
        "max_users",
        "max_roles",
        "max_groups",
        "email",
        "used_bytes",
        "used_objects",
        "user_links",
        "group_links",
        "bucket_count",
        "rgw_user_count",
        "rgw_user_uids",
        "rgw_topic_count",
        "rgw_topics",
        "storage_endpoint_id",
        "storage_endpoint_name",
        "storage_endpoint_url",
        "storage_endpoint_is_default",
        "storage_endpoint_capabilities",
        "allow_bucket_quota_management",
        "allow_access_key_metadata",
        "allow_access_key_expiration",
        "allow_activity_history",
        "allow_rgw_usage_metrics",
        "allow_cost_estimation",
        "allow_bucket_usage_stats",
        "allow_bucket_usage_stats_collection",
        "allow_multisite_endpoint_switching",
        "allow_manager_browser_data_access_for_all_admins",
        "tags",
    }
    assert set(S3AccountSummary.model_json_schema()["required"]) == {
        "id",
        "name",
        "description",
        "rgw_account_id",
        "rgw_tenant",
        "organization_id",
        "organization_name",
        "user_links",
        "group_links",
        "storage_endpoint_id",
        "storage_endpoint_name",
        "storage_endpoint_url",
        "storage_endpoint_is_default",
        "storage_endpoint_capabilities",
        "allow_bucket_quota_management",
        "allow_access_key_metadata",
        "allow_access_key_expiration",
        "allow_activity_history",
        "allow_rgw_usage_metrics",
        "allow_cost_estimation",
        "allow_bucket_usage_stats",
        "allow_bucket_usage_stats_collection",
        "allow_multisite_endpoint_switching",
        "allow_manager_browser_data_access_for_all_admins",
        "tags",
    }


def test_s3_account_create_requires_explicit_rgw_tenant() -> None:
    payload = {"name": "example", "storage_endpoint_id": 1}
    with pytest.raises(ValidationError):
        S3AccountCreate.model_validate(payload)
    with pytest.raises(ValidationError):
        S3AccountCreate.model_validate({**payload, "rgw_tenant": None})
    assert S3AccountCreate.model_validate({**payload, "rgw_tenant": ""}).rgw_tenant == ""


def test_s3_account_update_uses_minimal_association_inputs() -> None:
    payload = S3AccountUpdate(
        user_links=[
            {
                "user_id": 12,
                "manager_role": "account_administrator",
                "portal_role": None,
                "allow_manager_browser_data_access": False,
            }
        ],
        group_links=[
            {
                "group_id": 34,
                "manager_role": None,
                "portal_role": "portal_user",
                "allow_manager_browser_data_access": False,
            }
        ],
    )
    assert payload.user_links is not None
    assert payload.user_links[0].user_id == 12
    assert payload.user_links[0].allow_manager_browser_data_access is False
    assert payload.group_links is not None
    assert payload.group_links[0].group_id == 34
    assert payload.group_links[0].allow_manager_browser_data_access is False


@pytest.mark.parametrize(
    "field_name",
    ["name", "storage_endpoint_id", "user_links", "group_links", "tags"],
)
def test_s3_account_update_rejects_null_for_non_nullable_fields(field_name: str) -> None:
    with pytest.raises(ValidationError, match=f"{field_name} cannot be null"):
        S3AccountUpdate.model_validate({field_name: None})


def test_s3_account_update_keeps_explicit_nullable_email() -> None:
    payload = S3AccountUpdate(email=None)

    assert payload.email is None
    assert payload.model_fields_set == {"email"}


@pytest.mark.parametrize("field_name", ["max_buckets", "max_users", "max_roles", "max_groups"])
def test_s3_account_update_validates_non_negative_integer_limits(field_name: str) -> None:
    assert getattr(S3AccountUpdate.model_validate({field_name: 0}), field_name) == 0
    assert getattr(S3AccountUpdate.model_validate({field_name: None}), field_name) is None
    with pytest.raises(ValidationError):
        S3AccountUpdate.model_validate({field_name: -1})
    with pytest.raises(ValidationError):
        S3AccountUpdate.model_validate({field_name: 1.5})


@pytest.mark.parametrize(
    ("model_type", "payload"),
    [
        (
            AccountUserLinkInput,
            {"user_id": 12, "manager_role": "account_administrator", "portal_role": None},
        ),
        (
            AccountGroupLinkInput,
            {"group_id": 34, "manager_role": None, "portal_role": "portal_user"},
        ),
    ],
)
def test_s3_account_association_inputs_require_explicit_browser_access(
    model_type,
    payload,
) -> None:
    with pytest.raises(ValidationError):
        model_type.model_validate(payload)
    with pytest.raises(ValidationError):
        model_type.model_validate({**payload, "allow_manager_browser_data_access": None})

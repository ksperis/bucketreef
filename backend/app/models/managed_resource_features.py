# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from typing import Literal

from app.models.base import ApiModel


AccountFeatureKey = Literal[
    "bucket_quota_management",
    "access_key_metadata",
    "access_key_expiration",
    "activity_history",
    "rgw_usage_metrics",
    "cost_estimation",
    "bucket_usage_stats",
    "bucket_usage_stats_collection",
    "rgw_multisite_endpoint_switching",
    "manager_browser_data_access",
]

UserFeatureKey = Literal[
    "bucket_quota_management",
    "ceph_s3_user_keys",
    "access_key_metadata",
    "access_key_expiration",
    "activity_history",
    "rgw_usage_metrics",
    "cost_estimation",
    "bucket_usage_stats",
    "bucket_usage_stats_collection",
    "rgw_multisite_endpoint_switching",
    "manager_browser_data_access",
]

ConnectionFeatureKey = Literal["activity_history"]


class ManagedS3ResourceFeatures(ApiModel):
    """Persisted feature overrides of an account; an absent key inherits the platform policy."""

    feature_overrides: dict[AccountFeatureKey, bool | None]


class ManagedS3UserFeatures(ManagedS3ResourceFeatures):
    feature_overrides: dict[UserFeatureKey, bool | None]


class ManagedS3ResourceFeatureOverrides(ApiModel):
    """Update payload: absent keys are unchanged, null restores inheritance."""

    feature_overrides: dict[AccountFeatureKey, bool | None] | None = None


class ManagedS3UserFeatureOverrides(ManagedS3ResourceFeatureOverrides):
    feature_overrides: dict[UserFeatureKey, bool | None] | None = None
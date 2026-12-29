# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Configuration resolution shared by resource editors and execution services."""

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.base import ApiModel
from app.db import S3Account, S3Connection, S3User
from app.models.app_settings import AppSettings
from app.models.feature_policy import (
    FeaturePolicy,
    FeatureState,
    ManagerFeaturePolicies,
    ProjectCollectionPolicies,
    ProjectFeaturePolicies,
    resolve_feature_policy,
)
from app.services.s3_execution_context import S3ExecutionContext

@dataclass(frozen=True)
class ResourceFeature:
    """One persisted feature-override axis shared by the resource editors.

    ``key`` is the ``feature_overrides`` JSON key and the resolved-state key;
    ``policy_attr`` names the attribute on the policy model of
    ``policy_group`` when it differs from ``key`` (the project-collection
    policies expose ``bucket_usage_stats``).
    """

    key: str
    policy_group: str
    resource_kinds: frozenset[str]
    policy_attr: str | None = None

    @property
    def policy_attribute(self) -> str:
        return self.policy_attr or self.key


MANAGER_FEATURE_GROUP = "manager"
PROJECT_FEATURE_GROUP = "project"
PROJECT_COLLECTION_FEATURE_GROUP = "project_collection"

MULTISITE_ENDPOINT_SWITCHING_FEATURE = "rgw_multisite_endpoint_switching"

ACCOUNT_RESOURCE_KIND = "account"
USER_RESOURCE_KIND = "user"
CONNECTION_RESOURCE_KIND = "connection"

ACCOUNT_AND_USER_KINDS = frozenset({ACCOUNT_RESOURCE_KIND, USER_RESOURCE_KIND})
ALL_RESOURCE_KINDS = frozenset(
    {ACCOUNT_RESOURCE_KIND, USER_RESOURCE_KIND, CONNECTION_RESOURCE_KIND}
)

RESOURCE_FEATURES: tuple[ResourceFeature, ...] = (
    ResourceFeature(
        "bucket_quota_management",
        MANAGER_FEATURE_GROUP,
        ACCOUNT_AND_USER_KINDS,
    ),
    ResourceFeature(
        "ceph_s3_user_keys",
        MANAGER_FEATURE_GROUP,
        frozenset({USER_RESOURCE_KIND}),
    ),
    ResourceFeature(
        "access_key_metadata",
        MANAGER_FEATURE_GROUP,
        ACCOUNT_AND_USER_KINDS,
    ),
    ResourceFeature(
        "access_key_expiration",
        MANAGER_FEATURE_GROUP,
        ACCOUNT_AND_USER_KINDS,
    ),
    ResourceFeature(
        "cost_estimation",
        MANAGER_FEATURE_GROUP,
        ACCOUNT_AND_USER_KINDS,
    ),
    ResourceFeature(
        "manager_browser_data_access",
        MANAGER_FEATURE_GROUP,
        ACCOUNT_AND_USER_KINDS,
    ),
    ResourceFeature(
        "activity_history",
        MANAGER_FEATURE_GROUP,
        ALL_RESOURCE_KINDS,
    ),
    ResourceFeature(
        "rgw_usage_metrics",
        MANAGER_FEATURE_GROUP,
        ACCOUNT_AND_USER_KINDS,
    ),
    ResourceFeature(
        MULTISITE_ENDPOINT_SWITCHING_FEATURE,
        MANAGER_FEATURE_GROUP,
        ACCOUNT_AND_USER_KINDS,
    ),
    ResourceFeature(
        "bucket_usage_stats",
        PROJECT_FEATURE_GROUP,
        ACCOUNT_AND_USER_KINDS,
    ),
    ResourceFeature(
        "bucket_usage_stats_collection",
        PROJECT_COLLECTION_FEATURE_GROUP,
        ACCOUNT_AND_USER_KINDS,
        policy_attr="bucket_usage_stats",
    ),
)


def _features_in_group(policy_group: str) -> tuple[ResourceFeature, ...]:
    return tuple(
        feature for feature in RESOURCE_FEATURES if feature.policy_group == policy_group
    )


def _generic_manager_features() -> tuple[ResourceFeature, ...]:
    """Manager features validated by the generic override validator.

    ``rgw_multisite_endpoint_switching`` has its own additive-grant validator
    and error message, so it is excluded here.
    """
    return tuple(
        feature
        for feature in _features_in_group(MANAGER_FEATURE_GROUP)
        if feature.key != MULTISITE_ENDPOINT_SWITCHING_FEATURE
    )


def _resource_state_features() -> tuple[ResourceFeature, ...]:
    """Manager features resolved by ``manager_resource_states``.

    Activity history resolves against the activity resource (which may be the
    shared connection) and RGW usage metrics has its own resolver, so both
    are excluded here, alongside the additive multisite grant.
    """
    excluded = {
        MULTISITE_ENDPOINT_SWITCHING_FEATURE,
        "activity_history",
        "rgw_usage_metrics",
    }
    return tuple(
        feature
        for feature in _features_in_group(MANAGER_FEATURE_GROUP)
        if feature.key not in excluded
    )

ManagerSubjectResource = S3Account | S3User
ManagerActivityResource = ManagerSubjectResource | S3Connection
ManagerUsageMetricsResource = ManagerSubjectResource
ProjectUsageResource = ManagerSubjectResource


def resource_feature_override(
    resource: S3Account | S3User | S3Connection | None,
    feature_key: str,
) -> bool | None:
    """Read one persisted feature override; an absent key inherits the policy."""
    if resource is None:
        return None
    return (resource.feature_overrides or {}).get(feature_key)


def merge_feature_overrides(
    current: dict | None,
    patch: dict | None,
) -> dict:
    """Merge payload entries into the stored overrides.

    A ``null`` (or missing) entry restores platform inheritance and is dropped
    from the stored dictionary; booleans are explicit overrides.
    """
    merged = dict(current or {})
    for key, value in (patch or {}).items():
        if value is None:
            merged.pop(key, None)
        else:
            merged[key] = value
    return merged


def _payload_overrides(
    payload: ApiModel,
    features: Sequence[ResourceFeature],
) -> list[tuple[ResourceFeature, bool | None]]:
    patch = getattr(payload, "feature_overrides", None) or {}
    features_by_key = {feature.key: feature for feature in features}
    return [
        (features_by_key[key], value)
        for key, value in patch.items()
        if key in features_by_key
    ]


def _validate_overrides(
    payload: ApiModel,
    policies: ManagerFeaturePolicies | ProjectFeaturePolicies | ProjectCollectionPolicies,
    features: Sequence[ResourceFeature],
    current: S3Account | S3User | S3Connection | None,
    *,
    error_message: str,
) -> None:
    for feature, value in _payload_overrides(payload, features):
        if (
            value is True
            and getattr(policies, feature.policy_attribute) == FeaturePolicy.DISABLED
            and resource_feature_override(current, feature.key) is not True
        ):
            raise ValueError(error_message)


def apply_resource_feature_overrides(
    payload: ApiModel,
    resource: S3Account | S3User | S3Connection,
) -> None:
    """Persist only feature overrides explicitly present in an update payload."""
    patch = getattr(payload, "feature_overrides", None)
    if patch is None:
        return
    resource.feature_overrides = merge_feature_overrides(
        resource.feature_overrides,
        patch,
    )


def validate_multisite_endpoint_switching_override(
    payload: ApiModel,
    policies: ManagerFeaturePolicies,
    current: S3Account | S3User,
) -> None:
    patch = getattr(payload, "feature_overrides", None) or {}
    if MULTISITE_ENDPOINT_SWITCHING_FEATURE not in patch:
        return
    value = patch[MULTISITE_ENDPOINT_SWITCHING_FEATURE]
    policy = policies.rgw_multisite_endpoint_switching
    if (
        value is True
        and policy == FeaturePolicy.DISABLED
        and resource_feature_override(
            current,
            MULTISITE_ENDPOINT_SWITCHING_FEATURE,
        ) is not True
    ):
        raise ValueError("RGW multisite endpoint switching is disabled by the platform")


def multisite_endpoint_switching_resource_state(
    policies: ManagerFeaturePolicies,
    resource: S3Account | S3User | None,
) -> FeatureState:
    if isinstance(resource, (S3Account, S3User)):
        return resolve_feature_policy(
            policies.rgw_multisite_endpoint_switching,
            resource_feature_override(resource, MULTISITE_ENDPOINT_SWITCHING_FEATURE),
        )
    return FeatureState(
        enabled=False,
        source="platform",
        blocked_reason="unsupported_context",
    )


def multisite_endpoint_switching_allowed(
    policies: ManagerFeaturePolicies,
    resource: S3Account | S3User | None,
    *,
    principal_allowed: bool,
) -> bool:
    """Resolve the additive principal OR Account/User multisite grant."""
    return principal_allowed or multisite_endpoint_switching_resource_state(
        policies,
        resource,
    ).enabled


def manager_browser_automatic_access_state(
    policies: ManagerFeaturePolicies,
    resource: S3Account | S3User,
) -> FeatureState:
    """Resolve the automatic all-administrators Manager Browser grant."""
    return resolve_feature_policy(
        policies.manager_browser_data_access,
        resource_feature_override(resource, "manager_browser_data_access"),
    )


def validate_manager_overrides(
    payload: ApiModel,
    policies: ManagerFeaturePolicies,
    current: S3Account | S3User | S3Connection | None = None,
) -> None:
    _validate_overrides(
        payload,
        policies,
        _generic_manager_features(),
        current,
        error_message="This feature is disabled by the platform",
    )


def validate_project_overrides(
    payload: ApiModel,
    policies: ProjectFeaturePolicies,
    current: ProjectUsageResource | None = None,
) -> None:
    _validate_overrides(
        payload,
        policies,
        _features_in_group(PROJECT_FEATURE_GROUP),
        current,
        error_message="This feature is disabled by the platform",
    )


def validate_project_collection_overrides(
    payload: ApiModel,
    policies: ProjectCollectionPolicies,
    current: ProjectUsageResource | None = None,
) -> None:
    _validate_overrides(
        payload,
        policies,
        _features_in_group(PROJECT_COLLECTION_FEATURE_GROUP),
        current,
        error_message="This collection is disabled by the platform",
    )


def validate_subject_feature_overrides(
    payload: ApiModel,
    settings: AppSettings,
    current: ManagerSubjectResource,
) -> None:
    """Validate every persisted feature override supported by Account/User updates."""
    validate_manager_overrides(payload, settings.manager.feature_policies, current)
    validate_multisite_endpoint_switching_override(
        payload,
        settings.manager.feature_policies,
        current,
    )
    validate_project_overrides(
        payload,
        settings.general.project_feature_policies,
        current,
    )
    validate_project_collection_overrides(
        payload,
        settings.general.project_collection_policies,
        current,
    )


def project_account_resource(db: Session, context: S3ExecutionContext) -> S3Account | None:
    if context.context_kind in {"account", "portal_account", "session"}:
        if isinstance(context.id, int):
            account = db.get(S3Account, context.id)
            if account is not None:
                return account
        if context.rgw_account_id:
            return db.scalars(
                select(S3Account).where(
                    S3Account.rgw_account_id == context.rgw_account_id
                )
            ).first()
    return None


def project_usage_resource(
    db: Session,
    context: S3ExecutionContext,
) -> ProjectUsageResource | None:
    if context.context_kind == "s3_user" and context.s3_user_id is not None:
        if context.source_s3_user is not None:
            return context.source_s3_user
        return db.get(S3User, context.s3_user_id)
    return project_account_resource(db, context)


def manager_subject_resource(
    db: Session,
    context: S3ExecutionContext,
) -> ManagerSubjectResource | None:
    """Resolve the durable account or S3 user selected in a Manager context."""
    if context.context_kind == "account" and isinstance(context.id, int):
        return context.source_account or db.get(S3Account, context.id)
    if context.context_kind == "s3_user" and context.s3_user_id is not None:
        return context.source_s3_user or db.get(S3User, context.s3_user_id)
    return None


def manager_usage_metrics_resource(
    db: Session,
    context: S3ExecutionContext,
) -> ManagerUsageMetricsResource | None:
    return manager_subject_resource(db, context)


def manager_rgw_usage_metrics_state(
    policies: ManagerFeaturePolicies,
    resource: ManagerUsageMetricsResource | None,
) -> FeatureState:
    return resolve_feature_policy(
        policies.rgw_usage_metrics,
        resource_feature_override(resource, "rgw_usage_metrics"),
    )


def bucket_usage_stats_state(
    policies: ProjectFeaturePolicies,
    resource: ProjectUsageResource | None,
) -> FeatureState:
    return resolve_feature_policy(
        policies.bucket_usage_stats,
        resource_feature_override(resource, "bucket_usage_stats"),
    )


def bucket_usage_stats_collection_state(
    policies: ProjectCollectionPolicies,
    resource: ProjectUsageResource | None,
) -> FeatureState:
    return resolve_feature_policy(
        policies.bucket_usage_stats,
        resource_feature_override(resource, "bucket_usage_stats_collection"),
    )


def manager_activity_resource(
    db: Session,
    context: S3ExecutionContext,
) -> ManagerActivityResource | None:
    """Resolve the durable resource that owns Manager activity policy/history."""
    subject = manager_subject_resource(db, context)
    if subject is not None:
        return subject
    if context.context_kind == "connection" and context.s3_connection_id is not None:
        connection = db.get(S3Connection, context.s3_connection_id)
        if connection is not None and connection.is_shared:
            return connection
    return None


def manager_activity_state(
    policies: ManagerFeaturePolicies,
    resource: ManagerActivityResource | None,
) -> FeatureState:
    if resource is None:
        return FeatureState(enabled=False, source="platform", blocked_reason="unsupported_context")
    return resolve_feature_policy(
        policies.activity_history,
        resource_feature_override(resource, "activity_history"),
    )


def manager_resource_states(policies: ManagerFeaturePolicies, resource: S3Account | S3User | None,
                            availability: dict[str, bool],
                            activity_resource: ManagerActivityResource | None = None) -> dict[str, FeatureState]:
    states = {}
    for feature in _resource_state_features():
        state = resolve_feature_policy(
            getattr(policies, feature.policy_attribute),
            resource_feature_override(resource, feature.key),
        )
        if resource is None and state.blocked_reason != "platform_disabled":
            state.enabled = False
            state.blocked_reason = "unsupported_context"
        if (
            feature.key != "manager_browser_data_access"
            and state.blocked_reason is None
            and not availability[feature.key]
        ):
            state.enabled = False
            state.blocked_reason = "unsupported_context" if resource is None else "prerequisite_or_permission_required"
        states[feature.key] = state
    states["activity_history"] = manager_activity_state(
        policies,
        activity_resource if activity_resource is not None else resource,
    )
    return states

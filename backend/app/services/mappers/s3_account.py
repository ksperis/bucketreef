# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from __future__ import annotations

from app.db import S3Account as DBS3Account
from app.db import StorageEndpoint
from app.models.s3_account import (
    AccountGroupLink,
    AccountUserLink,
    S3Account,
)
from app.models.tagging import TagDefinitionSummary


def s3_account_from_db(
    account: DBS3Account,
    *,
    quota_max_size_bytes: int | None = None,
    quota_max_objects: int | None = None,
    max_buckets: int | None = None,
    max_users: int | None = None,
    max_roles: int | None = None,
    max_groups: int | None = None,
    used_bytes: int | None = None,
    used_objects: int | None = None,
    bucket_count: int | None = None,
    rgw_user_count: int | None = None,
    rgw_user_uids: list[str] | None = None,
    rgw_topic_count: int | None = None,
    rgw_topics: list[str] | None = None,
    user_links: list[AccountUserLink],
    group_links: list[AccountGroupLink],
    storage_endpoint: StorageEndpoint,
    storage_endpoint_capabilities: dict[str, bool],
    tags: list[TagDefinitionSummary],
    organization_id: int | None = None,
    organization_name: str | None = None,
) -> S3Account:
    return S3Account(
        id=account.id,
        name=account.name,
        description=account.description,
        rgw_account_id=account.rgw_account_id,
        rgw_tenant=account.rgw_tenant,
        organization_id=organization_id,
        organization_name=organization_name,
        quota_max_size_bytes=quota_max_size_bytes,
        quota_max_objects=quota_max_objects,
        max_buckets=max_buckets,
        max_users=max_users,
        max_roles=max_roles,
        max_groups=max_groups,
        email=account.email,
        used_bytes=used_bytes,
        used_objects=used_objects,
        bucket_count=bucket_count,
        rgw_user_count=rgw_user_count,
        rgw_user_uids=rgw_user_uids,
        rgw_topic_count=rgw_topic_count,
        rgw_topics=rgw_topics,
        user_links=user_links,
        group_links=group_links,
        storage_endpoint_id=storage_endpoint.id,
        storage_endpoint_name=storage_endpoint.name,
        storage_endpoint_url=storage_endpoint.endpoint_url,
        storage_endpoint_is_default=storage_endpoint.is_default,
        storage_endpoint_capabilities=storage_endpoint_capabilities,
        allow_bucket_quota_management=account.allow_bucket_quota_management,
        allow_access_key_metadata=account.allow_access_key_metadata,
        allow_access_key_expiration=account.allow_access_key_expiration,
        allow_activity_history=account.allow_activity_history,
        allow_rgw_usage_metrics=account.allow_rgw_usage_metrics,
        allow_cost_estimation=account.allow_cost_estimation,
        allow_bucket_usage_stats=account.allow_bucket_usage_stats,
        allow_bucket_usage_stats_collection=account.allow_bucket_usage_stats_collection,
        allow_multisite_endpoint_switching=account.allow_multisite_endpoint_switching,
        allow_manager_browser_data_access_for_all_admins=(
            account.allow_manager_browser_data_access_for_all_admins
        ),
        tags=tags,
    )

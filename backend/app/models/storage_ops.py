# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from typing import Literal, Optional

from app.models.base import ApiModel
from app.models.bucket_listing import BucketListingSummary
from app.models.pagination import PaginatedResponse


StorageOpsContextKind = Literal["account", "connection", "s3_user"]


class StorageOpsBucketSummary(BucketListingSummary):
    context_id: str
    context_name: str
    context_kind: StorageOpsContextKind
    endpoint_id: Optional[int] = None
    endpoint_name: Optional[str] = None
    bucket_name: Optional[str] = None
    bucket_identity: Optional[str] = None


class StorageOpsListingCoverage(ApiModel):
    """Aggregate listing outcome across the authorized contexts of one request."""

    contexts_total: int
    contexts_listed: int
    contexts_failed: int
    contexts_unresolved: int
    contexts_without_stats: int
    complete: bool


class PaginatedStorageOpsBucketsResponse(PaginatedResponse):
    items: list[StorageOpsBucketSummary]
    stats_available: bool
    stats_warning: Optional[str]
    coverage: StorageOpsListingCoverage


class StorageOpsBucketListingCacheRefreshResponse(ApiModel):
    refreshed: bool
    contexts: int
    endpoints: int


class StorageOpsSummary(ApiModel):
    total_contexts: int
    total_accounts: int
    total_s3_users: int
    total_connections: int
    total_shared_connections: int
    total_private_connections: int
    total_endpoints: int

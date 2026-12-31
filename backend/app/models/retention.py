# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from typing import Literal, Optional

from app.models.base import ApiModel


class QuotaHistoryRetentionResult(ApiModel):
    hourly_retention_days: int
    daily_retention_days: int
    deleted_hourly: int
    deleted_daily: int
    # True when a series stopped on the per-pass work limit: expired rows
    # remain and the next scheduled pass resumes from the same cutoff.
    capped: bool


class CostHistoryRetentionResult(ApiModel):
    daily_retention_days: int
    deleted_usage_daily: int
    deleted_storage_daily: int
    capped: bool


class HistoryRetentionPurgeResponse(ApiModel):
    status: Literal["completed"]
    quota_history: QuotaHistoryRetentionResult
    cost_history: CostHistoryRetentionResult


class AuthSessionRetentionResult(ApiModel):
    retention_days: int
    deleted: int
    cutoff: Optional[str]


class AuthSessionPurgeResponse(ApiModel):
    status: Literal["completed"]
    auth_sessions: AuthSessionRetentionResult

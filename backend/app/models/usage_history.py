# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from datetime import date
from typing import Literal, Optional

from pydantic import Field, field_validator

from app.core.domain_enums import S3SubjectFilter, S3SubjectType, TrendWindow
from app.models.admin_listing import AdminSortDir
from app.models.base import ApiModel
from app.models.pagination import PaginatedResponse, PaginationRequest


UsageHistoryGranularity = Literal["daily", "hourly"]
UsageHistorySubjectType = S3SubjectFilter
UsageHistorySortBy = Literal["period", "subject", "used_bytes", "used_objects", "ratio"]


class UsageHistoryListingRequest(PaginationRequest):
    granularity: UsageHistoryGranularity = "daily"
    endpoint_id: Optional[int] = None
    subject_type: UsageHistorySubjectType = "all"
    start: date | None = Field(default=None, strict=True, description="First UTC day, inclusive.")
    end: date | None = Field(default=None, strict=True, description="Last UTC day, inclusive.")
    page_size: int = Field(default=50, ge=1, le=200)
    sort_by: UsageHistorySortBy = "period"
    sort_dir: AdminSortDir = "desc"

    @field_validator("start", "end", mode="before")
    @classmethod
    def parse_calendar_date(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        try:
            day = date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("Expected a date in YYYY-MM-DD format") from exc
        if day.isoformat() != value:
            raise ValueError("Expected a date in YYYY-MM-DD format")
        return day


class UsageHistorySummary(ApiModel):
    total_records: int
    subjects_count: int
    latest_collected_at: Optional[str]
    max_usage_ratio_pct: Optional[float]


class UsageHistoryRecord(ApiModel):
    id: int
    granularity: UsageHistoryGranularity
    period_start: str
    storage_endpoint_id: int
    endpoint_name: str
    subject_type: S3SubjectType
    subject_id: int
    subject_name: str
    subject_identifier: Optional[str]
    used_bytes: int
    used_objects: int
    bucket_count: Optional[int]
    quota_size_bytes: Optional[int]
    quota_objects: Optional[int]
    usage_ratio_pct: Optional[float]
    samples_count: Optional[int]
    collected_at: str


class UsageHistoryResponse(PaginatedResponse):
    items: list[UsageHistoryRecord]
    summary: UsageHistorySummary


class UsageHistoryTrendPoint(ApiModel):
    period_start: str
    used_bytes: int
    used_objects: int
    bucket_count: int
    max_usage_ratio_pct: Optional[float]
    subjects_count: int
    samples_count: int
    collected_at: Optional[str]


class UsageHistoryTrendSummary(UsageHistorySummary):
    points_count: int
    latest_used_bytes: int
    latest_used_objects: int
    latest_bucket_count: int


class UsageHistoryTrendResponse(ApiModel):
    window: TrendWindow
    granularity: UsageHistoryGranularity
    available: bool
    unavailable_reason: Optional[str]
    points: list[UsageHistoryTrendPoint]
    summary: UsageHistoryTrendSummary

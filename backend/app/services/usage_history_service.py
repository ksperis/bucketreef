# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Callable, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.domain_enums import S3SubjectType, TrendWindow
from app.db import QuotaUsageDaily, QuotaUsageHourly, S3Account, S3User, StorageEndpoint
from app.models.admin_listing import AdminSortDir
from app.models.usage_history import (
    UsageHistoryGranularity,
    UsageHistoryListingRequest,
    UsageHistoryRecord,
    UsageHistoryResponse,
    UsageHistorySortBy,
    UsageHistorySummary,
    UsageHistorySubjectType,
    UsageHistoryTrendPoint,
    UsageHistoryTrendResponse,
    UsageHistoryTrendSummary,
)
from app.services.pagination_window import page_window
from app.utils.time import utcnow

TrendFilterBuilder = Callable[[Any], list]


@dataclass(frozen=True)
class _HistoryColumns:
    model: Any
    period: Any
    used_bytes: Any
    used_objects: Any
    bucket_count: Any
    ratio: Any
    collected: Any
    samples: Any | None


@dataclass(frozen=True)
class _UsageSubject:
    subject_type: S3SubjectType
    subject_id: int
    name: str
    identifier: Optional[str]


@dataclass(frozen=True)
class _UsageRowValues:
    period_start: str
    used_bytes: Any
    used_objects: Any
    bucket_count: Any
    quota_size_bytes: Any
    quota_objects: Any
    usage_ratio_pct: Any
    samples_count: Any
    collected_at: Any


class UsageHistoryService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def empty_trends(
        self,
        *,
        window: TrendWindow,
        unavailable_reason: Optional[str] = None,
    ) -> UsageHistoryTrendResponse:
        return UsageHistoryTrendResponse(
            window=window,
            granularity=self._trend_granularity(window),
            available=unavailable_reason is None,
            unavailable_reason=unavailable_reason,
            points=[],
            summary=UsageHistoryTrendSummary(
                total_records=0,
                points_count=0,
                subjects_count=0,
                latest_used_bytes=0,
                latest_used_objects=0,
                latest_bucket_count=0,
                latest_collected_at=None,
                max_usage_ratio_pct=None,
            ),
        )

    def aggregate_trends(
        self,
        *,
        window: TrendWindow,
        endpoint_id: Optional[int] = None,
        subject_type: UsageHistorySubjectType = "all",
        extra_filter_builder: Optional[TrendFilterBuilder] = None,
    ) -> UsageHistoryTrendResponse:
        granularity = self._trend_granularity(window)
        columns = self._history_columns(granularity)
        model = columns.model
        start, end = self._trend_boundaries(window)
        filters = self._history_filters(
            columns,
            endpoint_id=endpoint_id,
            subject_type=subject_type,
            start=start,
            end=end,
        )
        if extra_filter_builder is not None:
            filters.extend(extra_filter_builder(model))

        rows = self._trend_rows(columns, filters)
        points = [self._trend_point(row) for row in rows]
        summary = self._trend_summary(model, filters, rows, points)
        return UsageHistoryTrendResponse(
            window=window,
            granularity=granularity,
            available=True,
            unavailable_reason=None,
            points=points,
            summary=summary,
        )

    def _trend_rows(self, columns: _HistoryColumns, filters: list) -> list:
        model = columns.model
        samples_expr = func.sum(columns.samples) if columns.samples is not None else func.count(model.id)
        return self.db.execute(
            select(
                columns.period.label("period_start"),
                func.sum(columns.used_bytes).label("used_bytes"),
                func.sum(columns.used_objects).label("used_objects"),
                func.sum(func.coalesce(columns.bucket_count, 0)).label("bucket_count"),
                func.max(columns.ratio).label("max_usage_ratio_pct"),
                func.count(func.distinct(model.s3_account_id)).label("account_subjects"),
                func.count(func.distinct(model.s3_user_id)).label("user_subjects"),
                samples_expr.label("samples_count"),
                func.max(columns.collected).label("collected_at"),
                func.count(model.id).label("records_count"),
            )
            .where(*filters)
            .group_by(columns.period)
            .order_by(columns.period.asc())
        ).all()

    def _trend_point(self, row) -> UsageHistoryTrendPoint:
        return UsageHistoryTrendPoint(
            period_start=self._iso(row.period_start) or "",
            used_bytes=int(row.used_bytes or 0),
            used_objects=int(row.used_objects or 0),
            bucket_count=int(row.bucket_count or 0),
            max_usage_ratio_pct=self._float_or_none(row.max_usage_ratio_pct),
            subjects_count=int(row.account_subjects or 0) + int(row.user_subjects or 0),
            samples_count=int(row.samples_count or 0),
            collected_at=self._iso(row.collected_at),
        )

    def _trend_summary(
        self,
        model,
        filters: list,
        rows: list,
        points: list[UsageHistoryTrendPoint],
    ) -> UsageHistoryTrendSummary:
        latest = points[-1] if points else None
        max_ratio = max(
            (point.max_usage_ratio_pct for point in points if point.max_usage_ratio_pct is not None),
            default=None,
        )
        return UsageHistoryTrendSummary(
            total_records=sum(int(row.records_count or 0) for row in rows),
            points_count=len(points),
            subjects_count=self._count_subjects(model, filters),
            latest_used_bytes=latest.used_bytes if latest else 0,
            latest_used_objects=latest.used_objects if latest else 0,
            latest_bucket_count=latest.bucket_count if latest else 0,
            latest_collected_at=latest.collected_at if latest else None,
            max_usage_ratio_pct=max_ratio,
        )

    def list_records(
        self,
        query: UsageHistoryListingRequest,
    ) -> UsageHistoryResponse:
        start, end = query.start, query.end
        if query.granularity == "hourly":
            start = datetime.combine(start, time.min, tzinfo=UTC) if start is not None else None
            end = datetime.combine(end, time.max, tzinfo=UTC) if end is not None else None
        columns = self._history_columns(query.granularity)
        filters = self._history_filters(
            columns,
            endpoint_id=query.endpoint_id,
            subject_type=query.subject_type,
            start=start,
            end=end,
        )
        total = int(
            self.db.scalar(
                select(func.count(columns.model.id)).where(*filters)
            )
            or 0
        )
        window = page_window(total=total, page=query.page, page_size=query.page_size)
        rows = self._history_rows(
            columns,
            filters,
            offset=window.offset,
            page_size=query.page_size,
            sort_by=query.sort_by,
            sort_dir=query.sort_dir,
        )
        summary = self._history_summary(columns, filters, total=total)
        return UsageHistoryResponse(
            items=self._history_items(query.granularity, rows),
            total=total,
            page=query.page,
            page_size=query.page_size,
            has_next=window.has_next,
            summary=summary,
        )

    @staticmethod
    def _history_columns(granularity: UsageHistoryGranularity) -> _HistoryColumns:
        if granularity == "daily":
            return _HistoryColumns(
                model=QuotaUsageDaily,
                period=QuotaUsageDaily.day,
                used_bytes=QuotaUsageDaily.last_used_bytes,
                used_objects=QuotaUsageDaily.last_used_objects,
                bucket_count=QuotaUsageDaily.bucket_count,
                ratio=QuotaUsageDaily.max_ratio_pct,
                collected=QuotaUsageDaily.updated_at,
                samples=QuotaUsageDaily.samples_count,
            )
        return _HistoryColumns(
            model=QuotaUsageHourly,
            period=QuotaUsageHourly.hour_ts,
            used_bytes=QuotaUsageHourly.used_bytes,
            used_objects=QuotaUsageHourly.used_objects,
            bucket_count=QuotaUsageHourly.bucket_count,
            ratio=QuotaUsageHourly.usage_ratio_pct,
            collected=QuotaUsageHourly.collected_at,
            samples=None,
        )

    @staticmethod
    def _history_filters(
        columns: _HistoryColumns,
        *,
        endpoint_id: Optional[int],
        subject_type: UsageHistorySubjectType,
        start: date | datetime | None,
        end: date | datetime | None,
    ) -> list:
        model = columns.model
        filters = []
        if endpoint_id is not None:
            filters.append(model.storage_endpoint_id == endpoint_id)
        if subject_type == "account":
            filters.append(model.s3_account_id.isnot(None))
        elif subject_type == "s3_user":
            filters.append(model.s3_user_id.isnot(None))
        if start is not None:
            filters.append(columns.period >= start)
        if end is not None:
            filters.append(columns.period <= end)
        return filters

    def _history_rows(
        self,
        columns: _HistoryColumns,
        filters: list,
        *,
        offset: int,
        page_size: int,
        sort_by: UsageHistorySortBy,
        sort_dir: AdminSortDir,
    ) -> list:
        model = columns.model
        order_col = {
            "period": columns.period,
            "subject": func.coalesce(S3Account.name, S3User.name),
            "used_bytes": columns.used_bytes,
            "used_objects": columns.used_objects,
            "ratio": columns.ratio,
        }[sort_by]
        ordered = order_col.asc() if sort_dir == "asc" else order_col.desc()
        return self.db.execute(
            select(
                model,
                StorageEndpoint.name.label("endpoint_name"),
                S3Account.name.label("account_name"),
                S3Account.rgw_account_id.label("account_rgw_account_id"),
                S3Account.rgw_user_uid.label("account_rgw_user_uid"),
                S3User.name.label("s3_user_name"),
                S3User.rgw_user_uid.label("s3_user_uid"),
            )
            .select_from(model)
            .join(StorageEndpoint, model.storage_endpoint_id == StorageEndpoint.id)
            .outerjoin(S3Account, model.s3_account_id == S3Account.id)
            .outerjoin(S3User, model.s3_user_id == S3User.id)
            .where(*filters)
            .order_by(ordered, model.id.desc())
            .offset(offset)
            .limit(page_size)
        ).all()

    def _history_summary(
        self,
        columns: _HistoryColumns,
        filters: list,
        *,
        total: int,
    ) -> UsageHistorySummary:
        summary_row = self.db.execute(
            select(
                func.max(columns.collected).label("latest_collected_at"),
                func.max(columns.ratio).label("max_usage_ratio_pct"),
            ).where(*filters)
        ).one()
        return UsageHistorySummary(
            total_records=total,
            subjects_count=self._count_subjects(columns.model, filters),
            latest_collected_at=self._iso(summary_row.latest_collected_at),
            max_usage_ratio_pct=self._float_or_none(summary_row.max_usage_ratio_pct),
        )

    def _history_items(
        self,
        granularity: UsageHistoryGranularity,
        rows: list,
    ) -> list[UsageHistoryRecord]:
        return [
            self._serialize_row(
                granularity=granularity,
                row=row,
                endpoint_name=endpoint_name,
                account_name=account_name,
                account_rgw_account_id=account_rgw_account_id,
                account_rgw_user_uid=account_rgw_user_uid,
                s3_user_name=s3_user_name,
                s3_user_uid=s3_user_uid,
            )
            for (
                row,
                endpoint_name,
                account_name,
                account_rgw_account_id,
                account_rgw_user_uid,
                s3_user_name,
                s3_user_uid,
            ) in rows
        ]

    def _count_subjects(self, model, filters: list) -> int:
        counts = self.db.execute(
            select(
                func.count(func.distinct(model.s3_account_id)).label("accounts"),
                func.count(func.distinct(model.s3_user_id)).label("users"),
            ).where(*filters)
        ).one()
        return int(counts.accounts or 0) + int(counts.users or 0)

    @staticmethod
    def _trend_granularity(window: TrendWindow) -> UsageHistoryGranularity:
        return "hourly" if window == "day" else "daily"

    @staticmethod
    def _trend_boundaries(window: TrendWindow) -> tuple[date | datetime, date | datetime]:
        now = utcnow()
        if window == "day":
            return now - timedelta(days=1), now
        days = 7 if window == "week" else 30
        today = now.date()
        return today - timedelta(days=days - 1), today

    def _serialize_row(
        self,
        *,
        granularity: UsageHistoryGranularity,
        row,
        endpoint_name: str,
        account_name: Optional[str],
        account_rgw_account_id: Optional[str],
        account_rgw_user_uid: Optional[str],
        s3_user_name: Optional[str],
        s3_user_uid: Optional[str],
    ) -> UsageHistoryRecord:
        subject = self._row_subject(
            row,
            account_name=account_name,
            account_rgw_account_id=account_rgw_account_id,
            account_rgw_user_uid=account_rgw_user_uid,
            s3_user_name=s3_user_name,
            s3_user_uid=s3_user_uid,
        )
        values = self._row_values(granularity, row)

        return UsageHistoryRecord(
            id=int(row.id),
            granularity=granularity,
            period_start=values.period_start,
            storage_endpoint_id=int(row.storage_endpoint_id),
            endpoint_name=endpoint_name or f"Endpoint #{row.storage_endpoint_id}",
            subject_type=subject.subject_type,
            subject_id=subject.subject_id,
            subject_name=subject.name,
            subject_identifier=subject.identifier,
            used_bytes=int(values.used_bytes),
            used_objects=int(values.used_objects),
            bucket_count=int(values.bucket_count) if values.bucket_count is not None else None,
            quota_size_bytes=int(values.quota_size_bytes) if values.quota_size_bytes is not None else None,
            quota_objects=int(values.quota_objects) if values.quota_objects is not None else None,
            usage_ratio_pct=self._float_or_none(values.usage_ratio_pct),
            samples_count=int(values.samples_count) if values.samples_count is not None else None,
            collected_at=self._iso(values.collected_at) or "",
        )

    @staticmethod
    def _row_subject(
        row,
        *,
        account_name: Optional[str],
        account_rgw_account_id: Optional[str],
        account_rgw_user_uid: Optional[str],
        s3_user_name: Optional[str],
        s3_user_uid: Optional[str],
    ) -> _UsageSubject:
        is_account = row.s3_account_id is not None
        subject_id = int(row.s3_account_id if is_account else row.s3_user_id)
        subject_name = account_name if is_account else s3_user_name
        subject_identifier = (account_rgw_account_id or account_rgw_user_uid) if is_account else s3_user_uid
        if not subject_name:
            subject_name = f"{'Account' if is_account else 'S3 user'} #{subject_id}"
        return _UsageSubject(
            subject_type="account" if is_account else "s3_user",
            subject_id=subject_id,
            name=subject_name,
            identifier=subject_identifier,
        )

    @staticmethod
    def _row_values(granularity: UsageHistoryGranularity, row) -> _UsageRowValues:
        if granularity == "daily":
            return _UsageRowValues(
                period_start=row.day.isoformat(),
                used_bytes=row.last_used_bytes,
                used_objects=row.last_used_objects,
                bucket_count=row.bucket_count,
                quota_size_bytes=None,
                quota_objects=None,
                usage_ratio_pct=row.max_ratio_pct,
                samples_count=row.samples_count,
                collected_at=row.updated_at,
            )
        return _UsageRowValues(
            period_start=row.hour_ts.isoformat(),
            used_bytes=row.used_bytes,
            used_objects=row.used_objects,
            bucket_count=row.bucket_count,
            quota_size_bytes=row.quota_size_bytes,
            quota_objects=row.quota_objects,
            usage_ratio_pct=row.usage_ratio_pct,
            samples_count=None,
            collected_at=row.collected_at,
        )

    @staticmethod
    def _float_or_none(value) -> Optional[float]:
        return None if value is None else float(value)

    @staticmethod
    def _iso(value) -> Optional[str]:
        if value is None:
            return None
        if hasattr(value, "isoformat"):
            return value.isoformat()
        return str(value)

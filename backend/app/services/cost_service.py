# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import date
from typing import Iterable, Optional

from sqlalchemy.orm import Session

from app.core.domain_errors import CostSubjectNotFoundError
from app.db import CostStorageDaily, CostUsageDaily
from app.models.cost import (
    CostAnalyticsConcentration,
    CostAnalyticsEndpoint,
    CostAnalyticsResponse,
    CostDailySeriesPoint,
    CostHistoryPoint,
    CostSubjectListingRequest,
    CostSubjectDetail,
    CostSubjectSummary,
    CostSubjectsResponse,
    CostSummary,
)
from app.services.cost_calculations import (
    CostPeriod,
    CostTotals,
    EffectiveCostModel,
    build_storage_totals,
    build_usage_totals,
    bytes_to_gb,
    compute_cost,
    coverage_for_period,
    merge_ops_breakdown,
    parse_cost_month,
    sum_costs,
)
from app.services.cost_query_service import CostQueryService, CostSubjectListingRow
from app.services.pagination_window import page_window


def _history_periods(period: CostPeriod, months: int) -> list[CostPeriod]:
    if months < 1:
        return []
    selected_month_index = period.start.year * 12 + period.start.month - 1
    return [
        parse_cost_month(f"{year:04d}-{zero_based_month + 1:02d}")
        for month_index in range(
            selected_month_index - months + 1,
            selected_month_index + 1,
        )
        for year, zero_based_month in [divmod(month_index, 12)]
    ]


class CostService:
    def __init__(self, db: Session) -> None:
        self.queries = CostQueryService(db)

    @staticmethod
    def _normalize_subject_type(subject_type: str) -> str:
        normalized = subject_type.lower().strip()
        if normalized not in {"all", "account", "s3_user"}:
            raise ValueError("Invalid subject type")
        return normalized

    def summary(self, month: str, endpoint_id: Optional[int]) -> CostSummary:
        period = parse_cost_month(month)
        return self._summary_for_period(period, endpoint_id, "all")

    def _summary_for_period(
        self,
        period: CostPeriod,
        endpoint_id: Optional[int],
        subject_type: str,
    ) -> CostSummary:
        subject_type = self._normalize_subject_type(subject_type)
        aggregate_type = None if subject_type == "all" else subject_type
        totals = self.queries.aggregate_totals(
            period,
            endpoint_id=endpoint_id,
            subject_type=aggregate_type,
        )
        if endpoint_id is not None:
            cost = compute_cost(self.queries.resolve_model(endpoint_id), totals)
        else:
            endpoint_ids = self.queries.endpoint_ids_with_data(
                period,
                subject_type=aggregate_type,
            )
            if endpoint_ids:
                costs = [
                    computed
                    for current_endpoint_id in endpoint_ids
                    if (
                        computed := compute_cost(
                            self.queries.resolve_model(current_endpoint_id),
                            self.queries.aggregate_totals(
                                period,
                                endpoint_id=current_endpoint_id,
                                subject_type=aggregate_type,
                            ),
                        )
                    )
                    is not None
                ]
                cost = sum_costs(costs)
            else:
                cost = compute_cost(self.queries.resolve_model(None), totals)
        return CostSummary(
            month=period.month,
            storage_endpoint_id=endpoint_id,
            usage=build_usage_totals(totals),
            storage=build_storage_totals(totals),
            coverage=coverage_for_period(period, totals),
            cost=cost,
        )

    def list_subjects(
        self,
        query: CostSubjectListingRequest,
    ) -> CostSubjectsResponse:
        period = parse_cost_month(query.month)
        subject_types = ("account", "s3_user") if query.subject_type == "all" else (query.subject_type,)
        search = (query.search or "").strip()
        total = self.queries.subject_listing_count(
            period,
            endpoint_id=query.endpoint_id,
            subject_types=subject_types,
            search=search or None,
        )
        window = page_window(total=total, page=query.page, page_size=query.page_size)
        # Search, ordering and pagination run in the database; only the
        # requested page is projected into full subject summaries.
        rows = self.queries.subject_listing_rows(
            period,
            endpoint_id=query.endpoint_id,
            subject_types=subject_types,
            search=search or None,
            sort_by=query.sort_by,
            sort_desc=query.sort_dir == "desc",
            limit=query.page_size,
            offset=window.offset,
        )
        return CostSubjectsResponse(
            items=self._subject_summaries_from_rows(rows),
            total=total,
            page=query.page,
            page_size=query.page_size,
            has_next=window.has_next,
        )

    def _subject_summaries_from_rows(
        self,
        rows: Iterable[CostSubjectListingRow],
    ) -> list[CostSubjectSummary]:
        models: dict[int, Optional[EffectiveCostModel]] = {}
        items: list[CostSubjectSummary] = []
        for row in rows:
            if row.endpoint_id not in models:
                models[row.endpoint_id] = self.queries.resolve_model(row.endpoint_id)
            items.append(self._subject_summary(row, models[row.endpoint_id]))
        return items

    @staticmethod
    def _subject_summary(
        row: CostSubjectListingRow,
        model: Optional[EffectiveCostModel],
    ) -> CostSubjectSummary:
        avg_storage_bytes = (
            int(row.total_bytes / row.storage_days)
            if (row.total_bytes is not None and row.storage_days)
            else None
        )
        totals = CostTotals(
            bytes_in=int(row.bytes_in or 0),
            bytes_out=int(row.bytes_out or 0),
            ops_total=int(row.ops_total or 0),
            ops_breakdown=None,
            avg_storage_bytes=avg_storage_bytes,
            avg_storage_gb_month=bytes_to_gb(avg_storage_bytes) if avg_storage_bytes is not None else None,
            total_objects=int(row.total_objects) if row.total_objects is not None else None,
            days_with_data=row.storage_days or 0,
        )
        return CostSubjectSummary(
            storage_endpoint_id=row.endpoint_id,
            storage_endpoint_name=row.endpoint_name,
            subject_type=row.subject_type,
            subject_id=row.subject_id,
            name=row.name,
            rgw_identifier=row.rgw_identifier,
            storage=build_storage_totals(totals),
            usage=build_usage_totals(totals),
            cost=compute_cost(model, totals),
        )

    def subject_detail(
        self,
        month: str,
        endpoint_id: int,
        subject_type: str,
        subject_id: int,
    ) -> CostSubjectDetail:
        period = parse_cost_month(month)
        subject_type = self._normalize_subject_type(subject_type)
        subject = self.queries.subject(endpoint_id, subject_type, subject_id)
        if not subject:
            raise CostSubjectNotFoundError("Subject not found")

        usage_rows = self.queries.usage_rows_for_subject(
            period,
            endpoint_id,
            subject_type,
            subject_id,
        )
        storage_rows = self.queries.storage_rows_for_subject(
            period,
            endpoint_id,
            subject_type,
            subject_id,
        )
        totals = self._subject_totals_from_rows(usage_rows, storage_rows)
        daily = self._subject_daily_series(usage_rows, storage_rows)

        return CostSubjectDetail(
            month=period.month,
            storage_endpoint_id=endpoint_id,
            storage_endpoint_name=subject.storage_endpoint.name,
            subject_type=subject_type,
            subject_id=subject_id,
            name=subject.name,
            rgw_identifier=subject.rgw_user_uid,
            daily=daily,
            usage=build_usage_totals(totals),
            storage=build_storage_totals(totals),
            coverage=coverage_for_period(period, totals),
            cost=compute_cost(self.queries.resolve_model(endpoint_id), totals),
        )

    @staticmethod
    def _subject_daily_series(
        usage_rows: Iterable[CostUsageDaily],
        storage_rows: Iterable[CostStorageDaily],
    ) -> list[CostDailySeriesPoint]:
        daily_map: dict[str, dict[str, Optional[int]]] = {}
        for row in storage_rows:
            key = row.day.isoformat()
            daily_map.setdefault(
                key,
                {"storage_bytes": None, "bytes_in": None, "bytes_out": None, "ops_total": None},
            )["storage_bytes"] = row.total_bytes
        for row in usage_rows:
            key = row.day.isoformat()
            entry = daily_map.setdefault(
                key,
                {"storage_bytes": None, "bytes_in": None, "bytes_out": None, "ops_total": None},
            )
            entry["bytes_in"] = row.bytes_in
            entry["bytes_out"] = row.bytes_out
            entry["ops_total"] = row.ops_total

        return [
            CostDailySeriesPoint(day=day, **values)
            for day, values in sorted(daily_map.items())
        ]

    def subject_history(
        self,
        month: str,
        endpoint_id: int,
        subject_type: str,
        subject_id: int,
        months: int = 12,
    ) -> list[CostHistoryPoint]:
        period = parse_cost_month(month)
        subject_type = self._normalize_subject_type(subject_type)
        if subject_type == "all":
            raise ValueError("Invalid subject type")

        model = self.queries.resolve_model(endpoint_id)
        history_periods = _history_periods(period, months)
        if not history_periods:
            return []
        # The whole window is read in two range queries, then bucketed by
        # month so every point reuses the existing monthly totals.
        first_period, last_period = history_periods[0], history_periods[-1]
        usage_rows = self.queries.usage_rows_for_subject_range(
            endpoint_id,
            subject_type,
            subject_id,
            first_period.start,
            last_period.end,
        )
        storage_rows = self.queries.storage_rows_for_subject_range(
            endpoint_id,
            subject_type,
            subject_id,
            first_period.start,
            last_period.end,
        )
        usage_by_month: dict[date, list[CostUsageDaily]] = defaultdict(list)
        for row in usage_rows:
            usage_by_month[row.day.replace(day=1)].append(row)
        storage_by_month: dict[date, list[CostStorageDaily]] = defaultdict(list)
        for row in storage_rows:
            storage_by_month[row.day.replace(day=1)].append(row)
        history: list[CostHistoryPoint] = []
        for history_period in history_periods:
            totals = self._subject_totals_from_rows(
                usage_by_month.get(history_period.start, []),
                storage_by_month.get(history_period.start, []),
            )
            history.append(
                CostHistoryPoint(
                    month=history_period.month,
                    coverage=coverage_for_period(history_period, totals),
                    cost=compute_cost(model, totals),
                )
            )
        return history

    @staticmethod
    def _subject_totals_from_rows(
        usage_rows: Iterable[CostUsageDaily],
        storage_rows: Iterable[CostStorageDaily],
    ) -> CostTotals:
        usage_rows = list(usage_rows)
        storage_rows = list(storage_rows)
        total_storage_bytes = sum(row.total_bytes for row in storage_rows)
        days_with_storage = len(storage_rows)
        avg_storage_bytes = int(total_storage_bytes / days_with_storage) if days_with_storage else None
        usage_days = len({row.day for row in usage_rows})
        return CostTotals(
            bytes_in=sum(row.bytes_in for row in usage_rows),
            bytes_out=sum(row.bytes_out for row in usage_rows),
            ops_total=sum(row.ops_total for row in usage_rows),
            ops_breakdown=merge_ops_breakdown(usage_rows) if usage_rows else None,
            avg_storage_bytes=avg_storage_bytes,
            avg_storage_gb_month=bytes_to_gb(avg_storage_bytes) if avg_storage_bytes is not None else None,
            total_objects=(sum(row.total_objects for row in storage_rows) if storage_rows else None),
            days_with_data=max(days_with_storage, usage_days),
            storage_days_with_data=days_with_storage,
            usage_days_with_data=usage_days,
        )

    def export_csv(
        self,
        month: str,
        endpoint_id: Optional[int],
        subject_type: str = "all",
    ) -> tuple[str, str]:
        period = parse_cost_month(month)
        subject_type = self._normalize_subject_type(subject_type)
        rows = self._all_subject_summaries(period, endpoint_id, subject_type)

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(
            [
                "storage_endpoint_id",
                "storage_endpoint_name",
                "subject_type",
                "subject_id",
                "name",
                "rgw_identifier",
                "avg_storage_gb_month",
                "egress_gb",
                "ingress_gb",
                "requests_k",
                "total_cost",
                "currency",
            ]
        )
        for item in rows:
            writer.writerow(
                [
                    item.storage_endpoint_id,
                    item.storage_endpoint_name,
                    item.subject_type,
                    item.subject_id,
                    item.name,
                    item.rgw_identifier or "",
                    f"{item.storage.avg_gb_month:.6f}" if item.storage.avg_gb_month is not None else "",
                    f"{bytes_to_gb(item.usage.bytes_out):.6f}" if item.usage.bytes_out is not None else "",
                    f"{bytes_to_gb(item.usage.bytes_in):.6f}" if item.usage.bytes_in is not None else "",
                    f"{item.usage.ops_total / 1000:.6f}" if item.usage.ops_total is not None else "",
                    f"{item.cost.total_cost:.6f}" if item.cost and item.cost.total_cost is not None else "",
                    item.cost.currency if item.cost and item.cost.currency else "",
                ]
            )
        endpoint_suffix = f"endpoint-{endpoint_id}" if endpoint_id is not None else "all-endpoints"
        filename = f"cost-{period.month}-{endpoint_suffix}.csv"
        return filename, output.getvalue()

    def analytics(
        self,
        month: str,
        endpoint_id: Optional[int],
        subject_type: str,
    ) -> CostAnalyticsResponse:
        period = parse_cost_month(month)
        subject_type = self._normalize_subject_type(subject_type)
        summary = self._summary_for_period(period, endpoint_id, subject_type)
        by_endpoint = self._analytics_by_endpoint(period, endpoint_id, subject_type)
        ranked_subjects = self._ranked_analytics_subjects(period, endpoint_id, subject_type)

        return CostAnalyticsResponse(
            month=period.month,
            storage_endpoint_id=endpoint_id,
            subject_type=subject_type,
            summary=summary,
            by_endpoint=by_endpoint,
            top_subjects=ranked_subjects[:10],
            concentration=self._analytics_concentration(ranked_subjects),
            history=self._analytics_history(period, endpoint_id, subject_type),
        )

    def _analytics_by_endpoint(
        self,
        period: CostPeriod,
        endpoint_id: Optional[int],
        subject_type: str,
    ) -> list[CostAnalyticsEndpoint]:
        aggregate_type = None if subject_type == "all" else subject_type
        entries: list[CostAnalyticsEndpoint] = []
        for endpoint in self.queries.ceph_endpoints(endpoint_id):
            current_endpoint_id = int(endpoint.id)
            totals = self.queries.aggregate_totals(
                period,
                endpoint_id=current_endpoint_id,
                subject_type=aggregate_type,
            )
            if totals.days_with_data == 0:
                continue
            entries.append(
                CostAnalyticsEndpoint(
                    storage_endpoint_id=current_endpoint_id,
                    storage_endpoint_name=endpoint.name,
                    coverage=coverage_for_period(period, totals),
                    cost=compute_cost(
                        self.queries.resolve_model(current_endpoint_id),
                        totals,
                    ),
                )
            )
        entries.sort(
            key=lambda item: item.cost.total_cost if item.cost and item.cost.total_cost is not None else -1,
            reverse=True,
        )
        return entries

    def _ranked_analytics_subjects(
        self,
        period: CostPeriod,
        endpoint_id: Optional[int],
        subject_type: str,
    ) -> list[CostSubjectSummary]:
        entries = [
            item
            for item in self._all_subject_summaries(period, endpoint_id, subject_type)
            if item.cost
            and item.cost.total_cost is not None
            and (
                item.storage.avg_bytes is not None
                or item.usage.bytes_in > 0
                or item.usage.bytes_out > 0
                or item.usage.ops_total > 0
            )
        ]
        entries.sort(
            key=lambda item: item.cost.total_cost if item.cost and item.cost.total_cost is not None else -1,
            reverse=True,
        )
        return entries

    @staticmethod
    def _analytics_concentration(
        ranked_subjects: list[CostSubjectSummary],
    ) -> CostAnalyticsConcentration:
        subject_total_cost = sum(float(item.cost.total_cost or 0) for item in ranked_subjects if item.cost)
        top_five_cost = sum(float(item.cost.total_cost or 0) for item in ranked_subjects[:5] if item.cost)
        return CostAnalyticsConcentration(
            top_five_cost=top_five_cost,
            other_cost=max(subject_total_cost - top_five_cost, 0),
            top_five_ratio=top_five_cost / subject_total_cost if subject_total_cost > 0 else 0,
        )

    def _analytics_history(
        self,
        period: CostPeriod,
        endpoint_id: Optional[int],
        subject_type: str,
    ) -> list[CostHistoryPoint]:
        history: list[CostHistoryPoint] = []
        for history_period in _history_periods(period, 12):
            history_summary = self._summary_for_period(history_period, endpoint_id, subject_type)
            history.append(
                CostHistoryPoint(
                    month=history_period.month,
                    coverage=history_summary.coverage,
                    cost=history_summary.cost,
                )
            )
        return history

    def _all_subject_summaries(
        self,
        period: CostPeriod,
        endpoint_id: Optional[int],
        subject_type: str,
    ) -> list[CostSubjectSummary]:
        subject_types = ("account", "s3_user") if subject_type == "all" else (subject_type,)
        rows = self.queries.subject_listing_rows(
            period,
            endpoint_id=endpoint_id,
            subject_types=subject_types,
            search=None,
            sort_by=None,
            sort_desc=False,
        )
        return self._subject_summaries_from_rows(rows)

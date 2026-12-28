# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Read collected observations and estimates for verified allocation members."""
import csv
import io
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import QuotaUsageHourly, StorageAllocationOperation
from app.models.cost import CostBreakdown
from app.models.organization import OrganizationResource, StorageAllocationSummary
from app.models.organization_reporting import OrganizationAllocationReport, OrganizationReport, OrganizationUsageSummary
from app.services.app_settings_service import load_app_settings_for_db
from app.services.cost_calculations import CostPeriod, CostTotals, bytes_to_gb, compute_cost, parse_cost_month
from app.services.cost_query_service import CostQueryService
from app.utils.time import utcnow


_FRESH_FOR = timedelta(hours=2)


def _usage_summary(samples: list[QuotaUsageHourly], resource_count: int, now: datetime) -> OrganizationUsageSummary:
    fresh = sum(sample.collected_at >= now - _FRESH_FOR for sample in samples)
    if resource_count == 0:
        state = "empty"
    elif not samples:
        state = "missing"
    elif len(samples) < resource_count:
        state = "partial"
    else:
        state = "fresh" if fresh == resource_count else "stale"
    return OrganizationUsageSummary(
        used_bytes=sum(sample.used_bytes for sample in samples) if samples else None,
        observed_resources=len(samples), fresh_resources=fresh, total_resources=resource_count,
        oldest_sample_at=min((sample.collected_at for sample in samples), default=None),
        latest_sample_at=max((sample.collected_at for sample in samples), default=None), state=state,
    )


def _latest_daily(rows):
    by_day = {}
    for row in rows:
        existing = by_day.get(row.day)
        if existing is None or (row.collected_at, row.id) > (existing.collected_at, existing.id):
            by_day[row.day] = row
    return by_day.values()


def _csv_text(value: str) -> str:
    if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


class OrganizationReportingService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.cost = CostQueryService(db)

    def _onboarded(self, allocation: StorageAllocationSummary) -> dict[tuple[str, int, str, str], datetime]:
        rows = self.db.scalars(select(StorageAllocationOperation).where(
            StorageAllocationOperation.allocation_id == allocation.id,
            StorageAllocationOperation.state == "confirmed",
            StorageAllocationOperation.action.in_(("attach", "provision")),
            StorageAllocationOperation.resource_id.is_not(None),
        ).order_by(StorageAllocationOperation.updated_at, StorageAllocationOperation.id))
        first = {}
        for row in rows:
            first.setdefault((row.resource_kind, row.resource_id, row.rgw_identifier, row.rgw_tenant), row.updated_at)
        return first

    def _latest_usage(
        self, allocation: StorageAllocationSummary, resource: OrganizationResource, since: datetime, now: datetime,
    ) -> QuotaUsageHourly | None:
        subject_column = QuotaUsageHourly.s3_account_id if resource.kind == "account" else QuotaUsageHourly.s3_user_id
        return self.db.scalar(select(QuotaUsageHourly).where(
            QuotaUsageHourly.storage_endpoint_id == allocation.storage_endpoint_id,
            subject_column == resource.id,
            QuotaUsageHourly.collected_at >= since,
            QuotaUsageHourly.collected_at <= now,
            QuotaUsageHourly.used_bytes >= 0,
        ).order_by(QuotaUsageHourly.collected_at.desc(), QuotaUsageHourly.id.desc()).limit(1))

    def _allocation_cost(
        self, allocation: StorageAllocationSummary, onboarded: dict, period: CostPeriod, today: date,
    ) -> tuple[CostBreakdown | None, int, int, int]:
        model = self.cost.resolve_model(allocation.storage_endpoint_id)
        if model is None:
            return None, 0, 0, 0
        storage_days = traffic_days = expected_days = 0
        byte_days = bytes_in = bytes_out = operations = 0
        end = min(period.end, today)
        for resource in allocation.resources:
            joined = onboarded.get((resource.kind, resource.id, resource.rgw_identifier, resource.rgw_tenant))
            start = max(period.start, joined.date() + timedelta(days=1)) if joined else period.start
            expected_days += max(0, (end - start).days)
            if joined is None or end <= start:
                continue
            covered_period = CostPeriod(period.month, start, end, period.days_in_month)
            scope = (covered_period, allocation.storage_endpoint_id, resource.kind, resource.id)
            for row in _latest_daily(self.cost.storage_rows_for_subject(*scope)):
                storage_days += 1
                byte_days += row.total_bytes
            for row in _latest_daily(self.cost.usage_rows_for_subject(*scope)):
                traffic_days += 1
                bytes_in += row.bytes_in
                bytes_out += row.bytes_out
                operations += row.ops_total
        average = byte_days // period.days_in_month if storage_days else None
        estimate = None
        if storage_days or traffic_days:
            estimate = compute_cost(model, CostTotals(
                bytes_in=bytes_in, bytes_out=bytes_out, ops_total=operations, ops_breakdown=None,
                avg_storage_bytes=average, avg_storage_gb_month=bytes_to_gb(average), total_objects=None,
                days_with_data=max(storage_days, traffic_days),
            ))
            if not traffic_days:
                estimate = estimate.model_copy(update={"egress_cost": None, "ingress_cost": None, "requests_cost": None})
        return estimate, storage_days, traffic_days, expected_days

    def report(self, organization_id: int, allocations: list[StorageAllocationSummary], month: str | None) -> OrganizationReport:
        now = utcnow()
        period = parse_cost_month(month or now.strftime("%Y-%m"))
        settings = load_app_settings_for_db(self.db).general
        results = []
        all_samples = []
        for allocation in allocations:
            onboarded = self._onboarded(allocation)
            samples = []
            if settings.usage_history_enabled:
                for resource in allocation.resources:
                    joined = onboarded.get((resource.kind, resource.id, resource.rgw_identifier, resource.rgw_tenant))
                    if joined is not None:
                        sample = self._latest_usage(allocation, resource, joined, now)
                        if sample is not None:
                            samples.append(sample)
            all_samples.extend(samples)
            cost, storage_days, traffic_days, expected_days = (
                self._allocation_cost(allocation, onboarded, period, now.date()) if settings.cost_enabled else (None, 0, 0, 0)
            )
            results.append(OrganizationAllocationReport(
                allocation_id=allocation.id, endpoint_name=allocation.storage_endpoint_name,
                capacity_bytes=allocation.capacity_bytes, assigned_bytes=allocation.assigned_bytes,
                reserved_bytes=allocation.reserved_bytes,
                available_bytes=None if allocation.reconciliation_required else allocation.available_bytes,
                reconciliation_required=allocation.reconciliation_required,
                usage=_usage_summary(samples, len(allocation.resources), now), cost=cost,
                cost_storage_resource_days=storage_days, cost_traffic_resource_days=traffic_days,
                cost_expected_resource_days=expected_days,
            ))
        estimates = [row.cost for row in results if row.cost is not None and row.cost.total_cost is not None]
        return OrganizationReport(
            organization_id=organization_id, generated_at=now, month=period.month,
            usage=_usage_summary(all_samples, sum(len(row.resources) for row in allocations), now),
            cost_enabled=settings.cost_enabled, allocations=results,
            estimated_cost=sum(row.total_cost for row in estimates) if estimates else None,
            currency=estimates[0].currency if estimates else None,
        )

    @staticmethod
    def export_csv(report: OrganizationReport) -> str:
        output = io.StringIO(newline="")
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow([
            "organization_id", "allocation_id", "endpoint", "capacity_bytes", "assigned_bytes", "reserved_bytes",
            "available_bytes", "used_bytes", "usage_state", "fresh_resources", "observed_resources", "total_resources",
            "oldest_sample_at", "latest_sample_at", "month", "estimated_cost", "currency",
            "storage_resource_days", "traffic_resource_days", "expected_resource_days",
        ])
        for row in report.allocations:
            writer.writerow([
                report.organization_id, row.allocation_id, _csv_text(row.endpoint_name), row.capacity_bytes,
                row.assigned_bytes, row.reserved_bytes, row.available_bytes, row.usage.used_bytes, row.usage.state,
                row.usage.fresh_resources, row.usage.observed_resources, row.usage.total_resources,
                row.usage.oldest_sample_at, row.usage.latest_sample_at, report.month,
                row.cost.total_cost if row.cost else None, row.cost.currency if row.cost else None,
                row.cost_storage_resource_days, row.cost_traffic_resource_days, row.cost_expected_resource_days,
            ])
        return output.getvalue()

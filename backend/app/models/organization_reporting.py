# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
from datetime import datetime
from typing import Literal

from app.models.base import ApiModel
from app.models.cost import CostBreakdown
from app.models.organization import ByteQuantity, NativeResourceKind


class OrganizationUsageSummary(ApiModel):
    used_bytes: ByteQuantity | None
    observed_resources: int
    fresh_resources: int
    total_resources: int
    oldest_sample_at: datetime | None
    latest_sample_at: datetime | None
    state: Literal["empty", "missing", "partial", "stale", "fresh"]


class OrganizationAllocationReport(ApiModel):
    allocation_id: int
    endpoint_name: str
    capacity_bytes: ByteQuantity
    assigned_bytes: ByteQuantity
    reserved_bytes: ByteQuantity
    available_bytes: ByteQuantity | None
    reconciliation_required: bool
    usage: OrganizationUsageSummary
    cost: CostBreakdown | None
    cost_storage_resource_days: int
    cost_traffic_resource_days: int
    cost_expected_resource_days: int


class OrganizationReport(ApiModel):
    organization_id: int
    generated_at: datetime
    month: str
    usage: OrganizationUsageSummary
    cost_enabled: bool
    estimated_cost: float | None
    currency: str | None
    allocations: list[OrganizationAllocationReport]


class OrganizationAuditEvent(ApiModel):
    id: int
    created_at: datetime
    action: str
    actor_id: int | None
    actor_kind: Literal["delegate", "provider", "scheduler", "recipient"]
    status: Literal["success", "failure", "partial"]
    allocation_id: int | None
    principal_id: int | None
    principal_kind: Literal["user", "group"] | None
    resource_id: int | None
    resource_kind: NativeResourceKind | None
    operation_id: str | None
    previous_bytes: ByteQuantity | None
    target_bytes: ByteQuantity | None
    previous_state: str | None
    outcome: str | None

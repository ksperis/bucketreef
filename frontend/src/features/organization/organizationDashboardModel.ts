/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type {
  DelegatedOrganization, OrganizationReport, OrganizationResource, OrganizationUsage, StorageAllocation,
} from "../../api/organizations";
import { getBackendRelativeTime } from "../../utils/dateTime";
import { clampedPercentageOf } from "../../utils/numbers";
import { compareQuotaBytes } from "../../utils/quotaUnits";

export type OrganizationDashboardTextFunction = (
  message: string,
  values?: Record<string, string | number>,
) => string;

export type OrganizationAllocationRow = {
  id: number;
  name: string;
  capacityBytes: string;
  assignedBytes: string;
  reservedBytes: string;
  /** Null while reconciliation is required: available capacity stays hidden. */
  availableBytes: string | null;
  assignedPercent: number | null;
  reconciliationRequired: boolean;
  usage?: OrganizationUsage;
};

export type OrganizationResourceRow = {
  resource: OrganizationResource;
  allocationName: string;
};

export type OrganizationMemberRow = {
  id: number;
  name: string;
  isActive: boolean;
};

export type OrganizationGroupRow = {
  id: number;
  name: string;
  memberCount: number;
};

/**
 * Per-allocation capacity rows for the dashboard. Usage comes from the
 * organization report when it is available; an allocation without a report
 * row simply has no usage yet and never a fabricated value.
 */
export function buildOrganizationAllocationRows(
  allocations: readonly StorageAllocation[],
  reportAllocations?: readonly OrganizationReport["allocations"][number][] | null,
): OrganizationAllocationRow[] {
  return allocations.map((allocation) => ({
    id: allocation.id,
    name: allocation.storage_endpoint_name,
    capacityBytes: allocation.capacity_bytes,
    assignedBytes: allocation.assigned_bytes,
    reservedBytes: allocation.reserved_bytes,
    availableBytes: allocation.reconciliation_required ? null : allocation.available_bytes,
    // The percentage is a display ratio: the float conversion stays at this boundary.
    assignedPercent: clampedPercentageOf(Number(allocation.assigned_bytes), Number(allocation.capacity_bytes)),
    reconciliationRequired: allocation.reconciliation_required,
    usage: reportAllocations?.find((row) => row.allocation_id === allocation.id)?.usage,
  }));
}

/** Native identities ranked by quota, highest first, then by name. */
export function buildOrganizationResourceRows(
  organization: DelegatedOrganization,
  limit = 5,
): OrganizationResourceRow[] {
  return organization.allocations
    .flatMap((allocation) => allocation.resources.map((resource) => ({
      resource,
      allocationName: allocation.storage_endpoint_name,
    })))
    .sort((left, right) =>
      compareQuotaBytes(right.resource.quota_bytes, left.resource.quota_bytes)
      || left.resource.name.localeCompare(right.resource.name))
    .slice(0, limit);
}

export function buildOrganizationMemberRows(organization: DelegatedOrganization, limit = 5): OrganizationMemberRow[] {
  return [...organization.users]
    .sort((left, right) => left.name.localeCompare(right.name))
    .slice(0, limit)
    .map((member) => ({ id: member.id, name: member.name, isActive: member.is_active }));
}

export function buildOrganizationGroupRows(organization: DelegatedOrganization, limit = 5): OrganizationGroupRow[] {
  return [...organization.groups]
    .sort((left, right) => left.name.localeCompare(right.name))
    .slice(0, limit)
    .map((group) => ({ id: group.id, name: group.name, memberCount: group.user_ids.length }));
}

export function countOrganizationActiveMembers(
  members: ReadonlyArray<{ is_active: boolean }>,
): number {
  return members.filter((member) => member.is_active).length;
}

export function countOrganizationGroupMemberships(
  groups: ReadonlyArray<{ user_ids: number[] }>,
): number {
  return groups.reduce((total, group) => total + group.user_ids.length, 0);
}

export function formatOrganizationDashboardRelativeTime(
  value: string | null | undefined,
  text: OrganizationDashboardTextFunction,
  now = Date.now(),
): string {
  const relative = getBackendRelativeTime(value, now);
  if (!relative) return "";
  if (relative.unit === "now") return text("just now");
  if (relative.unit === "minutes") return text("{count}m ago", { count: relative.count });
  if (relative.unit === "hours") return text("{count}h ago", { count: relative.count });
  return text("{count}d ago", { count: relative.count });
}
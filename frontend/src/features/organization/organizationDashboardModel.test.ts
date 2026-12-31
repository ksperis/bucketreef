/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { describe, expect, it } from "vitest";
import type {
  DelegatedOrganization, OrganizationGroup, OrganizationMember, OrganizationReport, StorageAllocation,
} from "../../api/organizations";
import {
  buildOrganizationAllocationRows,
  buildOrganizationGroupRows,
  buildOrganizationMemberRows,
  buildOrganizationResourceRows,
  formatOrganizationDashboardRelativeTime,
  type OrganizationDashboardTextFunction,
} from "./organizationDashboardModel";

const GIB = 1024 * 1024 * 1024;

const text: OrganizationDashboardTextFunction = (message, values) =>
  message.replace("{count}", String(values?.count ?? ""));

function allocation(overrides: Partial<StorageAllocation> = {}): StorageAllocation {
  return {
    id: 5,
    storage_endpoint_id: 3,
    storage_endpoint_name: "Ceph canonical",
    capacity_bytes: String(4 * GIB),
    scope_kind: "zone",
    scope_key: "zone-5",
    assigned_bytes: String(GIB),
    reserved_bytes: "0",
    available_bytes: String(3 * GIB),
    reconciliation_required: false,
    resources: [],
    ...overrides,
  };
}

function organization(overrides: Partial<DelegatedOrganization> = {}): DelegatedOrganization {
  return {
    id: 1,
    name: "Research",
    description: null,
    is_active: true,
    allocations: [allocation()],
    user_count: 0,
    active_user_count: 0,
    group_count: 0,
    membership_count: 0,
    can_provision_accounts: true,
    can_provision_s3_users: false,
    ...overrides,
  };
}

function reportRow(allocationId: number): OrganizationReport["allocations"][number] {
  return {
    allocation_id: allocationId,
    endpoint_name: "Ceph canonical",
    usage: {
      used_bytes: String(GIB / 4), observed_resources: 1, fresh_resources: 1, total_resources: 1,
      oldest_sample_at: null, latest_sample_at: null, state: "fresh",
    },
    cost: null,
    cost_storage_resource_days: 0,
    cost_traffic_resource_days: 0,
    cost_expected_resource_days: 0,
  };
}

describe("organization dashboard model", () => {
  it("joins allocation capacity with report usage and hides available capacity on reconciliation", () => {
    const rows = buildOrganizationAllocationRows(
      [allocation({ reconciliation_required: true, available_bytes: "987654321" })],
      [reportRow(5)],
    );

    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({
      id: 5,
      name: "Ceph canonical",
      capacityBytes: String(4 * GIB),
      assignedBytes: String(GIB),
      assignedPercent: 25,
      availableBytes: null,
      reconciliationRequired: true,
    });
    expect(rows[0].usage?.used_bytes).toBe(String(GIB / 4));
  });

  it("leaves usage undefined when the report has no row for the allocation", () => {
    const [row] = buildOrganizationAllocationRows([allocation()], []);
    expect(row.usage).toBeUndefined();
    expect(row.availableBytes).toBe(String(3 * GIB));
  });

  it("ranks native resources by quota and keeps at most the limit", () => {
    const base = organization({
      allocations: [
        allocation({
          id: 5,
          resources: [
            { kind: "account", id: 1, name: "big", description: null, rgw_identifier: "big", rgw_tenant: "t", email: null, quota_bytes: String(3 * GIB) },
            { kind: "account", id: 2, name: "small", description: null, rgw_identifier: "small", rgw_tenant: "t", email: null, quota_bytes: String(GIB) },
          ],
        }),
        allocation({
          id: 6,
          storage_endpoint_name: "Ceph secondary",
          resources: [
            { kind: "s3_user", id: 3, name: "middle", description: null, rgw_identifier: "middle", rgw_tenant: "t", email: null, quota_bytes: String(2 * GIB) },
            { kind: "s3_user", id: 4, name: "tiny", description: null, rgw_identifier: "tiny", rgw_tenant: "t", email: null, quota_bytes: String(GIB / 2) },
          ],
        }),
      ],
    });

    expect(buildOrganizationResourceRows(base, 3).map((row) => row.resource.name))
      .toEqual(["big", "middle", "small"]);
    expect(buildOrganizationResourceRows(base, 10).map((row) => row.allocationName))
      .toEqual(["Ceph canonical", "Ceph secondary", "Ceph canonical", "Ceph secondary"]);
  });

  it("ranks quotas exactly beyond the float-safe integer range", () => {
    // The two quantities differ by one byte beyond 2**53: a numeric parse
    // would collapse them to the same value and fall back to the name order.
    const org = organization({
      allocations: [allocation({
        id: 5,
        resources: [
          { kind: "account", id: 1, name: "aaa", description: null, rgw_identifier: "a", rgw_tenant: "t", email: null, quota_bytes: "9007199254740992" },
          { kind: "account", id: 2, name: "bbb", description: null, rgw_identifier: "b", rgw_tenant: "t", email: null, quota_bytes: "9007199254740993" },
        ],
      })],
    });

    expect(buildOrganizationResourceRows(org, 2).map((row) => row.resource.name)).toEqual(["bbb", "aaa"]);
  });

  it("maps the server-ordered inventory rows for the preview cards", () => {
    // The inventories sort server side; the cards keep the returned order and
    // only reshape the rows.
    const members: OrganizationMember[] = [
      {
        id: 1, name: "Adam", email: "adam@example.com", full_name: "Adam", avatar: null,
        is_active: false, has_local_password: true, can_disable: false, can_update: true, can_enable: false, can_receive_grants: false,
      },
      {
        id: 2, name: "Zoe", email: "zoe@example.com", full_name: "Zoe", avatar: null,
        is_active: true, has_local_password: true, can_disable: true, can_update: true, can_enable: false, can_receive_grants: true,
      },
    ];
    const groups: OrganizationGroup[] = [
      {
        id: 3, name: "Lab B", description: null,
        members: [{ id: 1, name: "Adam" }, { id: 2, name: "Zoe" }], membership_editable: true,
      },
      { id: 4, name: "Lab A", description: null, members: [], membership_editable: true },
    ];

    expect(buildOrganizationMemberRows(members).map((row) => [row.name, row.isActive]))
      .toEqual([["Adam", false], ["Zoe", true]]);
    expect(buildOrganizationGroupRows(groups).map((row) => [row.name, row.memberCount]))
      .toEqual([["Lab B", 2], ["Lab A", 0]]);
  });

  it("formats relative activity time without UI dependencies", () => {
    const now = Date.parse("2026-11-02T12:00:00Z");

    expect(formatOrganizationDashboardRelativeTime("2026-11-02T12:00:00Z", text, now)).toBe("just now");
    expect(formatOrganizationDashboardRelativeTime("2026-11-02T11:42:00Z", text, now)).toBe("18m ago");
    expect(formatOrganizationDashboardRelativeTime("2026-11-02T09:00:00Z", text, now)).toBe("3h ago");
    expect(formatOrganizationDashboardRelativeTime("2026-10-30T12:00:00Z", text, now)).toBe("3d ago");
    expect(formatOrganizationDashboardRelativeTime(null, text, now)).toBe("");
  });
});

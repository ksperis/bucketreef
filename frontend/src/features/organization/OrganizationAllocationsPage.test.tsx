/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DelegatedOrganization, OrganizationReport, StorageAllocation } from "../../api/organizations";
import { LanguageProvider } from "../../components/language";
import OrganizationAllocationsPage from "./OrganizationAllocationsPage";
import { OrganizationWorkspaceProvider } from "./OrganizationContext";

const mocks = vi.hoisted(() => ({
  organization: null as DelegatedOrganization | null,
  report: null as OrganizationReport | null,
  listDelegatedOrganizations: vi.fn(),
  getDelegatedOrganization: vi.fn(),
  getOrganizationReport: vi.fn(),
}));

vi.mock("../../api/organizations", () => ({
  listDelegatedOrganizations: mocks.listDelegatedOrganizations,
  getDelegatedOrganization: mocks.getDelegatedOrganization,
  getOrganizationReport: mocks.getOrganizationReport,
  downloadOrganizationReport: vi.fn(),
  listOrganizationAudit: vi.fn(),
  organizationPath: (id: number) => `/organizations/${id}`,
  allocationResourcePath: (path: string, kind: string, id: number) => `${path}/resources/${kind}/${id}`,
}));

vi.mock("../../auth/useRecentWebAuthnStepUp", () => ({
  useRecentWebAuthnStepUp: () => ({
    runWithStepUp: (mutation: () => Promise<unknown>) => mutation(),
    verificationDialog: null,
  }),
  isRecentWebAuthnVerificationCancelled: () => false,
}));

vi.mock("../admin/OrganizationAllocationPanel", () => ({
  default: ({ allocation, canProvision, readOnly, usage }: {
    allocation: StorageAllocation; canProvision: boolean; readOnly?: boolean;
    usage?: { state: string } | undefined;
  }) => (
    <div data-testid="allocation-panel">
      {`${allocation.storage_endpoint_name}:${String(canProvision)}:${String(Boolean(readOnly))}:${usage?.state ?? "none"}`}
    </div>
  ),
}));

const GIB = 1024 * 1024 * 1024;

function allocation(id: number, endpoint: string): StorageAllocation {
  return {
    id, storage_endpoint_id: id, storage_endpoint_name: endpoint,
    capacity_bytes: 4 * GIB, scope_kind: "zone", scope_key: `zone-${id}`,
    assigned_bytes: 0, reserved_bytes: 0, available_bytes: 4 * GIB,
    reconciliation_required: false, resources: [],
  };
}

function usageRow() {
  return {
    used_bytes: GIB / 4, observed_resources: 1, fresh_resources: 1, total_resources: 1,
    oldest_sample_at: null, latest_sample_at: null, state: "fresh" as const,
  };
}

function report(allocations: OrganizationReport["allocations"]): OrganizationReport {
  return {
    organization_id: 1, generated_at: "2026-12-28T10:00:00.000Z",
    month: "2026-12", usage: usageRow(), cost_enabled: false,
    estimated_cost: null, currency: null, allocations,
  };
}

function renderAllocationsPage() {
  return render(
    <LanguageProvider>
      <MemoryRouter initialEntries={["/organization/1/allocations"]}>
        <Routes>
          <Route path="/organization/:organizationId/allocations" element={(
            <OrganizationWorkspaceProvider>
              <OrganizationAllocationsPage />
            </OrganizationWorkspaceProvider>
          )} />
        </Routes>
      </MemoryRouter>
    </LanguageProvider>,
  );
}

describe("OrganizationAllocationsPage", () => {
  beforeEach(() => {
    mocks.organization = {
      id: 1, name: "Research", description: null, is_active: true,
      allocations: [allocation(5, "Ceph canonical")],
      users: [], groups: [],
      can_provision_accounts: true, can_provision_s3_users: false,
    };
    mocks.report = report([{
      allocation_id: 5, endpoint_name: "Ceph canonical", usage: usageRow(), cost: null,
      cost_storage_resource_days: 0, cost_traffic_resource_days: 0, cost_expected_resource_days: 0,
    }]);
    mocks.listDelegatedOrganizations.mockImplementation(() => Promise.resolve([
      { id: 1, name: "Research", description: null, is_active: true },
    ]));
    mocks.getDelegatedOrganization.mockImplementation(() => Promise.resolve(mocks.organization!));
    mocks.getOrganizationReport.mockImplementation(() => Promise.resolve(mocks.report!));
  });

  afterEach(() => {
    window.localStorage.clear();
    vi.clearAllMocks();
  });

  it("renders one read-only panel per storage allocation", async () => {
    mocks.organization!.allocations = [allocation(5, "Ceph canonical"), allocation(6, "Ceph eu")];
    renderAllocationsPage();

    expect(await screen.findByRole("heading", { name: "Allocation" })).toBeVisible();
    const panels = await screen.findAllByTestId("allocation-panel");
    expect(panels.map((panel) => panel.textContent)).toEqual([
      "Ceph canonical:false:true:fresh", "Ceph eu:false:true:none",
    ]);
  });

  it("never offers provisioning even when the delegation grants a native resource kind", async () => {
    renderAllocationsPage();

    expect(await screen.findByTestId("allocation-panel")).toHaveTextContent("Ceph canonical:false:true:fresh");
  });

  it("shows the empty allocation state without panels", async () => {
    mocks.organization!.allocations = [];
    mocks.report = report([]);
    renderAllocationsPage();

    expect(await screen.findByText("No storage allocations")).toBeVisible();
    expect(screen.queryByTestId("allocation-panel")).toBeNull();
  });

  it("surfaces a failed organization report with a retry", async () => {
    let failReport = true;
    mocks.getOrganizationReport.mockImplementation(() => (
      failReport ? Promise.reject(new Error("offline")) : Promise.resolve(mocks.report!)
    ));
    renderAllocationsPage();

    expect(await screen.findByText("Could not load organization report")).toBeVisible();
    failReport = false;
    await userEvent.setup().click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByTestId("allocation-panel")).toBeVisible();
  });
});
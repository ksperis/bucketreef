/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DelegatedOrganization, OrganizationReport, StorageAllocation } from "../../api/organizations";
import { LanguageProvider } from "../../components/language";
import OrganizationStoragePage from "./OrganizationStoragePage";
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
  listOrganizationEffectiveAccess: vi.fn(),
  organizationPath: (id: number) => `/organizations/${id}`,
  allocationResourcePath: (path: string, kind: string, id: number) => `${path}/resources/${kind}/${id}`,
}));

vi.mock("../../auth/useRecentWebAuthnStepUp", () => ({
  useRecentWebAuthnStepUp: () => ({
    runWithStepUp: (mutation: () => Promise<unknown>) => mutation(),
    verificationDialog: null,
  }),
}));

vi.mock("../admin/OrganizationAllocationPanel", () => ({
  default: ({ allocation, canProvision, usage }: {
    allocation: StorageAllocation; canProvision: boolean; usage?: { state: string } | undefined;
  }) => (
    <div data-testid="allocation-panel">
      {`${allocation.storage_endpoint_name}:${String(canProvision)}:${usage?.state ?? "none"}`}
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

function renderStoragePage() {
  return render(
    <LanguageProvider>
      <MemoryRouter initialEntries={["/organization/1/storage"]}>
        <Routes>
          <Route path="/organization/:organizationId/storage" element={(
            <OrganizationWorkspaceProvider>
              <OrganizationStoragePage />
            </OrganizationWorkspaceProvider>
          )} />
        </Routes>
      </MemoryRouter>
    </LanguageProvider>,
  );
}

describe("OrganizationStoragePage", () => {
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

  it("renders one allocation panel per storage allocation", async () => {
    mocks.organization!.allocations = [allocation(5, "Ceph canonical"), allocation(6, "Ceph eu")];
    renderStoragePage();

    expect(await screen.findByRole("heading", { name: "Storage" })).toBeVisible();
    const panels = await screen.findAllByTestId("allocation-panel");
    expect(panels.map((panel) => panel.textContent)).toEqual([
      "Ceph canonical:true:fresh", "Ceph eu:true:none",
    ]);
  });

  it("hides provisioning when the delegation grants no native resource kind", async () => {
    mocks.organization!.can_provision_accounts = false;
    mocks.organization!.can_provision_s3_users = false;
    renderStoragePage();

    expect(await screen.findByTestId("allocation-panel")).toHaveTextContent("Ceph canonical:false:fresh");
  });

  it("shows the empty allocation state without panels", async () => {
    mocks.organization!.allocations = [];
    mocks.report = report([]);
    renderStoragePage();

    expect(await screen.findByText("No storage allocations")).toBeVisible();
    expect(screen.queryByTestId("allocation-panel")).toBeNull();
  });

  it("surfaces a failed organization report with a retry", async () => {
    let failReport = true;
    mocks.getOrganizationReport.mockImplementation(() => (
      failReport ? Promise.reject(new Error("offline")) : Promise.resolve(mocks.report!)
    ));
    renderStoragePage();

    expect(await screen.findByText("Could not load organization report")).toBeVisible();
    failReport = false;
    await userEvent.setup().click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByTestId("allocation-panel")).toBeVisible();
  });
});
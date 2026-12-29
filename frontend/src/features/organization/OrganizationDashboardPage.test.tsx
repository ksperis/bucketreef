import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import type {
  DelegatedOrganization, OrganizationReport, OrganizationSummary, StorageAllocation,
} from "../../api/organizations";
import { LanguageProvider } from "../../components/language";
import { formatBytes } from "../../utils/format";
import OrganizationDashboardPage from "./OrganizationDashboardPage";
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
  organizationPath: (id: number) => `/organizations/${id}`,
  getOrganizationReport: mocks.getOrganizationReport,
  downloadOrganizationReport: vi.fn(),
  listOrganizationAudit: vi.fn(),
  listOrganizationEffectiveAccess: vi.fn(),
  allocationResourcePath: (path: string, kind: string, id: number) => `${path}/resources/${kind}/${id}`,
}));

vi.mock("../../auth/useRecentWebAuthnStepUp", () => ({
  useRecentWebAuthnStepUp: () => ({
    runWithStepUp: (mutation: () => Promise<unknown>) => mutation(),
    verificationDialog: null,
  }),
}));

const GIB = 1024 * 1024 * 1024;

function summary(id: number, name: string): OrganizationSummary {
  return { id, name, description: null, is_active: true };
}

function allocation(overrides: Partial<StorageAllocation> = {}): StorageAllocation {
  return {
    id: 5,
    storage_endpoint_id: 3,
    storage_endpoint_name: "Ceph canonical",
    capacity_bytes: 4 * GIB,
    scope_kind: "zone",
    scope_key: "zone-5",
    assigned_bytes: GIB,
    reserved_bytes: 0,
    available_bytes: 3 * GIB,
    reconciliation_required: false,
    resources: [],
    ...overrides,
  };
}

type AllocationUsageRow = OrganizationReport["allocations"][number];

function allocationUsage(overrides: Partial<AllocationUsageRow> = {}): AllocationUsageRow {
  return {
    allocation_id: 5,
    endpoint_name: "Ceph canonical",
    usage: {
      used_bytes: GIB / 4, observed_resources: 1, fresh_resources: 1, total_resources: 1,
      oldest_sample_at: null, latest_sample_at: null, state: "fresh",
    },
    cost: null,
    cost_storage_resource_days: 0,
    cost_traffic_resource_days: 0,
    cost_expected_resource_days: 0,
    ...overrides,
  };
}

function report(allocations: OrganizationReport["allocations"]): OrganizationReport {
  return {
    month: "2026-12",
    usage: {
      used_bytes: GIB / 4, observed_resources: 1, fresh_resources: 1, total_resources: 1,
      oldest_sample_at: null, latest_sample_at: null, state: "fresh",
    },
    cost_enabled: false,
    estimated_cost: null,
    currency: null,
    allocations,
  };
}

function renderDashboard() {
  return render(
    <LanguageProvider>
      <MemoryRouter initialEntries={["/organization/1"]}>
        <Routes>
          <Route path="/organization/:organizationId" element={(
            <OrganizationWorkspaceProvider>
              <OrganizationDashboardPage />
            </OrganizationWorkspaceProvider>
          )} />
        </Routes>
      </MemoryRouter>
    </LanguageProvider>,
  );
}

async function allocationSection(name = "Ceph canonical") {
  const heading = await screen.findByRole("heading", { name });
  const section = heading.closest("section");
  expect(section).not.toBeNull();
  return within(section as HTMLElement);
}

describe("OrganizationDashboardPage", () => {
  beforeEach(() => {
    mocks.organization = {
      ...summary(1, "Research"),
      allocations: [allocation()],
      users: [],
      groups: [],
      can_provision_accounts: true,
      can_provision_s3_users: false,
    };
    mocks.report = report([allocationUsage()]);
    mocks.listDelegatedOrganizations.mockImplementation(() => Promise.resolve([summary(1, "Research")]));
    mocks.getDelegatedOrganization.mockImplementation(() => Promise.resolve(mocks.organization!));
    mocks.getOrganizationReport.mockImplementation(() => Promise.resolve(mocks.report!));
  });

  afterEach(() => {
    window.localStorage.clear();
    vi.clearAllMocks();
  });

  it("shows the per-allocation capacity state, honest usage coverage and shortcuts", async () => {
    renderDashboard();

    expect(await screen.findByRole("heading", { name: "Research" })).toBeVisible();
    expect(await screen.findByRole("heading", { name: "Organization report" })).toBeVisible();
    const section = await allocationSection();
    for (const label of ["Capacity", "Assigned", "Reserved", "Available", "Usage"]) {
      expect(section.getByText(label, { exact: true })).toBeVisible();
    }
    expect(section.getByText(formatBytes(4 * GIB))).toBeVisible();
    expect(section.getByText(formatBytes(3 * GIB))).toBeVisible();
    expect(section.getByText("Recent usage")).toBeVisible();
    expect(screen.queryByText("Reconciliation required")).toBeNull();
    expect(screen.queryByText(/Pending operations/)).toBeNull();
    for (const [label, href] of [
      ["Members", "/organization/1/members"],
      ["Groups", "/organization/1/groups"],
      ["Storage", "/organization/1/storage"],
    ] as const) {
      expect(screen.getByRole("link", { name: label })).toHaveAttribute("href", href);
    }
  });

  it("hides the available capacity and warns while reconciliation is required", async () => {
    mocks.organization!.allocations = [allocation({ reconciliation_required: true, available_bytes: 987654321 })];
    renderDashboard();

    expect(await screen.findByText("Reconciliation required")).toBeVisible();
    expect(screen.queryByText(formatBytes(987654321))).toBeNull();
  });

  it("surfaces pending operations from the reserved capacity", async () => {
    const reserved = 24 * 1024 * 1024;
    mocks.organization!.allocations = [allocation({ reserved_bytes: reserved })];
    renderDashboard();

    expect(await screen.findByText(`Pending operations: ${formatBytes(reserved)}`)).toBeVisible();
  });

  it("marks unknown usage as unavailable instead of zero", async () => {
    mocks.organization!.allocations = [allocation({ reserved_bytes: GIB / 8 })];
    mocks.report = report([allocationUsage({
      usage: {
        used_bytes: null, observed_resources: 0, fresh_resources: 0, total_resources: 1,
        oldest_sample_at: null, latest_sample_at: null, state: "missing",
      },
    })]);
    renderDashboard();

    expect(await screen.findByText("No usage samples")).toBeVisible();
    expect(screen.getAllByText("Unavailable").length).toBeGreaterThan(0);
    expect(screen.queryByText("0 B")).toBeNull();
  });

  it("shows the empty allocation state without allocation sections", async () => {
    mocks.organization!.allocations = [];
    mocks.report = report([]);
    renderDashboard();

    expect(await screen.findByText("No storage allocations")).toBeVisible();
    expect(await screen.findByRole("heading", { name: "Organization report" })).toBeVisible();
    expect(screen.queryByRole("heading", { name: "Ceph canonical" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Provision" })).toBeNull();
  });

  it("retries a failed organization report load", async () => {
    let failReport = true;
    mocks.getOrganizationReport.mockImplementation(() => (
      failReport ? Promise.reject(new Error("offline")) : Promise.resolve(mocks.report!)
    ));
    renderDashboard();

    expect(await screen.findByText("Could not load organization report")).toBeVisible();
    failReport = false;
    await userEvent.setup().click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("heading", { name: "Organization report" })).toBeVisible();
    await waitFor(() => {
      expect(screen.queryByText("Could not load organization report")).toBeNull();
    });
  });
});
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import type {
  DelegatedOrganization, OrganizationAuditEvent, OrganizationGroup, OrganizationMember, OrganizationReport,
  OrganizationSummary, OrganizationUsage, StorageAllocation,
} from "../../api/organizations";
import { LanguageProvider } from "../../components/language";
import { formatBytes } from "../../utils/format";
import OrganizationDashboardPage from "./OrganizationDashboardPage";
import { OrganizationWorkspaceProvider } from "./OrganizationContext";

const mocks = vi.hoisted(() => ({
  organization: null as DelegatedOrganization | null,
  report: null as OrganizationReport | null,
  auditEvents: [] as OrganizationAuditEvent[],
  listDelegatedOrganizations: vi.fn(),
  getDelegatedOrganization: vi.fn(),
  listDelegatedOrganizationMembers: vi.fn(),
  listDelegatedOrganizationGroups: vi.fn(),
  getOrganizationReport: vi.fn(),
  listOrganizationAudit: vi.fn(),
  downloadOrganizationReport: vi.fn(),
}));

vi.mock("../../api/organizations", () => ({
  listDelegatedOrganizations: mocks.listDelegatedOrganizations,
  getDelegatedOrganization: mocks.getDelegatedOrganization,
  organizationPath: (id: number) => `/organizations/${id}`,
  listDelegatedOrganizationMembers: mocks.listDelegatedOrganizationMembers,
  listDelegatedOrganizationGroups: mocks.listDelegatedOrganizationGroups,
  getOrganizationReport: mocks.getOrganizationReport,
  downloadOrganizationReport: mocks.downloadOrganizationReport,
  listOrganizationAudit: mocks.listOrganizationAudit,
  allocationResourcePath: (path: string, kind: string, id: number) => `${path}/resources/${kind}/${id}`,
}));

vi.mock("../../auth/useRecentWebAuthnStepUp", () => ({
  useRecentWebAuthnStepUp: () => ({
    runWithStepUp: (mutation: () => Promise<unknown>) => mutation(),
    verificationDialog: null,
  }),
  isRecentWebAuthnVerificationCancelled: () => false,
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
    capacity_bytes: String(4 * GIB),
    scope_kind: "zone",
    scope_key: "zone-5",
    assigned_bytes: String(GIB),
    reserved_bytes: "0",
    available_bytes: String(3 * GIB),
    reconciliation_required: false,
    resources: [
      { kind: "account", id: 1, name: "lab-account", description: null, rgw_identifier: "lab-account", rgw_tenant: "research", email: null, quota_bytes: String(GIB) },
    ],
    ...overrides,
  };
}

type AllocationUsageRow = OrganizationReport["allocations"][number];

function allocationUsage(overrides: Partial<AllocationUsageRow> = {}): AllocationUsageRow {
  return {
    allocation_id: 5,
    endpoint_name: "Ceph canonical",
    usage: {
      used_bytes: String(GIB / 4), observed_resources: 1, fresh_resources: 1, total_resources: 1,
      oldest_sample_at: null, latest_sample_at: null, state: "fresh",
    },
    cost: null,
    cost_storage_resource_days: 0,
    cost_traffic_resource_days: 0,
    cost_expected_resource_days: 0,
    ...overrides,
  };
}

function usageRow(overrides: Partial<OrganizationUsage> = {}): OrganizationUsage {
  return {
    used_bytes: String(GIB / 4), observed_resources: 1, fresh_resources: 1, total_resources: 1,
    oldest_sample_at: null, latest_sample_at: null, state: "fresh",
    ...overrides,
  };
}

function report(
  allocations: OrganizationReport["allocations"],
  overrides: Partial<OrganizationReport> = {},
): OrganizationReport {
  return {
    organization_id: 1,
    generated_at: "2026-12-28T10:00:00.000Z",
    month: "2026-12",
    usage: usageRow(),
    cost_enabled: false,
    estimated_cost: null,
    currency: null,
    allocations,
    ...overrides,
  };
}

function auditEvent(overrides: Partial<OrganizationAuditEvent> = {}): OrganizationAuditEvent {
  return {
    id: 31, created_at: "2026-12-28T09:30:00.000Z", action: "organization_quota_update",
    actor_id: 7, actor_kind: "delegate", status: "success",
    allocation_id: 5, principal_id: null, principal_kind: null,
    resource_id: null, resource_kind: null, operation_id: null,
    previous_bytes: null, target_bytes: null, previous_state: null, outcome: "applied",
    ...overrides,
  };
}

/** The preview cards page the two inventories server side, top rows first. */
let inventoryMembers: OrganizationMember[] = [];
let inventoryGroups: OrganizationGroup[] = [];

function page<T>(rows: T[], params?: Record<string, unknown>) {
  const size = Number(params?.page_size ?? 25);
  const start = (Number(params?.page ?? 1) - 1) * size;
  return {
    items: rows.slice(start, start + size), total: rows.length,
    page: Number(params?.page ?? 1), page_size: size, has_next: false,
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

async function allocationRow(id = 5) {
  return screen.findByTestId(`organization-allocation-${id}`);
}

function kpiRow() {
  const row = document.querySelector('[data-workspace-dashboard-kpi-row="true"]');
  expect(row).not.toBeNull();
  return within(row as HTMLElement);
}

async function cardSection(headingName: string) {
  const heading = await screen.findByRole("heading", { name: headingName });
  const section = heading.closest("section");
  expect(section).not.toBeNull();
  return within(section as HTMLElement);
}

describe("OrganizationDashboardPage", () => {
  beforeEach(() => {
    Object.defineProperty(window.URL, "createObjectURL", { configurable: true, value: vi.fn(() => "blob:org-report") });
    Object.defineProperty(window.URL, "revokeObjectURL", { configurable: true, value: vi.fn() });
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    mocks.organization = {
      ...summary(1, "Research"),
      allocations: [allocation()],
      user_count: 2, active_user_count: 1, group_count: 1, membership_count: 2,
      can_provision_accounts: true,
      can_provision_s3_users: false,
    };
    inventoryMembers = [
      {
        id: 10, name: "Marie Curie", email: "marie.curie@example.com", full_name: "Marie Curie", avatar: null,
        is_active: true, has_local_password: true, can_disable: true, can_update: true, can_enable: false, can_receive_grants: true,
      },
      {
        id: 11, name: "Louis Leight", email: "louis.leight@example.com", full_name: "Louis Leight", avatar: null,
        is_active: false, has_local_password: true, can_disable: false, can_update: true, can_enable: false, can_receive_grants: false,
      },
    ];
    inventoryGroups = [
      {
        id: 20, name: "Lab alpha", description: null,
        members: [{ id: 10, name: "Marie Curie" }, { id: 11, name: "Louis Leight" }],
        membership_editable: true,
      },
    ];
    mocks.report = report([allocationUsage()]);
    mocks.auditEvents = [];
    mocks.listDelegatedOrganizations.mockImplementation(() => Promise.resolve([summary(1, "Research")]));
    mocks.getDelegatedOrganization.mockImplementation(() => Promise.resolve(mocks.organization!));
    mocks.listDelegatedOrganizationMembers.mockImplementation((_id: number, params?: Record<string, unknown>) =>
      Promise.resolve(page(inventoryMembers, params)));
    mocks.listDelegatedOrganizationGroups.mockImplementation((_id: number, params?: Record<string, unknown>) =>
      Promise.resolve(page(inventoryGroups, params)));
    mocks.getOrganizationReport.mockImplementation(() => Promise.resolve(mocks.report!));
    mocks.listOrganizationAudit.mockImplementation(() => Promise.resolve(mocks.auditEvents));
    mocks.downloadOrganizationReport.mockImplementation(() => Promise.resolve(new Blob()));
  });

  afterEach(() => {
    window.localStorage.clear();
    vi.restoreAllMocks();
    vi.clearAllMocks();
  });

  it("shows the per-allocation capacity state and honest usage coverage", async () => {
    renderDashboard();

    expect(await screen.findByRole("heading", { name: "Research" })).toBeVisible();
    const row = await allocationRow();
    for (const label of ["Capacity", "Assigned", "Reserved", "Available", "Usage"]) {
      expect(within(row).getByText(label, { exact: true })).toBeVisible();
    }
    expect(within(row).getByText(formatBytes(4 * GIB))).toBeVisible();
    expect(within(row).getByText(formatBytes(3 * GIB))).toBeVisible();
    expect(within(row).getByText("Recent usage")).toBeVisible();
    expect(screen.queryByText("Reconciliation required")).toBeNull();
    expect(screen.queryByText(/Pending operations/)).toBeNull();
  });

  it("shows the organization KPI overview", async () => {
    renderDashboard();
    await allocationRow();

    const kpis = kpiRow();
    for (const label of ["Storage used", "Assigned", "Resources", "Members", "Groups"]) {
      expect(kpis.getByText(label, { exact: true })).toBeVisible();
    }
    expect(kpis.getByText(formatBytes(GIB / 4))).toBeVisible();
    expect(kpis.getByText(formatBytes(GIB))).toBeVisible();
    expect(screen.getByText("1 RGW account · 0 RGW users")).toBeVisible();
    expect(screen.getByText("1 active")).toBeVisible();
    expect(screen.getByText("2 memberships")).toBeVisible();
  });

  it("keeps singular KPI details for one resource kind and one membership", async () => {
    mocks.organization!.membership_count = 1;
    inventoryGroups = [
      {
        id: 21, name: "Lab beta", description: null,
        members: [{ id: 10, name: "Marie Curie" }], membership_editable: true,
      },
    ];
    mocks.organization!.allocations = [allocation({
      resources: [
        { kind: "account", id: 1, name: "lab-account", description: null, rgw_identifier: "lab-account", rgw_tenant: "research", email: null, quota_bytes: String(GIB) },
        { kind: "s3_user", id: 2, name: "lab-user", description: null, rgw_identifier: "lab-user", rgw_tenant: "research", email: null, quota_bytes: String(GIB / 4) },
      ],
    })];
    renderDashboard();
    await allocationRow();

    expect(screen.getByText("1 RGW account · 1 RGW user")).toBeVisible();
    expect(screen.getByText("1 membership")).toBeVisible();
    // The group card row comes from the paginated group inventory.
    expect(await screen.findByText("1 member")).toBeVisible();
  });

  it("hides the available capacity and warns while reconciliation is required", async () => {
    mocks.organization!.allocations = [allocation({ reconciliation_required: true, available_bytes: "987654321" })];
    renderDashboard();

    expect(await screen.findByText("Reconciliation required")).toBeVisible();
    expect(screen.queryByText(formatBytes(987654321))).toBeNull();
    expect(within(await allocationRow()).getByText("Unavailable")).toBeVisible();
  });

  it("surfaces pending operations from the reserved capacity", async () => {
    const reserved = 24 * 1024 * 1024;
    mocks.organization!.allocations = [allocation({ reserved_bytes: String(reserved) })];
    renderDashboard();

    expect(await screen.findByText(`Pending operations: ${formatBytes(reserved)}`)).toBeVisible();
  });

  it("marks unknown usage as unavailable instead of zero", async () => {
    mocks.organization!.allocations = [allocation({ reserved_bytes: String(GIB / 8) })];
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

  it("shows the empty allocation state with an allocations call to action", async () => {
    mocks.organization!.allocations = [];
    mocks.report = report([]);
    renderDashboard();

    expect(await screen.findByText("No storage allocations")).toBeVisible();
    expect(await screen.findByRole("heading", { name: "Organization report" })).toBeVisible();
    expect(screen.getByRole("link", { name: /Open allocations/ })).toHaveAttribute("href", "/organization/1/allocations");
    expect(screen.queryByTestId("organization-allocation-5")).toBeNull();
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

  it("shows cost estimate, month selector and CSV export when cost is enabled", async () => {
    mocks.report = report([allocationUsage()], { cost_enabled: true, estimated_cost: 12.5, currency: "EUR" });
    renderDashboard();

    const section = await cardSection("Organization report");
    expect(section.getByText("Estimated cost")).toBeVisible();
    expect(section.getByLabelText("Cost month")).toBeVisible();
    await userEvent.setup().click(section.getByRole("button", { name: "Export CSV" }));
    await waitFor(() => {
      expect(mocks.downloadOrganizationReport).toHaveBeenCalledWith(1, "");
    });
  });

  it("warns when cost coverage is incomplete", async () => {
    mocks.report = report(
      [allocationUsage({ cost_storage_resource_days: 1, cost_expected_resource_days: 5 })],
      { cost_enabled: true },
    );
    renderDashboard();

    expect(await screen.findByText("Cost coverage is incomplete")).toBeVisible();
  });

  it("summarizes members, groups and native resources with links", async () => {
    renderDashboard();
    await allocationRow();

    const members = await cardSection("Members");
    expect(await members.findByText("Marie Curie")).toBeVisible();
    expect(await members.findByText("Louis Leight")).toBeVisible();
    expect(await members.findByText("Inactive")).toBeVisible();
    expect(members.getByRole("link", { name: /View all/ })).toHaveAttribute("href", "/organization/1/members");

    const groups = screen.getByRole("heading", { name: "Groups" }).closest("section");
    expect(groups).not.toBeNull();
    expect(await within(groups as HTMLElement).findByText("Lab alpha")).toBeVisible();
    expect(await within(groups as HTMLElement).findByText("2 members")).toBeVisible();
    expect(within(groups as HTMLElement).getByRole("link", { name: /View all/ })).toHaveAttribute("href", "/organization/1/groups");

    const resources = screen.getByRole("heading", { name: "Native resources" }).closest("section");
    expect(resources).not.toBeNull();
    expect(within(resources as HTMLElement).getByText("lab-account")).toBeVisible();
    expect(within(resources as HTMLElement).getByText("RGW Account · Ceph canonical")).toBeVisible();
    expect(within(resources as HTMLElement).getByRole("link", { name: /lab-account/ })).toHaveAttribute("href", "/organization/1/accounts");
  });

  it("shows empty states for members, groups and native resources", async () => {
    mocks.organization!.user_count = 0;
    mocks.organization!.active_user_count = 0;
    mocks.organization!.group_count = 0;
    mocks.organization!.membership_count = 0;
    inventoryMembers = [];
    inventoryGroups = [];
    mocks.organization!.allocations = [allocation({ resources: [] })];
    mocks.report = report([allocationUsage({
      usage: {
        used_bytes: null, observed_resources: 0, fresh_resources: 0, total_resources: 0,
        oldest_sample_at: null, latest_sample_at: null, state: "empty",
      },
    })]);
    renderDashboard();
    await allocationRow();

    expect((await cardSection("Members")).getByText("No members")).toBeVisible();
    const groups = screen.getByRole("heading", { name: "Groups" }).closest("section");
    expect(within(groups as HTMLElement).getByText("No groups")).toBeVisible();
    const resources = screen.getByRole("heading", { name: "Native resources" }).closest("section");
    expect(within(resources as HTMLElement).getByText("No resources")).toBeVisible();
  });

  it("lists recent organization activity with raw actions and outcomes", async () => {
    mocks.auditEvents = [
      auditEvent(),
      auditEvent({
        id: 32, created_at: "2026-12-28T09:00:00.000Z", action: "organization_member_disable",
        actor_id: null, actor_kind: "provider", status: "failure", outcome: null,
        allocation_id: null, principal_id: 3, principal_kind: "user",
      }),
    ];
    renderDashboard();

    expect(await screen.findByText("organization_quota_update")).toBeVisible();
    expect(screen.getByText("organization_member_disable")).toBeVisible();
    expect(screen.getByText("applied")).toBeVisible();
    expect(screen.getByText("failure")).toBeVisible();
    expect(screen.getByText(/delegate #7 · Allocation #5/)).toBeVisible();
    expect(screen.getAllByRole("link", { name: /View all/ }).length).toBeGreaterThan(0);
    await waitFor(() => {
      expect(mocks.listOrganizationAudit).toHaveBeenCalledWith(1, { limit: 5 }, expect.anything());
    });
  });

  it("shows the recent activity empty state and no-events wording", async () => {
    renderDashboard();
    await allocationRow();

    expect((await cardSection("Recent activity")).getByText("No recent activity")).toBeVisible();
  });

  it("retries a failed audit load", async () => {
    let failAudit = true;
    mocks.listOrganizationAudit.mockImplementation(() => (
      failAudit ? Promise.reject(new Error("Network error")) : Promise.resolve([auditEvent()])
    ));
    renderDashboard();

    expect(await screen.findByText("Unable to load audit logs")).toBeVisible();
    failAudit = false;
    await userEvent.setup().click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("organization_quota_update")).toBeVisible();
  });

  it("links the dashboard to the delegated pages", async () => {
    renderDashboard();
    await allocationRow();

    const hrefs = screen.getAllByRole("link").map((link) => link.getAttribute("href"));
    for (const path of [
      "/organization/1/allocations",
      "/organization/1/members",
      "/organization/1/groups",
      "/organization/1/accounts",
      "/organization/1/users",
      "/organization/1/activity",
    ]) {
      expect(hrefs).toContain(path);
    }
    expect(screen.getAllByRole("link", { name: /View all/ })).toHaveLength(4);
  });

  it("refreshes the organization, report and audit on demand", async () => {
    renderDashboard();
    await allocationRow();
    await waitFor(() => {
      expect(mocks.getOrganizationReport).toHaveBeenCalled();
    });
    const reportCalls = mocks.getOrganizationReport.mock.calls.length;
    const detailCalls = mocks.getDelegatedOrganization.mock.calls.length;

    await userEvent.setup().click(screen.getByRole("button", { name: "Refresh" }));

    await waitFor(() => {
      expect(mocks.getOrganizationReport.mock.calls.length).toBeGreaterThan(reportCalls);
      expect(mocks.getDelegatedOrganization.mock.calls.length).toBeGreaterThan(detailCalls);
      expect(mocks.listOrganizationAudit.mock.calls.length).toBeGreaterThan(1);
    });
  });
});

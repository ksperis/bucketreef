import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import type {
  DelegatedOrganization, NativeResourceKind, OrganizationReport, OrganizationResource,
  OrganizationSummary, StorageAllocation,
} from "../../api/organizations";
import { LanguageProvider } from "../../components/language";
import { formatBytes } from "../../utils/format";
import OrganizationResourceList from "./OrganizationResourceList";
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
  allocationResourcePath: (path: string, kind: string, id: number) => `${path}/resources/${kind}/${id}`,
  getOrganizationReport: mocks.getOrganizationReport,
  downloadOrganizationReport: vi.fn(),
  listOrganizationAudit: vi.fn(),
  listOrganizationEffectiveAccess: vi.fn(),
}));

vi.mock("../../api/client", () => ({
  default: { get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() },
  isApiError: () => false,
}));

vi.mock("../../auth/useRecentWebAuthnStepUp", () => ({
  useRecentWebAuthnStepUp: () => ({
    runWithStepUp: (mutation: () => Promise<unknown>) => mutation(),
    verificationDialog: null,
  }),
}));

const GIB = 1024 * 1024 * 1024;

function accountResource(id: number, name: string, quota: number): OrganizationResource {
  return { kind: "account", id, name, description: null, rgw_identifier: `RGW${id}`, rgw_tenant: "", quota_bytes: quota };
}

function s3UserResource(id: number, name: string, quota: number): OrganizationResource {
  return { kind: "s3_user", id, name, description: null, rgw_identifier: `UID${id}`, rgw_tenant: "", quota_bytes: quota };
}

function allocation(id: number, endpoint: string, resources: OrganizationResource[], overrides: Partial<StorageAllocation> = {}): StorageAllocation {
  return {
    id, storage_endpoint_id: id, storage_endpoint_name: endpoint,
    capacity_bytes: 4 * GIB, scope_kind: "zone", scope_key: `zone-${id}`,
    assigned_bytes: resources.reduce((sum, resource) => sum + resource.quota_bytes, 0),
    reserved_bytes: 0,
    available_bytes: 0,
    reconciliation_required: false,
    resources,
    ...overrides,
  };
}

function report(allocations: OrganizationReport["allocations"]): OrganizationReport {
  return {
    organization_id: 1,
    generated_at: "2026-12-28T10:00:00.000Z",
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

type AllocationUsageRow = OrganizationReport["allocations"][number];

function allocationUsage(allocationId: number, state: AllocationUsageRow["usage"]["state"]): AllocationUsageRow {
  return {
    allocation_id: allocationId,
    endpoint_name: `Endpoint ${allocationId}`,
    usage: {
      used_bytes: GIB / 4, observed_resources: 1, fresh_resources: 1, total_resources: 1,
      oldest_sample_at: null, latest_sample_at: null, state,
    },
    cost: null,
    cost_storage_resource_days: 0,
    cost_traffic_resource_days: 0,
    cost_expected_resource_days: 0,
  };
}

function summary(id: number, name: string): OrganizationSummary {
  return { id, name, description: null, is_active: true };
}

function renderList(kind: NativeResourceKind) {
  const path = kind === "account" ? "accounts" : "users";
  return render(
    <LanguageProvider>
      <MemoryRouter initialEntries={[`/organization/1/${path}`]}>
        <Routes>
          <Route path="/organization/:organizationId/accounts" element={(
            <OrganizationWorkspaceProvider>
              <OrganizationResourceList kind="account" />
            </OrganizationWorkspaceProvider>
          )} />
          <Route path="/organization/:organizationId/users" element={(
            <OrganizationWorkspaceProvider>
              <OrganizationResourceList kind="s3_user" />
            </OrganizationWorkspaceProvider>
          )} />
        </Routes>
      </MemoryRouter>
    </LanguageProvider>,
  );
}

/** The row label span holds the name, quota, endpoint and usage state of one resource. */
function rowLabel(name: string): HTMLElement {
  const row = screen.getByText(name, { exact: true }).closest("li");
  expect(row).not.toBeNull();
  return row!.firstElementChild as HTMLElement;
}

describe("OrganizationResourceList", () => {
  beforeEach(() => {
    mocks.organization = {
      ...summary(1, "Research"),
      allocations: [
        allocation(5, "Ceph canonical", [accountResource(3, "Lab account", GIB)]),
        allocation(6, "Ceph archive", [accountResource(4, "Archive account", 2 * GIB), s3UserResource(8, "Lab rgw user", GIB / 2)]),
      ],
      users: [],
      groups: [],
      can_provision_accounts: true,
      can_provision_s3_users: true,
    };
    mocks.report = report([allocationUsage(5, "fresh"), allocationUsage(6, "partial")]);
    mocks.listDelegatedOrganizations.mockImplementation(() => Promise.resolve([summary(1, "Research")]));
    mocks.getDelegatedOrganization.mockImplementation(() => Promise.resolve(mocks.organization!));
    mocks.getOrganizationReport.mockImplementation(() => Promise.resolve(mocks.report!));
  });

  afterEach(() => {
    window.localStorage.clear();
    vi.clearAllMocks();
  });

  it("derives a flat account list from the allocations with quota, endpoint and usage state", async () => {
    renderList("account");

    expect(await screen.findByText("Lab account")).toBeVisible();
    expect(rowLabel("Lab account").textContent).toBe(`Lab account · ${formatBytes(GIB)} · Ceph canonical · Recent usage`);
    expect(rowLabel("Archive account").textContent).toBe(
      `Archive account · ${formatBytes(2 * GIB)} · Ceph archive · Partial coverage`,
    );
    for (const button of ["Edit", "Edit quota", "Workspace access"]) {
      expect(screen.getAllByRole("button", { name: button }).length).toBeGreaterThan(0);
    }
  });

  it("filters the flat list by allocation", async () => {
    const user = userEvent.setup();
    renderList("account");

    await screen.findByText("Lab account");
    await user.selectOptions(screen.getByLabelText("Allocation"), "6");
    expect(screen.getByText("Archive account")).toBeVisible();
    expect(screen.queryByText("Lab account")).toBeNull();
    await user.selectOptions(screen.getByLabelText("Allocation"), "");
    expect(screen.getByText("Lab account")).toBeVisible();
  });

  it("hides the allocation filter when a single allocation carries the kind", async () => {
    mocks.organization!.allocations = [allocation(5, "Ceph canonical", [accountResource(3, "Lab account", GIB)])];
    renderList("account");

    expect(await screen.findByText("Lab account")).toBeVisible();
    expect(screen.queryByLabelText("Allocation")).toBeNull();
  });

  it("shows the empty state and the provisioning CTA to the storage page", async () => {
    mocks.organization!.allocations = [];
    renderList("account");

    expect(await screen.findByText("No RGW accounts")).toBeVisible();
    expect(screen.getByRole("link", { name: "Add RGW Accounts" })).toHaveAttribute("href", "/organization/1/storage");
  });

  it("renders the RGW users page with its own kind and empty state", async () => {
    mocks.organization!.allocations = [allocation(5, "Ceph canonical", [accountResource(3, "Lab account", GIB)])];
    renderList("s3_user");

    expect(await screen.findByText("No RGW users")).toBeVisible();
    expect(screen.getByRole("link", { name: "Add RGW Users" })).toHaveAttribute("href", "/organization/1/storage");
    expect(screen.queryByText("Lab account")).toBeNull();
  });

  it("hides the provisioning CTA when the kind cannot be provisioned", async () => {
    mocks.organization!.allocations = [];
    mocks.organization!.can_provision_accounts = false;
    renderList("account");

    expect(await screen.findByText("No RGW accounts")).toBeVisible();
    expect(screen.queryByRole("link", { name: "Add RGW Accounts" })).toBeNull();
  });

  it("retries a failed organization report load", async () => {
    let failReport = true;
    mocks.getOrganizationReport.mockImplementation(() => (
      failReport ? Promise.reject(new Error("offline")) : Promise.resolve(mocks.report!)
    ));
    const user = userEvent.setup();
    renderList("account");

    expect(await screen.findByText("Could not load organization report")).toBeVisible();
    expect(rowLabel("Lab account").textContent).not.toContain("Recent usage");
    failReport = false;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => {
      expect(rowLabel("Lab account").textContent).toContain("Recent usage");
    });
  });
});
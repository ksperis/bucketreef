import { render, screen, waitFor, within } from "@testing-library/react";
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
  listDelegatedOrganizationMembers: vi.fn(),
  listDelegatedOrganizationGroups: vi.fn(),
  getOrganizationReport: vi.fn(),
  clientGet: vi.fn(),
  clientPut: vi.fn(),
  clientPost: vi.fn(),
  clientDelete: vi.fn(),
}));

vi.mock("../../api/organizations", () => ({
  listDelegatedOrganizations: mocks.listDelegatedOrganizations,
  getDelegatedOrganization: mocks.getDelegatedOrganization,
  organizationPath: (id: number) => `/organizations/${id}`,
  allocationResourcePath: (path: string, kind: string, id: number) => `${path}/resources/${kind}/${id}`,
  listDelegatedOrganizationMembers: mocks.listDelegatedOrganizationMembers,
  listDelegatedOrganizationGroups: mocks.listDelegatedOrganizationGroups,
  getOrganizationReport: mocks.getOrganizationReport,
  downloadOrganizationReport: vi.fn(),
  listOrganizationAudit: vi.fn(),
}));

vi.mock("../../api/client", () => ({
  default: {
    get: mocks.clientGet, put: mocks.clientPut, post: mocks.clientPost, delete: mocks.clientDelete,
  },
  isApiError: () => false,
}));

vi.mock("../../auth/useRecentWebAuthnStepUp", () => ({
  useRecentWebAuthnStepUp: () => ({
    runWithStepUp: (mutation: () => Promise<unknown>) => mutation(),
    verificationDialog: null,
  }),
  isRecentWebAuthnVerificationCancelled: () => false,
}));

vi.mock("../../components/GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({
    generalSettings: {
      manager_enabled: true, portal_enabled: true, browser_enabled: true,
      browser_root_enabled: true, browser_portal_enabled: true,
    },
  }),
}));

const GIB = 1024 * 1024 * 1024;

function accountResource(id: number, name: string, quota: number): OrganizationResource {
  return { kind: "account", id, name, description: null, rgw_identifier: `RGW${id}`, rgw_tenant: "", email: null, quota_bytes: String(quota) };
}

function s3UserResource(id: number, name: string, quota: number): OrganizationResource {
  return { kind: "s3_user", id, name, description: null, rgw_identifier: `UID${id}`, rgw_tenant: "", email: null, quota_bytes: String(quota) };
}

function allocation(id: number, endpoint: string, resources: OrganizationResource[], overrides: Partial<StorageAllocation> = {}): StorageAllocation {
  return {
    id, storage_endpoint_id: id, storage_endpoint_name: endpoint,
    capacity_bytes: String(4 * GIB), scope_kind: "zone", scope_key: `zone-${id}`,
    assigned_bytes: String(resources.reduce((sum, resource) => sum + Number(resource.quota_bytes), 0)),
    reserved_bytes: "0",
    available_bytes: String(GIB),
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
      used_bytes: String(GIB / 4), observed_resources: 1, fresh_resources: 1, total_resources: 1,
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
      used_bytes: String(GIB / 4), observed_resources: 1, fresh_resources: 1, total_resources: 1,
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

/** One inventory row holds the name, RGW identifier, endpoint, quota and usage state. */
function row(name: string): HTMLElement {
  const cell = screen.getByText(name, { exact: true }).closest("tr");
  expect(cell).not.toBeNull();
  return cell!;
}

describe("OrganizationResourceList", () => {
  beforeEach(() => {
    mocks.organization = {
      ...summary(1, "Research"),
      allocations: [
        allocation(5, "Ceph canonical", [accountResource(3, "Lab account", GIB)]),
        allocation(6, "Ceph archive", [accountResource(4, "Archive account", 2 * GIB), s3UserResource(8, "Lab rgw user", GIB / 2)]),
      ],
      user_count: 0, active_user_count: 0, group_count: 0, membership_count: 0,
      can_provision_accounts: true,
      can_provision_s3_users: true,
    };
    mocks.report = report([allocationUsage(5, "fresh"), allocationUsage(6, "partial")]);
    mocks.listDelegatedOrganizations.mockImplementation(() => Promise.resolve([summary(1, "Research")]));
    mocks.getDelegatedOrganization.mockImplementation(() => Promise.resolve(mocks.organization!));
    mocks.listDelegatedOrganizationMembers.mockResolvedValue({
      items: [], total: 0, page: 1, page_size: 25, has_next: false,
    });
    mocks.listDelegatedOrganizationGroups.mockResolvedValue({
      items: [], total: 0, page: 1, page_size: 25, has_next: false,
    });
    mocks.getOrganizationReport.mockImplementation(() => Promise.resolve(mocks.report!));
    mocks.clientGet.mockResolvedValue({ data: [] });
  });

  afterEach(() => {
    window.localStorage.clear();
    vi.clearAllMocks();
  });

  it("derives a flat account table from the allocations with quota, endpoint and usage state", async () => {
    renderList("account");

    expect(await screen.findByText("Lab account")).toBeVisible();
    expect(row("Lab account").textContent).toContain("RGW3");
    expect(row("Lab account").textContent).toContain("Ceph canonical");
    expect(row("Lab account").textContent).toContain(formatBytes(GIB));
    expect(row("Lab account").textContent).toContain("Recent usage");
    expect(row("Archive account").textContent).toContain("Partial coverage");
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

  it("narrows the list with the search box", async () => {
    const user = userEvent.setup();
    renderList("account");

    await screen.findByText("Lab account");
    await user.type(screen.getByPlaceholderText("Search by name, description, or RGW ID"), "archive");
    expect(screen.getByText("Archive account")).toBeVisible();
    expect(screen.queryByText("Lab account")).toBeNull();
  });

  it("hides the allocation filter when a single allocation carries the kind", async () => {
    mocks.organization!.allocations = [allocation(5, "Ceph canonical", [accountResource(3, "Lab account", GIB)])];
    renderList("account");

    expect(await screen.findByText("Lab account")).toBeVisible();
    expect(screen.queryByLabelText("Allocation")).toBeNull();
  });

  it("shows the empty state without a creation action when no allocation has headroom", async () => {
    mocks.organization!.allocations = [];
    renderList("account");

    expect(await screen.findByText("No RGW accounts")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Create RGW account" })).toBeNull();
  });

  it("renders the RGW users page with its own kind and empty state", async () => {
    mocks.organization!.allocations = [allocation(5, "Ceph canonical", [accountResource(3, "Lab account", GIB)])];
    renderList("s3_user");

    expect(await screen.findByText("No RGW users")).toBeVisible();
    expect(screen.getByRole("button", { name: "Create RGW user" })).toBeVisible();
    expect(screen.queryByText("Lab account")).toBeNull();
  });

  it("hides the creation action when the kind cannot be provisioned", async () => {
    mocks.organization!.can_provision_accounts = false;
    renderList("account");

    expect(await screen.findByText("Lab account")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Create RGW account" })).toBeNull();
  });

  it("retries provisioning with the same ID and extended fields after losing a response", async () => {
    mocks.clientPost.mockRejectedValueOnce(new Error("Response lost")).mockResolvedValueOnce({
      data: {
        id: "op-1", resource_id: 3, resource_kind: "account", rgw_identifier: "RGWNEW", rgw_tenant: "",
        action: "provision", state: "confirmed", target_bytes: String(GIB), reserved_bytes: "0",
      },
    });
    const user = userEvent.setup();
    renderList("account");

    await user.click(await screen.findByRole("button", { name: "Create RGW account" }));
    const dialog = await screen.findByRole("dialog", { name: "Create RGW account" });
    expect(within(dialog).getByLabelText("Name")).toBeVisible();
    expect(within(dialog).getByLabelText("Description")).toBeVisible();
    expect(within(dialog).getByLabelText("Email contact")).toBeVisible();
    expect(within(dialog).getByLabelText("Object quota")).toBeVisible();
    await user.type(within(dialog).getByLabelText("Name"), "New account");
    await user.type(within(dialog).getByLabelText("Description"), "Extended fields");
    await user.type(within(dialog).getByLabelText("Email contact"), "contact@example.com");
    await user.clear(within(dialog).getByLabelText("Storage quota"));
    await user.type(within(dialog).getByLabelText("Storage quota"), "1");
    await user.type(within(dialog).getByLabelText("Object quota"), "5");
    const submit = within(dialog).getByRole("button", { name: "Create RGW account" });
    await user.click(submit);
    await within(dialog).findByRole("alert");
    const requestId = mocks.clientPost.mock.calls[0][1].request_id;
    expect(requestId).toEqual(expect.any(String));
    await user.click(submit);

    await waitFor(() => {
      expect(mocks.clientPost).toHaveBeenNthCalledWith(2, "/organizations/1/allocations/5/accounts", {
        name: "New account", description: "Extended fields", email: "contact@example.com",
        quota_bytes: String(GIB), quota_max_objects: 5, request_id: requestId,
      });
    });
    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "Create RGW account" })).toBeNull();
    });
  });

  it("follows a full allocation's pending creation and retries with a new ID after failure", async () => {
    const availableOrganization = mocks.organization!;
    const [source, other] = availableOrganization.allocations;
    const operation = {
      resource_id: null, resource_kind: "account", rgw_identifier: "RGWNEW", rgw_tenant: "",
      action: "provision", target_bytes: String(GIB),
    };
    mocks.clientPost.mockImplementationOnce(async (_path, payload) => {
      mocks.organization = {
        ...availableOrganization, allocations: [{ ...source, available_bytes: "0", reserved_bytes: String(GIB) }, other],
      };
      return { data: { ...operation, state: "applying", reserved_bytes: String(GIB), id: payload.request_id } };
    });
    const user = userEvent.setup();
    renderList("account");

    await user.click(await screen.findByRole("button", { name: "Create RGW account" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Create RGW account" }));
    await user.type(dialog.getByLabelText("Name"), "Pending account");
    const submit = dialog.getByRole("button", { name: "Create RGW account" });
    await user.click(submit);
    await waitFor(() => expect(mocks.getDelegatedOrganization).toHaveBeenCalledTimes(2));
    const requestId = mocks.clientPost.mock.calls[0][1].request_id;
    expect(await dialog.findByText(`applying (${requestId})`)).toBeVisible();
    expect(dialog.getByLabelText("Allocation")).toBeDisabled();
    expect(dialog.getByLabelText("Allocation")).toHaveValue("5");
    expect(submit).toBeDisabled();

    mocks.clientGet.mockImplementationOnce(async () => {
      mocks.organization = availableOrganization;
      return { data: { ...operation, state: "failed", reserved_bytes: "0", id: requestId } };
    });
    await user.click(dialog.getByRole("button", { name: "Refresh status" }));
    expect(mocks.clientGet).toHaveBeenCalledWith(`/organizations/1/allocations/5/operations/${requestId}`);
    expect(await dialog.findByText(`failed (${requestId})`)).toBeVisible();
    await waitFor(() => expect(submit).toBeEnabled());

    mocks.clientPost.mockImplementationOnce(async (_path, payload) => ({
      data: { ...operation, state: "confirmed", reserved_bytes: "0", id: payload.request_id },
    }));
    await user.click(submit);
    expect(mocks.clientPost.mock.calls[1][0]).toBe("/organizations/1/allocations/5/accounts");
    expect(mocks.clientPost.mock.calls[1][1].request_id).not.toBe(requestId);
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Create RGW account" })).toBeNull());
  });

  it("blocks the creation submit above the allocation available capacity", async () => {
    const user = userEvent.setup();
    renderList("account");

    await user.click(await screen.findByRole("button", { name: "Create RGW account" }));
    const dialog = await screen.findByRole("dialog", { name: "Create RGW account" });
    await user.type(within(dialog).getByLabelText("Name"), "New account");
    await user.clear(within(dialog).getByLabelText("Storage quota"));
    await user.type(within(dialog).getByLabelText("Storage quota"), "2");
    expect(within(dialog).getByRole("button", { name: "Create RGW account" })).toBeDisabled();
    await user.clear(within(dialog).getByLabelText("Storage quota"));
    await user.type(within(dialog).getByLabelText("Storage quota"), "1");
    expect(within(dialog).getByRole("button", { name: "Create RGW account" })).toBeEnabled();
  });

  it("opens the full-page editor from a row action and returns to the list", async () => {
    const user = userEvent.setup();
    renderList("account");

    await screen.findByText("Lab account");
    await user.click(within(row("Lab account")).getByRole("button", { name: "Edit" }));
    expect(await screen.findByRole("heading", { name: "Account details" })).toBeVisible();
    expect(screen.getByRole("heading", { name: "Edit Lab account" })).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Back" }));
    expect(await screen.findByText("Lab account")).toBeVisible();
    expect(screen.queryByRole("heading", { name: "Account details" })).toBeNull();
  });

  it("retries a failed organization report load", async () => {
    let failReport = true;
    mocks.getOrganizationReport.mockImplementation(() => (
      failReport ? Promise.reject(new Error("offline")) : Promise.resolve(mocks.report!)
    ));
    const user = userEvent.setup();
    renderList("account");

    expect(await screen.findByText("Could not load organization report")).toBeVisible();
    expect(row("Lab account").textContent).not.toContain("Recent usage");
    failReport = false;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => {
      expect(row("Lab account").textContent).toContain("Recent usage");
    });
  });
});

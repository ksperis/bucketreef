import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import type { AdminOrganizationSummary, OrganizationDetail, StorageAllocation } from "../../api/organizations";
import { LanguageProvider } from "../../components/language";
import OrganizationsPage from "./OrganizationsPage";

const mocks = vi.hoisted(() => ({
  listOrganizations: vi.fn(),
  getOrganization: vi.fn(),
  saveOrganization: vi.fn(),
  listStorageEndpoints: vi.fn(),
  clientPost: vi.fn(),
  clientDelete: vi.fn(),
  organizationsEnabled: true,
}));

vi.mock("../../api/organizations", () => ({
  listOrganizations: mocks.listOrganizations,
  getOrganization: mocks.getOrganization,
  saveOrganization: mocks.saveOrganization,
  organizationAllocationsPath: (id: number) => `/admin/organizations/${id}/allocations`,
}));

vi.mock("../../api/storageEndpoints", () => ({
  listStorageEndpoints: mocks.listStorageEndpoints,
}));

vi.mock("../../api/client", () => ({
  default: { get: vi.fn(), put: vi.fn(), post: mocks.clientPost, delete: mocks.clientDelete },
  isApiError: (error: unknown) => Boolean(error && typeof error === "object" && "isApiError" in error),
}));

vi.mock("../../auth/useRecentWebAuthnStepUp", () => ({
  useRecentWebAuthnStepUp: () => ({
    runWithStepUp: (mutation: () => Promise<unknown>) => mutation(),
    verificationDialog: null,
  }),
}));

vi.mock("../../components/GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({ generalSettings: { organizations_enabled: mocks.organizationsEnabled } }),
}));

vi.mock("./OrganizationPrincipalsPanel", () => ({
  default: ({ organization }: { organization: OrganizationDetail }) => (
    <div data-testid="principals-panel">{organization.name}</div>
  ),
}));

vi.mock("./OrganizationAllocationPanel", () => ({
  default: ({ allocation, canProvision }: { allocation: StorageAllocation; canProvision: boolean }) => (
    <div data-testid="allocation-panel">{`${allocation.storage_endpoint_name}:${String(canProvision)}`}</div>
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

function detail(id: number, name: string, overrides: Partial<OrganizationDetail> = {}): OrganizationDetail {
  return {
    id, name, description: null, is_active: true,
    allocations: [allocation(10 + id, "Ceph canonical")],
    users: [], groups: [], user_admins: [], group_admins: [],
    ...overrides,
  };
}

function summary(id: number, name: string, allocationCount: number, isActive = true): AdminOrganizationSummary {
  return { id, name, description: null, is_active: isActive, allocation_count: allocationCount };
}

function paginated(items: AdminOrganizationSummary[]) {
  return { items, total: items.length, page: 1, page_size: 25, has_next: false };
}

function forbidden(): Error {
  return Object.assign(new Error("Request failed with status code 403"), {
    isApiError: true,
    response: { status: 403, data: { detail: "Organization not found." } },
  });
}

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="location">{`${location.pathname}${location.search}`}</div>;
}

function renderPage(initialEntries = ["/admin/organizations"]) {
  return render(
    <LanguageProvider>
      <MemoryRouter initialEntries={initialEntries}>
        <Routes>
          <Route path="/admin/organizations" element={<><OrganizationsPage /><LocationProbe /></>} />
        </Routes>
      </MemoryRouter>
    </LanguageProvider>,
  );
}

describe("OrganizationsPage", () => {
  beforeEach(() => {
    mocks.organizationsEnabled = true;
    mocks.listOrganizations.mockImplementation(() => Promise.resolve(paginated([
      summary(7, "Research", 1), summary(8, "Engineering", 0, false),
    ])));
    mocks.getOrganization.mockImplementation((id: number) => Promise.resolve(detail(id, `Org ${id}`)));
    mocks.listStorageEndpoints.mockImplementation(() => Promise.resolve([]));
    mocks.saveOrganization.mockImplementation((form: { name: string }, id?: number) => Promise.resolve({
      ...form, description: null, is_active: true, id: id ?? 9,
    }));
    mocks.clientPost.mockResolvedValue({ data: {} });
    mocks.clientDelete.mockResolvedValue({ data: {} });
  });

  afterEach(() => {
    window.localStorage.clear();
    vi.clearAllMocks();
  });

  it("lists organizations with their status and allocation counts and opens the editor", async () => {
    const user = userEvent.setup();
    renderPage();

    expect(await screen.findByText("Research")).toBeVisible();
    const researchRow = screen.getByText("Research").closest("tr");
    expect(researchRow).not.toBeNull();
    expect(within(researchRow!).getByText("Active")).toBeVisible();
    expect(within(researchRow!).getByText("1")).toBeVisible();
    const engineeringRow = screen.getByText("Engineering").closest("tr");
    expect(engineeringRow).not.toBeNull();
    expect(within(engineeringRow!).getByText("Inactive")).toBeVisible();
    expect(within(engineeringRow!).getByText("0")).toBeVisible();

    await user.click(within(researchRow!).getByRole("button", { name: "Edit" }));
    expect(await screen.findByRole("heading", { name: "Org 7" })).toBeVisible();
    expect(screen.getByRole("tab", { name: "Members and administrators" })).toBeVisible();
    expect(screen.getByTestId("location")).toHaveTextContent("/admin/organizations?organization_id=7");
  });

  it("searches organizations through the paginated listing query", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByText("Research");
    await user.type(screen.getByRole("searchbox"), "Resear");

    await waitFor(() => {
      expect(mocks.listOrganizations).toHaveBeenCalledWith(
        expect.objectContaining({ page: 1, page_size: 25, search: "Resear", sort_by: "name", sort_dir: "asc" }),
      );
    });
  });

  it("shows the empty state when no organization exists", async () => {
    mocks.listOrganizations.mockImplementation(() => Promise.resolve(paginated([])));
    renderPage();

    expect(await screen.findByText("No organizations")).toBeVisible();
    expect(screen.getByRole("button", { name: "New organization" })).toBeEnabled();
  });

  it("reports a failed organization list load", async () => {
    mocks.listOrganizations.mockRejectedValue(Object.assign(new Error("Service unavailable"), {
      isApiError: true,
      response: { status: 503, data: { detail: "Service temporarily unavailable." } },
    }));
    renderPage();

    expect(await screen.findByText("Service temporarily unavailable.")).toBeVisible();
    expect(screen.queryByText("No organizations")).toBeNull();
  });

  it("opens the deep-linked organization editor with its configuration tabs", async () => {
    const user = userEvent.setup();
    mocks.getOrganization.mockImplementation((id: number) => Promise.resolve(id === 7 ? detail(7, "Research") : detail(id, `Org ${id}`)));
    renderPage(["/admin/organizations?organization_id=7"]);

    expect(await screen.findByRole("heading", { name: "Research" })).toBeVisible();
    expect(screen.getByLabelText("Name")).toHaveValue("Research");
    await user.click(screen.getByRole("tab", { name: "Members and administrators" }));
    expect(screen.getByTestId("principals-panel")).toHaveTextContent("Research");
    await user.click(screen.getByRole("tab", { name: "Allocations" }));
    expect(screen.getByTestId("allocation-panel")).toHaveTextContent("Ceph canonical:true");
    expect(screen.getByRole("button", { name: "Add allocation" })).toBeDisabled();
  });

  it("offers realm-scoped endpoints, disables allocated scopes, and explains ineligible topologies", async () => {
    const user = userEvent.setup();
    mocks.listStorageEndpoints.mockImplementation(() => Promise.resolve([
      { id: 21, name: "Zone one", endpoint_url: "https://z1.example.test", provider: "ceph", realm_id: "realm-one", zonegroup_id: "group-one", zone_id: "z1" },
      { id: 22, name: "Zone two", endpoint_url: "https://z2.example.test", provider: "ceph", realm_id: "realm-one", zonegroup_id: "group-one", zone_id: "z2" },
      { id: 23, name: "Standalone zone", endpoint_url: "https://standalone.example.test", provider: "ceph", realm_id: null, zonegroup_id: null, zone_id: "zone-17" },
      { id: 24, name: "Partial topology", endpoint_url: "https://partial.example.test", provider: "ceph", realm_id: "realm-two", zonegroup_id: null, zone_id: "z9" },
      { id: 25, name: "Foreign provider", endpoint_url: "https://foreign.example.test", provider: "s3", realm_id: null, zonegroup_id: null, zone_id: null },
      { id: 26, name: "Plain endpoint", endpoint_url: "https://plain.example.test", provider: "ceph", realm_id: null, zonegroup_id: null, zone_id: null },
    ]));
    renderPage(["/admin/organizations?organization_id=7"]);

    expect(await screen.findByRole("heading", { name: "Org 7" })).toBeVisible();
    await user.click(screen.getByRole("tab", { name: "Allocations" }));
    const select = screen.getByLabelText("S3 Endpoint");
    expect(within(select).getAllByRole("option").map((option) => option.textContent)).toEqual([
      "Select",
      "Zone one (realm-one · group-one · z1)",
      "Zone two (realm-one · group-one · z2)",
      "Standalone zone (zone-17) — Already allocated",
      "Partial topology — Partial identity",
      "Plain endpoint — No topology declared",
    ]);
    expect(within(select).getByRole("option", { name: "Zone one (realm-one · group-one · z1)" })).toBeEnabled();
    expect(within(select).getByRole("option", { name: /Standalone zone/ })).toBeDisabled();
    expect(within(select).getByRole("option", { name: /Partial topology/ })).toBeDisabled();
    expect(within(select).getByRole("option", { name: /Plain endpoint/ })).toBeDisabled();
  });

  it("explains when no registered endpoint is eligible for allocations", async () => {
    const user = userEvent.setup();
    mocks.listStorageEndpoints.mockImplementation(() => Promise.resolve([
      { id: 24, name: "Partial topology", endpoint_url: "https://partial.example.test", provider: "ceph", realm_id: "realm-two", zonegroup_id: null, zone_id: "z9" },
    ]));
    renderPage(["/admin/organizations?organization_id=7"]);

    expect(await screen.findByRole("heading", { name: "Org 7" })).toBeVisible();
    await user.click(screen.getByRole("tab", { name: "Allocations" }));
    expect(screen.getByText(
      "No eligible Ceph endpoint is registered. An allocation endpoint must declare a standalone zone, or a realm with its zonegroup and zone.",
    )).toBeVisible();
    const select = screen.getByLabelText("S3 Endpoint");
    expect(within(select).getByRole("option", { name: "Partial topology — Partial identity" })).toBeDisabled();
  });

  it("reports a refused deep link to an organization outside the provider scope", async () => {
    mocks.getOrganization.mockImplementation((id: number) => (id === 999 ? Promise.reject(forbidden()) : Promise.resolve(detail(id, `Org ${id}`))));
    renderPage(["/admin/organizations?organization_id=999"]);

    expect(await screen.findByText("Organization not found.")).toBeVisible();
    expect(screen.queryByLabelText("Name")).toBeNull();
  });

  it("creates an organization and switches the editor to the saved organization", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByText("Research");
    await user.click(screen.getByRole("button", { name: "New organization" }));
    expect(screen.queryByRole("tab", { name: "Members and administrators" })).toBeNull();
    expect(screen.getByRole("heading", { name: "New organization" })).toBeVisible();
    await user.type(screen.getByLabelText("Name"), "New org");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(mocks.saveOrganization).toHaveBeenCalledWith(
        { name: "New org", description: null, is_active: true }, undefined,
      );
    });
    await waitFor(() => {
      expect(screen.getByTestId("location")).toHaveTextContent("/admin/organizations?organization_id=9");
    });
    expect(await screen.findByRole("heading", { name: "Org 9" })).toBeVisible();
    expect(screen.getByRole("tab", { name: "Allocations" })).toBeVisible();
  });

  it("saves general changes of an existing organization", async () => {
    const user = userEvent.setup();
    mocks.getOrganization.mockImplementation((id: number) => Promise.resolve(id === 7 ? detail(7, "Research") : detail(id, `Org ${id}`)));
    renderPage(["/admin/organizations?organization_id=7"]);

    await screen.findByRole("heading", { name: "Research" });
    expect(screen.getByRole("button", { name: "Done" })).toBeVisible();
    await user.clear(screen.getByLabelText("Name"));
    await user.type(screen.getByLabelText("Name"), "Research renamed");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(mocks.saveOrganization).toHaveBeenCalledWith(
        { name: "Research renamed", description: null, is_active: true }, 7,
      );
    });
  });

  it("deletes an organization after confirmation and returns to the list", async () => {
    const user = userEvent.setup();
    mocks.getOrganization.mockImplementation((id: number) => Promise.resolve(id === 7 ? detail(7, "Research") : detail(id, `Org ${id}`)));
    renderPage(["/admin/organizations?organization_id=7"]);

    await screen.findByRole("heading", { name: "Research" });
    await user.click(screen.getByRole("button", { name: "Delete" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));

    await waitFor(() => {
      expect(mocks.clientDelete).toHaveBeenCalledWith("/admin/organizations/7");
    });
    await waitFor(() => {
      expect(screen.getByTestId("location")).toHaveTextContent("/admin/organizations");
    });
    expect(await screen.findByText("Research")).toBeVisible();
  });

  it("guards unsaved general changes when leaving the editor", async () => {
    const user = userEvent.setup();
    mocks.getOrganization.mockImplementation((id: number) => Promise.resolve(id === 7 ? detail(7, "Research") : detail(id, `Org ${id}`)));
    renderPage(["/admin/organizations?organization_id=7"]);

    await screen.findByRole("heading", { name: "Research" });
    await user.type(screen.getByLabelText("Name"), " x");
    await user.click(screen.getByRole("button", { name: "Back" }));
    expect(await screen.findByText("Discard changes?")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Keep editing" }));
    expect(screen.getByRole("heading", { name: "Research" })).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Back" }));
    await user.click(await screen.findByRole("button", { name: "Discard changes" }));

    await waitFor(() => {
      expect(screen.getByTestId("location")).toHaveTextContent("/admin/organizations");
    });
    expect(await screen.findByText("Research")).toBeVisible();
  });

  it("keeps allocation provisioning disabled while the organizations feature is off", async () => {
    const user = userEvent.setup();
    mocks.organizationsEnabled = false;
    mocks.getOrganization.mockImplementation((id: number) => Promise.resolve(id === 7 ? detail(7, "Research") : detail(id, `Org ${id}`)));
    renderPage(["/admin/organizations?organization_id=7"]);

    await screen.findByRole("heading", { name: "Research" });
    await user.click(screen.getByRole("tab", { name: "Allocations" }));
    expect(screen.getByTestId("allocation-panel")).toHaveTextContent("Ceph canonical:false");
  });
});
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
    capacity_bytes: 4 * GIB, assigned_bytes: 0, reserved_bytes: 0, available_bytes: 4 * GIB,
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
    mocks.listOrganizations.mockImplementation(() => Promise.resolve([
      summary(7, "Research", 1), summary(8, "Engineering", 0, false),
    ]));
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
    expect(screen.getByText("· Active")).toBeVisible();
    expect(screen.getByText("· Inactive")).toBeVisible();
    expect(screen.getByText("1 Allocations")).toBeVisible();
    expect(screen.getByText("0 Allocations")).toBeVisible();

    const researchRow = screen.getByText("Research").closest("li");
    expect(researchRow).not.toBeNull();
    await user.click(within(researchRow!).getByRole("button", { name: "Edit" }));
    expect(await screen.findByRole("heading", { name: "Org 7" })).toBeVisible();
    expect(screen.getByRole("tab", { name: "Members and administrators" })).toBeVisible();
    expect(screen.getByTestId("location")).toHaveTextContent("/admin/organizations?organization_id=7");
  });

  it("shows the empty state when no organization exists", async () => {
    mocks.listOrganizations.mockImplementation(() => Promise.resolve([]));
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
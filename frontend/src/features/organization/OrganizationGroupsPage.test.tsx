import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import type {
  DelegatedOrganization, OrganizationGroup, OrganizationMember, OrganizationResourceGrant, OrganizationSummary,
} from "../../api/organizations";
import { LanguageProvider } from "../../components/language";
import OrganizationGroupsPage from "./OrganizationGroupsPage";
import { OrganizationWorkspaceProvider } from "./OrganizationContext";

const mocks = vi.hoisted(() => ({
  organization: null as DelegatedOrganization | null,
  listDelegatedOrganizations: vi.fn(),
  getDelegatedOrganization: vi.fn(),
  listDelegatedOrganizationGroups: vi.fn(),
  listDelegatedOrganizationMembers: vi.fn(),
  getDelegatedOrganizationGroup: vi.fn(),
  listOrganizationGroupGrants: vi.fn(),
  clientPost: vi.fn(),
  clientPut: vi.fn(),
  clientDelete: vi.fn(),
}));

vi.mock("../../api/organizations", async (importOriginal) => ({
  ...await importOriginal<typeof import("../../api/organizations")>(),
  listDelegatedOrganizations: mocks.listDelegatedOrganizations,
  getDelegatedOrganization: mocks.getDelegatedOrganization,
  organizationPath: (id: number) => `/organizations/${id}`,
  listDelegatedOrganizationGroups: mocks.listDelegatedOrganizationGroups,
  listDelegatedOrganizationMembers: mocks.listDelegatedOrganizationMembers,
  getDelegatedOrganizationGroup: mocks.getDelegatedOrganizationGroup,
  listOrganizationGroupGrants: mocks.listOrganizationGroupGrants,
}));

vi.mock("../../api/client", () => ({
  default: { post: mocks.clientPost, put: mocks.clientPut, delete: mocks.clientDelete },
  isApiError: () => false,
}));

vi.mock("../../auth/useRecentWebAuthnStepUp", () => ({
  useRecentWebAuthnStepUp: () => ({
    runWithStepUp: (mutation: () => Promise<unknown>) => mutation(),
    verificationDialog: null,
  }),
  isRecentWebAuthnVerificationCancelled: () => false,
}));

const editableGroup: OrganizationGroup = {
  id: 9, name: "Lab group", description: "Lab access",
  members: [{ id: 7, name: "Lab member" }], membership_editable: true,
};

const providerGroup: OrganizationGroup = {
  id: 10, name: "Protected group", description: null,
  members: [], membership_editable: false,
};

const labMember: OrganizationMember = {
  id: 7, name: "Lab member", email: "lab.member@example.com", full_name: "Lab member", avatar: null,
  is_active: true, has_local_password: true, can_disable: true, can_update: true, can_enable: false, can_receive_grants: true,
};

const providerGrant: OrganizationResourceGrant = {
  resource_kind: "s3_user", resource_id: 3, resource_name: "Lab RGW user",
  manager_role: null, manager_access: true, portal_role: null, browser_mode: "shared_key", provider_managed: true,
};

function summary(id: number, name: string): OrganizationSummary {
  return { id, name, description: null, is_active: true };
}

/** Both inventories live server side; the test stands in for the routes. */
let inventoryGroups: OrganizationGroup[] = [];
let inventoryMembers: OrganizationMember[] = [];

function page<T>(rows: T[], params?: Record<string, unknown>) {
  const size = Number(params?.page_size ?? 25);
  const start = (Number(params?.page ?? 1) - 1) * size;
  return { items: rows.slice(start, start + size), total: rows.length, page: Number(params?.page ?? 1), page_size: size, has_next: false };
}

function renderGroups(path = "/organization/1/groups") {
  return render(
    <LanguageProvider>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/organization/:organizationId/groups" element={(
            <OrganizationWorkspaceProvider>
              <OrganizationGroupsPage />
            </OrganizationWorkspaceProvider>
          )} />
        </Routes>
      </MemoryRouter>
    </LanguageProvider>,
  );
}

/** One inventory row holds the name, the description and the member stack. */
function row(name: string): HTMLElement {
  const cell = screen.getByText(name, { exact: true }).closest("tr");
  expect(cell).not.toBeNull();
  return cell!;
}

describe("OrganizationGroupsPage", () => {
  beforeEach(() => {
    inventoryGroups = [editableGroup, providerGroup];
    inventoryMembers = [labMember];
    mocks.organization = {
      ...summary(1, "Research"),
      allocations: [],
      user_count: 1, active_user_count: 1, group_count: 2, membership_count: 1,
      can_provision_accounts: true,
      can_provision_s3_users: false,
    };
    mocks.listDelegatedOrganizations.mockImplementation(() => Promise.resolve([summary(1, "Research")]));
    mocks.getDelegatedOrganization.mockImplementation(() => Promise.resolve(mocks.organization!));
    mocks.listDelegatedOrganizationGroups.mockImplementation((_id: number, params?: Record<string, unknown>) => {
      const search = String(params?.search ?? "").trim().toLowerCase();
      const rows = search
        ? inventoryGroups.filter((group) =>
            [group.name, group.description ?? ""].some((value) => value.toLowerCase().includes(search)))
        : [...inventoryGroups];
      return Promise.resolve(page(rows, params));
    });
    mocks.listDelegatedOrganizationMembers.mockImplementation((_id: number, params?: Record<string, unknown>) => {
      const search = String(params?.search ?? "").trim().toLowerCase();
      const rows = search
        ? inventoryMembers.filter((member) =>
            [member.name, member.email].some((value) => value.toLowerCase().includes(search)))
        : [...inventoryMembers];
      return Promise.resolve(page(rows, params));
    });
    mocks.clientPost.mockImplementation(() => Promise.resolve({ data: {} }));
    mocks.clientPut.mockImplementation(() => Promise.resolve({ data: {} }));
    mocks.clientDelete.mockImplementation(() => Promise.resolve({ data: {} }));
    mocks.getDelegatedOrganizationGroup.mockResolvedValue(providerGroup);
    mocks.listOrganizationGroupGrants.mockResolvedValue([]);
  });

  afterEach(() => {
    window.localStorage.clear();
    vi.clearAllMocks();
  });

  it("lists groups with their members and hides delete for provider-managed ones", async () => {
    renderGroups();

    expect(await screen.findByText("Lab group")).toBeVisible();
    expect(row("Lab group").textContent).toContain("Lab access");
    expect(row("Lab group").textContent).toContain("Lab member");
    expect(screen.getByText("Protected group")).toBeVisible();
    expect(screen.getAllByRole("button", { name: "Edit" })).toHaveLength(2);
    expect(screen.getAllByRole("button", { name: "Delete" })).toHaveLength(1);
    expect(screen.getByRole("button", { name: "New group" })).toBeVisible();
  });

  it("narrows the list with the search box", async () => {
    const user = userEvent.setup();
    renderGroups();

    await screen.findByText("Lab group");
    await user.type(screen.getByPlaceholderText("Search by name or description"), "protected");
    // The unfiltered first page lists both groups; only the filtered server
    // response shrinks the inventory to the single match.
    expect(await screen.findByText("1 entry")).toBeVisible();
    expect(screen.getByText("Protected group")).toBeVisible();
    expect(screen.queryByText("Lab group")).toBeNull();
  });

  it("shows the empty groups state", async () => {
    inventoryGroups = [];
    renderGroups();

    expect(await screen.findByText("No groups")).toBeVisible();
    expect(screen.getByRole("button", { name: "New group" })).toBeVisible();
  });

  it("creates a group with members picked across inventory pages", async () => {
    inventoryMembers = [
      labMember,
      ...Array.from({ length: 25 }, (_, index) => ({
        ...labMember, id: 100 + index, name: `Member ${index + 1}`, email: `member.${index + 1}@example.com`,
      })),
    ];
    const user = userEvent.setup();
    renderGroups();

    await user.click(await screen.findByRole("button", { name: "New group" }));
    expect(await screen.findByRole("heading", { name: "New group" })).toBeVisible();
    await user.type(screen.getByLabelText("Group name"), "Fresh group");
    await user.type(screen.getByLabelText("Description"), "Fresh access");
    await user.click(screen.getByRole("tab", { name: "Members" }));
    await user.click(screen.getByRole("button", { name: "Add UI users" }));
    await user.click(await screen.findByRole("checkbox", { name: "Lab member" }));
    await user.click(screen.getByRole("button", { name: "Next" }));
    await user.click(await screen.findByRole("checkbox", { name: "Member 25" }));
    await user.click(screen.getByRole("button", { name: "Add selected" }));
    expect(screen.getByRole("cell", { name: "Lab member" })).toBeVisible();
    expect(screen.getByRole("cell", { name: "Member 25" })).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(mocks.clientPost).toHaveBeenCalledWith("/organizations/1/groups", {
        name: "Fresh group", description: "Fresh access", user_ids: [7, 124],
      });
    });
    expect(screen.queryByRole("heading", { name: "New group" })).toBeNull();
  });

  it("edits a provider-managed group without sending its membership", async () => {
    const user = userEvent.setup();
    renderGroups();

    await screen.findByText("Protected group");
    await user.click(within(row("Protected group")).getByRole("button", { name: "Edit" }));

    expect(await screen.findByRole("heading", { name: "Edit group" })).toBeVisible();
    expect(screen.getByLabelText("Group name")).toHaveValue("Protected group");
    await user.click(screen.getByRole("tab", { name: "Members" }));
    expect(screen.queryByRole("button", { name: "Add UI users" })).not.toBeInTheDocument();
    expect(screen.getByText("The provider manages membership of this group.")).toBeVisible();

    await user.click(screen.getByRole("tab", { name: "General" }));
    await user.clear(screen.getByLabelText("Group name"));
    await user.type(screen.getByLabelText("Group name"), "Renamed group");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(mocks.clientPut).toHaveBeenCalledWith("/organizations/1/groups/10", {
        name: "Renamed group", description: null,
      });
    });
  });

  it("discards unsaved edits after confirmation", async () => {
    const user = userEvent.setup();
    renderGroups();

    await screen.findByText("Lab group");
    await user.click(within(row("Lab group")).getByRole("button", { name: "Edit" }));
    expect(await screen.findByRole("heading", { name: "Edit group" })).toBeVisible();

    await user.clear(screen.getByLabelText("Group name"));
    await user.type(screen.getByLabelText("Group name"), "Dirty name");
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    const dialog = await screen.findByRole("dialog", { name: "Discard changes?" });
    await user.click(within(dialog).getByRole("button", { name: "Discard changes" }));

    expect(screen.queryByRole("heading", { name: "Edit group" })).toBeNull();
    expect(mocks.clientPut).not.toHaveBeenCalled();
  });

  it("deletes a group after confirmation", async () => {
    const user = userEvent.setup();
    renderGroups();

    await user.click(await screen.findByRole("button", { name: "Delete" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete group" });
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));

    await waitFor(() => {
      expect(mocks.clientDelete).toHaveBeenCalledWith("/organizations/1/groups/9", { data: { confirmed: true } });
    });
  });

  it("opens a linked group’s grants and keeps protected rights read-only", async () => {
    mocks.listOrganizationGroupGrants.mockResolvedValue([providerGrant]);
    renderGroups("/organization/1/groups?group=10&tab=access");

    expect(await screen.findByText("Lab RGW user")).toBeVisible();
    expect(screen.getByText(/The provider manages this workspace grant/)).toBeVisible();
    expect(screen.queryByRole("button", { name: /Edit grant/ })).not.toBeInTheDocument();
    expect(mocks.getDelegatedOrganizationGroup).toHaveBeenCalledWith(1, 10, expect.any(AbortSignal));
    expect(mocks.listOrganizationGroupGrants).toHaveBeenCalledWith(1, 10, expect.any(AbortSignal));
  });

  it("writes a group grant through the same allocated resource endpoint as the resource editor", async () => {
    const organization = mocks.organization!;
    organization.allocations = [{
      id: 8, storage_endpoint_id: 2, storage_endpoint_name: "Ceph", capacity_bytes: "10",
      scope_kind: "zone", scope_key: "z", assigned_bytes: "0", reserved_bytes: "0", available_bytes: "10",
      reconciliation_required: false, resources: [{
        kind: "s3_user", id: 3, name: "Lab RGW user", description: null, email: null,
        rgw_identifier: "lab", rgw_tenant: "", quota_bytes: "0",
      }],
    }];
    renderGroups();
    const user = userEvent.setup();
    await screen.findByText("Lab group");
    await user.click(within(row("Lab group")).getByRole("button", { name: "Edit" }));
    await user.click(screen.getByRole("tab", { name: "Resource access" }));
    await user.click(await screen.findByRole("button", { name: "Add RGW Users" }));
    await user.click(await screen.findByRole("checkbox", { name: "Lab RGW user · Ceph" }));
    await user.click(screen.getByRole("button", { name: "Add selected" }));
    await user.selectOptions(screen.getByRole("combobox", { name: "Manager · Lab RGW user" }), "access");
    await user.click(screen.getByRole("button", { name: "Save grant for Lab RGW user" }));

    await waitFor(() => {
      expect(mocks.clientPut).toHaveBeenCalledWith("/organizations/1/allocations/8/resources/s3_user/3/grants/group/9", {
        manager_access: true, browser_mode: null,
      });
    });
  });
});

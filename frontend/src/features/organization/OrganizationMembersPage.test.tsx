import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import type {
  DelegatedOrganization, OrganizationMember, OrganizationMemberGrant, OrganizationSummary,
} from "../../api/organizations";
import { LanguageProvider } from "../../components/language";
import OrganizationMembersPage from "./OrganizationMembersPage";
import { OrganizationWorkspaceProvider } from "./OrganizationContext";

const mocks = vi.hoisted(() => ({
  organization: null as DelegatedOrganization | null,
  listDelegatedOrganizations: vi.fn(),
  getDelegatedOrganization: vi.fn(),
  listOrganizationMemberGrants: vi.fn(),
  clientPost: vi.fn(),
}));

vi.mock("../../api/organizations", () => ({
  listDelegatedOrganizations: mocks.listDelegatedOrganizations,
  getDelegatedOrganization: mocks.getDelegatedOrganization,
  organizationPath: (id: number) => `/organizations/${id}`,
  listOrganizationMemberGrants: mocks.listOrganizationMemberGrants,
}));

vi.mock("../../api/client", () => ({
  default: { post: mocks.clientPost },
  isApiError: () => false,
}));

vi.mock("../../auth/useRecentWebAuthnStepUp", () => ({
  useRecentWebAuthnStepUp: () => ({
    runWithStepUp: (mutation: () => Promise<unknown>) => mutation(),
    verificationDialog: null,
  }),
}));

const member: OrganizationMember = { id: 7, name: "Lab member", is_active: true, can_disable: true };

const directGrant: OrganizationMemberGrant = {
  resource_kind: "account", resource_id: 3, resource_name: "Lab account",
  manager_role: "account_administrator", manager_access: true, portal_role: null,
  browser_mode: null, provider_managed: false, granted_via: "direct", group_id: null, group_name: null,
};

const inheritedGrant: OrganizationMemberGrant = {
  resource_kind: "s3_user", resource_id: 5, resource_name: "Lab rgw user",
  manager_role: null, manager_access: false, portal_role: "portal_manager",
  browser_mode: "shared_key", provider_managed: true, granted_via: "group",
  group_id: 9, group_name: "Lab group",
};

function summary(id: number, name: string): OrganizationSummary {
  return { id, name, description: null, is_active: true };
}

function renderMembers() {
  return render(
    <LanguageProvider>
      <MemoryRouter initialEntries={["/organization/1/members"]}>
        <Routes>
          <Route path="/organization/:organizationId/members" element={(
            <OrganizationWorkspaceProvider>
              <OrganizationMembersPage />
            </OrganizationWorkspaceProvider>
          )} />
        </Routes>
      </MemoryRouter>
    </LanguageProvider>,
  );
}

async function openDetail() {
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "View" }));
  return user;
}

describe("OrganizationMembersPage", () => {
  beforeEach(() => {
    mocks.organization = {
      ...summary(1, "Research"),
      allocations: [],
      users: [member],
      groups: [],
      can_provision_accounts: true,
      can_provision_s3_users: false,
    };
    mocks.listDelegatedOrganizations.mockImplementation(() => Promise.resolve([summary(1, "Research")]));
    mocks.getDelegatedOrganization.mockImplementation(() => Promise.resolve(mocks.organization!));
    mocks.listOrganizationMemberGrants.mockImplementation(() => Promise.resolve([directGrant, inheritedGrant]));
    mocks.clientPost.mockImplementation(() => Promise.resolve({ data: {} }));
  });

  afterEach(() => {
    window.localStorage.clear();
    vi.clearAllMocks();
  });

  it("lists members with the provider-only creation message", async () => {
    renderMembers();

    expect(await screen.findByText("Lab member · Active")).toBeVisible();
    expect(screen.getByText("The provider creates and re-enables members.")).toBeVisible();
    expect(screen.getByRole("button", { name: "View" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Disable" })).toBeVisible();
  });

  it("shows the empty members state", async () => {
    mocks.organization!.users = [];
    renderMembers();

    expect(await screen.findByText("No members")).toBeVisible();
    expect(screen.getByText("The provider creates and re-enables members.")).toBeVisible();
    expect(screen.queryByRole("button", { name: "View" })).toBeNull();
  });

  it("shows direct and group-inherited grants in the member detail", async () => {
    renderMembers();
    const user = await openDetail();

    expect(await screen.findByRole("heading", { name: "Lab member" })).toBeVisible();
    expect(screen.getByText("Received grants")).toBeVisible();
    expect(await screen.findByText(/Lab account/)).toBeVisible();
    expect(screen.getByText(/Account administrator/)).toBeVisible();
    expect(screen.getByText(/Direct/)).toBeVisible();
    expect(screen.getByText(/Lab rgw user/)).toBeVisible();
    expect(screen.getByText(/RGW user/)).toBeVisible();
    expect(screen.getByText(/Portal manager/)).toBeVisible();
    expect(screen.getByText(/Shared key access/)).toBeVisible();
    expect(screen.getByText(/Via Lab group/)).toBeVisible();
    expect(screen.getByText(/The provider manages this workspace grant\./)).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.getByRole("button", { name: "View" })).toBeVisible();
  });

  it("shows the empty grants state without any received grant", async () => {
    mocks.listOrganizationMemberGrants.mockImplementation(() => Promise.resolve([]));
    renderMembers();
    await openDetail();

    expect(await screen.findByText("No workspace grants")).toBeVisible();
  });

  it("retries a failed grants load", async () => {
    let failGrants = true;
    mocks.listOrganizationMemberGrants.mockImplementation(() => (
      failGrants ? Promise.reject(new Error("offline")) : Promise.resolve([directGrant])
    ));
    renderMembers();
    await openDetail();

    expect(await screen.findByRole("button", { name: "Retry" })).toBeVisible();
    failGrants = false;
    await userEvent.setup().click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText(/Lab account/)).toBeVisible();
  });

  it("disables a member from the confirmation dialog", async () => {
    const user = await userEvent.setup();
    renderMembers();

    await user.click(await screen.findByRole("button", { name: "Disable" }));
    const dialog = await screen.findByRole("dialog", { name: "Disable member" });
    await user.click(within(dialog).getByRole("button", { name: "Disable" }));

    await waitFor(() => {
      expect(mocks.clientPost).toHaveBeenCalledWith("/organizations/1/users/7/disable", { confirmed: true });
    });
  });

  it("disables a member from the detail view", async () => {
    renderMembers();
    const user = await openDetail();

    await user.click(await screen.findByRole("button", { name: "Disable" }));
    const dialog = await screen.findByRole("dialog", { name: "Disable member" });
    await user.click(within(dialog).getByRole("button", { name: "Disable" }));

    await waitFor(() => {
      expect(mocks.clientPost).toHaveBeenCalledWith("/organizations/1/users/7/disable", { confirmed: true });
    });
  });
});
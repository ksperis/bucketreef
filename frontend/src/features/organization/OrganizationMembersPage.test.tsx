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
  cancelStepUp: false,
  stepUpAttempts: 0,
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
    runWithStepUp: (mutation: () => Promise<unknown>) => {
      mocks.stepUpAttempts += 1;
      if (!mocks.cancelStepUp) return mutation();
      return Promise.reject(Object.assign(new Error("Passkey verification cancelled"), {
        name: "RecentWebAuthnVerificationCancelledError",
      }));
    },
    verificationDialog: null,
  }),
  isRecentWebAuthnVerificationCancelled: (error: unknown) =>
    error instanceof Error && error.name === "RecentWebAuthnVerificationCancelledError",
}));

function member(overrides: Partial<OrganizationMember> = {}): OrganizationMember {
  return {
    id: 7, name: "Lab member", email: "lab.member@example.com", full_name: "Lab member", avatar: null,
    is_active: true, can_disable: true, ...overrides,
  };
}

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

/** One inventory row holds the identity, the email and the status. */
function row(name: string): HTMLElement {
  const cell = screen.getByText(name, { exact: true }).closest("tr");
  expect(cell).not.toBeNull();
  return cell!;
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
      users: [member()],
      groups: [],
      can_provision_accounts: true,
      can_provision_s3_users: false,
    };
    mocks.listDelegatedOrganizations.mockImplementation(() => Promise.resolve([summary(1, "Research")]));
    mocks.getDelegatedOrganization.mockImplementation(() => Promise.resolve(mocks.organization!));
    mocks.listOrganizationMemberGrants.mockImplementation(() => Promise.resolve([directGrant, inheritedGrant]));
    mocks.clientPost.mockImplementation(() => Promise.resolve({ data: member({ id: 8 }) }));
  });

  afterEach(() => {
    window.localStorage.clear();
    mocks.cancelStepUp = false;
    mocks.stepUpAttempts = 0;
    vi.clearAllMocks();
  });

  it("lists members with the identity, the email and the status", async () => {
    renderMembers();

    expect(await screen.findByText("Lab member")).toBeVisible();
    expect(row("Lab member").textContent).toContain("lab.member@example.com");
    expect(row("Lab member").textContent).toContain("Active");
    expect(screen.getByRole("button", { name: "View" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Disable" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Create member" })).toBeVisible();
  });

  it("shows the inactive status without a disable action", async () => {
    mocks.organization!.users = [member({ is_active: false, can_disable: false })];
    renderMembers();

    expect(await screen.findByText("Inactive")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Disable" })).toBeNull();
  });

  it("narrows the list with the search box", async () => {
    mocks.organization!.users = [
      member(),
      member({ id: 8, name: "Other member", email: "other@example.com", full_name: "Other member" }),
    ];
    const user = userEvent.setup();
    renderMembers();

    await screen.findByText("Lab member");
    await user.type(screen.getByPlaceholderText("Search by name or email"), "other");
    expect(screen.getByText("Other member")).toBeVisible();
    expect(screen.queryByText("Lab member")).toBeNull();
    expect(screen.getByText("1 entry")).toBeVisible();
  });

  it("shows the empty members state with the creation action", async () => {
    mocks.organization!.users = [];
    renderMembers();

    expect(await screen.findByText("No members")).toBeVisible();
    expect(screen.getByRole("button", { name: "Create member" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "View" })).toBeNull();
  });

  it("creates a local member with the delegate-chosen password", async () => {
    const user = userEvent.setup();
    renderMembers();

    await user.click(await screen.findByRole("button", { name: "Create member" }));
    const dialog = await screen.findByRole("dialog", { name: "Create member" });
    expect(within(dialog).getByText("Create the UI user with a BucketReef password.")).toBeVisible();
    expect(within(dialog).getByText("At least 12 characters.")).toBeVisible();
    await user.type(within(dialog).getByLabelText("Email"), "new.member@example.com");
    await user.type(within(dialog).getByLabelText("Full name"), "New member");
    await user.type(within(dialog).getByLabelText("Password"), "a-long-initial-password");
    await user.click(within(dialog).getByRole("button", { name: "Create member" }));

    await waitFor(() => {
      expect(mocks.clientPost).toHaveBeenCalledWith("/organizations/1/users", {
        email: "new.member@example.com", full_name: "New member", password: "a-long-initial-password",
      });
    });
    await waitFor(() => {
      expect(screen.queryByRole("dialog", { name: "Create member" })).toBeNull();
    });
  });

  it("blocks the creation submit until the email and the password are filled", async () => {
    const user = userEvent.setup();
    renderMembers();

    await user.click(await screen.findByRole("button", { name: "Create member" }));
    const dialog = await screen.findByRole("dialog", { name: "Create member" });
    const submit = () => within(dialog).getByRole("button", { name: "Create member" });
    expect(submit()).toBeDisabled();

    await user.type(within(dialog).getByLabelText("Email"), "new.member@example.com");
    expect(submit()).toBeDisabled();

    await user.type(within(dialog).getByLabelText("Password"), "a-long-initial-password");
    expect(submit()).toBeEnabled();
  });

  it("surfaces a refused creation through the dialog error and keeps the dialog open", async () => {
    mocks.clientPost.mockRejectedValue(new Error("User already exists"));
    const user = userEvent.setup();
    renderMembers();

    await user.click(await screen.findByRole("button", { name: "Create member" }));
    const dialog = await screen.findByRole("dialog", { name: "Create member" });
    await user.type(within(dialog).getByLabelText("Email"), "taken@example.com");
    await user.type(within(dialog).getByLabelText("Password"), "a-long-initial-password");
    await user.click(within(dialog).getByRole("button", { name: "Create member" }));

    expect(await within(dialog).findByText("User already exists")).toBeVisible();
    expect(mocks.clientPost).toHaveBeenCalledTimes(1);
  });

  it("stays silent when the passkey step-up is cancelled", async () => {
    mocks.cancelStepUp = true;
    const user = userEvent.setup();
    renderMembers();

    await user.click(await screen.findByRole("button", { name: "Create member" }));
    const dialog = await screen.findByRole("dialog", { name: "Create member" });
    await user.type(within(dialog).getByLabelText("Email"), "new.member@example.com");
    await user.type(within(dialog).getByLabelText("Password"), "a-long-initial-password");
    await user.click(within(dialog).getByRole("button", { name: "Create member" }));

    await waitFor(() => {
      expect(mocks.stepUpAttempts).toBe(1);
    });
    expect(mocks.clientPost).not.toHaveBeenCalled();
    expect(within(dialog).queryByText("Passkey verification cancelled")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows direct and group-inherited grants in the member detail", async () => {
    renderMembers();
    const user = await openDetail();

    expect(await screen.findByRole("heading", { name: "Lab member" })).toBeVisible();
    expect(screen.getByText("lab.member@example.com")).toBeVisible();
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

  it("explains the provider-only reactivation for an inactive member", async () => {
    mocks.organization!.users = [member({ is_active: false, can_disable: false })];
    renderMembers();
    const user = await openDetail();

    expect(await screen.findByText("The provider re-enables inactive members.")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Disable" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Back" }));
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
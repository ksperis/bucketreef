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
  listDelegatedOrganizationMembers: vi.fn(),
  getDelegatedOrganizationMember: vi.fn(),
  listDelegatedOrganizationGroups: vi.fn(),
  listOrganizationMemberGroups: vi.fn(),
  listOrganizationMemberGrants: vi.fn(),
  clientPost: vi.fn(),
  clientPut: vi.fn(),
  clientPatch: vi.fn(),
  cancelStepUp: false,
  stepUpAttempts: 0,
}));

vi.mock("../../api/organizations", async (importOriginal) => ({
  ...await importOriginal<typeof import("../../api/organizations")>(),
  listDelegatedOrganizations: mocks.listDelegatedOrganizations,
  getDelegatedOrganization: mocks.getDelegatedOrganization,
  organizationPath: (id: number) => `/organizations/${id}`,
  listDelegatedOrganizationMembers: mocks.listDelegatedOrganizationMembers,
  getDelegatedOrganizationMember: mocks.getDelegatedOrganizationMember,
  listDelegatedOrganizationGroups: mocks.listDelegatedOrganizationGroups,
  listOrganizationMemberGroups: mocks.listOrganizationMemberGroups,
  listOrganizationMemberGrants: mocks.listOrganizationMemberGrants,
}));

vi.mock("../../api/client", () => ({
  default: { post: mocks.clientPost, put: mocks.clientPut, patch: mocks.clientPatch },
  isApiError: (error: unknown) => Boolean((error as { response?: { status?: number } })?.response),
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
    is_active: true, has_local_password: true, can_disable: true, can_update: true, can_enable: false, can_receive_grants: true, ...overrides,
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

const pendingInvitation: NonNullable<OrganizationMember["invitation"]> = {
  identity_source: "local",
  state: "pending", delivery: "sent", issued_at: "2026-01-01T10:00:00Z", expires_at: "2026-01-03T10:00:00Z",
  accepted_at: null, revoked_at: null, can_resend: true, can_revoke: true,
};

function summary(id: number, name: string): OrganizationSummary {
  return { id, name, description: null, is_active: true };
}

/** The members inventory lives server side; the test stands in for the route. */
let inventoryMembers: OrganizationMember[] = [];
let singleMember: OrganizationMember | null = null;

function membersResponse(params?: Record<string, unknown>) {
  const page = Number(params?.page ?? 1);
  const pageSize = Number(params?.page_size ?? 25);
  const search = String(params?.search ?? "").trim().toLowerCase();
  const descending = params?.sort_dir === "desc";
  const rows = search
    ? inventoryMembers.filter((row) =>
        [row.name, row.full_name ?? "", row.email].some((value) => value.toLowerCase().includes(search)))
    : [...inventoryMembers];
  rows.sort((left, right) => {
    const compare = params?.sort_by === "name"
      ? left.name.localeCompare(right.name)
      : left.email.localeCompare(right.email);
    return (descending ? -compare : compare) || left.id - right.id;
  });
  const start = (page - 1) * pageSize;
  const items = rows.slice(start, start + pageSize);
  return {
    items, total: rows.length, page, page_size: pageSize,
    has_next: start + items.length < rows.length,
  };
}

function memberResponse(userId: number) {
  if (singleMember && singleMember.id === userId) return Promise.resolve(singleMember);
  const found = inventoryMembers.find((row) => row.id === userId);
  return found
    ? Promise.resolve(found)
    : Promise.reject(Object.assign(new Error("UI principal not found."), { response: { status: 404 } }));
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
    inventoryMembers = [member()];
    singleMember = null;
    mocks.organization = {
      ...summary(1, "Research"),
      allocations: [],
      user_count: 1, active_user_count: 1, group_count: 0, membership_count: 0,
      can_provision_accounts: true,
      can_provision_s3_users: false,
    };
    mocks.listDelegatedOrganizations.mockImplementation(() => Promise.resolve([summary(1, "Research")]));
    mocks.getDelegatedOrganization.mockImplementation(() => Promise.resolve(mocks.organization!));
    mocks.listDelegatedOrganizationMembers.mockImplementation((_id: number, params?: Record<string, unknown>) =>
      Promise.resolve(membersResponse(params)));
    mocks.getDelegatedOrganizationMember.mockImplementation((_id: number, userId: number) => memberResponse(userId));
    mocks.listOrganizationMemberGroups.mockImplementation(() => Promise.resolve([
      { id: 9, name: "Lab group", membership_editable: true },
    ]));
    mocks.listDelegatedOrganizationGroups.mockImplementation(() => Promise.resolve({
      items: [{ id: 9, name: "Lab group" }, { id: 11, name: "Lab analysts" }],
      total: 2, page: 1, page_size: 25, has_next: false,
    }));
    mocks.listOrganizationMemberGrants.mockImplementation(() => Promise.resolve([directGrant, inheritedGrant]));
    mocks.clientPost.mockImplementation(() => Promise.resolve({ data: member({ id: 8 }) }));
    mocks.clientPatch.mockImplementation(() => Promise.resolve({ data: [] }));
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

  it("requests the inventory page from the server", async () => {
    renderMembers();

    expect(await screen.findByText("Lab member")).toBeVisible();
    expect(mocks.listDelegatedOrganizationMembers).toHaveBeenCalledWith(1, { page: 1, page_size: 25 });
  });

  it("pages the inventory through the server window", async () => {
    // Emails stay zero padded so the server-side email ordering is numeric.
    inventoryMembers = Array.from({ length: 30 }, (_, index) => member({
      id: index + 1, name: `Member ${index + 1}`,
      email: `member-${String(index + 1).padStart(2, "0")}@example.com`,
      full_name: `Member ${index + 1}`,
    }));
    const user = userEvent.setup();
    renderMembers();

    expect(await screen.findByText("Member 1")).toBeVisible();
    expect(screen.getByText("Page 1 of 2 · 30 results")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Next" }));

    expect(await screen.findByText("Member 26")).toBeVisible();
    expect(screen.queryByText("Member 1", { exact: true })).toBeNull();
    await waitFor(() => {
      expect(mocks.listDelegatedOrganizationMembers).toHaveBeenLastCalledWith(1, { page: 2, page_size: 25 });
    });
  });

  it("shows the inactive status without a disable action", async () => {
    inventoryMembers = [member({ is_active: false, can_disable: false })];
    renderMembers();

    expect(await screen.findByText("Inactive")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Disable" })).toBeNull();
  });

  it("narrows the list with the server-side search box", async () => {
    inventoryMembers = [
      member(),
      member({ id: 8, name: "Other member", email: "other@example.com", full_name: "Other member" }),
    ];
    const user = userEvent.setup();
    renderMembers();

    await screen.findByText("Lab member");
    await user.type(screen.getByPlaceholderText("Search by name or email"), "other");
    // The unfiltered first page already lists both members; only the filtered
    // server response shrinks the inventory to the single match.
    expect(await screen.findByText("1 entry")).toBeVisible();
    expect(screen.getByText("Other member")).toBeVisible();
    expect(screen.queryByText("Lab member")).toBeNull();
  });

  it("shows the empty members state with the creation action", async () => {
    inventoryMembers = [];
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
    expect(screen.getByLabelText("Email")).toHaveValue("lab.member@example.com");
    expect(screen.getByLabelText("Email")).toHaveAttribute("readonly");
    await user.click(screen.getByRole("tab", { name: "Resource access" }));
    expect(screen.getByRole("region", { name: "Received grants" })).toBeVisible();
    expect(await screen.findByText(/Lab account/)).toBeVisible();
    expect(screen.getByText(/Account administrator/)).toBeVisible();
    expect(screen.getByText(/Direct/)).toBeVisible();
    expect(screen.getByText(/Lab rgw user/)).toBeVisible();
    expect(screen.getByText("RGW user")).toBeVisible();
    expect(screen.getByText(/Portal manager/)).toBeVisible();
    expect(screen.getByText(/Shared key access/)).toBeVisible();
    expect(screen.getByRole("link", { name: "Via Lab group" })).toHaveAttribute(
      "href", "/organization/1/groups?group=9&tab=access",
    );
    expect(screen.getByText(/The provider manages this workspace grant\./)).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.getByRole("button", { name: "View" })).toBeVisible();
  });

  it("keeps the detail view through the single-member route when the row leaves the page", async () => {
    inventoryMembers = [member()];
    const user = userEvent.setup();
    renderMembers();
    await openDetail();

    expect(await screen.findByRole("heading", { name: "Lab member" })).toBeVisible();
    // The inventory page holds the row, so the single route is not needed yet.
    expect(mocks.getDelegatedOrganizationMember).not.toHaveBeenCalled();

    // A mutation refetches the inventory; the row is no longer in the window.
    inventoryMembers = [];
    singleMember = member();
    await user.click(screen.getByRole("tab", { name: "Security" }));
    await user.click(screen.getByRole("button", { name: "Disable" }));
    const dialog = await screen.findByRole("dialog", { name: "Disable member" });
    await user.click(within(dialog).getByRole("button", { name: "Disable" }));

    expect(await screen.findByRole("heading", { name: "Lab member" })).toBeVisible();
    await waitFor(() => {
      expect(mocks.getDelegatedOrganizationMember).toHaveBeenCalledWith(1, 7, expect.anything());
    });
  });

  it("returns to the listing when the selected member disappears server side", async () => {
    const user = userEvent.setup();
    renderMembers();
    await openDetail();

    expect(await screen.findByRole("heading", { name: "Lab member" })).toBeVisible();
    inventoryMembers = [];
    await user.click(screen.getByRole("tab", { name: "Security" }));
    await user.click(screen.getByRole("button", { name: "Disable" }));
    const dialog = await screen.findByRole("dialog", { name: "Disable member" });
    await user.click(within(dialog).getByRole("button", { name: "Disable" }));

    await waitFor(() => {
      expect(mocks.getDelegatedOrganizationMember).toHaveBeenCalledWith(1, 7, expect.anything());
    });
    await waitFor(() => {
      expect(screen.queryByRole("heading", { name: "Lab member" })).toBeNull();
    });
    expect(screen.getByRole("button", { name: "Create member" })).toBeVisible();
  });

  it("explains the provider-only reactivation for an inactive member", async () => {
    inventoryMembers = [member({ is_active: false, can_disable: false })];
    renderMembers();
    const user = await openDetail();

    await user.click(screen.getByRole("tab", { name: "Security" }));
    expect(await screen.findByText("Only the provider can re-enable this member.")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Disable" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Back" }));
  });

  it("shows the empty grants state without any received grant", async () => {
    mocks.listOrganizationMemberGrants.mockImplementation(() => Promise.resolve([]));
    renderMembers();
    const user = await openDetail();
    await user.click(screen.getByRole("tab", { name: "Resource access" }));

    expect(await screen.findByText("No workspace grants")).toBeVisible();
  });

  it("retries a failed grants load", async () => {
    let failGrants = true;
    mocks.listOrganizationMemberGrants.mockImplementation(() => (
      failGrants ? Promise.reject(new Error("offline")) : Promise.resolve([directGrant])
    ));
    renderMembers();
    const user = await openDetail();
    await user.click(screen.getByRole("tab", { name: "Resource access" }));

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

    await user.click(screen.getByRole("tab", { name: "Security" }));
    const invitation = within(screen.getByRole("tabpanel", { name: "Security" }))
      .getByRole("region", { name: "Email invitation" });
    expect(invitation).toHaveTextContent("No email invitation for this account.");
    expect(within(invitation).queryByRole("button", { name: "Resend invitation" })).not.toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: "Disable" }));
    const dialog = await screen.findByRole("dialog", { name: "Disable member" });
    await user.click(within(dialog).getByRole("button", { name: "Disable" }));

    await waitFor(() => {
      expect(mocks.clientPost).toHaveBeenCalledWith("/organizations/1/users/7/disable", { confirmed: true });
    });
  });

  it("corrects an invited email and shows the delivery result under Security", async () => {
    inventoryMembers = [member({
      is_active: false, can_disable: false, can_receive_grants: false, invitation: pendingInvitation,
    })];
    mocks.clientPut.mockImplementationOnce(async () => {
      inventoryMembers = [{ ...inventoryMembers[0], email: "fixed@example.com",
        invitation: { ...pendingInvitation, delivery: "failed" } }];
      return { data: inventoryMembers[0] };
    });
    renderMembers();
    const user = await openDetail();
    expect(screen.queryByRole("region", { name: "Email invitation" })).not.toBeInTheDocument();
    const email = screen.getByLabelText("Email");
    await user.clear(email);
    await user.type(email, "fixed@example.com");
    await user.click(screen.getByRole("button", { name: "Save and resend invitation" }));

    const security = await screen.findByRole("tabpanel", { name: "Security" });
    const invitation = within(security).getByRole("region", { name: "Email invitation" });
    expect(await within(invitation).findByText(/invitation email could not be sent/)).toBeVisible();
    expect(within(invitation).getByRole("button", { name: "Resend invitation" })).toBeEnabled();
    expect(mocks.clientPut).toHaveBeenCalledWith("/organizations/1/users/7", { email: "fixed@example.com" });
  });

  it("confirms reactivation only when the server reports eligibility", async () => {
    inventoryMembers = [member({ is_active: false, can_disable: false, can_enable: true, can_receive_grants: false })];
    mocks.clientPost.mockImplementationOnce(async () => {
      inventoryMembers = [member()];
      return { data: inventoryMembers[0] };
    });
    renderMembers();
    const user = await openDetail();
    await user.click(screen.getByRole("tab", { name: "Security" }));
    await user.click(screen.getByRole("button", { name: "Re-enable" }));
    const dialog = screen.getByRole("dialog", { name: "Re-enable member" });
    await user.click(within(dialog).getByRole("button", { name: "Re-enable" }));
    expect(mocks.clientPost).toHaveBeenCalledWith("/organizations/1/users/7/enable", { confirmed: true });
    expect(await screen.findByText("Active")).toBeVisible();
  });

  it("links member group memberships to their editor", async () => {
    renderMembers();
    const user = await openDetail();
    await user.click(screen.getByRole("tab", { name: "Groups" }));
    expect(await screen.findByRole("link", { name: "Lab group" })).toHaveAttribute("href", "/organization/1/groups?group=9");
  });

  it("saves member group membership deltas through the delegated endpoint", async () => {
    renderMembers();
    const user = await openDetail();
    await user.click(screen.getByRole("tab", { name: "Groups" }));
    await user.click(await screen.findByRole("button", { name: "Add UI groups" }));
    // Already-linked groups stay out of the picker; only the fresh one is offered.
    expect(screen.getByRole("checkbox", { name: "Lab analysts" })).toBeVisible();
    expect(screen.queryByRole("checkbox", { name: "Lab group" })).toBeNull();
    await user.click(screen.getByRole("checkbox", { name: "Lab analysts" }));
    await user.click(screen.getByRole("button", { name: "Add selected" }));
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(mocks.clientPatch).toHaveBeenCalledWith("/organizations/1/users/7/groups", {
        add_group_ids: [11], remove_group_ids: [],
      });
    });
  });
});

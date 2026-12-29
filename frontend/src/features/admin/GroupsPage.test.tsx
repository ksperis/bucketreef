import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import GroupsPage from "./GroupsPage";
import { DEFAULT_MANAGER_FEATURE_POLICIES, type ManagerFeaturePolicies } from "../../api/featurePolicies";
import type { UiGroup } from "../../api/groups";
import type { S3UserSummary } from "../../api/s3Users";
import type { S3ConnectionSummary } from "../../api/s3ConnectionsAdmin";
import { LanguageProvider } from "../../components/language";
import { CLIENT_STORAGE_KEYS } from "../../utils/clientStorage";

const listGroupsMock = vi.fn();
const createGroupMock = vi.fn();
const updateGroupMock = vi.fn();
const deleteGroupMock = vi.fn();
const uploadGroupAvatarMock = vi.fn();
const deleteGroupAvatarMock = vi.fn();
const listUserOptionsMock = vi.fn();
const listS3AccountsMock = vi.fn();
const listS3UsersMock = vi.fn();
const listS3ConnectionsMock = vi.fn();
const listAdminOpenStackCloudsMock = vi.fn();
const listOrganizationOptionsMock = vi.fn();

function canonicalS3UserSummary(id: number, name: string): S3UserSummary {
  return {
    id,
    name,
    rgw_user_uid: name,
    rgw_tenant: "",
    tags: [],
    storage_endpoint_id: 1,
    storage_endpoint_name: "default",
    storage_endpoint_url: "https://s3.example.test",
    allow_bucket_quota_management: null,
    allow_access_key_management: null,
    allow_access_key_metadata: null,
    allow_access_key_expiration: null,
    allow_activity_history: null,
    allow_rgw_usage_metrics: null,
    allow_cost_estimation: null,
    allow_bucket_usage_stats: null,
    allow_bucket_usage_stats_collection: null,
    allow_multisite_endpoint_switching: null,
    allow_manager_browser_data_access_for_all_admins: null,
  };
}

function canonicalS3ConnectionSummary(id: number, name: string): S3ConnectionSummary {
  return {
    id,
    name,
    created_by_user_id: 1,
    is_active: true,
    execution_status: "ready",
  };
}

function canonicalGroup(input: Pick<UiGroup, "id" | "name"> & Partial<UiGroup>): UiGroup {
  const initials = input.name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase() ?? "")
    .join("");
  return {
    id: input.id,
    name: input.name,
    system_key: input.system_key ?? null,
    description: input.description ?? null,
    organization_id: input.organization_id ?? null,
    organization_name: input.organization_name ?? null,
    avatar: {
      source: input.avatar?.source ?? "initials",
      initials: input.avatar?.initials ?? initials,
      icon: input.avatar?.icon ?? null,
      url: input.avatar?.url ?? null,
      updated_at: input.avatar?.updated_at ?? null,
    },
    can_access_ceph_admin: input.can_access_ceph_admin ?? false,
    can_access_storage_ops: input.can_access_storage_ops ?? false,
    can_create_manual_private_connections: input.can_create_manual_private_connections ?? false,
    allow_multisite_endpoint_switching: input.allow_multisite_endpoint_switching ?? false,
    manager_tool_access: {
      bucket_compare: input.manager_tool_access?.bucket_compare ?? false,
      bucket_integrity_check: input.manager_tool_access?.bucket_integrity_check ?? false,
      bucket_migration: input.manager_tool_access?.bucket_migration ?? false,
      bucket_purge: input.manager_tool_access?.bucket_purge ?? false,
      feature_rules: input.manager_tool_access?.feature_rules ?? false,
    },
    browser_advanced_features_enabled: input.browser_advanced_features_enabled ?? false,
    user_details: (input.user_details ?? []).map((user) => ({
      id: user.id,
      email: user.email,
      role: user.role ?? "ui_user",
      full_name: user.full_name ?? null,
      avatar: user.avatar
        ? {
            ...user.avatar,
            url: user.avatar.url ?? null,
            updated_at: user.avatar.updated_at ?? null,
          }
        : null,
    })),
    account_links: (input.account_links ?? []).map((link) => ({
      ...link,
      allow_manager_browser_data_access: link.allow_manager_browser_data_access ?? false,
    })),
    s3_user_links: input.s3_user_links ?? [],
    s3_connection_details: input.s3_connection_details ?? [],
    openstack_cloud_details: input.openstack_cloud_details ?? [],
    created_at: input.created_at ?? null,
    updated_at: input.updated_at ?? null,
  };
}

const managerFeaturePolicies: ManagerFeaturePolicies = {
    ...DEFAULT_MANAGER_FEATURE_POLICIES,
};

const generalSettingsState = {
  manager_feature_policies: managerFeaturePolicies,
  manager_enabled: true,
  managed_rgw_accounts_enabled: true,
  managed_rgw_users_enabled: true,
  shared_s3_connections_enabled: true,
  private_s3_connections_enabled: true,
  openstack_enabled: true,
  ceph_admin_enabled: true,
  storage_ops_enabled: true,
  browser_enabled: true,
  browser_root_enabled: true,
  browser_manager_enabled: false,
  browser_portal_enabled: true,
  browser_ceph_admin_enabled: true,
  portal_enabled: false,
  cost_enabled: false,
  endpoint_status_enabled: false,
  quota_alerts_enabled: false,
  usage_history_enabled: false,
  allow_login_access_keys: false,
  allow_login_endpoint_list: false,
  allow_login_custom_endpoint: false,
  organizations_enabled: false,
};

vi.mock("../../components/GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({
    generalSettings: generalSettingsState,
    loading: false,
    refresh: async () => {},
    setGeneralSettings: () => {},
  }),
}));

vi.mock("../../api/groups", () => ({
  listGroups: async (params?: unknown) => {
    const result = await listGroupsMock(params);
    return { ...result, items: result.items.map(canonicalGroup) };
  },
  createGroup: async (payload: unknown) => canonicalGroup(await createGroupMock(payload)),
  updateGroup: async (groupId: number, payload: unknown) =>
    canonicalGroup(await updateGroupMock(groupId, payload)),
  deleteGroup: (groupId: number) => deleteGroupMock(groupId),
  uploadGroupAvatar: async (groupId: number, file: File) =>
    canonicalGroup(await uploadGroupAvatarMock(groupId, file)),
  deleteGroupAvatar: async (groupId: number) =>
    canonicalGroup(await deleteGroupAvatarMock(groupId)),
}));

vi.mock("../../api/users", () => ({
  listUserOptions: (params?: unknown) => listUserOptionsMock(params),
}));

vi.mock("../../api/accounts", () => ({
  listS3Accounts: (params?: unknown) => listS3AccountsMock(params),
}));

vi.mock("../../api/s3Users", () => ({
  listS3Users: (params?: unknown) => listS3UsersMock(params),
}));

vi.mock("../../api/s3ConnectionsAdmin", () => ({
  listAdminS3Connections: (params?: unknown) => listS3ConnectionsMock(params),
}));

vi.mock("../../api/openstack", () => ({
  listAdminOpenStackCloudOptions: (params?: unknown) => listAdminOpenStackCloudsMock(params),
}));

vi.mock("../../api/organizations", () => ({
  listOrganizationOptions: (...args: unknown[]) => listOrganizationOptionsMock(...args),
}));

function renderPage(initialEntries?: string[]) {
  return render(
    <LanguageProvider>
      <MemoryRouter initialEntries={initialEntries}>
        <GroupsPage />
      </MemoryRouter>
    </LanguageProvider>,
  );
}

describe("GroupsPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.removeItem(CLIENT_STORAGE_KEYS.languagePreference);
    window.history.replaceState({}, "", "/admin/groups");
    generalSettingsState.portal_enabled = false;
    generalSettingsState.organizations_enabled = false;
    generalSettingsState.managed_rgw_accounts_enabled = true;
    generalSettingsState.managed_rgw_users_enabled = true;
    generalSettingsState.shared_s3_connections_enabled = true;
    generalSettingsState.private_s3_connections_enabled = true;

    listGroupsMock.mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 25,
      has_next: false,
    });
    listUserOptionsMock.mockResolvedValue({
      items: [
        { id: 2, email: "alice@example.com" },
        { id: 3, email: "bob@example.com" },
      ],
      total: 2,
      page: 1,
      page_size: 10,
      has_next: false,
    });
    listS3AccountsMock.mockResolvedValue({
      items: [{ id: 1, name: "acc-1", rgw_account_id: "RGW-ACC-1", user_links: [], group_links: [] }],
      total: 1,
      page: 1,
      page_size: 10,
      has_next: false,
    });
    listS3UsersMock.mockResolvedValue({
      items: [canonicalS3UserSummary(11, "s3-user-1")],
      total: 1,
      page: 1,
      page_size: 10,
      has_next: false,
    });
    listS3ConnectionsMock.mockResolvedValue({
      items: [canonicalS3ConnectionSummary(21, "shared-conn")],
      total: 1,
      page: 1,
      page_size: 10,
      has_next: false,
    });
    listAdminOpenStackCloudsMock.mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 10,
      has_next: false,
    });
    listOrganizationOptionsMock.mockResolvedValue({
      items: [{ id: 7, name: "Acme" }],
      total: 1,
      page: 1,
      page_size: 100,
      has_next: false,
    });
    createGroupMock.mockResolvedValue({ id: 50, name: "ops-group" });
    updateGroupMock.mockResolvedValue({ id: 50, name: "ops-group-updated" });
    deleteGroupMock.mockResolvedValue(undefined);
    uploadGroupAvatarMock.mockResolvedValue({ id: 50, name: "ops-group", avatar: { source: "uploaded", initials: "OG" } });
    deleteGroupAvatarMock.mockResolvedValue({ id: 50, name: "ops-group", avatar: { source: "initials", initials: "OG" } });
  });

  it("opens the requested UI group directly in the edit page", async () => {
    window.history.replaceState({}, "", "/admin/groups?edit=50&search=ops-group");
    listGroupsMock.mockResolvedValue({
      items: [
        {
          id: 50,
          name: "ops-group",
          description: null,
          account_links: [],
        },
      ],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();

    expect(await screen.findByRole("heading", { name: "Edit UI group" })).toBeInTheDocument();
    expect(
      screen.getByText(
        "Manage members, storage associations, and inherited workspace permissions for this UI group."
      )
    ).toBeInTheDocument();
    expect(listGroupsMock).toHaveBeenCalledWith(expect.objectContaining({ search: "ops-group" }));

    fireEvent.click(screen.getByRole("button", { name: "Back to groups" }));
    expect(window.location.search).toBe("?search=ops-group");
  });

  it("opens the group editor when a neutral row cell is clicked", async () => {
    listGroupsMock.mockResolvedValue({
      items: [
        {
          id: 50,
          name: "ops-group",
          description: null,
          account_links: [],
        },
      ],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();

    const groupRow = (await screen.findByText("ops-group")).closest("tr");
    expect(groupRow).not.toBeNull();

    await act(async () => {
      fireEvent.click(within(groupRow!).getByText("No workspace/tool rights"));
    });

    expect(screen.getByRole("heading", { name: "Edit UI group" })).toBeInTheDocument();
  });

  it("links the UI group listing to access contributed by that group", async () => {
    listGroupsMock.mockResolvedValue({
      items: [{ id: 50, name: "ops-group", description: null, account_links: [] }],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();

    expect(await screen.findByRole("link", { name: "Review access" })).toHaveAttribute(
      "href",
      "/admin/access-audit?group_id=50",
    );
  });

  it("renders association names from group details without waiting for modal resources", async () => {
    generalSettingsState.portal_enabled = true;
    listGroupsMock.mockResolvedValue({
      items: [
        {
          id: 50,
          name: "ops-group",
          description: null,
          can_access_ceph_admin: false,
          can_access_storage_ops: false,
          manager_tool_access: {
            bucket_compare: false,
            bucket_integrity_check: false,
            bucket_migration: false,
            feature_rules: false,
          },
          user_details: [{ id: 2, email: "alice@example.com" }],
          account_links: [{
            account_id: 99,
            name: "production-account",
            rgw_account_id: "RGW-PROD",
            manager_role: "account_administrator",
            portal_role: null,
          }],
          s3_user_links: [{ s3_user_id: 88, name: "archive-rgw-user", manager_access: true, allow_manager_browser_data_access: false }],
          s3_connection_details: [{ id: 77, name: "archive-shared-connection", manager_access: true, browser_access: false }],
        },
      ],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();

    const associations = await screen.findByLabelText("3 linked associations");
    expect(associations).toHaveAccessibleDescription(
      "Linked associations (3)\nRGW account: production-account — Roles: Account administrator\nRGW user: archive-rgw-user\nS3 connection: archive-shared-connection",
    );
    expect(screen.getByLabelText("Search")).toHaveAttribute("type", "search");
    expect(screen.getByLabelText("Search")).toHaveAttribute(
      "placeholder",
      "Search by group, member, account, user, or connection"
    );
    fireEvent.change(screen.getByLabelText("Search"), { target: { value: "ops" } });
    await waitFor(() => {
      expect(listGroupsMock).toHaveBeenLastCalledWith(
        expect.objectContaining({
          page: 1,
          search: "ops",
        })
      );
    });
    const table = screen.getByRole("table");
    expect(table).toHaveClass("responsive-data-table");
    expect(within(table).getByText("ops-group").closest("td")).toHaveAttribute("data-mobile-primary", "true");
    expect(within(table).queryByRole("button", { name: "ops-group" })).not.toBeInTheDocument();
    expect(within(table).getByText("No workspace/tool rights").closest("td")).toHaveAttribute("data-label", "Rights");
    expect(associations.closest("td")).toHaveAttribute("data-label", "Storage associations");
    const members = screen.getByLabelText("1 linked principal");
    expect(members).toHaveAccessibleDescription(
      "Linked principals (1)\nUI user: alice@example.com — Roles: User",
    );
    expect(members.closest("td")).toHaveAttribute("data-label", "Members");
    expect(screen.getByRole("link", { name: "Edit UI user alice@example.com" })).toHaveAttribute(
      "href",
      "/admin/users?edit=2&search=alice%40example.com",
    );
    expect(within(table).getByRole("button", { name: "Edit" }).closest("td")).toHaveAttribute("data-mobile-actions", "true");
    expect(screen.getByLabelText("1 accounts")).toBeInTheDocument();
    expect(screen.getByLabelText("1 rgw users")).toBeInTheDocument();
    expect(screen.getByLabelText("1 s3 connections")).toBeInTheDocument();
    expect(screen.queryByText("Account #99")).not.toBeInTheDocument();
    expect(screen.queryByText("S3 User #88")).not.toBeInTheDocument();
    expect(screen.queryByText("Connection #77")).not.toBeInTheDocument();
    expect(listS3AccountsMock).not.toHaveBeenCalled();
    expect(listS3UsersMock).not.toHaveBeenCalled();
    expect(listS3ConnectionsMock).not.toHaveBeenCalled();
  });

  it("labels browser-only group associations without manager roles", async () => {
    generalSettingsState.portal_enabled = true;
    listGroupsMock.mockResolvedValue({
      items: [
        {
          id: 51,
          name: "browser-group",
          description: null,
          can_access_ceph_admin: false,
          can_access_storage_ops: false,
          manager_tool_access: {
            bucket_compare: false,
            bucket_integrity_check: false,
            bucket_migration: false,
            feature_rules: false,
          },
          user_details: [],
          account_links: [{
            account_id: 98,
            name: "browser-account",
            rgw_account_id: "RGW-BROWSER",
            manager_role: null,
            portal_role: null,
            browser_mode: "personal_iam",
          }],
          s3_user_links: [{ s3_user_id: 87, name: "browser-rgw-user", manager_access: false, allow_manager_browser_data_access: false, browser_mode: "shared_key" }],
          s3_connection_details: [{ id: 76, name: "browser-connection", manager_access: false, browser_access: true }],
        },
      ],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();

    const associations = await screen.findByLabelText("3 linked associations");
    expect(associations).toHaveAccessibleDescription(
      "Linked associations (3)\nRGW account: browser-account — Roles: Browser · Personal IAM access\nRGW user: browser-rgw-user — Roles: Browser · Shared key access\nS3 connection: browser-connection — Roles: Browser access",
    );
    expect(screen.getByLabelText("1 accounts")).toBeInTheDocument();
    expect(screen.getByLabelText("1 rgw users")).toBeInTheDocument();
    expect(screen.getByLabelText("1 s3 connections")).toBeInTheDocument();
  });

  it("limits visible member avatars and reports hidden members", async () => {
    const members = Array.from({ length: 7 }, (_, index) => ({
      id: index + 1,
      email: `member-${index + 1}@example.com`,
      role: index === 0 ? "ui_admin" : "ui_user",
      avatar: { preference: "initials" as const, source: "initials" as const, initials: `M${index + 1}` },
    }));
    listGroupsMock.mockResolvedValue({
      items: [
        {
          id: 50,
          name: "large-group",
          user_details: members,
          account_links: [],
        },
      ],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();

    const memberStack = await screen.findByLabelText("7 linked principals");
    expect(within(memberStack).getAllByRole("link")).toHaveLength(5);
    expect(within(memberStack).getByText("+2")).toBeInTheDocument();
    expect(memberStack).toHaveAccessibleDescription(/UI user: member-7@example\.com — Roles: User/);
  });

  it("keeps Portal roles editable from Admin when the local Portal surface is disabled", async () => {
    generalSettingsState.portal_enabled = true;
    listGroupsMock.mockResolvedValue({
      items: [
        {
          id: 50,
          name: "ops-group",
          description: null,
          can_access_ceph_admin: false,
          can_access_storage_ops: false,
          manager_tool_access: {
            bucket_compare: false,
            bucket_integrity_check: false,
            bucket_migration: false,
            feature_rules: false,
          },
          user_details: [],
          account_links: [{ account_id: 99, name: "production-account", rgw_account_id: "RGW-PROD", manager_role: null, portal_role: "portal_user", allow_manager_browser_data_access: false }],
        },
      ],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();

    const associations = await screen.findByLabelText("1 linked association");
    expect(associations).toHaveAccessibleDescription(
      "Linked associations (1)\nRGW account: production-account — Roles: Portal user",
    );

    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getByRole("tab", { name: "Resource access" }));

    expect(screen.getByRole("columnheader", { name: "Manager" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Portal" })).toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: "Access roles" })).not.toBeInTheDocument();

    const managerRoleSelect = screen.getByRole<HTMLSelectElement>("combobox", {
      name: "Manager role for production-account",
    });
    expect(managerRoleSelect).toHaveValue("");
    expect(managerRoleSelect).toBeEnabled();
    const portalRoleSelect = screen.getByRole<HTMLSelectElement>("combobox", {
      name: "Portal role for production-account",
    });
    expect(portalRoleSelect).toHaveValue("portal_user");
    expect(portalRoleSelect).toBeEnabled();

    fireEvent.click(screen.getByRole("tab", { name: "General" }));
    fireEvent.change(screen.getByLabelText("Description"), { target: { value: "Updated description" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(updateGroupMock).toHaveBeenCalledTimes(1);
    });
    expect(updateGroupMock).toHaveBeenCalledWith(
      50,
      expect.objectContaining({
        account_links: [{
          account_id: 99,
          manager_role: null,
          portal_role: "portal_user",
          allow_manager_browser_data_access: false,
        }],
      })
    );
  });

  it("allows a group association to use Portal access without a Manager role", async () => {
    generalSettingsState.portal_enabled = true;
    listGroupsMock.mockResolvedValue({
      items: [
        {
          id: 50,
          name: "ops-group",
          description: null,
          user_details: [],
          account_links: [
            {
              account_id: 1,
              name: "acc-1",
              rgw_account_id: "RGW-ACC-1",
              manager_role: "account_administrator",
              portal_role: null,
            },
          ],
        },
      ],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();
    const editButton = await screen.findByRole("button", { name: "Edit" });
    await act(async () => {
      fireEvent.click(editButton);
    });
    fireEvent.click(screen.getByRole("tab", { name: "Resource access" }));
    expect(screen.getByRole("columnheader", { name: "Manager" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Portal" })).toBeInTheDocument();
    const managerRoleSelect = screen.getByRole("combobox", {
      name: "Manager role for acc-1",
    });
    expect(managerRoleSelect).toHaveValue("account_administrator");
    expect(
      within(managerRoleSelect).getByRole("option", { name: "No Manager access" }),
    ).toBeEnabled();
    fireEvent.change(managerRoleSelect, { target: { value: "" } });
    const portalRoleSelect = screen.getByRole("combobox", { name: "Portal role for acc-1" });
    fireEvent.change(portalRoleSelect, { target: { value: "portal_manager" } });
    expect(managerRoleSelect).toHaveValue("");
    expect(portalRoleSelect).toHaveValue("portal_manager");
  });

  it("creates a group with default rights off, members, associations, and Manager tool access", async () => {
    generalSettingsState.portal_enabled = true;
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "Create group" }));
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
      "General",
      "Members",
      "Resource access",
      "Platform access",
    ]);
    fireEvent.change(screen.getByPlaceholderText("Storage operators"), { target: { value: "ops-group" } });

    fireEvent.click(screen.getByRole("tab", { name: "Platform access" }));
    expect(screen.getByRole("switch", { name: "Allow group access to /ceph-admin" })).not.toBeChecked();
    expect(screen.getByRole("switch", { name: "Allow group access to /storage-ops" })).not.toBeChecked();
    expect(screen.getByText("Browser options.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Connections" })).toBeInTheDocument();
    const browserAdvancedToggle = screen.getByRole("switch", { name: "Enable advanced features" });
    expect(browserAdvancedToggle).not.toBeChecked();
    fireEvent.click(browserAdvancedToggle);

    fireEvent.click(screen.getByRole("tab", { name: "Members" }));
    fireEvent.click(screen.getByRole("button", { name: "Add UI users" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: "alice@example.com" }));
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));

    fireEvent.click(screen.getByRole("tab", { name: "Resource access" }));
    fireEvent.click(screen.getByRole("button", { name: "Add RGW Accounts" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: "acc-1" }));
    const managerRoleSelect = screen.getByRole<HTMLSelectElement>("combobox", {
      name: "Manager role for acc-1",
    });
    const portalRoleSelect = screen.getByRole<HTMLSelectElement>("combobox", {
      name: "Portal role for acc-1",
    });
    expect(managerRoleSelect).toHaveValue("");
    expect(Array.from(managerRoleSelect.options).map((option) => option.value)).toEqual([
      "",
      "account_administrator",
    ]);
    expect(portalRoleSelect).toHaveValue("");
    expect(portalRoleSelect).toBeEnabled();
    fireEvent.change(managerRoleSelect, { target: { value: "account_administrator" } });
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));
    fireEvent.click(screen.getByRole("button", { name: "Add RGW Users" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: "s3-user-1" }));
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));
    fireEvent.click(screen.getByRole("button", { name: "Add S3 Connections" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: "shared-conn" }));
    expect(screen.queryByRole("checkbox", { name: "private-conn" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));

    fireEvent.click(screen.getByRole("tab", { name: "Platform access" }));
    fireEvent.click(screen.getByRole("switch", { name: "Allow manual private connection creation" }));
    fireEvent.click(screen.getByRole("switch", { name: "Allow RGW multisite endpoint switching" }));
    expect(screen.getByRole("switch", { name: "Bucket compare" })).not.toBeChecked();
    expect(screen.getByRole("switch", { name: "Bucket integrity check" })).not.toBeChecked();
    expect(screen.getByRole("switch", { name: "Bucket migration" })).not.toBeChecked();
    expect(screen.getByRole("switch", { name: "Feature rule inventory" })).not.toBeChecked();
    expect(screen.queryByRole("switch", { name: "Bucket quota management" })).not.toBeInTheDocument();
    expect(screen.queryByRole("switch", { name: "Ceph S3 User keys" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("switch", { name: "Bucket compare" }));
    fireEvent.click(screen.getByRole("switch", { name: "Feature rule inventory" }));

    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(createGroupMock).toHaveBeenCalledTimes(1);
    });
    expect(createGroupMock).toHaveBeenCalledWith({
      name: "ops-group",
      description: null,
      avatar_source: "initials",
      avatar_icon: null,
      can_access_ceph_admin: false,
      can_access_storage_ops: false,
      can_create_manual_private_connections: true,
      allow_multisite_endpoint_switching: true,
      browser_advanced_features_enabled: true,
      manager_tool_access: {
        bucket_compare: true,
        bucket_integrity_check: false,
        bucket_migration: false,
        bucket_purge: false,
        feature_rules: true,
      },
      user_ids: [2],
      account_links: [{
        account_id: 1,
        manager_role: "account_administrator",
        portal_role: null,
        allow_manager_browser_data_access: false,
      }],
      s3_user_links: [{
        s3_user_id: 11,
        manager_access: true,
        allow_manager_browser_data_access: false,
      }],
      s3_connection_ids: [21],
      openstack_cloud_ids: [],
    });
  }, 15_000);

  it("uses linked rows with explicit removal for group associations", async () => {
    listGroupsMock.mockResolvedValue({
      items: [
        {
          id: 50,
          name: "ops-group",
          description: null,
          account_links: [{ account_id: 1, name: "acc-1", rgw_account_id: "RGW-ACC-1", manager_role: null, portal_role: "portal_user" }],
        },
      ],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getByRole("tab", { name: "Resource access" }));

    expect(await screen.findByText("acc-1")).toBeInTheDocument();
    expect(screen.queryByRole("checkbox", { name: "acc-1" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    expect(screen.getByText("No resource access yet.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(updateGroupMock).toHaveBeenCalledWith(
        50,
        expect.objectContaining({ account_links: [] })
      );
    });
  });


  it("lets an administrator choose a preset or upload a custom group image", async () => {
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "Create group" }));
    fireEvent.change(screen.getByPlaceholderText("Storage operators"), { target: { value: "visual-group" } });
    fireEvent.click(screen.getByRole("button", { name: "Use Security pictogram" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(createGroupMock).toHaveBeenCalledWith(expect.objectContaining({
        name: "visual-group",
        avatar_source: "preset",
        avatar_icon: "shield",
      }));
    });

    fireEvent.click(await screen.findByRole("button", { name: "Create group" }));
    fireEvent.change(screen.getByPlaceholderText("Storage operators"), { target: { value: "uploaded-group" } });
    const file = new File(["png"], "group.png", { type: "image/png" });
    fireEvent.change(screen.getByLabelText("Upload image"), { target: { files: [file] } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(uploadGroupAvatarMock).toHaveBeenCalledWith(50, file));
  });

  it("edits and deletes existing groups", async () => {
    listGroupsMock.mockResolvedValue({
      items: [
        {
          id: 50,
          name: "ops-group",
          description: "Initial",
          can_access_ceph_admin: false,
          can_access_storage_ops: false,
          manager_tool_access: {
            bucket_compare: false,
            bucket_integrity_check: false,
            bucket_migration: false,
            feature_rules: false,
          },
          user_details: [{ id: 2, email: "alice@example.com" }],
          account_links: [],
        },
      ],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByPlaceholderText("Storage operators"), { target: { value: "ops-group-updated" } });
    fireEvent.click(screen.getByRole("tab", { name: "Members" }));
    fireEvent.click(screen.getByRole("button", { name: "Add UI users" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: "bob@example.com" }));
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(updateGroupMock).toHaveBeenCalledTimes(1);
    });
    expect(updateGroupMock).toHaveBeenCalledWith(
      50,
      expect.objectContaining({
        name: "ops-group-updated",
        user_ids: [2, 3],
      })
    );

    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete group" }));

    await waitFor(() => {
      expect(deleteGroupMock).toHaveBeenCalledWith(50);
    });
  });

  it("keeps the All users system group immutable while allowing association edits", async () => {
    listGroupsMock.mockResolvedValue({
      items: [{
        id: 60,
        name: "All users",
        system_key: "all_users",
        description: "Built-in group containing every active BucketReef UI user.",
        account_links: [],
      }],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();
    expect(await screen.findByText("All users")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete" })).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const form = await screen.findByRole("form", { name: "Edit UI group" });
    expect(within(form).getByLabelText("Name")).toBeDisabled();
    expect(within(form).queryByRole("tab", { name: "Members" })).not.toBeInTheDocument();
    expect(within(form).getByText(
      "All active UI users are implicit members of this system group, including users created later. Membership cannot be edited.",
    )).toBeInTheDocument();
    expect(within(form).getByRole("tab", { name: "Resource access" })).toBeInTheDocument();
  });

  it("localizes the All users system group display without changing stored values", async () => {
    localStorage.setItem(CLIENT_STORAGE_KEYS.languagePreference, "fr");
    listGroupsMock.mockResolvedValue({
      items: [{
        id: 60,
        name: "All users",
        system_key: "all_users",
        description: "Built-in group containing every active BucketReef UI user.",
        account_links: [],
      }],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();

    expect(await screen.findByText("Tous les utilisateurs")).toBeInTheDocument();
    expect(screen.getByText("Groupe intégré contenant tous les utilisateurs UI BucketReef actifs.")).toBeInTheDocument();
    expect(screen.queryByText("Built-in group containing every active BucketReef UI user.")).not.toBeInTheDocument();
  });
  it.each([false, true])("freezes the group draft during save and retains it after failure (edit=%s)", async (editing) => {
    listGroupsMock.mockResolvedValue({ items: [{ id: 50, name: "original-group", account_links: [] }], total: 1, page: 1, page_size: 25 });
    const save = editing ? updateGroupMock : createGroupMock;
    let rejectSave!: (error: Error) => void;
    save.mockImplementationOnce(() => new Promise((_, reject) => { rejectSave = reject; }));
    renderPage();
    const trigger = await screen.findByRole("button", { name: editing ? "Edit" : "Create group" });
    await act(async () => { fireEvent.click(trigger); });
    const form = screen.getByRole("form", { name: editing ? "Edit UI group" : "Create UI group" });
    fireEvent.change(within(form).getByLabelText("Name"), { target: { value: "retained-group" } });
    fireEvent.submit(form);
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    for (const control of form.querySelectorAll("input,textarea,button")) expect(control).toBeDisabled();
    expect(screen.getByRole("button", { name: "Back to groups" })).toBeDisabled();
    fireEvent.submit(form);
    expect(save).toHaveBeenCalledTimes(1);
    const payload = save.mock.calls[0];
    await act(async () => rejectSave(new Error("Fixture save failed")));
    expect(within(form).getByLabelText("Name")).toHaveValue("retained-group");
    expect(within(form).getByLabelText("Name")).toBeEnabled();
    fireEvent.submit(form);
    if (editing) {
      await waitFor(() => expect(within(form).getByRole("button", { name: "Done" })).toBeVisible());
      expect(form).toBeInTheDocument();
      expect(within(form).queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
    } else {
      await waitFor(() => expect(form).not.toBeInTheDocument());
    }
    expect(save.mock.calls[1]).toEqual(payload);
  });

  it("guards pending member selections and resets them after discarding", async () => {
    renderPage();
    const trigger = await screen.findByRole("button", { name: "Create group" });
    await act(async () => { fireEvent.click(trigger); });
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Create group" })); });
    fireEvent.click(screen.getByRole("tab", { name: "Members" }));
    fireEvent.click(screen.getByRole("button", { name: "Add UI users" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: "alice@example.com" }));
    fireEvent.click(screen.getByRole("button", { name: "Back to groups" }));
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    expect(screen.getByRole("checkbox", { name: "alice@example.com" })).toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "Back to groups" }));
    fireEvent.click(screen.getByRole("button", { name: "Discard changes" }));
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Create group" })); });
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("keeps the latest pictogram choice after cancelling image removal", async () => {
    listGroupsMock.mockResolvedValue({ items: [{ id: 50, name: "illustrated", avatar: { source: "uploaded", initials: "I" } }], total: 1, page: 1, page_size: 25 });
    renderPage();
    const trigger = await screen.findByRole("button", { name: "Edit" });
    await act(async () => { fireEvent.click(trigger); });
    fireEvent.click(screen.getByRole("button", { name: "Remove uploaded image" }));
    fireEvent.click(screen.getByRole("button", { name: "Use Security pictogram" }));
    expect(screen.getByRole("button", { name: "Use Security pictogram" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Done" })).toBeVisible());
    expect(screen.getByRole("form", { name: "Edit UI group" })).toBeInTheDocument();
    expect(updateGroupMock).toHaveBeenCalledWith(50, expect.objectContaining({ avatar_source: "preset", avatar_icon: "shield" }));
    expect(deleteGroupAvatarMock).not.toHaveBeenCalled();
  });

});

describe("GroupsPage organization filter", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.history.replaceState({}, "", "/admin/groups");
    generalSettingsState.organizations_enabled = false;
    listGroupsMock.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 25, has_next: false });
    listUserOptionsMock.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 10, has_next: false });
    listS3AccountsMock.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 10, has_next: false });
    listS3UsersMock.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 10, has_next: false });
    listS3ConnectionsMock.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 10, has_next: false });
    listAdminOpenStackCloudsMock.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 10, has_next: false });
    listOrganizationOptionsMock.mockResolvedValue({
      items: [{ id: 7, name: "Acme" }],
      total: 1,
      page: 1,
      page_size: 100,
      has_next: false,
    });
  });

  it("renders the Organization filter in the list toolbar and filters groups by the selected organization", async () => {
    generalSettingsState.organizations_enabled = true;
    listGroupsMock.mockResolvedValue({
      items: [{ id: 50, name: "ops-group", description: null, account_links: [] }],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage(["/admin/groups?organization_id=7"]);

    const select = await screen.findByLabelText("Organization");
    expect(select.closest(".ui-list-toolbar-filters")).not.toBeNull();
    expect((select as HTMLSelectElement).value).toBe("7");
    await waitFor(() =>
      expect(listGroupsMock).toHaveBeenCalledWith(expect.objectContaining({ organization_id: 7 })),
    );

    fireEvent.change(select, { target: { value: "" } });

    await waitFor(() => {
      const lastRequest = listGroupsMock.mock.calls.at(-1)?.[0] as Record<string, unknown> | undefined;
      expect(lastRequest?.organization_id).toBeUndefined();
    });
  });

  it("shows the organization badge only for scoped groups", async () => {
    listGroupsMock.mockResolvedValue({
      items: [
        { id: 50, name: "scoped-group", description: null, account_links: [], organization_id: 7, organization_name: "Acme" },
        { id: 51, name: "global-group", description: null, account_links: [], organization_id: null, organization_name: null },
      ],
      total: 2,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();

    await waitFor(() => expect(screen.getByText("scoped-group")).toBeInTheDocument());
    expect(screen.getByLabelText("Organization: Acme")).toBeInTheDocument();
    expect(screen.getAllByLabelText(/^Organization: /)).toHaveLength(1);
  });

  it("shows the organization in the UI group editor metadata", async () => {
    listGroupsMock.mockResolvedValue({
      items: [
        { id: 50, name: "scoped-group", description: null, account_links: [], organization_id: 7, organization_name: "Acme" },
      ],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();

    const trigger = await screen.findByRole("button", { name: "Edit" });
    await act(async () => { fireEvent.click(trigger); });

    const metadata = await waitFor(() => {
      const dl = document.querySelector("dl");
      if (!dl) throw new Error("editor metadata not rendered yet");
      return dl;
    }, { timeout: 5_000 });
    expect(metadata).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Edit UI group" }, { timeout: 5_000 })).toBeInTheDocument();
    expect(within(metadata as HTMLElement).getByText("Organization")).toBeInTheDocument();
    expect(within(metadata as HTMLElement).getByText("Acme")).toBeInTheDocument();
  });

  it("hides the Organization filter and skips the organization fetch when the feature is disabled", async () => {
    renderPage();

    await waitFor(() => expect(listGroupsMock).toHaveBeenCalled());

    expect(screen.queryByLabelText("Organization")).not.toBeInTheDocument();
    expect(listOrganizationOptionsMock).not.toHaveBeenCalled();
  });
});

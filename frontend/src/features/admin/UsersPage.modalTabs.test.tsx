import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import UsersPage from "./UsersPage";
import { setSessionUserCache } from "../../utils/workspaces";
import { ApiError } from "../../api/client";
import { DEFAULT_MANAGER_FEATURE_POLICIES, type ManagerFeaturePolicies } from "../../api/featurePolicies";
import type { S3UserSummary } from "../../api/s3Users";
import type { S3ConnectionSummary } from "../../api/s3ConnectionsAdmin";
import type { AccountMembership, EffectiveUserAccess, ManagerToolAccess, S3UserMembership, UpdateUserPayload, User } from "../../api/users";
import { buildEffectiveUserAccess, buildManagerToolAccess } from "../../test/effectiveAccess";

const listUsersMock = vi.fn();
const createUserMock = vi.fn();
const searchLdapUsersMock = vi.fn();
const importLdapUserMock = vi.fn();
const updateUserMock = vi.fn();
const assignUserToS3AccountMock = vi.fn();
const deleteUserMock = vi.fn();
const beginRecentWebAuthnVerificationMock = vi.fn();
const finishRecentWebAuthnVerificationMock = vi.fn();
const authenticatePasskeyMock = vi.fn();

const listS3AccountsMock = vi.fn();
const listS3UsersMock = vi.fn();
const listS3ConnectionsMock = vi.fn();
const listGroupOptionsMock = vi.fn();
const listAdminOpenStackCloudOptionsMock = vi.fn();
const fetchLdapProvidersMock = vi.fn();
const listAccessAuditMock = vi.fn();

type UserFixture = Omit<Partial<User>, "effective_access" | "manager_tool_access" | "account_links" | "s3_user_links"> &
  Pick<User, "id" | "email" | "role"> & {
    effective_access?: Partial<EffectiveUserAccess>;
    manager_tool_access?: Partial<ManagerToolAccess>;
    account_links?: (AccountMembership & { name?: string; rgw_account_id?: string })[];
    s3_user_links?: (S3UserMembership & { name?: string })[];
  };

function canonicalUserFixture(input: UserFixture): User {
  const nameParts = (input.full_name ?? "").trim().split(/\s+/).filter(Boolean);
  const initials = nameParts.length > 0
    ? nameParts.slice(0, 2).map((part) => part[0]).join("").toUpperCase()
    : input.email.slice(0, 2).toUpperCase();
  return {
    full_name: null,
    picture_url: null,
    avatar: {
      preference: "auto",
      source: "initials",
      url: null,
      initials,
      updated_at: null,
    },
    has_local_password: true,
    is_active: true,
    is_admin: input.role === "ui_admin" || input.role === "ui_superadmin",
    can_access_ceph_admin: false,
    can_access_storage_ops: false,
    can_create_manual_private_connections: false,
    allow_multisite_endpoint_switching: false,
    browser_advanced_features_enabled: false,
    ui_language: null,
    quota_alerts_enabled: false,
    quota_alerts_global_watch: false,
    ui_preferences: {
      theme: null,
      selected_portal_account_id: null,
    },
    group_details: [],
    s3_connection_details: [],
    openstack_cloud_details: [],
    last_login_at: null,
    ...input,
    account_links: (input.account_links ?? []).map((link) => ({
      ...link, name: link.name ?? `acc-${link.account_id}`,
      rgw_account_id: link.rgw_account_id ?? `RGW-ACC-${link.account_id}`,
    })),
    s3_user_links: (input.s3_user_links ?? []).map((link) => ({
      ...link, name: link.name ?? `s3-user-${link.s3_user_id}`,
    })),
    manager_tool_access: buildManagerToolAccess(input.manager_tool_access),
    effective_access: buildEffectiveUserAccess(input.effective_access),
  };
}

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
    feature_overrides: {},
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
  ceph_admin_enabled: false,
  storage_ops_enabled: false,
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
};

vi.mock("../../components/GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({
    generalSettings: generalSettingsState,
    loading: false,
    refresh: async () => {},
    setGeneralSettings: () => {},
  }),
}));

vi.mock("../../api/users", () => ({
  listUsers: async (params?: unknown) => {
    const response = await listUsersMock(params);
    return {
      ...response,
      items: response.items.map((user: UserFixture) => canonicalUserFixture(user)),
    };
  },
  createUser: (payload: unknown) => createUserMock(payload),
  searchLdapUsers: (providerId: string, query: string) => searchLdapUsersMock(providerId, query),
  importLdapUser: (payload: unknown) => importLdapUserMock(payload),
  updateUser: async (userId: number, payload: UpdateUserPayload) => {
    const response = await updateUserMock(userId, payload) as Partial<User>;
    return canonicalUserFixture({
      ...payload,
      ...response,
      id: userId,
      email: response.email ?? payload.email ?? `user-${userId}@example.test`,
      role: response.role ?? payload.role ?? "ui_user",
    });
  },
  assignUserToS3Account: (userId: number, accountId: number, role: string) =>
    assignUserToS3AccountMock(userId, accountId, role),
  deleteUser: (userId: number) => deleteUserMock(userId),
}));

vi.mock("../../api/auth", () => ({
  fetchLdapProviders: () => fetchLdapProvidersMock(),
}));

vi.mock("../../api/security", () => ({
  beginRecentWebAuthnVerification: (...args: unknown[]) => beginRecentWebAuthnVerificationMock(...args),
  finishRecentWebAuthnVerification: (...args: unknown[]) => finishRecentWebAuthnVerificationMock(...args),
}));

vi.mock("../../auth/webauthn", () => ({
  authenticatePasskey: (...args: unknown[]) => authenticatePasskeyMock(...args),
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

vi.mock("../../api/groups", () => ({
  listGroupOptions: (params?: unknown) => listGroupOptionsMock(params),
}));

vi.mock("../../api/openstack", () => ({
  listAdminOpenStackCloudOptions: (params?: unknown) => listAdminOpenStackCloudOptionsMock(params),
}));

vi.mock("../../api/accessAudit", () => ({
  listAccessAudit: (params?: unknown) => listAccessAuditMock(params),
}));

vi.mock("./UserAuthenticationPanel", () => ({
  default: ({ onBusyChange }: { onBusyChange: (busy: boolean) => void }) => <div>
    Authentication actions are applied immediately.
    <button type="button" onClick={() => onBusyChange(true)}>Start authentication action</button>
    <button type="button" onClick={() => onBusyChange(false)}>Complete authentication action</button>
  </div>,
}));

function renderPage() {
  return render(<MemoryRouter><UsersPage /></MemoryRouter>);
}

async function openCreateUser() {
  const trigger = await screen.findByRole("button", { name: "Create user" });
  await act(async () => {
    fireEvent.click(trigger);
  });
}

describe("UsersPage modal tabs", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.history.replaceState({}, "", "/admin/users");

    generalSettingsState.portal_enabled = false;
    generalSettingsState.openstack_enabled = true;
    generalSettingsState.managed_rgw_accounts_enabled = true;
    generalSettingsState.managed_rgw_users_enabled = true;
    generalSettingsState.shared_s3_connections_enabled = true;
    generalSettingsState.private_s3_connections_enabled = true;
    generalSettingsState.browser_enabled = true;
    generalSettingsState.browser_root_enabled = true;
    setSessionUserCache({ id: 1, role: "ui_superadmin" });

    listUsersMock.mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    listS3AccountsMock.mockResolvedValue({
      items: [{
        id: 1,
        name: "acc-1",
        rgw_account_id: "RGW-ACC-1",
        user_links: [],
        group_links: [],
      }],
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
      items: [canonicalS3ConnectionSummary(21, "conn-1")],
      total: 1,
      page: 1,
      page_size: 10,
      has_next: false,
    });

    listGroupOptionsMock.mockResolvedValue({
      items: [
        {
          id: 31,
          name: "storage-operators",
          description: "Storage operators",
        },
        {
          id: 32,
          name: "portal-readers",
          description: "Portal readers",
        },
      ],
      total: 2,
      page: 1,
      page_size: 10,
      has_next: false,
    });

    listAdminOpenStackCloudOptionsMock.mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 10,
      has_next: false,
    });

    listAccessAuditMock.mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 200,
      has_next: false,
    });

    fetchLdapProvidersMock.mockResolvedValue([
      { id: "corp", display_name: "Corporate directory" },
    ]);
    searchLdapUsersMock.mockResolvedValue({ items: [], truncated: false });
    importLdapUserMock.mockResolvedValue({ id: 101 });
    createUserMock.mockResolvedValue({ id: 100 });
    updateUserMock.mockResolvedValue({ id: 100 });
    assignUserToS3AccountMock.mockResolvedValue(undefined);
    deleteUserMock.mockResolvedValue(undefined);
    beginRecentWebAuthnVerificationMock.mockResolvedValue({ challenge: "challenge" });
    authenticatePasskeyMock.mockResolvedValue({ id: "credential" });
    finishRecentWebAuthnVerificationMock.mockResolvedValue({ mfa_verified_at: "2026-09-02T10:00:00Z" });
  });

  it("does not load OpenStack association options when OpenStack is disabled", async () => {
    generalSettingsState.openstack_enabled = false;

    renderPage();

    await waitFor(() => expect(listUsersMock).toHaveBeenCalled());
    expect(listAdminOpenStackCloudOptionsMock).not.toHaveBeenCalled();
  });

  it("does not load or offer disabled managed association types", async () => {
    generalSettingsState.managed_rgw_accounts_enabled = false;
    generalSettingsState.managed_rgw_users_enabled = false;
    generalSettingsState.shared_s3_connections_enabled = false;

    renderPage();

    await waitFor(() => expect(listUsersMock).toHaveBeenCalled());
    expect(listS3AccountsMock).not.toHaveBeenCalled();
    expect(listS3UsersMock).not.toHaveBeenCalled();
    expect(listS3ConnectionsMock).not.toHaveBeenCalled();

    await openCreateUser();
    expect(screen.queryByRole("tab", { name: "RGW Accounts" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "RGW Users" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "S3 Connections" })).not.toBeInTheDocument();
  });

  const recentWebAuthnRequiredError = () => new ApiError("Request failed", {
    response: {
      status: 403,
      data: { detail: "Recent WebAuthn verification required" },
      headers: {},
    },
  });

  it("opens the requested UI user directly in the edit page", async () => {
    window.history.replaceState({}, "", "/admin/users?edit=12&search=linked.user%40example.com");
    listUsersMock.mockResolvedValue({
      items: [
        {
          id: 12,
          email: "linked.user@example.com",
          role: "ui_user",
        },
      ],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();

    expect(
      await screen.findByRole("heading", { name: "Edit user" }, { timeout: 5_000 }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "Manage direct access, inherited associations, workspace permissions, and Manager permissions for this UI user."
      )
    ).toBeInTheDocument();
    expect(screen.getAllByText("linked.user@example.com")).toHaveLength(2);
    expect(listUsersMock).toHaveBeenCalledWith(
      expect.objectContaining({ search: "linked.user@example.com" }),
    );

    fireEvent.click(screen.getByRole("button", { name: "Back to users" }));
    expect(window.location.search).toBe("?search=linked.user%40example.com");
  });

  it("renders existing association resource names without loading Add catalogs", async () => {
    listS3AccountsMock.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 10, has_next: false });
    listS3UsersMock.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 10, has_next: false });
    listS3ConnectionsMock.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 10, has_next: false });
    listAdminOpenStackCloudOptionsMock.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 10, has_next: false });
    listUsersMock.mockResolvedValue({
      items: [{
        id: 12,
        email: "resource.names@example.com",
        role: "ui_user",
        account_links: [{
          account_id: 101,
          name: "Production Account",
          rgw_account_id: "RGW-PROD",
          manager_role: "account_administrator",
          portal_role: null,
          allow_manager_browser_data_access: false,
        }],
        s3_user_links: [{ s3_user_id: 102, name: "Application User", manager_access: true, allow_manager_browser_data_access: false }],
        s3_connection_details: [{ id: 103, name: "Shared MinIO", manager_access: true, browser_access: false }],
        openstack_cloud_details: [{ id: 104, name: "OpenStack Production" }],
      }],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getByRole("tab", { name: "Resource access" }));

    expect(screen.getByText("Production Account")).toBeInTheDocument();
    expect(screen.getByText("Application User")).toBeInTheDocument();
    expect(screen.getByText("Shared MinIO")).toBeInTheDocument();
    expect(screen.getByText("OpenStack Production")).toBeInTheDocument();
    expect(screen.queryByText("S3Account #101")).not.toBeInTheDocument();
    expect(screen.queryByText("User #102")).not.toBeInTheDocument();
    expect(screen.queryByText("Connection #103")).not.toBeInTheDocument();
    expect(screen.queryByText("Cloud #104")).not.toBeInTheDocument();
    expect(listS3AccountsMock).not.toHaveBeenCalled();
    expect(listS3UsersMock).not.toHaveBeenCalled();
    expect(listS3ConnectionsMock).not.toHaveBeenCalled();
    expect(listAdminOpenStackCloudOptionsMock).not.toHaveBeenCalled();
  });

  it("shows associations inherited from UI groups as read-only rows", async () => {
    listUsersMock.mockResolvedValue({
      items: [{
        id: 12,
        email: "inherited@example.com",
        role: "ui_user",
      }],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });
    listAccessAuditMock.mockResolvedValue({
      items: [{
        key: "12:rgw_account:101",
        principal: { id: 12, email: "inherited@example.com", full_name: null, role: "ui_user", is_active: true },
        scope: "rgw_account",
        target: { id: 101, name: "Inherited Account", identifier: "RGW-INH" },
        rights: [{
          code: "account_administrator",
          sources: [{ kind: "group", group_id: 50, group_name: "ops-group" }],
        }],
      }],
      total: 1,
      page: 1,
      page_size: 200,
      has_next: false,
    });

    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getByRole("tab", { name: "Resource access" }));

    const row = (await screen.findByText("Inherited Account")).closest("tr");
    expect(row).not.toBeNull();
    expect(within(row!).getByText("via UI group: ops-group")).toBeInTheDocument();
    expect(within(row!).getByText("Account administrator")).toBeInTheDocument();
    const managerSelect = within(row!).getByRole("combobox");
    expect(managerSelect).toBeDisabled();
    expect(within(row!).getByRole("link", { name: "Edit UI group ops-group" })).toHaveAttribute(
      "href",
      "/admin/groups?edit=50&search=",
    );
    expect(within(row!).queryByRole("button", { name: "Remove" })).toBeNull();
  });

  it("splits direct and group-granted associations into separate rows", async () => {
    listUsersMock.mockResolvedValue({
      items: [{
        id: 12,
        email: "both@example.com",
        role: "ui_user",
        account_links: [{
          account_id: 101,
          name: "Shared Account",
          rgw_account_id: "RGW-SHARED",
          manager_role: "account_administrator",
          portal_role: null,
          allow_manager_browser_data_access: false,
        }],
      }],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });
    listAccessAuditMock.mockResolvedValue({
      items: [{
        key: "12:rgw_account:101",
        principal: { id: 12, email: "both@example.com", full_name: null, role: "ui_user", is_active: true },
        scope: "rgw_account",
        target: { id: 101, name: "Shared Account", identifier: "RGW-SHARED" },
        rights: [{
          code: "account_administrator",
          sources: [
            { kind: "direct", group_id: null, group_name: null },
            { kind: "group", group_id: 50, group_name: "ops-group" },
          ],
        }],
      }],
      total: 1,
      page: 1,
      page_size: 200,
      has_next: false,
    });

    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getByRole("tab", { name: "Resource access" }));

    // Wait for the inherited row so findAllByText does not resolve on the
    // direct row alone before the audit response lands.
    await screen.findByText("via UI group: ops-group");
    const rows = (await screen.findAllByText("Shared Account"))
      .map((node) => node.closest("tr"))
      .filter((row): row is HTMLTableRowElement => row !== null);
    expect(rows).toHaveLength(2);
    const [directRow, groupRow] = rows;
    const directSelects = within(directRow).getAllByRole("combobox");
    expect(directSelects.length).toBeGreaterThan(0);
    for (const select of directSelects) expect(select).toBeEnabled();
    expect(within(directRow).getByRole("button", { name: "Remove" })).toBeInTheDocument();
    expect(within(directRow).queryByText(/via UI group/)).toBeNull();
    expect(within(groupRow).getByText("via UI group: ops-group")).toBeInTheDocument();
    expect(within(groupRow).getByRole("combobox")).toBeDisabled();
    expect(within(groupRow).getByRole("link", { name: "Edit UI group ops-group" })).toHaveAttribute(
      "href",
      "/admin/groups?edit=50&search=",
    );
    expect(within(groupRow).queryByRole("button", { name: "Remove" })).toBeNull();
    expect(screen.getByText("1 linked")).toBeInTheDocument();
  });

  it("still allows adding an association already granted through a UI group", async () => {
    listS3AccountsMock.mockResolvedValue({
      items: [{ id: 101, name: "Inherited Account", rgw_account_id: "RGW-INH", user_links: [], group_links: [] }],
      total: 1,
      page: 1,
      page_size: 10,
      has_next: false,
    });
    listUsersMock.mockResolvedValue({
      items: [{ id: 12, email: "picker@example.com", role: "ui_user" }],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });
    listAccessAuditMock.mockResolvedValue({
      items: [{
        key: "12:rgw_account:101",
        principal: { id: 12, email: "picker@example.com", full_name: null, role: "ui_user", is_active: true },
        scope: "rgw_account",
        target: { id: 101, name: "Inherited Account", identifier: "RGW-INH" },
        rights: [{
          code: "browser_portal",
          sources: [{ kind: "group", group_id: 50, group_name: "ops-group" }],
        }],
      }],
      total: 1,
      page: 1,
      page_size: 200,
      has_next: false,
    });

    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getByRole("tab", { name: "Resource access" }));
    await screen.findByText("via UI group: ops-group");

    fireEvent.click(screen.getByRole("button", { name: "Add RGW Accounts" }));
    expect(await screen.findByRole("checkbox", { name: "Inherited Account" })).toBeEnabled();
  });

  it("shows inherited browser-only connection access without the browser feature toggle", async () => {
    generalSettingsState.browser_enabled = false;
    generalSettingsState.browser_root_enabled = false;
    listUsersMock.mockResolvedValue({
      items: [{ id: 12, email: "browser-inherited@example.com", role: "ui_user" }],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });
    listAccessAuditMock.mockResolvedValue({
      items: [{
        key: "12:s3_connection:222",
        principal: { id: 12, email: "browser-inherited@example.com", full_name: null, role: "ui_user", is_active: true },
        scope: "s3_connection",
        target: { id: 222, name: "Browser Only Connection", identifier: null },
        rights: [{
          code: "browser_connection",
          sources: [{ kind: "group", group_id: 50, group_name: "ops-group" }],
        }],
      }],
      total: 1,
      page: 1,
      page_size: 200,
      has_next: false,
    });

    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getByRole("tab", { name: "Resource access" }));

    const row = (await screen.findByText("Browser Only Connection")).closest("tr");
    expect(row).not.toBeNull();
    expect(within(row!).getByText("via UI group: ops-group")).toBeInTheDocument();
    expect(within(row!).getByText("Browser access")).toBeInTheDocument();
    expect(within(row!).getByRole("combobox")).toBeDisabled();
    expect(within(row!).getByRole("link", { name: "Edit UI group ops-group" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Browser" })).toBeInTheDocument();
  });

  it("renders associations with the shared sectioned summary", async () => {
    generalSettingsState.portal_enabled = true;
    listUsersMock.mockResolvedValue({
      items: [
        {
          id: 12,
          email: "assoc.summary@example.com",
          role: "ui_user",
          account_links: [{
            account_id: 1,
            manager_role: "account_administrator",
            portal_role: null,
          }],
          effective_access: {
            can_access_ceph_admin: false,
            can_access_storage_ops: false,
            can_create_manual_private_connections: false,
            has_owned_private_connections: false,
            manager_tool_access: {
              bucket_compare: false,
              bucket_integrity_check: false,
              bucket_migration: false,
              bucket_purge: false,
              feature_rules: false,
            },
            browser_advanced_features_enabled: false,
            account_links: [
              {
                account_id: 1,
                manager_role: "account_administrator",
                portal_role: "portal_user",
                provenance: {
                  direct_manager_role: null,
                  direct_portal_role: "portal_user",
                  direct_determines_effective_manager_role: false,
                  direct_determines_effective_portal_role: true,
                  groups: [
                    {
                      group_id: 31,
                      group_name: "storage-operators",
                      manager_role: "account_administrator",
                      portal_role: null,
                      determines_effective_manager_role: true,
                      determines_effective_portal_role: false,
                    },
                  ],
                },
              },
            ],
            account_associations: [{
              account_id: 1,
              name: "acc-1",
              manager_role: "account_administrator",
              portal_role: "portal_user",
              allow_manager_browser_data_access: false,
              browser_mode: null,
            }],
            s3_user_associations: [
              { id: 11, name: "s3-user-1", manager_access: true, allow_manager_browser_data_access: false, browser_mode: null },
            ],
            s3_connection_associations: [
              { id: 21, name: "conn-1", manager_access: true, browser_access: false },
            ],
          },
          s3_user_links: [{ s3_user_id: 11, name: "s3-user-1", manager_access: true, allow_manager_browser_data_access: false }],
          s3_connection_details: [{ id: 21, name: "conn-1", manager_access: true, browser_access: false }],
          group_details: [{ id: 31, name: "storage-operators" }],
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
      "Linked associations (3)\nRGW account: acc-1 — Roles: Account administrator, Portal user\nRGW user: s3-user-1\nS3 connection: conn-1",
    );
    expect(screen.getByLabelText("1 accounts")).toBeInTheDocument();
    expect(screen.getByLabelText("1 rgw users")).toBeInTheDocument();
    expect(screen.getByLabelText("1 s3 connections")).toBeInTheDocument();
    expect(screen.queryByText("storage-operators")).not.toBeInTheDocument();
  });

  it("shows persisted browser grants in the associations column", async () => {
    generalSettingsState.portal_enabled = true;
    listUsersMock.mockResolvedValue({
      items: [
        {
          id: 13,
          email: "browser.assoc@example.com",
          role: "ui_user",
          account_links: [],
          effective_access: {
            can_access_ceph_admin: false,
            can_access_storage_ops: false,
            can_create_manual_private_connections: false,
            has_owned_private_connections: false,
            manager_tool_access: {
              bucket_compare: false,
              bucket_integrity_check: false,
              bucket_migration: false,
              bucket_purge: false,
              feature_rules: false,
            },
            browser_advanced_features_enabled: false,
            account_links: [],
            account_associations: [
              { account_id: 2, name: "browser-acc", manager_role: null, portal_role: null, allow_manager_browser_data_access: false, browser_mode: "portal" },
            ],
            s3_user_associations: [
              { id: 12, name: "browser-s3-user", manager_access: false, allow_manager_browser_data_access: false, browser_mode: "personal_key" },
            ],
            s3_connection_associations: [
              { id: 22, name: "browser-conn", manager_access: false, browser_access: true },
            ],
          },
          s3_user_links: [],
          s3_connection_details: [],
          group_details: [],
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
      "Linked associations (3)\nRGW account: browser-acc — Roles: Browser · Portal access\nRGW user: browser-s3-user — Roles: Browser · Personal key access\nS3 connection: browser-conn — Roles: Browser access",
    );
    expect(screen.getByLabelText("1 accounts")).toBeInTheDocument();
    expect(screen.getByLabelText("1 rgw users")).toBeInTheDocument();
    expect(screen.getByLabelText("1 s3 connections")).toBeInTheDocument();
  });

  it("uses the responsive shared table for the user list", async () => {
    listUsersMock.mockResolvedValue({
      items: [
        {
          id: 12,
          email: "responsive.user@example.com",
          full_name: "Responsive User",
          role: "ui_superadmin",
          last_login_at: "2026-07-07T08:45:56Z",
        },
        {
          id: 13,
          email: "email.only@example.com",
          full_name: null,
          role: "ui_user",
          last_login_at: null,
        },
      ],
      total: 2,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();

    const table = await screen.findByRole("table");
    expect(screen.getByRole("columnheader", { name: "User" })).toHaveAttribute(
      "aria-sort",
      "ascending",
    );
    expect(listUsersMock).toHaveBeenCalledWith(
      expect.objectContaining({ sort_by: "name", sort_dir: "asc" }),
    );
    expect(screen.getByLabelText("Search")).toHaveAttribute("type", "search");
    expect(screen.getByLabelText("Search")).toHaveAttribute(
      "placeholder",
      "Search users..."
    );
    fireEvent.change(screen.getByLabelText("Search"), { target: { value: "responsive" } });
    await waitFor(() => {
      expect(listUsersMock).toHaveBeenLastCalledWith(
        expect.objectContaining({
          page: 1,
          search: "responsive",
        })
      );
    });
    expect(table).toHaveClass("responsive-data-table");
    const identityCell = screen.getByText("Responsive User").closest("td");
    expect(identityCell).toHaveAttribute("data-mobile-primary", "true");
    expect(identityCell).toHaveTextContent("Responsive User");
    expect(identityCell).toHaveTextContent("responsive.user@example.com");
    expect(within(identityCell as HTMLElement).getByText("RU")).toBeInTheDocument();
    const emailOnlyCell = screen.getByText("email.only@example.com").closest("td");
    expect(within(emailOnlyCell as HTMLElement).getAllByText("email.only@example.com")).toHaveLength(1);
    expect(within(table).queryByRole("button", { name: "responsive.user@example.com" })).not.toBeInTheDocument();
    expect(screen.getByText("Superadmin").closest("td")).toHaveAttribute("data-label", "Role");
    expect(screen.getAllByRole("button", { name: "Edit" })[0].closest("td")).toHaveAttribute("data-mobile-actions", "true");

    fireEvent.click(screen.getByRole("button", { name: "User" }));
    await waitFor(() => {
      expect(listUsersMock).toHaveBeenLastCalledWith(
        expect.objectContaining({ sort_by: "name", sort_dir: "desc" }),
      );
    });
  });

  it("shows the organization badge only for users attached to an organization", async () => {
    listUsersMock.mockResolvedValue({
      items: [
        {
          id: 12,
          email: "scoped.user@example.com",
          full_name: "Scoped User",
          role: "ui_user",
          organization_id: 7,
          organization_name: "Acme",
          last_login_at: null,
        },
        {
          id: 13,
          email: "global.user@example.com",
          full_name: "Global User",
          role: "ui_user",
          organization_id: null,
          organization_name: null,
          last_login_at: null,
        },
      ],
      total: 2,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();

    await screen.findByText("Scoped User");
    expect(screen.getByLabelText("Organization: Acme")).toBeInTheDocument();
    expect(screen.getAllByLabelText(/^Organization: /)).toHaveLength(1);
  });

  it("shows the organization in the UI user editor metadata", async () => {
    window.history.replaceState({}, "", "/admin/users?edit=12&search=linked.user%40example.com");
    listUsersMock.mockResolvedValue({
      items: [
        {
          id: 12,
          email: "linked.user@example.com",
          role: "ui_user",
          organization_id: 7,
          organization_name: "Acme",
        },
      ],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();

    const metadata = await waitFor(() => {
      const dl = document.querySelector("dl");
      if (!dl) throw new Error("editor metadata not rendered yet");
      return dl;
    }, { timeout: 5_000 });
    expect(metadata).toBeInTheDocument();
    expect(
      await screen.findByRole("heading", { name: "Edit user" }, { timeout: 5_000 }),
    ).toBeInTheDocument();
    expect(within(metadata as HTMLElement).getByText("Organization")).toBeInTheDocument();
    expect(within(metadata as HTMLElement).getByText("Acme")).toBeInTheDocument();
  });

  it("distinguishes an empty search result from an empty user list", async () => {
    listUsersMock
      .mockResolvedValueOnce({
        items: [
          {
            id: 12,
            email: "responsive.user@example.com",
            full_name: "Responsive User",
            role: "ui_user",
            last_login_at: null,
          },
        ],
        total: 1,
        page: 1,
        page_size: 25,
        has_next: false,
      })
      .mockResolvedValue({
        items: [],
        total: 0,
        page: 1,
        page_size: 25,
        has_next: false,
      });

    renderPage();

    fireEvent.change(await screen.findByLabelText("Search"), {
      target: { value: "missing" },
    });

    expect(await screen.findByText("No users match this search.")).toBeInTheDocument();
    expect(screen.queryByText("No users.")).not.toBeInTheDocument();
  });

  it("clears a failed creation error when the create workflow is cancelled", async () => {
    createUserMock.mockRejectedValue(new Error("Password must be at least 12 characters long"));

    renderPage();

    await openCreateUser();
    fireEvent.change(screen.getByLabelText("Email"), {
      target: { value: "candidate@example.com" },
    });
    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: "short" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create" }));

    const alerts = await screen.findAllByRole("alert");
    expect(alerts[0]).toHaveTextContent("Password must be at least 12 characters long");

    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    expect(screen.getByRole("heading", { name: "UI Users" })).toBeInTheDocument();
    expect(screen.queryAllByRole("alert")).toHaveLength(0);
  });

  it("keeps Portal roles editable from Admin when the local Portal surface is disabled", async () => {
    generalSettingsState.portal_enabled = true;
    listUsersMock.mockResolvedValue({
      items: [
        {
          id: 12,
          email: "assoc.summary@example.com",
          role: "ui_user",
          account_links: [{ account_id: 1, manager_role: null, portal_role: "portal_manager", allow_manager_browser_data_access: false }],
          effective_access: {
            can_access_ceph_admin: false,
            can_access_storage_ops: false,
            can_create_manual_private_connections: false,
            has_owned_private_connections: false,
            manager_tool_access: {
              bucket_compare: false,
              bucket_integrity_check: false,
              bucket_migration: false,
              bucket_purge: false,
              feature_rules: false,
            },
            browser_advanced_features_enabled: false,
            account_links: [{
              account_id: 1,
              manager_role: null,
              portal_role: "portal_manager",
              allow_manager_browser_data_access: false,
              provenance: {
                direct_manager_role: null,
                direct_portal_role: "portal_manager",
                direct_determines_effective_manager_role: false,
                direct_determines_effective_portal_role: true,
                groups: [],
              },
            }],
            account_associations: [{
              account_id: 1,
              name: "acc-1",
              manager_role: null,
              portal_role: "portal_manager",
              allow_manager_browser_data_access: false,
              browser_mode: null,
            }],
            s3_user_associations: [],
            s3_connection_associations: [],
          },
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
      "Linked associations (1)\nRGW account: acc-1 — Roles: Portal manager",
    );

    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getByRole("tab", { name: "Resource access" }));

    expect(screen.getByRole("columnheader", { name: "Manager" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Portal" })).toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: "Access roles" })).not.toBeInTheDocument();

    const managerRoleSelect = screen.getByRole<HTMLSelectElement>("combobox", {
      name: "Manager role for acc-1",
    });
    expect(managerRoleSelect).toHaveValue("");
    expect(managerRoleSelect).toBeEnabled();
    const portalRoleSelect = screen.getByRole<HTMLSelectElement>("combobox", {
      name: "Portal role for acc-1",
    });
    expect(portalRoleSelect).toHaveValue("portal_manager");
    expect(portalRoleSelect).toBeEnabled();

    fireEvent.click(screen.getByRole("tab", { name: "Profile and preferences" }));
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "assoc.updated@example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(updateUserMock).toHaveBeenCalledWith(
        12,
        expect.objectContaining({
          account_links: [
            {
              account_id: 1,
              allow_manager_browser_data_access: false,
              manager_role: null,
              portal_role: "portal_manager",
            },
          ],
        })
      );
    });
    expect(assignUserToS3AccountMock).not.toHaveBeenCalled();
  });

  it("allows editing a Manager link and its advanced data access setting", async () => {
    generalSettingsState.portal_enabled = true;
    listUsersMock.mockResolvedValue({
      items: [
        {
          id: 12,
          email: "root.link@example.com",
          role: "ui_user",
          account_links: [
            {
              account_id: 1,
              manager_role: "account_administrator",
              portal_role: null,
              allow_manager_browser_data_access: false,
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
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getByRole("tab", { name: "Resource access" }));

    expect(screen.getByRole("columnheader", { name: "Manager" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Portal" })).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Manager role for acc-1" })).toBeEnabled();
    expect(screen.getByRole("combobox", { name: "Portal role for acc-1" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Remove" })).toBeEnabled();

    fireEvent.click(screen.getByRole("button", { name: "Advanced" }));
    fireEvent.click(screen.getByRole("switch", { name: "Allow Manager Browser data access" }));
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(updateUserMock).toHaveBeenCalledWith(
        12,
        expect.objectContaining({
          account_links: [
            {
              account_id: 1,
              allow_manager_browser_data_access: true,
              manager_role: "account_administrator",
              portal_role: null,
            },
          ],
        })
      );
    });
  });

  it("allows a user association to use Portal access without a Manager role", async () => {
    generalSettingsState.portal_enabled = true;
    listUsersMock.mockResolvedValue({
      items: [
        {
          id: 12,
          email: "empty.link@example.com",
          role: "ui_user",
          account_links: [
            {
              account_id: 1,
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
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getByRole("tab", { name: "Resource access" }));
    const managerRoleSelect = screen.getByRole("combobox", {
      name: "Manager role for acc-1",
    });
    expect(managerRoleSelect).toHaveValue("account_administrator");
    expect(
      within(managerRoleSelect).getByRole("option", { name: "No Manager access" }),
    ).toBeEnabled();
    fireEvent.change(managerRoleSelect, { target: { value: "" } });
    const portalRoleSelect = screen.getByRole("combobox", { name: "Portal role for acc-1" });
    const browserRoleSelect = screen.getByRole("combobox", { name: "Browser access · acc-1" });
    expect(browserRoleSelect).toHaveAttribute("aria-invalid", "true");
    expect(browserRoleSelect).toHaveAttribute("aria-describedby", screen.getByText("Choose at least one role for this association.").id);
    fireEvent.change(portalRoleSelect, { target: { value: "portal_user" } });
    expect(browserRoleSelect).not.toHaveAttribute("aria-invalid", "true");
    expect(browserRoleSelect).not.toHaveAttribute("aria-describedby");
    expect(managerRoleSelect).toHaveValue("");
    expect(portalRoleSelect).toHaveValue("portal_user");
  });

  it("imports an LDAP directory entry without a local password", async () => {
    searchLdapUsersMock.mockResolvedValue({
      items: [
        {
          selection_token: "selection-ldap-alice",
          provider_id: "corp",
          email: "alice@example.com",
          full_name: "Alice Directory",
          directory_dn: "uid=alice,ou=people,dc=example,dc=com",
          identity_state: "available",
          linked_user: null,
          email_match_user: null,
        },
      ],
      truncated: false,
    });

    renderPage();
    await openCreateUser();
    await waitFor(() => expect(fetchLdapProvidersMock).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByRole("radio", { name: /LDAP directory/ }));
    expect(screen.getByRole("combobox", { name: "LDAP provider" })).toHaveValue("corp");
    expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Directory search"), { target: { value: "alice" } });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));

    await waitFor(() => {
      expect(searchLdapUsersMock).toHaveBeenCalledWith("corp", "alice");
    });
    fireEvent.click(await screen.findByRole("button", { name: "Use this entry" }));

    expect(screen.getByLabelText("Email")).toHaveValue("alice@example.com");
    expect(screen.getByLabelText("Full name")).toHaveValue("Alice Directory");
    fireEvent.click(screen.getByRole("button", { name: "Create" }));

    await waitFor(() => expect(importLdapUserMock).toHaveBeenCalledTimes(1));
    expect(importLdapUserMock).toHaveBeenCalledWith({
      selection_token: "selection-ldap-alice",
      action: "create",
      create: expect.objectContaining({
        email: "alice@example.com",
        full_name: "Alice Directory",
        role: "ui_user",
        account_links: [],
        s3_user_links: [],
        s3_connection_ids: [],
      }),
    });
    expect(createUserMock).not.toHaveBeenCalled();
    expect(updateUserMock).not.toHaveBeenCalled();
  });

  it("links an LDAP identity to an existing UI user only after the explicit link action", async () => {
    searchLdapUsersMock.mockResolvedValue({
      items: [
        {
          selection_token: "selection-ldap-existing",
          provider_id: "corp",
          email: "existing@example.com",
          full_name: "Existing Directory User",
          directory_dn: "uid=existing,ou=people,dc=example,dc=com",
          identity_state: "available",
          linked_user: null,
          email_match_user: {
            id: 12,
            email: "existing@example.com",
            full_name: "Existing UI User",
            role: "ui_user",
          },
        },
      ],
      truncated: false,
    });

    renderPage();
    await openCreateUser();
    fireEvent.click(screen.getByRole("radio", { name: /LDAP directory/ }));
    await waitFor(() => {
      expect(screen.getByRole("combobox", { name: "LDAP provider" })).toHaveValue("corp");
    });
    fireEvent.change(screen.getByLabelText("Directory search"), { target: { value: "existing" } });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));

    expect(await screen.findByText(/already has email existing@example.com/)).toBeInTheDocument();
    expect(importLdapUserMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Link existing user" }));

    await waitFor(() => {
      expect(importLdapUserMock).toHaveBeenCalledWith({
        selection_token: "selection-ldap-existing",
        action: "link",
        target_user_id: 12,
      });
    });
    expect(createUserMock).not.toHaveBeenCalled();
  });

  it("keeps associations when switching General/Resource access and submits linked payload", async () => {
    generalSettingsState.portal_enabled = true;
    renderPage();

    await openCreateUser();
    expect(
      screen.getByText("Configure identity, workspace access, groups, and storage associations for this UI user.")
    ).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "jane@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret-123" } });

    fireEvent.click(screen.getByRole("tab", { name: "Resource access" }));

    fireEvent.click(screen.getByRole("button", { name: "Add RGW Accounts" }));
    const managerRoleSelect = await screen.findByRole<HTMLSelectElement>("combobox", {
      name: "Manager role for acc-1",
    });
    const portalRoleSelect = await screen.findByRole<HTMLSelectElement>("combobox", {
      name: "Portal role for acc-1",
    });
    const resourceTable = screen.getByRole("columnheader", { name: "Resource" }).closest("table");
    if (!resourceTable) throw new Error("resource access table not found");
    expect(managerRoleSelect.compareDocumentPosition(resourceTable) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(Array.from(managerRoleSelect.options).map((option) => option.value)).toEqual([
      "",
      "account_administrator",
    ]);
    expect(managerRoleSelect).toHaveValue("");
    expect(portalRoleSelect).toHaveValue("");
    expect(portalRoleSelect).toBeEnabled();
    fireEvent.change(managerRoleSelect, { target: { value: "account_administrator" } });
    fireEvent.click(screen.getByRole("checkbox", { name: "acc-1" }));
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));

    fireEvent.click(screen.getByRole("button", { name: "Add RGW Users" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: "s3-user-1" }));
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));

    fireEvent.click(screen.getByRole("button", { name: "Add S3 Connections" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: "conn-1" }));
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));

    fireEvent.click(screen.getByRole("tab", { name: "General" }));
    fireEvent.click(screen.getByRole("tab", { name: "Resource access" }));

    expect(screen.getByText("acc-1")).toBeInTheDocument();
    expect(screen.getByText("s3-user-1")).toBeInTheDocument();
    expect(screen.getByText("conn-1")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Create" }));

    await waitFor(() => {
      expect(createUserMock).toHaveBeenCalledTimes(1);
    });

    expect(createUserMock).toHaveBeenCalledWith(
      expect.objectContaining({
        account_links: [
          {
            account_id: 1,
            allow_manager_browser_data_access: false,
            manager_role: "account_administrator",
            portal_role: null,
          },
        ],
        s3_user_links: [
          {
            s3_user_id: 11,
            manager_access: true,
            allow_manager_browser_data_access: false,
          },
        ],
        s3_connection_ids: [21],
      })
    );
    expect(updateUserMock).not.toHaveBeenCalled();
  }, 10_000);

  it("retries the single create request after user creation step-up", async () => {
    generalSettingsState.portal_enabled = true;
    createUserMock
      .mockRejectedValueOnce(recentWebAuthnRequiredError())
      .mockResolvedValueOnce({ id: 100 });
    renderPage();

    await openCreateUser();
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "step-up@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret-123456" } });
    fireEvent.click(screen.getByRole("tab", { name: "Resource access" }));
    fireEvent.click(screen.getByRole("button", { name: "Add RGW Accounts" }));
    fireEvent.change(await screen.findByRole("combobox", { name: "Portal role for acc-1" }), {
      target: { value: "portal_user" },
    });
    fireEvent.click(await screen.findByRole("checkbox", { name: "acc-1" }));
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));
    fireEvent.click(screen.getByRole("button", { name: "Create" }));

    const verificationDialog = await screen.findByRole("dialog", { name: "Verify with passkey" });
    expect(screen.getByRole("heading", { name: "Create user" })).toBeInTheDocument();
    expect(screen.getByText("acc-1")).toBeInTheDocument();
    fireEvent.click(within(verificationDialog).getByRole("button", { name: "Verify with passkey" }));

    await waitFor(() => expect(createUserMock).toHaveBeenCalledTimes(2));
    expect(createUserMock).toHaveBeenNthCalledWith(2, expect.objectContaining({
      account_links: [expect.objectContaining({ account_id: 1 })],
    }));
    expect(updateUserMock).not.toHaveBeenCalled();
  }, 10_000);

  it("does not retry account option loading in a loop after an explicit load failure", async () => {
    const consoleErrorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    listS3AccountsMock.mockRejectedValue(new Error("backend down"));

    renderPage();
    expect(listS3AccountsMock).not.toHaveBeenCalled();

    await openCreateUser();
    fireEvent.click(screen.getByRole("tab", { name: "Resource access" }));
    fireEvent.click(screen.getByRole("button", { name: "Add RGW Accounts" }));

    await waitFor(() => {
      expect(listS3AccountsMock).toHaveBeenCalledTimes(1);
    });

    await new Promise((resolve) => window.setTimeout(resolve, 50));

    expect(listS3AccountsMock).toHaveBeenCalledTimes(1);

    consoleErrorSpy.mockRestore();
  });

  it("retries account option loading only on explicit Add actions after a failure", async () => {
    const consoleErrorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    listS3AccountsMock.mockRejectedValue(new Error("backend down"));

    renderPage();
    expect(listS3AccountsMock).not.toHaveBeenCalled();

    await openCreateUser();
    fireEvent.click(screen.getByRole("tab", { name: "Resource access" }));
    fireEvent.click(screen.getByRole("button", { name: "Add RGW Accounts" }));

    await waitFor(() => {
      expect(listS3AccountsMock).toHaveBeenCalledTimes(1);
    });

    fireEvent.click(screen.getByRole("button", { name: "Add RGW Users" }));

    await waitFor(() => {
      expect(listS3UsersMock).toHaveBeenCalledTimes(1);
    });

    fireEvent.click(screen.getByRole("button", { name: "Add RGW Accounts" }));

    await waitFor(() => {
      expect(listS3AccountsMock).toHaveBeenCalledTimes(2);
    });

    await new Promise((resolve) => window.setTimeout(resolve, 50));

    expect(listS3AccountsMock).toHaveBeenCalledTimes(2);

    consoleErrorSpy.mockRestore();
  });

  it("returns to General when required fields are missing and submit is triggered from Resource access", async () => {
    renderPage();

    await openCreateUser();
    fireEvent.click(screen.getByRole("tab", { name: "Resource access" }));
    fireEvent.click(screen.getByRole("button", { name: "Create" }));

    expect(await screen.findByText("Email is required.")).toBeInTheDocument();
    expect(screen.getByText("Password is required.")).toBeInTheDocument();
    expect(screen.getByLabelText("Email")).toBeInTheDocument();
  });

  it("shows Platform access and keeps platform permissions out of General in create modal", async () => {
    renderPage();

    await openCreateUser();
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
      "General",
      "Groups",
      "Resource access",
      "Platform access",
    ]);
    expect(screen.getByRole("tab", { name: "General" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Resource access" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Platform access" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Workspaces" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Connections" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Browser" })).not.toBeInTheDocument();
    expect(screen.queryByText("Ceph Admin access")).not.toBeInTheDocument();
    expect(screen.queryByText("Storage Ops access")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Platform access" }));
    expect(screen.getByText("Mass management workspaces")).toBeInTheDocument();
    expect(screen.getByText("Ceph Admin access")).toBeInTheDocument();
    expect(screen.getByText("Storage Ops access")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Connections" })).toBeInTheDocument();
    expect(screen.getByRole("switch", { name: "Allow manual private connection creation" })).toBeInTheDocument();
  });

  it("shows Groups tab in create modal and sends group_ids in create payload", async () => {
    renderPage();

    await openCreateUser();
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "grouped@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret-123" } });

    fireEvent.click(screen.getByRole("tab", { name: "Groups" }));
    fireEvent.click(screen.getByRole("button", { name: "Add UI groups" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: /storage-operators/i }));
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));
    fireEvent.click(screen.getByRole("button", { name: "Create" }));

    await waitFor(() => {
      expect(createUserMock).toHaveBeenCalled();
    });
    expect(createUserMock).toHaveBeenCalledWith(
      expect.objectContaining({
        group_ids: [31],
      })
    );
  });

  it("shows Groups tab in edit modal and sends updated group_ids", async () => {
    listUsersMock.mockResolvedValue({
      items: [
        {
          id: 12,
          email: "edit.groups@example.com",
          role: "ui_user",
          account_links: [],
          group_details: [{ id: 31, name: "storage-operators" }],
        },
      ],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getByRole("tab", { name: "Groups" }));

    expect(await screen.findByText("storage-operators")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Add UI groups" }));
    fireEvent.click(screen.getByRole("checkbox", { name: /portal-readers/i }));
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(updateUserMock).toHaveBeenCalled();
    });
    expect(updateUserMock).toHaveBeenCalledWith(
      12,
      expect.objectContaining({
        group_ids: [31, 32],
      })
    );
  });

  it("shows Platform access and keeps platform permissions out of General in edit modal", async () => {
    listUsersMock.mockResolvedValue({
      items: [
        {
          id: 9,
          email: "edit.access@example.com",
          role: "ui_admin",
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

    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
      "Profile and preferences",
      "Security",
      "Groups",
      "Resource access",
      "Platform access",
    ]);
    expect(screen.getByRole("tab", { name: "Profile and preferences" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Resource access" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Platform access" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Workspaces" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Connections" })).not.toBeInTheDocument();
    expect(screen.queryByText("Ceph Admin access")).not.toBeInTheDocument();
    expect(screen.queryByText("Storage Ops access")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Platform access" }));
    expect(screen.getByText("Mass management workspaces")).toBeInTheDocument();
    expect(screen.getByText("Ceph Admin access")).toBeInTheDocument();
    expect(screen.getByText("Storage Ops access")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Connections" })).toBeInTheDocument();
  });

  it("links the UI user listing to its filtered access review", async () => {
    listUsersMock.mockResolvedValue({
      items: [{ id: 9, email: "audit.user@example.com", full_name: "Audit User", role: "ui_user", account_links: [] }],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    render(<MemoryRouter><UsersPage /></MemoryRouter>);
    expect(await screen.findByRole("link", { name: "Review access" })).toHaveAttribute(
      "href",
      "/admin/access-audit?user_id=9",
    );
  });

  it("uses a single Done action for the immediate Authentication workflow", async () => {
    listUsersMock.mockResolvedValue({
      items: [
        {
          id: 9,
          email: "edit.authentication@example.com",
          role: "ui_user",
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
    expect(screen.queryByRole("region", { name: "Email invitation" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Security" }));

    const invitation = within(screen.getByRole("tabpanel", { name: "Security" }))
      .getByRole("region", { name: "Email invitation" });
    expect(invitation).toHaveTextContent("No email invitation for this account.");
    expect(within(invitation).queryByRole("button", { name: "Resend invitation" })).not.toBeInTheDocument();
    expect(screen.getByText("Authentication actions are applied immediately.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Done" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel" })).not.toBeInTheDocument();
    fireEvent.submit(screen.getByRole("form", { name: "Edit UI user" }));
    expect(updateUserMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Start authentication action" }));
    for (const tab of screen.getAllByRole("tab")) expect(tab).toBeDisabled();
    expect(screen.getByRole("button", { name: "Done" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Back to users" })).toBeDisabled();
    // Authentication dialogs remain operable inside the parent form.
    expect(screen.getByRole("button", { name: "Complete authentication action" })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: "Complete authentication action" }));
    expect(screen.getByRole("button", { name: "Done" })).toBeEnabled();
    expect(screen.getByRole("tab", { name: "Profile and preferences" })).toBeEnabled();
  });

  it("groups Connections and Manager in Platform access and submits their permissions", async () => {
    listUsersMock.mockResolvedValue({
      items: [
        {
          id: 10,
          email: "edit.tools@example.com",
          role: "ui_admin",
          can_access_ceph_admin: false,
          can_access_storage_ops: false,
          manager_tool_access: {
            bucket_compare: false,
            bucket_integrity_check: true,
            bucket_migration: true,
            feature_rules: false,
          },
          account_links: [],
        },
      ],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();
    await openCreateUser();
    expect(screen.getByRole("tab", { name: "Platform access" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Connections" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Manager" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Platform access" }));
    const createManagerSection = screen.getByRole("region", { name: "Manager" });
    expect(within(createManagerSection).getByRole("heading", { name: "Manager" })).toBeInTheDocument();
    expect(within(createManagerSection).queryByText("Direct grant")).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Connections" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getByRole("tab", { name: "Platform access" }));
    fireEvent.click(screen.getByRole("switch", { name: "Allow manual private connection creation" }));

    expect(screen.getByRole("heading", { name: "Manager" })).toBeInTheDocument();
    expect(screen.queryByText("Privileged Ceph operations")).not.toBeInTheDocument();
    expect(screen.queryByRole("switch", { name: "Bucket quota management" })).not.toBeInTheDocument();
    expect(screen.queryByRole("switch", { name: "Ceph S3 User keys" })).not.toBeInTheDocument();
    const managerSection = screen.getByRole("region", { name: "Manager" });
    expect(within(managerSection).getByText("Bucket compare")).toBeInTheDocument();
    expect(within(managerSection).getByText("Bucket integrity check")).toBeInTheDocument();
    expect(within(managerSection).getByText("Bucket migration")).toBeInTheDocument();

    const compareToggle = screen.getByRole("switch", { name: /Bucket compare/i });
    expect(compareToggle).not.toBeChecked();
    const migrationRow = screen.getByText("Bucket migration").closest(".settings-item-compact") as HTMLElement;
    const migrationToggle = within(migrationRow).getByRole("switch", { name: /Bucket migration/i });
    expect(migrationToggle).toBeChecked();
    expect(migrationToggle).toBeEnabled();
    expect(within(migrationRow).queryByText("Platform disabled")).not.toBeInTheDocument();

    fireEvent.click(compareToggle);
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(updateUserMock).toHaveBeenCalled();
    });
    expect(updateUserMock).toHaveBeenCalledWith(
      10,
      expect.objectContaining({
        can_create_manual_private_connections: true,
        manager_tool_access: {
          bucket_compare: true,
          bucket_integrity_check: true,
          bucket_migration: true,
          bucket_purge: false,
          feature_rules: false,
        },
      })
    );
  });

  it("does not treat a persisted direct Manager grant as a group grant while editing", async () => {
    listUsersMock.mockResolvedValue({
      items: [
        {
          id: 10,
          email: "direct.tools@example.com",
          role: "ui_user",
          manager_tool_access: {
            bucket_compare: true,
            bucket_integrity_check: false,
            bucket_migration: false,
            bucket_purge: false,
            feature_rules: false,
          },
          effective_access: {
            manager_tool_access: {
              bucket_compare: true,
              bucket_integrity_check: false,
              bucket_migration: false,
              bucket_purge: false,
              feature_rules: false,
            },
            group_manager_tool_access: {
              bucket_compare: false,
              bucket_integrity_check: false,
              bucket_migration: false,
              bucket_purge: false,
              feature_rules: false,
            },
          },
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
    fireEvent.click(screen.getByRole("tab", { name: "Platform access" }));

    const compareRow = screen.getByText("Bucket compare").closest(".settings-item-compact") as HTMLElement;
    expect(within(compareRow).getByText("Direct")).toBeInTheDocument();

    fireEvent.click(within(compareRow).getByRole("switch", { name: "Bucket compare" }));

    expect(within(compareRow).getByText("Disabled")).toBeInTheDocument();
    expect(within(compareRow).getByText("No grant")).toBeInTheDocument();
    expect(within(compareRow).queryByText("Group")).not.toBeInTheDocument();
  });

  it("shows group provenance for every non-Manager Platform access permission", async () => {
    listUsersMock.mockResolvedValue({
      items: [
        {
          id: 10,
          email: "group.platform.access@example.com",
          role: "ui_admin",
          effective_access: {
            group_can_access_ceph_admin: true,
            group_can_access_storage_ops: true,
            group_can_create_manual_private_connections: true,
            group_allow_multisite_endpoint_switching: true,
            group_browser_advanced_features_enabled: true,
          },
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
    fireEvent.click(screen.getByRole("tab", { name: "Platform access" }));

    for (const title of [
      "Ceph Admin access",
      "Storage Ops access",
      "Switch RGW multisite endpoints",
      "Advanced features",
      "Create manual private connections",
    ]) {
      const row = screen.getByText(title).closest(".settings-item-compact") as HTMLElement;
      expect(within(row).getByText("Enabled")).toBeInTheDocument();
      expect(within(row).getByText("Group")).toBeInTheDocument();
      expect(within(row).getByText("Direct grant")).toBeInTheDocument();
    }
  });

  it("reveals a group grant when a direct Storage Ops grant is turned off", async () => {
    listUsersMock.mockResolvedValue({
      items: [
        {
          id: 10,
          email: "direct-and-group@example.com",
          role: "ui_admin",
          can_access_storage_ops: true,
          effective_access: {
            can_access_storage_ops: true,
            group_can_access_storage_ops: true,
          },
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
    fireEvent.click(screen.getByRole("tab", { name: "Platform access" }));

    const row = screen.getByText("Storage Ops access").closest(".settings-item-compact") as HTMLElement;
    expect(within(row).getByText("Direct")).toBeInTheDocument();

    fireEvent.click(within(row).getByRole("switch", { name: "Allow access to /storage-ops" }));

    expect(within(row).getByText("Group")).toBeInTheDocument();
  });


  it("keeps role access note hidden by default in create modal and shows it on help button click", async () => {
    renderPage();

    await openCreateUser();

    expect(screen.queryByText("Role access summary")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Explain role access levels" }));
    expect(screen.getByText("Role access summary")).toBeInTheDocument();
    expect(screen.getByText("No workspace access (profile only)")).toBeInTheDocument();
    expect(screen.getByText("Non-admin workspaces only")).toBeInTheDocument();
    expect(screen.getByText("User access + /admin")).toBeInTheDocument();
    expect(screen.getByText("Admin access + /admin settings")).toBeInTheDocument();
    expect(screen.getByText("Ceph Admin and Storage Ops also require dedicated access flags.")).toBeInTheDocument();
  });

  it("keeps role access note hidden by default in edit modal and shows it on help button click", async () => {
    listUsersMock.mockResolvedValue({
      items: [
        {
          id: 7,
          email: "edit.user@example.com",
          role: "ui_user",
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

    expect(screen.queryByText("Role access summary")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Explain role access levels" }));
    expect(screen.getByText("Role access summary")).toBeInTheDocument();
    expect(screen.getByText("No workspace access (profile only)")).toBeInTheDocument();
    expect(screen.getByText("Non-admin workspaces only")).toBeInTheDocument();
    expect(screen.getByText("User access + /admin")).toBeInTheDocument();
    expect(screen.getByText("Admin access + /admin settings")).toBeInTheDocument();
    expect(screen.getByText("Ceph Admin and Storage Ops also require dedicated access flags.")).toBeInTheDocument();
  });

  it("shows Storage Ops access in create modal and sends it in create payload", async () => {
    renderPage();

    await openCreateUser();

    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "ops@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret-123" } });
    fireEvent.click(screen.getByRole("tab", { name: "Platform access" }));
    expect(screen.getByText("Mass management workspaces")).toBeInTheDocument();
    expect(screen.getByText("Storage Ops access")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Storage Ops access: information" }));
    expect(screen.getByRole("tooltip")).toHaveTextContent(
      "Allow access to /storage-ops for User, Admin, and Superadmin UI roles.",
    );
    expect(screen.queryByText(/Superadmin role updates require Superadmin/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("switch", { name: "Allow access to /storage-ops" }));
    fireEvent.click(screen.getByRole("button", { name: "Create" }));

    await waitFor(() => {
      expect(createUserMock).toHaveBeenCalled();
    });
    expect(createUserMock).toHaveBeenCalledWith(
      expect.objectContaining({
        can_access_storage_ops: true,
      })
    );
  });

  it("shows Browser options in create modal and sends advanced Browser access", async () => {
    renderPage();

    await openCreateUser();
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "browser@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret-123" } });

    fireEvent.click(screen.getByRole("tab", { name: "Platform access" }));
    expect(screen.getByText("Browser options.")).toBeInTheDocument();
    const advancedToggle = screen.getByRole("switch", { name: "Enable advanced features" });
    expect(advancedToggle).not.toBeChecked();
    fireEvent.click(advancedToggle);
    fireEvent.click(screen.getByRole("button", { name: "Create" }));

    await waitFor(() => {
      expect(createUserMock).toHaveBeenCalled();
    });
    expect(createUserMock).toHaveBeenCalledWith(
      expect.objectContaining({
        browser_advanced_features_enabled: true,
      })
    );
  });

  it("allows choosing Manager and Portal roles independently while linking an account", async () => {
    generalSettingsState.portal_enabled = true;
    renderPage();

    await openCreateUser();
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "pm@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret-123" } });
    fireEvent.click(screen.getByRole("tab", { name: "Resource access" }));

    fireEvent.click(screen.getByRole("button", { name: "Add RGW Accounts" }));
    const accountCheckbox = await screen.findByRole("checkbox", { name: "acc-1" });
    const accountRow = accountCheckbox.closest("tr");
    if (!accountRow) {
      throw new Error("Account row not found");
    }
    const managerRoleSelect = within(accountRow).getByRole<HTMLSelectElement>("combobox", {
      name: "Manager role for acc-1",
    });
    const portalRoleSelect = within(accountRow).getByRole<HTMLSelectElement>("combobox", {
      name: "Portal role for acc-1",
    });
    expect(Array.from(managerRoleSelect.options).map((option) => option.value)).toEqual([
      "",
      "account_administrator",
    ]);
    expect(Array.from(portalRoleSelect.options).map((option) => option.value)).toEqual([
      "",
      "portal_user",
      "portal_manager",
    ]);
    expect(managerRoleSelect).toHaveValue("");
    expect(portalRoleSelect).toHaveValue("");
    expect(
      within(accountRow).queryByText("Choose at least one role for this association."),
    ).not.toBeInTheDocument();
    fireEvent.click(accountCheckbox);
    expect(
      within(accountRow).getByText("Choose at least one role for this association."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add selected" })).toBeDisabled();
    fireEvent.change(managerRoleSelect, {
      target: { value: "account_administrator" },
    });
    fireEvent.change(portalRoleSelect, {
      target: { value: "portal_manager" },
    });
    expect(
      within(accountRow).queryByText("Choose at least one role for this association."),
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));

    fireEvent.click(screen.getByRole("button", { name: "Create" }));

    await waitFor(() => {
      expect(createUserMock).toHaveBeenCalledWith(
        expect.objectContaining({
          account_links: [
            {
              account_id: 1,
              allow_manager_browser_data_access: false,
              manager_role: "account_administrator",
              portal_role: "portal_manager",
            },
          ],
        })
      );
    });
    expect(updateUserMock).not.toHaveBeenCalled();
  });
  it.each([false, true])("freezes the user draft during save and retains it after failure (edit=%s)", async (editing) => {
    const user = { id: 12, email: "draft@example.com", role: "ui_user", account_links: [] };
    listUsersMock.mockResolvedValue({ items: [user], total: 1, page: 1, page_size: 25, has_next: false });
    const save = editing ? updateUserMock : createUserMock;
    let rejectSave!: (error: Error) => void;
    save.mockImplementationOnce(() => new Promise((_, reject) => { rejectSave = reject; }));
    renderPage();
    const trigger = await screen.findByRole("button", { name: editing ? "Edit" : "Create user" });
    await act(async () => { fireEvent.click(trigger); });
    const form = screen.getByRole("form", { name: editing ? "Edit UI user" : "Create UI user" });
    fireEvent.change(within(form).getByLabelText("Email"), { target: { value: "retained@example.com" } });
    if (!editing) fireEvent.change(within(form).getByLabelText("Password"), { target: { value: "fixture-password" } });
    fireEvent.submit(form);
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    for (const control of form.querySelectorAll("input,select,button")) expect(control).toBeDisabled();
    expect(screen.getByRole("button", { name: "Back to users" })).toBeDisabled();
    fireEvent.submit(form);
    expect(save).toHaveBeenCalledTimes(1);
    const payload = save.mock.calls[0];
    await act(async () => rejectSave(new Error("Fixture save failed")));
    expect(within(form).getByLabelText("Email")).toHaveValue("retained@example.com");
    expect(within(form).getByLabelText("Email")).toBeEnabled();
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

  it.each([false, true])("returns to the invalid email from another tab (edit=%s)", async (editing) => {
    listUsersMock.mockResolvedValue({ items: [{ id: 12, email: "draft@example.com", role: "ui_user" }], total: 1, page: 1, page_size: 25 });
    renderPage();
    const trigger = await screen.findByRole("button", { name: editing ? "Edit" : "Create user" });
    await act(async () => { fireEvent.click(trigger); });
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "invalid-email" } });
    if (!editing) fireEvent.change(screen.getByLabelText("Password"), { target: { value: "fixture-password" } });
    fireEvent.click(screen.getByRole("tab", { name: "Platform access" }));
    fireEvent.click(screen.getByRole("button", { name: editing ? "Save" : "Create" }));
    const email = await screen.findByLabelText("Email");
    expect(email).toHaveAttribute("aria-invalid", "true");
    await waitFor(() => expect(email).toHaveFocus());
    expect(createUserMock).not.toHaveBeenCalled();
    expect(updateUserMock).not.toHaveBeenCalled();
  });

});

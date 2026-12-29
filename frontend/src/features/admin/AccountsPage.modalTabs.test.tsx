import { DEFAULT_MANAGER_FEATURE_POLICIES, DEFAULT_PROJECT_COLLECTION_POLICIES, DEFAULT_PROJECT_FEATURE_POLICIES } from "../../api/featurePolicies";
import { transferableAbortController } from "node:util";
import { createMemoryRouter, MemoryRouter, RouterProvider } from "react-router-dom";
import userEvent from "@testing-library/user-event";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../../api/client";
import AccountsPage from "./AccountsPage";
import { setSessionUserCache } from "../../utils/workspaces";

const listS3AccountsMock = vi.fn();
const getS3AccountMock = vi.fn();
const updateS3AccountMock = vi.fn();
const createS3AccountMock = vi.fn();
const deleteS3AccountMock = vi.fn();
const importS3AccountsMock = vi.fn();
const fetchAccountPortalSettingsMock = vi.fn();
const updateAccountPortalSettingsMock = vi.fn();

const listStorageEndpointsMock = vi.fn();
const getStorageEndpointMock = vi.fn();

const listUserOptionsMock = vi.fn();
const listGroupOptionsMock = vi.fn();
const listAdminTagDefinitionsMock = vi.fn();
const adminAccountStatsMock = vi.fn();
let portalEnabled = false;
let browserEnabled = false;
let managedTenantCreationEnabled = false;

const makeTag = (id: number, label: string, color_key = "neutral", scope = "standard") => ({
  id,
  label,
  color_key,
  scope,
});

const makeAccountDetail = (overrides: Record<string, unknown> = {}) => ({
  id: 1,
  name: "acc-1",
  description: null,
  tags: [makeTag(501, "gold", "amber")],
  rgw_account_id: "RGW000000000000001",
  rgw_tenant: "",
  email: null,
  used_bytes: null,
  used_objects: null,
  storage_endpoint_id: 10,
  storage_endpoint_name: "ceph-main",
  storage_endpoint_url: "https://ceph.example.test",
  storage_endpoint_is_default: true,
  storage_endpoint_capabilities: { account: true, admin: true, usage: true, metrics: true },
  quota_max_size_bytes: null,
  quota_max_objects: null,
  max_buckets: null,
  max_users: null,
  max_roles: null,
  max_groups: null,
  user_links: [],
  group_links: [],
  bucket_count: null,
  rgw_user_count: null,
  rgw_user_uids: null,
  rgw_topic_count: null,
  rgw_topics: null,
  allow_bucket_quota_management: null,
  allow_access_key_metadata: null,
  allow_access_key_expiration: null,
  allow_activity_history: null,
  allow_rgw_usage_metrics: null,
  allow_cost_estimation: null,
  allow_bucket_usage_stats: null,
  allow_bucket_usage_stats_collection: null,
  allow_multisite_endpoint_switching: null,
  allow_manager_browser_data_access_for_all_admins: null,
  ...overrides,
});

function featureOverrideGroup(name: string) {
  return screen.getByRole("radiogroup", { name });
}

function selectFeatureOverride(name: string, value: "Disabled" | "Enabled") {
  fireEvent.click(within(featureOverrideGroup(name)).getByRole("radio", { name: value }));
}

function expectInheritedFeatureOverride(name: string) {
  expect(within(featureOverrideGroup(name)).getByRole("radio", { name: /^Inherited platform value —/ }))
    .toHaveAttribute("aria-checked", "true");
}

type PortalFeatureSelection = "inherit" | "enabled" | "disabled";

const portalFeatureLabel = (value: PortalFeatureSelection) =>
  value === "inherit" ? /^Platform value/ : value === "enabled" ? /^Enabled$/ : /^Disabled$/;

async function selectPortalFeature(name: string, value: PortalFeatureSelection) {
  const group = await screen.findByRole("radiogroup", { name });
  fireEvent.click(within(group).getByRole("radio", { name: portalFeatureLabel(value) }));
}

function expectPortalFeature(name: string, value: PortalFeatureSelection) {
  const group = screen.getByRole("radiogroup", { name });
  expect(within(group).getByRole("radio", { name: portalFeatureLabel(value) }))
    .toHaveAttribute("aria-checked", "true");
}

const makePortalAccountSettings = (overrides?: Record<string, unknown>) => ({
  effective: {
    allow_private_storage_space_create: true,
    allow_portal_named_bucket_create: false,
    allow_portal_user_access_key_create: true,
    allow_portal_user_external_sharing: false,
    server_access_logging_enabled: true,
    server_access_log_retention_days: 30,
    storage_space_version_cleanup_enabled: true,
    max_portal_user_access_keys: 2,
    bucket_defaults: {
      versioning: false,
      enable_cors: false,
      enable_lifecycle: false,
      noncurrent_version_expiration_days: 90,
      cors_allowed_origins: ["https://portal.example.test"],
    },
  },
  feature_states: {},
  admin_override: {},
  delegated_to_portal_managers: false,
  portal_collaborator_role_management_delegated: false,
  portal_collaborator_addition_delegated: false,
  ...overrides,
});

vi.mock("./useAdminAccountStats", () => ({
  useAdminAccountStats: (...args: unknown[]) => adminAccountStatsMock(...args),
}));

vi.mock("../../api/accounts", () => ({
  listS3Accounts: (params?: unknown) => listS3AccountsMock(params),
  getS3Account: (accountId: number, options?: unknown) => getS3AccountMock(accountId, options),
  updateS3Account: (accountId: number, payload: unknown) => updateS3AccountMock(accountId, payload),
  createS3Account: (payload: unknown) => createS3AccountMock(payload),
  deleteS3Account: (accountId: number, options?: unknown) => deleteS3AccountMock(accountId, options),
  importS3Accounts: (payload: unknown) => importS3AccountsMock(payload),
  fetchAccountPortalSettings: (accountId: number) => fetchAccountPortalSettingsMock(accountId),
  updateAccountPortalSettings: (accountId: number, payload: unknown) =>
    updateAccountPortalSettingsMock(accountId, payload),
}));

vi.mock("../../components/GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({
    generalSettings: {
      portal_enabled: portalEnabled,
      browser_enabled: browserEnabled,
      browser_root_enabled: browserEnabled,
      managed_rgw_accounts_enabled: true,
      allow_managed_rgw_tenant_creation: managedTenantCreationEnabled,
      project_feature_policies: DEFAULT_PROJECT_FEATURE_POLICIES,
      project_collection_policies: DEFAULT_PROJECT_COLLECTION_POLICIES,
      manager_feature_policies: {
        ...DEFAULT_MANAGER_FEATURE_POLICIES,
        bucket_quota_management: "targeted",
        manager_browser_data_access: "targeted",
      },
    },
    loading: false,
    refresh: vi.fn(),
    setGeneralSettings: vi.fn(),
  }),
}));

vi.mock("../../api/storageEndpoints", () => ({
  listStorageEndpoints: () => listStorageEndpointsMock(),
  getStorageEndpoint: (endpointId: number, options?: unknown) => getStorageEndpointMock(endpointId, options),
}));

vi.mock("../../api/users", () => ({
  listUserOptions: (params?: unknown) => listUserOptionsMock(params),
}));

vi.mock("../../api/groups", () => ({
  listGroupOptions: (params?: unknown) => listGroupOptionsMock(params),
}));

vi.mock("../../api/tags", () => ({
  listAdminTagDefinitions: (domain: unknown) => listAdminTagDefinitionsMock(domain),
  listPrivateConnectionTagDefinitions: vi.fn(),
}));

function renderPage() {
  return render(<MemoryRouter><AccountsPage /></MemoryRouter>);
}

describe("AccountsPage modal tabs", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.stubGlobal("AbortController", function () { return transferableAbortController(); });

    portalEnabled = false;
    browserEnabled = false;
    managedTenantCreationEnabled = false;
    adminAccountStatsMock.mockReturnValue({ stats: null, loading: false, error: null, reload: vi.fn() });
    setSessionUserCache({ id: 1, role: "ui_superadmin" });
    listS3AccountsMock.mockResolvedValue({
      items: [
        {
          id: 1,
          name: "acc-1",
          description: null,
          tags: [makeTag(501, "gold", "amber")],
          rgw_account_id: "RGW000000000000001",
          storage_endpoint_id: 10,
          storage_endpoint_name: "ceph-main",
          storage_endpoint_url: "https://ceph.example.test",
          user_links: [],
          group_links: [],
        },
      ],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    listStorageEndpointsMock.mockResolvedValue([
      {
        id: 10,
        name: "ceph-main",
        provider: "ceph",
        is_default: true,
        capabilities: {
          account: true,
          admin: true,
          usage: true,
          metrics: true,
        },
      },
    ]);

    getStorageEndpointMock.mockResolvedValue({
      id: 10,
      name: "ceph-main",
      provider: "ceph",
      is_default: true,
      capabilities: {
        account: true,
        admin: true,
        usage: true,
        metrics: true,
      },
      admin_ops_permissions: {
        buckets_write: true,
        accounts_write: true,
      },
    });

    listUserOptionsMock.mockResolvedValue({
      items: [
        { id: 7, email: "ui7@example.com" },
        { id: 8, email: "ui8@example.com" },
      ],
      total: 2,
      page: 1,
      page_size: 10,
      has_next: false,
    });
    listGroupOptionsMock.mockResolvedValue({
      items: [
        { id: 31, name: "Research Group" },
        { id: 32, name: "Archive Group" },
      ],
      total: 2,
      page: 1,
      page_size: 10,
      has_next: false,
    });
    listAdminTagDefinitionsMock.mockResolvedValue([makeTag(501, "gold", "amber"), makeTag(502, "prod")]);

    getS3AccountMock.mockResolvedValue(makeAccountDetail());
    updateS3AccountMock.mockResolvedValue(makeAccountDetail());
    createS3AccountMock.mockResolvedValue(undefined);
    deleteS3AccountMock.mockResolvedValue(undefined);
    importS3AccountsMock.mockResolvedValue([]);
    fetchAccountPortalSettingsMock.mockResolvedValue(makePortalAccountSettings());
    updateAccountPortalSettingsMock.mockResolvedValue(makePortalAccountSettings());
  });

  afterEach(() => { vi.unstubAllGlobals(); setSessionUserCache(null); });

  it("shows the compact empty state when no RGW accounts exist", async () => {
    listS3AccountsMock.mockResolvedValueOnce({
      items: [],
      total: 0,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();

    expect(await screen.findByText("No accounts.")).toBeInTheDocument();
    expect(screen.queryByText("No accounts yet.")).not.toBeInTheDocument();
  });

  it("classifies account-list authorization failures by HTTP status", async () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);
    listS3AccountsMock.mockRejectedValueOnce(new ApiError("Request failed", {
      response: {
        status: 403,
        data: { detail: "Policy rejected request" },
        headers: {},
      },
    }));

    renderPage();

    expect(await screen.findByRole("alert")).toHaveTextContent("Access restricted to administrators.");
    consoleError.mockRestore();
  });

  it("does not infer account-list authorization from error wording", async () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);
    listS3AccountsMock.mockRejectedValueOnce(new ApiError("Request failed", {
      response: {
        status: 500,
        data: { detail: "Not authorized" },
        headers: {},
      },
    }));

    renderPage();

    expect(await screen.findByRole("alert")).toHaveTextContent("Unable to load accounts.");
    consoleError.mockRestore();
  });

  it("shows a tenant qualifier beside the account name only for non-default tenants", async () => {
    listS3AccountsMock.mockResolvedValueOnce({
      items: [
        {
          id: 1,
          name: "default-account",
          tags: [],
          rgw_account_id: "RGW000000000000001",
          rgw_tenant: "",
          storage_endpoint_id: 10,
          storage_endpoint_name: "ceph-main",
          storage_endpoint_url: "https://ceph.example.test",
          user_links: [],
          group_links: [],
        },
        {
          id: 2,
          name: "tenant-account",
          tags: [],
          rgw_account_id: "RGW000000000000002",
          rgw_tenant: "customer01",
          storage_endpoint_id: 10,
          storage_endpoint_name: "ceph-main",
          storage_endpoint_url: "https://ceph.example.test",
          user_links: [],
          group_links: [],
        },
      ],
      total: 2,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();

    const table = await screen.findByRole("table");
    expect(within(table).queryByRole("columnheader", { name: "Ceph tenant" })).not.toBeInTheDocument();
    expect(within(table).queryByText("(Default)")).not.toBeInTheDocument();
    const tenantLabel = within(table).getByText("(customer01)");
    expect(tenantLabel).toHaveClass("ui-caption");
    expect(tenantLabel.closest("td")).toContainElement(within(table).getByText("tenant-account"));
  });

  it("renders a truncated description line only when an account has a description", async () => {
    listS3AccountsMock.mockResolvedValueOnce({
      items: [
        {
          ...makeAccountDetail({ id: 1, name: "described-account" }),
          description: "Primary analytics account",
        },
        {
          ...makeAccountDetail({ id: 2, name: "plain-account", rgw_account_id: "RGW000000000000002" }),
          description: null,
        },
      ],
      total: 2,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();

    const description = await screen.findByText("Primary analytics account");
    expect(description).toHaveClass("md:truncate", "ui-caption");
    expect(description).toHaveAttribute("title", "Primary analytics account");
    expect(within(description.closest("td") as HTMLElement).getByText("described-account")).toBeInTheDocument();
    const plainCell = screen.getByText("plain-account").closest("td") as HTMLElement;
    expect(plainCell.querySelector(".ui-caption")).toBeNull();
  });

  it("tracks account description edits as dirty and sends the normalized value", async () => {
    getS3AccountMock.mockResolvedValueOnce(makeAccountDetail({ description: "Existing context" }));
    updateS3AccountMock.mockResolvedValueOnce(makeAccountDetail({ description: "Updated context" }));
    renderPage();

    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);

    const description = await screen.findByRole("textbox", { name: "Description" });
    expect(description).toHaveValue("Existing context");
    expect(screen.queryByRole("button", { name: "Save changes" })).not.toBeInTheDocument();

    fireEvent.change(description, { target: { value: "  Updated context  " } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(updateS3AccountMock).toHaveBeenCalledOnce());
    expect(updateS3AccountMock).toHaveBeenCalledWith(
      1,
      expect.objectContaining({ description: "Updated context" }),
    );
  });

  it("keeps usage and quotas in General and exposes account-specific settings separately", async () => {
    const account = await getS3AccountMock();
    getS3AccountMock.mockResolvedValue({ ...account, rgw_tenant: "customer01", quota_max_size_bytes: 2 * 1024 ** 3, quota_max_objects: 200 });
    adminAccountStatsMock.mockReturnValue({
      stats: {
        total_bytes: 1024 ** 3,
        total_objects: 50,
        bucket_overview: {
          bucket_count: 4,
          non_empty_buckets: 3,
          empty_buckets: 1,
          avg_bucket_size_bytes: 256 * 1024 ** 2,
          avg_objects_per_bucket: 12.5,
        },
      },
      loading: false,
      error: null,
      reload: vi.fn(),
    });
    renderPage();

    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);

    const generalPanel = await screen.findByRole("tabpanel", { name: "General" });
    expect(
      screen.getByText("Manage quotas, usage, UI associations, Manager features, and Portal overrides for this account.")
    ).toBeInTheDocument();
    expect(within(generalPanel).getByRole("heading", { name: "Account details" })).toBeInTheDocument();
    expect(screen.getByText("customer01")).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: /Ceph tenant/ })).not.toBeInTheDocument();
    expect(within(generalPanel).getByRole("meter", { name: "Storage quota usage" })).toHaveAttribute("aria-valuenow", "50");
    expect(within(generalPanel).getByRole("meter", { name: "Objects quota usage" })).toHaveAttribute("aria-valuenow", "25");
    expect(within(generalPanel).getByText("Active buckets")).toBeInTheDocument();
    expect(within(generalPanel).getByRole("heading", { name: "Quotas" })).toBeInTheDocument();
    expect(within(generalPanel).queryByRole("heading", { name: "Services and monitoring" })).not.toBeInTheDocument();
    const sectionHeadings = within(generalPanel).getAllByRole("heading").map((heading) => heading.textContent);
    expect(sectionHeadings.indexOf("Usage")).toBeLessThan(sectionHeadings.indexOf("Quotas"));
    expect(within(generalPanel).getByLabelText("Storage quota")).toHaveClass("ui-control");
    expect(within(generalPanel).getByLabelText("Storage quota unit")).toHaveClass("ui-control");
    expect(within(generalPanel).getByLabelText("Object quota")).toHaveClass("ui-control");
    expect(within(generalPanel).getByRole("button", { name: "Done" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Save changes" })).not.toBeInTheDocument();
    expect(screen.getAllByText("RGW ID").some((node) => node.tagName === "DT")).toBe(true);

    fireEvent.click(screen.getByRole("tab", { name: "Settings" }));
    const settingsPanel = screen.getByRole("tabpanel", { name: "Settings" });
    const settingsHeadings = within(settingsPanel).getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent);
    expect(settingsHeadings.slice(0, 2)).toEqual(["Services and monitoring", "Limits"]);
    expect(within(settingsPanel).getByLabelText("Max buckets")).toBeInTheDocument();
    expect(within(settingsPanel).getByLabelText("Max users")).toBeInTheDocument();
    expect(within(settingsPanel).getByLabelText("Max roles")).toBeInTheDocument();
    expect(within(settingsPanel).getByLabelText("Max groups")).toBeInTheDocument();
    expect(within(settingsPanel).queryByLabelText(/Max access keys/i)).not.toBeInTheDocument();
  });

  it("shows the organization in the RGW account editor metadata", async () => {
    getS3AccountMock.mockResolvedValueOnce(makeAccountDetail({ organization_id: 7, organization_name: "Acme" }));
    renderPage();

    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);

    const metadata = await waitFor(() => {
      const dl = document.querySelector("dl");
      if (!dl) throw new Error("editor metadata not rendered yet");
      return dl;
    }, { timeout: 5_000 });
    expect(metadata).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Edit acc-1" })).toBeInTheDocument();
    expect(within(metadata as HTMLElement).getByText("Organization")).toBeInTheDocument();
    expect(within(metadata as HTMLElement).getByText("Acme")).toBeInTheDocument();
  });

  it("uses the storage metrics capability to enable account storage statistics", async () => {
    getS3AccountMock.mockResolvedValueOnce(makeAccountDetail({
      storage_endpoint_capabilities: {
        account: true,
        admin: true,
        usage: false,
        metrics: true,
      },
    }));
    renderPage();

    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);

    await waitFor(() => expect(adminAccountStatsMock).toHaveBeenLastCalledWith(1, true));
    expect(screen.queryByText("Storage metrics are not available for this account.")).not.toBeInTheDocument();
  });

  it("disables account storage statistics when storage metrics are disabled", async () => {
    getS3AccountMock.mockResolvedValueOnce(makeAccountDetail({
      storage_endpoint_capabilities: {
        account: true,
        admin: true,
        usage: true,
        metrics: false,
      },
    }));
    renderPage();

    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);

    expect(await screen.findByText("Storage metrics are not available for this account.")).toBeInTheDocument();
    expect(adminAccountStatsMock).toHaveBeenLastCalledWith(1, false);
  });

  it("prefills, updates, and clears account limits from the RGW detail response", async () => {
    getS3AccountMock.mockResolvedValueOnce(makeAccountDetail({
      max_buckets: 100,
      max_users: 20,
      max_roles: 30,
      max_groups: 40,
    }));
    updateS3AccountMock.mockResolvedValueOnce(makeAccountDetail({
      max_buckets: 125,
      max_users: 20,
      max_roles: null,
      max_groups: 40,
    }));

    renderPage();
    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    fireEvent.click(await screen.findByRole("tab", { name: "Settings" }));

    expect(await screen.findByLabelText("Max buckets")).toHaveValue(100);
    expect(screen.getByLabelText("Max users")).toHaveValue(20);
    expect(screen.getByLabelText("Max roles")).toHaveValue(30);
    expect(screen.getByLabelText("Max groups")).toHaveValue(40);

    fireEvent.change(screen.getByLabelText("Max buckets"), { target: { value: "125" } });
    fireEvent.change(screen.getByLabelText("Max roles"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(updateS3AccountMock).toHaveBeenCalledOnce());
    expect(updateS3AccountMock).toHaveBeenCalledWith(1, expect.objectContaining({
      max_buckets: 125,
      max_roles: null,
    }));
    const payload = updateS3AccountMock.mock.calls[0]?.[1] as Record<string, unknown>;
    expect(payload).not.toHaveProperty("max_users");
    expect(payload).not.toHaveProperty("max_groups");
    expect(screen.getByLabelText("Max buckets")).toHaveValue(125);
    expect(screen.getByLabelText("Max roles")).toHaveValue(null);
  });

  it("switches to Settings and focuses the first invalid account limit", async () => {
    renderPage();
    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    fireEvent.click(await screen.findByRole("tab", { name: "Settings" }));
    const maxBuckets = await screen.findByLabelText("Max buckets");
    fireEvent.change(maxBuckets, { target: { value: "1.5" } });
    fireEvent.click(screen.getByRole("tab", { name: "General" }));
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(screen.getByRole("tab", { name: "Settings" })).toHaveAttribute("aria-selected", "true"));
    await waitFor(() => expect(screen.getByLabelText("Max buckets")).toHaveFocus());
    expect(screen.getByLabelText("Max buckets")).toHaveAccessibleDescription("Max buckets must be a non-negative integer.");
    expect(updateS3AccountMock).not.toHaveBeenCalled();
  });

  it("keeps service overrides editable when account limit permissions are unavailable", async () => {
    getStorageEndpointMock.mockResolvedValueOnce({
      id: 10,
      name: "ceph-main",
      provider: "ceph",
      is_default: true,
      capabilities: { account: true, admin: true, usage: true },
      admin_ops_permissions: { buckets_write: true, accounts_write: false },
    });
    renderPage();
    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    fireEvent.click(await screen.findByRole("tab", { name: "Settings" }));

    await waitFor(() => expect(screen.getByLabelText("Max buckets")).toBeDisabled());
    expect(screen.getByLabelText("Max users")).toBeDisabled();
    expect(screen.getByLabelText("Max roles")).toBeDisabled();
    expect(screen.getByLabelText("Max groups")).toBeDisabled();
    expect(within(featureOverrideGroup("Bucket composition statistics")).getByRole("radio", { name: "Enabled" })).toBeEnabled();
    selectFeatureOverride("Bucket composition statistics", "Enabled");
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(updateS3AccountMock).toHaveBeenCalledOnce());
    expect(updateS3AccountMock.mock.calls[0]?.[1]).toEqual(expect.objectContaining({ allow_bucket_usage_stats: true }));
  });

  it("refreshes account usage gauges from the saved quota response", async () => {
    const account = await getS3AccountMock();
    getS3AccountMock.mockResolvedValue({ ...account, quota_max_size_bytes: 2 * 1024 ** 3, quota_max_objects: 200 });
    updateS3AccountMock.mockResolvedValue({ ...account, quota_max_size_bytes: 4 * 1024 ** 3, quota_max_objects: 200 });
    adminAccountStatsMock.mockReturnValue({
      stats: { total_bytes: 1024 ** 3, total_objects: 50, bucket_overview: null },
      loading: false,
      error: null,
      reload: vi.fn(),
    });
    renderPage();

    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    expect(await screen.findByRole("meter", { name: "Storage quota usage" })).toHaveAttribute("aria-valuenow", "50");
    fireEvent.change(screen.getByLabelText("Storage quota"), { target: { value: "4" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => {
      expect(screen.getByRole("meter", { name: "Storage quota usage" })).toHaveAttribute("aria-valuenow", "25");
    });
  });

  it("renders direct UI users and UI groups in the combined listing column", async () => {
    portalEnabled = true;
    listS3AccountsMock.mockResolvedValueOnce({
      items: [
        {
          id: 1,
          name: "acc-1",
          tags: [],
          rgw_account_id: "RGW000000000000001",
          storage_endpoint_id: 10,
          storage_endpoint_name: "ceph-main",
          storage_endpoint_url: "https://ceph.example.test",
          user_links: [
            {
              user_id: 7,
              user_email: "ui7@example.com",
              manager_role: null,
              portal_role: "portal_user",
            },
          ],
          group_links: [
            {
              group_id: 31,
              group_name: "Research Group",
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

    expect(await screen.findByRole("columnheader", { name: "UI Users / Groups" })).toBeInTheDocument();
    const table = screen.getByRole("table");
    expect(table).toHaveClass("responsive-data-table");
    const accountName = await within(table).findByText("acc-1");
    expect(accountName.closest("td")).toHaveAttribute("data-mobile-primary", "true");
    expect(within(table).queryByRole("button", { name: "acc-1" })).not.toBeInTheDocument();
    expect(within(table).getByText("RGW000000000000001").closest("td")).toHaveAttribute("data-label", "RGW ID");
    expect(within(table).getByText("ceph-main").closest("td")).toHaveAttribute("data-label", "Endpoint");
    const associations = screen.getByLabelText("2 linked principals");
    expect(associations).toHaveAccessibleDescription(
      "Linked principals (2)\nUI user: ui7@example.com — Roles: Portal user\nUI group: Research Group — Roles: Account administrator",
    );
    expect(associations).toBeInTheDocument();
    expect(associations.querySelector(".rounded-lg")).toBeInTheDocument();
    expect(associations.closest("td")).toHaveAttribute("data-label", "UI Users / Groups");
    expect(within(table).getByRole("button", { name: "Edit" }).closest("td")).toHaveAttribute("data-mobile-actions", "true");
    expect(screen.queryByText("Portal user")).not.toBeInTheDocument();
    expect(screen.queryByText("Portal manager")).not.toBeInTheDocument();
  });

  it("shows General/User access tabs and submits updated user_links", async () => {
    portalEnabled = true;
    renderPage();

    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);

    const generalTab = await screen.findByRole("tab", { name: "General" });
    const usersTab = screen.getByRole("tab", { name: "User access" });

    const tabLabels = Array.from(generalTab.parentElement?.querySelectorAll("button") ?? []).map((button) =>
      button.textContent?.trim()
    );
    expect(tabLabels).toEqual([
      "General",
      "User access",
      "Settings",
      "Manager features",
      "Portal settings",
    ]);
    expect(screen.queryByRole("button", { name: "Tags" })).not.toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Add a tag for this account" })).toBeInTheDocument();

    fireEvent.click(usersTab);

    fireEvent.click(await screen.findByRole("button", { name: "Add UI users" }));
    expect(screen.getByRole("searchbox", { name: "Search UI users" })).toHaveClass("ui-list-control");
    const managerRoleSelect = await screen.findByRole<HTMLSelectElement>("combobox", {
      name: "Manager role for ui7@example.com",
    });
    const portalRoleSelect = screen.getByRole<HTMLSelectElement>("combobox", {
      name: "Portal role for ui7@example.com",
    });
    expect(managerRoleSelect).toHaveValue("");
    expect(Array.from(managerRoleSelect.options).map((option) => option.value)).toEqual([
      "",
      "account_administrator",
    ]);
    expect(portalRoleSelect).toHaveValue("");
    expect(portalRoleSelect).toBeEnabled();
    fireEvent.change(managerRoleSelect, { target: { value: "account_administrator" } });
    fireEvent.click(await screen.findByRole("checkbox", { name: "ui7@example.com" }));
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));

    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => {
      expect(updateS3AccountMock).toHaveBeenCalled();
    });

    const lastCall = updateS3AccountMock.mock.calls.at(-1);
    expect(lastCall?.[0]).toBe(1);
    expect(lastCall?.[1]).toEqual(
      expect.objectContaining({
        tags: [expect.objectContaining({ label: "gold", color_key: "amber" })],
        user_links: expect.arrayContaining([
          expect.objectContaining({
            user_id: 7,
            manager_role: "account_administrator",
            portal_role: null,
          }),
        ]),
      })
    );
  });

  it("retains selected UI users and their roles across picker pages", async () => {
    portalEnabled = true;
    listUserOptionsMock.mockImplementation(async ({ page = 1, page_size = 25 } = {}) => ({
      items: page === 1
        ? [{ id: 7, email: "ui7@example.com", full_name: "First User" }]
        : [{ id: 8, email: "ui8@example.com", full_name: "Second User" }],
      total: 26,
      page,
      page_size,
      has_next: page === 1,
    }));
    renderPage();
    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    fireEvent.click(await screen.findByRole("tab", { name: "User access" }));
    fireEvent.click(screen.getByRole("button", { name: "Add UI users" }));

    fireEvent.click(await screen.findByRole("checkbox", { name: "ui7@example.com" }));
    fireEvent.change(screen.getByRole("combobox", { name: "Manager role for ui7@example.com" }), {
      target: { value: "account_administrator" },
    });
    const picker = within(screen.getByRole("group", { name: "User access" }));
    fireEvent.click(picker.getByRole("button", { name: "Next" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: "ui8@example.com" }));
    expect(screen.getByRole("button", { name: "Add selected" })).toBeDisabled();
    fireEvent.change(screen.getByRole("combobox", { name: "Portal role for ui8@example.com" }), {
      target: { value: "portal_user" },
    });
    fireEvent.click(picker.getByRole("button", { name: "Previous" }));
    expect(await screen.findByRole("checkbox", { name: "ui7@example.com" })).toBeChecked();
    expect(screen.getByRole("combobox", { name: "Manager role for ui7@example.com" })).toHaveValue("account_administrator");
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));

    expect(screen.getByText("First User")).toBeInTheDocument();
    expect(screen.getByText("Second User")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(updateS3AccountMock).toHaveBeenCalled());
    expect(updateS3AccountMock.mock.calls.at(-1)?.[1]).toEqual(expect.objectContaining({
      user_links: [
        expect.objectContaining({ user_id: 7, manager_role: "account_administrator", portal_role: null }),
        expect.objectContaining({ user_id: 8, manager_role: null, portal_role: "portal_user" }),
      ],
    }));
  });

  it("links each account to its filtered access review", async () => {
    renderPage();
    expect(await screen.findByRole("link", { name: "Review access" })).toHaveAttribute(
      "href",
      "/admin/access-audit?scope=rgw_account&target_id=1",
    );
  });

  it("submits direct UI group links from the account edit tab", async () => {
    portalEnabled = true;
    renderPage();

    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);

    fireEvent.click(await screen.findByRole("tab", { name: "User access" }));

    expect(screen.getByText("No user access is linked yet.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Add UI groups" }));
    expect(screen.getByRole("searchbox", { name: "Search UI groups" })).toHaveClass("ui-list-control");
    const managerRoleSelect = await screen.findByRole<HTMLSelectElement>("combobox", {
      name: "Manager role for Research Group",
    });
    const portalRoleSelect = screen.getByRole<HTMLSelectElement>("combobox", {
      name: "Portal role for Research Group",
    });
    expect(Array.from(managerRoleSelect.options).map((option) => option.value)).toEqual([
      "",
      "account_administrator",
    ]);
    expect(portalRoleSelect).toBeEnabled();
    fireEvent.change(managerRoleSelect, { target: { value: "account_administrator" } });
    fireEvent.click(await screen.findByRole("checkbox", { name: "Research Group" }));
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));

    expect(screen.getByText("Research Group")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => {
      expect(updateS3AccountMock).toHaveBeenCalled();
    });

    const lastCall = updateS3AccountMock.mock.calls.at(-1);
    expect(lastCall?.[0]).toBe(1);
    expect(lastCall?.[1]).toEqual(
      expect.objectContaining({
        group_links: [
          {
            group_id: 31,
            manager_role: "account_administrator",
            portal_role: null,
            allow_manager_browser_data_access: false,
          },
        ],
      })
    );
  });

  it("assigns portal roles while linking UI users and groups when Portal is enabled", async () => {
    portalEnabled = true;
    browserEnabled = true;
    renderPage();

    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);

    fireEvent.click(await screen.findByRole("tab", { name: "User access" }));
    expect(screen.getByRole("columnheader", { name: "Manager" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Portal" })).toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: "Access roles" })).not.toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Add UI users" }));
    const userCheckbox = await screen.findByRole("checkbox", { name: "ui7@example.com" });
    const userManagerRole = screen.getByRole("combobox", { name: "Manager role for ui7@example.com" });
    const userPortalRole = screen.getByRole("combobox", { name: "Portal role for ui7@example.com" });
    expect(userManagerRole).toHaveValue("");
    expect(userPortalRole).toHaveValue("");
    const userBrowserRole = screen.getByRole("combobox", { name: "Browser access · ui7@example.com" });
    expect(userBrowserRole).not.toHaveAttribute("aria-invalid", "true");
    expect(screen.queryByText("Choose at least one role for this association.")).not.toBeInTheDocument();
    fireEvent.click(userCheckbox);
    const requiredMessage = screen.getByText("Choose at least one role for this association.");
    for (const select of [userManagerRole, userPortalRole, userBrowserRole]) {
      expect(select).toHaveAttribute("aria-invalid", "true");
      expect(select).toHaveAttribute("aria-describedby", requiredMessage.id);
    }
    expect(screen.getByRole("button", { name: "Add selected" })).toBeDisabled();
    fireEvent.change(userPortalRole, {
      target: { value: "portal_manager" },
    });
    expect(screen.queryByText("Choose at least one role for this association.")).not.toBeInTheDocument();
    expect(userBrowserRole).not.toHaveAttribute("aria-invalid", "true");
    expect(userBrowserRole).not.toHaveAttribute("aria-describedby");
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));

    fireEvent.click(screen.getByRole("button", { name: "Add UI groups" }));
    expect(await screen.findByRole("combobox", { name: "Portal role for Research Group" })).toHaveValue(
      "",
    );
    fireEvent.change(screen.getByRole("combobox", { name: "Manager role for Research Group" }), {
      target: { value: "account_administrator" },
    });
    fireEvent.change(screen.getByRole("combobox", { name: "Portal role for Research Group" }), {
      target: { value: "portal_user" },
    });
    fireEvent.click(screen.getByRole("checkbox", { name: "Research Group" }));
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));

    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => {
      expect(updateS3AccountMock).toHaveBeenCalled();
    });

    const lastCall = updateS3AccountMock.mock.calls.at(-1);
    expect(lastCall?.[1]).toEqual(
      expect.objectContaining({
        user_links: [
          {
            user_id: 7,
            manager_role: null,
            portal_role: "portal_manager",
            allow_manager_browser_data_access: false,
          },
        ],
        group_links: [
          {
            group_id: 31,
            manager_role: "account_administrator",
            portal_role: "portal_user",
            allow_manager_browser_data_access: false,
          },
        ],
      })
    );
  }, 15_000); // Covers both association dialogs and their save on shared CI runners.

  it("keeps Portal roles editable from Admin when the local Portal surface is disabled", async () => {
    portalEnabled = true;
    listS3AccountsMock.mockResolvedValueOnce({
      items: [
        {
          id: 1,
          name: "acc-1",
          tags: [makeTag(501, "gold", "amber")],
          rgw_account_id: "RGW000000000000001",
          storage_endpoint_id: 10,
          storage_endpoint_name: "ceph-main",
          storage_endpoint_url: "https://ceph.example.test",
          user_links: [{
            user_id: 7,
            user_email: "ui7@example.com",
            manager_role: null,
            portal_role: "portal_manager",
          }],
          group_links: [],
        },
      ],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });
    getS3AccountMock.mockResolvedValueOnce({
      id: 1,
      name: "acc-1",
      tags: [makeTag(501, "gold", "amber")],
      rgw_account_id: "RGW000000000000001",
      storage_endpoint_id: 10,
      storage_endpoint_name: "ceph-main",
      storage_endpoint_url: "https://ceph.example.test",
      storage_endpoint_capabilities: {
        account: true,
        admin: true,
        usage: true,
      },
      quota_max_size_bytes: null,
      quota_max_objects: null,
      user_links: [{
        user_id: 7,
        user_email: "ui7@example.com",
        manager_role: null,
        portal_role: "portal_manager",
      }],
      group_links: [],
    });

    renderPage();

    expect(await screen.findByLabelText("1 linked principal")).toHaveAccessibleDescription(
      "Linked principals (1)\nUI user: ui7@example.com — Roles: Portal manager",
    );

    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    fireEvent.click(await screen.findByRole("tab", { name: "User access" }));

    expect(screen.getByRole("columnheader", { name: "Manager" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Portal" })).toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: "Access roles" })).not.toBeInTheDocument();

    const managerRoleSelect = screen.getByRole<HTMLSelectElement>("combobox", {
      name: "Manager role for ui7@example.com",
    });
    expect(managerRoleSelect).toHaveValue("");
    expect(managerRoleSelect).toBeEnabled();
    const portalRoleSelect = screen.getByRole<HTMLSelectElement>("combobox", {
      name: "Portal role for ui7@example.com",
    });
    expect(portalRoleSelect).toHaveValue("portal_manager");
    expect(portalRoleSelect).toBeEnabled();

    fireEvent.click(screen.getByRole("tab", { name: "General" }));
    fireEvent.change(screen.getByLabelText("Object quota"), { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => {
      expect(updateS3AccountMock).toHaveBeenCalled();
    });

    const lastCall = updateS3AccountMock.mock.calls.at(-1);
    expect(lastCall?.[1]).toEqual(
      expect.objectContaining({
        user_links: [
          expect.objectContaining({
            user_id: 7,
            manager_role: null,
            portal_role: "portal_manager",
          }),
        ],
      })
    );
  });

  it("allows an account principal to use Portal access without a Manager role", async () => {
    portalEnabled = true;
    browserEnabled = true;
    const accountWithManagerLink = {
      id: 1,
      name: "acc-1",
      tags: [makeTag(501, "gold", "amber")],
      rgw_account_id: "RGW000000000000001",
      storage_endpoint_id: 10,
      storage_endpoint_name: "ceph-main",
      storage_endpoint_url: "https://ceph.example.test",
      quota_max_size_bytes: null,
      quota_max_objects: null,
      user_links: [
        {
          user_id: 7,
          user_email: "ui7@example.com",
          manager_role: "account_administrator" as const,
          portal_role: null,
        },
      ],
      group_links: [],
    };
    listS3AccountsMock.mockResolvedValueOnce({
      items: [accountWithManagerLink],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });
    getS3AccountMock.mockResolvedValueOnce({
      ...accountWithManagerLink,
      storage_endpoint_capabilities: {
        account: true,
        admin: true,
        usage: true,
      },
    });

    renderPage();
    fireEvent.click((await screen.findAllByRole("button", { name: "Edit" }))[0]);
    fireEvent.click(await screen.findByRole("tab", { name: "User access" }));
    expect(screen.getByRole("columnheader", { name: "Manager" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Portal" })).toBeInTheDocument();
    const managerRoleSelect = screen.getByRole("combobox", {
      name: "Manager role for ui7@example.com",
    });
    expect(managerRoleSelect).toHaveValue("account_administrator");
    expect(
      within(managerRoleSelect).getByRole("option", { name: "No Manager access" }),
    ).toBeEnabled();
    fireEvent.change(managerRoleSelect, { target: { value: "" } });
    const portalRoleSelect = screen.getByRole("combobox", { name: "Portal role for ui7@example.com" });
    const browserRoleSelect = screen.getByRole("combobox", { name: "Browser access · ui7@example.com" });
    const requiredMessage = screen.getByText("Choose at least one role for this association.");
    for (const select of [managerRoleSelect, portalRoleSelect, browserRoleSelect]) {
      expect(select).toHaveAttribute("aria-invalid", "true");
      expect(select).toHaveAttribute("aria-describedby", requiredMessage.id);
    }
    fireEvent.change(browserRoleSelect, { target: { value: "personal_iam" } });
    for (const select of [managerRoleSelect, portalRoleSelect, browserRoleSelect]) {
      expect(select).not.toHaveAttribute("aria-invalid", "true");
      expect(select).not.toHaveAttribute("aria-describedby");
    }
    expect(requiredMessage).not.toBeInTheDocument();
    fireEvent.change(browserRoleSelect, { target: { value: "" } });
    expect(browserRoleSelect).toHaveAttribute("aria-invalid", "true");
    fireEvent.change(portalRoleSelect, { target: { value: "portal_manager" } });
    expect(browserRoleSelect).not.toHaveAttribute("aria-invalid", "true");
    expect(managerRoleSelect).toHaveValue("");
    expect(portalRoleSelect).toHaveValue("portal_manager");
  });

  it("submits Manager feature grants from the account edit tab", async () => {
    renderPage();

    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    fireEvent.click(await screen.findByRole("tab", { name: "Manager features" }));

    const dataAccessSection = screen.getByRole("region", { name: "Data access" });
    const extensionsSection = screen.getByRole("region", { name: "Access-key extensions" });
    const multisiteSection = screen.getByRole("region", { name: "RGW multisite" });
    const privilegedSection = screen.getByRole("region", { name: "Privileged Ceph operations" });
    expect(within(dataAccessSection).getByRole("radiogroup", { name: "Manager Browser data access" })).toBeInTheDocument();
    expect(within(extensionsSection).getByRole("radiogroup", { name: "Access-key names and notes" })).toBeInTheDocument();
    expect(within(extensionsSection).getByRole("radiogroup", { name: "Access-key expiration" })).toBeInTheDocument();
    expect(within(extensionsSection).queryByRole("radiogroup", { name: "Bucket quota management" })).not.toBeInTheDocument();
    expect(within(privilegedSection).getByRole("radiogroup", { name: "Bucket quota management" })).toBeInTheDocument();
    expect(within(multisiteSection).getByRole("radiogroup", { name: "Endpoint switching" })).toBeInTheDocument();
    expect(within(privilegedSection).queryByRole("radiogroup", { name: "Access-key names and notes" })).not.toBeInTheDocument();
    expectInheritedFeatureOverride("Manager Browser data access");
    expectInheritedFeatureOverride("Bucket quota management");
    expectInheritedFeatureOverride("Endpoint switching");
    selectFeatureOverride("Manager Browser data access", "Enabled");
    selectFeatureOverride("Bucket quota management", "Enabled");
    selectFeatureOverride("Endpoint switching", "Enabled");
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => {
      expect(updateS3AccountMock).toHaveBeenCalled();
    });

    const lastCall = updateS3AccountMock.mock.calls.at(-1);
    expect(lastCall?.[1]).toEqual(
      expect.objectContaining({
        allow_manager_browser_data_access_for_all_admins: true,
        allow_bucket_quota_management: true,
        allow_multisite_endpoint_switching: true,
      })
    );
  });

  it("lets ui_admin submit Manager feature grants from account edits", async () => {
    setSessionUserCache({ id: 2, role: "ui_admin" });

    renderPage();

    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    fireEvent.click(await screen.findByRole("tab", { name: "Manager features" }));

    expectInheritedFeatureOverride("Bucket quota management");
    selectFeatureOverride("Bucket quota management", "Enabled");

    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => {
      expect(updateS3AccountMock).toHaveBeenCalled();
    });

    const lastCall = updateS3AccountMock.mock.calls.at(-1);
    expect(lastCall?.[1]).toEqual(
      expect.objectContaining({
        allow_bucket_quota_management: true,
      })
    );
  });

  it("requires the Admin Ops buckets write capability before enabling bucket quota management", async () => {
    getStorageEndpointMock.mockResolvedValueOnce({
      id: 10,
      name: "ceph-main",
      provider: "ceph",
      is_default: true,
      capabilities: { account: true, admin: true },
      admin_ops_permissions: { accounts_write: true, buckets_write: false },
    });

    renderPage();

    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    fireEvent.click(await screen.findByRole("tab", { name: "Manager features" }));

    expect(await screen.findByText("Endpoint permission required")).toBeVisible();
    expect(within(featureOverrideGroup("Bucket quota management")).getByRole("radio", { name: "Enabled" })).toBeDisabled();
  });

  it("shows portal overrides tab when the portal feature is enabled", async () => {
    portalEnabled = true;
    fetchAccountPortalSettingsMock.mockResolvedValueOnce(makePortalAccountSettings());

    renderPage();

    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    fireEvent.click(await screen.findByRole("tab", { name: "Portal settings" }));

    expect(fetchAccountPortalSettingsMock).toHaveBeenCalledWith(1);
    expect(await screen.findByText("Private Storage Space creation")).toBeInTheDocument();
    expect(screen.getByText("Server access logging")).toBeInTheDocument();
    expect(screen.getByText("Storage Space history cleanup")).toBeInTheDocument();
    expect(screen.queryByText("Portal manager overrides are active for this account.")).not.toBeInTheDocument();
    expect(screen.queryByText("Bucket management")).not.toBeInTheDocument();
  });

  it("keeps portal overrides available from Admin when the local Portal surface is disabled", async () => {
    renderPage();

    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    fireEvent.click(await screen.findByRole("tab", { name: "Portal settings" }));
    expect(fetchAccountPortalSettingsMock).toHaveBeenCalledWith(1);
    expect(await screen.findByText("Private Storage Space creation")).toBeInTheDocument();
  });

  it("saves account portal overrides from the portal tab", async () => {
    portalEnabled = true;
    updateAccountPortalSettingsMock.mockResolvedValueOnce(
      makePortalAccountSettings({
        admin_override: { allow_private_storage_space_create: false },
      })
    );

    renderPage();

    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    fireEvent.click(await screen.findByRole("tab", { name: "Portal settings" }));
    await screen.findByText("Private Storage Space creation");

    await selectPortalFeature("Cost estimation", "enabled");
    fireEvent.click(screen.getByLabelText("Delegate Portal overrides to Portal managers"));
    fireEvent.click(screen.getByLabelText("Delegate collaborator addition to Portal managers"));
    fireEvent.click(screen.getByLabelText("Delegate collaborator role management to Portal managers"));
    await selectPortalFeature("Private Storage Space creation", "disabled");
    await selectPortalFeature("Named bucket creation", "enabled");
    await selectPortalFeature("Storage Space history cleanup", "disabled");
    fireEvent.click(screen.getByLabelText("Customize — Version history retention"));
    fireEvent.change(screen.getByLabelText("Version history retention"), {
      target: { value: "45" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => {
      expect(updateAccountPortalSettingsMock).toHaveBeenCalledWith(1, {
        delegated_to_portal_managers: true,
        portal_collaborator_role_management_delegated: true,
        portal_collaborator_addition_delegated: true,
        override: {
          cost_estimation_enabled: true,
          allow_private_storage_space_create: false,
          allow_portal_named_bucket_create: true,
          storage_space_version_cleanup_enabled: false,
          bucket_defaults: { noncurrent_version_expiration_days: 45 },
        },
      });
    });
  });

  it("rejects a non-positive account lifecycle expiration override", async () => {
    portalEnabled = true;

    renderPage();

    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    fireEvent.click(await screen.findByRole("tab", { name: "Portal settings" }));
    await screen.findByText("Version history retention");

    fireEvent.click(screen.getByLabelText("Customize — Version history retention"));
    fireEvent.change(screen.getByLabelText("Version history retention"), {
      target: { value: "0" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    expect(await screen.findByText("Enter a positive whole number.")).toBeInTheDocument();
    expect(updateAccountPortalSettingsMock).not.toHaveBeenCalled();
  });

  it("resets account portal overrides from the portal tab", async () => {
    portalEnabled = true;

    renderPage();

    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    fireEvent.click(await screen.findByRole("tab", { name: "Portal settings" }));
    await screen.findByText("Private Storage Space creation");

    await selectPortalFeature("Cost estimation", "disabled");
    fireEvent.click(screen.getByRole("button", { name: "Restore platform values" }));
    expect(updateAccountPortalSettingsMock).not.toHaveBeenCalled();
    const resetDialog = screen.getByRole("dialog", { name: "Restore platform values?" });
    fireEvent.click(within(resetDialog).getByRole("button", { name: "Apply" }));
    expect(updateAccountPortalSettingsMock).not.toHaveBeenCalled();
    expectPortalFeature("Cost estimation", "inherit");
    expect(screen.queryByRole("button", { name: "Save changes" })).not.toBeInTheDocument();
  });

  it("edits tags inline from the general tab", async () => {
    renderPage();

    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);

    const input = await screen.findByRole("textbox", { name: "Add a tag for this account" });
    fireEvent.focus(input);
    fireEvent.change(input, {
      target: { value: "prod" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add tag prod" }));
    expect(screen.getAllByText("prod").length).toBeGreaterThan(0);

    fireEvent.change(input, {
      target: { value: "finance" },
    });
    fireEvent.keyDown(input, { key: "Enter", code: "Enter" });
    expect(screen.getAllByText("finance").length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole("button", { name: "Edit tag gold" }));
    expect(screen.getByRole("group", { name: "Tag settings for gold" })).toBeInTheDocument();
  });

  it("creates a Portal-only link from Admin when the local Portal surface is disabled", async () => {
    portalEnabled = true;
    renderPage();

    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    fireEvent.click(await screen.findByRole("tab", { name: "User access" }));

    fireEvent.click(await screen.findByRole("button", { name: "Add UI users" }));
    const userCheckbox = await screen.findByRole("checkbox", { name: "ui7@example.com" });
    fireEvent.click(userCheckbox);
    const userRow = userCheckbox.closest("tr");
    if (!userRow) {
      throw new Error("User row not found");
    }
    expect(within(userRow).getByRole("combobox", { name: "Manager role for ui7@example.com" })).toHaveValue("");
    const portalRoleSelect = within(userRow).getByRole("combobox", { name: "Portal role for ui7@example.com" });
    expect(portalRoleSelect).toBeEnabled();
    expect(screen.getByRole("button", { name: "Add selected" })).toBeDisabled();
    fireEvent.change(portalRoleSelect, { target: { value: "portal_manager" } });
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));

    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => {
      expect(updateS3AccountMock).toHaveBeenCalled();
    });

    const lastCall = updateS3AccountMock.mock.calls.at(-1);
    expect(lastCall?.[1]).toEqual(
      expect.objectContaining({
        tags: [expect.objectContaining({ label: "gold", color_key: "amber" })],
        user_links: expect.arrayContaining([
          expect.objectContaining({
            user_id: 7,
            manager_role: null,
            portal_role: "portal_manager",
          }),
        ]),
      })
    );
  });

  it("creates an account with normalized tags", async () => {
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "Create account" }));
    const dialog = screen.getByRole("dialog");
    const nameInput = dialog.querySelector("input[required]") as HTMLInputElement | null;
    if (!nameInput) {
      throw new Error("Account name input not found");
    }
    expect(nameInput).toHaveClass("ui-control");
    expect(within(dialog).getByLabelText("Email contact")).toHaveClass("ui-control");
    expect(within(dialog).getByLabelText("Storage endpoint (Ceph) *")).toHaveClass("ui-control");
    expect(within(dialog).getByLabelText("Storage quota")).toHaveClass("ui-control");
    expect(within(dialog).getByLabelText("Storage quota unit")).toHaveClass("ui-control");
    expect(within(dialog).getByLabelText("Object quota")).toHaveClass("ui-control");
    expect(within(dialog).queryByLabelText("Ceph tenant (optional)")).not.toBeInTheDocument();

    fireEvent.change(nameInput, { target: { value: "account-with-tags" } });
    fireEvent.change(within(dialog).getByLabelText("Storage quota"), { target: { value: "2" } });
    fireEvent.change(within(dialog).getByLabelText("Storage quota unit"), { target: { value: "TiB" } });
    fireEvent.change(within(dialog).getByLabelText("Object quota"), { target: { value: "1000" } });
    const tagInput = within(dialog).getByRole("textbox", { name: "Add a tag for this account" });
    fireEvent.change(tagInput, {
      target: { value: "finance" },
    });
    fireEvent.keyDown(tagInput, { key: "Enter", code: "Enter" });
    await waitFor(() => {
      expect(within(dialog).getByRole("button", { name: "Create account" })).toBeEnabled();
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Create account" }));

    await waitFor(() => {
      expect(createS3AccountMock).toHaveBeenCalled();
    });
    expect(createS3AccountMock).toHaveBeenCalledWith(
      expect.objectContaining({
        name: "account-with-tags",
        rgw_tenant: "",
        quota_max_size_bytes: 2 * 1024 ** 4,
        quota_max_objects: 1000,
        tags: [expect.objectContaining({ label: "finance", color_key: "neutral" })],
      })
    );
  });

  it("shows and submits the account tenant only when managed tenant creation is enabled", async () => {
    managedTenantCreationEnabled = true;
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "Create account" }));
    const dialog = screen.getByRole("dialog", { name: "Create an account" });
    fireEvent.change(within(dialog).getByLabelText("Account name *"), {
      target: { value: "tenant-account" },
    });
    fireEvent.change(within(dialog).getByLabelText("Ceph tenant (optional)"), {
      target: { value: "team_a" },
    });
    await waitFor(() =>
      expect(within(dialog).getByRole("button", { name: "Create account" })).toBeEnabled()
    );
    fireEvent.click(within(dialog).getByRole("button", { name: "Create account" }));

    await waitFor(() => expect(createS3AccountMock).toHaveBeenCalled());
    expect(createS3AccountMock).toHaveBeenCalledWith(
      expect.objectContaining({ name: "tenant-account", rgw_tenant: "team_a" })
    );
  });

  it("uses guarded create and import modals without treating endpoint defaults as edits", async () => {
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "Create account" }));
    const createDialog = screen.getByRole("dialog", { name: "Create an account" });
    const createEndpoint = await within(createDialog).findByLabelText("Storage endpoint (Ceph) *");
    await waitFor(() => expect(createEndpoint).toHaveValue("10"));
    expect(within(createDialog).getByLabelText("Account name *")).toBeInTheDocument();
    fireEvent.click(within(createDialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog", { name: "Discard changes?" })).not.toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Create an account" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Import" }));
    const importDialog = screen.getByRole("dialog", { name: "Import RGW accounts" });
    const importEndpoint = await within(importDialog).findByLabelText("Ceph endpoint");
    await waitFor(() => expect(importEndpoint).toHaveValue("10"));
    fireEvent.click(within(importDialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog", { name: "Discard changes?" })).not.toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Import RGW accounts" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Import" }));
    const editedImportDialog = screen.getByRole("dialog", { name: "Import RGW accounts" });
    fireEvent.change(within(editedImportDialog).getByRole("textbox"), { target: { value: "RGW00000000000000001" } });
    fireEvent.click(within(editedImportDialog).getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("dialog", { name: "Discard changes?" })).toBeInTheDocument();
  });

  it("keeps tagged accounts visible with exact quick filter mode", async () => {
    listS3AccountsMock.mockImplementation((params?: { search?: string; search_exact?: boolean }) => {
      const taggedAccount = {
        id: 1,
        name: "acc-1",
        tags: [makeTag(501, "gold", "amber")],
        rgw_account_id: "RGW000000000000001",
        storage_endpoint_id: 10,
        storage_endpoint_name: "ceph-main",
        storage_endpoint_url: "https://ceph.example.test",
        user_links: [],
        group_links: [],
      };
      const plainAccount = {
        id: 2,
        name: "acc-2",
        tags: [],
        rgw_account_id: "RGW000000000000002",
        storage_endpoint_id: 10,
        storage_endpoint_name: "ceph-main",
        storage_endpoint_url: "https://ceph.example.test",
        user_links: [],
        group_links: [],
      };
      const items = params?.search === "gold" ? [taggedAccount] : [taggedAccount, plainAccount];
      return Promise.resolve({
        items,
        total: items.length,
        page: 1,
        page_size: 25,
        has_next: false,
      });
    });

    renderPage();

    await screen.findByText("acc-1");
    await screen.findByText("acc-2");

    const searchInput = screen.getByLabelText("Search");
    expect(searchInput).toHaveAttribute("type", "search");
    expect(searchInput).toHaveAttribute("placeholder", "Search by name, RGW ID, user email, group, or tag");

    fireEvent.click(screen.getByLabelText("Toggle filter match mode"));
    fireEvent.change(searchInput, {
      target: { value: "gold" },
    });

    await waitFor(() => {
      expect(listS3AccountsMock).toHaveBeenLastCalledWith(
        expect.objectContaining({
          search: "gold",
          search_exact: true,
          page_size: 25,
        })
      );
    });
    expect(screen.getByText("acc-1")).toBeInTheDocument();
    expect(screen.queryByText("acc-2")).not.toBeInTheDocument();
    expect(screen.getByText("gold").parentElement?.className).toContain("text-[10px]");
  });
  it("restores inherited values only on Save and preserves delegation", async () => {
    portalEnabled = true;
    fetchAccountPortalSettingsMock.mockResolvedValue(makePortalAccountSettings({ admin_override: { cost_estimation_enabled: true }, delegated_to_portal_managers: true }));
    renderPage();
    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    fireEvent.click(await screen.findByRole("tab", { name: "Portal settings" }));
    await screen.findByRole("radiogroup", { name: "Cost estimation" });
    fireEvent.click(screen.getByRole("button", { name: "Restore platform values" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Apply" }));
    expect(updateAccountPortalSettingsMock).not.toHaveBeenCalled();
    expect(screen.getByRole("switch", { name: "Delegate Portal overrides to Portal managers" })).toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(updateAccountPortalSettingsMock).toHaveBeenCalledWith(1, {
      delegated_to_portal_managers: true,
      portal_collaborator_role_management_delegated: false,
      portal_collaborator_addition_delegated: false,
      override: {},
    }));
    expect(updateS3AccountMock).not.toHaveBeenCalled();
  });

  it("keeps Portal drafts across account tabs and preserves unrelated server edits", async () => {
    portalEnabled = true;
    renderPage();
    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    fireEvent.click(await screen.findByRole("tab", { name: "Portal settings" }));
    await selectPortalFeature("Cost estimation", "enabled");
    fireEvent.click(screen.getByRole("tab", { name: "General" }));
    fireEvent.click(screen.getByRole("tab", { name: "Portal settings" }));
    expectPortalFeature("Cost estimation", "enabled");
    fetchAccountPortalSettingsMock.mockResolvedValue(makePortalAccountSettings({ admin_override: { allow_private_storage_space_create: false }, delegated_to_portal_managers: true }));
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(updateAccountPortalSettingsMock).toHaveBeenCalledWith(1, {
      delegated_to_portal_managers: true,
      portal_collaborator_role_management_delegated: false,
      portal_collaborator_addition_delegated: false,
      override: {
        cost_estimation_enabled: true,
        allow_private_storage_space_create: false,
      },
    }));
    expect(updateS3AccountMock).not.toHaveBeenCalled();
  });

  it("identifies a conflicting Portal field and keeps the draft after failure", async () => {
    portalEnabled = true;
    renderPage();
    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    fireEvent.click(await screen.findByRole("tab", { name: "Portal settings" }));
    await selectPortalFeature("Cost estimation", "enabled");
    fetchAccountPortalSettingsMock.mockResolvedValue(makePortalAccountSettings({ admin_override: { cost_estimation_enabled: false } }));
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText(/A setting you edited has changed on the server/)).toBeInTheDocument();
    expect(updateAccountPortalSettingsMock).not.toHaveBeenCalled();
    expectPortalFeature("Cost estimation", "enabled");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getByRole("button", { name: "Discard changes" }));
    expectPortalFeature("Cost estimation", "disabled");
    await selectPortalFeature("Cost estimation", "inherit");
    updateAccountPortalSettingsMock.mockRejectedValueOnce(new Error("Unavailable"));
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText(/Unable to save project settings/)).toBeInTheDocument();
    expectPortalFeature("Cost estimation", "inherit");
  });

  it("keeps CORS edits inside the dialog until Apply and protects editor closure", async () => {
    portalEnabled = true;
    renderPage();
    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    fireEvent.click(await screen.findByRole("tab", { name: "Portal settings" }));
    fireEvent.click(await screen.findByRole("switch", { name: "Customize — CORS origins" }));
    fireEvent.click(screen.getByRole("button", { name: "Configure" }));
    fireEvent.change(screen.getByRole("textbox", { name: "CORS origins" }), { target: { value: "https://draft.example" } });
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getByRole("button", { name: "Discard changes" }));
    fireEvent.click(screen.getByRole("button", { name: "Configure" }));
    expect(screen.getByRole("textbox", { name: "CORS origins" })).toHaveValue("https://portal.example.test");
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getByRole("button", { name: "Back to accounts" }));
    expect(screen.getAllByRole("dialog", { name: "Discard changes?" })).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    expect(updateAccountPortalSettingsMock).not.toHaveBeenCalled();
  });

  it("does not discard an unrelated account draft after saving Portal settings", async () => {
    portalEnabled = true;
    renderPage();
    await screen.findByText("acc-1");
    fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    fireEvent.click(await screen.findByRole("tab", { name: "Manager features" }));
    selectFeatureOverride("Bucket quota management", "Enabled");
    fireEvent.click(screen.getByRole("tab", { name: "Portal settings" }));
    await selectPortalFeature("Cost estimation", "enabled");
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await screen.findByText("Project settings saved.");
    fireEvent.click(screen.getByRole("tab", { name: "Manager features" }));
    expect(within(featureOverrideGroup("Bucket quota management")).getByRole("radio", { name: "Enabled" }))
      .toHaveAttribute("aria-checked", "true");
    expect(updateS3AccountMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Back to accounts" }));
    expect(screen.getByRole("dialog", { name: "Discard changes?" })).toBeInTheDocument();
  });

  it("preserves the independent Portal draft while freezing account-save navigation", async () => {
    portalEnabled = true;
    let finishSave!: () => void;
    updateS3AccountMock.mockReturnValueOnce(new Promise(resolve => { finishSave = () => resolve(makeAccountDetail()); }));
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.click(await screen.findByRole("tab", { name: "Portal settings" }));
    await selectPortalFeature("Cost estimation", "enabled");
    fireEvent.click(screen.getByRole("tab", { name: "Manager features" }));
    selectFeatureOverride("Bucket quota management", "Enabled");
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(screen.getByRole("tab", { name: "Portal settings" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Back to accounts" })).toBeDisabled();
    fireEvent.click(screen.getByRole("tab", { name: "Portal settings" }));
    expect(screen.getByRole("tab", { name: "Manager features" })).toHaveAttribute("aria-selected", "true");
    await act(async () => finishSave());
    fireEvent.click(screen.getByRole("tab", { name: "Portal settings" }));
    expectPortalFeature("Cost estimation", "enabled");
    expect(updateAccountPortalSettingsMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await screen.findByText("Project settings saved.");
    expect(updateS3AccountMock).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole("button", { name: "Back to accounts" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("ignores an account save response after its editor is unmounted", async () => {
    portalEnabled = true;
    let finishSave!: () => void;
    updateS3AccountMock.mockReturnValueOnce(new Promise(resolve => { finishSave = () => resolve(makeAccountDetail()); }));
    const first = renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.click(await screen.findByRole("tab", { name: "Manager features" }));
    selectFeatureOverride("Bucket quota management", "Enabled");
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(screen.getByRole("button", { name: "Back to accounts" })).toBeDisabled();
    first.unmount();
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.click(await screen.findByRole("tab", { name: "Portal settings" }));
    await selectPortalFeature("Cost estimation", "enabled");
    await act(async () => finishSave());
    expectPortalFeature("Cost estimation", "enabled");
    expect(screen.queryByText("S3Account updated")).not.toBeInTheDocument();
  });

  it.each([
    { bucket_count: null, rgw_user_count: 0, rgw_topic_count: 0 },
    { bucket_count: 0, rgw_user_count: 1, rgw_topic_count: 1 },
  ])("keeps RGW deletion unavailable for unverified or attached resources: %j", async (counts) => {
    getS3AccountMock.mockResolvedValueOnce({ id: 1, name: "acc-1", rgw_account_id: "RGW001", ...counts,
      rgw_user_uids: ["tenant$user"], rgw_topics: ["notification-topic"] });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Delete acc-1" }));
    expect(dialog.getByRole("checkbox", { name: "Also delete RGW account RGW001" })).toBeDisabled();
    expect(dialog.getByText("tenant$user")).toBeInTheDocument();
    expect(dialog.getByText("notification-topic")).toBeInTheDocument();
    if (counts.bucket_count === null) expect(dialog.getByText(/Unable to verify linked RGW resources/)).toBeInTheDocument();
    expect(deleteS3AccountMock).not.toHaveBeenCalled();
    fireEvent.click(dialog.getByRole("button", { name: "Delete account" }));
    await waitFor(() => expect(deleteS3AccountMock).toHaveBeenCalledWith(1, { deleteRgw: false }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("retains the explicit RGW choice after failure and locks the confirmation during retry", async () => {
    getS3AccountMock.mockResolvedValueOnce({ id: 1, name: "acc-1", rgw_account_id: "RGW001", bucket_count: 0, rgw_user_count: 0, rgw_topic_count: 0 });
    deleteS3AccountMock.mockRejectedValueOnce(new Error("RGW refused deletion"));
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Delete acc-1" }));
    const choice = dialog.getByRole("checkbox", { name: "Also delete RGW account RGW001" });
    expect(choice).not.toBeChecked();
    fireEvent.click(choice);
    fireEvent.click(dialog.getByRole("button", { name: "Delete account" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent("RGW refused deletion");
    expect(choice).toBeChecked();
    let resolve!: () => void;
    deleteS3AccountMock.mockReturnValueOnce(new Promise<void>(done => { resolve = done; }));
    const confirm = dialog.getByRole("button", { name: "Delete account" });
    fireEvent.click(confirm);
    fireEvent.click(confirm);
    expect(choice).toBeDisabled();
    expect(dialog.getByRole("button", { name: "Cancel" })).toBeDisabled();
    expect(dialog.getByRole("button", { name: "Close modal" })).toBeDisabled();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(deleteS3AccountMock).toHaveBeenCalledTimes(2);
    expect(deleteS3AccountMock).toHaveBeenLastCalledWith(1, { deleteRgw: true });
    await act(async () => resolve());
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("validates creation fields before sending and retains the pending draft after failure", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", {name: "Create account"}));
    const form = await screen.findByRole("form", {name: "Create RGW account"});
    const fields = within(form);
    const submit = fields.getByRole("button", {name: "Create account"});
    await waitFor(() => expect(submit).toBeEnabled());
    const name = fields.getByLabelText("Account name *");
    fireEvent.change(name, {target: {value: "   "}});
    fireEvent.submit(form);
    expect(await fields.findByText("Enter a name.")).toBeInTheDocument();
    await waitFor(() => expect(name).toHaveFocus());
    expect(createS3AccountMock).not.toHaveBeenCalled();
    fireEvent.change(name, {target: {value: "Test RGW identity"}});
    expect(name).not.toHaveAttribute("aria-invalid", "true");
    fireEvent.change(fields.getByLabelText("Email contact"), {target: {value: "invalid-email"}});
    fireEvent.change(fields.getByLabelText("Object quota"), {target: {value: "1.5"}});
    fireEvent.submit(form);
    expect(fields.getByLabelText("Email contact")).toHaveAccessibleDescription("Enter a valid email address.");
    expect(fields.getByLabelText("Object quota")).toHaveAttribute("aria-invalid", "true");
    expect(createS3AccountMock).not.toHaveBeenCalled();
    fireEvent.change(fields.getByLabelText("Email contact"), {target: {value: "contact@example.test"}});
    fireEvent.change(fields.getByLabelText("Object quota"), {target: {value: "0"}});
    fireEvent.change(fields.getByLabelText("Storage quota"), {target: {value: "0.5"}});
    fireEvent.change(fields.getByLabelText("Storage quota unit"), {target: {value: "TiB"}});
    let reject!: (error: Error) => void;
    createS3AccountMock.mockReturnValueOnce(new Promise((_, fail) => {reject = fail;}));
    fireEvent.submit(form);
    fireEvent.submit(form);
    expect(createS3AccountMock).toHaveBeenCalledTimes(1);
    for (const control of Array.from(form.querySelectorAll("input,select,textarea,button"))) expect(control).toBeDisabled();
    expect(screen.getByRole("button", {name: "Close modal"})).toBeDisabled();
    await act(async () => reject(new Error("Fixture creation refused")));
    expect(await fields.findByText("Fixture creation refused")).toHaveAttribute("role", "alert");
    expect(name).toHaveValue("Test RGW identity");
    fireEvent.submit(form);
    await waitFor(() => expect(createS3AccountMock).toHaveBeenCalledTimes(2));
    expect(createS3AccountMock.mock.calls[1]).toEqual(createS3AccountMock.mock.calls[0]);
    expect(createS3AccountMock).toHaveBeenLastCalledWith(expect.objectContaining({name: "Test RGW identity", quota_max_size_bytes: 0.5 * 1024 ** 4, quota_max_objects: 0, storage_endpoint_id: 10}));
    await waitFor(() => expect(screen.queryByRole("form", {name: "Create RGW account"})).not.toBeInTheDocument());
  });

  it.each([
    ["tenant:account", "Account name must not contain ':'."],
    ["tenant$account", "Account name must not contain '$'."],
  ])("rejects an RGW account name containing reserved characters: %s", async (value, message) => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", {name: "Create account"}));
    const form = await screen.findByRole("form", {name: "Create RGW account"});
    const name = within(form).getByLabelText("Account name *");
    const submit = within(form).getByRole("button", {name: "Create account"});
    await waitFor(() => expect(submit).toBeEnabled());
    fireEvent.change(name, {target: {value}});
    expect(name).toHaveAttribute("aria-invalid", "true");
    expect(name).toHaveAccessibleDescription(message);
    fireEvent.submit(form);

    await waitFor(() => expect(name).toHaveFocus());
    expect(name).toHaveAccessibleDescription(message);
    expect(createS3AccountMock).not.toHaveBeenCalled();

    fireEvent.change(name, {target: {value: "tenant account"}});
    expect(name).not.toHaveAttribute("aria-invalid", "true");
  });

  it("validates import identifiers inline and freezes the same payload through a retry", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", {name: "Import"}));
    const form = await screen.findByRole("form", {name: "Import RGW accounts"});
    const fields = within(form), text = fields.getByLabelText("RGW account IDs");
    await waitFor(() => expect(fields.getByRole("button", {name: "Import"})).toBeEnabled());
    fireEvent.submit(form);
    expect(text).toHaveAccessibleDescription("Enter at least one identifier.");
    fireEvent.change(text, {target: {value: "invalid-id"}});
    fireEvent.submit(form);
    expect(text).toHaveAccessibleDescription("Enter a valid RGW account ID followed by an optional root UID.");
    expect(importS3AccountsMock).not.toHaveBeenCalled();
    fireEvent.change(text, {target: {value: "RGW00000000000000001\nRGW00000000000000002 customer01$custom-root"}});
    expect(text).not.toHaveAttribute("aria-invalid", "true");
    let reject!: (error: Error) => void;
    importS3AccountsMock.mockReturnValueOnce(new Promise((_, fail) => {reject = fail;}));
    fireEvent.submit(form);
    fireEvent.submit(form);
    expect(importS3AccountsMock).toHaveBeenCalledTimes(1);
    expect(text).toBeDisabled();
    expect(fields.getByRole("combobox")).toBeDisabled();
    expect(fields.getByRole("button", {name: "Cancel"})).toBeDisabled();
    await act(async () => reject(new Error("Fixture import refused")));
    expect(await fields.findByText("Fixture import refused")).toHaveAttribute("role", "alert");
    expect(text).toHaveValue("RGW00000000000000001\nRGW00000000000000002 customer01$custom-root");
    fireEvent.submit(form);
    await waitFor(() => expect(importS3AccountsMock).toHaveBeenCalledTimes(2));
    expect(importS3AccountsMock.mock.calls[1]).toEqual(importS3AccountsMock.mock.calls[0]);
    expect(importS3AccountsMock).toHaveBeenLastCalledWith([{rgw_account_id: "RGW00000000000000001", storage_endpoint_id: 10}, {rgw_account_id: "RGW00000000000000002", root_uid: "customer01$custom-root", storage_endpoint_id: 10}]);
    await waitFor(() => expect(text).toHaveValue(""));
    expect(text).not.toHaveAttribute("aria-invalid", "true");
    fireEvent.click(fields.getByRole("button", {name: "Cancel"}));
    expect(screen.queryByText("Discard changes?")).not.toBeInTheDocument();
    expect(screen.queryByRole("form", {name: "Import RGW accounts"})).not.toBeInTheDocument();
  });

  it("locks native account submission and browser history until a failed save can be retried", async () => {
    const user = userEvent.setup();
    let reject!: (error: Error) => void;
    updateS3AccountMock.mockReturnValueOnce(new Promise((_, fail) => { reject = fail; }));
    const router = createMemoryRouter([
      { path: "/admin", element: <h1>Admin destination</h1> },
      { path: "/admin/s3-accounts", element: <AccountsPage /> },
    ], { initialEntries: ["/admin", "/admin/s3-accounts"] });
    render(<RouterProvider router={router} />);
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    const quota = await screen.findByLabelText("Object quota");
    await waitFor(() => expect(quota).toBeEnabled());
    await user.click(screen.getByRole("tab", { name: "User access" }));
    await user.click(screen.getByRole("button", { name: "Add UI users" }));
    await screen.findByRole("checkbox", { name: "ui7@example.com" });
    await user.click(screen.getByRole("tab", { name: "General" }));
    await user.type(quota, "42{Enter}");
    fireEvent.submit(screen.getByRole("form", { name: "Edit RGW account" }));
    expect(updateS3AccountMock).toHaveBeenCalledOnce();
    expect(quota).toBeDisabled();
    expect(screen.getByRole("textbox", { name: "Add a tag for this account" })).toBeDisabled();
    expect(screen.getByRole("tab", { name: "User access" })).toBeDisabled();
    expect(screen.getByRole("searchbox", { name: "Search UI users", hidden: true })).toBeDisabled();
    expect(screen.getByRole("checkbox", { name: "ui7@example.com", hidden: true })).toBeDisabled();
    expect(screen.getByRole("combobox", { name: "Manager role for ui7@example.com", hidden: true })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Back to accounts" })).toBeDisabled();
    await act(async () => { await router.navigate(-1); });
    expect(screen.getByRole("dialog", { name: "Operation in progress" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Discard changes" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Keep editing" }));
    await act(async () => reject(new Error("Account write refused")));
    expect(await screen.findByRole("alert")).toHaveTextContent("Account write refused");
    expect(quota).toHaveValue(42);
    expect(quota).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Done" })).toBeVisible());
    expect(screen.getByRole("form", { name: "Edit RGW account" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save changes" })).not.toBeInTheDocument();
    expect(updateS3AccountMock.mock.calls[1]).toEqual(updateS3AccountMock.mock.calls[0]);
    expect(updateAccountPortalSettingsMock).not.toHaveBeenCalled();
    await act(async () => { await router.navigate(-1); });
    expect(await screen.findByRole("heading", { name: "Admin destination" })).toBeVisible();
    router.dispose();
  });

  it("retries an account read without enabling an empty editor", async () => {
    getS3AccountMock.mockRejectedValueOnce(new Error("Account unavailable"));
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Account unavailable");
    expect(screen.queryByRole("form", { name: "Edit RGW account" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save changes" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByLabelText("Object quota")).toHaveValue(null);
    expect(getS3AccountMock).toHaveBeenCalledTimes(2);
  });

  it.each([
    { kind: "users", label: "ui7@example.com", mock: listUserOptionsMock },
    { kind: "groups", label: "Research Group", mock: listGroupOptionsMock },
  ])("recovers the $kind catalogue and protects selected additions before they are applied", async ({ kind, label, mock }) => {
    mock.mockRejectedValueOnce(new Error("Catalogue unavailable"));
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.click(await screen.findByRole("tab", { name: "User access" }));
    fireEvent.click(screen.getByRole("button", { name: `Add UI ${kind}` }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Catalogue unavailable");
    expect(screen.queryByText("No results.")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: label }));
    fireEvent.change(screen.getByRole("combobox", { name: `Manager role for ${label}` }), {
      target: { value: "account_administrator" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Back to accounts" }));
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    fireEvent.click(screen.getByRole("tab", { name: "General" }));
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Add the selected UI principals, or cancel their selection, before saving.",
    );
    expect(screen.getByRole("tab", { name: "User access" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("checkbox", { name: label })).toBeChecked();
    expect(updateS3AccountMock).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByRole("button", { name: "Add selected" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(updateS3AccountMock).toHaveBeenCalledOnce());
    expect(updateS3AccountMock.mock.calls[0][1]).not.toHaveProperty("quota_max_size_bytes");
    expect(updateS3AccountMock.mock.calls[0][1]).not.toHaveProperty("quota_max_objects");
  });

  it("reveals invalid quota fields across tabs and preserves zero and selected units", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    const quota = await screen.findByLabelText("Object quota");
    await waitFor(() => expect(quota).toBeEnabled());
    fireEvent.change(quota, { target: { value: "1.5" } });
    fireEvent.click(screen.getByRole("tab", { name: "Manager features" }));
    fireEvent.submit(screen.getByRole("form", { name: "Edit RGW account" }));
    await waitFor(() => expect(quota).toHaveFocus());
    expect(screen.getByRole("tab", { name: "General" })).toHaveAttribute("aria-selected", "true");
    expect(quota).toHaveAccessibleDescription("Enter a non-negative whole number within the supported range.");
    expect(updateS3AccountMock).not.toHaveBeenCalled();
    fireEvent.change(quota, { target: { value: "0" } });
    fireEvent.change(screen.getByLabelText("Storage quota"), { target: { value: "0.5" } });
    fireEvent.change(screen.getByLabelText("Storage quota unit"), { target: { value: "TiB" } });
    fireEvent.submit(screen.getByRole("form", { name: "Edit RGW account" }));
    await waitFor(() => expect(updateS3AccountMock).toHaveBeenCalledOnce());
    expect(updateS3AccountMock.mock.calls[0][1]).toEqual(expect.objectContaining({ quota_max_size_bytes: 0.5 * 1024 ** 4, quota_max_objects: 0 }));
  });

  it("omits an unchanged fractional storage quota when changing only the object limit", async () => {
    const account = await getS3AccountMock();
    getS3AccountMock.mockResolvedValue({ ...account, quota_max_size_bytes: 512 * 1024 ** 2 + 1024, quota_max_objects: 100 });
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    const objects = await screen.findByLabelText("Object quota");
    await waitFor(() => expect(objects).toBeEnabled());
    expect(screen.getByLabelText("Storage quota")).toHaveValue((512 * 1024 ** 2 + 1024) / 1024 ** 3);
    expect(screen.getByLabelText("Storage quota unit")).toHaveValue("GiB");
    fireEvent.change(objects, { target: { value: "" } });
    fireEvent.submit(screen.getByRole("form", { name: "Edit RGW account" }));
    await waitFor(() => expect(updateS3AccountMock).toHaveBeenCalledOnce());
    expect(updateS3AccountMock.mock.calls[0][1]).toEqual(expect.objectContaining({ quota_max_objects: null }));
    expect(updateS3AccountMock.mock.calls[0][1]).not.toHaveProperty("quota_max_size_bytes");
  });

  it("keeps endpoint-permission failures retryable without authorizing quota edits", async () => {
    getStorageEndpointMock.mockRejectedValueOnce(new Error("Permission lookup failed"));
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Permission lookup failed");
    expect(screen.getByLabelText("Object quota")).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Retry permissions" }));
    await waitFor(() => expect(screen.getByLabelText("Object quota")).toBeEnabled());
    expect(updateS3AccountMock).not.toHaveBeenCalled();
  });

  it("locks the account shell during a Portal save and retains both drafts after failure", async () => {
    portalEnabled = true;
    let reject!: (error: Error) => void;
    updateAccountPortalSettingsMock.mockReturnValueOnce(new Promise((_, fail) => { reject = fail; }));
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    const quota = await screen.findByLabelText("Object quota");
    await waitFor(() => expect(quota).toBeEnabled());
    fireEvent.change(quota, { target: { value: "24" } });
    fireEvent.click(screen.getByRole("tab", { name: "Portal settings" }));
    const browserAccess = await screen.findByRole("radiogroup", { name: "Cost estimation" });
    fireEvent.click(within(browserAccess).getByRole("radio", { name: /^Enabled$/ }));
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(updateAccountPortalSettingsMock).toHaveBeenCalledOnce());
    within(browserAccess).getAllByRole("radio").forEach((radio) => expect(radio).toBeDisabled());
    expect(quota).toBeDisabled();
    expect(screen.getByRole("button", { name: "Back to accounts" })).toBeDisabled();
    expect(screen.getByRole("tab", { name: "General" })).toBeDisabled();
    await act(async () => reject(new Error("Portal write failed")));
    expect(await screen.findByText(/Unable to save project settings/)).toBeInTheDocument();
    expect(within(browserAccess).getByRole("radio", { name: /^Enabled$/ }))
      .toHaveAttribute("aria-checked", "true");
    fireEvent.click(screen.getByRole("tab", { name: "General" }));
    expect(quota).toHaveValue(24);
    expect(updateS3AccountMock).not.toHaveBeenCalled();
  });

  it("keeps endpoint capability failures visible and prevents creating or importing", async () => {
    getStorageEndpointMock.mockResolvedValue({id: 10, provider: "ceph", admin_ops_permissions: {accounts_write: false, users_write: false}});
    renderPage();
    fireEvent.click(await screen.findByRole("button", {name: "Create account"}));
    let form = await screen.findByRole("form", {name: "Create RGW account"});
    await within(form).findByText(/Selected endpoint does not allow this operation/);
    expect(within(form).getByRole("button", {name: "Create account"})).toBeDisabled();
    fireEvent.submit(form);
    expect(createS3AccountMock).not.toHaveBeenCalled();
    fireEvent.click(within(form).getByRole("button", {name: "Cancel"}));
    fireEvent.click(screen.getByRole("button", {name: "Import"}));
    form = await screen.findByRole("form", {name: "Import RGW accounts"});
    await within(form).findByText(/Selected endpoint does not allow this operation/);
    expect(within(form).getByRole("button", {name: "Import"})).toBeDisabled();
    fireEvent.submit(form);
    expect(importS3AccountsMock).not.toHaveBeenCalled();
  });

});

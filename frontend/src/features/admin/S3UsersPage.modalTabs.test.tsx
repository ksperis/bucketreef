import { DEFAULT_MANAGER_FEATURE_POLICIES } from "../../api/featurePolicies";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, createMemoryRouter, RouterProvider, useNavigate } from "react-router-dom";
import S3UsersPage from "./S3UsersPage";
import { setSessionUserCache } from "../../utils/workspaces";
import type { S3User } from "../../api/s3Users";
import type { TagColorKey, TagDefinitionSummary, TagScope } from "../../api/tags";

const listS3UsersMock = vi.fn();
const getS3UserMock = vi.fn();
const getS3UserWithBucketsMock = vi.fn();
const updateS3UserMock = vi.fn();
const createS3UserMock = vi.fn();
const importS3UsersMock = vi.fn();
const deleteS3UserMock = vi.fn();
const listS3UserKeysMock = vi.fn();
const createS3UserKeyMock = vi.fn();
const deleteS3UserKeyMock = vi.fn();
const rotateS3UserKeysMock = vi.fn();
const updateS3UserKeyStatusMock = vi.fn();

const listStorageEndpointsMock = vi.fn();
const getStorageEndpointMock = vi.fn();
const listUserOptionsMock = vi.fn();
const listGroupOptionsMock = vi.fn();
const listAdminTagDefinitionsMock = vi.fn();
const adminS3UserStatsMock = vi.fn();
let managedTenantCreationEnabled = false;

const makeTag = (
  id: number,
  label: string,
  color_key: TagColorKey = "neutral",
  scope: TagScope = "standard",
): TagDefinitionSummary => ({
  id,
  label,
  color_key,
  scope,
});

function makeS3User(overrides: Partial<S3User> = {}): S3User {
  return {
    id: 5,
    name: "rgw-user-1",
    description: null,
    rgw_user_uid: "rgw-uid-1",
    rgw_tenant: "",
    tags: [],
    email: null,
    created_at: null,
    user_links: [],
    group_links: [],
    quota_max_size_bytes: null,
    quota_max_objects: null,
    max_buckets: null,
    storage_endpoint_id: 10,
    storage_endpoint_name: "ceph-main",
    storage_endpoint_url: "https://ceph.example.test",
    bucket_count: null,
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
    ...overrides,
  };
}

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

function NavigationProbe() {
  const navigate = useNavigate();
  return <button onClick={() => navigate("/elsewhere")}>Go elsewhere</button>;
}

function renderWithRouter() {
  const router = createMemoryRouter([
    { path: "/admin/s3-users", element: <><S3UsersPage /><NavigationProbe /></> },
    { path: "/elsewhere", element: <div>Elsewhere page</div> },
  ], { initialEntries: ["/admin/s3-users"] });
  render(<RouterProvider router={router} />);
  return router;
}

vi.mock("./useAdminS3UserStats", () => ({
  useAdminS3UserStats: (...args: unknown[]) => adminS3UserStatsMock(...args),
}));

vi.mock("../../api/s3Users", () => ({
  listS3Users: (params?: unknown) => listS3UsersMock(params),
  getS3User: (userId: number, options?: unknown) => getS3UserMock(userId, options),
  getS3UserWithBuckets: (userId: number) => getS3UserWithBucketsMock(userId),
  updateS3User: (userId: number, payload: unknown) => updateS3UserMock(userId, payload),
  createS3User: (payload: unknown) => createS3UserMock(payload),
  importS3Users: (payload: unknown) => importS3UsersMock(payload),
  deleteS3User: (userId: number, options?: unknown) => deleteS3UserMock(userId, options),
  listS3UserKeys: (userId: number) => listS3UserKeysMock(userId),
  createS3UserKey: (userId: number) => createS3UserKeyMock(userId),
  deleteS3UserKey: (userId: number, accessKeyId: string) => deleteS3UserKeyMock(userId, accessKeyId),
  rotateS3UserKeys: (userId: number) => rotateS3UserKeysMock(userId),
  updateS3UserKeyStatus: (userId: number, accessKeyId: string, active: boolean) =>
    updateS3UserKeyStatusMock(userId, accessKeyId, active),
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

describe("S3UsersPage modal tabs", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    managedTenantCreationEnabled = false;
    adminS3UserStatsMock.mockReturnValue({ stats: null, loading: false, error: null, reload: vi.fn() });

    setSessionUserCache({ id: 1, role: "ui_superadmin" });

    listS3UsersMock.mockResolvedValue({
      items: [
        makeS3User({
          tags: [makeTag(601, "legacy")],
          email: "rgw-user-1@example.com",
          quota_max_size_bytes: 1 * 1024 ** 3,
          quota_max_objects: 100,
          bucket_count: 0,
        }),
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
          admin: true,
        },
      },
    ]);

    getStorageEndpointMock.mockResolvedValue({
      id: 10,
      name: "ceph-main",
      provider: "ceph",
      is_default: true,
      capabilities: {
        admin: true,
      },
      admin_ops_permissions: {
        users_write: true,
        buckets_write: true,
      },
    });

    listUserOptionsMock.mockResolvedValue({
      items: [{ id: 33, email: "ui33@example.com" }],
      total: 1,
      page: 1,
      page_size: 10,
      has_next: false,
    });
    listGroupOptionsMock.mockResolvedValue({
      items: [{ id: 31, name: "Storage Group" }],
      total: 1,
      page: 1,
      page_size: 10,
      has_next: false,
    });
    listAdminTagDefinitionsMock.mockResolvedValue([makeTag(601, "legacy"), makeTag(602, "prod")]);

    getS3UserMock.mockResolvedValue(makeS3User({
      tags: [makeTag(601, "legacy")],
      email: "rgw-user-1@example.com",
      quota_max_size_bytes: 1 * 1024 ** 3,
      quota_max_objects: 100,
      bucket_count: 0,
    }));

    getS3UserWithBucketsMock.mockResolvedValue({ id: 5, bucket_count: 0 });
    updateS3UserMock.mockResolvedValue(makeS3User({
      tags: [makeTag(601, "legacy")],
      email: "rgw-user-1@example.com",
      quota_max_size_bytes: 1 * 1024 ** 3,
      quota_max_objects: 100,
      bucket_count: 0,
    }));
    createS3UserMock.mockResolvedValue(undefined);
    importS3UsersMock.mockResolvedValue(undefined);
    deleteS3UserMock.mockResolvedValue(undefined);
    listS3UserKeysMock.mockResolvedValue([
      {
        access_key_id: "AKIAEXAMPLE",
        status: "Active",
        created_at: "2026-10-01T12:00:00Z",
        is_ui_managed: false,
        is_active: true,
        is_private_access_managed: false,
        managed_connection_id: null,
      },
    ]);
    createS3UserKeyMock.mockResolvedValue({
      access_key_id: "AKIANEW",
      secret_access_key: "secret-once",
      created_at: "2026-10-02T12:00:00Z",
    });
    deleteS3UserKeyMock.mockResolvedValue(undefined);
    rotateS3UserKeysMock.mockResolvedValue(makeS3User());
    updateS3UserKeyStatusMock.mockResolvedValue(undefined);
  });

  it("shows the compact empty state when no RGW users exist", async () => {
    listS3UsersMock.mockResolvedValueOnce({
      items: [],
      total: 0,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    render(
      <MemoryRouter>
        <S3UsersPage />
      </MemoryRouter>
    );

    expect(await screen.findByText("No users.")).toBeInTheDocument();
    expect(screen.getByText("Manage standalone RGW users for direct access to Manager.")).toBeInTheDocument();
    expect(screen.queryByText("Import or create standalone RGW users to expose them to managers.")).not.toBeInTheDocument();
  });

  it("shows a tenant qualifier beside the RGW user name only for non-default tenants", async () => {
    listS3UsersMock.mockResolvedValueOnce({
      items: [
        makeS3User({
          name: "default-user",
          rgw_user_uid: "default-user",
          quota_max_size_bytes: 1 * 1024 ** 3,
          quota_max_objects: 100,
          bucket_count: 0,
        }),
        makeS3User({
          id: 6,
          name: "tenant-user",
          rgw_user_uid: "tenant-user-uid",
          rgw_tenant: "customer01",
          quota_max_size_bytes: 1 * 1024 ** 3,
          quota_max_objects: 100,
          bucket_count: 0,
        }),
      ],
      total: 2,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    render(
      <MemoryRouter>
        <S3UsersPage />
      </MemoryRouter>
    );

    const table = await screen.findByRole("table");
    expect(within(table).queryByRole("columnheader", { name: "Ceph tenant" })).not.toBeInTheDocument();
    expect(within(table).queryByText("(Default)")).not.toBeInTheDocument();
    const tenantLabel = within(table).getByText("(customer01)");
    expect(tenantLabel).toHaveClass("ui-caption");
    expect(within(tenantLabel.closest("td") as HTMLElement).getByText("tenant-user")).toBeInTheDocument();
  });

  it("shows the organization badge only for RGW users attached to an organization", async () => {
    listS3UsersMock.mockResolvedValueOnce({
      items: [
        makeS3User({ name: "scoped-user", organization_id: 7, organization_name: "Acme" }),
        makeS3User({
          id: 6,
          name: "global-user",
          rgw_user_uid: "global-user",
          organization_id: null,
          organization_name: null,
        }),
      ],
      total: 2,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    render(
      <MemoryRouter>
        <S3UsersPage />
      </MemoryRouter>
    );

    const table = await screen.findByRole("table");
    expect(within(table).getByLabelText("Organization: Acme")).toBeInTheDocument();
    expect(within(table).getAllByLabelText(/^Organization: /)).toHaveLength(1);
  });

  it("renders a truncated description line only when an RGW user has a description", async () => {
    listS3UsersMock.mockResolvedValueOnce({
      items: [
        makeS3User({ id: 5, name: "described-user", description: "Replication service identity" }),
        makeS3User({ id: 6, name: "plain-user", rgw_user_uid: "plain-user", description: null }),
      ],
      total: 2,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    render(
      <MemoryRouter>
        <S3UsersPage />
      </MemoryRouter>
    );

    const description = await screen.findByText("Replication service identity");
    expect(description).toHaveClass("md:truncate", "ui-caption");
    expect(description).toHaveAttribute("title", "Replication service identity");
    expect(within(description.closest("td") as HTMLElement).getByText("described-user")).toBeInTheDocument();
    const plainName = screen.getAllByText("plain-user").find((node) => node.tagName === "SPAN");
    expect(plainName).toBeDefined();
    const plainCell = plainName!.closest("td") as HTMLElement;
    expect(plainCell.querySelector(".ui-caption")).toBeNull();
  });

  it("tracks RGW user description edits as dirty and sends the normalized value", async () => {
    getS3UserMock.mockResolvedValueOnce(makeS3User({ description: "Existing context" }));
    updateS3UserMock.mockResolvedValueOnce(makeS3User({ description: "Updated context" }));
    render(
      <MemoryRouter>
        <S3UsersPage />
      </MemoryRouter>
    );

    await screen.findByText("rgw-user-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));

    const description = await screen.findByRole("textbox", { name: "Description" });
    expect(description).toHaveValue("Existing context");
    expect(screen.queryByRole("button", { name: "Save changes" })).not.toBeInTheDocument();

    fireEvent.change(description, { target: { value: "  Updated context  " } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(updateS3UserMock).toHaveBeenCalledOnce());
    expect(updateS3UserMock).toHaveBeenCalledWith(
      5,
      expect.objectContaining({ description: "Updated context" }),
    );
  });

  it("shows the organization in the RGW user editor metadata", async () => {
    getS3UserMock.mockResolvedValueOnce(makeS3User({ organization_id: 7, organization_name: "Acme" }));
    render(
      <MemoryRouter>
        <S3UsersPage />
      </MemoryRouter>
    );

    await screen.findByText("rgw-user-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));

    const metadata = await waitFor(() => {
      const dl = document.querySelector("dl");
      if (!dl) throw new Error("editor metadata not rendered yet");
      return dl;
    }, { timeout: 5_000 });
    expect(metadata).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Edit rgw-user-1" }, { timeout: 5_000 })).toBeInTheDocument();
    expect(within(metadata as HTMLElement).getByText("Organization")).toBeInTheDocument();
    expect(within(metadata as HTMLElement).getByText("Acme")).toBeInTheDocument();
  });

  it("keeps usage and quotas in General and exposes RGW user settings separately", async () => {
    adminS3UserStatsMock.mockReturnValue({
      stats: {
        total_bytes: 512 * 1024 ** 2,
        total_objects: 25,
        bucket_overview: {
          bucket_count: 4,
          non_empty_buckets: 3,
          empty_buckets: 1,
          avg_bucket_size_bytes: 128 * 1024 ** 2,
          avg_objects_per_bucket: 6.25,
        },
      },
      loading: false,
      error: null,
      reload: vi.fn(),
    });
    render(
      <MemoryRouter>
        <S3UsersPage />
      </MemoryRouter>
    );

    await screen.findByText("rgw-user-1");
    expect(screen.queryByRole("button", { name: "rgw-user-1" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));

    const generalPanel = await screen.findByRole("tabpanel", { name: "General" });
    expect(
      screen.getByText("Manage quotas, usage, UI associations, and Manager features for this RGW user.")
    ).toBeInTheDocument();
    expect(within(generalPanel).getByRole("heading", { name: "User details" })).toBeInTheDocument();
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
    expect(within(generalPanel).queryByLabelText("Ceph endpoint (locked)")).not.toBeInTheDocument();
    expect(within(generalPanel).getByRole("button", { name: "Done" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Save changes" })).not.toBeInTheDocument();
    expect(screen.getAllByText("UID").some((node) => node.tagName === "DT")).toBe(true);

    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((tab) => tab.textContent?.trim())).toEqual([
      "General",
      "User access",
      "Keys",
      "Settings",
      "Manager features",
    ]);
    const settingsTab = screen.getByRole("tab", { name: "Settings" });
    await waitFor(() => expect(settingsTab).toBeEnabled());
    fireEvent.click(settingsTab);
    const settingsPanel = screen.getByRole("tabpanel", { name: "Settings" });
    const settingsHeadings = within(settingsPanel).getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent);
    expect(settingsHeadings.slice(0, 2)).toEqual(["Services and monitoring", "Limits"]);
    expect(within(settingsPanel).getByLabelText("Max buckets")).toBeInTheDocument();
    expect(within(settingsPanel).queryByLabelText("Max users")).not.toBeInTheDocument();
  });

  it("loads RGW access keys in the edit workflow without exposing save actions", async () => {
    render(
      <MemoryRouter>
        <S3UsersPage />
      </MemoryRouter>
    );

    await screen.findByText("rgw-user-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    await waitFor(() => expect(screen.getByLabelText("Display name")).toBeEnabled());

    fireEvent.change(screen.getByLabelText("Display name"), { target: { value: "unsaved-name" } });
    expect(screen.getByRole("button", { name: "Save changes" })).toBeInTheDocument();

    const keysTab = screen.getByRole("tab", { name: "Keys" });
    fireEvent.click(keysTab);

    expect(await screen.findByText("AKIAEXAMPLE")).toBeInTheDocument();
    expect(listS3UserKeysMock).toHaveBeenCalledWith(5);
    expect(screen.getByRole("button", { name: "New key" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save changes" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "General" }));
    expect(screen.getByLabelText("Display name")).toHaveValue("unsaved-name");
    expect(screen.getByRole("button", { name: "Save changes" })).toBeInTheDocument();
  });

  it("keeps asynchronously loaded quotas in the server baseline", async () => {
    listS3UsersMock.mockResolvedValueOnce({
      items: [
        makeS3User({
          tags: [makeTag(601, "legacy")],
          email: "rgw-user-1@example.com",
          quota_max_size_bytes: null,
          quota_max_objects: null,
          bucket_count: 0,
        }),
      ],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });
    getS3UserMock.mockResolvedValueOnce(makeS3User({
      quota_max_size_bytes: 2 * 1024 ** 3,
      quota_max_objects: 200,
    }));

    render(
      <MemoryRouter>
        <S3UsersPage />
      </MemoryRouter>
    );

    await screen.findByText("rgw-user-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));

    await waitFor(() => expect(screen.getByLabelText("Storage quota")).toHaveValue(2));
    expect(screen.getByLabelText("Object quota")).toHaveValue(200);
    expect(screen.getByRole("button", { name: "Done" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save changes" })).not.toBeInTheDocument();
  });

  it("always loads RGW user detail and uses it as the limit baseline", async () => {
    listS3UsersMock.mockResolvedValueOnce({
      items: [makeS3User({ max_buckets: 5 })],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });
    getS3UserMock.mockResolvedValueOnce(makeS3User({ max_buckets: 17 }));
    updateS3UserMock.mockResolvedValueOnce(makeS3User({ max_buckets: null }));

    render(<MemoryRouter><S3UsersPage /></MemoryRouter>);
    await screen.findByText("rgw-user-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    await waitFor(() => expect(getS3UserMock).toHaveBeenCalledWith(5, { include_quota: true }));
    const settingsTab = screen.getByRole("tab", { name: "Settings" });
    await waitFor(() => expect(settingsTab).toBeEnabled());
    fireEvent.click(settingsTab);
    expect(await screen.findByLabelText("Max buckets")).toHaveValue(17);

    fireEvent.change(screen.getByLabelText("Max buckets"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(updateS3UserMock).toHaveBeenCalledOnce());
    expect(updateS3UserMock).toHaveBeenCalledWith(5, expect.objectContaining({ max_buckets: null }));
    expect(screen.getByLabelText("Max buckets")).toHaveValue(null);
  });

  it("validates edited RGW user quotas across tabs and preserves zero values", async () => {
    render(<MemoryRouter><S3UsersPage /></MemoryRouter>);
    await screen.findByText("rgw-user-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));

    const storageQuota = await screen.findByLabelText("Storage quota");
    const objectQuota = screen.getByLabelText("Object quota");
    await waitFor(() => expect(objectQuota).toBeEnabled());
    fireEvent.change(storageQuota, { target: { value: "-1" } });
    fireEvent.change(objectQuota, { target: { value: "1.5" } });
    fireEvent.click(screen.getByRole("tab", { name: "Settings" }));
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(screen.getByRole("tab", { name: "General" })).toHaveAttribute("aria-selected", "true"));
    const visibleStorageQuota = screen.getByLabelText("Storage quota");
    await waitFor(() => expect(visibleStorageQuota).toHaveFocus());
    expect(visibleStorageQuota).toHaveAccessibleDescription("Enter a non-negative storage quota within the supported range.");
    expect(screen.getByLabelText("Object quota")).toHaveAccessibleDescription("Enter a non-negative whole number within the supported range.");
    expect(updateS3UserMock).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText("Storage quota"), { target: { value: "0" } });
    fireEvent.change(screen.getByLabelText("Object quota"), { target: { value: "0" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(updateS3UserMock).toHaveBeenCalledOnce());
    expect(updateS3UserMock).toHaveBeenCalledWith(5, expect.objectContaining({ quota_max_size_bytes: 0, quota_max_objects: 0 }));
  });

  it("switches to Settings and focuses an invalid RGW user limit", async () => {
    render(<MemoryRouter><S3UsersPage /></MemoryRouter>);
    await screen.findByText("rgw-user-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const settingsTab = screen.getByRole("tab", { name: "Settings" });
    await waitFor(() => expect(settingsTab).toBeEnabled());
    fireEvent.click(settingsTab);
    const maxBuckets = await screen.findByLabelText("Max buckets");
    fireEvent.change(maxBuckets, { target: { value: "-1" } });
    fireEvent.click(screen.getByRole("tab", { name: "General" }));
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(settingsTab).toHaveAttribute("aria-selected", "true"));
    await waitFor(() => expect(screen.getByLabelText("Max buckets")).toHaveFocus());
    expect(screen.getByLabelText("Max buckets")).toHaveAccessibleDescription("Max buckets must be a non-negative integer.");
    expect(updateS3UserMock).not.toHaveBeenCalled();
  });

  it("keeps service overrides editable when RGW user limit permissions are unavailable", async () => {
    getStorageEndpointMock.mockResolvedValueOnce({
      id: 10,
      name: "ceph-main",
      provider: "ceph",
      is_default: true,
      capabilities: { admin: true },
      admin_ops_permissions: { users_write: false, buckets_write: true },
    });
    render(<MemoryRouter><S3UsersPage /></MemoryRouter>);
    await screen.findByText("rgw-user-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const settingsTab = screen.getByRole("tab", { name: "Settings" });
    await waitFor(() => expect(settingsTab).toBeEnabled());
    fireEvent.click(settingsTab);

    await waitFor(() => expect(screen.getByLabelText("Max buckets")).toBeDisabled());
    expect(within(featureOverrideGroup("Bucket composition statistics")).getByRole("radio", { name: "Enabled" })).toBeEnabled();
    selectFeatureOverride("Bucket composition statistics", "Enabled");
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(updateS3UserMock).toHaveBeenCalledOnce());
    expect(updateS3UserMock.mock.calls[0]?.[1]).toEqual(expect.objectContaining({ allow_bucket_usage_stats: true }));
  });

  it("does not mark the create draft dirty when the default endpoint loads after opening", async () => {
    let resolveEndpoints!: (value: unknown[]) => void;
    listStorageEndpointsMock.mockReturnValueOnce(
      new Promise((resolve) => {
        resolveEndpoints = resolve;
      }),
    );

    render(
      <MemoryRouter>
        <S3UsersPage />
      </MemoryRouter>
    );

    fireEvent.click(await screen.findByRole("button", { name: "Create user" }));
    const form = await screen.findByRole("form", { name: "Create RGW user" });

    await act(async () => {
      resolveEndpoints([
        {
          id: 10,
          name: "ceph-main",
          provider: "ceph",
          is_default: true,
          capabilities: { admin: true },
        },
      ]);
    });
    await waitFor(() => expect(within(form).getByLabelText("Ceph endpoint *")).toHaveValue("10"));

    fireEvent.click(within(form).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog", { name: /Discard/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Create RGW user" })).not.toBeInTheDocument();
  });

  it("links each RGW user to its filtered access review", async () => {
    render(
      <MemoryRouter>
        <S3UsersPage />
      </MemoryRouter>
    );
    expect(await screen.findByRole("link", { name: "Review access" })).toHaveAttribute(
      "href",
      "/admin/access-audit?scope=rgw_user&target_id=5",
    );
  });

  it("renders direct UI users and UI groups in the combined listing column", async () => {
    listS3UsersMock.mockResolvedValueOnce({
      items: [
        makeS3User({
          email: "rgw-user-1@example.com",
          user_links: [{
            user_id: 33,
            user_email: "ui33@example.com",
            user_full_name: null,
            user_avatar: null,
            manager_access: true,
            allow_manager_browser_data_access: false,
          }],
          group_links: [{
            group_id: 31,
            group_name: "Storage Group",
            group_description: null,
            group_avatar: null,
            manager_access: true,
            allow_manager_browser_data_access: false,
          }],
          quota_max_size_bytes: 1 * 1024 ** 3,
          quota_max_objects: 100,
          bucket_count: 0,
        }),
      ],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    render(
      <MemoryRouter>
        <S3UsersPage />
      </MemoryRouter>
    );

    expect(await screen.findByRole("columnheader", { name: "UI Users / Groups" })).toBeInTheDocument();
    const table = screen.getByRole("table");
    expect(table).toHaveClass("responsive-data-table");
    const userName = await within(table).findByText("rgw-user-1");
    expect(userName.closest("td")).toHaveAttribute("data-mobile-primary", "true");
    expect(within(table).getByText("rgw-uid-1").closest("td")).toHaveAttribute("data-label", "UID");
    expect(within(table).getByText("ceph-main").closest("td")).toHaveAttribute("data-label", "Endpoint");
    const associations = await screen.findByLabelText("2 linked principals");
    await waitFor(() => {
      expect(associations).toHaveAccessibleDescription(
        "Linked principals (2)\nUI user: ui33@example.com\nUI group: Storage Group",
      );
    });
    expect(associations).toBeInTheDocument();
    expect(associations.querySelector(".rounded-lg")).toBeInTheDocument();
    expect(associations.closest("td")).toHaveAttribute("data-label", "UI Users / Groups");
    expect(within(table).getByRole("button", { name: "Edit" }).closest("td")).toHaveAttribute("data-mobile-actions", "true");
    expect(within(table).queryByRole("link", { name: "Keys" })).not.toBeInTheDocument();
  });

  it("requests default sorting and toggles RGW user table headers", async () => {
    listS3UsersMock.mockResolvedValue({
      items: [
        makeS3User({
          email: "rgw-user-1@example.com",
          quota_max_size_bytes: 1 * 1024 ** 3,
          quota_max_objects: 100,
          bucket_count: 0,
        }),
      ],
      total: 30,
      page: 1,
      page_size: 25,
      has_next: true,
    });

    render(
      <MemoryRouter>
        <S3UsersPage />
      </MemoryRouter>
    );

    await screen.findByText("rgw-user-1");
    await waitFor(() => {
      expect(listS3UsersMock).toHaveBeenCalledWith(
        expect.objectContaining({
          page: 1,
          sort_by: "name",
          sort_dir: "asc",
        })
      );
    });

    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    await waitFor(() => {
      expect(listS3UsersMock).toHaveBeenLastCalledWith(
        expect.objectContaining({
          page: 2,
          sort_by: "name",
          sort_dir: "asc",
        })
      );
    });

    fireEvent.click(screen.getByRole("button", { name: /Name/ }));

    await waitFor(() => {
      expect(listS3UsersMock).toHaveBeenLastCalledWith(
        expect.objectContaining({
          page: 1,
          sort_by: "name",
          sort_dir: "desc",
        })
      );
    });

    fireEvent.click(screen.getByRole("button", { name: /UID/ }));

    await waitFor(() => {
      expect(listS3UsersMock).toHaveBeenLastCalledWith(
        expect.objectContaining({
          page: 1,
          sort_by: "uid",
          sort_dir: "desc",
        })
      );
    });
  });

  it("keeps linked UI user changes across tabs and submits canonical user links", async () => {
    render(
      <MemoryRouter>
        <S3UsersPage />
      </MemoryRouter>
    );

    await screen.findByText("rgw-user-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));

    expect(screen.queryByRole("button", { name: "Tags" })).not.toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Add a tag for this RGW user" })).toBeInTheDocument();

    fireEvent.click(await screen.findByRole("tab", { name: "User access" }));

    fireEvent.click(screen.getByRole("button", { name: "Add UI users" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: "ui33@example.com" }));
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));

    fireEvent.click(screen.getByRole("tab", { name: "General" }));
    fireEvent.click(screen.getByRole("tab", { name: "User access" }));

    expect(screen.getByText("ui33@example.com")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => {
      expect(updateS3UserMock).toHaveBeenCalled();
    });

    const lastCall = updateS3UserMock.mock.calls.at(-1);
    expect(lastCall?.[0]).toBe(5);
    expect(lastCall?.[1]).toEqual(
      expect.objectContaining({
        tags: [expect.objectContaining({ label: "legacy", color_key: "neutral" })],
        user_links: [
          {
            user_id: 33,
            manager_access: true,
            allow_manager_browser_data_access: false,
          },
        ],
      })
    );
  });

  it("keeps linked UI group changes across tabs and submits canonical group links", async () => {
    render(
      <MemoryRouter>
        <S3UsersPage />
      </MemoryRouter>
    );

    await screen.findByText("rgw-user-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));

    fireEvent.click(await screen.findByRole("tab", { name: "User access" }));
    expect(screen.getByText("No user access is linked yet.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Add UI groups" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: "Storage Group" }));
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));

    fireEvent.click(screen.getByRole("tab", { name: "General" }));
    fireEvent.click(screen.getByRole("tab", { name: "User access" }));
    expect(screen.getByText("Storage Group")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => {
      expect(updateS3UserMock).toHaveBeenCalled();
    });

    const lastCall = updateS3UserMock.mock.calls.at(-1);
    expect(lastCall?.[0]).toBe(5);
    expect(lastCall?.[1]).toEqual(
      expect.objectContaining({
        group_links: [
          {
            group_id: 31,
            manager_access: true,
            allow_manager_browser_data_access: false,
          },
        ],
      })
    );
  });

  it("submits Manager feature grants from the S3 user edit tab", async () => {
    render(
      <MemoryRouter>
        <S3UsersPage />
      </MemoryRouter>
    );

    await screen.findByText("rgw-user-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.click(await screen.findByRole("tab", { name: "Manager features" }));

    const dataAccessSection = screen.getByRole("region", { name: "Data access" });
    const usageSection = screen.getByRole("region", { name: "Usage and metrics" });
    const extensionsSection = screen.getByRole("region", { name: "Access-key extensions" });
    const multisiteSection = screen.getByRole("region", { name: "RGW multisite" });
    const privilegedSection = screen.getByRole("region", { name: "Privileged Ceph operations" });
    expect(within(dataAccessSection).getByRole("radiogroup", { name: "Manager Browser data access" })).toBeInTheDocument();
    expect(within(usageSection).getByRole("radiogroup", { name: "RGW traffic and usage metrics" })).toBeInTheDocument();
    expect(within(extensionsSection).getByRole("radiogroup", { name: "Access-key names and notes" })).toBeInTheDocument();
    expect(within(extensionsSection).getByRole("radiogroup", { name: "Access-key expiration" })).toBeInTheDocument();
    expect(within(extensionsSection).queryByRole("radiogroup", { name: "Bucket quota management" })).not.toBeInTheDocument();
    expect(within(privilegedSection).getByRole("radiogroup", { name: "Bucket quota management" })).toBeInTheDocument();
    expect(within(privilegedSection).getByRole("radiogroup", { name: "Ceph S3 User keys" })).toBeInTheDocument();
    expect(within(privilegedSection).queryByRole("radiogroup", { name: "Managed private connection provisioning" })).not.toBeInTheDocument();
    expect(within(multisiteSection).getByRole("radiogroup", { name: "Endpoint switching" })).toBeInTheDocument();
    expect(within(privilegedSection).queryByRole("radiogroup", { name: "Access-key names and notes" })).not.toBeInTheDocument();
    expect(screen.getByText("Manages RGW User keys in Manager; storage and endpoint permissions remain required.")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Ceph S3 User keys: information" })).not.toBeInTheDocument();
    expectInheritedFeatureOverride("Manager Browser data access");
    expectInheritedFeatureOverride("RGW traffic and usage metrics");
    expectInheritedFeatureOverride("Bucket quota management");
    expectInheritedFeatureOverride("Ceph S3 User keys");
    expectInheritedFeatureOverride("Endpoint switching");
    selectFeatureOverride("Manager Browser data access", "Enabled");
    selectFeatureOverride("RGW traffic and usage metrics", "Enabled");
    selectFeatureOverride("Bucket quota management", "Enabled");
    selectFeatureOverride("Ceph S3 User keys", "Enabled");
    selectFeatureOverride("Endpoint switching", "Enabled");
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => {
      expect(updateS3UserMock).toHaveBeenCalled();
    });

    const lastCall = updateS3UserMock.mock.calls.at(-1);
    expect(lastCall?.[1]).toEqual(
      expect.objectContaining({
        allow_manager_browser_data_access_for_all_admins: true,
        allow_rgw_usage_metrics: true,
        allow_bucket_quota_management: true,
        allow_access_key_management: true,
        allow_multisite_endpoint_switching: true,
      })
    );
  });

  it("submits bucket composition service overrides from the Settings tab", async () => {
    render(
      <MemoryRouter>
        <S3UsersPage />
      </MemoryRouter>
    );

    await screen.findByText("rgw-user-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const settingsTab = screen.getByRole("tab", { name: "Settings" });
    await waitFor(() => expect(settingsTab).toBeEnabled());
    fireEvent.click(settingsTab);
    expectInheritedFeatureOverride("Bucket composition statistics");
    expectInheritedFeatureOverride("Automatic bucket composition collection");
    selectFeatureOverride("Bucket composition statistics", "Enabled");
    selectFeatureOverride("Automatic bucket composition collection", "Enabled");
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(updateS3UserMock).toHaveBeenCalled());
    expect(updateS3UserMock.mock.calls.at(-1)?.[1]).toEqual(
      expect.objectContaining({
        allow_bucket_usage_stats: true,
        allow_bucket_usage_stats_collection: true,
      }),
    );
  });

  it("preserves inherited Manager feature choices when saving an unrelated identity change", async () => {
    render(<MemoryRouter><S3UsersPage /></MemoryRouter>);
    await screen.findByText("rgw-user-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.click(await screen.findByRole("tab", { name: "Manager features" }));
    for (const name of ["Manager Browser data access", "RGW traffic and usage metrics", "Access-key names and notes", "Access-key expiration", "Bucket quota management", "Ceph S3 User keys", "Endpoint switching"])
      expectInheritedFeatureOverride(name);
    fireEvent.click(screen.getByRole("tab", { name: "General" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Display name" }), { target: { value: "renamed-user" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(updateS3UserMock).toHaveBeenCalled());
    expect(updateS3UserMock.mock.calls.at(-1)?.[1]).toEqual(expect.objectContaining({
      allow_bucket_quota_management: null, allow_access_key_management: null, allow_access_key_metadata: null,
      allow_access_key_expiration: null, allow_rgw_usage_metrics: null,
      allow_manager_browser_data_access_for_all_admins: null,
      allow_multisite_endpoint_switching: null,
    }));
  });

  it("clears the optional RGW user email with an explicit null update", async () => {
    render(<MemoryRouter><S3UsersPage /></MemoryRouter>);
    await screen.findByText("rgw-user-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));

    fireEvent.change(await screen.findByRole("textbox", { name: "Email" }), {
      target: { value: "" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(updateS3UserMock).toHaveBeenCalled());
    expect(updateS3UserMock.mock.calls.at(-1)?.[1]).toEqual(
      expect.objectContaining({ email: null }),
    );
  });

  it("lets ui_admin submit Manager feature grants from S3 user edits", async () => {
    setSessionUserCache({ id: 2, role: "ui_admin" });

    render(
      <MemoryRouter>
        <S3UsersPage />
      </MemoryRouter>
    );

    await screen.findByText("rgw-user-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.click(await screen.findByRole("tab", { name: "Manager features" }));

    expectInheritedFeatureOverride("Bucket quota management");
    expectInheritedFeatureOverride("Ceph S3 User keys");
    selectFeatureOverride("Bucket quota management", "Enabled");
    selectFeatureOverride("Ceph S3 User keys", "Enabled");

    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => {
      expect(updateS3UserMock).toHaveBeenCalled();
    });

    const lastCall = updateS3UserMock.mock.calls.at(-1);
    expect(lastCall?.[1]).toEqual(
      expect.objectContaining({
        allow_bucket_quota_management: true,
        allow_access_key_management: true,
      })
    );
  });

  it("creates a user with tags", async () => {
    render(
      <MemoryRouter>
        <S3UsersPage />
      </MemoryRouter>
    );

    fireEvent.click(await screen.findByRole("button", { name: "Create user" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("heading", { name: "User details" })).toBeInTheDocument();
    expect(within(dialog).getByRole("heading", { name: "Quotas" })).toBeInTheDocument();
    const nameInput = dialog.querySelector("input[required]") as HTMLInputElement | null;
    if (!nameInput) {
      throw new Error("User name input not found");
    }
    expect(nameInput).toHaveClass("ui-control");
    expect(within(dialog).getByLabelText("UID (optional)")).toHaveClass("ui-control");
    expect(within(dialog).queryByLabelText("Ceph tenant (optional)")).not.toBeInTheDocument();
    expect(within(dialog).getByLabelText("Ceph endpoint *")).toHaveClass("ui-control");
    expect(within(dialog).getByLabelText("Email")).toHaveClass("ui-control");
    expect(within(dialog).getByLabelText("Storage quota")).toHaveClass("ui-control");
    expect(within(dialog).getByLabelText("Storage quota unit")).toHaveClass("ui-control");
    expect(within(dialog).getByLabelText("Object quota")).toHaveClass("ui-control");
    expect(nameInput.closest(".grid")).toHaveClass("md:grid-cols-2");
    fireEvent.change(nameInput, { target: { value: "tagged-user" } });
    const tagInput = within(dialog).getByRole("textbox", { name: "Add a tag for this RGW user" });
    fireEvent.change(tagInput, {
      target: { value: "finance" },
    });
    fireEvent.keyDown(tagInput, { key: "Enter", code: "Enter" });
    await waitFor(() => {
      expect(within(dialog).getByRole("button", { name: "Create user" })).toBeEnabled();
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Create user" }));

    await waitFor(() => {
      expect(createS3UserMock).toHaveBeenCalled();
    });
    expect(createS3UserMock).toHaveBeenCalledWith(
      expect.objectContaining({
        name: "tagged-user",
        rgw_tenant: "",
        tags: [expect.objectContaining({ label: "finance", color_key: "neutral" })],
      })
    );
  });

  it("shows and submits the user tenant only when managed tenant creation is enabled", async () => {
    managedTenantCreationEnabled = true;
    render(
      <MemoryRouter>
        <S3UsersPage />
      </MemoryRouter>
    );

    fireEvent.click(await screen.findByRole("button", { name: "Create user" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Display name *"), {
      target: { value: "tenant-user" },
    });
    fireEvent.change(within(dialog).getByLabelText("UID (optional)"), {
      target: { value: "tenant-user" },
    });
    fireEvent.change(within(dialog).getByLabelText("Ceph tenant (optional)"), {
      target: { value: "team_a" },
    });
    await waitFor(() =>
      expect(within(dialog).getByRole("button", { name: "Create user" })).toBeEnabled()
    );
    fireEvent.click(within(dialog).getByRole("button", { name: "Create user" }));

    await waitFor(() => expect(createS3UserMock).toHaveBeenCalled());
    expect(createS3UserMock).toHaveBeenCalledWith(
      expect.objectContaining({
        name: "tenant-user",
        uid: "tenant-user",
        rgw_tenant: "team_a",
      })
    );
  });

  it("keeps tagged users visible with exact quick filter mode", async () => {
    listS3UsersMock.mockImplementation((params?: { search?: string; search_exact?: boolean }) => {
      const taggedUser = makeS3User({
        tags: [makeTag(601, "legacy")],
        email: "rgw-user-1@example.com",
        quota_max_size_bytes: 1 * 1024 ** 3,
        quota_max_objects: 100,
        bucket_count: 0,
      });
      const plainUser = makeS3User({
        id: 6,
        name: "rgw-user-2",
        rgw_user_uid: "rgw-uid-2",
        email: "rgw-user-2@example.com",
        quota_max_size_bytes: 1 * 1024 ** 3,
        quota_max_objects: 100,
        bucket_count: 0,
      });
      const items = params?.search === "legacy" ? [taggedUser] : [taggedUser, plainUser];
      return Promise.resolve({
        items,
        total: items.length,
        page: 1,
        page_size: 25,
        has_next: false,
      });
    });

    render(
      <MemoryRouter>
        <S3UsersPage />
      </MemoryRouter>
    );

    await screen.findByText("rgw-user-1");
    await screen.findByText("rgw-user-2");

    const searchInput = screen.getByLabelText("Search");
    expect(searchInput).toHaveAttribute("type", "search");
    expect(searchInput).toHaveAttribute("placeholder", "Search by name, UID, email, group, or tag");

    fireEvent.click(screen.getByLabelText("Toggle filter match mode"));
    fireEvent.change(searchInput, {
      target: { value: "legacy" },
    });

    await waitFor(() => {
      expect(listS3UsersMock).toHaveBeenLastCalledWith(
        expect.objectContaining({
          search: "legacy",
          search_exact: true,
          page_size: 25,
          sort_by: "name",
          sort_dir: "asc",
        })
      );
    });
    expect(screen.getByText("rgw-user-1")).toBeInTheDocument();
    expect(screen.queryByText("rgw-user-2")).not.toBeInTheDocument();
    expect(screen.getByText("legacy").parentElement?.className).toContain("text-[10px]");
  });
  it.each([
    [null, "Bucket ownership could not be verified. RGW deletion is unavailable, but you can still remove this user from BucketReef."],
    [2, "This RGW user still has linked resources. Remove owned buckets before deleting it from RGW."],
  ])("blocks RGW deletion when the owned-bucket count is %s", async (bucket_count, warning) => {
    getS3UserWithBucketsMock.mockResolvedValueOnce({ id: 5, name: "rgw-user-1", rgw_user_uid: "rgw-uid-1", bucket_count });
    render(<MemoryRouter><S3UsersPage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Delete rgw-user-1" }));
    expect(dialog.getByRole("checkbox", { name: "Also delete RGW user rgw-uid-1" })).toBeDisabled();
    expect(dialog.getByText(warning)).toBeInTheDocument();
    expect(dialog.getByText("Buckets:", { exact: false })).toHaveTextContent(
      `Buckets:${bucket_count ?? "unknown"}`,
    );
    expect(deleteS3UserMock).not.toHaveBeenCalled();
    fireEvent.click(dialog.getByRole("button", { name: "Delete user" }));
    await waitFor(() => expect(deleteS3UserMock).toHaveBeenCalledWith(5, { deleteRgw: false }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("keeps the selected RGW deletion and an actionable error through a protected retry", async () => {
    getS3UserWithBucketsMock.mockResolvedValueOnce({ id: 5, name: "rgw-user-1", rgw_user_uid: "rgw-uid-1", bucket_count: 0 });
    deleteS3UserMock.mockRejectedValueOnce(new Error("RGW refused deletion"));
    render(<MemoryRouter><S3UsersPage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Delete rgw-user-1" }));
    const choice = dialog.getByRole("checkbox", { name: "Also delete RGW user rgw-uid-1" });
    expect(choice).not.toBeChecked();
    fireEvent.click(choice);
    fireEvent.click(dialog.getByRole("button", { name: "Delete user" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent("RGW refused deletion");
    expect(choice).toBeChecked();
    let resolve!: () => void;
    deleteS3UserMock.mockReturnValueOnce(new Promise<void>(done => { resolve = done; }));
    const confirm = dialog.getByRole("button", { name: "Delete user" });
    fireEvent.click(confirm);
    fireEvent.click(confirm);
    expect(choice).toBeDisabled();
    expect(dialog.getByRole("button", { name: "Cancel" })).toBeDisabled();
    expect(dialog.getByRole("button", { name: "Close modal" })).toBeDisabled();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(deleteS3UserMock).toHaveBeenCalledTimes(2);
    expect(deleteS3UserMock).toHaveBeenLastCalledWith(5, { deleteRgw: true });
    await act(async () => resolve());
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("validates creation fields before sending and retains the pending draft after failure", async () => {
    render(<MemoryRouter><S3UsersPage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", {name: "Create user"}));
    const form = await screen.findByRole("form", {name: "Create RGW user"});
    const fields = within(form);
    const submit = fields.getByRole("button", {name: "Create user"});
    await waitFor(() => expect(submit).toBeEnabled());
    const name = fields.getByLabelText("Display name *");
    fireEvent.change(name, {target: {value: "   "}});
    fireEvent.submit(form);
    expect(await fields.findByText("Enter a name.")).toBeInTheDocument();
    await waitFor(() => expect(name).toHaveFocus());
    expect(createS3UserMock).not.toHaveBeenCalled();
    fireEvent.change(name, {target: {value: "Test RGW identity"}});
    expect(name).not.toHaveAttribute("aria-invalid", "true");
    fireEvent.change(fields.getByLabelText("Email"), {target: {value: "invalid-email"}});
    fireEvent.change(fields.getByLabelText("Object quota"), {target: {value: "1.5"}});
    fireEvent.submit(form);
    expect(fields.getByLabelText("Email")).toHaveAccessibleDescription("Enter a valid email address.");
    expect(fields.getByLabelText("Object quota")).toHaveAttribute("aria-invalid", "true");
    expect(createS3UserMock).not.toHaveBeenCalled();
    fireEvent.change(fields.getByLabelText("Email"), {target: {value: "contact@example.test"}});
    fireEvent.change(fields.getByLabelText("Object quota"), {target: {value: "0"}});
    fireEvent.change(fields.getByLabelText("Storage quota"), {target: {value: "0.5"}});
    fireEvent.change(fields.getByLabelText("Storage quota unit"), {target: {value: "TiB"}});
    let reject!: (error: Error) => void;
    createS3UserMock.mockReturnValueOnce(new Promise((_, fail) => {reject = fail;}));
    fireEvent.submit(form);
    fireEvent.submit(form);
    expect(createS3UserMock).toHaveBeenCalledTimes(1);
    for (const control of Array.from(form.querySelectorAll("input,select,textarea,button"))) expect(control).toBeDisabled();
    expect(screen.getByRole("button", {name: "Close modal"})).toBeDisabled();
    await act(async () => reject(new Error("Fixture creation refused")));
    expect(await fields.findByText("Fixture creation refused")).toHaveAttribute("role", "alert");
    expect(name).toHaveValue("Test RGW identity");
    fireEvent.submit(form);
    await waitFor(() => expect(createS3UserMock).toHaveBeenCalledTimes(2));
    expect(createS3UserMock.mock.calls[1]).toEqual(createS3UserMock.mock.calls[0]);
    expect(createS3UserMock).toHaveBeenLastCalledWith(expect.objectContaining({name: "Test RGW identity", quota_max_size_bytes: 0.5 * 1024 ** 4, quota_max_objects: 0, storage_endpoint_id: 10}));
    await waitFor(() => expect(screen.queryByRole("form", {name: "Create RGW user"})).not.toBeInTheDocument());
  });

  it("validates import identifiers inline and freezes the same payload through a retry", async () => {
    managedTenantCreationEnabled = true;
    render(<MemoryRouter><S3UsersPage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", {name: "Import"}));
    const dialog = screen.getByRole("dialog", {name: "Import RGW users"});
    const form = await screen.findByRole("form", {name: "Import RGW users"});
    expect(dialog).toContainElement(form);
    const fields = within(form), text = fields.getByLabelText("RGW user IDs");
    await waitFor(() => expect(fields.getByRole("button", {name: "Import"})).toBeEnabled());
    fireEvent.submit(form);
    expect(text).toHaveAccessibleDescription("Enter at least one identifier.");
    fireEvent.change(text, {target: {value: "tenant$"}});
    fireEvent.submit(form);
    expect(text).toHaveAccessibleDescription("Invalid identifiers: tenant$");
    expect(importS3UsersMock).not.toHaveBeenCalled();
    fireEvent.change(text, {target: {value: "tenant$user-alpha\nuser-beta"}});
    expect(text).not.toHaveAttribute("aria-invalid", "true");
    let reject!: (error: Error) => void;
    importS3UsersMock.mockReturnValueOnce(new Promise((_, fail) => {reject = fail;}));
    fireEvent.submit(form);
    fireEvent.submit(form);
    expect(importS3UsersMock).toHaveBeenCalledTimes(1);
    expect(text).toBeDisabled();
    expect(fields.getByRole("combobox")).toBeDisabled();
    expect(fields.getByRole("button", {name: "Cancel"})).toBeDisabled();
    expect(within(dialog).getByRole("button", {name: "Close modal"})).toBeDisabled();
    await act(async () => reject(new Error("Fixture import refused")));
    expect(await fields.findByText("Fixture import refused")).toHaveAttribute("role", "alert");
    expect(text).toHaveValue("tenant$user-alpha\nuser-beta");
    fireEvent.submit(form);
    await waitFor(() => expect(importS3UsersMock).toHaveBeenCalledTimes(2));
    expect(importS3UsersMock.mock.calls[1]).toEqual(importS3UsersMock.mock.calls[0]);
    expect(importS3UsersMock).toHaveBeenLastCalledWith([{uid: "tenant$user-alpha", storage_endpoint_id: 10}, {uid: "user-beta", storage_endpoint_id: 10}]);
    await waitFor(() => expect(text).toHaveValue(""));
    expect(text).not.toHaveAttribute("aria-invalid", "true");
    fireEvent.click(fields.getByRole("button", {name: "Cancel"}));
    expect(screen.queryByText("Discard changes?")).not.toBeInTheDocument();
    expect(screen.queryByRole("form", {name: "Import RGW users"})).not.toBeInTheDocument();
  });

  it("blocks tenant-qualified imports while managed RGW tenant creation is disabled", async () => {
    render(<MemoryRouter><S3UsersPage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", {name: "Import"}));
    const form = await screen.findByRole("form", {name: "Import RGW users"});
    const fields = within(form);
    const text = fields.getByLabelText("RGW user IDs");
    expect(fields.getByText(/for the default tenant/)).toBeInTheDocument();
    await waitFor(() => expect(fields.getByRole("button", {name: "Import"})).toBeEnabled());
    fireEvent.change(text, {target: {value: "tenant$user-alpha"}});
    fireEvent.submit(form);
    expect(text).toHaveAccessibleDescription("Tenant-qualified RGW user IDs require Managed RGW tenant creation.");
    expect(importS3UsersMock).not.toHaveBeenCalled();
  });

  it("keeps endpoint capability failures visible and prevents creating or importing", async () => {
    getStorageEndpointMock.mockResolvedValue({id: 10, provider: "ceph", admin_ops_permissions: {accounts_write: false, users_write: false}});
    render(<MemoryRouter><S3UsersPage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", {name: "Create user"}));
    let form = await screen.findByRole("form", {name: "Create RGW user"});
    await within(form).findByText(/Selected endpoint does not allow this operation/);
    expect(within(form).getByRole("button", {name: "Create user"})).toBeDisabled();
    fireEvent.submit(form);
    expect(createS3UserMock).not.toHaveBeenCalled();
    fireEvent.click(within(form).getByRole("button", {name: "Cancel"}));
    fireEvent.click(screen.getByRole("button", {name: "Import"}));
    form = await screen.findByRole("form", {name: "Import RGW users"});
    await within(form).findByText(/Selected endpoint does not allow this operation/);
    expect(within(form).getByRole("button", {name: "Import"})).toBeDisabled();
    fireEvent.submit(form);
    expect(importS3UsersMock).not.toHaveBeenCalled();
  });

  it("blocks cross-page navigation while an RGW user edit is dirty and discards on confirm", async () => {
    const router = renderWithRouter();
    await screen.findByText("rgw-user-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const description = await screen.findByRole("textbox", { name: "Description" });
    fireEvent.change(description, { target: { value: "Dirty context" } });

    fireEvent.click(screen.getByRole("button", { name: "Go elsewhere" }));
    const dialog = await screen.findByRole("dialog", { name: "Discard changes?" });
    expect(router.state.location.pathname).toBe("/admin/s3-users");

    fireEvent.click(within(dialog).getByRole("button", { name: "Keep editing" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Discard changes?" })).not.toBeInTheDocument());
    expect(router.state.location.pathname).toBe("/admin/s3-users");
    expect(screen.getByRole("textbox", { name: "Description" })).toHaveValue("Dirty context");

    fireEvent.click(screen.getByRole("button", { name: "Go elsewhere" }));
    const confirmDialog = await screen.findByRole("dialog", { name: "Discard changes?" });
    fireEvent.click(within(confirmDialog).getByRole("button", { name: "Discard changes" }));
    expect(await screen.findByText("Elsewhere page")).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Description" })).not.toBeInTheDocument();
  });

  it("blocks cross-page navigation while a new RGW user draft is dirty", async () => {
    const router = renderWithRouter();
    await screen.findByText("rgw-user-1");
    fireEvent.click(await screen.findByRole("button", { name: "Create user" }));
    const form = await screen.findByRole("form", { name: "Create RGW user" });
    fireEvent.change(within(form).getByLabelText("Display name *"), { target: { value: "draft-user" } });

    fireEvent.click(screen.getByRole("button", { name: "Go elsewhere" }));
    const dialog = await screen.findByRole("dialog", { name: "Discard changes?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Keep editing" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Discard changes?" })).not.toBeInTheDocument());
    expect(within(screen.getByRole("form", { name: "Create RGW user" })).getByLabelText("Display name *"))
      .toHaveValue("draft-user");
    expect(router.state.location.pathname).toBe("/admin/s3-users");
  });

  it("keeps discard disabled while an RGW user save is running", async () => {
    let finishSave!: (user: S3User) => void;
    updateS3UserMock.mockImplementationOnce(() => new Promise<S3User>((resolve) => { finishSave = resolve; }));
    renderWithRouter();
    await screen.findByText("rgw-user-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const description = await screen.findByRole("textbox", { name: "Description" });
    fireEvent.change(description, { target: { value: "Saving context" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(updateS3UserMock).toHaveBeenCalledOnce());

    fireEvent.click(screen.getByRole("button", { name: "Go elsewhere" }));
    const dialog = await screen.findByRole("dialog", { name: "Discard changes?" });
    expect(within(dialog).getByRole("button", { name: "Discard changes" })).toBeDisabled();
    fireEvent.click(within(dialog).getByRole("button", { name: "Keep editing" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Discard changes?" })).not.toBeInTheDocument());

    await act(async () => { finishSave(makeS3User({ description: "Saving context" })); });
    await waitFor(() => expect(screen.getAllByText("User updated.").length).toBeGreaterThan(0));
  });

  it("navigates away without confirmation when no RGW user draft is dirty", async () => {
    renderWithRouter();
    await screen.findByText("rgw-user-1");
    fireEvent.click(screen.getByRole("button", { name: "Go elsewhere" }));
    expect(await screen.findByText("Elsewhere page")).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Discard changes?" })).not.toBeInTheDocument();
  });

});

vi.mock("../../components/GeneralSettingsContext", async (importOriginal) => {
    const actual = await importOriginal<typeof import("../../components/GeneralSettingsContext")>();
    return { ...actual, useGeneralSettings: () => ({ generalSettings: { ...actual.DEFAULT_GENERAL_SETTINGS,
      allow_managed_rgw_tenant_creation: managedTenantCreationEnabled,
      manager_feature_policies: {
        ...DEFAULT_MANAGER_FEATURE_POLICIES,
        bucket_quota_management: "targeted",
        manager_browser_data_access: "targeted",
      } } }) };
});

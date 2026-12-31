import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { GeneralSettings } from "../../api/appSettings";
import { DEFAULT_MANAGER_FEATURE_POLICIES, DEFAULT_PROJECT_COLLECTION_POLICIES, DEFAULT_PROJECT_FEATURE_POLICIES } from "../../api/featurePolicies";
import type { collectUsageHistory, UsageHistoryResponse } from "../../api/usageHistory";
import UsageHistoryPage from "./UsageHistoryPage";

const mocks = vi.hoisted(() => ({
  collectUsageHistory: vi.fn<typeof collectUsageHistory>(),
  generalSettings: {} as GeneralSettings,
  listStorageEndpoints: vi.fn(),
  listUsageHistory: vi.fn(),
}));

vi.mock("../../api/storageEndpoints", () => ({
  listStorageEndpoints: () => mocks.listStorageEndpoints(),
}));

vi.mock("../../api/usageHistory", () => ({
  collectUsageHistory: () => mocks.collectUsageHistory(),
  listUsageHistory: (...args: unknown[]) => mocks.listUsageHistory(...args),
}));

vi.mock("../../components/GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({
    generalSettings: mocks.generalSettings,
  }),
}));

function buildGeneralSettings(overrides: Partial<GeneralSettings> = {}): GeneralSettings {
  return {
    project_feature_policies: DEFAULT_PROJECT_FEATURE_POLICIES,
    project_collection_policies: DEFAULT_PROJECT_COLLECTION_POLICIES,
    manager_feature_policies: DEFAULT_MANAGER_FEATURE_POLICIES,
    rgw_account_id_prefix: "80",
    allow_managed_rgw_tenant_creation: false,
    documentation_base_url: "https://docs.bucketreef.ksperis.com",
    manager_enabled: true,
    managed_rgw_accounts_enabled: true,
    managed_rgw_users_enabled: true,
    shared_s3_connections_enabled: true,
    private_s3_connections_enabled: true,
    openstack_enabled: false,
    ceph_admin_enabled: false,
    storage_ops_enabled: false,
    browser_enabled: true,
    browser_root_enabled: true,
    browser_manager_enabled: true,
    browser_portal_enabled: false,
    browser_ceph_admin_enabled: false,
    portal_enabled: false,
    organizations_enabled: false,
    cost_enabled: false,
    endpoint_status_enabled: false,
    quota_alerts_enabled: false,
    usage_history_enabled: true,
    allow_login_access_keys: false,
    allow_login_endpoint_list: false,
    allow_login_custom_endpoint: false,
    require_passkey_for_admins: false,
    require_passkey_for_users: false,
    allow_user_profile_name_edit: false,
    allow_user_external_identity_link: false,
    allow_user_external_identity_unlink: false,
    allow_public_password_reset_request: false,
    ...overrides,
  };
}

function makeHistory(): UsageHistoryResponse {
  return {
    items: [
      {
        id: 1,
        granularity: "daily",
        period_start: "2026-06-07",
        storage_endpoint_id: 7,
        endpoint_name: "Ceph main",
        subject_type: "account",
        subject_id: 12,
        subject_name: "Tenant A",
        subject_identifier: "tenant-a",
        used_bytes: 2048,
        used_objects: 5,
        bucket_count: 2,
        quota_size_bytes: 4096,
        quota_objects: 10,
        usage_ratio_pct: 50,
        samples_count: 2,
        collected_at: "2026-06-07T12:00:00",
      },
    ],
    total: 1,
    page: 1,
    page_size: 100,
    has_next: false,
    summary: {
      total_records: 1,
      subjects_count: 1,
      latest_collected_at: "2026-06-07T12:00:00",
      max_usage_ratio_pct: 50,
    },
  };
}

function renderPage() {
  render(
    <MemoryRouter>
      <UsageHistoryPage />
    </MemoryRouter>
  );
}

describe("UsageHistoryPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.generalSettings = buildGeneralSettings();
    mocks.listStorageEndpoints.mockResolvedValue([
      {
        id: 7,
        name: "Ceph main",
        provider: "ceph",
        endpoint_url: "https://rgw.example.test",
        is_default: true,
      },
    ]);
    mocks.listUsageHistory.mockResolvedValue(makeHistory());
    mocks.collectUsageHistory.mockResolvedValue({
      subjects_processed: 1,
      history_hourly_upserts: 1,
      history_daily_upserts: 1,
      errors: [],
      warnings: [],
      status: null,
      reason: null,
    });
  });

  it("renders usage history rows with shared admin controls", async () => {
    renderPage();

    expect(screen.getByRole("heading", { name: "Usage history" })).toBeInTheDocument();
    expect(screen.getByText("Review quota usage trends for RGW accounts and users.")).toBeInTheDocument();
    expect(screen.queryByText("History scope")).not.toBeInTheDocument();
    expect(await screen.findByText("Tenant A")).toBeInTheDocument();
    expect(screen.getByText("2.0 KB")).toBeInTheDocument();
    expect(screen.getAllByText("50%").length).toBeGreaterThan(0);
    expect(screen.getByRole("combobox", { name: "Granularity" })).toHaveValue("daily");
    expect(screen.getByRole("combobox", { name: "Endpoint" })).toHaveValue("");
    expect(screen.getByRole("combobox", { name: "Subject" })).toHaveValue("all");
    expect(screen.getByLabelText("Start")).toHaveAttribute("type", "date");
    expect(screen.getByLabelText("End")).toHaveAttribute("type", "date");
    expect(screen.getByRole("combobox", { name: "Sort by" })).toHaveValue("period");
    expect(screen.getByRole("combobox", { name: "Direction" })).toHaveValue("desc");
    expect(screen.getByRole("button", { name: "Refresh" })).toBeEnabled();
    expect(within(screen.getByRole("region", { name: "Snapshots" })).getByLabelText("Endpoint")).toBeInTheDocument();
    expect(screen.getByText("1 record")).toBeInTheDocument();
    expect(screen.queryByText("Subjects")).not.toBeInTheDocument();

    const table = screen.getByRole("table");
    expect(table).toHaveClass("responsive-data-table");
    expect(within(table).getByText("2026-06-07").closest("td")).toHaveAttribute("data-mobile-primary", "true");
    expect(within(table).getByText(new Date("2026-06-07T12:00:00Z").toLocaleString("en-US", {
      year: "numeric",
      month: "short",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    }))).toBeInTheDocument();
    expect(within(table).getByText("Ceph main").closest("td")).toHaveAttribute("data-label", "Endpoint");
    expect(within(table).getByText("Tenant A").closest("td")).toHaveAttribute("data-label", "Subject");
    expect(within(table).getByText("2.0 KB").closest("td")).toHaveAttribute("data-label", "Storage");
  });

  it("preserves server filters and mobile sorting in the compact toolbar", async () => {
    renderPage();
    await screen.findByText("Tenant A");
    fireEvent.change(screen.getByLabelText("Endpoint"), { target: { value: "7" } });
    fireEvent.change(screen.getByLabelText("Granularity"), { target: { value: "hourly" } });
    fireEvent.change(screen.getByLabelText("Subject"), { target: { value: "s3_user" } });
    fireEvent.change(screen.getByLabelText("Start"), { target: { value: "2026-06-01" } });
    fireEvent.change(screen.getByLabelText("End"), { target: { value: "2026-06-08" } });
    fireEvent.change(screen.getByLabelText("Sort by"), { target: { value: "ratio" } });
    fireEvent.change(screen.getByLabelText("Direction"), { target: { value: "asc" } });
    await waitFor(() => expect(mocks.listUsageHistory).toHaveBeenLastCalledWith(expect.objectContaining({
      endpointId: 7, granularity: "hourly", subjectType: "s3_user", startDate: "2026-06-01", endDate: "2026-06-08", sortBy: "ratio", sortDir: "asc",
    })));
  });

  it("ignores history data from a scope that is no longer selected", async () => {
    let resolveInitialHistory: ((value: UsageHistoryResponse) => void) | undefined;
    mocks.listUsageHistory.mockImplementation((options: { endpointId: number | null }) => {
      if (options.endpointId == null) {
        return new Promise<UsageHistoryResponse>((resolve) => {
          resolveInitialHistory = resolve;
        });
      }
      const current = makeHistory();
      current.items[0] = { ...current.items[0], subject_name: "Tenant B" };
      return Promise.resolve(current);
    });

    renderPage();
    await waitFor(() => expect(mocks.listUsageHistory).toHaveBeenCalledWith(
      expect.objectContaining({ endpointId: null }),
    ));

    fireEvent.change(screen.getByLabelText("Endpoint"), { target: { value: "7" } });
    expect(await screen.findByText("Tenant B")).toBeInTheDocument();

    await act(async () => resolveInitialHistory?.(makeHistory()));

    expect(screen.getByText("Tenant B")).toBeInTheDocument();
    expect(screen.queryByText("Tenant A")).not.toBeInTheDocument();
  });

  it("sorts usage history from the shared table headers", async () => {
    renderPage();

    await screen.findByText("Tenant A");
    fireEvent.click(screen.getByRole("button", { name: /^Storage$/ }));

    await waitFor(() =>
      expect(mocks.listUsageHistory).toHaveBeenLastCalledWith(
        expect.objectContaining({
          sortBy: "used_bytes",
          sortDir: "desc",
        })
      )
    );

    fireEvent.click(screen.getByRole("button", { name: /Storage/ }));

    await waitFor(() =>
      expect(mocks.listUsageHistory).toHaveBeenLastCalledWith(
        expect.objectContaining({
          sortBy: "used_bytes",
          sortDir: "asc",
        })
      )
    );
  });

  it("triggers collection from the top action and reloads history", async () => {
    renderPage();

    await screen.findByText("Tenant A");
    fireEvent.click(screen.getByRole("button", { name: /collect usage/i }));

    await waitFor(() => expect(mocks.collectUsageHistory).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/Collection completed: 1 subject processed/)).toBeInTheDocument();
    await waitFor(() => expect(mocks.listUsageHistory).toHaveBeenCalledTimes(2));
  });

  it("surfaces collection errors returned by the backend", async () => {
    mocks.collectUsageHistory.mockResolvedValueOnce({
      subjects_processed: 0,
      history_hourly_upserts: 0,
      history_daily_upserts: 0,
      errors: [{ subject_type: "account", subject_id: 12, error: "Usage collection failed: RGW admin error 403: AccessDenied" }],
      warnings: [],
      status: null,
      reason: null,
    });

    renderPage();

    await screen.findByText("Tenant A");
    fireEvent.click(screen.getByRole("button", { name: /collect usage/i }));

    expect(await screen.findByText(/Collection finished with 1 error/)).toBeInTheDocument();
    expect(screen.getByText(/First error: Usage collection failed/)).toBeInTheDocument();
  });

  it("shows collection warnings without hiding the successful snapshot count", async () => {
    mocks.collectUsageHistory.mockResolvedValueOnce({
      subjects_processed: 1,
      history_hourly_upserts: 1,
      history_daily_upserts: 1,
      errors: [],
      warnings: [{ subject_type: "account", subject_id: 12, warning: "Quota client unavailable for endpoint 'Ceph main'." }],
      status: null,
      reason: null,
    });

    renderPage();

    await screen.findByText("Tenant A");
    fireEvent.click(screen.getByRole("button", { name: /collect usage/i }));

    expect(await screen.findByText(/Collection completed: 1 subject processed/)).toBeInTheDocument();
    expect(screen.getByText(/Collection finished with 1 warning/)).toBeInTheDocument();
  });

  it("reports the first warning and count for mixed warning payloads", async () => {
    mocks.collectUsageHistory.mockResolvedValueOnce({
      subjects_processed: 1,
      history_hourly_upserts: 1,
      history_daily_upserts: 1,
      errors: [],
      warnings: [
        "Collection warning",
        { subject_type: "s3_user", subject_id: 13, warning: "Quota unavailable" },
      ],
      status: null,
      reason: null,
    });

    renderPage();
    await screen.findByText("Tenant A");
    fireEvent.click(screen.getByRole("button", { name: /collect usage/i }));

    expect(await screen.findByText(/Collection finished with 2 warnings\. First warning: Collection warning/)).toBeInTheDocument();
  });

  it("uses the disabled feature page when usage history is off", () => {
    mocks.generalSettings = buildGeneralSettings({ usage_history_enabled: false });

    renderPage();

    expect(screen.getByText("The Usage history feature is disabled. Contact your administrator if you need access.")).toBeInTheDocument();
    expect(mocks.listUsageHistory).not.toHaveBeenCalled();
  });
});

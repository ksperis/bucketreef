import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { ApiError } from "../../api/client";
import { beforeEach, describe, expect, it, vi } from "vitest";

import BucketsPage from "./BucketsPage";
import ManagerBrowserPage from "./ManagerBrowserPage";
import ManagerDashboard from "./ManagerDashboard";
import { setSessionUserCache } from "../../utils/workspaces";
import { DEFAULT_MANAGER_FEATURE_POLICIES } from "../../api/featurePolicies";
import { buildEffectiveUserAccess } from "../../test/effectiveAccess";
import { buildExecutionContext } from "../../test/executionContexts";

const useExecutionContextMock = vi.fn();
const useManagerStatsMock = vi.fn();
const useIamOverviewMock = vi.fn();
const listBucketsMock = vi.fn();
const createBucketMock = vi.fn();
const deleteBucketMock = vi.fn();
const getBucketPropertiesMock = vi.fn();
const listManagerActivityMock = vi.fn();
const fetchManagerTrafficMock = vi.fn();
const fetchManagerUsageTrendsMock = vi.fn();
const getManagerUsageStatsAggregateMock = vi.fn();
const fetchManagerContextMock = vi.fn();
const listExecutionContextsMock = vi.fn();
let bucketPurgeEnabled = false;
const MANAGER_BUCKET_COLUMNS_SESSION_STORAGE_KEY = "manager.bucket_list.columns.session.v1";
const ACTIVITY_FEATURE_STATES = { activity_history: { enabled: true, source: "platform" } };

vi.mock("./ExecutionContextProvider", () => ({
  useExecutionContext: () => useExecutionContextMock(),
}));

vi.mock("./useManagerStats", () => ({
  useManagerStats: (...args: unknown[]) => useManagerStatsMock(...args),
}));

vi.mock("./useIamOverview", () => ({
  useIamOverview: (...args: unknown[]) => useIamOverviewMock(...args),
}));

vi.mock("../shared/storageEndpointLabel", () => ({
  formatAccountLabel: () => "Account Alpha",
}));

vi.mock("../../components/GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({
    generalSettings: {
      endpoint_status_enabled: false,
      manager_feature_policies: {
        ...DEFAULT_MANAGER_FEATURE_POLICIES,
        bucket_purge: bucketPurgeEnabled ? "targeted" : "disabled",
      },
    },
  }),
}));

vi.mock("../../api/bucketUsageStats", () => ({
  getManagerUsageStatsAggregate: (...args: unknown[]) => getManagerUsageStatsAggregateMock(...args),
}));

vi.mock("recharts", () => {
  const Passthrough = ({ children }: { children?: ReactNode }) => <div>{children}</div>;
  const PieMock = ({
    children,
    data,
  }: {
    children?: ReactNode;
    data?: Array<{ key?: string }>;
  }) => (
    <div data-testid="mock-pie" data-keys={(data ?? []).map((entry) => entry.key ?? "").join(",")}>
      {children}
    </div>
  );
  return {
    Bar: Passthrough,
    BarChart: Passthrough,
    CartesianGrid: Passthrough,
    Cell: () => null,
    Pie: PieMock,
    PieChart: Passthrough,
    ResponsiveContainer: Passthrough,
    Tooltip: () => null,
    XAxis: () => null,
    YAxis: () => null,
  };
});

vi.mock("../browser/BrowserEmbed", () => ({
  default: (props: {
    contextIdForApi?: string | null;
    workspaceSurface?: string;
    onSelectedBucketNameChange?: (bucketName: string) => void;
  }) => (
    <button
      type="button"
      data-testid="browser-embed"
      data-account-id={String(props.contextIdForApi ?? "")}
      data-workspace-surface={props.workspaceSurface}
      onClick={() => props.onSelectedBucketNameChange?.("bucket-a")}
    >
      browser
    </button>
  ),
}));

vi.mock("../../api/managerBuckets", async () => {
  const actual = await vi.importActual<typeof import("../../api/managerBuckets")>("../../api/managerBuckets");
  return {
    ...actual,
    listBuckets: (...args: unknown[]) => listBucketsMock(...args),
    createBucket: (...args: unknown[]) => createBucketMock(...args),
    deleteBucket: (...args: unknown[]) => deleteBucketMock(...args),
  };
});

vi.mock("../../api/bucketDetails", async () => {
  const actual = await vi.importActual<typeof import("../../api/bucketDetails")>(
    "../../api/bucketDetails",
  );
  return {
    ...actual,
    managerBucketDetails: {
      ...actual.managerBucketDetails,
      getBucketProperties: (...args: unknown[]) =>
        getBucketPropertiesMock(...args),
    },
  };
});

vi.mock("../../api/managerActivity", () => ({
  listManagerActivity: (...args: unknown[]) => listManagerActivityMock(...args),
}));

vi.mock("../../api/managerContext", () => ({
  fetchManagerContext: (...args: unknown[]) => fetchManagerContextMock(...args),
}));

vi.mock("../../api/executionContexts", () => ({
  listExecutionContexts: (...args: unknown[]) => listExecutionContextsMock(...args),
}));

vi.mock("../../api/stats", async () => {
  const actual = await vi.importActual<typeof import("../../api/stats")>("../../api/stats");
  return {
    ...actual,
    fetchManagerTraffic: (...args: unknown[]) => fetchManagerTrafficMock(...args),
    fetchManagerUsageTrends: (...args: unknown[]) => fetchManagerUsageTrendsMock(...args),
  };
});

function trafficPoint(timestamp: string, bytesIn: number, bytesOut: number) {
  return {
    timestamp,
    bytes_in: bytesIn,
    bytes_out: bytesOut,
    ops: 0,
    success_ops: 0,
  };
}

function daysBefore(value: string, days: number): string {
  const date = new Date(value);
  date.setUTCDate(date.getUTCDate() - days);
  return date.toISOString();
}

function managerTrafficResponse(
  bytesIn: number,
  bytesOut: number,
  options?: {
    window?: "day" | "week" | "month";
    end?: string;
    series?: Array<ReturnType<typeof trafficPoint>>;
  }
) {
  const end = options?.end ?? new Date().toISOString();
  return {
    window: options?.window ?? "day",
    start: new Date().toISOString(),
    end,
    resolution: options?.window === "month" || options?.window === "week" ? "daily" : "hour",
    data_points: options?.series?.length ?? 0,
    series: options?.series ?? [],
    totals: {
      bytes_in: bytesIn,
      bytes_out: bytesOut,
      ops: 0,
      success_ops: 0,
      success_rate: null,
    },
    bucket_rankings: [],
    user_rankings: [],
    request_breakdown: [],
    category_breakdown: [],
  };
}

function trendText(value: string) {
  return (_content: string, element: Element | null) => element?.tagName === "SPAN" && element.textContent === value;
}

function setManagerUser({ bucketPurge = false }: { bucketPurge?: boolean } = {}) {
  setSessionUserCache({
    role: "ui_user",
    effective_access: buildEffectiveUserAccess({
      manager_tool_access: {
        bucket_compare: false,
        bucket_integrity_check: false,
        bucket_migration: false,
        bucket_purge: bucketPurge,
        feature_rules: false,
      },
    }),
  });
}

function setSelectedManagerAccountContext() {
  useExecutionContextMock.mockReturnValue({
    contexts: [
      buildExecutionContext("account-1", {
        display_name: "Account Alpha",
        endpoint_provider: "ceph",
        storage_endpoint_capabilities: { iam: true, metrics: true, usage: true, sns: true },
      }),
    ],
    selectedContextId: "account-1",
    requiresContextSelection: false,
    sessionAccountName: null,
    selectedContextKind: "account",
    hasExecutionContext: true,
    contextIdForApi: "account-1",
    accessMode: "default",
    managerStatsEnabled: true,
    managerStatsMessage: null,
    managerBrowserEnabled: true,
  });
}

function usageStatsAggregate() {
  return {
    scope_kind: "manager",
    scope_id: "account-1",
    scope_name: "Account Alpha",
    bucket_count: 2,
    buckets_with_snapshot: 2,
    missing_bucket_count: 0,
    partial_scan_count: 0,
    object_version_count: 3,
    current_version_count: 3,
    noncurrent_version_count: 0,
    delete_marker_count: 0,
    total_bytes: 4096,
    current_bytes: 4096,
    noncurrent_bytes: 0,
    newest_snapshot_at: "2026-06-10T12:00:00Z",
    oldest_snapshot_at: "2026-06-10T12:00:00Z",
    warnings: [],
    data_type_distribution: [
      { key: "images", label: "Images", count: 1, bytes: 1024, ratio_count: 1 / 3, ratio_bytes: 0.25 },
      { key: "documents", label: "Documents", count: 2, bytes: 3072, ratio_count: 2 / 3, ratio_bytes: 0.75 },
    ],
    storage_class_distribution: [],
    size_distribution: [],
    age_distribution: [],
    current_vs_noncurrent: [],
  };
}

function expectMetricValue(label: string, value: string) {
  const metricValue = document.querySelector(`[data-kpi-value="${label}"]`);
  expect(metricValue).not.toBeNull();
  expect(metricValue).toHaveTextContent(value);
}

describe("manager shell pages", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setSessionUserCache(null);
    useExecutionContextMock.mockReturnValue({
      contexts: [],
      selectedContextId: null,
      requiresContextSelection: true,
      sessionAccountName: null,
      selectedContextKind: null,
      hasExecutionContext: false,
      contextIdForApi: null,
      accessMode: "admin",
      managerStatsEnabled: false,
      managerStatsMessage: null,
      managerTrafficEnabled: false,
      managerBrowserEnabled: true,
      managerFeatureStates: ACTIVITY_FEATURE_STATES,
    });
    useManagerStatsMock.mockReturnValue({
      stats: null,
      loading: false,
      error: null,
    });
    useIamOverviewMock.mockReturnValue({
      overview: null,
      loading: false,
      error: null,
    });
    listBucketsMock.mockResolvedValue([]);
    createBucketMock.mockReset();
    deleteBucketMock.mockReset();
    getBucketPropertiesMock.mockResolvedValue({
      lifecycle_rules: [],
      cors_rules: [],
    });
    listManagerActivityMock.mockResolvedValue([]);
    fetchManagerTrafficMock.mockResolvedValue(managerTrafficResponse(0, 0));
    fetchManagerUsageTrendsMock.mockResolvedValue({});
    getManagerUsageStatsAggregateMock.mockResolvedValue({ aggregate: usageStatsAggregate() });
    fetchManagerContextMock.mockResolvedValue({
      access_mode: "admin",
      manager_stats_enabled: true,
    });
    listExecutionContextsMock.mockResolvedValue([]);
    bucketPurgeEnabled = false;
    window.localStorage.clear();
    window.sessionStorage.clear();
  });

  it("renders the manager dashboard without mock values when no context is selected", () => {
    render(
      <MemoryRouter>
        <ManagerDashboard />
      </MemoryRouter>
    );

    expect(screen.getByRole("heading", { name: "Manager dashboard" })).toBeInTheDocument();
    expect(screen.getByText("Top buckets by storage")).toBeInTheDocument();
    expect(screen.queryByText("Recent activity")).not.toBeInTheDocument();
    expect(screen.queryByText("Transfer")).not.toBeInTheDocument();
    expect(screen.queryByText("Active transfers")).not.toBeInTheDocument();
    expect(screen.queryByText("Select a context to display live values.")).not.toBeInTheDocument();
    expect(screen.queryByText("5.3 TB")).not.toBeInTheDocument();
    expect(screen.queryByText("128")).not.toBeInTheDocument();
    expect(screen.queryByText("backup-prod")).not.toBeInTheDocument();
    expect(screen.queryByText("jane.doe@example.com")).not.toBeInTheDocument();
    expect(screen.queryByText("+ 220 GB vs last 30 days")).not.toBeInTheDocument();
    expect(screen.queryByText("99.99%")).not.toBeInTheDocument();
    expect(screen.queryByText("Execution context")).not.toBeInTheDocument();
    expect(fetchManagerTrafficMock).not.toHaveBeenCalled();
  });

  it("keeps manager dashboard cards visible without fallback values when metrics are unavailable", async () => {
    useExecutionContextMock.mockReturnValue({
      contexts: [
        buildExecutionContext("conn-1", {
          kind: "connection",
          display_name: "User9001",
          storage_endpoint_capabilities: { iam: false, metrics: true, usage: true },
          capabilities: { can_manage_iam: false, sts_capable: false, admin_api_capable: false },
        }),
      ],
      selectedContextId: "conn-1",
      requiresContextSelection: false,
      sessionAccountName: null,
      selectedContextKind: "connection",
      hasExecutionContext: true,
      contextIdForApi: "conn-1",
      accessMode: "default",
      managerStatsEnabled: false,
      managerStatsMessage: "Metrics are unavailable for this context.",
      managerTrafficEnabled: false,
      managerBrowserEnabled: true,
    });

    render(
      <MemoryRouter>
        <ManagerDashboard />
      </MemoryRouter>
    );
    await act(async () => Promise.resolve());

    expect(screen.getByRole("heading", { name: "Manager dashboard" })).toBeInTheDocument();
    expect(screen.getByText("Storage overview")).toBeInTheDocument();
    expect(screen.getByText("Quota status")).toBeInTheDocument();
    expect(screen.queryByText("Metrics are unavailable for this context.")).not.toBeInTheDocument();
    expect(screen.queryByText("5.3 TB")).not.toBeInTheDocument();
    expect(screen.queryByText("10 TB")).not.toBeInTheDocument();
    expect(screen.queryByText("4.2 M")).not.toBeInTheDocument();
    expect(screen.queryByText("220 GB / 1 TB")).not.toBeInTheDocument();
    expect(screen.queryByText("Storage Usage")).not.toBeInTheDocument();
    expect(screen.queryByText(/Storage usage for/)).not.toBeInTheDocument();
    expect(screen.queryByText("Transfer")).not.toBeInTheDocument();
    expect(screen.queryByText("Active transfers")).not.toBeInTheDocument();
    expect(fetchManagerTrafficMock).not.toHaveBeenCalled();
    expect(screen.queryByRole("heading", { name: "Access management" })).not.toBeInTheDocument();
  });

  it("shows IAM resource actions in quota status for IAM-capable connection contexts", async () => {
    useExecutionContextMock.mockReturnValue({
      contexts: [
        buildExecutionContext("conn-1", {
          kind: "connection",
          display_name: "AWS/tests3",
          storage_endpoint_capabilities: { iam: true, metrics: false, usage: false },
          capabilities: { can_manage_iam: true, sts_capable: false, admin_api_capable: false },
        }),
      ],
      selectedContextId: "conn-1",
      requiresContextSelection: false,
      sessionAccountName: null,
      selectedContextKind: "connection",
      hasExecutionContext: true,
      contextIdForApi: "conn-1",
      accessMode: "connection",
      managerStatsEnabled: false,
      managerStatsMessage: null,
      managerBrowserEnabled: true,
      managerFeatureStates: ACTIVITY_FEATURE_STATES,
    });
    useIamOverviewMock.mockReturnValue({
      overview: { iam_users: 1, iam_groups: 0, iam_roles: 0, iam_policies: 0 },
      loading: false,
      error: null,
    });

    render(
      <MemoryRouter>
        <ManagerDashboard />
      </MemoryRouter>
    );

    await waitFor(() => expect(listBucketsMock).toHaveBeenCalledWith("conn-1", { with_stats: false }));
    const quotaStatus = screen.getByRole("heading", { name: "Quota status" }).closest("section");
    expect(quotaStatus).not.toBeNull();
    expect(useIamOverviewMock).toHaveBeenCalledWith("conn-1", true, true, "connection:0");
    expect(quotaStatus!.querySelector('[data-quota-status-row="Users"]')).toHaveTextContent("Users1");
    expect(within(quotaStatus!).getByRole("link", { name: /view all users/i })).toHaveAttribute("href", "/manager/users");
    expect(screen.queryByRole("heading", { name: "Access management" })).not.toBeInTheDocument();
  });

  it("keeps the redesigned dashboard structure stable when storage metrics are disabled", async () => {
    useExecutionContextMock.mockReturnValue({
      contexts: [
        buildExecutionContext("account-1", {
          display_name: "Account Alpha",
          storage_endpoint_capabilities: { iam: true, metrics: true, usage: true },
        }),
      ],
      selectedContextId: "account-1",
      requiresContextSelection: false,
      sessionAccountName: null,
      selectedContextKind: "account",
      hasExecutionContext: true,
      contextIdForApi: "account-1",
      accessMode: "default",
      managerStatsEnabled: false,
      managerStatsMessage: "Metrics are unavailable for this context.",
      managerBrowserEnabled: true,
    });

    render(
      <MemoryRouter>
        <ManagerDashboard />
      </MemoryRouter>
    );

    await waitFor(() => expect(listBucketsMock).toHaveBeenCalledWith("account-1", { with_stats: false }));
    expect(screen.getByTestId("manager-dashboard")).toBeInTheDocument();
    expect(screen.getByText("Top buckets by storage")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Quick actions" })).not.toBeInTheDocument();
    expect(screen.getByTestId("manager-dashboard-resource-grid")).toHaveClass(
      "lg:grid-cols-[minmax(0,1.44fr)_minmax(280px,1fr)]",
    );
    expect(screen.getByText("Storage backend health")).toBeInTheDocument();
    expect(screen.queryByText("Availability (24h)")).not.toBeInTheDocument();
    expect(screen.queryByText("Error rate (24h)")).not.toBeInTheDocument();
    expect(screen.queryByText("Storage Usage")).not.toBeInTheDocument();
    expect(screen.queryByText("Metrics are unavailable for this context.")).not.toBeInTheDocument();
    expect(screen.queryByText("5.3 TB")).not.toBeInTheDocument();
    expect(screen.queryByText("4.2 M")).not.toBeInTheDocument();
    expect(fetchManagerTrafficMock).not.toHaveBeenCalled();
  });

  it("renders the compact data types card when bucket usage stats are enabled", async () => {
    setManagerUser();
    useExecutionContextMock.mockReturnValue({
      contexts: [
        buildExecutionContext("account-1", {
          display_name: "Account Alpha",
          storage_endpoint_capabilities: { iam: true, metrics: true, usage: true },
        }),
      ],
      selectedContextId: "account-1",
      requiresContextSelection: true,
      sessionAccountName: null,
      selectedContextKind: "account",
      hasExecutionContext: true,
      contextIdForApi: "account-1",
      managerStatsEnabled: true,
      managerStatsMessage: null,
      managerTrafficEnabled: true,
      managerBrowserEnabled: true,
      managerFeatureStates: { ...ACTIVITY_FEATURE_STATES, bucket_usage_stats: { enabled: true, source: "platform" } },
    });

    render(
      <MemoryRouter>
        <ManagerDashboard />
      </MemoryRouter>
    );

    const dataTypesCard = await screen.findByTestId("manager-dashboard-data-types");
    expect(await within(dataTypesCard).findByText("2 / 2 buckets covered")).toBeInTheDocument();
    const overviewGrid = screen.getByTestId("manager-dashboard-overview-grid");
    const activityIncidentsRow = screen.getByTestId("manager-dashboard-activity-incidents-row");
    const topBucketsCard = screen.getByTestId("manager-dashboard-top-buckets-card");
    const recentActivityCard = screen.getByTestId("manager-dashboard-recent-activity-card");

    expect(within(dataTypesCard).getByText("Data types")).toBeInTheDocument();
    expect(within(dataTypesCard).getByRole("link", { name: /Usage composition/ })).toHaveAttribute(
      "href",
      "/manager/metrics?tab=usage-composition"
    );
    expect(within(dataTypesCard).getByText("Documents")).toBeInTheDocument();
    expect(within(dataTypesCard).getByTestId("manager-dashboard-data-type-color-documents")).toHaveStyle({
      backgroundColor: "#2563EB",
    });
    expect(within(dataTypesCard).getByTestId("mock-pie")).toHaveAttribute("data-keys", "documents,images");
    expect(within(overviewGrid).getByText("Storage overview")).toBeInTheDocument();
    expect(within(overviewGrid).getByRole("link", { name: /Usage analytics/ })).toHaveAttribute("href", "/manager/metrics");
    expect(within(overviewGrid).getByText("Top buckets by storage")).toBeInTheDocument();
    expect(within(overviewGrid).queryByText("Recent activity")).not.toBeInTheDocument();
    expect(within(activityIncidentsRow).getByText("Recent activity")).toBeInTheDocument();
    expect(within(activityIncidentsRow).getByText("Ongoing / Recent incidents")).toBeInTheDocument();
    expect(within(overviewGrid).queryByText("View details")).not.toBeInTheDocument();
    expect(within(activityIncidentsRow).queryByText("View all incidents")).not.toBeInTheDocument();
    expect(within(recentActivityCard).getByRole("link", { name: /View all/ })).toHaveAttribute("href", "/manager/activity");
    expect(topBucketsCard).toHaveClass("xl:col-span-5");
    expect(recentActivityCard.parentElement).toBe(activityIncidentsRow);
    expect(getManagerUsageStatsAggregateMock).toHaveBeenCalledWith("account-1");
  });

  it("keeps the compact data types card quiet when usage stats fail to load", async () => {
    getManagerUsageStatsAggregateMock.mockRejectedValue(new Error("Network Error"));
    setManagerUser();
    useExecutionContextMock.mockReturnValue({
      contexts: [
        buildExecutionContext("account-1", {
          display_name: "Account Alpha",
          storage_endpoint_capabilities: { iam: true, metrics: true, usage: true },
        }),
      ],
      selectedContextId: "account-1",
      requiresContextSelection: true,
      sessionAccountName: null,
      selectedContextKind: "account",
      hasExecutionContext: true,
      contextIdForApi: "account-1",
      accessMode: "default",
      managerStatsEnabled: true,
      managerStatsMessage: null,
      managerTrafficEnabled: true,
      managerBrowserEnabled: true,
      managerFeatureStates: { ...ACTIVITY_FEATURE_STATES, bucket_usage_stats: { enabled: true, source: "platform" } },
    });

    render(
      <MemoryRouter>
        <ManagerDashboard />
      </MemoryRouter>
    );

    const dataTypesCard = await screen.findByTestId("manager-dashboard-data-types");

    expect(await within(dataTypesCard).findByText("No usage stats snapshot yet.")).toBeInTheDocument();
    expect(within(dataTypesCard).queryByText("Network Error")).not.toBeInTheDocument();
    expect(screen.queryByText("Network Error")).not.toBeInTheDocument();
    expect(getManagerUsageStatsAggregateMock).toHaveBeenCalledWith("account-1");
  });

  it("hides the dashboard data types card when bucket usage stats are disabled", async () => {
    setManagerUser();
    useExecutionContextMock.mockReturnValue({
      contexts: [
        buildExecutionContext("account-1", {
          display_name: "Account Alpha",
          storage_endpoint_capabilities: { iam: true, metrics: true, usage: true },
        }),
      ],
      selectedContextId: "account-1",
      requiresContextSelection: true,
      sessionAccountName: null,
      selectedContextKind: "account",
      hasExecutionContext: true,
      contextIdForApi: "account-1",
      accessMode: "default",
      managerStatsEnabled: true,
      managerStatsMessage: null,
      managerTrafficEnabled: true,
      managerBrowserEnabled: true,
      managerFeatureStates: ACTIVITY_FEATURE_STATES,
    });

    render(
      <MemoryRouter>
        <ManagerDashboard />
      </MemoryRouter>
    );

    expect(screen.queryByTestId("manager-dashboard-data-types")).not.toBeInTheDocument();
    expect(screen.getByTestId("manager-dashboard-top-buckets-card")).toHaveClass("xl:col-span-8");
    expect(screen.getByTestId("manager-dashboard-recent-activity-card").parentElement).toBe(
      screen.getByTestId("manager-dashboard-activity-incidents-row")
    );
    expect(getManagerUsageStatsAggregateMock).not.toHaveBeenCalled();
    await waitFor(() => expect(fetchManagerTrafficMock).toHaveBeenCalledWith("account-1", "day"));
  });

  it("renders upload and download volumes from manager traffic usage", async () => {
    fetchManagerTrafficMock.mockResolvedValue(managerTrafficResponse(2048, 4096));
    useExecutionContextMock.mockReturnValue({
      contexts: [
        buildExecutionContext("account-1", {
          display_name: "Account Alpha",
          storage_endpoint_capabilities: { iam: true, metrics: true, usage: true },
        }),
      ],
      selectedContextId: "account-1",
      requiresContextSelection: false,
      sessionAccountName: null,
      selectedContextKind: "account",
      hasExecutionContext: true,
      contextIdForApi: "account-1",
      accessMode: "default",
      managerStatsEnabled: true,
      managerStatsMessage: null,
      managerTrafficEnabled: true,
      managerBrowserEnabled: true,
      managerFeatureStates: ACTIVITY_FEATURE_STATES,
    });

    render(
      <MemoryRouter>
        <ManagerDashboard />
      </MemoryRouter>
    );

    await waitFor(() => expect(fetchManagerTrafficMock).toHaveBeenCalledWith("account-1", "day"));
    await waitFor(() => expectMetricValue("Transfer", "6.0 KB"));
    expect(screen.getByText("Last 24h")).toBeInTheDocument();
    expect(screen.getByText("Transfer").closest("a")).toHaveAttribute("href", "/manager/metrics");
    expect(screen.queryByText("Active transfers")).not.toBeInTheDocument();
  });

  it("falls back manager dashboard traffic trend from month to last week", async () => {
    const end = "2026-06-08T12:00:00.000Z";
    fetchManagerTrafficMock.mockImplementation((_accountId, window) => {
      if (window === "month") {
        return Promise.resolve(
          managerTrafficResponse(8 * 1024, 0, {
            window,
            end,
            series: [trafficPoint(end, 8 * 1024, 0)],
          })
        );
      }
      if (window === "week") {
        return Promise.resolve(
          managerTrafficResponse(1024, 1024, {
            window,
            end,
            series: [trafficPoint(daysBefore(end, 6), 1024, 1024)],
          })
        );
      }
      return Promise.resolve(managerTrafficResponse(256, 512, { window: "day", end, series: [trafficPoint(end, 256, 512)] }));
    });
    useExecutionContextMock.mockReturnValue({
      contexts: [
        buildExecutionContext("account-1", {
          display_name: "Account Alpha",
          storage_endpoint_capabilities: { iam: true, metrics: true, usage: true },
        }),
      ],
      selectedContextId: "account-1",
      requiresContextSelection: false,
      sessionAccountName: null,
      selectedContextKind: "account",
      hasExecutionContext: true,
      contextIdForApi: "account-1",
      accessMode: "default",
      managerStatsEnabled: true,
      managerStatsMessage: null,
      managerTrafficEnabled: true,
      managerBrowserEnabled: true,
      managerFeatureStates: ACTIVITY_FEATURE_STATES,
    });

    render(
      <MemoryRouter>
        <ManagerDashboard />
      </MemoryRouter>
    );

    await waitFor(() => expect(fetchManagerTrafficMock).toHaveBeenCalledWith("account-1", "month"));
    await waitFor(() => expectMetricValue("Transfer", "768 B"));
    expect(screen.getByText(trendText("2.0 KB vs last week"))).toBeInTheDocument();
    expect(screen.queryByText(trendText("8.0 KB vs last 30 days"))).not.toBeInTheDocument();
  });

  it("falls back manager dashboard traffic trend to yesterday when month and week are not ready", async () => {
    const end = "2026-06-08T12:00:00.000Z";
    fetchManagerTrafficMock.mockImplementation((_accountId, window) => {
      if (window === "month") {
        return Promise.resolve(
          managerTrafficResponse(8 * 1024, 0, {
            window,
            end,
            series: [trafficPoint(end, 8 * 1024, 0)],
          })
        );
      }
      if (window === "week") {
        return Promise.resolve(
          managerTrafficResponse(4 * 1024, 0, {
            window,
            end,
            series: [trafficPoint(end, 4 * 1024, 0)],
          })
        );
      }
      return Promise.resolve(managerTrafficResponse(512, 512, { window: "day", end, series: [trafficPoint(end, 512, 512)] }));
    });
    useExecutionContextMock.mockReturnValue({
      contexts: [
        buildExecutionContext("account-1", {
          display_name: "Account Alpha",
          storage_endpoint_capabilities: { iam: true, metrics: true, usage: true },
        }),
      ],
      selectedContextId: "account-1",
      requiresContextSelection: false,
      sessionAccountName: null,
      selectedContextKind: "account",
      hasExecutionContext: true,
      contextIdForApi: "account-1",
      accessMode: "default",
      managerStatsEnabled: true,
      managerStatsMessage: null,
      managerTrafficEnabled: true,
      managerBrowserEnabled: true,
    });

    render(
      <MemoryRouter>
        <ManagerDashboard />
      </MemoryRouter>
    );

    await waitFor(() => expect(fetchManagerTrafficMock).toHaveBeenCalledWith("account-1", "week"));
    await waitFor(() => expectMetricValue("Transfer", "1.0 KB"));
    expect(screen.getByText(trendText("1.0 KB vs yesterday"))).toBeInTheDocument();
    expect(screen.queryByText(trendText("8.0 KB vs last 30 days"))).not.toBeInTheDocument();
    expect(screen.queryByText(trendText("4.0 KB vs last week"))).not.toBeInTheDocument();
  });

  it("keeps real zero upload and download volumes visible", async () => {
    fetchManagerTrafficMock.mockResolvedValue(managerTrafficResponse(0, 0));
    useExecutionContextMock.mockReturnValue({
      contexts: [
        buildExecutionContext("account-1", {
          display_name: "Account Alpha",
          storage_endpoint_capabilities: { iam: true, metrics: true, usage: true },
        }),
      ],
      selectedContextId: "account-1",
      requiresContextSelection: false,
      sessionAccountName: null,
      selectedContextKind: "account",
      hasExecutionContext: true,
      contextIdForApi: "account-1",
      accessMode: "default",
      managerStatsEnabled: true,
      managerStatsMessage: null,
      managerTrafficEnabled: true,
      managerBrowserEnabled: true,
    });

    render(
      <MemoryRouter>
        <ManagerDashboard />
      </MemoryRouter>
    );

    await waitFor(() => expect(fetchManagerTrafficMock).toHaveBeenCalledWith("account-1", "day"));
    await waitFor(() => expectMetricValue("Transfer", "0 B"));
    expect(screen.getByText("Last 24h")).toBeInTheDocument();
  });

  it("keeps upload and download traffic silent when usage loading fails", async () => {
    fetchManagerTrafficMock.mockRejectedValue(new Error("traffic unavailable"));
    useExecutionContextMock.mockReturnValue({
      contexts: [
        buildExecutionContext("account-1", {
          display_name: "Account Alpha",
          storage_endpoint_capabilities: { iam: true, metrics: true, usage: true },
        }),
      ],
      selectedContextId: "account-1",
      requiresContextSelection: false,
      sessionAccountName: null,
      selectedContextKind: "account",
      hasExecutionContext: true,
      contextIdForApi: "account-1",
      accessMode: "default",
      managerStatsEnabled: true,
      managerStatsMessage: null,
      managerTrafficEnabled: true,
      managerBrowserEnabled: true,
    });

    render(
      <MemoryRouter>
        <ManagerDashboard />
      </MemoryRouter>
    );

    await waitFor(() => expect(fetchManagerTrafficMock).toHaveBeenCalledWith("account-1", "day"));
    await waitFor(() => expect(screen.queryByText("...")).not.toBeInTheDocument());
    expect(screen.getByText("Transfer")).toBeInTheDocument();
    expect(screen.queryByText("traffic unavailable")).not.toBeInTheDocument();
    expect(screen.queryByText("0 B")).not.toBeInTheDocument();
  });

  it("renders recent manager activity from audit logs", async () => {
    listManagerActivityMock.mockResolvedValue([
      {
        id: 101,
        created_at: new Date().toISOString(),
        action: "create_bucket",
        entity_type: "bucket",
        entity_id: "research-data",
        account_id: 1,
        account_name: "Account Alpha",
        status: "success",
        user_email: "manager@example.com",
      },
    ]);
    useExecutionContextMock.mockReturnValue({
      contexts: [
        buildExecutionContext("account-1", {
          display_name: "Account Alpha",
          storage_endpoint_capabilities: { iam: true, metrics: true, usage: true },
        }),
      ],
      selectedContextId: "account-1",
      requiresContextSelection: false,
      sessionAccountName: null,
      selectedContextKind: "account",
      hasExecutionContext: true,
      contextIdForApi: "account-1",
      accessMode: "default",
      managerStatsEnabled: false,
      managerStatsMessage: null,
      managerBrowserEnabled: true,
      managerFeatureStates: ACTIVITY_FEATURE_STATES,
    });

    render(
      <MemoryRouter>
        <ManagerDashboard />
      </MemoryRouter>
    );

    await waitFor(() => expect(listManagerActivityMock).toHaveBeenCalledWith("account-1", { limit: 5 }));
    expect(await screen.findByText("Bucket created")).toBeInTheDocument();
    expect(screen.getByText("research-data")).toBeInTheDocument();
  });

  it("keeps duplicate-looking recent activity rows keyed by audit id", async () => {
    const consoleErrorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const createdAt = new Date().toISOString();
    listManagerActivityMock.mockResolvedValue([
      {
        id: 101,
        created_at: createdAt,
        action: "create_iam_user",
        entity_type: "iam_user",
        entity_id: "browser",
        account_id: 1,
        account_name: "Account Alpha",
        status: "success",
        user_email: "manager@example.com",
      },
      {
        id: 102,
        created_at: createdAt,
        action: "create_iam_user",
        entity_type: "iam_user",
        entity_id: "browser",
        account_id: 1,
        account_name: "Account Alpha",
        status: "success",
        user_email: "manager@example.com",
      },
    ]);
    useExecutionContextMock.mockReturnValue({
      contexts: [
        buildExecutionContext("account-1", {
          display_name: "Account Alpha",
          storage_endpoint_capabilities: { iam: true, metrics: true, usage: true },
        }),
      ],
      selectedContextId: "account-1",
      requiresContextSelection: false,
      sessionAccountName: null,
      selectedContextKind: "account",
      hasExecutionContext: true,
      contextIdForApi: "account-1",
      accessMode: "default",
      managerStatsEnabled: false,
      managerStatsMessage: null,
      managerBrowserEnabled: true,
      managerFeatureStates: ACTIVITY_FEATURE_STATES,
    });

    render(
      <MemoryRouter>
        <ManagerDashboard />
      </MemoryRouter>
    );

    expect(await screen.findAllByText("IAM user created")).toHaveLength(2);
    expect(
      consoleErrorSpy.mock.calls.some((call) =>
        call.some((part) => String(part).includes("Encountered two children with the same key"))
      )
    ).toBe(false);
    consoleErrorSpy.mockRestore();
  });

  it("shows an empty recent activity state only after an empty successful response", async () => {
    useExecutionContextMock.mockReturnValue({
      contexts: [
        buildExecutionContext("account-1", {
          display_name: "Account Alpha",
          storage_endpoint_capabilities: { iam: true, metrics: true, usage: true },
        }),
      ],
      selectedContextId: "account-1",
      requiresContextSelection: false,
      sessionAccountName: null,
      selectedContextKind: "account",
      hasExecutionContext: true,
      contextIdForApi: "account-1",
      accessMode: "default",
      managerStatsEnabled: false,
      managerStatsMessage: null,
      managerBrowserEnabled: true,
      managerFeatureStates: ACTIVITY_FEATURE_STATES,
    });

    render(
      <MemoryRouter>
        <ManagerDashboard />
      </MemoryRouter>
    );

    await waitFor(() => expect(listManagerActivityMock).toHaveBeenCalledWith("account-1", { limit: 5 }));
    expect(await screen.findByText("No recent activity.")).toBeInTheDocument();
  });

  it("keeps recent activity silent when audit activity loading fails", async () => {
    listManagerActivityMock.mockRejectedValue(new Error("activity unavailable"));
    useExecutionContextMock.mockReturnValue({
      contexts: [
        buildExecutionContext("account-1", {
          display_name: "Account Alpha",
          storage_endpoint_capabilities: { iam: true, metrics: true, usage: true },
        }),
      ],
      selectedContextId: "account-1",
      requiresContextSelection: false,
      sessionAccountName: null,
      selectedContextKind: "account",
      hasExecutionContext: true,
      contextIdForApi: "account-1",
      accessMode: "default",
      managerStatsEnabled: false,
      managerStatsMessage: null,
      managerBrowserEnabled: true,
      managerFeatureStates: ACTIVITY_FEATURE_STATES,
    });

    render(
      <MemoryRouter>
        <ManagerDashboard />
      </MemoryRouter>
    );

    await waitFor(() => expect(listManagerActivityMock).toHaveBeenCalledWith("account-1", { limit: 5 }));
    await waitFor(() => expect(screen.queryByText("No recent activity.")).not.toBeInTheDocument());
    expect(screen.queryByText("activity unavailable")).not.toBeInTheDocument();
  });

  it("renders a bucket metric card and bucket ranking link", async () => {
    listBucketsMock.mockResolvedValue([{ name: "bucket-a" }, { name: "bucket-b" }]);
    fetchManagerContextMock.mockResolvedValue({
      access_mode: "admin",
      manager_stats_enabled: true,
      max_buckets: 4,
      max_users: 1_000_000,
      max_roles: 1_000,
      max_groups: 1_000,
      quota_max_size_bytes: 10 * 1024 ** 3,
      quota_max_objects: 24,
    });
    fetchManagerUsageTrendsMock.mockResolvedValue({
      storage: { window: "month", label: "last 30 days", period_start: "2026-05-10", used_bytes: 4 * 1024 ** 3 },
      buckets: { window: "month", label: "last 30 days", period_start: "2026-05-10", bucket_count: 1 },
      objects: { window: "month", label: "last 30 days", period_start: "2026-05-10", used_objects: 8 },
    });
    useManagerStatsMock.mockReturnValue({
      stats: {
        total_buckets: 2,
        total_bytes: 5 * 1024 ** 3,
        total_objects: 12,
        bucket_usage: [
          { name: "bucket-a", used_bytes: 2_000, object_count: 8 },
          { name: "bucket-b", used_bytes: 1_000, object_count: 4 },
        ],
      },
      loading: false,
      error: null,
    });
    useIamOverviewMock.mockReturnValue({
      overview: { iam_users: 2, iam_groups: 1, iam_roles: 3, iam_policies: 0 },
      loading: false,
      error: null,
    });
    useExecutionContextMock.mockReturnValue({
      contexts: [
        buildExecutionContext("account-1", {
          display_name: "User9001",
          storage_endpoint_capabilities: { iam: true, metrics: true, usage: true },
        }),
      ],
      selectedContextId: "account-1",
      requiresContextSelection: false,
      sessionAccountName: null,
      selectedContextKind: "account",
      hasExecutionContext: true,
      contextIdForApi: "account-1",
      accessMode: "default",
      managerStatsEnabled: true,
      managerStatsMessage: null,
      managerTrafficEnabled: true,
      managerBrowserEnabled: true,
    });

    render(
      <MemoryRouter>
        <ManagerDashboard />
      </MemoryRouter>
    );

    const kpiRow = document.querySelector('[data-workspace-dashboard-kpi-row="true"]');
    expect(kpiRow).toBeInTheDocument();
    expect(
      Array.from(kpiRow!.querySelectorAll("[data-kpi-card]"), (card) => card.getAttribute("data-kpi-card")),
    ).toEqual(["Storage used", "Objects", "Buckets", "Transfer"]);
    expect(screen.getByText("Top buckets by storage")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /^bucket-a\b/ })).toHaveAttribute("href", "/manager/buckets/bucket-a");
    expect(screen.getByRole("link", { name: /^bucket-b\b/ })).toHaveAttribute("href", "/manager/buckets/bucket-b");
    expect(
      await screen.findByRole(
        "link",
        { name: /Buckets\s+2\s+of 4 buckets \(50%\)/i },
        { timeout: 5_000 },
      ),
    ).toHaveAttribute("href", "/manager/buckets");
    expect(screen.getByRole("meter", { name: "Storage used quota usage" })).toHaveAttribute("aria-valuenow", "50");
    expect(screen.getByRole("meter", { name: "Buckets quota usage" })).toHaveAttribute("aria-valuenow", "50");
    expect(screen.getByRole("meter", { name: "Objects quota usage" })).toHaveAttribute("aria-valuenow", "50");
    const quotaStatus = screen.getByRole("heading", { name: "Quota status" }).closest("section");
    expect(quotaStatus).not.toBeNull();
    const quotaStatusScope = within(quotaStatus!);
    expect(
      Array.from(quotaStatus!.querySelectorAll("[data-quota-status-row]"), (row) => row.getAttribute("data-quota-status-row")),
    ).toEqual(["Storage", "Objects", "Buckets", "Users", "Roles", "Groups"]);
    expect(quotaStatusScope.getByText("Buckets")).toBeInTheDocument();
    expect(quotaStatus!.querySelector('[data-quota-status-row="Buckets"]')).toHaveTextContent("2 / 4");
    expect(quotaStatusScope.getByRole("link", { name: /view all buckets/i })).toHaveAttribute("href", "/manager/buckets");
    expect(quotaStatusScope.getByText("Users")).toBeInTheDocument();
    expect(quotaStatus!.querySelector('[data-quota-status-row="Users"]')).toHaveTextContent("2 / 1,000,000");
    expect(quotaStatusScope.getByRole("link", { name: /view all users/i })).toHaveAttribute("href", "/manager/users");
    expect(quotaStatusScope.getByText("Roles")).toBeInTheDocument();
    expect(quotaStatus!.querySelector('[data-quota-status-row="Roles"]')).toHaveTextContent("3 / 1,000");
    expect(quotaStatusScope.getByRole("link", { name: /view all roles/i })).toHaveAttribute("href", "/manager/roles");
    expect(quotaStatusScope.getByText("Groups")).toBeInTheDocument();
    expect(quotaStatus!.querySelector('[data-quota-status-row="Groups"]')).toHaveTextContent("1 / 1,000");
    expect(quotaStatusScope.getByRole("link", { name: /view all groups/i })).toHaveAttribute("href", "/manager/groups");
    expect(screen.queryByRole("heading", { name: "Access management" })).not.toBeInTheDocument();
    expect(quotaStatusScope.queryByText("Bandwidth (month)")).not.toBeInTheDocument();
    expect(await screen.findByText(trendText("1.0 GB vs last 30 days"))).toBeInTheDocument();
    expect(screen.getByText("Growth (last 30 days)")).toBeInTheDocument();
    expect(screen.getByText(trendText("1 vs last 30 days"))).toBeInTheDocument();
    expect(screen.getByText(trendText("4 vs last 30 days"))).toBeInTheDocument();
    expect(
      within(screen.getByTestId("manager-dashboard-top-buckets-card")).getByRole("link", { name: /view all buckets/i }),
    ).toHaveAttribute("href", "/manager/buckets");
  });

  it("renders fallback usage trend labels with negative and neutral deltas", async () => {
    fetchManagerUsageTrendsMock.mockResolvedValue({
      storage: { window: "week", label: "last week", period_start: "2026-06-02", used_bytes: 6 * 1024 ** 3 },
      buckets: { window: "day", label: "yesterday", period_start: "2026-06-08", bucket_count: 2 },
      objects: { window: "week", label: "last week", period_start: "2026-06-02", used_objects: 10 },
    });
    useManagerStatsMock.mockReturnValue({
      stats: {
        total_buckets: 2,
        total_bytes: 5 * 1024 ** 3,
        total_objects: 12,
        bucket_usage: [{ name: "bucket-a", used_bytes: 2_000, object_count: 8 }],
      },
      loading: false,
      error: null,
    });
    useExecutionContextMock.mockReturnValue({
      contexts: [
        buildExecutionContext("account-1", {
          display_name: "Account Alpha",
          storage_endpoint_capabilities: { iam: true, metrics: true, usage: true },
        }),
      ],
      selectedContextId: "account-1",
      requiresContextSelection: false,
      sessionAccountName: null,
      selectedContextKind: "account",
      hasExecutionContext: true,
      contextIdForApi: "account-1",
      accessMode: "default",
      managerStatsEnabled: true,
      managerStatsMessage: null,
      managerBrowserEnabled: true,
    });

    render(
      <MemoryRouter>
        <ManagerDashboard />
      </MemoryRouter>
    );

    expect(await screen.findByText(trendText("1.0 GB vs last week"))).toBeInTheDocument();
    expect(screen.getByText("Growth (last week)")).toBeInTheDocument();
    expect(screen.queryByText("Growth (30 days)")).not.toBeInTheDocument();
    expect(screen.getByText(trendText("0 vs yesterday"))).toBeInTheDocument();
    expect(screen.getByText(trendText("2 vs last week"))).toBeInTheDocument();
  });

  it("renders the manager browser page from the active Manager context only", async () => {
    render(
      <MemoryRouter>
        <ManagerBrowserPage />
      </MemoryRouter>
    );

    expect(await screen.findByText("Select a Manager context")).toBeInTheDocument();
    expect(within(screen.getByRole("navigation")).getByText("Manager")).toBeInTheDocument();
    expect(within(screen.getByRole("navigation")).getByText("Browser")).toBeInTheDocument();
    expect(screen.queryByText("Execution context")).not.toBeInTheDocument();
    expect(listExecutionContextsMock).not.toHaveBeenCalledWith("browser", expect.anything());
  });

  it.each([
    { kind: "account", id: "account-1", accessMode: "admin", identity: "RGW-ROOT" },
    { kind: "s3_user", id: "s3u-1", accessMode: "s3_user", identity: "RGW-USER" },
  ] as const)("shows the shared identity and selected bucket in manager browser for $kind", async ({ kind, id, accessMode, identity }) => {
    useExecutionContextMock.mockReturnValue({
      contexts: [
        buildExecutionContext(id, {
          kind,
          display_name: "Storage context",
          storage_endpoint_capabilities: { iam: true },
        }),
      ],
      selectedContextId: id,
      requiresContextSelection: false,
      sessionAccountName: null,
      selectedContextKind: kind,
      hasExecutionContext: true,
      contextIdForApi: id,
      managerStatsEnabled: true,
      managerStatsMessage: null,
      managerBrowserEnabled: true,
      managerBrowserMessage: null,
      iamIdentity: identity,
      accessMode,
    });

    render(
      <MemoryRouter initialEntries={[`/manager/browser?ctx=${id}`]}>
        <ManagerBrowserPage />
      </MemoryRouter>
    );

    const embed = await screen.findByTestId("browser-embed");
    expect(embed).toHaveAttribute("data-account-id", id);
    expect(embed).toHaveAttribute("data-workspace-surface", "manager");
    expect(screen.queryByText("Effective S3 identity")).not.toBeInTheDocument();
    expect(screen.getByLabelText(`RGW: ${identity}`)).toBeInTheDocument();
    expect(
      screen.getAllByText(
        `Data access uses a shared S3 identity (${identity}). Prefer personal S3 access.`,
      ),
    ).not.toHaveLength(0);
    fireEvent.click(embed);

    expect(within(screen.getByRole("navigation")).getByText("bucket-a")).toBeInTheDocument();
    expect(listExecutionContextsMock).not.toHaveBeenCalledWith("browser", expect.anything());
  });

  it("does not mount the data plane while Manager Browser access is loading or denied", () => {
    useExecutionContextMock.mockReturnValue({
      contexts: [buildExecutionContext("account-1", { display_name: "Account Alpha" })],
      selectedContextId: "account-1",
      hasExecutionContext: true,
      contextIdForApi: "account-1",
      selectedContextKind: "account",
      accessMode: "admin",
      managerBrowserEnabled: false,
      managerBrowserMessage: "Explicit data access is required.",
      iamIdentity: "RGW-ROOT",
    });

    const { rerender } = render(
      <MemoryRouter>
        <ManagerBrowserPage />
      </MemoryRouter>
    );
    expect(screen.getByText("Browser unavailable for this context")).toBeInTheDocument();
    expect(screen.getByText("Explicit data access is required.")).toBeInTheDocument();
    expect(screen.queryByTestId("browser-embed")).not.toBeInTheDocument();

    useExecutionContextMock.mockReturnValue({
      contexts: [buildExecutionContext("account-1", { display_name: "Account Alpha" })],
      selectedContextId: "account-1",
      hasExecutionContext: true,
      contextIdForApi: "account-1",
      selectedContextKind: "account",
      accessMode: "admin",
      managerBrowserEnabled: null,
      managerBrowserMessage: null,
      iamIdentity: "RGW-ROOT",
    });
    rerender(
      <MemoryRouter>
        <ManagerBrowserPage />
      </MemoryRouter>
    );
    expect(screen.getByText("Checking Browser access")).toBeInTheDocument();
    expect(screen.queryByTestId("browser-embed")).not.toBeInTheDocument();
  });

  it("renders the manager buckets page without a page-level context strip", () => {
    render(
      <MemoryRouter>
        <BucketsPage />
      </MemoryRouter>
    );

    expect(screen.getByText("Select a context before managing buckets")).toBeInTheDocument();
    expect(screen.queryByText("Execution context")).not.toBeInTheDocument();
  });

  it("retains a failed bucket draft and closes after the successful context-bound create and refresh", async () => {
    const user = userEvent.setup();
    setSelectedManagerAccountContext();
    createBucketMock.mockRejectedValueOnce(new Error("Create unavailable")).mockResolvedValueOnce({});
    render(<MemoryRouter><BucketsPage /></MemoryRouter>);
    await waitFor(() => expect(screen.getByRole("button", { name: "Create bucket" })).toBeEnabled());
    await user.click(screen.getByRole("button", { name: "Create bucket" }));
    const form = within(screen.getByRole("form", { name: "Create bucket" }));
    await user.type(form.getByRole("textbox", { name: "Bucket name" }), "new-bucket");
    await user.click(form.getByRole("switch", { name: "Custom LocationConstraint" }));
    await user.type(form.getByRole("textbox", { name: "LocationConstraint" }), " eu-west-1 ");
    await user.click(form.getByRole("switch", { name: "Versioning" }));
    await user.click(form.getByRole("button", { name: "Create bucket" }));
    expect(await form.findByRole("alert")).toHaveTextContent("Create unavailable");
    expect(form.getByRole("textbox", { name: "Bucket name" })).toHaveValue("new-bucket");
    expect(form.getByRole("switch", { name: "Versioning" })).toBeChecked();
    let refresh!: (rows: Array<{ name: string }>) => void;
    listBucketsMock.mockImplementationOnce(() => new Promise(resolve => { refresh = resolve; }));
    await user.click(form.getByRole("button", { name: "Create bucket" }));
    expect(createBucketMock).toHaveBeenCalledTimes(2);
    expect(createBucketMock).toHaveBeenLastCalledWith("new-bucket", "account-1", { versioning: true, locationConstraint: "eu-west-1" });
    expect(form.getByRole("button", { name: "Creating..." })).toBeDisabled();
    expect(form.getByRole("textbox", { name: "Bucket name" })).toBeDisabled();
    expect(form.queryByRole("alert")).not.toBeInTheDocument();
    listBucketsMock.mockResolvedValue([{ name: "new-bucket" }]);
    await act(async () => refresh([{ name: "new-bucket" }]));
    await waitFor(() => expect(screen.queryByRole("form", { name: "Create bucket" })).not.toBeInTheDocument());
    expect(await screen.findByText("new-bucket")).toBeVisible();
    expect(screen.getByText("Bucket created")).toBeVisible();
  });

  it("keeps the last bucket list visible when a refresh times out", async () => {
    window.sessionStorage.setItem(MANAGER_BUCKET_COLUMNS_SESSION_STORAGE_KEY, JSON.stringify(["used_bytes"]));
    listBucketsMock
      .mockResolvedValueOnce([{ name: "known-bucket", used_bytes: 1024 }])
      .mockRejectedValueOnce(Object.assign(new Error("timeout"), { code: "ECONNABORTED" }));
    setSelectedManagerAccountContext();

    render(
      <MemoryRouter>
        <BucketsPage />
      </MemoryRouter>
    );

    expect(await screen.findByText("known-bucket")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Columns" }));
    fireEvent.click(screen.getByLabelText("Used"));

    expect(await screen.findByText(/Showing the last available bucket list/)).toBeInTheDocument();
    expect(screen.getByText("known-bucket")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toHaveClass("ui-list-action", "ui-list-action-ghost");
    expect(screen.getByRole("button", { name: "Create bucket" })).toBeDisabled();
  });

  it("distinguishes an unavailable bucket inventory from an empty one", async () => {
    listBucketsMock.mockRejectedValueOnce(new ApiError("Request timeout", {
      code: "ETIMEDOUT",
      response: {
        status: 504,
        data: { detail: "Read timeout" },
        headers: {},
      },
    }));
    setSelectedManagerAccountContext();

    render(
      <MemoryRouter>
        <BucketsPage />
      </MemoryRouter>
    );

    expect(
      await screen.findByText("Read timeout")
    ).toBeInTheDocument();
    expect(screen.getByText("— buckets")).toBeInTheDocument();
    expect(screen.queryByText("0 bucket(s)")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toHaveClass("ui-list-action", "ui-list-action-ghost");
    expect(screen.getByRole("button", { name: "Create bucket" })).toBeDisabled();
  });

  it("offers the Notifications bucket column when SNS is enabled and requests notifications enrichment", async () => {
    listBucketsMock.mockResolvedValue([
      {
        name: "bucket-a",
        used_bytes: 1024,
        object_count: 1,
        features: {
          notifications: { state: "Configured", tone: "active" },
        },
      },
    ]);
    useExecutionContextMock.mockReturnValue({
      contexts: [
        buildExecutionContext("account-1", {
          display_name: "Account Alpha",
          endpoint_provider: "ceph",
          storage_endpoint_capabilities: { iam: true, metrics: true, usage: true, sns: true },
        }),
      ],
      selectedContextId: "account-1",
      requiresContextSelection: false,
      sessionAccountName: null,
      selectedContextKind: "account",
      hasExecutionContext: true,
      contextIdForApi: "account-1",
      accessMode: "default",
      managerStatsEnabled: true,
      managerStatsMessage: null,
      managerBrowserEnabled: true,
    });

    render(
      <MemoryRouter>
        <BucketsPage />
      </MemoryRouter>
    );

    expect(await screen.findByText("bucket-a")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Columns" }));
    const notificationsColumn = await screen.findByLabelText("Notifications");

    fireEvent.click(notificationsColumn);

    await waitFor(() =>
      expect(listBucketsMock.mock.calls.at(-1)?.[1]).toEqual(
        expect.objectContaining({
          include: expect.arrayContaining(["notifications"]),
        })
      )
    );
  });

  it("renders manager buckets through the shared responsive table contract", async () => {
    window.sessionStorage.setItem(
      MANAGER_BUCKET_COLUMNS_SESSION_STORAGE_KEY,
      JSON.stringify(["used_bytes", "object_count", "quota_max_size_bytes", "quota_max_objects"])
    );
    listBucketsMock.mockResolvedValue([
      {
        name: "bucket-responsive",
        used_bytes: 1024,
        object_count: 7,
        quota_max_size_bytes: 2048,
        quota_max_objects: 14,
      },
    ]);
    setSelectedManagerAccountContext();

    render(
      <MemoryRouter>
        <BucketsPage />
      </MemoryRouter>
    );

    expect(await screen.findByText("bucket-responsive")).toBeInTheDocument();
    expect(screen.getByLabelText("Search")).toHaveAttribute("type", "search");
    expect(screen.getByLabelText("Search")).toHaveAttribute("placeholder", "Search by name");
    fireEvent.change(screen.getByLabelText("Search"), { target: { value: "missing" } });
    expect(screen.queryByText("bucket-responsive")).not.toBeInTheDocument();
    expect(screen.getByText("No buckets match this search.")).toBeVisible();
    fireEvent.change(screen.getByLabelText("Search"), { target: { value: "responsive" } });
    expect(screen.getByText("bucket-responsive")).toBeInTheDocument();
    expect(screen.getByRole("table")).toHaveClass("responsive-data-table");
    expect(screen.getByText("bucket-responsive").closest("td")).toHaveAttribute("data-mobile-primary", "true");
    expect(screen.getByText("1.0 KB").closest("td")).toHaveAttribute("data-label", "Used");
    expect(screen.getByText("7").closest("td")).toHaveAttribute("data-label", "Objects");
    expect(screen.getByRole("meter", { name: "Storage quota usage" })).toHaveAttribute("aria-valuenow", "50");
    expect(screen.getByRole("meter", { name: "Object quota usage" })).toHaveAttribute("aria-valuenow", "50");
    expect(screen.getByRole("link", { name: "Configure" }).closest("td")).toHaveAttribute(
      "data-mobile-actions",
      "true"
    );
  });

  it("sorts manager buckets by name ascending by default", async () => {
    listBucketsMock.mockResolvedValue([
      { name: "zeta", used_bytes: 1 },
      { name: "alpha", used_bytes: 10_000 },
      { name: "middle", used_bytes: 100 },
    ]);
    setSelectedManagerAccountContext();

    render(
      <MemoryRouter>
        <BucketsPage />
      </MemoryRouter>
    );

    expect(await screen.findByText("alpha")).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Name" })).toHaveAttribute("aria-sort", "ascending");
    expect(screen.getByRole("columnheader", { name: "Used" })).toHaveAttribute("aria-sort", "none");
    expect(screen.getAllByRole("row").slice(1).map((row) => row.textContent)).toEqual([
      expect.stringContaining("alpha"),
      expect.stringContaining("middle"),
      expect.stringContaining("zeta"),
    ]);
  });

  it("opens bucket configuration from the row without duplicating the name link", async () => {
    window.sessionStorage.setItem(
      MANAGER_BUCKET_COLUMNS_SESSION_STORAGE_KEY,
      JSON.stringify(["used_bytes", "object_count"])
    );
    listBucketsMock.mockResolvedValue([
      {
        name: "bucket-clickable",
        used_bytes: 1024,
        object_count: 7,
      },
    ]);
    setSelectedManagerAccountContext();

    render(
      <MemoryRouter initialEntries={["/manager/buckets"]}>
        <Routes>
          <Route path="/manager/buckets" element={<BucketsPage />} />
          <Route path="/manager/buckets/:bucketName" element={<div>Bucket configuration route</div>} />
        </Routes>
      </MemoryRouter>
    );

    const bucketName = await screen.findByText("bucket-clickable");
    expect(bucketName).toHaveClass("block", "[overflow-wrap:anywhere]", "md:truncate");
    expect(screen.queryByRole("link", { name: "bucket-clickable" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Configure" })).toHaveAttribute(
      "data-table-default-action",
      "true"
    );

    fireEvent.click(screen.getByText("1.0 KB"));

    expect(await screen.findByText("Bucket configuration route")).toBeInTheDocument();
  });

  it("opens the delete-with-purge page for a non-empty bucket when purge access is enabled", async () => {
    bucketPurgeEnabled = true;
    setManagerUser({ bucketPurge: true });
    listBucketsMock.mockResolvedValue([
      {
        name: "bucket-a",
        used_bytes: 1024,
        object_count: 12,
      },
    ]);
    setSelectedManagerAccountContext();

    render(
      <MemoryRouter>
        <BucketsPage />
      </MemoryRouter>
    );

    expect(await screen.findByText("bucket-a")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Purge and Delete" }));

    expect(await screen.findByRole("heading", { name: "Purge and delete bucket" })).toBeInTheDocument();
    expect(screen.getByLabelText("Type DELETE BUCKET bucket-a")).toBeInTheDocument();
    expect(
      screen.getByText(
        "This deletes current objects, historical versions, and delete markers, then removes the bucket and its S3 configuration."
      )
    ).toBeInTheDocument();
  });

  it("opens the normal delete confirmation for an empty bucket without purge access", async () => {
    listBucketsMock.mockResolvedValue([
      {
        name: "bucket-empty",
        used_bytes: 0,
        object_count: 0,
      },
    ]);
    setSelectedManagerAccountContext();

    render(
      <MemoryRouter>
        <BucketsPage />
      </MemoryRouter>
    );

    expect(await screen.findByText("bucket-empty")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));

    expect(await screen.findByRole("dialog", { name: "Delete bucket" })).toBeInTheDocument();
    expect(
      screen.getByText("This permanently removes the bucket after server-side checks confirm it is empty.")
    ).toBeInTheDocument();
    expect(screen.queryByLabelText("Type DELETE BUCKET bucket-empty")).not.toBeInTheDocument();
  });

  it("uses the structured bucket-not-empty error code after a delete race", async () => {
    listBucketsMock.mockResolvedValue([
      {
        name: "bucket-race",
        used_bytes: 0,
        object_count: 0,
      },
    ]);
    deleteBucketMock.mockRejectedValue(
      new ApiError("Request failed", {
        response: {
          status: 409,
          data: {
            detail: {
              code: "bucket_not_empty",
              message: "Storage returned a conflict.",
            },
          },
          headers: {},
        },
      }),
    );
    setSelectedManagerAccountContext();

    render(
      <MemoryRouter>
        <BucketsPage />
      </MemoryRouter>
    );

    expect(await screen.findByText("bucket-race")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    fireEvent.click(await screen.findByRole("button", { name: "Delete bucket" }));

    expect(
      await screen.findByText("Bucket 'bucket-race' is not empty. Empty it before deleting."),
    ).toBeInTheDocument();
  });

  it("preserves unrelated conflict details when bucket deletion returns HTTP 409", async () => {
    listBucketsMock.mockResolvedValue([
      {
        name: "bucket-conflict",
        used_bytes: 0,
        object_count: 0,
      },
    ]);
    deleteBucketMock.mockRejectedValue(
      new ApiError("Request failed", {
        response: {
          status: 409,
          data: {
            detail: {
              code: "bucket_state_conflict",
              message: "Bucket state changed concurrently.",
            },
          },
          headers: {},
        },
      }),
    );
    setSelectedManagerAccountContext();

    render(
      <MemoryRouter>
        <BucketsPage />
      </MemoryRouter>
    );

    expect(await screen.findByText("bucket-conflict")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    fireEvent.click(await screen.findByRole("button", { name: "Delete bucket" }));

    expect(await screen.findByText("Bucket state changed concurrently.")).toBeInTheDocument();
    expect(
      screen.queryByText("Bucket 'bucket-conflict' is not empty. Empty it before deleting."),
    ).not.toBeInTheDocument();
  });

  it("keeps non-empty delete guidance compact when purge access is unavailable", async () => {
    listBucketsMock.mockResolvedValue([
      {
        name: "bucket-filled",
        used_bytes: 1024,
        object_count: 12,
      },
    ]);
    setSelectedManagerAccountContext();

    render(
      <MemoryRouter>
        <BucketsPage />
      </MemoryRouter>
    );

    const bucketRow = (await screen.findByText("bucket-filled")).closest("tr");
    expect(bucketRow).not.toBeNull();
    const deleteButton = within(bucketRow!).getByRole("button", { name: "Delete" });
    expect(deleteButton).toBeDisabled();
    expect(deleteButton.parentElement).toHaveAttribute(
      "title",
      "Bucket is not empty. Empty it first, or enable bucket purge access to delete it from Manager."
    );
    expect(within(bucketRow!).queryByText("Not empty")).not.toBeInTheDocument();
    expect(
      within(bucketRow!).queryByText("Bucket is not empty. Empty it first, or enable bucket purge access to delete it from Manager.")
    ).not.toBeInTheDocument();
  });

  it("opens the normal delete confirmation when object count is unknown without purge access", async () => {
    listBucketsMock.mockResolvedValue([
      {
        name: "bucket-unknown",
      },
    ]);
    setSelectedManagerAccountContext();

    render(
      <MemoryRouter>
        <BucketsPage />
      </MemoryRouter>
    );

    expect(await screen.findByText("bucket-unknown")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));

    expect(await screen.findByRole("dialog", { name: "Delete bucket" })).toBeInTheDocument();
    expect(
      screen.getByText("This permanently removes the bucket after server-side checks confirm it is empty.")
    ).toBeInTheDocument();
    expect(screen.queryByLabelText("Type DELETE BUCKET bucket-unknown")).not.toBeInTheDocument();
  });

  it("allows manager delete-with-purge when the visible object count exceeds 10000", async () => {
    bucketPurgeEnabled = true;
    setManagerUser({ bucketPurge: true });
    listBucketsMock.mockResolvedValue([
      {
        name: "bucket-huge",
        used_bytes: 1024,
        object_count: 10001,
      },
    ]);
    setSelectedManagerAccountContext();

    render(
      <MemoryRouter>
        <BucketsPage />
      </MemoryRouter>
    );

    expect(await screen.findByText("bucket-huge")).toBeInTheDocument();
    const deleteButton = screen.getByRole("button", { name: "Purge and Delete" });
    expect(deleteButton).toBeEnabled();
    fireEvent.click(deleteButton);

    expect(await screen.findByRole("heading", { name: "Purge and delete bucket" })).toBeInTheDocument();
    expect(screen.getByLabelText("Type DELETE BUCKET bucket-huge")).toBeInTheDocument();
  });

  it("loads manager bucket feature summaries only when a feature chip is focused", async () => {
    window.sessionStorage.setItem(
      MANAGER_BUCKET_COLUMNS_SESSION_STORAGE_KEY,
      JSON.stringify(["used_bytes", "object_count", "tags", "lifecycle_rules"])
    );
    listBucketsMock.mockResolvedValue([
      {
        name: "bucket-a",
        used_bytes: 1024,
        object_count: 1,
        tags: [{ key: "env", value: "prod" }],
        features: {
          lifecycle_rules: { state: "Enabled", tone: "active" },
        },
      },
    ]);
    getBucketPropertiesMock.mockResolvedValue({
      versioning_status: "Disabled",
      lifecycle_rules: [{ id: "archive-rule", status: "Enabled", prefix: "logs/" }],
      cors_rules: [],
    });
    useExecutionContextMock.mockReturnValue({
      contexts: [
        buildExecutionContext("account-1", {
          display_name: "Account Alpha",
          endpoint_provider: "ceph",
          storage_endpoint_capabilities: { iam: true, metrics: true, usage: true, sns: true },
        }),
      ],
      selectedContextId: "account-1",
      requiresContextSelection: false,
      sessionAccountName: null,
      selectedContextKind: "account",
      hasExecutionContext: true,
      contextIdForApi: "account-1",
      accessMode: "default",
      managerStatsEnabled: true,
      managerStatsMessage: null,
      managerBrowserEnabled: true,
    });

    render(
      <MemoryRouter>
        <BucketsPage />
      </MemoryRouter>
    );

    expect(await screen.findByText("bucket-a")).toBeInTheDocument();
    expect(getBucketPropertiesMock).not.toHaveBeenCalled();

    fireEvent.focus(screen.getByRole("button", { name: "S3 tags details" }));
    expect(await screen.findByText("env: prod")).toBeInTheDocument();
    expect(getBucketPropertiesMock).not.toHaveBeenCalled();

    fireEvent.focus(screen.getByRole("button", { name: "Lifecycle rules details" }));

    await waitFor(() => expect(getBucketPropertiesMock).toHaveBeenCalledWith("account-1", "bucket-a"));
    expect(await screen.findByText("archive-rule: Enabled - Prefix: logs/")).toBeInTheDocument();
  });
});

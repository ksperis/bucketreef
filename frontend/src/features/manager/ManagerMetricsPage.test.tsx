import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";

import ManagerMetricsPage from "./ManagerMetricsPage";
import { buildEffectiveUserAccess } from "../../test/effectiveAccess";
import { setSessionUserCache } from "../../utils/workspaces";

const useExecutionContextMock = vi.fn();
const useManagerStatsMock = vi.fn();
const fetchManagerUsageHistoryTrendsMock = vi.fn();
const getManagerUsageStatsAggregateMock = vi.fn();
const streamManagerUsageStatsAggregateMock = vi.fn();
const getManagerCostMeMock = vi.fn();
let usageHistoryEnabled = false;
let bucketUsageStatsEnabled = false;
let costEnabled = false;
let costEstimationEnabled = false;

vi.mock("./ExecutionContextProvider", () => ({
  useExecutionContext: () => useExecutionContextMock(),
}));

vi.mock("./useManagerStats", () => ({
  useManagerStats: (...args: unknown[]) => useManagerStatsMock(...args),
}));

vi.mock("../../api/usageHistory", () => ({
  fetchManagerUsageHistoryTrends: (...args: unknown[]) => fetchManagerUsageHistoryTrendsMock(...args),
}));

vi.mock("../../api/bucketUsageStats", () => ({
  getManagerUsageStatsAggregate: (...args: unknown[]) => getManagerUsageStatsAggregateMock(...args),
  streamManagerUsageStatsAggregate: (...args: unknown[]) => streamManagerUsageStatsAggregateMock(...args),
}));

vi.mock("../../api/cost", () => ({
  getManagerCostMe: (...args: unknown[]) => getManagerCostMeMock(...args),
}));

vi.mock("../../components/GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({
    generalSettings: {
      usage_history_enabled: usageHistoryEnabled,
      cost_enabled: costEnabled,
    },
  }),
}));

vi.mock("./TrafficAnalytics", () => ({
  default: ({ visible = true }: { visible?: boolean }) => (visible ? <div data-testid="traffic-analytics">traffic</div> : null),
}));

vi.mock("recharts", () => {
  const Passthrough = ({ children }: { children?: ReactNode }) => <div>{children}</div>;
  return {
    Area: Passthrough,
    AreaChart: ({ children, data }: { children?: ReactNode; data?: Array<{ timestampMs?: number }> }) => (
      <div data-testid="usage-area-chart" data-timestamps={JSON.stringify(data?.map((point) => point.timestampMs))}>{children}</div>
    ),
    Bar: Passthrough,
    BarChart: Passthrough,
    CartesianGrid: Passthrough,
    Cell: () => null,
    Legend: () => null,
    Line: Passthrough,
    LineChart: Passthrough,
    Pie: Passthrough,
    PieChart: Passthrough,
    ResponsiveContainer: Passthrough,
    Tooltip: () => null,
    XAxis: () => null,
    YAxis: () => null,
  };
});

function buildContext({
  managerStatsEnabled = true,
  managerStatsMessage = null,
  capabilities = { metrics: true, usage: true },
  contextId = "conn-1",
  accessMode = "connection",
}: {
  managerStatsEnabled?: boolean;
  managerStatsMessage?: string | null;
  capabilities?: { metrics?: boolean; usage?: boolean };
  contextId?: string;
  accessMode?: string;
} = {}) {
  return {
    contexts: [
      {
        id: contextId,
        display_name: "Ceph connection",
        storage_endpoint_capabilities: capabilities,
      },
    ],
    selectedContextId: contextId,
    selectedStorageEndpointCapabilities: capabilities,
    requiresContextSelection: true,
    hasExecutionContext: true,
    contextIdForApi: contextId,
    accessMode,
    managerStatsEnabled,
    managerStatsMessage,
    managerFeatureStates: {
      bucket_usage_stats: { enabled: bucketUsageStatsEnabled, source: "platform" },
      cost_estimation: { enabled: costEstimationEnabled, source: "resource" },
    },
  };
}

function buildStatsResult(overrides?: Record<string, unknown>) {
  return {
    stats: {
      total_buckets: 1,
      bucket_usage: [{ name: "alpha", used_bytes: 42, object_count: 2 }],
    },
    loading: false,
    error: null,
    reload: vi.fn(),
    ...overrides,
  };
}

function buildUsageHistoryTrends(overrides?: Record<string, unknown>) {
  return {
    window: "month",
    granularity: "daily",
    available: true,
    unavailable_reason: null,
    points: [
      {
        period_start: "2026-06-08",
        used_bytes: 4096,
        used_objects: 8,
        bucket_count: 2,
        max_usage_ratio_pct: 42,
        subjects_count: 1,
        samples_count: 2,
        collected_at: "2026-06-08T12:00:00Z",
      },
    ],
    summary: {
      total_records: 2,
      points_count: 1,
      subjects_count: 1,
      latest_used_bytes: 4096,
      latest_used_objects: 8,
      latest_bucket_count: 2,
      latest_collected_at: "2026-06-08T12:00:00Z",
      max_usage_ratio_pct: 42,
    },
    ...overrides,
  };
}

function buildUsageStatsAggregate(overrides?: Record<string, unknown>) {
  return {
    scope_kind: "manager",
    scope_id: "conn-1",
    scope_name: "Ceph connection",
    bucket_count: 2,
    buckets_with_snapshot: 1,
    missing_bucket_count: 1,
    partial_scan_count: 0,
    object_version_count: 3,
    current_version_count: 2,
    noncurrent_version_count: 1,
    delete_marker_count: 1,
    total_bytes: 2048,
    current_bytes: 1536,
    noncurrent_bytes: 512,
    oldest_snapshot_at: "2026-06-10T12:00:00Z",
    newest_snapshot_at: "2026-06-10T12:30:00Z",
    warnings: ["1 / 2 buckets covered."],
    data_type_distribution: [
      { key: "documents", label: "Documents", count: 2, bytes: 1536, ratio_count: 2 / 3, ratio_bytes: 0.75 },
      { key: "images", label: "Images", count: 1, bytes: 512, ratio_count: 1 / 3, ratio_bytes: 0.25 },
    ],
    storage_class_distribution: [
      { key: "STANDARD", label: "STANDARD", count: 3, bytes: 2048, ratio_count: 1, ratio_bytes: 1 },
    ],
    size_distribution: [],
    age_distribution: [],
    current_vs_noncurrent: [
      { key: "current", label: "Current versions", count: 2, bytes: 1536, ratio_count: 2 / 3, ratio_bytes: 0.75 },
      { key: "noncurrent", label: "Non-current versions", count: 1, bytes: 512, ratio_count: 1 / 3, ratio_bytes: 0.25 },
    ],
    ...overrides,
  };
}

function setManagerUser() {
  setSessionUserCache({
    role: "ui_user",
    capabilities: {
      can_manage_iam: true,
      can_manage_buckets: true,
      can_view_traffic: true,
      access_browser: true,
    },
    effective_access: buildEffectiveUserAccess({
      manager_tool_access: {
        bucket_compare: false,
        bucket_integrity_check: false,
        bucket_migration: false,
        bucket_purge: false,
        feature_rules: false,
      },
    }),
  });
}

describe("ManagerMetricsPage", () => {
  beforeEach(() => {
    setSessionUserCache(null);
    useManagerStatsMock.mockReset();
    useExecutionContextMock.mockReset();
    fetchManagerUsageHistoryTrendsMock.mockReset();
    getManagerUsageStatsAggregateMock.mockReset();
    streamManagerUsageStatsAggregateMock.mockReset();
    getManagerCostMeMock.mockReset();
    fetchManagerUsageHistoryTrendsMock.mockResolvedValue(buildUsageHistoryTrends());
    getManagerUsageStatsAggregateMock.mockResolvedValue({ aggregate: buildUsageStatsAggregate() });
    streamManagerUsageStatsAggregateMock.mockResolvedValue({ status: "completed" });
    usageHistoryEnabled = false;
    bucketUsageStatsEnabled = false;
    costEnabled = false;
    costEstimationEnabled = false;
    getManagerCostMeMock.mockResolvedValue({
      month: "2026-06",
      subject_type: "account",
      subject_id: 1,
      name: "Research",
      daily: [],
      usage: { bytes_in: 1024, bytes_out: 2048, ops_total: 30 },
      storage: { avg_bytes: 4096, total_objects: 8 },
      coverage: { days_collected: 2, days_in_month: 30, coverage_ratio: 2 / 30 },
      cost: { total_cost: 1.25, currency: "EUR", pricing_source: "global" },
    });
    localStorage.clear();
  });

  it("renders usage and traffic widgets for eligible connection context", () => {
    useExecutionContextMock.mockReturnValue(buildContext());
    useManagerStatsMock.mockReturnValue(buildStatsResult());

    render(
      <MemoryRouter>
        <ManagerMetricsPage />
      </MemoryRouter>
    );

    expect(screen.getByText("Bucket breakdown (storage)")).toBeInTheDocument();
    expect(screen.getByText("Bucket breakdown (objects)")).toBeInTheDocument();
    expect(screen.queryByTestId("traffic-analytics")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Traffic" }));
    expect(screen.getByTestId("traffic-analytics")).toBeInTheDocument();
    expect(
      screen.queryByText("Connection context: platform metrics are disabled. Use a platform account with supervision enabled to access usage and traffic analytics.")
    ).not.toBeInTheDocument();
  });

  it("keeps usage composition as the last metrics tab", async () => {
    usageHistoryEnabled = true;
    bucketUsageStatsEnabled = true;
    costEnabled = true;
    costEstimationEnabled = true;
    setManagerUser();
    useExecutionContextMock.mockReturnValue(buildContext());
    useManagerStatsMock.mockReturnValue(buildStatsResult());

    render(
      <MemoryRouter>
        <ManagerMetricsPage />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(fetchManagerUsageHistoryTrendsMock).toHaveBeenCalled();
      expect(getManagerUsageStatsAggregateMock).toHaveBeenCalled();
      expect(getManagerCostMeMock).toHaveBeenCalled();
    });
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
      "Storage",
      "Usage history",
      "Traffic",
      "Costs",
      "Usage composition",
    ]);
  });

  it("opens usage composition from the tab query parameter", async () => {
    bucketUsageStatsEnabled = true;
    setManagerUser();
    useExecutionContextMock.mockReturnValue(buildContext());
    useManagerStatsMock.mockReturnValue(buildStatsResult());

    render(
      <MemoryRouter initialEntries={["/manager/metrics?tab=usage-composition"]}>
        <ManagerMetricsPage />
      </MemoryRouter>
    );

    await waitFor(() => expect(getManagerUsageStatsAggregateMock).toHaveBeenCalled());
    expect(screen.getByRole("tab", { name: "Usage composition" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("Latest calculated bucket snapshots for the active execution context.")).toBeInTheDocument();
  });

  it("shows backend reason when metrics are unavailable for selected context", () => {
    useExecutionContextMock.mockReturnValue(
      buildContext({
        managerStatsEnabled: false,
        managerStatsMessage: "Metrics are unavailable: unable to resolve RGW identity for this connection.",
      })
    );
    useManagerStatsMock.mockReturnValue(buildStatsResult({ stats: null }));

    render(
      <MemoryRouter>
        <ManagerMetricsPage />
      </MemoryRouter>
    );

    expect(
      screen.getByText("Metrics are unavailable: unable to resolve RGW identity for this connection.")
    ).toBeInTheDocument();
    expect(screen.getByText("Metrics are unavailable for this context")).toBeInTheDocument();
    expect(screen.queryByText("Bucket breakdown (storage)")).not.toBeInTheDocument();
    expect(screen.queryByTestId("traffic-analytics")).not.toBeInTheDocument();
  });

  it("does not render the legacy metrics eyebrow for unavailable tab content", async () => {
    costEnabled = true;
    costEstimationEnabled = true;
    useExecutionContextMock.mockReturnValue(
      buildContext({
        managerStatsEnabled: false,
        managerStatsMessage: "Metrics are unavailable: unable to resolve RGW identity for this connection.",
      })
    );
    useManagerStatsMock.mockReturnValue(buildStatsResult({ stats: null }));

    render(
      <MemoryRouter>
        <ManagerMetricsPage />
      </MemoryRouter>
    );

    await waitFor(() => expect(getManagerCostMeMock).toHaveBeenCalled());
    expect(screen.getByText("Storage analytics")).toBeInTheDocument();
    expect(screen.queryByText("Metrics", { exact: true })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Traffic" }));

    expect(screen.getByRole("heading", { name: "Traffic" })).toBeInTheDocument();
    expect(screen.queryByText("Metrics", { exact: true })).not.toBeInTheDocument();
  });

  it("keeps disabled storage analytics inside a storage card", () => {
    useExecutionContextMock.mockReturnValue(buildContext({ capabilities: { metrics: false, usage: true } }));
    useManagerStatsMock.mockReturnValue(buildStatsResult({ stats: null }));

    render(
      <MemoryRouter>
        <ManagerMetricsPage />
      </MemoryRouter>
    );

    const message = screen.getByText("Storage analytics are disabled for this endpoint.");
    const storageCard = message.closest("section");

    expect(storageCard).not.toBeNull();
    expect(within(storageCard as HTMLElement).getByText("Storage analytics")).toBeInTheDocument();
    expect(within(storageCard as HTMLElement).queryByText("Bucket breakdown")).not.toBeInTheDocument();
    expect(screen.queryByText("Bucket breakdown (storage)")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Traffic" }));
    expect(screen.getByTestId("traffic-analytics")).toBeInTheDocument();
  });

  it("keeps disabled traffic analytics inside a traffic card", () => {
    useExecutionContextMock.mockReturnValue(buildContext({ capabilities: { metrics: true, usage: false } }));
    useManagerStatsMock.mockReturnValue(buildStatsResult());

    render(
      <MemoryRouter>
        <ManagerMetricsPage />
      </MemoryRouter>
    );

    expect(screen.getByText("Bucket breakdown (storage)")).toBeInTheDocument();
    expect(screen.queryByText("Traffic analytics are disabled for this endpoint.")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Traffic" }));

    const message = screen.getByText("Traffic analytics are disabled for this endpoint.");
    const trafficCard = message.closest("section");

    expect(trafficCard).not.toBeNull();
    expect(within(trafficCard as HTMLElement).getByText("Traffic")).toBeInTheDocument();
    expect(within(trafficCard as HTMLElement).queryByText("Traffic visualization")).not.toBeInTheDocument();
    expect(screen.queryByTestId("traffic-analytics")).not.toBeInTheDocument();
  });

  it("keeps the full-page empty state when all metrics are disabled", () => {
    useExecutionContextMock.mockReturnValue(buildContext({ capabilities: { metrics: false, usage: false } }));
    useManagerStatsMock.mockReturnValue(buildStatsResult({ stats: null }));

    render(
      <MemoryRouter>
        <ManagerMetricsPage />
      </MemoryRouter>
    );

    expect(screen.getByText("Metrics are disabled for this endpoint")).toBeInTheDocument();
    expect(screen.queryByText("Storage analytics are disabled for this endpoint.")).not.toBeInTheDocument();
    expect(screen.queryByText("Traffic analytics are disabled for this endpoint.")).not.toBeInTheDocument();
  });

  it("keeps manager stats errors inside the storage card", () => {
    useExecutionContextMock.mockReturnValue(buildContext());
    useManagerStatsMock.mockReturnValue(
      buildStatsResult({
        stats: null,
        error: "Storage metrics are not available for this credential.",
      })
    );

    render(
      <MemoryRouter>
        <ManagerMetricsPage />
      </MemoryRouter>
    );

    const message = screen.getByText("Storage metrics are not available for this credential.");
    const storageCard = message.closest("section");

    expect(storageCard).not.toBeNull();
    expect(within(storageCard as HTMLElement).getByText("Storage analytics")).toBeInTheDocument();
    expect(screen.queryByText("Bucket breakdown (storage)")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Traffic" }));
    expect(screen.getByTestId("traffic-analytics")).toBeInTheDocument();
  });

  it("renders usage history trends for eligible account contexts", async () => {
    usageHistoryEnabled = true;
    useExecutionContextMock.mockReturnValue(buildContext({ contextId: "1", accessMode: "account" }));
    useManagerStatsMock.mockReturnValue(buildStatsResult());

    render(
      <MemoryRouter>
        <ManagerMetricsPage />
      </MemoryRouter>
    );

    fireEvent.click(screen.getByRole("tab", { name: "Usage history" }));
    expect(await screen.findByText("Latest storage")).toBeInTheDocument();
    expect(screen.getByText("1 subject")).toBeInTheDocument();
    expect(screen.getByText("2 buckets")).toBeInTheDocument();
    expect(screen.getByText("1 period")).toBeInTheDocument();
    expect(screen.queryByText("Usage history trends")).not.toBeInTheDocument();
    expect(screen.getByText("Storage evolution").parentElement).not.toHaveClass("ui-surface-muted");
    expect(screen.getByText("Objects & buckets").parentElement).not.toHaveClass("ui-surface-muted");
    expect(screen.getByText("4.0 KB")).toBeInTheDocument();
    expect(screen.getByTestId("usage-area-chart")).toHaveAttribute("data-timestamps", JSON.stringify([Date.parse("2026-06-08")]));
    await waitFor(() => expect(fetchManagerUsageHistoryTrendsMock).toHaveBeenCalledWith("1", "month"));
  });

  it("plots hourly usage timestamps in UTC and omits invalid periods", async () => {
    usageHistoryEnabled = true;
    useExecutionContextMock.mockReturnValue(buildContext({ contextId: "1", accessMode: "account" }));
    useManagerStatsMock.mockReturnValue(buildStatsResult());
    const dailyTrends = buildUsageHistoryTrends();
    const point = dailyTrends.points[0];
    const hourlyTrends = buildUsageHistoryTrends({
      window: "day",
      granularity: "hourly",
      points: [
        { ...point, period_start: "2026-06-08T12:00:00" },
        { ...point, period_start: "invalid" },
        { ...point, period_start: "2026-06-08T11:00:00Z" },
      ],
    });
    fetchManagerUsageHistoryTrendsMock.mockImplementation((_context, window) => Promise.resolve(window === "day" ? hourlyTrends : dailyTrends));

    render(<MemoryRouter><ManagerMetricsPage /></MemoryRouter>);
    fireEvent.click(screen.getByRole("tab", { name: "Usage history" }));
    await screen.findByText("Latest storage");
    fireEvent.click(screen.getByRole("button", { name: "24h" }));

    await waitFor(() => expect(screen.getByTestId("usage-area-chart")).toHaveAttribute("data-timestamps", JSON.stringify([
      Date.parse("2026-06-08T11:00:00Z"),
      Date.parse("2026-06-08T12:00:00Z"),
    ])));
  });

  it("shows usage history unavailable copy for private connection contexts", async () => {
    usageHistoryEnabled = true;
    fetchManagerUsageHistoryTrendsMock.mockResolvedValueOnce(
      buildUsageHistoryTrends({
        available: false,
        unavailable_reason:
          "Usage history trends are unavailable for private connection contexts because snapshots are stored for RGW accounts and S3 users.",
        points: [],
      })
    );
    useExecutionContextMock.mockReturnValue(buildContext());
    useManagerStatsMock.mockReturnValue(buildStatsResult());

    render(
      <MemoryRouter>
        <ManagerMetricsPage />
      </MemoryRouter>
    );

    fireEvent.click(screen.getByRole("tab", { name: "Usage history" }));
    expect(await screen.findByText(/private connection contexts/)).toBeInTheDocument();
    expect(fetchManagerUsageHistoryTrendsMock).toHaveBeenCalledWith("conn-1", "month");
  });

  it("hides usage history trends when the feature is disabled", () => {
    usageHistoryEnabled = false;
    useExecutionContextMock.mockReturnValue(buildContext({ contextId: "1", accessMode: "account" }));
    useManagerStatsMock.mockReturnValue(buildStatsResult());

    render(
      <MemoryRouter>
        <ManagerMetricsPage />
      </MemoryRouter>
    );

    expect(screen.queryByText("Usage history")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Usage history" })).not.toBeInTheDocument();
    expect(fetchManagerUsageHistoryTrendsMock).not.toHaveBeenCalled();
  });

  it("shows Cost for an opted-in account context", async () => {
    costEnabled = true;
    costEstimationEnabled = true;
    useExecutionContextMock.mockReturnValue(buildContext({ contextId: "1", accessMode: "account" }));
    useManagerStatsMock.mockReturnValue(buildStatsResult());

    render(
      <MemoryRouter>
        <ManagerMetricsPage />
      </MemoryRouter>
    );

    fireEvent.click(screen.getByRole("tab", { name: "Costs" }));

    expect(await screen.findByText("Monthly cost")).toBeInTheDocument();
    expect(await screen.findByText("€1.25")).toBeInTheDocument();
    expect(getManagerCostMeMock).toHaveBeenCalledWith(expect.stringMatching(/^\d{4}-\d{2}$/), "1");
  });

  it("hides Cost until the selected Manager context opts in", () => {
    costEnabled = true;
    costEstimationEnabled = false;
    useExecutionContextMock.mockReturnValue(buildContext({ contextId: "1", accessMode: "account" }));
    useManagerStatsMock.mockReturnValue(buildStatsResult());

    render(
      <MemoryRouter>
        <ManagerMetricsPage />
      </MemoryRouter>
    );

    expect(screen.queryByRole("tab", { name: "Costs" })).not.toBeInTheDocument();
    expect(getManagerCostMeMock).not.toHaveBeenCalled();
  });

  it("renders context usage composition and recalculates all context buckets when usage stats are enabled", async () => {
    bucketUsageStatsEnabled = true;
    setManagerUser();
    useExecutionContextMock.mockReturnValue(buildContext());
    useManagerStatsMock.mockReturnValue(buildStatsResult());

    render(
      <MemoryRouter>
        <ManagerMetricsPage />
      </MemoryRouter>
    );

    expect(screen.getByText("Bucket breakdown (storage)")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Usage composition" }));
    await screen.findByRole("heading", { name: "Usage composition" });
    expect(screen.queryByText("Bucket breakdown (storage)")).not.toBeInTheDocument();
    expect(screen.getByText("1 / 2 buckets covered")).toBeInTheDocument();
    expect(screen.getByText("2.0 KB")).toBeInTheDocument();
    expect(getManagerUsageStatsAggregateMock).toHaveBeenCalledWith("conn-1");

    const recalculateButton = screen.getByRole("button", { name: "Recalculate usage composition" });
    expect(recalculateButton).toHaveClass("h-7");
    fireEvent.click(recalculateButton);

    await waitFor(() =>
      expect(streamManagerUsageStatsAggregateMock).toHaveBeenCalledWith(
        "conn-1",
        { parallelism: 8 },
        expect.objectContaining({ signal: expect.any(AbortSignal) }),
      )
    );
    await waitFor(() => expect(getManagerUsageStatsAggregateMock).toHaveBeenCalledTimes(2));
  });

  it("cancels a context usage stats recalculation without reporting an error", async () => {
    bucketUsageStatsEnabled = true;
    setManagerUser();
    useExecutionContextMock.mockReturnValue(buildContext());
    useManagerStatsMock.mockReturnValue(buildStatsResult());
    streamManagerUsageStatsAggregateMock.mockImplementationOnce(
      (_contextId: string, _payload: unknown, options: { signal: AbortSignal }) =>
        new Promise((_resolve, reject) => {
          options.signal.addEventListener(
            "abort",
            () => reject(new DOMException("Aborted", "AbortError")),
            { once: true },
          );
        }),
    );

    render(
      <MemoryRouter>
        <ManagerMetricsPage />
      </MemoryRouter>
    );

    fireEvent.click(screen.getByRole("tab", { name: "Usage composition" }));
    await screen.findByRole("heading", { name: "Usage composition" });
    fireEvent.click(screen.getByRole("button", { name: "Recalculate usage composition" }));

    const cancelButton = await screen.findByRole("button", { name: "Cancel calculation" });
    expect(cancelButton).toHaveClass("h-7");
    const options = streamManagerUsageStatsAggregateMock.mock.calls[0][2] as { signal: AbortSignal };
    expect(options.signal.aborted).toBe(false);

    fireEvent.click(cancelButton);

    await waitFor(() => expect(options.signal.aborted).toBe(true));
    await waitFor(() => expect(screen.getByRole("button", { name: "Recalculate usage composition" })).toBeInTheDocument());
    expect(screen.queryByText("Unable to recalculate usage composition.")).not.toBeInTheDocument();
    expect(getManagerUsageStatsAggregateMock).toHaveBeenCalledTimes(1);
  });
});

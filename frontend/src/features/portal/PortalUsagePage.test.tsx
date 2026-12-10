import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { LanguageProvider } from "../../components/language";
import {
  buildPortalAccount,
  buildPortalState,
  buildPortalStorageSpaceSummary,
  buildPortalTrafficStats,
  buildPortalWorkspaceSpace,
} from "../../test/portal";
import { setSessionUserCache } from "../../utils/workspaces";
import PortalUsagePage from "./PortalUsagePage";
import type { usePortalWorkspaceData } from "./usePortalWorkspaceData";

type PortalUsageWorkspaceData = Pick<
  ReturnType<typeof usePortalWorkspaceData>,
  | "workspace"
  | "state"
  | "storageSpaces"
  | "usage"
  | "usageLoading"
  | "usageError"
  | "traffic"
  | "trafficLoading"
  | "trafficError"
  | "health"
  | "healthLoading"
  | "loading"
  | "error"
  | "accountError"
  | "accountLoading"
  | "hasAccountContext"
  | "accountIdForApi"
  | "selectedAccount"
>;

const mocks = vi.hoisted(() => {
  let hookResult: PortalUsageWorkspaceData;
  return {
    costMock: vi.fn(),
    usageHistoryMock: vi.fn(),
    usageStatsMock: vi.fn(),
    generalSettings: {
      cost_enabled: true,
      usage_history_enabled: true,
    },
    hookArgs: [] as unknown[],
    get hookResult() {
      return hookResult;
    },
    set hookResult(value: PortalUsageWorkspaceData) {
      hookResult = value;
    },
  };
});

function buildWorkspaceData(): PortalUsageWorkspaceData {
  const internalName = "portal-7be826c3-9f1e-4d4d-a385-7495dd17ee91";
  return {
    workspace: {
      accountName: "Research Project",
      userEmail: "manager@example.com",
      spaces: [
        buildPortalWorkspaceSpace("research-data", {
          internalName,
          usedBytes: 512,
          objectCount: 12,
          quotaBytes: 1024,
        }),
      ],
      activity: [],
      alerts: [],
      usageTrend: [],
      requestCount: null,
      dataInBytes: null,
      dataOutBytes: null,
      usedBytes: 512,
      usedObjects: 12,
      quotaBytes: 1024,
    },
    storageSpaces: [
      buildPortalStorageSpaceSummary("research-data", {
        internal_bucket_name: internalName,
        used_bytes: 512,
        object_count: 12,
        quota_max_size_bytes: 1024,
      }),
    ],
    usage: {
      used_bytes: 512,
      used_objects: 12,
      quota_max_size_bytes: 1024,
      quota_max_objects: null,
      max_buckets: null,
      storage_spaces: [{ id: "research-data", name: "Research Data", used_bytes: 512, object_count: 12, quota_max_size_bytes: null, quota_max_objects: null }],
      other_storage_space: null,
    },
    usageLoading: false,
    usageError: null,
    state: buildPortalState({
      portal_role: "portal_user",
      bucket_usage_stats_enabled: true,
      cost_estimation_enabled: true,
    }),
    traffic: buildPortalTrafficStats({
      window: "week",
      start: "2026-05-20T00:00:00Z",
      end: "2026-05-21T00:00:00Z",
      resolution: "day",
      data_points: 2,
      series: [
        { timestamp: "2026-05-20T00:00:00Z", bytes_in: 100, bytes_out: 50, ops: 10, success_ops: 10 },
        { timestamp: "2026-05-21T00:00:00Z", bytes_in: 200, bytes_out: 75, ops: 20, success_ops: 20 },
      ],
      totals: { bytes_in: 300, bytes_out: 125, ops: 30, success_ops: 30, success_rate: 1 },
      bucket_rankings: [{ bucket: internalName, bytes_total: 425, bytes_in: 300, bytes_out: 125, ops: 30, success_ops: 30, success_ratio: 1 }],
      user_rankings: [{ user: "RGW40703637082424546", bytes_total: 425, bytes_in: 300, bytes_out: 125, ops: 30, success_ops: 30, success_ratio: 1 }],
      request_breakdown: [{ group: "GET", bytes_in: 0, bytes_out: 125, ops: 10 }],
    }),
    trafficLoading: false,
    trafficError: null,
    health: {
      generated_at: "2026-05-21T12:00:00Z",
      stale_after_seconds: 300,
      incident_highlight_minutes: 720,
      endpoint_count: 1,
      up_count: 1,
      degraded_count: 0,
      down_count: 0,
      unknown_count: 0,
      endpoints: [
        {
          endpoint_id: 101,
          name: "Primary storage",
          endpoint_url: "https://s3.example.test",
          status: "up",
          checked_at: "2026-05-21T11:59:00Z",
          latency_ms: 32,
          check_mode: "s3",
          check_target_url: null,
          is_stale: false,
        },
      ],
      incidents: [],
    },
    healthLoading: false,
    loading: false,
    accountLoading: false,
    error: null,
    accountError: null,
    hasAccountContext: true,
    accountIdForApi: 101,
    selectedAccount: buildPortalAccount(101, {
      name: "Research Project",
      rgw_account_id: "RGW40703637082424546",
    }),
  };
}

vi.mock("../../api/cost", () => ({
  getPortalCostMe: (...args: unknown[]) => mocks.costMock(...args),
}));

vi.mock("../../api/portalUsage", () => ({
  fetchPortalUsageHistoryTrends: (...args: unknown[]) => mocks.usageHistoryMock(...args),
  getPortalUsageStatsAggregate: (...args: unknown[]) => mocks.usageStatsMock(...args),
}));

vi.mock("../../components/GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({ generalSettings: mocks.generalSettings }),
}));

vi.mock("./usePortalWorkspaceData", () => ({
  usePortalWorkspaceData: (options: unknown) => {
    mocks.hookArgs.push(options);
    return mocks.hookResult;
  },
}));

vi.mock("recharts", () => {
  const Passthrough = ({ children }: { children?: ReactNode }) => <div>{children}</div>;
  return {
    Area: Passthrough,
    AreaChart: Passthrough,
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

function renderPage() {
  return render(
    <MemoryRouter>
      <PortalUsagePage />
    </MemoryRouter>
  );
}

function mockCost() {
  mocks.costMock.mockResolvedValue({
    month: "2026-05",
    subject_type: "account",
    subject_id: 101,
    name: "Research",
    daily: [
      { day: "2026-05-20", storage_bytes: 400, bytes_in: 100, bytes_out: 50, ops_total: 10 },
      { day: "2026-05-21", storage_bytes: 512, bytes_in: 200, bytes_out: 75, ops_total: 20 },
    ],
    usage: { bytes_in: 300, bytes_out: 125, ops_total: 30 },
    storage: { avg_bytes: 456, total_objects: 12 },
    coverage: { days_collected: 2, days_in_month: 31, coverage_ratio: 0.06 },
    cost: { total_cost: 1.25, currency: "EUR", pricing_source: "global" },
  });
}

function mockUsageComposition() {
  mocks.usageStatsMock.mockResolvedValue({
    aggregate: {
      scope_kind: "portal",
      scope_id: "101",
      scope_name: "Research",
      bucket_count: 1,
      buckets_with_snapshot: 1,
      missing_bucket_count: 0,
      partial_scan_count: 0,
      object_version_count: 12,
      current_version_count: 12,
      noncurrent_version_count: 0,
      delete_marker_count: 0,
      total_bytes: 512,
      current_bytes: 512,
      noncurrent_bytes: 0,
      data_type_distribution: [{ key: "documents", label: "Documents", count: 12, bytes: 512, ratio_count: 1, ratio_bytes: 1 }],
      storage_class_distribution: [{ key: "STANDARD", label: "STANDARD", count: 12, bytes: 512, ratio_count: 1, ratio_bytes: 1 }],
      size_distribution: [],
      age_distribution: [],
      current_vs_noncurrent: [
        { key: "current", label: "Current versions", count: 12, bytes: 512, ratio_count: 1, ratio_bytes: 1 },
        { key: "noncurrent", label: "Non-current versions", count: 0, bytes: 0, ratio_count: 0, ratio_bytes: 0 },
      ],
      warnings: [],
      oldest_snapshot_at: "2026-05-20T00:00:00Z",
      newest_snapshot_at: "2026-05-21T00:00:00Z",
    },
  });
}

function mockUsageHistory() {
  mocks.usageHistoryMock.mockResolvedValue({
    window: "month",
    granularity: "daily",
    available: true,
    points: [
      {
        period_start: "2026-05-20",
        used_bytes: 400,
        used_objects: 10,
        bucket_count: 1,
        max_usage_ratio_pct: 40,
        subjects_count: 1,
        samples_count: 1,
        collected_at: "2026-05-20T12:00:00Z",
      },
      {
        period_start: "2026-05-21",
        used_bytes: 512,
        used_objects: 12,
        bucket_count: 1,
        max_usage_ratio_pct: 50,
        subjects_count: 1,
        samples_count: 1,
        collected_at: "2026-05-21T12:00:00Z",
      },
    ],
    summary: {
      total_records: 2,
      points_count: 2,
      subjects_count: 1,
      latest_used_bytes: 512,
      latest_used_objects: 12,
      latest_bucket_count: 1,
      latest_collected_at: "2026-05-21T12:00:00Z",
      max_usage_ratio_pct: 50,
    },
  });
}

describe("PortalUsagePage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setSessionUserCache({ ui_language: "en" });
    mocks.hookArgs.length = 0;
    mocks.generalSettings.cost_enabled = true;
    mocks.generalSettings.usage_history_enabled = true;
    mocks.hookResult = buildWorkspaceData();
    mockCost();
    mockUsageComposition();
    mockUsageHistory();
  });

  it.each([
    {
      language: "fr" as const,
      pageDescription: "Voyez l'espace restant, les espaces qui grandissent et la façon dont les fichiers circulent dans cet espace de travail.",
      roomDescription: "Stockage actuel, nombre de fichiers et espace restant pour cet espace de travail.",
      backendDescription: "Disponibilité actuelle du service de stockage utilisé par cet espace de travail.",
      trafficTab: "Envois et téléchargements",
      trafficDescription: "Comment les fichiers sont entrés et sortis de cet espace de travail.",
    },
    {
      language: "de" as const,
      pageDescription: "Sehen Sie, wie viel Platz bleibt, welche Bereiche wachsen und wie Dateien in diesem Arbeitsbereich bewegt werden.",
      roomDescription: "Aktueller Speicher, Dateianzahl und verbleibender Platz für diesen Arbeitsbereich.",
      backendDescription: "Aktuelle Verfügbarkeit des Speicherdienstes für diesen Arbeitsbereich.",
      trafficTab: "Uploads & Downloads",
      trafficDescription: "Wie Dateien in diesen Arbeitsbereich hinein- und hinausbewegt wurden.",
    },
  ])("localizes workspace descriptions in $language", async ({
    language,
    pageDescription,
    roomDescription,
    backendDescription,
    trafficTab,
    trafficDescription,
  }) => {
    setSessionUserCache({ ui_language: language });
    render(
      <LanguageProvider>
        <MemoryRouter>
          <PortalUsagePage />
        </MemoryRouter>
      </LanguageProvider>,
    );

    expect(screen.getByText(pageDescription)).toBeInTheDocument();
    expect(screen.getByText(roomDescription)).toBeInTheDocument();
    expect(screen.getByText(backendDescription)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: trafficTab }));
    expect(screen.getByText(trafficDescription)).toBeInTheDocument();
  });

  it("renders storage health, space breakdown, file types, trends, activity and visible costs", async () => {
    renderPage();

    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
      "Overview",
      "By space",
      "Trends",
      "Uploads & downloads",
      "Costs",
      "File types",
    ]);
    expect(screen.getByRole("heading", { name: "Storage health" })).toBeInTheDocument();
    const openSpaces = screen.getByRole("link", { name: "Open spaces" });
    expect(openSpaces).toHaveAttribute("href", "/portal/storage-spaces");
    expect(openSpaces.closest("header")).toHaveClass("ui-page-header-adaptive");
    expect(screen.getByText("Room and files")).toBeInTheDocument();
    expect(screen.getByText("Storage used")).toBeInTheDocument();
    expect(screen.getByText("Room left")).toBeInTheDocument();
    expect(screen.getByText("50% of quota")).toBeInTheDocument();
    expect(screen.getAllByText("Backend status").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Operational")).toHaveLength(1);
    expect(screen.queryByText("Monitored services")).not.toBeInTheDocument();
    expect(screen.getByText("Current issues")).toBeInTheDocument();
    expect(mocks.hookArgs[0]).toMatchObject({ includeTraffic: true, includeHealth: true, trafficWindow: "week" });

    fireEvent.click(screen.getByRole("tab", { name: "By space" }));

    expect(screen.getByText("Space breakdown")).toBeInTheDocument();
    expect(screen.getByText("Spaces by stored data")).toBeInTheDocument();
    expect(screen.getByText("Spaces by files")).toBeInTheDocument();
    expect(screen.getAllByText("Research Data").length).toBeGreaterThan(0);
    expect(screen.getAllByText("12 files").length).toBeGreaterThan(0);
    expect(screen.queryByText(/objects/i)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "File types" }));

    expect(await screen.findByText("Stored data")).toBeInTheDocument();
    expect(screen.getByText("1 / 1 spaces covered")).toBeInTheDocument();
    expect(mocks.usageStatsMock).toHaveBeenCalledWith(101);

    fireEvent.click(screen.getByRole("tab", { name: "Trends" }));

    expect(await screen.findByText("Storage growth")).toBeInTheDocument();
    expect(screen.getByText("Latest storage")).toBeInTheDocument();
    expect(screen.getByText("Latest files")).toBeInTheDocument();
    expect(screen.getByText("Files & spaces")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "7d" }));
    await waitFor(() => {
      expect(mocks.usageHistoryMock).toHaveBeenLastCalledWith(101, "week");
    });

    fireEvent.click(screen.getByRole("tab", { name: "Uploads & downloads" }));

    expect(screen.getByRole("heading", { name: "Transfer activity" })).toBeInTheDocument();
    expect(screen.getByText("Downloaded")).toBeInTheDocument();
    expect(screen.getByText("Uploaded")).toBeInTheDocument();
    expect(screen.getByText("Action types")).toBeInTheDocument();
    const spaceRanking = screen.getByText("Most active Storage Spaces").parentElement!;
    expect(within(spaceRanking).getByText("Research Data")).toHaveAttribute(
      "title",
      "portal-7be826c3-9f1e-4d4d-a385-7495dd17ee91",
    );
    const userRanking = screen.getByText("Activity source").parentElement!;
    expect(within(userRanking).getByText("Research Project")).toHaveAttribute(
      "title",
      "RGW40703637082424546",
    );
    fireEvent.click(screen.getByRole("button", { name: "30d" }));
    await waitFor(() => {
      const lastHookArgs = mocks.hookArgs[mocks.hookArgs.length - 1] as { trafficWindow?: string };
      expect(lastHookArgs.trafficWindow).toBe("month");
    });

    fireEvent.click(screen.getByRole("tab", { name: "Costs" }));

    expect(screen.getByText("Monthly cost")).toBeInTheDocument();
    expect(await screen.findByText("€1.25")).toBeInTheDocument();
    expect(screen.getByText("File actions")).toBeInTheDocument();
    expect(screen.getByText("Global model")).toBeInTheDocument();
    expect(screen.getByText("2/31 days")).toBeInTheDocument();
    expect(mocks.costMock).toHaveBeenCalledWith(expect.stringMatching(/^\d{4}-\d{2}$/), 101);

    const monthInput = screen.getByLabelText("Month");
    expect(monthInput).toHaveClass("ui-control", "ui-control-compact");
    fireEvent.change(monthInput, { target: { value: "2026-04" } });
    await waitFor(() => {
      expect(mocks.costMock).toHaveBeenCalledWith("2026-04", 101);
    });
  });

  it("keeps unavailable usage, traffic and cost states inside their tabs", async () => {
    mocks.hookResult.workspace = {
      ...mocks.hookResult.workspace,
      spaces: [buildPortalWorkspaceSpace("empty-space", {
        name: "Empty Space",
        usedBytes: null,
        objectCount: null,
        quotaBytes: null,
      })],
      usedBytes: null,
      usedObjects: null,
      quotaBytes: null,
    };
    mocks.hookResult.storageSpaces = [
      buildPortalStorageSpaceSummary("empty-space", {
        name: "Empty Space",
        role: "Viewer",
      }),
    ];
    mocks.hookResult.usage = {
      used_bytes: null,
      used_objects: null,
      quota_max_size_bytes: null,
      quota_max_objects: null,
      max_buckets: null,
      storage_spaces: [],
      other_storage_space: null,
    };
    mocks.hookResult.traffic = null;
    mocks.hookResult.trafficError = "Traffic data is unavailable.";
    mocks.hookResult.state = buildPortalState({
      portal_role: "portal_user",
      bucket_usage_stats_enabled: true,
      cost_estimation_enabled: true,
    });
    mocks.costMock.mockRejectedValue(new Error("cost disabled"));
    mocks.usageStatsMock.mockRejectedValue(new Error("usage stats disabled"));
    mocks.usageHistoryMock.mockResolvedValue({
      window: "month",
      granularity: "daily",
      available: false,
      unavailable_reason: "Usage history is disabled.",
      points: [],
      summary: {
        total_records: 0,
        points_count: 0,
        subjects_count: 0,
        latest_used_bytes: 0,
        latest_used_objects: 0,
        latest_bucket_count: 0,
        latest_collected_at: null,
        max_usage_ratio_pct: null,
      },
    });

    renderPage();

    expect(screen.getAllByText("Quota unavailable").length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole("tab", { name: "By space" }));
    expect(screen.getByText("No per-space storage data yet.")).toBeInTheDocument();
    expect(screen.getByText("No per-space file counts yet.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "File types" }));
    expect(await screen.findByText("usage stats disabled")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Trends" }));
    expect(await screen.findByText("Usage history is disabled.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Uploads & downloads" }));
    expect(screen.getByText("Traffic data is unavailable.")).toBeInTheDocument();
    expect(screen.queryByText("Egress")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Costs" }));
    await waitFor(() => {
      expect(screen.getByText("cost disabled")).toBeInTheDocument();
    });
  });

  it("hides cost analytics when the cost feature is disabled", async () => {
    mocks.generalSettings.cost_enabled = false;

    renderPage();

    expect(screen.queryByRole("button", { name: "Costs" })).not.toBeInTheDocument();
    await waitFor(() => {
      expect(mocks.usageStatsMock).toHaveBeenCalled();
      expect(mocks.usageHistoryMock).toHaveBeenCalled();
    });
    expect(mocks.costMock).not.toHaveBeenCalled();
  });

  it("hides cost analytics when the Portal project has not opted in", async () => {
    mocks.hookResult.state = buildPortalState({
      portal_role: "portal_user",
      bucket_usage_stats_enabled: true,
      cost_estimation_enabled: false,
    });

    renderPage();

    expect(screen.queryByRole("tab", { name: "Costs" })).not.toBeInTheDocument();
    await waitFor(() => {
      expect(mocks.usageStatsMock).toHaveBeenCalled();
      expect(mocks.usageHistoryMock).toHaveBeenCalled();
    });
    expect(mocks.costMock).not.toHaveBeenCalled();
  });

  it("keeps Other usage out of Storage Space drill-downs", async () => {
    mocks.hookResult.workspace = {
      ...mocks.hookResult.workspace,
      usedBytes: 1024,
      usedObjects: 22,
    };
    mocks.hookResult.usage = {
      used_bytes: 1024,
      used_objects: 22,
      quota_max_size_bytes: 2048,
      quota_max_objects: null,
      max_buckets: null,
      storage_spaces: [{ id: "research-data", name: "Research Data", used_bytes: 512, object_count: 12, quota_max_size_bytes: null, quota_max_objects: null }],
      other_storage_space: { id: "__other__", name: "Other", used_bytes: 512, object_count: 10, quota_max_size_bytes: null, quota_max_objects: null },
    };

    renderPage();

    await waitFor(() => {
      expect(mocks.costMock).toHaveBeenCalled();
      expect(mocks.usageStatsMock).toHaveBeenCalled();
      expect(mocks.usageHistoryMock).toHaveBeenCalled();
    });
    expect(screen.getByText("50% of quota")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "By space" }));

    expect(screen.getAllByText("Research Data").length).toBeGreaterThan(0);
    expect(screen.queryByText("Other")).not.toBeInTheDocument();
  });
});

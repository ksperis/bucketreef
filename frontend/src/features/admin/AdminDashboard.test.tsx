import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { axe } from "jest-axe";
import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { GeneralSettings } from "../../api/appSettings";
import { DEFAULT_MANAGER_FEATURE_POLICIES, DEFAULT_PROJECT_COLLECTION_POLICIES, DEFAULT_PROJECT_FEATURE_POLICIES } from "../../api/featurePolicies";
import AdminDashboard from "./AdminDashboard";
import { setSessionUserCache, type SessionUser } from "../../utils/workspaces";

const mocks = vi.hoisted(() => ({
  dismissOnboarding: vi.fn(),
  fetchAdminSummary: vi.fn(),
  fetchAdminDashboardScope: vi.fn(),
  fetchAdminDashboardStorage: vi.fn(),
  fetchAdminDashboardTraffic: vi.fn(),
  fetchHealthOverview: vi.fn(),
  fetchHealthWorkspaceOverview: vi.fn(),
  fetchOnboardingStatus: vi.fn(),
  generalSettings: {} as GeneralSettings,
  listAuditLogs: vi.fn(),
  listStorageEndpoints: vi.fn(),
}));

vi.mock("../../api/audit", () => ({
  listAuditLogs: mocks.listAuditLogs,
}));

vi.mock("../../api/healthchecks", () => ({
  fetchHealthOverview: mocks.fetchHealthOverview,
  fetchHealthWorkspaceOverview: mocks.fetchHealthWorkspaceOverview,
}));

vi.mock("../../api/onboarding", () => ({
  ONBOARDING_STATUS_EVENT: "bucketreef:onboarding-status",
  dismissOnboarding: mocks.dismissOnboarding,
  fetchOnboardingStatus: mocks.fetchOnboardingStatus,
}));

vi.mock("../../api/storageEndpoints", () => ({
  listStorageEndpoints: mocks.listStorageEndpoints,
}));

vi.mock("../../api/stats", () => ({
  fetchAdminSummary: mocks.fetchAdminSummary,
  fetchAdminDashboardScope: mocks.fetchAdminDashboardScope,
  fetchAdminDashboardStorage: mocks.fetchAdminDashboardStorage,
  fetchAdminDashboardTraffic: mocks.fetchAdminDashboardTraffic,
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
    browser_portal_enabled: true,
    browser_ceph_admin_enabled: true,
    portal_enabled: false,
    organizations_enabled: false,
    cost_enabled: false,
    endpoint_status_enabled: false,
    quota_alerts_enabled: false,
    usage_history_enabled: false,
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

function CurrentLocation() {
  return <output data-testid="current-location">{useLocation().pathname}</output>;
}

async function renderDashboard(role: SessionUser["role"] = "ui_superadmin") {
  setSessionUserCache({ role });

  render(
    <MemoryRouter>
      <AdminDashboard />
      <CurrentLocation />
    </MemoryRouter>
  );

  await screen.findByRole("heading", { name: "Admin overview" });
}

describe("AdminDashboard feature summary", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setSessionUserCache(null);
    window.localStorage.clear();
    mocks.generalSettings = buildGeneralSettings();
    mocks.fetchAdminSummary.mockResolvedValue({
      assigned_accounts: 0,
      assigned_s3_users: 0,
      total_accounts: 0,
      total_admins: 0,
      total_active_sessions: 0,
      active_sessions_by_type: { ui: 0, s3: 0 },
      total_ceph_endpoints: 0,
      total_connections: 0,
      total_endpoints: 0,
      total_none_users: 0,
      total_other_endpoints: 0,
      total_private_connections: 0,
      total_s3_users: 0,
      total_shared_connections: 0,
      total_users: 0,
    });
    mocks.fetchAdminDashboardScope.mockResolvedValue({ endpoints: [
      { endpoint_id: 1, name: "S3-DEMO-PRIMARY" },
      { endpoint_id: 2, name: "S3-DEMO-SECONDARY" },
    ] });
    mocks.fetchAdminDashboardStorage.mockResolvedValue({
      cache: { hit: true, expires_at: "2026-06-05T11:46:46Z" },
      coverage: { eligible_count: 2, contributing_count: 2, complete_count: 2, issues: [] },
      measurements: Object.fromEntries(["bucket_count", "object_count", "used_bytes"].map((key) => [key, { contributing_count: 2, complete_count: 2 }])) ,
      total_accounts: 12,
      total_users: 0,
      total_admins: 1,
      total_s3_users: 12,
      total_buckets: 200,
      generated_at: "2026-06-05T11:16:46Z",
      storage_totals: {
        used_bytes: 1_000_000_000_000,
        object_count: 10_000_000,
        bucket_count: 200,
      },
      account_usage: [],
      s3_user_usage: [],
    });
    mocks.fetchAdminDashboardTraffic.mockResolvedValue({
      cache: { hit: true, expires_at: "2026-06-05T11:46:46Z" },
      coverage: { eligible_count: 2, contributing_count: 2, complete_count: 2, issues: [] },
      window: "day",
      start: "2026-06-04T11:16:46Z",
      end: "2026-06-05T11:16:46Z",
      resolution: "hour",
      data_points: 3,
      series: [
        { timestamp: "2026-06-05T09:00:00Z", bytes_in: 1, bytes_out: 2, ops: 100, success_ops: 98 },
        { timestamp: "2026-06-05T10:00:00Z", bytes_in: 1, bytes_out: 2, ops: 160, success_ops: 158 },
        { timestamp: "2026-06-05T11:00:00Z", bytes_in: 1, bytes_out: 2, ops: 120, success_ops: 119 },
      ],
      totals: {
        bytes_in: 3,
        bytes_out: 6,
        ops: 2_000_000,
        success_ops: 1_980_000,
        success_rate: 0.99,
      },
      bucket_rankings: [],
      user_rankings: [],
      request_breakdown: [],
      category_breakdown: [],
    });
    mocks.fetchOnboardingStatus.mockResolvedValue({
      dismissed: true,
      complete: true,
    });
    mocks.fetchHealthOverview.mockResolvedValue({
      generated_at: "2026-06-05T11:16:46Z",
      window: "week",
      start: "2026-05-29T11:16:46Z",
      end: "2026-06-05T11:16:46Z",
      endpoints: [
        {
          endpoint_id: 1,
          name: "S3-DEMO-PRIMARY",
          endpoint_url: "https://s3.example.test",
          status: "up",
          checked_at: "2026-06-05T11:15:00Z",
          latency_ms: 76,
          check_mode: "http",
          availability_pct: 100,
          timeline: [],
        },
        {
          endpoint_id: 2,
          name: "S3-DEMO-SECONDARY",
          endpoint_url: "https://s3-idf.example.test",
          status: "down",
          checked_at: "2026-06-05T11:15:00Z",
          latency_ms: null,
          check_mode: "http",
          availability_pct: 96,
          timeline: [],
        },
      ],
    });
    mocks.fetchHealthWorkspaceOverview.mockResolvedValue({
      generated_at: "2026-05-25T00:00:00Z",
      incident_highlight_minutes: 10080,
      endpoint_count: 9,
      up_count: 8,
      degraded_count: 0,
      down_count: 1,
      unknown_count: 0,
      endpoints: [
        {
          endpoint_id: 1,
          name: "S3-DEMO-PRIMARY",
          endpoint_url: "https://s3.example.test",
          status: "up",
          checked_at: "2026-06-05T11:15:00Z",
          latency_ms: 76,
          check_mode: "http",
        },
        {
          endpoint_id: 2,
          name: "S3-DEMO-SECONDARY",
          endpoint_url: "https://s3-idf.example.test",
          status: "down",
          checked_at: "2026-06-05T11:15:00Z",
          latency_ms: null,
          check_mode: "http",
        },
      ],
      incidents: [
        {
          endpoint_id: 2,
          endpoint_name: "S3-DEMO-SECONDARY",
          status: "down",
          start: "2026-06-05T07:55:00Z",
          end: null,
          duration_minutes: null,
          check_mode: "http",
          ongoing: true,
          recent: true,
        },
      ],
    });
    mocks.listStorageEndpoints.mockResolvedValue([
      {
        id: 1,
        name: "S3-DEMO-PRIMARY",
        endpoint_url: "https://s3.example.test",
        provider: "ceph",
        force_path_style: false,
        verify_tls: true,
        latitude: 48.8566,
        longitude: 2.3522,
        is_default: true,
        is_editable: true,
        tags: [],
        has_admin_secret: false,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
      {
        id: 2,
        name: "S3-DEMO-SECONDARY",
        endpoint_url: "https://s3-idf.example.test",
        provider: "ceph",
        force_path_style: false,
        verify_tls: true,
        latitude: 48.0707,
        longitude: -0.7702,
        is_default: false,
        is_editable: true,
        tags: [],
        has_admin_secret: false,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
    ]);
    mocks.listAuditLogs.mockResolvedValue({
      logs: [
        {
          id: 1,
          created_at: "2026-06-05T11:14:00Z",
          user_email: "admin@example.com",
          user_role: "ui_superadmin",
          scope: "admin",
          action: "auth.login",
          entity_type: "user",
          entity_id: "admin@example.com",
          status: "success",
        },
      ],
      next_cursor: null,
    });
  });

  it("keeps setup compact and links to the optional guide even when storage exists", async () => {
    mocks.fetchOnboardingStatus.mockResolvedValue({
      dismissed: false,
      complete: false,
      journeys: [],
      can_configure: true,
      source: "standard",
    });

    await renderDashboard();

    expect(screen.getByRole("heading", { name: "Getting started" })).toBeInTheDocument();
    expect(screen.queryByText("Configure an S3 account")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Start setup" })).toHaveAttribute("href", "/admin/onboarding");
    expect(screen.queryByText("Storage setup complete")).not.toBeInTheDocument();
  });

  it("renders two grouped feature summaries with enabled features only", async () => {
    mocks.generalSettings = buildGeneralSettings({
      portal_enabled: true,
      ceph_admin_enabled: true,
      cost_enabled: true,
      usage_history_enabled: true,
    });

    await renderDashboard();

    expect(screen.getAllByRole("region", { name: /features summary/i })).toHaveLength(2);
    expect(screen.queryByText("Configure features")).not.toBeInTheDocument();

    const coreSummary = screen.getByRole("region", { name: "Core features summary" });
    const extraSummary = screen.getByRole("region", { name: "Extra features summary" });

    expect(within(coreSummary).getByRole("heading", { name: "Core features" })).toBeInTheDocument();
    expect(within(coreSummary).getByText("4 enabled")).toBeInTheDocument();
    expect(within(coreSummary).getByText("Manager")).toBeInTheDocument();
    expect(within(coreSummary).getByText("Browser")).toBeInTheDocument();
    expect(within(coreSummary).getByText("Portal")).toBeInTheDocument();
    expect(within(coreSummary).getByText("Ceph Admin")).toBeInTheDocument();
    expect(within(coreSummary).queryByText("Storage Ops")).not.toBeInTheDocument();

    expect(within(extraSummary).getByRole("heading", { name: "Extra features" })).toBeInTheDocument();
    expect(within(extraSummary).getByText("2 enabled")).toBeInTheDocument();
    expect(within(extraSummary).getByText("Cost")).toBeInTheDocument();
    expect(within(extraSummary).getByText("Usage history")).toBeInTheDocument();
    expect(within(extraSummary).queryByText("Endpoint Status")).not.toBeInTheDocument();
    expect(within(extraSummary).queryByText("Quota alerts")).not.toBeInTheDocument();
  });

  it("shows enabled Ceph Admin and Storage Ops features without extra markers", async () => {
    mocks.generalSettings = buildGeneralSettings({
      manager_enabled: false,
      browser_enabled: false,
      ceph_admin_enabled: true,
      storage_ops_enabled: true,
    });

    await renderDashboard();

    const coreSummary = screen.getByRole("region", { name: "Core features summary" });

    expect(within(coreSummary).getByText("Ceph Admin")).toBeInTheDocument();
    expect(within(coreSummary).getByText("Storage Ops")).toBeInTheDocument();
    expect(within(coreSummary).queryByText("MM")).not.toBeInTheDocument();
  });

  it("shows a muted empty state when a feature group has no enabled features", async () => {
    mocks.generalSettings = buildGeneralSettings({
      manager_enabled: false,
      browser_enabled: false,
    });

    await renderDashboard();

    const coreSummary = screen.getByRole("region", { name: "Core features summary" });
    const extraSummary = screen.getByRole("region", { name: "Extra features summary" });

    expect(within(coreSummary).getByText("0 enabled")).toBeInTheDocument();
    expect(within(coreSummary).getByText("None enabled")).toBeInTheDocument();
    expect(within(extraSummary).getByText("0 enabled")).toBeInTheDocument();
    expect(within(extraSummary).getByText("None enabled")).toBeInTheDocument();
  });

  it("renders feature summaries without feature configuration links or disabled badges", async () => {
    await renderDashboard("ui_superadmin");

    const coreSummary = screen.getByRole("region", { name: "Core features summary" });

    expect(screen.queryByText("Configure features")).not.toBeInTheDocument();
    expect(screen.queryByText("Superadmin required")).not.toBeInTheDocument();
    expect(screen.queryByText("OFF")).not.toBeInTheDocument();
    expect(screen.queryByText("ON")).not.toBeInTheDocument();
    ["Manager", "Browser"].forEach((label) => {
      expect(within(coreSummary).getByText(label).closest("a")).toBeNull();
    });
  });

  it("loads aggregate metrics independently of summary endpoint counters", async () => {
    await renderDashboard();

    await waitFor(() => expect(mocks.fetchAdminSummary).toHaveBeenCalledTimes(1));
    expect(mocks.fetchAdminDashboardStorage).toHaveBeenCalledTimes(1);
    expect(mocks.fetchAdminDashboardTraffic).toHaveBeenCalledTimes(1);
  });

  it("hides managed resource cards when their global features are disabled", async () => {
    mocks.generalSettings = buildGeneralSettings({
      managed_rgw_accounts_enabled: false,
      managed_rgw_users_enabled: false,
      shared_s3_connections_enabled: false,
    });

    await renderDashboard();

    const administration = screen.getByRole("heading", { name: "Administration" }).closest("section");
    expect(administration).not.toBeNull();
    expect(within(administration!).queryByText("Accounts")).not.toBeInTheDocument();
    expect(within(administration!).queryByText("S3 Users")).not.toBeInTheDocument();
    expect(within(administration!).queryByText("S3 Connections")).not.toBeInTheDocument();
  });

  it("renders the redesigned dashboard sections with real health, metrics, and activity data", async () => {
    mocks.generalSettings = buildGeneralSettings({
      endpoint_status_enabled: true,
      portal_enabled: true,
      ceph_admin_enabled: true,
      storage_ops_enabled: true,
    });
    mocks.fetchAdminSummary.mockResolvedValue({
      assigned_accounts: 124,
      assigned_s3_users: 12,
      total_accounts: 124,
      total_admins: 1,
      total_active_sessions: 7,
      active_sessions_by_type: { ui: 4, s3: 3 },
      total_ceph_endpoints: 8,
      total_connections: 3,
      total_endpoints: 9,
      total_none_users: 0,
      total_other_endpoints: 1,
      total_private_connections: 0,
      total_s3_users: 12,
      total_shared_connections: 3,
      total_users: 0,
    });

    await renderDashboard();

    expect(screen.getByRole("heading", { name: "Admin overview" })).toBeInTheDocument();
    const activeSessionsCard = screen.getByRole("link", { name: /Active Sessions.*7.*UI: 4 · S3: 3/i });
    expect(activeSessionsCard).toHaveAttribute(
      "href",
      "/admin/identity-security",
    );
    fireEvent.click(activeSessionsCard);
    expect(screen.getByTestId("current-location")).toHaveTextContent("/admin/identity-security");
    expect(screen.getByRole("heading", { name: "Endpoint Health" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Ongoing / Recent Incidents" })).toBeInTheDocument();
    expect(await screen.findByText("Ongoing incidents and incidents ended in the last 7 days.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View all incidents" })).toHaveAttribute("href", "/admin/endpoint-status");
    const platformSummary = screen.getByRole("heading", { name: "Storage & traffic" }).closest("section");
    expect(platformSummary).not.toBeNull();
    const recentActivityHeading = screen.getByRole("heading", { name: "Recent activity" });
    expect(recentActivityHeading).toBeInTheDocument();
    expect(within(recentActivityHeading.parentElement!).getByRole("link", { name: "View audit logs" })).toHaveAttribute("href", "/admin/audit");
    expect(screen.getByText("S3-DEMO-PRIMARY")).toBeInTheDocument();
    expect(screen.getAllByText("S3-DEMO-SECONDARY").length).toBeGreaterThan(0);
    const infrastructureMap = await screen.findByRole("img", { name: "Infrastructure endpoint map" });
    expect(infrastructureMap).toBeInTheDocument();
    expect(infrastructureMap).toHaveAttribute("preserveAspectRatio", "xMidYMid meet");
    expect(infrastructureMap.closest("div")).toHaveClass("ui-dashboard-map");
    const geography = screen.getByTestId("admin-dashboard-map-geography");
    expect(geography).toHaveAttribute("data-basemap", "france");
    expect(geography).toHaveAttribute("data-x-scale", "0.69");
    const mapMarkers = screen.getAllByTestId("admin-dashboard-map-marker");
    expect(mapMarkers).toHaveLength(2);
    expect(screen.queryByRole("tooltip", { name: "Endpoint: S3-DEMO-PRIMARY" })).not.toBeInTheDocument();
    fireEvent.mouseEnter(mapMarkers[0]);
    const endpointTooltip = within(screen.getByRole("tooltip", { name: "Endpoint: S3-DEMO-PRIMARY" }));
    expect(endpointTooltip.getByText("S3-DEMO-PRIMARY")).toBeInTheDocument();
    expect(endpointTooltip.getByText("https://s3.example.test")).toBeInTheDocument();
    expect(endpointTooltip.getByText("Ceph")).toBeInTheDocument();
    expect(endpointTooltip.getByText("Up")).toBeInTheDocument();
    expect(endpointTooltip.getByText("76 ms")).toBeInTheDocument();
    expect(endpointTooltip.getByText("Default")).toBeInTheDocument();
    fireEvent.mouseLeave(mapMarkers[0]);
    expect(screen.queryByRole("tooltip", { name: "Endpoint: S3-DEMO-PRIMARY" })).not.toBeInTheDocument();
    expect(infrastructureMap.querySelector("polyline")).toBeNull();
    expect(screen.getByText("Infrastructure map")).toBeInTheDocument();
    expect(screen.getByText("2M")).toBeInTheDocument();
    expect(within(platformSummary!).getByText("98%")).toBeInTheDocument();
    expect(screen.getByText("User admin@example.com logged in")).toBeInTheDocument();
    expect(mocks.listAuditLogs).toHaveBeenCalledWith({ limit: 6 });
    expect(mocks.fetchAdminDashboardTraffic).toHaveBeenCalledWith();
    expect(mocks.fetchHealthOverview).toHaveBeenCalledWith("week");
    expect(mocks.fetchHealthWorkspaceOverview).toHaveBeenCalledWith(undefined, 10080);
    expect(mocks.listStorageEndpoints).toHaveBeenCalled();
  });

  it("shows the first eight endpoint names with hover titles", async () => {
    mocks.generalSettings = buildGeneralSettings({
      endpoint_status_enabled: true,
    });
    mocks.fetchHealthWorkspaceOverview.mockResolvedValue({
      generated_at: "2026-05-25T00:00:00Z",
      incident_highlight_minutes: 10080,
      endpoint_count: 9,
      up_count: 9,
      degraded_count: 0,
      down_count: 0,
      unknown_count: 0,
      endpoints: Array.from({ length: 9 }, (_, index) => ({
        endpoint_id: index + 1,
        name: `Endpoint ${index + 1}`,
        endpoint_url: `https://s3-${index + 1}.example.test`,
        status: "up" as const,
        checked_at: "2026-06-05T11:15:00Z",
        latency_ms: 76,
        check_mode: "http",
      })),
      incidents: [],
    });

    await renderDashboard();

    const firstEndpoint = await screen.findByText("Endpoint 1");
    expect(firstEndpoint).toHaveAttribute("title", "Endpoint 1");
    for (let index = 2; index <= 8; index += 1) {
      expect(screen.getByText(`Endpoint ${index}`)).toHaveAttribute("title", `Endpoint ${index}`);
    }
    expect(screen.queryByText("Endpoint 9")).not.toBeInTheDocument();
    expect(screen.getByText("+ 1 more endpoint(s)")).toBeInTheDocument();
  });

  it("keeps the admin incident card visible when no incidents are returned", async () => {
    mocks.generalSettings = buildGeneralSettings({
      endpoint_status_enabled: true,
    });
    mocks.fetchHealthWorkspaceOverview.mockResolvedValue({
      generated_at: "2026-05-25T00:00:00Z",
      incident_highlight_minutes: 10080,
      endpoint_count: 1,
      up_count: 1,
      degraded_count: 0,
      down_count: 0,
      unknown_count: 0,
      endpoints: [
        {
          endpoint_id: 1,
          name: "S3-DEMO-PRIMARY",
          endpoint_url: "https://s3.example.test",
          status: "up",
          checked_at: "2026-06-05T11:15:00Z",
          latency_ms: 76,
          check_mode: "http",
        },
      ],
      incidents: [],
    });

    await renderDashboard();

    expect(screen.getByRole("heading", { name: "Ongoing / Recent Incidents" })).toBeInTheDocument();
    expect(await screen.findByText("Ongoing incidents and incidents ended in the last 7 days.")).toBeInTheDocument();
    expect(await screen.findByText("No ongoing or recent incidents.")).toBeInTheDocument();
  });

  it("keeps endpoint status visible without fallback values when the feature is disabled", async () => {
    mocks.generalSettings = buildGeneralSettings({
      endpoint_status_enabled: false,
    });

    await renderDashboard();

    expect(screen.getByText("Endpoint Health")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Ongoing / Recent Incidents" })).toBeInTheDocument();
    expect(screen.getAllByText("Endpoint Status feature is disabled.")).toHaveLength(2);
    expect(screen.getByText("Availability unavailable")).toBeInTheDocument();
    expect(screen.queryByText("S3-DEMO-GEO")).not.toBeInTheDocument();
    expect(screen.queryByText("LAB 81")).not.toBeInTheDocument();
    expect(screen.queryByText("98%")).not.toBeInTheDocument();
    expect(mocks.fetchHealthOverview).not.toHaveBeenCalled();
    expect(mocks.fetchHealthWorkspaceOverview).not.toHaveBeenCalled();
    expect(mocks.listStorageEndpoints).not.toHaveBeenCalled();
    expect(screen.queryByRole("img", { name: "Infrastructure endpoint map" })).not.toBeInTheDocument();
  });

  it("shows an empty map state when endpoints have no GPS coordinates", async () => {
    mocks.generalSettings = buildGeneralSettings({
      endpoint_status_enabled: true,
    });
    mocks.listStorageEndpoints.mockResolvedValue([
      {
        id: 1,
        name: "S3-DEMO-PRIMARY",
        endpoint_url: "https://s3.example.test",
        provider: "ceph",
        force_path_style: false,
        verify_tls: true,
        latitude: null,
        longitude: null,
        is_default: true,
        is_editable: true,
        tags: [],
        has_admin_secret: false,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
    ]);

    await renderDashboard();

    expect(await screen.findByRole("img", { name: "Infrastructure endpoint map" })).toBeInTheDocument();
    expect(screen.getByTestId("admin-dashboard-map-geography")).toHaveAttribute("data-basemap", "world");
    expect(screen.getByText("No GPS coordinates available for endpoints.")).toBeInTheDocument();
    expect(screen.queryAllByTestId("admin-dashboard-map-marker")).toHaveLength(0);
    expect(mocks.fetchHealthWorkspaceOverview).toHaveBeenCalledTimes(1);
    expect(mocks.listStorageEndpoints).toHaveBeenCalledTimes(1);
  });

  it("explains partial metric failures locally without inventing values", async () => {
    const summary = await mocks.fetchAdminSummary();
    mocks.fetchAdminSummary.mockResolvedValue({ ...summary, total_endpoints: 1 });
    mocks.fetchAdminDashboardStorage.mockRejectedValue(new Error("metrics disabled"));
    mocks.fetchAdminDashboardTraffic.mockRejectedValue(new Error("usage disabled"));

    await renderDashboard();

    expect(screen.getByRole("heading", { name: "Storage & traffic" })).toBeInTheDocument();
    expect(await screen.findByText("Storage unavailable")).toBeInTheDocument();
    expect(await screen.findByText("Traffic unavailable")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "About storage and traffic metrics" }));
    expect(screen.getByText("Storage: metrics disabled")).toBeInTheDocument();
    expect(screen.getByText("Traffic: usage disabled")).toBeInTheDocument();
    expect(screen.queryByText("200")).not.toBeInTheDocument();
    expect(screen.queryByText("2M")).not.toBeInTheDocument();
  });

  it("keeps recent activity present without fallback logs when audit logs are unavailable", async () => {
    mocks.listAuditLogs.mockRejectedValue(new Error("audit unavailable"));

    await renderDashboard();

    await waitFor(
      () => {
        expect(screen.getByTestId("admin-dashboard")).toHaveTextContent("Recent activity");
      },
      { timeout: 5000 },
    );
    expect(await screen.findByText("audit unavailable")).toBeInTheDocument();
    expect(screen.queryByText("User admin@example.com logged in")).not.toBeInTheDocument();
    expect(screen.queryByText(/Endpoint S3-DEMO-SECONDARY/)).not.toBeInTheDocument();
  });

  it("keeps operational information ahead of administration and the visible map", async () => {
    const workspaceHealth = await mocks.fetchHealthWorkspaceOverview();
    mocks.fetchHealthWorkspaceOverview.mockResolvedValue({
      ...workspaceHealth,
      stale_after_seconds: 600,
      up_count: 7,
      unknown_count: 1,
      endpoints: workspaceHealth.endpoints.map((endpoint: { endpoint_id: number }) =>
        endpoint.endpoint_id === 1 ? { ...endpoint, is_stale: true } : endpoint,
      ),
    });
    mocks.generalSettings = buildGeneralSettings({ endpoint_status_enabled: true });
    await renderDashboard();
    const dashboard = screen.getByTestId("admin-dashboard");
    expect(within(dashboard).getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent)).toEqual([
      "Endpoint Health", "Ongoing / Recent Incidents", "Storage & traffic", "Administration", "Recent activity", "Infrastructure map", "Enabled features",
    ]);
    const endpointRegion = screen.getByRole("region", { name: "Endpoint Health" });
    expect(await within(endpointRegion).findByText(/1\/9 endpoint\(s\) have stale healthcheck data after 10m/)).toBeInTheDocument();
    const staleEndpointRow = within(endpointRegion).getByText("S3-DEMO-PRIMARY").closest("li");
    expect(staleEndpointRow).not.toBeNull();
    expect(staleEndpointRow).toHaveTextContent("Unknown");
    expect(staleEndpointRow).toHaveTextContent("Stale");
    expect(staleEndpointRow).not.toHaveTextContent(/\bUp\b/);
    const staleMapMarkers = await screen.findAllByTestId("admin-dashboard-map-marker");
    fireEvent.mouseEnter(staleMapMarkers[0]);
    expect(within(screen.getByRole("tooltip", { name: "Endpoint: S3-DEMO-PRIMARY" })).getByText("Unknown")).toBeInTheDocument();
    expect(within(endpointRegion).queryByRole("img", { name: "Infrastructure endpoint map" })).not.toBeInTheDocument();
  });

  it("keeps health and activity usable while storage is still loading", async () => {
    mocks.generalSettings = buildGeneralSettings({ endpoint_status_enabled: true });
    mocks.fetchAdminSummary.mockResolvedValue({ ...await mocks.fetchAdminSummary(), total_endpoints: 1 });
    let resolveStorage!: (value: unknown) => void;
    const result = await mocks.fetchAdminDashboardStorage();
    mocks.fetchAdminDashboardStorage.mockReturnValue(new Promise((resolve) => { resolveStorage = resolve; }));
    await renderDashboard();
    expect(await screen.findByText("S3-DEMO-PRIMARY")).toBeInTheDocument();
    expect(await screen.findByText("User admin@example.com logged in")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open Endpoint Status" })).toHaveAttribute("href", "/admin/endpoint-status");
    expect(screen.getByRole("button", { name: "Refresh admin dashboard" })).toBeDisabled();
    await act(async () => resolveStorage(result));
    await waitFor(() => expect(screen.getByRole("button", { name: "Refresh admin dashboard" })).toBeEnabled());
  });

  it("distinguishes failed counters from zero and retries through the manual refresh", async () => {
    const summary = await mocks.fetchAdminSummary();
    mocks.fetchAdminSummary.mockRejectedValueOnce(new Error("Counters could not be loaded"));
    await renderDashboard();
    const admin = screen.getByRole("region", { name: "Administration" });
    expect(await within(admin).findByText("Counters could not be loaded")).toBeInTheDocument();
    expect(within(admin).getAllByText("—")).toHaveLength(6);
    expect(within(admin).queryByText("UI: 0 · S3: 0")).not.toBeInTheDocument();
    const refresh = screen.getByRole("button", { name: "Refresh admin dashboard" });
    await waitFor(() => expect(refresh).toBeEnabled());
    mocks.fetchAdminSummary.mockResolvedValue(summary);
    fireEvent.click(refresh);
    expect(await within(admin).findByText("UI: 0 · S3: 0")).toBeInTheDocument();
    expect(within(admin).getAllByText("0")).toHaveLength(6);
  });

  it("keeps real zero storage measurements when traffic fails", async () => {
    mocks.fetchAdminSummary.mockResolvedValue({ ...await mocks.fetchAdminSummary(), total_endpoints: 1 });
    mocks.fetchAdminDashboardStorage.mockResolvedValue({ total_buckets: 0, storage_totals: { bucket_count: 0, object_count: 0, used_bytes: 0 } });
    mocks.fetchAdminDashboardTraffic.mockRejectedValue(new Error("Traffic unavailable"));
    await renderDashboard();
    const summary = screen.getByRole("region", { name: "Storage & traffic" });
    expect(await within(summary).findByText("Traffic unavailable")).toBeInTheDocument();
    expect(within(summary).getAllByText("0")).toHaveLength(2);
    expect(within(summary).getByText("0 B")).toBeInTheDocument();
    expect(within(summary).queryByRole("img", { name: "Trend line" })).not.toBeInTheDocument();
  });

  it("retains a failed onboarding dismissal and allows retry", async () => {
    mocks.fetchOnboardingStatus.mockResolvedValue({ dismissed: false, complete: false, journeys: [], can_configure: true, source: "standard" });
    mocks.dismissOnboarding.mockRejectedValueOnce(new Error("Unable to dismiss setup"));
    await renderDashboard();
    fireEvent.click(screen.getByRole("button", { name: "Hide setup" }));
    expect(await screen.findByText("Unable to dismiss setup")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Hide setup" })).toBeEnabled();
    expect(screen.getByRole("link", { name: "Start setup" })).toBeInTheDocument();
  });

  it("has accessible dashboard regions and links (a11y)", async () => {
    mocks.generalSettings = buildGeneralSettings({ endpoint_status_enabled: true });
    await renderDashboard();
    await waitFor(() => expect(screen.getByRole("button", { name: "Refresh admin dashboard" })).toBeEnabled());
    const results = await axe(screen.getByTestId("admin-dashboard"));
    expect(results.violations).toEqual([]);
  });


  it("retains historical availability when only the current endpoint overview fails", async () => {
    mocks.generalSettings = buildGeneralSettings({ endpoint_status_enabled: true });
    mocks.fetchHealthWorkspaceOverview.mockRejectedValue(new Error("Current samples unavailable"));
    await renderDashboard();
    const summary = screen.getByRole("region", { name: "Storage & traffic" });
    expect(await within(summary).findByText("98%")).toBeInTheDocument();
    expect(within(summary).queryByText("Current samples unavailable")).not.toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Endpoint Health" })).toHaveTextContent("Current samples unavailable");
  });


  it("does not turn absent request samples into a zero-valued trend", async () => {
    mocks.fetchAdminSummary.mockResolvedValue({ ...await mocks.fetchAdminSummary(), total_endpoints: 1 });
    mocks.fetchAdminDashboardTraffic.mockResolvedValue({ totals: { ops: null }, series: [{ ops: null }, {}] });
    await renderDashboard();
    await waitFor(() => expect(screen.getByRole("button", { name: "Refresh admin dashboard" })).toBeEnabled());
    const summary = screen.getByRole("region", { name: "Storage & traffic" });
    expect(within(summary).queryByRole("img", { name: "Trend line" })).not.toBeInTheDocument();
    expect(within(summary).getAllByText("—").length).toBeGreaterThan(0);
  });

  it("shows scope, partial totals and separate coverage while filtering availability", async () => {
    mocks.generalSettings = buildGeneralSettings({ endpoint_status_enabled: true });
    const storage = await mocks.fetchAdminDashboardStorage();
    mocks.fetchAdminDashboardStorage.mockResolvedValue({ ...storage, coverage: {
      eligible_count: 2, contributing_count: 1, complete_count: 1,
      issues: [{
        endpoint_id: 2,
        name: "Ceph Production",
        endpoint_url: "https://rgw-admin.production.test:7480",
        reason: "RGW admin request failed: <redacted-endpoint>: Read timed out. (read timeout=10.0)",
      }],
    }, measurements: Object.fromEntries(["bucket_count", "object_count", "used_bytes"].map((key) => [key, { contributing_count: 1, complete_count: 1 }])) });
    mocks.fetchAdminDashboardScope.mockResolvedValue({ endpoints: [
      { endpoint_id: 1, name: "Ceph Archive" },
      { endpoint_id: 3, name: "Ceph Production" },
    ] });
    await renderDashboard();
    const card = screen.getByRole("region", { name: "Storage & traffic" });
    expect(await within(card).findByText("Managed & supervised Ceph")).toBeInTheDocument();
    expect(await within(card).findByText("Storage partial")).toBeInTheDocument();
    expect(within(card).getByText("Availability partial")).toBeInTheDocument();
    expect(within(card).getByText("100%")).toBeInTheDocument();
    expect(within(card).getByText("200")).toBeInTheDocument();
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    expect(within(card).queryByText(/Partial data/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "About storage and traffic metrics" }));
    const details = within(screen.getByRole("tooltip"));
    expect(details.getByText(/Aggregated across managed and supervised Ceph endpoints/)).toBeInTheDocument();
    expect(details.getByRole("row", { name: /Storage 1\/2/ })).toBeInTheDocument();
    expect(details.getByRole("row", { name: /Traffic 2\/2/ })).toBeInTheDocument();
    expect(details.getByRole("row", { name: /Availability 1\/2/ })).toBeInTheDocument();
    expect(details.getByText(/Storage: Partial data.*Ceph Production — https:\/\/rgw-admin\.production\.test:7480: RGW admin request failed: Read timed out/)).toBeInTheDocument();
    expect(details.queryByText(/redacted-endpoint/)).not.toBeInTheDocument();
    expect(details.getByText(/Availability: 7-day measurements unavailable: Ceph Production/)).toBeInTheDocument();
  });

  it("explains an empty supervised scope and keeps absent measurements unavailable", async () => {
    mocks.generalSettings = buildGeneralSettings({ endpoint_status_enabled: true });
    mocks.fetchAdminDashboardScope.mockResolvedValue({ endpoints: [] });
    mocks.fetchAdminDashboardStorage.mockResolvedValue({ storage_totals: { bucket_count: null, object_count: null, used_bytes: null }, coverage: { eligible_count: 0, contributing_count: 0, complete_count: 0, issues: [] }, measurements: {} });
    mocks.fetchAdminDashboardTraffic.mockResolvedValue({ totals: { ops: null }, series: [], coverage: { eligible_count: 0, contributing_count: 0, complete_count: 0, issues: [] } });
    await renderDashboard();
    const card = screen.getByRole("region", { name: "Storage & traffic" });
    expect(await within(card).findByText("Storage unavailable")).toBeInTheDocument();
    expect(within(card).getByText("Traffic unavailable")).toBeInTheDocument();
    expect(within(card).getAllByText("—")).toHaveLength(5);
    fireEvent.click(screen.getByRole("button", { name: "About storage and traffic metrics" }));
    expect(screen.getByText(/Storage: No managed Ceph endpoint.*Metrics enabled/)).toBeInTheDocument();
    expect(screen.getByText(/Traffic: No managed Ceph endpoint.*Usage enabled/)).toBeInTheDocument();
  });

  it("shows measurement dates and keeps them on a cache-respecting refresh", async () => {
    await renderDashboard();
    const card = screen.getByRole("region", { name: "Storage & traffic" });
    expect(within(card).queryByText(/cached for up to/)).not.toBeInTheDocument();
    expect(within(card).queryByText(/Mean availability/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "About storage and traffic metrics" }));
    expect(screen.getByRole("tooltip")).toHaveTextContent("Storage and traffic are cached for up to 30 minutes. Refresh respects this expiry.");
    const measurementTimes = () => Array.from(screen.getByRole("tooltip").querySelectorAll("time")).map(time => time.dateTime);
    expect(measurementTimes()).toEqual(["2026-06-05T11:16:46Z", "2026-06-05T11:16:46Z"]);
    const refresh = screen.getByRole("button", { name: "Refresh admin dashboard" });
    expect(refresh).toHaveAttribute("title", "Refresh dashboard; storage and traffic respect the cache for up to 30 minutes.");
    await waitFor(() => expect(refresh).toBeEnabled());
    fireEvent.click(refresh);
    await waitFor(() => expect(mocks.fetchAdminDashboardStorage).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(refresh).toBeEnabled());
    expect(measurementTimes()).toEqual(["2026-06-05T11:16:46Z", "2026-06-05T11:16:46Z"]);
    expect(mocks.fetchAdminDashboardTraffic).toHaveBeenCalledTimes(2);
  });

  it("keeps availability and traffic usable when storage fails and reloads scope on refresh", async () => {
    mocks.generalSettings = buildGeneralSettings({ endpoint_status_enabled: true });
    mocks.fetchAdminDashboardStorage.mockRejectedValue(new Error("Storage unavailable"));
    await renderDashboard();
    const card = screen.getByRole("region", { name: "Storage & traffic" });
    expect(await within(card).findByText("98%")).toBeInTheDocument();
    expect(within(card).getByText("2M")).toBeInTheDocument();
    const refresh = screen.getByRole("button", { name: "Refresh admin dashboard" });
    await waitFor(() => expect(refresh).toBeEnabled());
    fireEvent.click(refresh);
    await waitFor(() => expect(mocks.fetchAdminDashboardScope).toHaveBeenCalledTimes(2));
    expect(mocks.fetchAdminDashboardTraffic).toHaveBeenCalledTimes(2);
  });

  it("does not fall back to global availability when supervised scope fails", async () => {
    mocks.generalSettings = buildGeneralSettings({ endpoint_status_enabled: true });
    mocks.fetchAdminDashboardScope.mockRejectedValue(new Error("Scope unavailable"));
    await renderDashboard();
    const card = screen.getByRole("region", { name: "Storage & traffic" });
    expect(await within(card).findByText("Availability unavailable")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "About storage and traffic metrics" }));
    expect(screen.getByRole("tooltip")).toHaveTextContent("Scope unavailable");
    expect(within(card).queryByText("98%")).not.toBeInTheDocument();
    expect(within(card).getByText("2M")).toBeInTheDocument();
  });

});

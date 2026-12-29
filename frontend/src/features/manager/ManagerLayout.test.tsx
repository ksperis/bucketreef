import { act, cleanup, render, screen } from "@testing-library/react";
import { useState, type ReactNode } from "react";
import { createMemoryRouter, MemoryRouter, Route, Routes, RouterProvider, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { SidebarSection } from "../../components/Sidebar";
import {
  TOPBAR_CONTEXT_SELECTOR_ICON_WIDTH_CLASS,
  TOPBAR_CONTEXT_SELECTOR_WIDTH_CLASS,
} from "../../components/topbarControlWidths";
import ManagerLayout from "./ManagerLayout";
import { transferableAbortController } from "node:util";
import userEvent from "@testing-library/user-event";
import SettingsWorkflowForm from "../../components/settings/SettingsWorkflowForm";
import UiInput from "../../components/ui/UiInput";
import { setSessionUserCache, type SessionUser } from "../../utils/workspaces";
import { DEFAULT_MANAGER_FEATURE_POLICIES } from "../../api/featurePolicies";
import type { ManagerToolAccess } from "../../api/users";
import { buildEffectiveUserAccess } from "../../test/effectiveAccess";
import { RequireManagerMigrationFeature } from "../../routerGuards";

const useExecutionContextMock = vi.fn();
const useGeneralSettingsMock = vi.fn();
const useOpenStackProjectSelectorMock = vi.fn();

let capturedNavSections: SidebarSection[] = [];
let capturedTopbarControlDescriptors: Array<{
  id: string;
  estimatedIconWidth?: number;
  renderControl: (mode: "icon" | "icon_label") => ReactNode;
}> = [];
let capturedAccountSelectorProps: {
  selectedContextId?: string | null;
  selectedLabel?: string;
  triggerMode?: string;
  widthClassName?: string;
  showTriggerTags?: boolean;
  additionalOptions?: Array<{ value: string; label: string }>;
} | null = null;

vi.mock("./ExecutionContextProvider", () => ({
  ExecutionContextProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
  useExecutionContext: () => useExecutionContextMock(),
}));

vi.mock("../../components/GeneralSettingsContext", () => ({
  useGeneralSettings: () => useGeneralSettingsMock(),
}));

vi.mock("../shared/useOpenStackProjectSelector", () => ({
  useOpenStackProjectSelector: (options: unknown) => useOpenStackProjectSelectorMock(options),
}));

vi.mock("../../components/Layout", () => ({
  default: ({
    navSections,
    topbarControlDescriptors,
    children,
  }: {
    navSections?: SidebarSection[];
    topbarControlDescriptors?: Array<{
      id: string;
      estimatedIconWidth?: number;
      renderControl: (mode: "icon" | "icon_label") => ReactNode;
    }>;
    children: ReactNode;
  }) => {
    capturedNavSections = navSections ?? [];
    capturedTopbarControlDescriptors = topbarControlDescriptors ?? [];
    return (
      <div>
        {capturedTopbarControlDescriptors.map((descriptor) => (
          <div key={descriptor.id}>{descriptor.renderControl("icon_label")}</div>
        ))}
        {children}
      </div>
    );
  },
}));

vi.mock("../../components/TopbarContextAccountSelector", () => ({
  __esModule: true,
  default: (props: {
    selectedContextId?: string | null;
    selectedLabel?: string;
    triggerMode?: string;
    widthClassName?: string;
    showTriggerTags?: boolean;
    additionalOptions?: Array<{ value: string; label: string }>;
    onContextChange: (id: string) => void;
  }) => {
    capturedAccountSelectorProps = props;
    return <button type="button" onClick={() => props.onContextChange("conn-2")}>Manager account selector</button>;
  },
  getContextAccessModeVisual: () => ({ shortLabel: "Admin", classes: "" }),
}));

vi.mock("../shared/storageEndpointLabel", () => ({
  formatAccountLabel: () => "Context",
}));

function buildContext(overrides?: Record<string, unknown>) {
  return {
    contexts: [
      {
        id: "s3u-1",
        display_name: "Managed S3 User",
        storage_endpoint_capabilities: { iam: false, usage: false, metrics: false, sns: false },
      },
    ],
    selectedContextId: "s3u-1",
    refreshContexts: vi.fn(async () => []),
    setSelectedS3AccountId: vi.fn(),
    requiresContextSelection: true,
    sessionAccountName: null,
    selectedContextKind: "s3_user",
    accessError: null,
    iamIdentity: "uid-1",
    accessMode: "s3_user",
    managerStatsEnabled: false,
    managerStatsMessage: null,
    managerBrowserEnabled: true,
    managerCephKeysEnabled: true,
    managerFeatureStates: {},
    ...overrides,
  };
}

function buildGeneralSettings(overrides?: Record<string, unknown>) {
  return {
    manager_feature_policies: {
      ...DEFAULT_MANAGER_FEATURE_POLICIES,
      bucket_integrity_check: "disabled",
    },
    manager_enabled: true,
    ceph_admin_enabled: false,
    storage_ops_enabled: false,
    browser_enabled: true,
    browser_root_enabled: true,
    browser_manager_enabled: true,
    browser_ceph_admin_enabled: true,
    cost_enabled: false,
    endpoint_status_enabled: false,
    quota_alerts_enabled: false,
    usage_history_enabled: false,
    allow_login_access_keys: false,
    allow_login_endpoint_list: false,
    allow_login_custom_endpoint: false,
    ...overrides,
  };
}

const DEFAULT_MANAGER_TOOL_ACCESS: ManagerToolAccess = {
  bucket_compare: true,
  bucket_integrity_check: false,
  bucket_migration: false,
  bucket_purge: false,
  feature_rules: true,
};

function managerEffectiveAccess(managerToolAccess: ManagerToolAccess) {
  return buildEffectiveUserAccess({ manager_tool_access: managerToolAccess });
}

function setStoredManagerUser({
  managerToolAccess = DEFAULT_MANAGER_TOOL_ACCESS,
  ...overrides
}: (Omit<SessionUser, "effective_access"> & { managerToolAccess?: ManagerToolAccess }) = {}) {
  setSessionUserCache({
    role: "ui_user",
    ...overrides,
    effective_access: managerEffectiveAccess(managerToolAccess),
  });
}

describe("ManagerLayout", () => {
  beforeEach(() => {
    setSessionUserCache(null);
    capturedNavSections = [];
    capturedTopbarControlDescriptors = [];
    capturedAccountSelectorProps = null;
    useExecutionContextMock.mockReset();
    useGeneralSettingsMock.mockReset();
    useOpenStackProjectSelectorMock.mockReset();
    useOpenStackProjectSelectorMock.mockImplementation(() => ({
      candidateCount: 0,
      candidatesLoaded: true,
      selectorOptions: [],
      handleContextChange: (value: string, fallback: (selected: string) => void) => fallback(value),
      dialog: null,
      reloadOptions: vi.fn(),
      region: {
        visible: false,
        currentRegion: null,
        currentTargetId: "",
        options: [],
        loading: false,
        onChange: vi.fn(),
      },
    }));
    localStorage.clear();
  });

  it("hides embedded Browser navigation unless the active context is explicitly enabled", () => {
    setStoredManagerUser();
    useExecutionContextMock.mockReturnValue(buildContext({ managerBrowserEnabled: false }));
    useGeneralSettingsMock.mockReturnValue({ generalSettings: buildGeneralSettings() });

    render(
      <MemoryRouter initialEntries={["/manager"]}>
        <ManagerLayout />
      </MemoryRouter>
    );

    expect(capturedNavSections.flatMap((section) => section.links).map((link) => link.label)).not.toContain("Browser");
  });

  it("hides embedded Browser navigation when the Manager Browser surface is disabled globally", () => {
    setStoredManagerUser();
    useExecutionContextMock.mockReturnValue(buildContext({ managerBrowserEnabled: true }));
    useGeneralSettingsMock.mockReturnValue({
      generalSettings: buildGeneralSettings({ browser_manager_enabled: false }),
    });

    render(
      <MemoryRouter initialEntries={["/manager"]}>
        <ManagerLayout />
      </MemoryRouter>
    );

    expect(capturedNavSections.flatMap((section) => section.links).map((link) => link.label)).not.toContain("Browser");
  });

  it("keeps Dashboard ungrouped and places Monitoring after operational sections", () => {
    setStoredManagerUser();
    useExecutionContextMock.mockReturnValue(buildContext({
      managerFeatureStates: { activity_history: { enabled: true, source: "platform" } },
    }));
    useGeneralSettingsMock.mockReturnValue({ generalSettings: buildGeneralSettings() });

    render(<MemoryRouter initialEntries={["/manager"]}><ManagerLayout /></MemoryRouter>);

    expect(capturedNavSections[0]?.label).toBeUndefined();
    expect(capturedNavSections[0]?.links.map((link) => link.label)).toEqual(["Dashboard"]);
    expect(capturedNavSections[0]?.links[0]?.iconName).toBe("home");
    expect(capturedNavSections.at(-1)?.label).toBe("Monitoring");
    expect(capturedNavSections.at(-1)?.links.map((link) => link.label)).toEqual(["Activity", "Usage & Metrics"]);
  });

  it("shows Activity when the selected execution context has effective activity history enabled", () => {
    useExecutionContextMock.mockReturnValue(buildContext({
      contexts: [{ id: "account-1", display_name: "Account", storage_endpoint_capabilities: {} }],
      selectedContextId: "account-1",
      selectedContextKind: "account",
      accessMode: "admin",
      managerFeatureStates: { activity_history: { enabled: true, source: "platform" } },
    }));
    useGeneralSettingsMock.mockReturnValue({ generalSettings: buildGeneralSettings() });

    render(<MemoryRouter initialEntries={["/manager"]}><ManagerLayout /></MemoryRouter>);

    expect(capturedNavSections.find((section) => section.label === "Monitoring")?.links.map((link) => link.label)).toContain("Activity");
  });

  it("shows Activity for RGW User contexts when effective activity history is enabled", () => {
    useExecutionContextMock.mockReturnValue(buildContext({
      managerFeatureStates: { activity_history: { enabled: true, source: "platform" } },
    }));
    useGeneralSettingsMock.mockReturnValue({ generalSettings: buildGeneralSettings() });

    render(<MemoryRouter initialEntries={["/manager"]}><ManagerLayout /></MemoryRouter>);

    expect(capturedNavSections.find((section) => section.label === "Monitoring")?.links.map((link) => link.label)).toContain("Activity");
  });

  it("shows Ceph section above Tools when manager_ceph_keys_enabled is true", () => {
    setStoredManagerUser();
    useExecutionContextMock.mockReturnValue(buildContext({ managerCephKeysEnabled: true }));
    useGeneralSettingsMock.mockReturnValue({ generalSettings: buildGeneralSettings() });

    render(
      <MemoryRouter initialEntries={["/manager"]}>
        <ManagerLayout />
      </MemoryRouter>
    );

    const labels = capturedNavSections.map((section) => section.label);
    expect(labels).toContain("Ceph");
    expect(labels).toContain("Tools");
    expect(labels.indexOf("Ceph")).toBeLessThan(labels.indexOf("Tools"));

    const cephSection = capturedNavSections.find((section) => section.label === "Ceph");
    expect(cephSection?.links.map((link) => link.label)).toEqual(["Access keys"]);
  });

  it("hides Ceph section when manager_ceph_keys_enabled is false", () => {
    setStoredManagerUser();
    useExecutionContextMock.mockReturnValue(buildContext({ managerCephKeysEnabled: false }));
    useGeneralSettingsMock.mockReturnValue({ generalSettings: buildGeneralSettings() });

    render(
      <MemoryRouter initialEntries={["/manager"]}>
        <ManagerLayout />
      </MemoryRouter>
    );

    const labels = capturedNavSections.map((section) => section.label);
    expect(labels).not.toContain("Ceph");
  });

  it("hides Ceph access-key navigation for RGW account contexts", () => {
    setStoredManagerUser();
    useExecutionContextMock.mockReturnValue(
      buildContext({
        selectedContextKind: "account",
        managerCephKeysEnabled: false,
      })
    );
    useGeneralSettingsMock.mockReturnValue({ generalSettings: buildGeneralSettings() });

    render(
      <MemoryRouter initialEntries={["/manager"]}>
        <ManagerLayout />
      </MemoryRouter>
    );

    expect(capturedNavSections.map((section) => section.label)).not.toContain("Ceph");
  });

  it("shows Feature rules and Integrity tools when bucket integrity flag is enabled", () => {
    setStoredManagerUser({
      managerToolAccess: {
        bucket_compare: false,
        bucket_integrity_check: true,
        bucket_migration: false,
        bucket_purge: false,
        feature_rules: true,
      },
    });
    useExecutionContextMock.mockReturnValue(buildContext());
    useGeneralSettingsMock.mockReturnValue({
      generalSettings: buildGeneralSettings({
        manager_feature_policies: {
          ...DEFAULT_MANAGER_FEATURE_POLICIES,
          bucket_compare: "disabled",
          bucket_integrity_check: "targeted",
        },
      }),
    });

    render(
      <MemoryRouter initialEntries={["/manager"]}>
        <ManagerLayout />
      </MemoryRouter>
    );

    const toolsSection = capturedNavSections.find((section) => section.label === "Tools");
    expect(toolsSection?.links.map((link) => link.label)).toEqual(["Feature rules", "Integrity"]);
    expect(toolsSection?.links.map((link) => link.to)).toEqual(["/manager/feature-rules", "/manager/bucket-integrity"]);
    expect(toolsSection?.links.map((link) => link.iconName)).toEqual(["rules", "integrity"]);
  });

  it("shows Bucket purge tool when the flag and manager tool access are enabled", () => {
    setStoredManagerUser({
      managerToolAccess: {
        bucket_compare: false,
        bucket_integrity_check: false,
        bucket_migration: false,
        bucket_purge: true,
        feature_rules: false,
      },
    });
    useExecutionContextMock.mockReturnValue(buildContext());
    useGeneralSettingsMock.mockReturnValue({
      generalSettings: buildGeneralSettings({
        manager_feature_policies: {
          ...DEFAULT_MANAGER_FEATURE_POLICIES,
          bucket_integrity_check: "disabled",
          bucket_purge: "targeted",
        },
      }),
    });

    render(
      <MemoryRouter initialEntries={["/manager"]}>
        <ManagerLayout />
      </MemoryRouter>
    );

    const toolsSection = capturedNavSections.find((section) => section.label === "Tools");
    expect(toolsSection?.links.map((link) => link.label)).toEqual(["Purge"]);
    expect(toolsSection?.links.map((link) => link.to)).toEqual(["/manager/bucket-purge"]);
    expect(toolsSection?.links.map((link) => link.iconName)).toEqual(["purge"]);
  });

  it("assigns distinct icons to every Manager tool link", () => {
    setStoredManagerUser({
      managerToolAccess: {
        bucket_compare: true,
        bucket_integrity_check: true,
        bucket_migration: true,
        bucket_purge: true,
        feature_rules: true,
      },
    });
    useExecutionContextMock.mockReturnValue(buildContext());
    useGeneralSettingsMock.mockReturnValue({
      generalSettings: buildGeneralSettings({
        manager_feature_policies: {
          ...DEFAULT_MANAGER_FEATURE_POLICIES,
          bucket_migration: "targeted",
          bucket_purge: "targeted",
          bucket_integrity_check: "targeted",
        },
      }),
    });

    render(
      <MemoryRouter initialEntries={["/manager"]}>
        <ManagerLayout />
      </MemoryRouter>
    );

    const toolsSection = capturedNavSections.find((section) => section.label === "Tools");
    expect(toolsSection?.links.map((link) => [link.label, link.iconName])).toEqual([
      ["Feature rules", "rules"],
      ["Compare", "compare"],
      ["Integrity", "integrity"],
      ["Purge", "purge"],
      ["Migration", "migration"],
    ]);
    expect(new Set(toolsSection?.links.map((link) => link.iconName)).size).toBe(toolsSection?.links.length ?? 0);
  });

  it("keeps Migration navigation and its route guard synchronized when rights change", () => {
    setStoredManagerUser();
    useExecutionContextMock.mockReturnValue(buildContext());
    useGeneralSettingsMock.mockReturnValue({
      loading: false,
      generalSettings: buildGeneralSettings({
        manager_feature_policies: {
          ...DEFAULT_MANAGER_FEATURE_POLICIES,
          bucket_migration: "targeted",
        },
      }),
    });

    render(
      <MemoryRouter initialEntries={["/manager/migrations?ctx=s3u-1"]}>
        <Routes>
          <Route element={<ManagerLayout />}>
            <Route element={<RequireManagerMigrationFeature />}>
              <Route path="/manager/migrations" element={<h1>Bucket migration</h1>} />
            </Route>
          </Route>
        </Routes>
      </MemoryRouter>,
    );

    const migrationLink = () => capturedNavSections.flatMap((section) => section.links)
      .find((link) => link.to === "/manager/migrations");
    expect(migrationLink()).toBeUndefined();
    expect(screen.getByRole("heading", { name: "This passage is reserved." })).toBeInTheDocument();

    act(() => setStoredManagerUser({ managerToolAccess: { ...DEFAULT_MANAGER_TOOL_ACCESS, bucket_migration: true } }));
    expect(migrationLink()?.label).toBe("Migration");
    expect(screen.getByRole("heading", { name: "Bucket migration" })).toBeInTheDocument();

    act(() => setStoredManagerUser());
    expect(migrationLink()).toBeUndefined();
    expect(screen.getByRole("heading", { name: "This passage is reserved." })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Bucket migration" })).not.toBeInTheDocument();
  });

  it("does not expose a dedicated Usage stats tool link", () => {
    setStoredManagerUser({
      managerToolAccess: {
        bucket_compare: false,
        bucket_integrity_check: false,
        bucket_migration: false,
        bucket_purge: false,
        feature_rules: false,
      },
    });
    useExecutionContextMock.mockReturnValue(buildContext());
    useGeneralSettingsMock.mockReturnValue({
      generalSettings: buildGeneralSettings(),
    });

    render(
      <MemoryRouter initialEntries={["/manager"]}>
        <ManagerLayout />
      </MemoryRouter>
    );

    const toolsSection = capturedNavSections.find((section) => section.label === "Tools");
    expect(toolsSection).toBeUndefined();
    expect(capturedNavSections.flatMap((section) => section.links).map((link) => link.to)).not.toContain(
      "/manager/bucket-usage-stats"
    );
  });

  it("hides Feature rules when the manager tool access is not enabled", () => {
    setStoredManagerUser({
      managerToolAccess: {
        bucket_compare: false,
        bucket_integrity_check: false,
        bucket_migration: false,
        bucket_purge: false,
        feature_rules: false,
      },
    });
    useExecutionContextMock.mockReturnValue(buildContext());
    useGeneralSettingsMock.mockReturnValue({ generalSettings: buildGeneralSettings() });

    render(
      <MemoryRouter initialEntries={["/manager"]}>
        <ManagerLayout />
      </MemoryRouter>
    );

    expect(capturedNavSections.find((section) => section.label === "Tools")).toBeUndefined();
  });

  it("shows Feature rules from canonical effective access", () => {
    setStoredManagerUser({
      managerToolAccess: {
        bucket_compare: false,
        bucket_integrity_check: false,
        bucket_migration: false,
        bucket_purge: false,
        feature_rules: true,
      },
    });
    useExecutionContextMock.mockReturnValue(buildContext());
    useGeneralSettingsMock.mockReturnValue({ generalSettings: buildGeneralSettings() });

    render(
      <MemoryRouter initialEntries={["/manager"]}>
        <ManagerLayout />
      </MemoryRouter>
    );

    const toolsSection = capturedNavSections.find((section) => section.label === "Tools");
    expect(toolsSection?.links.map((link) => link.label)).toEqual(["Feature rules"]);
  });

  it("keeps Usage & Metrics enabled while manager metrics context is loading when usage stats are enabled", () => {
    useExecutionContextMock.mockReturnValue(buildContext({
      managerStatsEnabled: null,
      managerFeatureStates: { bucket_usage_stats: { enabled: true, source: "platform" } },
    }));
    useGeneralSettingsMock.mockReturnValue({ generalSettings: buildGeneralSettings() });

    render(
      <MemoryRouter initialEntries={["/manager"]}>
        <ManagerLayout />
      </MemoryRouter>
    );

    const metricsLink = capturedNavSections
      .find((section) => section.label === "Monitoring")
      ?.links.find((link) => link.label === "Usage & Metrics");
    expect(metricsLink?.disabled).toBe(false);
    expect(metricsLink?.disabledHint).toBeUndefined();
  });

  it("uses backend metrics message when Usage & Metrics is disabled", () => {
    useExecutionContextMock.mockReturnValue(
      buildContext({
        managerStatsEnabled: false,
        managerStatsMessage: "Manager metrics are temporarily blocked for this account.",
      })
    );
    useGeneralSettingsMock.mockReturnValue({
      generalSettings: buildGeneralSettings(),
    });

    render(
      <MemoryRouter initialEntries={["/manager"]}>
        <ManagerLayout />
      </MemoryRouter>
    );

    const metricsLink = capturedNavSections
      .find((section) => section.label === "Monitoring")
      ?.links.find((link) => link.label === "Usage & Metrics");
    expect(metricsLink?.disabled).toBe(true);
    expect(metricsLink?.disabledHint).toBe("Manager metrics are temporarily blocked for this account.");
  });

  it("uses a default message when Usage & Metrics is disabled without backend reason", () => {
    useExecutionContextMock.mockReturnValue(buildContext({ managerStatsEnabled: false, managerStatsMessage: null }));
    useGeneralSettingsMock.mockReturnValue({
      generalSettings: buildGeneralSettings(),
    });

    render(
      <MemoryRouter initialEntries={["/manager"]}>
        <ManagerLayout />
      </MemoryRouter>
    );

    const metricsLink = capturedNavSections
      .find((section) => section.label === "Monitoring")
      ?.links.find((link) => link.label === "Usage & Metrics");
    expect(metricsLink?.disabled).toBe(true);
    expect(metricsLink?.disabledHint).toBe("Metrics are disabled for this context.");
  });

  it("shows endpoint capability hint when metrics capabilities are unavailable", () => {
    useExecutionContextMock.mockReturnValue(
      buildContext({
        managerStatsEnabled: true,
        contexts: [
          {
            id: "s3u-1",
            display_name: "Managed S3 User",
            storage_endpoint_capabilities: { iam: true, usage: false, metrics: false, sns: true },
          },
        ],
      })
    );
    useGeneralSettingsMock.mockReturnValue({
      generalSettings: buildGeneralSettings(),
    });

    render(
      <MemoryRouter initialEntries={["/manager"]}>
        <ManagerLayout />
      </MemoryRouter>
    );

    const metricsLink = capturedNavSections
      .find((section) => section.label === "Monitoring")
      ?.links.find((link) => link.label === "Usage & Metrics");
    expect(metricsLink?.disabled).toBe(true);
    expect(metricsLink?.disabledHint).toBe("Metrics are unavailable for this endpoint capabilities.");
  });

  it("shows IAM navigation for IAM-capable connection contexts", () => {
    useExecutionContextMock.mockReturnValue(
      buildContext({
        contexts: [
          {
            id: "conn-1",
            display_name: "AWS/tests3",
            storage_endpoint_capabilities: { iam: true, usage: false, metrics: false, sns: false },
          },
        ],
        selectedContextId: "conn-1",
        selectedContextKind: "connection",
        accessMode: "connection",
        managerStatsEnabled: false,
      })
    );
    useGeneralSettingsMock.mockReturnValue({ generalSettings: buildGeneralSettings() });

    render(
      <MemoryRouter initialEntries={["/manager"]}>
        <ManagerLayout />
      </MemoryRouter>
    );

    const iamSection = capturedNavSections.find((section) => section.label === "IAM");
    expect(iamSection?.links.map((link) => link.label)).toEqual(["Users", "Groups", "Roles", "Policies"]);
  });

  it("uses the selected context IAM capability before stored user capabilities", () => {
    setStoredManagerUser({
      capabilities: {
        can_manage_iam: false,
        can_manage_buckets: true,
        can_view_traffic: true,
        access_browser: true,
      },
    });
    useExecutionContextMock.mockReturnValue(
      buildContext({
        contexts: [
          {
            id: "conn-1",
            display_name: "AWS/tests3",
            storage_endpoint_capabilities: { iam: true, usage: false, metrics: false, sns: false },
            capabilities: { can_manage_iam: true, sts_capable: false, admin_api_capable: false },
          },
        ],
        selectedContextId: "conn-1",
        selectedContextKind: "connection",
        accessMode: "connection",
        managerStatsEnabled: false,
      })
    );
    useGeneralSettingsMock.mockReturnValue({ generalSettings: buildGeneralSettings() });

    render(
      <MemoryRouter initialEntries={["/manager"]}>
        <ManagerLayout />
      </MemoryRouter>
    );

    const iamSection = capturedNavSections.find((section) => section.label === "IAM");
    expect(iamSection?.links.map((link) => link.label)).toEqual(["Users", "Groups", "Roles", "Policies"]);
  });

  it("keeps the manager account context selector in the topbar controls", () => {
    useExecutionContextMock.mockReturnValue(
      buildContext({
        contexts: [
          { id: "ctx-1", display_name: "Primary", storage_endpoint_capabilities: {} },
          { id: "ctx-2", display_name: "Archive", storage_endpoint_capabilities: {} },
        ],
        selectedContextId: "ctx-1",
        selectedContextKind: "connection",
        accessMode: "connection",
        iamIdentity: "ak-1",
      })
    );
    useGeneralSettingsMock.mockReturnValue({ generalSettings: buildGeneralSettings() });

    render(
      <MemoryRouter initialEntries={["/manager"]}>
        <ManagerLayout />
      </MemoryRouter>
    );

    expect(capturedTopbarControlDescriptors.map((descriptor) => descriptor.id)).toEqual(["account"]);
    expect(capturedAccountSelectorProps).toEqual(expect.objectContaining({ selectedContextId: "ctx-1", selectedLabel: "Context" }));
    expect(capturedAccountSelectorProps?.widthClassName).toBe(TOPBAR_CONTEXT_SELECTOR_WIDTH_CLASS);
    expect(capturedTopbarControlDescriptors[0]?.estimatedIconWidth).toBe(36);

    render(<>{capturedTopbarControlDescriptors[0]?.renderControl("icon")}</>);

    expect(capturedAccountSelectorProps).toEqual(
      expect.objectContaining({
        selectedContextId: "ctx-1",
        selectedLabel: "Context",
        triggerMode: "icon",
        showTriggerTags: false,
      })
    );
    expect(capturedAccountSelectorProps?.widthClassName).toBe(TOPBAR_CONTEXT_SELECTOR_ICON_WIDTH_CLASS);
  });

  it("shows the RGW destination selector and uses the selected destination capabilities", () => {
    setStoredManagerUser();
    useExecutionContextMock.mockReturnValue(
      buildContext({
        contexts: [
          {
            id: "account-1",
            kind: "account",
            display_name: "Multisite account",
            endpoint_id: 10,
            endpoint_name: "Zone A",
            endpoint_url: "https://zone-a.example.test",
            storage_endpoint_capabilities: { iam: true, usage: true, metrics: true, sns: true },
            destination_switching_allowed: true,
            execution_destinations: [
              {
                endpoint_id: 10,
                name: "Zone A",
                endpoint_url: "https://zone-a.example.test",
                provider: "ceph",
                region: null,
                realm_id: "realm-a",
                zonegroup_id: "zonegroup-a",
                zone_id: "zone-a",
                is_default: true,
                storage_endpoint_capabilities: { iam: true, usage: true, metrics: true, sns: true },
              },
              {
                endpoint_id: 11,
                name: "Zone B",
                endpoint_url: "https://zone-b.example.test",
                provider: "ceph",
                region: null,
                realm_id: "realm-a",
                zonegroup_id: "zonegroup-a",
                zone_id: "zone-b",
                is_default: false,
                storage_endpoint_capabilities: { iam: false, usage: false, metrics: false, sns: false },
              },
            ],
          },
        ],
        selectedContextId: "account-1",
        selectedContextKind: "account",
        selectedExecutionEndpointId: 11,
        setExecutionEndpointId: vi.fn(),
        accessMode: "admin",
        managerStatsEnabled: true,
        managerFeatureStates: {},
      })
    );
    useGeneralSettingsMock.mockReturnValue({ generalSettings: buildGeneralSettings() });

    render(<MemoryRouter initialEntries={["/manager"]}><ManagerLayout /></MemoryRouter>);

    expect(capturedTopbarControlDescriptors.map((descriptor) => descriptor.id)).toEqual(["account", "destination"]);
    expect(screen.getByRole("button", { name: "Select S3 endpoint" })).toHaveTextContent("Zone B");
    expect(capturedNavSections.find((section) => section.label === "IAM")).toBeUndefined();
    const metricsLink = capturedNavSections
      .find((section) => section.label === "Monitoring")
      ?.links.find((link) => link.label === "Usage & Metrics");
    expect(metricsLink?.disabled).toBe(true);
    expect(metricsLink?.disabledHint).toBe("Metrics are unavailable for this endpoint capabilities.");
  });

  it("shows the RGW destination selector for an endpoint-backed S3 Connection", () => {
    setStoredManagerUser();
    useExecutionContextMock.mockReturnValue(
      buildContext({
        contexts: [
          {
            id: "conn-1",
            kind: "connection",
            display_name: "Shared multisite connection",
            endpoint_id: 10,
            endpoint_name: "Zone A",
            endpoint_url: "https://zone-a.example.test",
            storage_endpoint_capabilities: {},
            destination_switching_allowed: true,
            execution_destinations: [
              {
                endpoint_id: 10,
                name: "Zone A",
                endpoint_url: "https://zone-a.example.test",
                provider: "ceph",
                region: null,
                realm_id: "realm-a",
                zonegroup_id: "zonegroup-a",
                zone_id: "zone-a",
                is_default: true,
                storage_endpoint_capabilities: {},
              },
              {
                endpoint_id: 11,
                name: "Zone B",
                endpoint_url: "https://zone-b.example.test",
                provider: "ceph",
                region: null,
                realm_id: "realm-a",
                zonegroup_id: "zonegroup-a",
                zone_id: "zone-b",
                is_default: false,
                storage_endpoint_capabilities: {},
              },
            ],
          },
        ],
        selectedContextId: "conn-1",
        selectedContextKind: "connection",
        selectedExecutionEndpointId: 11,
        setExecutionEndpointId: vi.fn(),
        accessMode: "connection",
        managerStatsEnabled: true,
        managerFeatureStates: {},
      })
    );
    useGeneralSettingsMock.mockReturnValue({ generalSettings: buildGeneralSettings() });

    render(<MemoryRouter initialEntries={["/manager"]}><ManagerLayout /></MemoryRouter>);

    expect(capturedTopbarControlDescriptors.map((descriptor) => descriptor.id)).toEqual(["account", "destination"]);
    expect(screen.getByRole("button", { name: "Select S3 endpoint" })).toHaveTextContent("Zone B");
  });

  it("keeps discovered OpenStack projects selectable alongside an existing context", () => {
    const selectorOptions = [{
      value: "openstack-project-option:conn-1:project-a",
      label: "Project A · OpenStack",
    }];
    useOpenStackProjectSelectorMock.mockReturnValue({
      candidateCount: 1,
      candidatesLoaded: true,
      selectorOptions,
      handleContextChange: (value: string, fallback: (selected: string) => void) => fallback(value),
      dialog: null,
      reloadOptions: vi.fn(),
      region: {
        visible: false,
        currentRegion: null,
        currentTargetId: "",
        options: [],
        loading: false,
        onChange: vi.fn(),
      },
    });
    useExecutionContextMock.mockReturnValue(buildContext({
      contexts: [{ id: "ctx-1", display_name: "Primary", storage_endpoint_capabilities: {} }],
      selectedContextId: "ctx-1",
      selectedContextKind: "connection",
      accessMode: "connection",
    }));
    useGeneralSettingsMock.mockReturnValue({ generalSettings: buildGeneralSettings() });

    render(<MemoryRouter initialEntries={["/manager"]}><ManagerLayout /></MemoryRouter>);

    expect(screen.getByRole("button", { name: "Manager account selector" })).toBeInTheDocument();
    expect(capturedAccountSelectorProps?.additionalOptions).toEqual(selectorOptions);
  });
});


it("retains the mounted form until context navigation is confirmed", async () => {
  vi.stubGlobal("AbortController", function () { return transferableAbortController(); });
  const user = userEvent.setup();
  setStoredManagerUser();
  const eagerSelection = vi.fn();
  useExecutionContextMock.mockImplementation(() => {
    const { search } = useLocation();
    return buildContext({
      contexts: [{ id: "s3u-1", display_name: "S3 User 1" }, { id: "conn-2", display_name: "Connection 2" }],
      selectedContextId: new URLSearchParams(search).get("ctx"),
      setSelectedS3AccountId: eagerSelection,
    });
  });
  useGeneralSettingsMock.mockReturnValue({ generalSettings: buildGeneralSettings() });
  function Draft() {
    const [name, setName] = useState("");
    return <SettingsWorkflowForm title="Edit topic" dirty={Boolean(name)} onClose={() => {}} onSubmit={() => {}} submitLabel="Save">
      <UiInput label="Topic name" value={name} onChange={event => setName(event.target.value)} />
    </SettingsWorkflowForm>;
  }
  const router = createMemoryRouter([{ path: "/manager", element: <ManagerLayout />, children: [
    { index: true, element: <p>Manager destination</p> },
    { path: "topics", element: <Draft /> },
  ] }], { initialEntries: ["/manager/topics?ctx=s3u-1"] });
  render(<RouterProvider router={router} />);
  await user.type(screen.getByRole("textbox", { name: "Topic name" }), "Unsaved topic");
  await user.click(screen.getByRole("button", { name: "Manager account selector" }));
  expect(screen.getByRole("dialog", { name: "Discard changes?" })).toBeVisible();
  expect(eagerSelection).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "Keep editing" }));
  expect(screen.getByRole("textbox", { name: "Topic name" })).toHaveValue("Unsaved topic");
  expect(router.state.location.search).toBe("?ctx=s3u-1");
  await user.click(screen.getByRole("button", { name: "Manager account selector" }));
  await user.click(screen.getByRole("button", { name: "Discard changes" }));
  expect(await screen.findByText("Manager destination")).toBeVisible();
  expect(router.state.location.search).toBe("?ctx=conn-2");
  expect(capturedAccountSelectorProps?.selectedContextId).toBe("conn-2");
  router.dispose();
});

afterEach(() => { cleanup(); vi.unstubAllGlobals(); setSessionUserCache(null); });

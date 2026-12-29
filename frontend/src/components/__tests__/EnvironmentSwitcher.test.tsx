import { DEFAULT_MANAGER_FEATURE_POLICIES, DEFAULT_PROJECT_COLLECTION_POLICIES, DEFAULT_PROJECT_FEATURE_POLICIES } from "../../api/featurePolicies";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import type { GeneralSettings, RuntimeSurfaces } from "../../api/appSettings";
import type { EffectiveUserAccess } from "../../api/users";
import { useWorkspaceNavigation } from "../EnvironmentSwitcher";
import { readStoredUser, setSessionUserCache, type SessionUser } from "../../utils/workspaces";

const mocks = vi.hoisted(() => ({
  fetchCurrentUser: vi.fn(),
  generalSettings: {} as GeneralSettings,
  getWorkspaceAccess: vi.fn(),
  runtimeSurfaces: {
    admin: true,
    ceph_admin: true,
    storage_ops: true,
    manager: true,
    portal: true,
    browser: true,
    organization: true,
  } as RuntimeSurfaces,
}));

vi.mock("../GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({
    generalSettings: mocks.generalSettings,
    runtimeSurfaces: mocks.runtimeSurfaces,
  }),
}));

vi.mock("../../api/executionContexts", () => ({
  getWorkspaceAccess: mocks.getWorkspaceAccess,
}));

vi.mock("../../api/users", () => ({
  fetchCurrentUser: mocks.fetchCurrentUser,
}));

const baseSettings: GeneralSettings = {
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
  browser_ceph_admin_enabled: false,
  portal_enabled: true,
  organizations_enabled: false,
  cost_enabled: false,
  endpoint_status_enabled: false,
  quota_alerts_enabled: false,
  usage_history_enabled: false,
  allow_login_access_keys: false,
  allow_login_endpoint_list: false,
  allow_login_custom_endpoint: false,
  require_passkey_for_admins: true,
  require_passkey_for_users: false,
  allow_user_profile_name_edit: false,
  allow_user_external_identity_link: false,
  allow_user_external_identity_unlink: false,
};

function accountLink(
  accountId: number,
  managerRole: "account_administrator" | null,
  portalRole: "portal_user" | "portal_manager" | null,
): EffectiveUserAccess["account_links"][number] {
  return {
    account_id: accountId,
    manager_role: managerRole,
    portal_role: portalRole,
    allow_manager_browser_data_access: false,
    provenance: {
      direct_manager_role: managerRole,
      direct_portal_role: portalRole,
      direct_determines_effective_manager_role: Boolean(managerRole),
      direct_determines_effective_portal_role: Boolean(portalRole),
      direct_allow_manager_browser_data_access: false,
      groups: [],
    },
  };
}

function effectiveAccess(
  accountLinks: EffectiveUserAccess["account_links"] = [],
  canAccessStorageOps = false,
): EffectiveUserAccess {
  return {
    can_access_ceph_admin: false,
    can_access_storage_ops: canAccessStorageOps,
    can_create_manual_private_connections: false,
    allow_multisite_endpoint_switching: false,
    group_can_access_ceph_admin: false,
    group_can_access_storage_ops: false,
    group_can_create_manual_private_connections: false,
    group_allow_multisite_endpoint_switching: false,
    group_browser_advanced_features_enabled: false,
    has_owned_private_connections: false,
    manager_tool_access: {
      bucket_compare: false,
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
    browser_advanced_features_enabled: false,
    account_links: accountLinks,
    s3_user_details: [],
    s3_connection_details: [],
    browser_account_links: [],
    browser_s3_user_details: [],
    browser_s3_connection_details: [],
  };
}

function CurrentPathProbe() {
  const location = useLocation();
  return <output aria-label="Current path">{location.pathname}</output>;
}

function WorkspaceSwitcherModelHarness() {
  const { switcher: model, singleWorkspaceLabel } = useWorkspaceNavigation();
  if (!model) {
    return (
      <>
        <p>No workspace switcher</p>
        {singleWorkspaceLabel && <output aria-label="Single workspace">{singleWorkspaceLabel}</output>}
        <CurrentPathProbe />
      </>
    );
  }

  return (
    <>
      <CurrentPathProbe />
      <output aria-label="Current workspace id">{model.currentWorkspaceId}</output>
      <output aria-label="Current workspace">{model.currentWorkspaceLabel}</output>
      <ul aria-label="Workspace options">
        {model.options.map((option) => (
          <li key={option.value}>{option.label}</li>
        ))}
      </ul>
      {model.options.map((option) => (
        <button key={option.value} type="button" onClick={() => model.onChange(option.value)}>
          Go {option.label}
        </button>
      ))}
    </>
  );
}

function renderSwitcherModel(initialPath: string) {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <Routes>
        <Route path="*" element={<WorkspaceSwitcherModelHarness />} />
      </Routes>
    </MemoryRouter>
  );
}

function storePortalAdminUser() {
  const user = {
      id: 1,
      email: "admin@example.com",
      role: "ui_admin",
      authType: "password",
      effective_access: effectiveAccess([
        accountLink(101, "account_administrator", "portal_manager"),
      ]),
  };
  setSessionUserCache(user as SessionUser);
}

function storePlainAdminUser() {
  const user = {
      id: 2,
      email: "plain-admin@example.com",
      role: "ui_admin",
      authType: "password",
      effective_access: effectiveAccess(),
  };
  setSessionUserCache(user as SessionUser);
}

describe("useWorkspaceNavigation", () => {
  beforeEach(() => {
    setSessionUserCache(null);
    mocks.generalSettings = { ...baseSettings };
    mocks.runtimeSurfaces = {
      admin: true,
      ceph_admin: true,
      storage_ops: true,
      manager: true,
      portal: true,
      browser: true,
      organization: true,
    };
    mocks.fetchCurrentUser.mockResolvedValue({
      id: 1,
      email: "admin@example.com",
      role: "ui_admin",
      authType: "password",
      effective_access: effectiveAccess([
        accountLink(101, "account_administrator", "portal_manager"),
      ]),
    });
    mocks.getWorkspaceAccess.mockResolvedValue({
      admin: { available: true, context_count: 1 },
      ceph_admin: { available: false, context_count: 0 },
      storage_ops: { available: false, context_count: 0 },
      manager: { available: false, context_count: 0 },
      browser: { available: false, context_count: 0 },
      portal: { available: true, context_count: 1 },
      organization: { available: false, context_count: 0 },
      default_workspace: "admin",
    });
    storePortalAdminUser();
  });

  afterEach(() => {
    setSessionUserCache(null);
    window.localStorage.clear();
    vi.clearAllMocks();
  });

  it("recognizes Portal as the current workspace and persists it", async () => {
    renderSwitcherModel("/portal");

    expect(screen.getByLabelText("Current workspace id")).toHaveTextContent("portal");
    expect(screen.getByLabelText("Current workspace")).toHaveTextContent("Portal (self-service)");
    const options = within(screen.getByRole("list", { name: "Workspace options" }));
    expect(options.getByText("Portal (self-service)")).toBeInTheDocument();
    expect(options.getByText("Admin (platform)")).toBeInTheDocument();

    await waitFor(() => {
      expect(window.localStorage.getItem("selectedWorkspace")).toBe("portal");
    });
  });

  it("navigates away from Portal without clearing the selected portal account", async () => {
    const user = userEvent.setup();
    window.localStorage.setItem("selectedPortalAccountId", "101");
    renderSwitcherModel("/portal");

    await user.click(screen.getByRole("button", { name: "Go Admin (platform)" }));

    expect(screen.getByLabelText("Current path")).toHaveTextContent("/admin");
    expect(window.localStorage.getItem("selectedWorkspace")).toBe("admin");
    expect(window.localStorage.getItem("selectedPortalAccountId")).toBe("101");
  });

  it("omits Portal from the model for admins without an explicit portal account role", async () => {
    storePlainAdminUser();
    mocks.getWorkspaceAccess.mockResolvedValue({
      admin: { available: true, context_count: 1 },
      ceph_admin: { available: false, context_count: 0 },
      storage_ops: { available: false, context_count: 0 },
      manager: { available: false, context_count: 0 },
      browser: { available: false, context_count: 0 },
      portal: { available: false, context_count: 0 },
      organization: { available: false, context_count: 0 },
      default_workspace: "admin",
    });
    renderSwitcherModel("/admin");

    await waitFor(() => {
      expect(mocks.getWorkspaceAccess).toHaveBeenCalledTimes(1);
    });
    expect(screen.queryByText("Portal (self-service)")).not.toBeInTheDocument();
    expect(screen.getByText("No workspace switcher")).toBeInTheDocument();
  });

  it("does not request workspace access on an Admin-only runtime", async () => {
    mocks.runtimeSurfaces = {
      admin: true,
      ceph_admin: false,
      storage_ops: false,
      manager: false,
      portal: false,
      browser: false,
      organization: false,
    };

    renderSwitcherModel("/admin");

    await waitFor(() => expect(mocks.fetchCurrentUser).toHaveBeenCalled());
    expect(mocks.getWorkspaceAccess).not.toHaveBeenCalled();
    expect(screen.getByText("No workspace switcher")).toBeInTheDocument();
    expect(screen.getByLabelText("Single workspace")).toHaveTextContent("Admin");
  });

  it("refreshes the stored user before deciding Portal is unavailable", async () => {
    storePlainAdminUser();
    mocks.fetchCurrentUser.mockResolvedValue({
      id: 2,
      email: "plain-admin@example.com",
      role: "ui_superadmin",
      authType: "password",
      effective_access: effectiveAccess([
        accountLink(101, "account_administrator", "portal_manager"),
      ]),
    });

    renderSwitcherModel("/admin");

    await waitFor(() => {
      const options = within(screen.getByRole("list", { name: "Workspace options" }));
      expect(options.getByText("Portal (self-service)")).toBeInTheDocument();
    });
    expect(readStoredUser()?.effective_access?.account_links[0]?.portal_role).toBe(
      "portal_manager",
    );
    expect(mocks.fetchCurrentUser).toHaveBeenCalledTimes(1);
  });

  it("does not replace newer session rights with an outstanding user refresh", async () => {
    const initialUser = readStoredUser()!;
    let resolveUser!: (user: SessionUser) => void;
    mocks.fetchCurrentUser.mockReturnValueOnce(new Promise<SessionUser>((resolve) => {
      resolveUser = resolve;
    }));
    renderSwitcherModel("/admin");
    await waitFor(() => expect(mocks.fetchCurrentUser).toHaveBeenCalledTimes(1));

    const revokedUser = { ...initialUser, effective_access: effectiveAccess() };
    act(() => setSessionUserCache(revokedUser));
    await act(async () => resolveUser(initialUser));

    expect(readStoredUser()).toBe(revokedUser);
    expect(mocks.fetchCurrentUser).toHaveBeenCalledTimes(1);
  });

  it("shows only workspaces backed by an authorized execution context", async () => {
    mocks.generalSettings = {
      ...baseSettings,
      storage_ops_enabled: true,
    };
    const portalOnlyUser = {
        id: 3,
        email: "portal-only@example.com",
        role: "ui_user",
        authType: "password",
        effective_access: effectiveAccess([
          accountLink(101, null, "portal_user"),
        ], true),
    };
    mocks.fetchCurrentUser.mockResolvedValue(portalOnlyUser);
    setSessionUserCache(portalOnlyUser as SessionUser);
    mocks.getWorkspaceAccess.mockResolvedValue({
      admin: { available: false, context_count: 0 },
      ceph_admin: { available: false, context_count: 0 },
      storage_ops: { available: false, context_count: 0 },
      manager: { available: false, context_count: 0 },
      browser: { available: false, context_count: 0 },
      portal: { available: true, context_count: 1 },
      organization: { available: false, context_count: 0 },
      default_workspace: "portal",
    });

    renderSwitcherModel("/portal");

    await waitFor(() => {
      expect(mocks.getWorkspaceAccess).toHaveBeenCalledTimes(1);
    });
    expect(screen.getByText("No workspace switcher")).toBeInTheDocument();
    expect(screen.getByLabelText("Single workspace")).toHaveTextContent("Portal");
    expect(screen.queryByText("Storage Ops")).not.toBeInTheDocument();
    expect(screen.queryByText("Manager (admin tenant)")).not.toBeInTheDocument();
    expect(screen.queryByText("Browser (objects)")).not.toBeInTheDocument();
  });
});

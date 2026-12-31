import { render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { matchRoutes, MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { GeneralSettings } from "./api/appSettings";
import { DEFAULT_MANAGER_FEATURE_POLICIES, DEFAULT_PROJECT_COLLECTION_POLICIES, DEFAULT_PROJECT_FEATURE_POLICIES } from "./api/featurePolicies";
import type { EffectiveUserAccess } from "./api/users";
import { RequirePortalAccess, createAppRoutes } from "./router";
import { buildEffectiveUserAccess } from "./test/effectiveAccess";
import { readStoredUser, setSessionUserCache } from "./utils/workspaces";

const mocks = vi.hoisted(() => ({
  fetchCurrentUser: vi.fn(),
  generalSettings: {} as GeneralSettings,
}));

vi.mock("./components/GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({
    generalSettings: mocks.generalSettings,
  }),
}));

vi.mock("./api/users", () => ({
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
  require_passkey_for_admins: false,
  require_passkey_for_users: false,
  allow_user_profile_name_edit: false,
  allow_user_external_identity_link: false,
  allow_user_external_identity_unlink: false,
  allow_public_password_reset_request: false,
};

function portalAccess(
  portalRole: "portal_user" | "portal_manager" | null = null,
): EffectiveUserAccess {
  return buildEffectiveUserAccess({
    account_links: portalRole ? [{
      account_id: 24,
      manager_role: null,
      portal_role: portalRole,
      allow_manager_browser_data_access: false,
      provenance: {
        direct_manager_role: null,
        direct_portal_role: portalRole,
        direct_determines_effective_manager_role: false,
        direct_determines_effective_portal_role: true,
        direct_allow_manager_browser_data_access: false,
        groups: [],
      },
    }] : [],
  });
}

function findRouteByPath(
  routes: Array<{ path?: string; children?: unknown[]; element?: ReactNode }>,
  path: string,
): { path?: string; children?: unknown[]; element?: ReactNode } | null {
  for (const route of routes) {
    if (route.path === path) return route;
    const found = findRouteByPath(
      (route.children ?? []) as Array<{ path?: string; children?: unknown[]; element?: ReactNode }>,
      path,
    );
    if (found) return found;
  }
  return null;
}

describe("portal routes", () => {
  beforeEach(() => {
    mocks.generalSettings = { ...baseSettings };
    mocks.fetchCurrentUser.mockResolvedValue({
      id: 1,
      email: "admin@example.com",
      role: "ui_admin",
      authType: "password",
      effective_access: portalAccess(),
    });
    setSessionUserCache(null);
    window.localStorage.clear();
  });

  afterEach(() => {
    setSessionUserCache(null);
    window.localStorage.clear();
    vi.clearAllMocks();
  });

  it("keeps only canonical storage workspace routes under portal", () => {
    const portalRoute = findRouteByPath(createAppRoutes() as Array<{ path?: string; children?: unknown[] }>, "/portal");
    const childPaths = (((portalRoute?.children?.[0] as { children?: unknown[] })?.children ?? []) as Array<{ path?: string }>).map((route) => route.path).filter(Boolean);

    expect(childPaths).toEqual([
      "profile",
      "storage-spaces",
      "storage-spaces/:spaceId",
      "access-keys",
      "shares",
      "shares/:userId",
      "requests",
      "history",
      "usage",
      "settings",
      "*",
    ]);
    expect(childPaths).not.toContain("browser");
    expect(childPaths).not.toContain("buckets");
    expect(childPaths).not.toContain("manage");
    expect(childPaths).not.toContain("cost");
  });

  it("does not expose Browser Manager Admin or mock administration pages inside portal", () => {
    const portalRoute = findRouteByPath(createAppRoutes() as Array<{ path?: string; children?: unknown[] }>, "/portal");
    const childPaths = new Set((((portalRoute?.children?.[0] as { children?: unknown[] })?.children ?? []) as Array<{ path?: string }>).map((route) => route.path).filter(Boolean));

    [
      "admin",
      "manager",
      "browser",
      "buckets",
      "users",
      "groups",
      "policies",
      "iam-compliance",
      "account-settings",
    ].forEach((path) => {
      expect(childPaths.has(path)).toBe(false);
    });
  });

  it("matches object drawer links only through the canonical Storage Space route", () => {
    const routes = createAppRoutes();
    const canonical = matchRoutes(
      routes,
      "/portal/storage-spaces/research%20data?object=reports%2Fannual+report.csv&object_view=history",
    );
    expect(canonical?.at(-1)?.route.path).toBe("storage-spaces/:spaceId");

    const removed = matchRoutes(
      routes,
      "/portal/storage-spaces/research%20data/objects/reports/annual%20report.csv?tab=history",
    );
    expect(removed?.at(-1)?.route.path).toBe("*");
  });

  it.each([
    ["s3-accounts", "managed_rgw_accounts_enabled"],
    ["s3-users", "managed_rgw_users_enabled"],
    ["s3-connections", "shared_s3_connections_enabled"],
  ] as const)("shows the disabled-feature page for direct admin route %s", (path, feature) => {
    mocks.generalSettings = { ...baseSettings, [feature]: false };
    const route = findRouteByPath(
      createAppRoutes() as Array<{ path?: string; children?: unknown[]; element?: ReactNode }>,
      path,
    );

    const { container } = render(
      <MemoryRouter>
        {route?.element}
      </MemoryRouter>,
    );

    expect(container.querySelector("section")).toHaveAttribute(
      "data-error-kind",
      "feature_disabled",
    );
  });

  it("shows restricted access when no explicit portal account role exists", async () => {
    setSessionUserCache({
      id: 1,
      email: "admin@example.com",
      role: "ui_admin",
      authType: "password",
      effective_access: portalAccess(),
    });

    render(
      <MemoryRouter initialEntries={["/portal"]}>
        <Routes>
          <Route element={<RequirePortalAccess />}>
            <Route path="/portal" element={<h1>Portal workspace</h1>} />
          </Route>
          <Route path="/unauthorized" element={<h1>This passage is reserved.</h1>} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByRole("heading", { name: "This passage is reserved." })).toBeInTheDocument();
    expect(mocks.fetchCurrentUser).toHaveBeenCalledTimes(1);
  });

  it("allows /portal when a refreshed superadmin session has portal_manager", async () => {
    mocks.fetchCurrentUser.mockResolvedValue({
      id: 1,
      email: "admin@example.com",
      role: "ui_superadmin",
      authType: "password",
      effective_access: portalAccess("portal_manager"),
    });
    setSessionUserCache({
      id: 1,
      email: "admin@example.com",
      role: "ui_superadmin",
      authType: "password",
      effective_access: portalAccess(),
    });

    render(
      <MemoryRouter initialEntries={["/portal"]}>
        <Routes>
          <Route element={<RequirePortalAccess />}>
            <Route path="/portal" element={<h1>Portal workspace</h1>} />
          </Route>
          <Route path="/unauthorized" element={<h1>This passage is reserved.</h1>} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByRole("heading", { name: "Portal workspace" })).toBeInTheDocument();
    expect(readStoredUser()?.effective_access?.account_links[0]?.portal_role).toBe("portal_manager");
    expect(window.localStorage.getItem("user")).toBeNull();
  });
});

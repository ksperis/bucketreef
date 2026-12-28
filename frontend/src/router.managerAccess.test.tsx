import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { RequireBrowserSurface, RequireManagerAccess } from "./routerGuards";

const mocks = vi.hoisted(() => ({
  getWorkspaceAccess: vi.fn(),
  generalSettings: {
    browser_enabled: true,
    browser_root_enabled: true,
    browser_manager_enabled: false,
    browser_ceph_admin_enabled: true,
    portal_enabled: true,
    browser_portal_enabled: true,
  } as unknown as import("./api/appSettings").GeneralSettings,
}));

vi.mock("./api/executionContexts", () => ({
  getWorkspaceAccess: mocks.getWorkspaceAccess,
}));

vi.mock("./auth/SessionProvider", () => ({
  useSession: () => ({
    authenticated: true,
    loading: false,
    user: { id: 7, email: "portal-user@example.com", role: "ui_user" },
  }),
}));

vi.mock("./components/GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({ generalSettings: mocks.generalSettings, loading: false }),
}));

function workspaceAccess(managerAvailable: boolean) {
  return {
    admin: { available: false, context_count: 0 },
    ceph_admin: { available: false, context_count: 0 },
    storage_ops: { available: false, context_count: 0 },
    manager: { available: managerAvailable, context_count: managerAvailable ? 1 : 0 },
    browser: { available: false, context_count: 0 },
    portal: { available: true, context_count: 1 },
    organization: { available: false, context_count: 0 },
    default_workspace: "portal" as const,
  };
}

function renderGuard() {
  render(
    <MemoryRouter initialEntries={["/manager"]}>
      <Routes>
        <Route element={<RequireManagerAccess />}>
          <Route path="/manager" element={<h1>Manager workspace</h1>} />
        </Route>
      </Routes>
    </MemoryRouter>,
  );
}

function renderBrowserSurfaceGuard() {
  render(
    <MemoryRouter initialEntries={["/manager/browser"]}>
      <Routes>
        <Route element={<RequireBrowserSurface surface="manager" />}>
          <Route path="/manager/browser" element={<h1>Manager Browser content</h1>} />
        </Route>
      </Routes>
    </MemoryRouter>,
  );
}

describe("RequireManagerAccess", () => {
  beforeEach(() => {
    mocks.getWorkspaceAccess.mockReset();
  });

  it("renders Manager only when the backend reports an available Manager context", async () => {
    mocks.getWorkspaceAccess.mockResolvedValue(workspaceAccess(true));

    renderGuard();

    expect(await screen.findByRole("heading", { name: "Manager workspace" })).toBeInTheDocument();
  });

  it("rejects a Portal-only user before rendering the Manager workspace", async () => {
    mocks.getWorkspaceAccess.mockResolvedValue(workspaceAccess(false));

    renderGuard();

    expect(await screen.findByRole("heading", { name: "This passage is reserved." })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Manager workspace" })).not.toBeInTheDocument();
  });

  it("blocks direct Manager Browser navigation when the surface is disabled", () => {
    mocks.generalSettings.browser_enabled = true;
    mocks.generalSettings.browser_manager_enabled = false;

    renderBrowserSurfaceGuard();

    expect(screen.getByText(/The Browser feature is disabled/)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Manager Browser content" })).not.toBeInTheDocument();
  });

  it("allows the Manager Browser route when the surface is enabled", () => {
    mocks.generalSettings.browser_enabled = true;
    mocks.generalSettings.browser_manager_enabled = true;

    renderBrowserSurfaceGuard();

    expect(screen.getByRole("heading", { name: "Manager Browser content" })).toBeInTheDocument();
  });
});

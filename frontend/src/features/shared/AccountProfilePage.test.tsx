import { transferableAbortController } from "node:util";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryRouter, Link, MemoryRouter, Route, RouterProvider, Routes, useLocation } from "react-router-dom";

import AccountProfilePage from "./AccountProfilePage";
import { listNativeS3Access } from "../../api/nativeS3Access";
import { setSessionUserCache } from "../../utils/workspaces";
import { buildEffectiveUserAccess } from "../../test/effectiveAccess";

const runtimeSurfaces = vi.hoisted(() => ({ browser: true, manager: true }));
const generalSettings = vi.hoisted(() => ({
  openstack_enabled: true,
  private_s3_connections_enabled: true,
}));
vi.mock("../../components/GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({ generalSettings, runtimeSurfaces }),
}));
vi.mock("../../api/nativeS3Access", () => ({
  listNativeS3Access: vi.fn(),
  removeNativeS3SelfService: vi.fn(),
}));

vi.mock("./ProfilePage", () => ({
  default: ({ profilePath, showConnectionsSection, onUnsavedChangesChange }: { profilePath?: string; showConnectionsSection?: boolean; onUnsavedChangesChange?: (dirty: boolean) => void }) => (
    <div data-testid="profile-content" data-profile-path={profilePath}>
      {showConnectionsSection ? "Connections content" : "Profile content"}
      <button type="button" onClick={() => onUnsavedChangesChange?.(true)}>Make dirty</button>
    </div>
  ),
}));

vi.mock("./SecurityPage", () => ({
  default: ({ onUnsavedChangesChange }: { onUnsavedChangesChange?: (dirty: boolean) => void }) => <div>Security content<button onClick={() => onUnsavedChangesChange?.(true)}>Edit password</button></div>,
}));

vi.mock("../admin/ApiTokensPage", () => ({
  default: ({ onUnsavedChangesChange }: { onUnsavedChangesChange?: (dirty: boolean) => void }) => (
    <div data-testid="api-tokens-content">
      API tokens content
      <button type="button" onClick={() => onUnsavedChangesChange?.(true)}>Edit token draft</button>
    </div>
  ),
}));

function LocationProbe() {
  const location = useLocation();
  return <output>{location.pathname + location.search}</output>;
}

function renderPage(initialEntry = "/profile") {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route path="*" element={<><AccountProfilePage /><LocationProbe /></>} />
      </Routes>
    </MemoryRouter>
  );
}

describe("AccountProfilePage", () => {
  beforeEach(() => {
    runtimeSurfaces.browser = true;
    runtimeSurfaces.manager = true;
    generalSettings.openstack_enabled = true;
    generalSettings.private_s3_connections_enabled = true;
    vi.mocked(listNativeS3Access).mockResolvedValue([]);
    // Node fetch requires its own AbortSignal rather than the JSDOM implementation.
    vi.stubGlobal("AbortController", function () { return transferableAbortController(); });
    setSessionUserCache({
      role: "ui_superadmin",
      authType: "password",
      effective_access: buildEffectiveUserAccess({
        can_create_manual_private_connections: true,
        can_provision_managed_private_connections: false,
        has_owned_private_connections: false,
      }),
    });
  });

  afterEach(() => {
    setSessionUserCache(null);
    window.localStorage.clear();
    vi.restoreAllMocks(); vi.unstubAllGlobals();
  });

  it("shows permitted tabs and synchronizes the selected tab with the URL", async () => {
    const user = userEvent.setup();
    renderPage();

    expect(screen.getByText("Profile content")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Private S3 connections" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Security" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "API tokens" })).toBeInTheDocument();
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
      "Profile and preferences",
      "Security",
      "Private S3 connections",
      "OpenStack",
      "API tokens",
    ]);
    expect(screen.getByText("Your details, preferences, and sign-in security.")).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: "Private S3 connections" }));
    expect(screen.getByText("Connections content")).toBeInTheDocument();
    expect(screen.getByText("/profile?tab=connections")).toBeInTheDocument();
  });

  it("offers OpenStack independently of manual S3 connection rights", () => {
    setSessionUserCache({ role: "ui_user", authType: "password", effective_access: buildEffectiveUserAccess({
      can_create_manual_private_connections: false, can_provision_managed_private_connections: false, has_owned_private_connections: false,
    }) });
    renderPage();
    expect(screen.getByRole("tab", { name: "OpenStack" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Private S3 connections" })).not.toBeInTheDocument();
  });

  it("hides private S3 connections when the global switch is disabled", () => {
    generalSettings.private_s3_connections_enabled = false;
    renderPage("/profile?tab=connections");
    expect(screen.queryByRole("tab", { name: "Private S3 connections" })).not.toBeInTheDocument();
    expect(screen.getByText("Profile content")).toBeInTheDocument();
  });

  it.each([false, true])("shows managed S3 access when private connections are enabled=%s", async (privateConnectionsEnabled) => {
    generalSettings.private_s3_connections_enabled = privateConnectionsEnabled;
    vi.mocked(listNativeS3Access).mockResolvedValue([{
      id: 11,
      resource_kind: "account",
      resource_id: 2,
      resource_name: "Project01",
      mode: "personal_iam",
      state: "active",
      self_service: true,
      browser_available: true,
    }]);

    renderPage("/browser/profile?tab=connections");

    expect(await screen.findByRole("tab", { name: "S3 access", selected: true })).toBeInTheDocument();
    expect(screen.getByText("Project01")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open Browser" })).toHaveAttribute("href", "/browser?ctx=2");
    if (privateConnectionsEnabled) {
      expect(screen.getByRole("button", { name: "Remove my access link" })).toBeInTheDocument();
      expect(screen.getByText("Connections content")).toBeInTheDocument();
    } else {
      expect(screen.queryByRole("button", { name: "Remove my access link" })).not.toBeInTheDocument();
      expect(screen.queryByText("Connections content")).not.toBeInTheDocument();
    }
  });

  it("hides OpenStack when neither Browser nor Manager is deployed", () => {
    runtimeSurfaces.browser = false;
    runtimeSurfaces.manager = false;
    renderPage("/profile?tab=openstack");
    expect(screen.queryByRole("tab", { name: "OpenStack" })).not.toBeInTheDocument();
    expect(screen.getByText("Profile content")).toBeInTheDocument();
  });

  it("hides OpenStack when the feature kill switch is disabled", () => {
    generalSettings.openstack_enabled = false;
    renderPage("/profile?tab=openstack");
    expect(screen.queryByRole("tab", { name: "OpenStack" })).not.toBeInTheDocument();
    expect(screen.getByText("Profile content")).toBeInTheDocument();
  });

  it.each([
    ["ui_user", "password"],
    ["ui_none", "password"],
    ["ui_admin", "password"],
    ["ui_superadmin", "s3_session"],
  ] as const)("hides API tokens for role %s with a %s session and replaces a forbidden direct URL", async (role, authType) => {
    setSessionUserCache({ role, authType });
    renderPage("/profile?tab=api-tokens");

    expect(screen.queryByRole("button", { name: "Private S3 connections" })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "API tokens" })).not.toBeInTheDocument();
    expect(screen.getByText(
      authType === "s3_session"
        ? "Temporary S3 session: profile details are read-only."
        : "Your details, preferences, and sign-in security.",
    )).toBeInTheDocument();
    expect(await screen.findByText("/profile?tab=profile")).toBeInTheDocument();
  });

  it("shows the embedded API token tab for superadmins", async () => {
    setSessionUserCache({ role: "ui_superadmin", authType: "password" });
    renderPage("/manager/profile?tab=api-tokens");

    expect(screen.getByRole("tab", { name: "API tokens" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByTestId("api-tokens-content")).toBeInTheDocument();
    expect(screen.getByText("/manager/profile?tab=api-tokens")).toBeInTheDocument();
  });

  it("keeps the connections tab after permission revocation when a connection is owned", () => {
    setSessionUserCache({
      role: "ui_user",
      authType: "password",
      effective_access: buildEffectiveUserAccess({
        can_create_manual_private_connections: false,
        can_provision_managed_private_connections: false,
        has_owned_private_connections: true,
      }),
    });

    renderPage();

    expect(screen.getByRole("tab", { name: "Private S3 connections" })).toBeInTheDocument();
  });

  it("protects dirty content before changing tabs", async () => {
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole("button", { name: "Make dirty" }));
    await user.click(screen.getByRole("tab", { name: "Security" }));

    expect(screen.getByRole("dialog", { name: "Discard unsaved changes?" })).toBeInTheDocument();
    expect(screen.getByText("Profile content")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Keep editing" }));
    expect(screen.queryByRole("dialog", { name: "Discard unsaved changes?" })).not.toBeInTheDocument();
    expect(screen.getByText("Profile content")).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: "Security" }));
    await user.click(screen.getByRole("button", { name: "Discard changes" }));
    expect(screen.getByText("Security content")).toBeInTheDocument();
    expect(screen.getByText("/profile?tab=security")).toBeInTheDocument();
  });

  it("protects an unfinished API token draft before changing tabs", async () => {
    const user = userEvent.setup();
    renderPage("/profile?tab=api-tokens");

    await user.click(screen.getByRole("button", { name: "Edit token draft" }));
    await user.click(screen.getByRole("tab", { name: "Profile and preferences" }));

    expect(screen.getByRole("dialog", { name: "Discard unsaved changes?" })).toBeInTheDocument();
    expect(screen.getByText("API tokens content")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Discard changes" }));
    expect(screen.getByText("Profile content")).toBeInTheDocument();
    expect(screen.getByText("/profile?tab=profile")).toBeInTheDocument();
  });

  it.each(["admin", "browser", "manager", "portal", "ceph-admin", "storage-ops"])("uses the shared profile content width under /%s", workspace => {
    renderPage(`/${workspace}/profile?tab=connections`);
    expect(screen.getByRole("tabpanel")).toHaveClass("settings-compact");
    expect(screen.getByTestId("profile-content")).toHaveAttribute("data-profile-path", `/${workspace}/profile`);
  });

  it("uses the Browser breadcrumb on the standalone Browser profile route", () => {
    renderPage("/browser/profile");

    expect(screen.getByRole("link", { name: "Browser" })).toHaveAttribute("href", "/browser");
    expect(screen.queryByRole("link", { name: "Admin" })).not.toBeInTheDocument();
  });
  it.each(["admin", "browser", "manager", "portal", "ceph-admin", "storage-ops"])("mounts the shared tabs under /%s/profile", async workspace => {
    renderPage(`/${workspace}/profile?tab=security`);
    expect(screen.getByText("Security content")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Profile and preferences" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Security" })).toHaveAttribute("aria-selected", "true");
  });

  it.each(["admin", "browser", "manager", "portal", "ceph-admin", "storage-ops"])("mounts personal API tokens under /%s/profile", workspace => {
    renderPage(`/${workspace}/profile?tab=api-tokens`);
    expect(screen.getByText("API tokens content")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "API tokens" })).toHaveAttribute("aria-selected", "true");
  });

  it("protects route navigation and browser history as well as security tab changes", async () => {
    const user = userEvent.setup();
    const router = createMemoryRouter([
      { path: "/browser/profile", element: <><AccountProfilePage /><Link to="/browser">Leave profile</Link></> },
      { path: "/browser", element: <div>Browser content</div> },
    ], { initialEntries: ["/browser", "/browser/profile?tab=security"] });
    render(<RouterProvider router={router} />);
    await user.click(screen.getByRole("button", { name: "Edit password" }));
    await user.click(screen.getByRole("tab", { name: "Profile and preferences" }));
    await user.click(screen.getByRole("button", { name: "Keep editing" }));
    expect(screen.getByText("Security content")).toBeInTheDocument();
    await user.click(screen.getByRole("link", { name: "Leave profile" }));
    await user.click(screen.getByRole("button", { name: "Keep editing" }));
    expect(screen.getByText("Security content")).toBeInTheDocument();
    // POP navigation is subject to the same guard as a link or a tab.
    await import("@testing-library/react").then(({ act }) => act(async () => { await router.navigate(-1); }));
    expect(await screen.findByRole("dialog", { name: "Discard unsaved changes?" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Discard changes" }));
    await waitFor(() => expect(screen.getByText("Browser content")).toBeInTheDocument());
  });

});

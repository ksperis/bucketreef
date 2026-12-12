import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactElement } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setSessionUserCache } from "../../utils/workspaces";
import { PRODUCT_VERSION } from "../../constants/product";
import Topbar from "../Topbar";
import { sizeTopbarControls } from "../topbarControlsLayout";

const notificationApiMock = vi.hoisted(() => ({
  clearReadUserNotifications: vi.fn(),
  deleteUserNotification: vi.fn(),
  fetchUserNotifications: vi.fn(),
  markUserNotificationsRead: vi.fn(),
}));
const generalSettingsState = vi.hoisted(() => ({
  openstack_enabled: true,
  private_s3_connections_enabled: true,
}));

vi.mock("../ThemeToggle", () => ({
  default: () => <button type="button">Theme</button>,
}));

vi.mock("../GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({
    generalSettings: generalSettingsState,
    runtimeSurfaces: {
      admin: true,
      ceph_admin: true,
      storage_ops: true,
      manager: true,
      portal: true,
      browser: true,
    },
  }),
}));

vi.mock("../../api/userNotifications", () => notificationApiMock);

const resolveAccountTrigger = (): HTMLButtonElement => {
  const trigger = screen
    .getAllByRole("button")
    .find((button) => button.textContent?.includes("@example.com"));
  if (!trigger) {
    throw new Error("Unable to find account menu trigger.");
  }
  return trigger as HTMLButtonElement;
};

const renderTopbar = (element: ReactElement) =>
  render(<MemoryRouter>{element}</MemoryRouter>);

describe("Topbar width budget", () => {
  const controls = [
    { id: "account", iconWidth: 36, labelWidth: 100, preferredWidth: 352 },
    { id: "destination", iconWidth: 36, labelWidth: 112, preferredWidth: 208 },
    { id: "workspace", iconWidth: 36, labelWidth: 104, preferredWidth: 152 },
  ] as const;

  it("only shows the profile email when all selectors fit at their preferred widths", () => {
    const compact = sizeTopbarControls([...controls], 877, 150);
    expect(compact.showProfileDetails).toBe(false);
    expect(compact.row.map(({ width }) => width)).toEqual([352, 208, 152]);

    expect(sizeTopbarControls([...controls], 878, 150).showProfileDetails).toBe(true);
  });

  it("keeps a fixed context readable when its row would otherwise fit in icons", () => {
    const fixedContext = { ...controls[0], keepLabel: true };
    expect(sizeTopbarControls([fixedContext, controls[2]], 143, 0).fits).toBe(false);
    const layout = sizeTopbarControls([fixedContext, controls[2]], 144, 0);
    expect(layout.fits).toBe(true);
    expect(layout.row.map(({ mode }) => mode)).toEqual(["icon_label", "icon"]);
  });
});

describe("Topbar account menu", () => {
  beforeEach(() => {
    generalSettingsState.openstack_enabled = true;
    generalSettingsState.private_s3_connections_enabled = true;
    notificationApiMock.fetchUserNotifications.mockReset();
    notificationApiMock.fetchUserNotifications.mockResolvedValue({ items: [], unread_count: 0 });
    notificationApiMock.markUserNotificationsRead.mockReset();
    notificationApiMock.markUserNotificationsRead.mockResolvedValue({ updated_count: 0, unread_count: 0 });
    notificationApiMock.deleteUserNotification.mockReset();
    notificationApiMock.deleteUserNotification.mockResolvedValue({ deleted_count: 0, unread_count: 0 });
    notificationApiMock.clearReadUserNotifications.mockReset();
    notificationApiMock.clearReadUserNotifications.mockResolvedValue({ deleted_count: 0, unread_count: 0 });
    setSessionUserCache({
      role: "ui_admin",
      authType: "password",
      effective_access: {
        can_access_ceph_admin: false,
        can_access_storage_ops: false,
        can_create_manual_private_connections: true,
        can_provision_managed_private_connections: false,
        allow_multisite_endpoint_switching: false,
        group_can_access_ceph_admin: false,
        group_can_access_storage_ops: false,
        group_can_create_manual_private_connections: false,
        group_can_provision_managed_private_connections: false,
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
        account_links: [],
        s3_user_details: [],
        s3_connection_details: [],
      },
    });
  });

  afterEach(() => {
    act(() => setSessionUserCache(null));
    window.localStorage.clear();
  });

  it("opens with keyboard and supports arrow navigation + Escape close", async () => {
    const user = userEvent.setup();
    renderTopbar(<Topbar userEmail="admin@example.com" />);

    const trigger = resolveAccountTrigger();
    trigger.focus();
    await user.keyboard("{Enter}");

    const menu = await screen.findByRole("menu", { name: "Account actions" });
    expect(menu).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByRole("menuitem", { name: /user profile/i })).toHaveFocus();
    });

    fireEvent.keyDown(document, { key: "ArrowDown" });
    const connectionsItem = screen.getByRole("menuitem", { name: /private s3 connections/i });
    expect(connectionsItem).toHaveFocus();

    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => {
      expect(screen.queryByRole("menu", { name: "Account actions" })).not.toBeInTheDocument();
    });
    expect(trigger).toHaveFocus();
  });

  it("uses the stored profile avatar in the trigger and account menu", async () => {
    const user = userEvent.setup();
    setSessionUserCache({
      role: "ui_admin",
      authType: "password",
      full_name: "Admin User",
      avatar: {
        preference: "initials",
        source: "initials",
        url: null,
        initials: "AU",
        updated_at: null,
      },
    });

    renderTopbar(<Topbar userEmail="admin@example.com" />);

    const trigger = resolveAccountTrigger();
    expect(within(trigger).getByTitle("Admin User")).toHaveTextContent("AU");
    await user.click(trigger);
    const menu = await screen.findByRole("menu", { name: "Account actions" });
    expect(within(menu).getByTitle("Admin User")).toHaveTextContent("AU");
    expect(within(menu).getByText("admin@example.com")).toBeInTheDocument();
  });

  it("refreshes the topbar avatar after a profile update", async () => {
    renderTopbar(<Topbar userEmail="admin@example.com" />);
    const trigger = resolveAccountTrigger();

    act(() => setSessionUserCache({
        role: "ui_admin",
        authType: "password",
        full_name: "New User",
        avatar: {
          preference: "initials",
          source: "initials",
          url: null,
          initials: "NU",
          updated_at: null,
        },
    }));

    await waitFor(() => {
      expect(within(trigger).getByTitle("New User")).toHaveTextContent("NU");
    });
  });

  it("closes on outside click", async () => {
    const user = userEvent.setup();
    renderTopbar(<Topbar userEmail="admin@example.com" />);

    const trigger = resolveAccountTrigger();
    await user.click(trigger);
    expect(await screen.findByRole("menu", { name: "Account actions" })).toBeInTheDocument();

    fireEvent.mouseDown(document.body);
    await waitFor(() => {
      expect(screen.queryByRole("menu", { name: "Account actions" })).not.toBeInTheDocument();
    });
  });

  it("keeps automation tokens out of the personal account menu", async () => {
    const user = userEvent.setup();

    const adminRender = renderTopbar(<Topbar userEmail="admin@example.com" />);
    await user.click(resolveAccountTrigger());
    expect(await screen.findByRole("menu", { name: "Account actions" })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: /api tokens/i })).not.toBeInTheDocument();
    adminRender.unmount();

    setSessionUserCache({ role: "ui_superadmin", authType: "password" });

    renderTopbar(<Topbar userEmail="superadmin@example.com" />);
    await user.click(resolveAccountTrigger());
    expect(await screen.findByRole("menu", { name: "Account actions" })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: /api tokens/i })).not.toBeInTheDocument();
  });

  it("links profile, private connections, and OpenStack to the shared profile page", async () => {
    const user = userEvent.setup();
    renderTopbar(<Topbar userEmail="admin@example.com" profilePath="/admin/profile" />);

    await user.click(resolveAccountTrigger());
    expect(await screen.findByRole("menuitem", { name: /user profile/i })).toHaveAttribute("href", "/admin/profile?tab=profile");
    expect(screen.getByRole("menuitem", { name: /private s3 connections/i })).toHaveAttribute(
      "href",
      "/admin/profile?tab=connections"
    );
    expect(screen.getByRole("menuitem", { name: /openstack/i })).toHaveAttribute(
      "href",
      "/admin/profile?tab=openstack"
    );
    expect(screen.queryByRole("dialog", { name: /user profile|private s3 connections/i })).not.toBeInTheDocument();
  });

  it("hides private S3 connections when the global switch is disabled", async () => {
    const user = userEvent.setup();
    generalSettingsState.private_s3_connections_enabled = false;
    renderTopbar(<Topbar userEmail="admin@example.com" profilePath="/admin/profile" />);

    await user.click(resolveAccountTrigger());
    expect(await screen.findByRole("menuitem", { name: /user profile/i })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: /private s3 connections/i })).not.toBeInTheDocument();
  });

  it("shows the application version in the account menu", async () => {
    const user = userEvent.setup();
    renderTopbar(<Topbar userEmail="admin@example.com" />);

    await user.click(resolveAccountTrigger());

    expect(await screen.findByText(`BucketReef v${PRODUCT_VERSION}`)).toBeInTheDocument();
  });

  it("opens an empty notifications panel", async () => {
    const user = userEvent.setup();
    renderTopbar(<Topbar userEmail="admin@example.com" />);

    await user.click(screen.getByRole("button", { name: "Notifications" }));

    expect(await screen.findByRole("menu", { name: "Notifications" })).toBeInTheDocument();
    expect(await screen.findByText("No notifications.")).toBeInTheDocument();
  });

  it("shows quota notifications with unread badge and marks them as read", async () => {
    const user = userEvent.setup();
    const unreadNotification = {
      id: 42,
      type: "quota_alert",
      severity: "warning",
      title: "Quota near limit",
      message: "RGW account Lab account is near its quota limit (90.000%).",
      subject_type: "account",
      storage_endpoint_id: 7,
      s3_account_id: 12,
      s3_user_id: null,
      payload: {
        alert_level: "threshold",
        subject_type: "account",
        subject_label: "RGW account",
        subject_name: "Lab account",
        endpoint_name: "Lab endpoint",
        threshold_percent: 85,
        usage_ratio_pct: 90,
        used_bytes: 90 * 1024 * 1024,
        quota_size_bytes: 100 * 1024 * 1024,
        used_objects: 90,
        quota_objects: 100,
        checked_at: "2026-01-11T09:00:00",
      },
      created_at: "2026-01-11T09:00:00",
      read_at: null,
    };
    notificationApiMock.fetchUserNotifications
      .mockResolvedValueOnce({ items: [unreadNotification], unread_count: 1 })
      .mockResolvedValueOnce({ items: [unreadNotification], unread_count: 1 })
      .mockResolvedValueOnce({
        items: [{ ...unreadNotification, read_at: "2026-01-11T09:01:00" }],
        unread_count: 0,
      });
    notificationApiMock.markUserNotificationsRead.mockResolvedValue({ updated_count: 1, unread_count: 0 });

    renderTopbar(<Topbar userEmail="admin@example.com" />);

    expect(await screen.findByText("1")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Notifications" }));

    expect(await screen.findByText("Quota near limit")).toBeInTheDocument();
    expect(screen.getByText("Warning")).toBeInTheDocument();
    expect(screen.getByText("90.0%")).toBeInTheDocument();
    expect(screen.getByText("Lab endpoint")).toBeInTheDocument();
    expect(screen.getByText(new Date("2026-01-11T09:00:00Z").toLocaleString("en-US", {
      month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
    }), { selector: "dd" })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Mark all as read" }));

    await waitFor(() => {
      expect(notificationApiMock.markUserNotificationsRead).toHaveBeenCalledWith({ all: true });
    });
    expect(await screen.findByText("0 unread")).toBeInTheDocument();
  });

  it("renders typed notification details and deletes individual and read rows", async () => {
    const user = userEvent.setup();
    const identityNotification = {
      id: 51,
      type: "identity_link_request",
      severity: "warning",
      title: "Identity link approval requested",
      message: "person@example.test requested an external identity link.",
      subject_type: "identity_request",
      payload: {
        target_user_email: "person@example.test",
        provider_type: "oidc",
        provider_id: "company",
        expires_at: "2026-01-12T09:00:00Z",
      },
      created_at: "2026-01-11T09:00:00Z",
      read_at: "2026-01-11T09:05:00Z",
    };
    const endpointNotification = {
      id: 52,
      type: "endpoint_health",
      severity: "error",
      title: "Endpoint unavailable",
      message: "Endpoint Production is down: connection refused",
      subject_type: "endpoint",
      storage_endpoint_id: 9,
      payload: {
        endpoint_name: "Production",
        current_status: "down",
        check_mode: "s3",
        latency_ms: 238,
        checked_at: "2026-01-11T10:00:00Z",
      },
      created_at: "2026-01-11T10:00:00Z",
      read_at: null,
    };
    const initialPayload = {
      items: [endpointNotification, identityNotification],
      unread_count: 1,
    };
    notificationApiMock.fetchUserNotifications
      .mockResolvedValueOnce(initialPayload)
      .mockResolvedValueOnce(initialPayload)
      .mockResolvedValueOnce({ items: [identityNotification], unread_count: 0 })
      .mockResolvedValueOnce({ items: [], unread_count: 0 });
    notificationApiMock.deleteUserNotification.mockResolvedValue({ deleted_count: 1, unread_count: 0 });
    notificationApiMock.clearReadUserNotifications.mockResolvedValue({ deleted_count: 1, unread_count: 0 });

    renderTopbar(<Topbar userEmail="admin@example.com" />);

    await user.click(screen.getByRole("button", { name: "Notifications" }));
    expect(await screen.findByText("Identity link approval requested")).toBeInTheDocument();
    expect(screen.getByText("User", { selector: "dt" })).toBeInTheDocument();
    expect(screen.getByText("person@example.test", { selector: "dd" })).toBeInTheDocument();
    expect(screen.getByText("oidc:company")).toBeInTheDocument();
    expect(screen.getByText("Production", { selector: "dd" })).toBeInTheDocument();
    expect(screen.getByText("down")).toBeInTheDocument();
    expect(screen.getByText("238 ms")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Delete notification: Endpoint unavailable" }));

    await waitFor(() => {
      expect(notificationApiMock.deleteUserNotification).toHaveBeenCalledWith(52);
    });
    expect(screen.queryByText("Endpoint unavailable")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Clear read" }));

    await waitFor(() => {
      expect(notificationApiMock.clearReadUserNotifications).toHaveBeenCalledTimes(1);
    });
    expect(await screen.findByText("No notifications.")).toBeInTheDocument();
  });

  it("keeps the notifications menu open when delete APIs fail", async () => {
    const user = userEvent.setup();
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    notificationApiMock.fetchUserNotifications.mockResolvedValue({
      items: [
        {
          id: 61,
          type: "endpoint_health",
          severity: "error",
          title: "Endpoint unavailable",
          message: "Endpoint Production is down.",
          subject_type: "endpoint",
          payload: {},
          created_at: "2026-01-11T10:00:00Z",
          read_at: null,
        },
        {
          id: 62,
          type: "identity_link_request",
          severity: "warning",
          title: "Identity request",
          message: "An identity link needs review.",
          subject_type: "identity_request",
          payload: {},
          created_at: "2026-01-11T09:00:00Z",
          read_at: "2026-01-11T09:05:00Z",
        },
      ],
      unread_count: 1,
    });
    notificationApiMock.deleteUserNotification.mockRejectedValue(new Error("delete failed"));
    notificationApiMock.clearReadUserNotifications.mockRejectedValue(new Error("clear failed"));

    renderTopbar(<Topbar userEmail="admin@example.com" />);
    await user.click(screen.getByRole("button", { name: "Notifications" }));
    await screen.findByText("Endpoint unavailable");

    await user.click(screen.getByRole("button", { name: "Delete notification: Endpoint unavailable" }));
    expect(await screen.findByText("Unable to delete notification.")).toBeInTheDocument();
    expect(screen.getByRole("menu", { name: "Notifications" })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Clear read" }));
    expect(await screen.findByText("Unable to clear read notifications.")).toBeInTheDocument();
    expect(screen.getByRole("menu", { name: "Notifications" })).toBeInTheDocument();
    warnSpy.mockRestore();
  });

  it("renders the workspace selector in the topbar when requested", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    renderTopbar(
      <Topbar
        userEmail="admin@example.com"
        section="Browser"
        showWorkspaceSwitcher
        workspaceSwitcher={{
          currentWorkspaceId: "browser",
          currentWorkspaceLabel: "Browser",
          options: [
            { value: "manager", label: "Manager" },
            { value: "browser", label: "Browser" },
          ],
          onChange,
        }}
      />
    );

    const switcher = screen.getByRole("button", { name: "Switch workspace" });
    expect(switcher).toHaveTextContent("Workspace");
    expect(switcher).toHaveTextContent("Browser");
    expect(switcher).toHaveAttribute("aria-haspopup", "listbox");
    expect(switcher).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("button", { name: "Search" })).not.toBeInTheDocument();

    await user.click(switcher);
    const listbox = await screen.findByRole("listbox", { name: "Switch workspace" });
    expect(switcher).toHaveAttribute("aria-expanded", "true");
    expect(switcher).toHaveAttribute("aria-controls", listbox.id);
    await user.click(await screen.findByRole("option", { name: "Manager" }));
    expect(onChange).toHaveBeenCalledWith("manager");
    expect(switcher).toHaveAttribute("aria-expanded", "false");
    expect(switcher).toHaveFocus();
  });

  it("keeps workspace and account controls in the topbar when the sidebar is visible", async () => {
    const originalWidth = window.innerWidth;
    Object.defineProperty(window, "innerWidth", { configurable: true, writable: true, value: 1280 });

    try {
      renderTopbar(
        <Topbar
          userEmail="admin@example.com"
          section="Manager"
          showMobileMenuButton
          showWorkspaceSwitcher
          workspaceSwitcher={{
            currentWorkspaceId: "manager",
            currentWorkspaceLabel: "Manager",
            options: [
              { value: "manager", label: "Manager" },
              { value: "browser", label: "Browser" },
            ],
            onChange: vi.fn(),
          }}
          controlDescriptors={[
            {
              id: "account",
              icon: null,
              selectedLabel: "Lab account",
              priority: 10,
              estimatedIconWidth: 36,
              estimatedLabelWidth: 180,
              renderControl: () => (
                <button type="button" aria-label="Select context account">
                  Account Lab account
                </button>
              ),
            },
          ]}
        />
      );

      await waitFor(() => {
        expect(notificationApiMock.fetchUserNotifications).toHaveBeenCalled();
      });

      const topbar = document.querySelector("[data-topbar]");
      expect(topbar).not.toBeNull();
      expect(within(topbar as HTMLElement).getByRole("button", { name: "Switch workspace" })).toHaveTextContent("Manager");
      expect(within(topbar as HTMLElement).getByRole("button", { name: "Select context account" })).toHaveTextContent(
        "Lab account"
      );
      expect(within(topbar as HTMLElement).queryByRole("button", { name: "Search" })).not.toBeInTheDocument();
    } finally {
      Object.defineProperty(window, "innerWidth", { configurable: true, writable: true, value: originalWidth });
    }
  });

  it.each([
    { availableWidth: 147, modes: ["icon_label", "icon_label"], workspaceMode: "icon_label", inline: false },
    { availableWidth: 148, modes: ["icon", "icon"], workspaceMode: "icon", inline: true },
    { availableWidth: 204, modes: ["icon_label", "icon"], workspaceMode: "icon", inline: true },
    { availableWidth: 264, modes: ["icon_label", "icon"], workspaceMode: "icon", inline: true },
    { availableWidth: 272, modes: ["icon_label", "icon_label"], workspaceMode: "icon", inline: true },
    { availableWidth: 332, modes: ["icon_label", "icon_label"], workspaceMode: "icon_label", inline: true },
  ])("allocates mobile labels in priority order with $availableWidth px available", async ({ availableWidth, modes, workspaceMode, inline }) => {
    const originalMatchMedia = window.matchMedia;
    const measure = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      const width = this.classList.contains("lg:inline-flex") ? 0 : availableWidth;
      return new DOMRect(0, 0, width, 44);
    });
    Object.defineProperty(window, "matchMedia", {
      configurable: true,
      value: vi.fn((query: string) =>
        ({
          matches: query.startsWith("(max-width:"),
          media: query,
          onchange: null,
          addEventListener: () => undefined,
          removeEventListener: () => undefined,
          dispatchEvent: () => false,
        }) as unknown as MediaQueryList,
      ),
    });

    try {
      renderTopbar(
        <Topbar
          userEmail="admin@example.com"
          section="Manager"
          controlDescriptors={(["account", "endpoint"] as const).map((id, index) => ({
            id,
            icon: null,
            selectedLabel: "Lab context",
            priority: index,
            estimatedIconWidth: 36,
            estimatedLabelWidth: 180,
            renderControl: (mode) => <button type="button" aria-label={`Select ${id}`}>{mode}:Lab context</button>,
          }))}
        />,
      );

      await waitFor(() => {
        ["account", "endpoint"].forEach((id, index) => {
          const selector = screen.getByRole("button", { name: `Select ${id}` });
          expect(selector).toHaveTextContent(`${modes[index]}:Lab context`);
          expect(selector.closest(inline ? "[data-topbar]" : ".shell-mobile-context-strip")).not.toBeNull();
        });
        const workspace = screen.getByRole("group", { name: "Workspace · Manager" });
        expect(workspace.querySelector("[data-slot=topbar-static-value]") !== null).toBe(workspaceMode === "icon_label");
      });
    } finally {
      measure.mockRestore();
      Object.defineProperty(window, "matchMedia", {
        configurable: true,
        value: originalMatchMedia,
      });
    }
  });
});

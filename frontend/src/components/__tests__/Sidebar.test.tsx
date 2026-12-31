import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import Sidebar from "../Sidebar";
import { resolveSidebarLinkIconName } from "../sidebarIcons";
import { SIDEBAR_DEFAULT_WIDTH } from "../sidebarSizing";

function LocationProbe() {
  const location = useLocation();
  return <span data-testid="location-probe">{`${location.pathname}${location.search}`}</span>;
}

describe("Sidebar", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  const pendingLink = {
    to: "/admin/identity-security",
    label: "Identity Security",
    badge: "3",
    badgeAriaLabel: "3 pending identity link requests",
    badgeTone: "attention" as const,
  };

  it("renders accessible attention badges in expanded, compact, and mobile navigation", () => {
    const expanded = render(
      <MemoryRouter>
        <Sidebar sections={[{ label: "Identity & Access", links: [pendingLink] }]} />
      </MemoryRouter>
    );
    const expandedBadge = screen.getByLabelText("3 pending identity link requests");
    expect(expandedBadge).toHaveTextContent("3");
    expect(expandedBadge).toHaveClass("bg-primary/15");
    expanded.unmount();

    const compact = render(
      <MemoryRouter>
        <Sidebar compact sections={[{ label: "Identity & Access", links: [pendingLink] }]} />
      </MemoryRouter>
    );
    const compactLink = screen.getByRole("link", {
      name: "Identity Security, 3 pending identity link requests",
    });
    expect(compactLink).toHaveTextContent("3");
    compact.unmount();

    render(
      <MemoryRouter>
        <Sidebar variant="mobile" sections={[{ label: "Identity & Access", links: [pendingLink] }]} />
      </MemoryRouter>
    );
    expect(screen.getByLabelText("3 pending identity link requests")).toHaveTextContent("3");
  });

  it("uses specific icons for admin navigation labels instead of the generic dot", () => {
    const adminLinks = [
      { to: "/admin/cost", label: "Cost", iconName: "cost" },
      { to: "/admin/cost-settings", label: "Cost", iconName: "cost" },
      { to: "/admin/usage-history", label: "Usage History", iconName: "history" },
      { to: "/admin/webhook-settings", label: "Webhooks", iconName: "webhook" },
      { to: "/admin/access-audit", label: "Access audit", iconName: "access-audit" },
      { to: "/admin/audit", label: "Audit trail", iconName: "audit" },
      { to: "/admin/s3-connections", label: "S3 Connections", iconName: "connection" },
      { to: "/admin/storage-endpoints", label: "S3 Endpoints", iconName: "endpoint" },
      { to: "/admin/endpoint-status", label: "Endpoint Status", iconName: "status" },
      { to: "/admin/portal-settings", label: "Portal", iconName: "portal" },
      { to: "/admin/key-rotation", label: "Key Rotation", iconName: "key" },
    ] as const;

    adminLinks.forEach((link) => {
      expect(resolveSidebarLinkIconName(link)).toBe(link.iconName);
      expect(resolveSidebarLinkIconName(link)).not.toBe("dot");
    });
  });

  it("honors explicit icon names for links whose labels are otherwise ambiguous", () => {
    expect(
      resolveSidebarLinkIconName({
        to: "/manager/feature-rules",
        label: "Feature rules",
        iconName: "rules",
      })
    ).toBe("rules");
    expect(
      resolveSidebarLinkIconName({
        to: "/manager/migrations",
        label: "Migration",
        iconName: "migration",
      })
    ).toBe("migration");
  });

  it("resolves the organizations entry to the dedicated icon in any locale", () => {
    expect(resolveSidebarLinkIconName({ to: "/admin/organizations", label: "Organizations" })).toBe("organization");
    expect(resolveSidebarLinkIconName({ to: "/admin/organizations", label: "Organisations" })).toBe("organization");
  });

  it("uses disabledHint as title for disabled links", () => {
    render(
      <MemoryRouter>
        <Sidebar
          sections={[
            {
              label: "Data",
              links: [
                {
                  to: "/ceph-admin/browser",
                  label: "Browser",
                  disabled: true,
                  disabledHint: "Open the bucket from the Buckets list.",
                },
              ],
            },
          ]}
        />
      </MemoryRouter>
    );

    const disabledLink = screen.getByTitle("Open the bucket from the Buckets list.");
    expect(disabledLink).toHaveAttribute("aria-disabled", "true");
  });

  it("uses a generic fallback hint when disabledHint is not provided", () => {
    render(
      <MemoryRouter>
        <Sidebar
          sections={[
            {
              label: "Overview",
              links: [{ to: "/manager/metrics", label: "Metrics", disabled: true }],
            },
          ]}
        />
      </MemoryRouter>
    );

    expect(screen.getByTitle("Unavailable in current context.")).toBeInTheDocument();
  });

  it("shows disabled hints in a compact hover tooltip", () => {
    render(
      <MemoryRouter>
        <Sidebar
          compact
          sections={[
            {
              label: "Data",
              links: [
                {
                  to: "/ceph-admin/browser",
                  label: "Browser",
                  disabled: true,
                  disabledHint: "Open the bucket from the Buckets list.",
                },
              ],
            },
          ]}
        />
      </MemoryRouter>
    );

    const disabledLink = screen.getByLabelText("Browser");
    expect(disabledLink).toHaveAttribute("aria-disabled", "true");
    fireEvent.mouseEnter(disabledLink.parentElement!);
    expect(screen.getByRole("tooltip")).toHaveTextContent("Open the bucket from the Buckets list.");
  });

  it("shows the generic compact fallback hint when disabledHint is missing", () => {
    render(
      <MemoryRouter>
        <Sidebar
          compact
          sections={[
            {
              label: "Overview",
              links: [{ to: "/manager/metrics", label: "Metrics", disabled: true }],
            },
          ]}
        />
      </MemoryRouter>
    );

    const disabledLink = screen.getByLabelText("Metrics");
    fireEvent.mouseEnter(disabledLink.parentElement!);
    expect(screen.getByRole("tooltip")).toHaveTextContent("Unavailable in current context.");
  });

  it("renders a fixed desktop sidebar without a resize separator", () => {
    const { container } = render(
      <MemoryRouter>
        <Sidebar
          sections={[
            {
              label: "Overview",
              links: [{ to: "/manager/metrics", label: "Metrics" }],
            },
          ]}
        />
      </MemoryRouter>
    );

    const sidebar = container.querySelector('[data-sidebar-variant="desktop"]') as HTMLElement;
    expect(sidebar).toHaveStyle({ width: `${SIDEBAR_DEFAULT_WIDTH}px` });
    expect(screen.getByText("BucketReef")).toBeInTheDocument();
    expect(sidebar.firstElementChild?.querySelector("img")).toHaveAttribute(
      "src",
      "/brand/bucketreef-mark-256.png",
    );
    expect(screen.getByRole("link", { name: "Profile" })).toHaveAttribute("href", "/");
    expect(screen.queryByRole("button", { name: /collapse sidebar|expand sidebar/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("separator", { name: "Resize sidebar" })).not.toBeInTheDocument();
  });

  it("renders the collapse control when a collapse handler is provided", () => {
    const onCollapseToggle = vi.fn();
    const { container } = render(
      <MemoryRouter>
        <Sidebar
          onCollapseToggle={onCollapseToggle}
          sections={[
            {
              label: "Overview",
              links: [{ to: "/manager/metrics", label: "Metrics" }],
            },
          ]}
        />
      </MemoryRouter>
    );

    const sidebar = container.querySelector('[data-sidebar-variant="desktop"]');
    const collapseButton = screen.getByRole("button", { name: "Collapse sidebar" });
    expect(screen.getByRole("navigation", { name: "BucketReef navigation" })).toHaveClass("pb-3");
    expect(sidebar?.firstElementChild).toContainElement(collapseButton);
    expect(sidebar?.lastElementChild).toContainElement(screen.getByRole("link", { name: "Profile" }));
    fireEvent.click(collapseButton);
    expect(onCollapseToggle).toHaveBeenCalledTimes(1);
  });

  it("turns the compact brand control into the sidebar expander", () => {
    const onCollapseToggle = vi.fn();
    const { container } = render(
      <MemoryRouter>
        <Sidebar
          compact
          onCollapseToggle={onCollapseToggle}
          sections={[{ label: "Overview", links: [{ to: "/manager/metrics", label: "Metrics" }] }]}
        />
      </MemoryRouter>
    );

    const expandButton = screen.getByRole("button", { name: "Expand sidebar" });
    expect(expandButton).toHaveAttribute("title", "Expand sidebar");
    expect(expandButton.querySelector("img")).toHaveAttribute("src", "/brand/bucketreef-mark-256.png");
    expect(expandButton.querySelector('svg[aria-hidden="true"]')).toHaveClass("shell-sidebar-hover-icon");
    expect(expandButton).not.toHaveClass("bg-primary");
    expect(screen.getByRole("navigation", { name: "BucketReef navigation" })).toHaveClass(
      "shell-sidebar-scroll-compact",
    );
    expect(screen.getByRole("link", { name: "Metrics" }).closest("section")).toHaveClass(
      "shell-sidebar-compact-rail",
    );
    expect(screen.getByRole("link", { name: "Metrics" })).toHaveClass("h-8");
    expect(container.querySelector('[data-sidebar-variant="desktop"]')?.firstElementChild).toContainElement(expandButton);
    fireEvent.click(expandButton);
    expect(onCollapseToggle).toHaveBeenCalledTimes(1);
  });

  it("uses compact dividers only between navigation sections", () => {
    const { container } = render(
      <MemoryRouter>
        <Sidebar
          compact
          sections={[
            { links: [{ to: "/manager", label: "Dashboard", end: true }] },
            { label: "Storage", links: [{ to: "/manager/buckets", label: "Buckets" }] },
            { label: "Monitoring", links: [{ to: "/manager/metrics", label: "Metrics" }] },
          ]}
        />
      </MemoryRouter>
    );

    const sections = container.querySelectorAll("nav section");
    expect(sections).toHaveLength(3);
    expect(sections[0]?.querySelector(".shell-sidebar-compact-divider")).toBeNull();
    expect(container.querySelectorAll(".shell-sidebar-compact-divider")).toHaveLength(2);
  });

  it("keeps shared chrome and collapse controls around a custom body", () => {
    const onCollapseToggle = vi.fn();
    const onNavigate = vi.fn();
    render(
      <MemoryRouter>
        <Sidebar
          onCollapseToggle={onCollapseToggle}
          onNavigate={onNavigate}
          renderSidebarBody={({ compact, variant, closeMobile }) => (
            <button type="button" onClick={closeMobile}>
              {variant} {compact ? "compact" : "expanded"} browser body
            </button>
          )}
          sections={[
            {
              label: "Overview",
              links: [{ to: "/manager/metrics", label: "Metrics" }],
            },
          ]}
        />
      </MemoryRouter>
    );

    expect(screen.getByText("BucketReef")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "desktop expanded browser body" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("navigation")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Metrics" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Profile" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "desktop expanded browser body" }));
    expect(onNavigate).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Collapse sidebar" }));
    expect(onCollapseToggle).toHaveBeenCalledTimes(1);
  });

  it("renders the brand header but keeps workspace selectors out of the sidebar", () => {
    render(
      <MemoryRouter>
        <Sidebar
          title="MANAGER"
          sections={[
            {
              label: "Overview",
              links: [{ to: "/manager/metrics", label: "Metrics" }],
            },
          ]}
        />
      </MemoryRouter>
    );

    expect(screen.getByText("BucketReef")).toBeInTheDocument();
    expect(screen.queryByText("Workspace")).not.toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "MANAGER navigation" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Switch workspace" })).not.toBeInTheDocument();
  });

  it("renders untitled navigation sections without inventing a section heading", () => {
    render(
      <MemoryRouter>
        <Sidebar
          title="PORTAL"
          sections={[
            {
              links: [{ to: "/portal", label: "Dashboard", end: true }],
            },
            {
              label: "Management",
              links: [{ to: "/portal/settings", label: "Settings" }],
            },
          ]}
        />
      </MemoryRouter>
    );

    const nav = screen.getByRole("navigation", { name: "PORTAL navigation" });
    expect(within(nav).getByRole("link", { name: "Dashboard" })).toBeInTheDocument();
    expect(within(nav).getByText("Management")).toBeInTheDocument();
    expect(within(nav).queryByText("Navigation")).not.toBeInTheDocument();
  });

  it("keeps compact links labeled and exposes a focus tooltip", () => {
    render(
      <MemoryRouter>
        <Sidebar
          compact
          sections={[
            {
              label: "Data",
              links: [{ to: "/browser", label: "Browser" }],
            },
          ]}
        />
      </MemoryRouter>
    );

    const browserLink = screen.getByLabelText("Browser");
    expect(browserLink).toHaveAttribute("href", "/browser");
    fireEvent.focus(browserLink);
    expect(screen.getByRole("tooltip")).toHaveTextContent("Browser");
  });

  it("renders footer content below navigation on desktop", () => {
    const { container } = render(
      <MemoryRouter>
        <Sidebar
          sections={[
            {
              label: "Overview",
              links: [{ to: "/portal", label: "Dashboard" }],
            },
          ]}
          footer={<div>Portal account footer</div>}
        />
      </MemoryRouter>
    );

    const sidebar = container.querySelector('[data-sidebar-variant="desktop"]') as HTMLElement;
    expect(sidebar).not.toBeNull();
    const nav = screen.getByRole("navigation", { name: "BucketReef navigation" });
    const footer = screen.getByText("Portal account footer");
    const profile = screen.getByRole("link", { name: "Profile" });
    expect(nav.compareDocumentPosition(footer) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(footer.compareDocumentPosition(profile) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(sidebar.lastElementChild).toContainElement(profile);
  });

  it("renders footer content in the mobile sidebar variant", () => {
    render(
      <MemoryRouter>
        <Sidebar
          variant="mobile"
          sections={[
            {
              label: "Overview",
              links: [{ to: "/portal", label: "Dashboard" }],
            },
          ]}
          footer={<div>Mobile portal account footer</div>}
        />
      </MemoryRouter>
    );

    expect(screen.getByText("Mobile portal account footer")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Profile" })).toBeInTheDocument();
  });

  it("marks the fixed profile action active and keeps it accessible when compact", () => {
    render(
      <MemoryRouter initialEntries={["/manager/profile"]}>
        <Sidebar compact sections={[{ label: "Overview", links: [{ to: "/portal", label: "Dashboard" }] }]} />
      </MemoryRouter>
    );

    const profileLink = screen.getByRole("link", { name: "Profile" });
    expect(profileLink).toHaveClass("shell-sidebar-item-active");
    expect(profileLink).toHaveClass("mx-auto", "w-8");
    fireEvent.focus(profileLink);
    expect(screen.getByRole("tooltip")).toHaveTextContent("Profile");
  });

  it("keeps profile navigation inside the current workspace", () => {
    render(
      <MemoryRouter initialEntries={["/manager/buckets"]}>
        <Sidebar sections={[{ label: "Overview", links: [{ to: "/manager", label: "Dashboard" }] }]} />
      </MemoryRouter>
    );

    expect(screen.getByRole("link", { name: "Profile" })).toHaveAttribute("href", "/manager/profile");
  });

  it("opens a collapsed section when parent navigation marks it expanded", () => {
    const { rerender } = render(
      <MemoryRouter>
        <Sidebar
          sections={[
            {
              id: "settings",
              label: "Settings",
              collapsed: true,
              collapsible: true,
              links: [{ to: "/admin/general-settings", label: "General" }],
            },
          ]}
        />
      </MemoryRouter>
    );

    expect(screen.queryByRole("link", { name: "General" })).not.toBeInTheDocument();

    rerender(
      <MemoryRouter>
        <Sidebar
          sections={[
            {
              id: "settings",
              label: "Settings",
              collapsed: false,
              collapsible: true,
              links: [{ to: "/admin/general-settings", label: "General" }],
            },
          ]}
        />
      </MemoryRouter>
    );

    expect(screen.getByRole("link", { name: "General" })).toHaveAttribute("href", "/admin/general-settings");
  });

  it("visually groups links inside an expanded collapsible section", () => {
    render(
      <MemoryRouter initialEntries={["/admin"]}>
        <Sidebar
          sections={[
            {
              id: "settings",
              label: "Settings",
              collapsible: true,
              links: [{ to: "/admin/general-settings", label: "General" }],
            },
          ]}
        />
      </MemoryRouter>
    );

    const settingsToggle = screen.getByRole("button", { name: "Settings" });
    const settingsSection = settingsToggle.closest("section");
    const submenu = settingsSection?.querySelector("ul");

    expect(settingsToggle).toHaveAttribute("aria-expanded", "true");
    expect(settingsToggle).toHaveClass("shell-sidebar-section-toggle", "h-7", "rounded-lg");
    expect(submenu).toHaveClass("shell-sidebar-submenu");

    fireEvent.click(settingsToggle);
    expect(settingsToggle).toHaveAttribute("aria-expanded", "false");
    expect(settingsSection?.querySelector("ul")).toBeNull();
  });

  it("persists collapsible section state for the workspace sidebar", () => {
    const sections = [
      {
        id: "settings",
        label: "Paramètres",
        collapsible: true,
        links: [{ to: "/admin/general-settings", label: "General" }],
      },
    ];
    const firstRender = render(
      <MemoryRouter initialEntries={["/admin"]}>
        <Sidebar title="ADMINISTRATION" sections={sections} />
      </MemoryRouter>
    );

    fireEvent.click(screen.getByRole("button", { name: "Paramètres" }));
    expect(screen.queryByRole("link", { name: "General" })).not.toBeInTheDocument();
    expect(window.localStorage.getItem("shell:sidebar-sections:v1:admin")).toContain('"settings":true');
    firstRender.unmount();

    render(
      <MemoryRouter initialEntries={["/admin"]}>
        <Sidebar
          title="ADMIN"
          sections={sections.map((section) => ({ ...section, label: "Settings" }))}
        />
      </MemoryRouter>
    );
    expect(screen.queryByRole("link", { name: "General" })).not.toBeInTheDocument();
  });

  it("ignores legacy label-based persisted section state", () => {
    window.localStorage.setItem(
      "shell:sidebar-sections:v1:admin",
      JSON.stringify({ Paramètres: true }),
    );

    render(
      <MemoryRouter initialEntries={["/admin"]}>
        <Sidebar
          title="ADMIN"
          sections={[
            {
              id: "settings",
              label: "Paramètres",
              collapsible: true,
              links: [{ to: "/admin/general-settings", label: "General" }],
            },
          ]}
        />
      </MemoryRouter>
    );

    expect(screen.getByRole("link", { name: "General" })).toBeInTheDocument();
  });

  it("does not infer collapsibility from a Settings label", () => {
    render(
      <MemoryRouter initialEntries={["/admin"]}>
        <Sidebar
          title="ADMIN"
          sections={[
            {
              id: "settings",
              label: "Settings",
              collapsed: true,
              links: [{ to: "/admin/general-settings", label: "General" }],
            },
          ]}
        />
      </MemoryRouter>
    );

    expect(screen.queryByRole("button", { name: "Settings" })).not.toBeInTheDocument();
    expect(screen.getByText("Settings")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "General" })).toBeInTheDocument();
  });

  it("keeps the active route section open even when it was persisted as collapsed", () => {
    window.localStorage.setItem(
      "shell:sidebar-sections:v1:admin",
      JSON.stringify({ settings: true }),
    );

    render(
      <MemoryRouter initialEntries={["/admin/general-settings"]}>
        <Sidebar
          title="ADMIN"
          sections={[
            {
              id: "settings",
              label: "Paramètres",
              collapsible: true,
              links: [{ to: "/admin/general-settings", label: "General" }],
            },
          ]}
        />
      </MemoryRouter>
    );

    expect(screen.getByRole("link", { name: "General" })).toBeInTheDocument();
  });

  it("allows the active route section to be manually collapsed and reopened", () => {
    window.localStorage.setItem(
      "shell:sidebar-sections:v1:admin",
      JSON.stringify({ settings: true }),
    );

    render(
      <MemoryRouter initialEntries={["/admin/general-settings"]}>
        <Sidebar
          title="ADMIN"
          sections={[
            {
              id: "settings",
              label: "Settings",
              collapsible: true,
              links: [{ to: "/admin/general-settings", label: "General" }],
            },
          ]}
        />
      </MemoryRouter>
    );

    const settingsToggle = screen.getByRole("button", { name: "Settings" });
    expect(screen.getByRole("link", { name: "General" })).toBeInTheDocument();

    fireEvent.click(settingsToggle);
    expect(screen.queryByRole("link", { name: "General" })).not.toBeInTheDocument();
    expect(window.localStorage.getItem("shell:sidebar-sections:v1:admin")).toContain('"settings":true');

    fireEvent.click(settingsToggle);
    expect(screen.getByRole("link", { name: "General" })).toBeInTheDocument();
    expect(window.localStorage.getItem("shell:sidebar-sections:v1:admin")).toContain('"settings":false');
  });

  it("scrolls the active desktop navigation link into view", () => {
    const scrollIntoView = vi.fn();
    Object.defineProperty(HTMLElement.prototype, "scrollIntoView", {
      configurable: true,
      value: scrollIntoView,
    });

    render(
      <MemoryRouter initialEntries={["/admin/general-settings"]}>
        <Sidebar
          sections={[
            {
              id: "settings",
              label: "Settings",
              collapsed: false,
              collapsible: true,
              links: [{ to: "/admin/general-settings", label: "General" }],
            },
          ]}
        />
      </MemoryRouter>
    );

    expect(scrollIntoView).toHaveBeenCalledWith({ block: "nearest" });
  });

  it("does not scroll the active link when expanding another section", () => {
    const scrollIntoView = vi.fn();
    Object.defineProperty(HTMLElement.prototype, "scrollIntoView", {
      configurable: true,
      value: scrollIntoView,
    });

    render(
      <MemoryRouter initialEntries={["/admin"]}>
        <Sidebar
          sections={[
            {
              links: [{ to: "/admin", label: "Dashboard", end: true }],
            },
            {
              id: "settings",
              label: "Settings",
              collapsed: true,
              collapsible: true,
              links: [{ to: "/admin/general-settings", label: "General" }],
            },
          ]}
        />
      </MemoryRouter>
    );

    expect(scrollIntoView).toHaveBeenCalledWith({ block: "nearest" });
    scrollIntoView.mockClear();

    fireEvent.click(screen.getByRole("button", { name: "Settings" }));

    expect(screen.getByRole("link", { name: "General" })).toBeInTheDocument();
    expect(scrollIntoView).not.toHaveBeenCalled();
  });

  it("keeps the active desktop navigation link in view when compact", () => {
    const scrollIntoView = vi.fn();
    Object.defineProperty(HTMLElement.prototype, "scrollIntoView", {
      configurable: true,
      value: scrollIntoView,
    });

    render(
      <MemoryRouter initialEntries={["/admin/general-settings"]}>
        <Sidebar
          compact
          sections={[
            {
              id: "settings",
              label: "Settings",
              collapsed: false,
              collapsible: true,
              links: [{ to: "/admin/general-settings", label: "General" }],
            },
          ]}
        />
      </MemoryRouter>
    );

    expect(scrollIntoView).toHaveBeenCalledWith({ block: "nearest" });
  });

  it("reports same-path navigation clicks without re-navigating", () => {
    const onNavigate = vi.fn();
    const onSamePathNavigate = vi.fn();
    render(
      <MemoryRouter initialEntries={["/admin/users"]}>
        <LocationProbe />
        <Sidebar
          sections={[
            {
              label: "Identity & Access",
              links: [
                { to: "/admin/users", label: "UI Users" },
                { to: "/admin/groups", label: "UI Groups" },
              ],
            },
          ]}
          onNavigate={onNavigate}
          onSamePathNavigate={onSamePathNavigate}
        />
      </MemoryRouter>
    );

    fireEvent.click(screen.getByRole("link", { name: "UI Users" }));
    expect(onNavigate).toHaveBeenCalledTimes(1);
    expect(onSamePathNavigate).toHaveBeenCalledTimes(1);
    expect(onSamePathNavigate).toHaveBeenCalledWith("/admin/users");
    expect(screen.getByTestId("location-probe")).toHaveTextContent("/admin/users");

    fireEvent.click(screen.getByRole("link", { name: "UI Groups" }));
    expect(onNavigate).toHaveBeenCalledTimes(2);
    expect(onSamePathNavigate).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("location-probe")).toHaveTextContent("/admin/groups");
  });

  it("hands the same-path destination to the shell without rewriting the URL", () => {
    const onSamePathNavigate = vi.fn();
    const replaceState = vi.spyOn(window.history, "replaceState");
    render(
      <MemoryRouter initialEntries={["/admin/users?edit=2"]}>
        <LocationProbe />
        <Sidebar
          sections={[{ links: [{ to: "/admin/users", label: "UI Users" }] }]}
          onSamePathNavigate={onSamePathNavigate}
        />
      </MemoryRouter>
    );

    fireEvent.click(screen.getByRole("link", { name: "UI Users" }));
    expect(onSamePathNavigate).toHaveBeenCalledTimes(1);
    expect(onSamePathNavigate).toHaveBeenCalledWith("/admin/users");
    // The shell owns the address bar: until the reset is accepted the current
    // URL and the router location stay untouched.
    expect(screen.getByTestId("location-probe")).toHaveTextContent("/admin/users?edit=2");
    expect(replaceState).not.toHaveBeenCalled();
    replaceState.mockRestore();
  });

  it("hands the same-path destination to the shell from the mobile navigation", () => {
    const onSamePathNavigate = vi.fn();
    render(
      <MemoryRouter initialEntries={["/admin/users?edit=2"]}>
        <LocationProbe />
        <Sidebar
          variant="mobile"
          sections={[{ links: [{ to: "/admin/users", label: "UI Users" }] }]}
          onSamePathNavigate={onSamePathNavigate}
        />
      </MemoryRouter>
    );

    fireEvent.click(screen.getByRole("link", { name: "UI Users" }));
    expect(onSamePathNavigate).toHaveBeenCalledTimes(1);
    expect(onSamePathNavigate).toHaveBeenCalledWith("/admin/users");
    expect(screen.getByTestId("location-probe")).toHaveTextContent("/admin/users?edit=2");
  });

  it("ignores modified same-path navigation clicks", () => {
    const onSamePathNavigate = vi.fn();
    render(
      <MemoryRouter initialEntries={["/admin/users"]}>
        <Sidebar
          sections={[{ links: [{ to: "/admin/users", label: "UI Users" }] }]}
          onSamePathNavigate={onSamePathNavigate}
        />
      </MemoryRouter>
    );

    const usersLink = screen.getByRole("link", { name: "UI Users" });
    fireEvent.click(usersLink, { metaKey: true });
    fireEvent.click(usersLink, { ctrlKey: true });
    fireEvent.click(usersLink, { shiftKey: true });
    expect(onSamePathNavigate).not.toHaveBeenCalled();
  });

  it("reports same-path clicks on the profile link", () => {
    const onSamePathNavigate = vi.fn();
    render(
      <MemoryRouter initialEntries={["/admin/profile"]}>
        <Sidebar
          sections={[{ links: [{ to: "/admin", label: "Dashboard", end: true }] }]}
          onSamePathNavigate={onSamePathNavigate}
        />
      </MemoryRouter>
    );

    fireEvent.click(screen.getByRole("link", { name: "Profile" }));
    expect(onSamePathNavigate).toHaveBeenCalledTimes(1);
    expect(onSamePathNavigate).toHaveBeenCalledWith("/admin/profile");
  });
});

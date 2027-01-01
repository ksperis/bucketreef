import { fireEvent, render, screen, within } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useState } from "react";

import Layout from "../Layout";
import PageHeader from "../PageHeader";
import { useUnsavedChangesGuard } from "../useUnsavedChangesGuard";
import { SIDEBAR_COMPACT_WIDTH, SIDEBAR_DEFAULT_WIDTH } from "../sidebarSizing";
import { CLIENT_STORAGE_KEYS } from "../../utils/clientStorage";

const mocks = vi.hoisted(() => ({
  documentationBaseUrl: "https://docs.bucketreef.ksperis.com",
  singleWorkspaceLabel: null as string | null,
  workspaceSwitcherModel: null as {
    currentWorkspaceId: string;
    currentWorkspaceLabel: string;
    options: Array<{ value: string; label: string }>;
    onChange: (next: string) => void;
  } | null,
}));

vi.mock("../GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({
    generalSettings: { documentation_base_url: mocks.documentationBaseUrl },
  }),
}));

vi.mock("../../api/auth", () => ({
  logout: vi.fn(() => Promise.resolve()),
}));

vi.mock("../EnvironmentSwitcher", () => ({
  useWorkspaceNavigation: () => ({
    switcher: mocks.workspaceSwitcherModel,
    singleWorkspaceLabel: mocks.singleWorkspaceLabel,
  }),
}));

vi.mock("../Header", () => ({
  default: ({ title }: { title: string }) => <div data-testid="layout-header">{title}</div>,
}));

vi.mock("../Topbar", () => ({
  default: ({
    mobileMenuOpen,
    onMobileMenuToggle,
    showMobileMenuButton,
    showWorkspaceSwitcher,
    contextAction,
  }: {
    mobileMenuOpen: boolean;
    onMobileMenuToggle: () => void;
    showMobileMenuButton?: boolean;
    showWorkspaceSwitcher?: boolean;
    contextAction?: React.ReactNode;
  }) => (
    <div data-testid="layout-topbar" data-show-workspace-switcher={String(showWorkspaceSwitcher)}>
      {showMobileMenuButton ? (
        <button type="button" aria-label={mobileMenuOpen ? "Close navigation" : "Open navigation"} onClick={onMobileMenuToggle}>
          Menu
        </button>
      ) : null}
      {contextAction}
    </div>
  ),
}));

function renderLayout() {
  return render(
    <MemoryRouter initialEntries={["/"]}>
      <Routes>
        <Route
          element={
            <Layout
              headerTitle="Manager"
              sidebarTitle="MANAGER"
              sidebarAction={<button type="button">Quick action</button>}
              navSections={[
                {
                  label: "Overview",
                  links: [
                    { to: "/", label: "Dashboard", end: true },
                    { to: "/metrics", label: "Metrics" },
                  ],
                },
              ]}
            />
          }
        >
          <Route index element={<div>Dashboard content</div>} />
          <Route path="metrics" element={<div>Metrics content</div>} />
        </Route>
      </Routes>
    </MemoryRouter>
  );
}

function getDesktopSidebar(container: HTMLElement) {
  const element = container.querySelector('[data-sidebar-variant="desktop"]');
  expect(element).not.toBeNull();
  return element as HTMLElement;
}

function getMobileSidebar(container: HTMLElement) {
  const element = container.querySelector('[data-sidebar-variant="mobile"]');
  expect(element).not.toBeNull();
  return element as HTMLElement;
}

function renderWorkspaceLayout(pathname: string) {
  return render(
    <MemoryRouter initialEntries={[pathname]}>
      <Routes>
        <Route
          path="*"
          element={
            <Layout headerTitle="Workspace" hideHeader>
              <div>Workspace content</div>
            </Layout>
          }
        />
      </Routes>
    </MemoryRouter>,
  );
}

describe("Layout", () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    mocks.documentationBaseUrl = "https://docs.bucketreef.ksperis.com";
    mocks.singleWorkspaceLabel = null;
    mocks.workspaceSwitcherModel = null;
  });

  it("renders the desktop sidebar at the fixed expanded width", () => {
    const { container } = renderLayout();
    const desktopSidebar = getDesktopSidebar(container);

    expect(desktopSidebar).toHaveStyle({ width: `${SIDEBAR_DEFAULT_WIDTH}px` });
    expect(within(desktopSidebar).queryByRole("separator", { name: "Resize sidebar" })).not.toBeInTheDocument();
  });

  it("uses the dynamic viewport height for the shared workspace shell", () => {
    const { container } = renderLayout();

    expect(container.firstElementChild).toHaveClass("h-[100dvh]");
  });

  it("exposes documentation for the active workspace context", () => {
    renderWorkspaceLayout("/manager/browser");

    const documentationLink = screen.getByRole("link", { name: "Open workspace documentation" });

    expect(documentationLink).toHaveAttribute(
      "href",
      "https://docs.bucketreef.ksperis.com/manager/en/browser/object-operations/",
    );
    expect(documentationLink).toHaveClass("hidden", "md:inline-flex");
  });

  it("uses the configured documentation base URL", () => {
    mocks.documentationBaseUrl = "https://docs.example.com/bucketreef";
    renderWorkspaceLayout("/manager/browser");

    expect(screen.getByRole("link", { name: "Open workspace documentation" })).toHaveAttribute(
      "href",
      "https://docs.example.com/bucketreef/manager/en/browser/object-operations/",
    );
  });

  it("hides workspace documentation when the base URL is empty", () => {
    mocks.documentationBaseUrl = "";
    renderWorkspaceLayout("/manager/browser");

    expect(screen.queryByRole("link", { name: "Open workspace documentation" })).not.toBeInTheDocument();
  });

  it("lets route content shrink so wide inner lists can scroll horizontally", () => {
    const { container } = renderLayout();
    const main = container.querySelector("main");
    const outletWrapper = screen.getByText("Dashboard content").parentElement;

    expect(main).toHaveClass("min-w-0");
    expect(outletWrapper).toHaveClass("min-w-0");
  });

  it("keeps a slightly wider page gutter on standard workspaces", () => {
    const { container } = renderLayout();
    const main = container.querySelector("main");

    expect(main).toHaveClass("px-4", "sm:px-8");
  });

  it("collapses and expands the desktop sidebar", () => {
    const { container } = renderLayout();
    const desktopSidebar = getDesktopSidebar(container);

    fireEvent.click(within(desktopSidebar).getByRole("button", { name: "Collapse sidebar" }));
    expect(desktopSidebar).toHaveStyle({ width: `${SIDEBAR_COMPACT_WIDTH}px` });
    expect(within(desktopSidebar).queryByText("Quick action")).not.toBeInTheDocument();

    fireEvent.click(within(desktopSidebar).getByRole("button", { name: "Expand sidebar" }));
    expect(desktopSidebar).toHaveStyle({ width: `${SIDEBAR_DEFAULT_WIDTH}px` });
    expect(within(desktopSidebar).getByText("Quick action")).toBeInTheDocument();
  });

  it("persists the desktop sidebar compact preference", () => {
    const firstRender = renderLayout();
    const firstSidebar = getDesktopSidebar(firstRender.container);

    fireEvent.click(within(firstSidebar).getByRole("button", { name: "Collapse sidebar" }));
    expect(window.localStorage.getItem(CLIENT_STORAGE_KEYS.sidebarCompact)).toBe("1");
    firstRender.unmount();

    const secondRender = renderLayout();
    const secondSidebar = getDesktopSidebar(secondRender.container);
    expect(secondSidebar).toHaveStyle({ width: `${SIDEBAR_COMPACT_WIDTH}px` });

    fireEvent.click(within(secondSidebar).getByRole("button", { name: "Expand sidebar" }));
    expect(window.localStorage.getItem(CLIENT_STORAGE_KEYS.sidebarCompact)).toBe("0");
  });

  it("uses shared sidebar chrome for a custom workspace body on desktop and mobile", () => {
    const { container } = render(
      <MemoryRouter initialEntries={["/browser"]}>
        <Routes>
          <Route
            path="/browser"
            element={
              <Layout
                headerTitle="Browser"
                sidebarTitle="Browser"
                renderSidebarBody={({ compact, variant, closeMobile }) => (
                  <button type="button" onClick={closeMobile}>
                    {variant} {compact ? "compact" : "expanded"} browser body
                  </button>
                )}
              >
                <div>Browser content</div>
              </Layout>
            }
          />
        </Routes>
      </MemoryRouter>
    );

    const desktopSidebar = getDesktopSidebar(container);
    expect(within(desktopSidebar).getByText("BucketReef")).toBeInTheDocument();
    expect(
      within(desktopSidebar).getByRole("button", {
        name: "desktop expanded browser body",
      }),
    ).toBeInTheDocument();
    expect(within(desktopSidebar).queryByRole("navigation")).not.toBeInTheDocument();

    fireEvent.click(within(desktopSidebar).getByRole("button", { name: "Collapse sidebar" }));
    expect(
      within(desktopSidebar).getByRole("button", {
        name: "desktop compact browser body",
      }),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Open navigation" }));
    const mobileSidebar = getMobileSidebar(container);
    expect(within(mobileSidebar).getByText("BucketReef")).toBeInTheDocument();
    fireEvent.click(
      within(mobileSidebar).getByRole("button", {
        name: "mobile expanded browser body",
      }),
    );
    expect(container.querySelector('[data-sidebar-variant="mobile"]')).not.toBeInTheDocument();
  });

  it("uses modal drawer semantics for mobile navigation", () => {
    const { container } = renderLayout();
    const opener = screen.getByRole("button", { name: "Open navigation" });
    opener.focus();
    fireEvent.click(opener);

    const drawer = screen.getByRole("dialog", { name: "MANAGER" });
    const mobileSidebar = getMobileSidebar(container);
    expect(drawer).toHaveAttribute("aria-modal", "true");
    expect(drawer).toHaveClass("w-[16rem]", "max-w-[86vw]", "left-0", "border-r");
    expect(within(mobileSidebar).queryByRole("separator", { name: "Resize sidebar" })).not.toBeInTheDocument();
    expect(document.body.style.overflow).toBe("hidden");
    expect(within(mobileSidebar).getByRole("button", { name: "Quick action" })).toHaveFocus();

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "MANAGER" })).not.toBeInTheDocument();
    expect(document.body.style.overflow).toBe("");
    expect(opener).toHaveFocus();
  });

  it("shows a single workspace under the brand in expanded desktop and mobile navigation", () => {
    mocks.singleWorkspaceLabel = "Manager";
    const { container } = renderLayout();
    const desktopSidebar = getDesktopSidebar(container);
    const desktopBrand = within(desktopSidebar).getByText("BucketReef");

    expect(desktopBrand.nextElementSibling).toHaveTextContent("Manager");
    expect(screen.getByTestId("layout-topbar")).toHaveAttribute("data-show-workspace-switcher", "false");

    fireEvent.click(within(desktopSidebar).getByRole("button", { name: "Collapse sidebar" }));
    expect(within(desktopSidebar).queryByText("Manager")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Open navigation" }));
    const mobileBrand = within(getMobileSidebar(container)).getByText("BucketReef");
    expect(mobileBrand.nextElementSibling).toHaveTextContent("Manager");
  });

  it("keeps the workspace switcher in the topbar when the sidebar is visible", () => {
    const onWorkspaceChange = vi.fn();
    mocks.workspaceSwitcherModel = {
      currentWorkspaceId: "manager",
      currentWorkspaceLabel: "Manager",
      options: [
        { value: "manager", label: "Manager" },
        { value: "portal", label: "Portal" },
      ],
      onChange: onWorkspaceChange,
    };

    const { container } = renderLayout();
    const desktopSidebar = getDesktopSidebar(container);

    expect(screen.getByTestId("layout-topbar")).toHaveAttribute("data-show-workspace-switcher", "true");
    expect(within(desktopSidebar).queryByText("Manager")).not.toBeInTheDocument();
    expect(within(desktopSidebar).queryByRole("button", { name: "Switch workspace" })).not.toBeInTheDocument();
  });

  it("keeps the workspace switcher in the topbar when the sidebar is hidden", () => {
    mocks.workspaceSwitcherModel = {
      currentWorkspaceId: "browser",
      currentWorkspaceLabel: "Browser",
      options: [
        { value: "manager", label: "Manager" },
        { value: "browser", label: "Browser" },
      ],
      onChange: vi.fn(),
    };

    const { container } = render(
      <MemoryRouter initialEntries={["/browser"]}>
        <Routes>
          <Route path="/browser" element={<Layout headerTitle="Browser" hideHeader hideSidebar />}>
            <Route index element={<div>Browser content</div>} />
          </Route>
        </Routes>
      </MemoryRouter>
    );

    expect(container.querySelector('[data-sidebar-variant="desktop"]')).not.toBeInTheDocument();
    expect(screen.getByTestId("layout-topbar")).toHaveAttribute("data-show-workspace-switcher", "true");
    expect(screen.getByText("Browser content")).toBeInTheDocument();
  });

  function renderMetricsWorkspace(content: React.ReactNode) {
    return render(
      <MemoryRouter initialEntries={["/metrics"]}>
        <Routes>
          <Route
            element={
              <Layout
                headerTitle="Manager"
                navSections={[{ links: [{ to: "/metrics", label: "Metrics" }] }]}
              />
            }
          >
            <Route path="metrics" element={content} />
          </Route>
        </Routes>
      </MemoryRouter>,
    );
  }

  function CountingContent() {
    const [count, setCount] = useState(0);
    return (
      <button type="button" onClick={() => setCount((current) => current + 1)}>
        count:{count}
      </button>
    );
  }

  function DraftContent() {
    const [draft, setDraft] = useState("");
    useUnsavedChangesGuard({
      hasUnsavedChanges: draft.length > 0,
      onClose: () => setDraft(""),
    });
    return (
      <label>
        Draft
        <input value={draft} onChange={(event) => setDraft(event.target.value)} />
      </label>
    );
  }

  function BusyDraftContent() {
    useUnsavedChangesGuard({
      hasUnsavedChanges: true,
      disabled: true,
      onClose: vi.fn(),
    });
    return <div>busy content</div>;
  }

  it("returns the page view to its initial state when the current navigation entry is clicked", () => {
    renderMetricsWorkspace(<CountingContent />);

    fireEvent.click(screen.getByRole("button", { name: "count:0" }));
    expect(screen.getByRole("button", { name: "count:1" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("link", { name: "Metrics" }));
    expect(screen.getByRole("button", { name: "count:0" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Discard changes?" })).not.toBeInTheDocument();
  });

  it("confirms before discarding unsaved changes when the current navigation entry is clicked", () => {
    renderMetricsWorkspace(<DraftContent />);

    fireEvent.change(screen.getByLabelText("Draft"), { target: { value: "unsaved" } });

    fireEvent.click(screen.getByRole("link", { name: "Metrics" }));
    expect(screen.getByRole("dialog", { name: "Discard changes?" })).toBeInTheDocument();
    expect(screen.getByLabelText("Draft")).toHaveValue("unsaved");

    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    expect(screen.queryByRole("dialog", { name: "Discard changes?" })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Draft")).toHaveValue("unsaved");

    fireEvent.click(screen.getByRole("link", { name: "Metrics" }));
    fireEvent.click(screen.getByRole("button", { name: "Discard changes" }));
    expect(screen.queryByRole("dialog", { name: "Discard changes?" })).not.toBeInTheDocument();
    expect(screen.getByLabelText("Draft")).toHaveValue("");
  });

  it("keeps the page view when discarding is blocked by a running operation", () => {
    renderMetricsWorkspace(<BusyDraftContent />);

    fireEvent.click(screen.getByRole("link", { name: "Metrics" }));
    const dialog = screen.getByRole("dialog", { name: "Discard changes?" });
    expect(within(dialog).getByRole("button", { name: "Discard changes" })).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    expect(screen.getByText("busy content")).toBeInTheDocument();
  });

  function LocationProbe() {
    const location = useLocation();
    return <span data-testid="location-probe">{`${location.pathname}${location.search}${location.hash}`}</span>;
  }

  function renderNavigationWorkspace(initialHref: string, linkTo: string, content: React.ReactNode) {
    return render(
      <MemoryRouter initialEntries={[initialHref]}>
        <LocationProbe />
        <Routes>
          <Route
            element={
              <Layout
                headerTitle="Manager"
                navSections={[{ links: [{ to: linkTo, label: "Metrics" }] }]}
              />
            }
          >
            <Route path="*" element={content} />
          </Route>
        </Routes>
      </MemoryRouter>,
    );
  }

  it("leaves the address and the draft untouched when the reset is refused", () => {
    renderNavigationWorkspace("/metrics?filter=Alex", "/metrics", <DraftContent />);

    fireEvent.change(screen.getByLabelText("Draft"), { target: { value: "unsaved" } });
    fireEvent.click(screen.getByRole("link", { name: "Metrics" }));
    expect(screen.getByRole("dialog", { name: "Discard changes?" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Keep editing" }));

    expect(screen.getByTestId("location-probe")).toHaveTextContent("/metrics?filter=Alex");
    expect(screen.getByLabelText("Draft")).toHaveValue("unsaved");
  });

  it("syncs the address with the link target after accepting the reset", () => {
    renderNavigationWorkspace("/metrics?filter=Alex", "/metrics", <DraftContent />);

    fireEvent.change(screen.getByLabelText("Draft"), { target: { value: "unsaved" } });
    fireEvent.click(screen.getByRole("link", { name: "Metrics" }));
    fireEvent.click(screen.getByRole("button", { name: "Discard changes" }));

    expect(screen.queryByRole("dialog", { name: "Discard changes?" })).not.toBeInTheDocument();
    expect(screen.getByTestId("location-probe")).toHaveTextContent("/metrics");
    expect(screen.getByLabelText("Draft")).toHaveValue("");
  });

  it("syncs a Manager context carried by the link target", () => {
    renderNavigationWorkspace("/manager?ctx=999", "/manager?ctx=101", <CountingContent />);

    fireEvent.click(screen.getByRole("button", { name: "count:0" }));
    fireEvent.click(screen.getByRole("link", { name: "Metrics" }));

    expect(screen.queryByRole("dialog", { name: "Discard changes?" })).not.toBeInTheDocument();
    expect(screen.getByTestId("location-probe")).toHaveTextContent("/manager?ctx=101");
    expect(screen.getByRole("button", { name: "count:0" })).toBeInTheDocument();
  });

  it("refreshes the view without touching the address when the target is identical", () => {
    renderNavigationWorkspace("/metrics", "/metrics", <CountingContent />);

    fireEvent.click(screen.getByRole("button", { name: "count:0" }));
    fireEvent.click(screen.getByRole("link", { name: "Metrics" }));

    expect(screen.queryByRole("dialog", { name: "Discard changes?" })).not.toBeInTheDocument();
    expect(screen.getByTestId("location-probe")).toHaveTextContent("/metrics");
    expect(screen.getByRole("button", { name: "count:0" })).toBeInTheDocument();
  });

  it("keeps a workspace document title when the page has no page header", () => {
    renderWorkspaceLayout("/browser");

    expect(document.title).toBe("Workspace · BucketReef");
  });

  it("lets the page header claim the document title with its workspace", () => {
    render(
      <MemoryRouter initialEntries={["/manager/buckets"]}>
        <Routes>
          <Route path="/manager/buckets" element={<Layout headerTitle="Manager" />}>
            <Route index element={<PageHeader title="Buckets" />} />
          </Route>
        </Routes>
      </MemoryRouter>
    );

    expect(document.title).toBe("Buckets · Manager · BucketReef");
  });

  it("moves the focus to the new page title when the shell navigation arrives", () => {
    render(
      <MemoryRouter initialEntries={["/manager"]}>
        <Routes>
          <Route path="/manager" element={<Layout headerTitle="Manager" />}>
            <Route
              index
              element={(
                <>
                  <PageHeader title="Dashboard" />
                  <Link to="/manager/buckets">Open buckets</Link>
                </>
              )}
            />
            <Route path="buckets" element={<PageHeader title="Buckets" />} />
          </Route>
        </Routes>
      </MemoryRouter>
    );

    const openLink = screen.getByRole("link", { name: "Open buckets" });
    openLink.focus();
    fireEvent.click(openLink);

    expect(screen.getByRole("heading", { name: "Buckets" })).toHaveFocus();
  });
});

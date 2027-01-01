import { fireEvent, render, screen, within } from "@testing-library/react";
import { axe } from "jest-axe";
import { useState } from "react";
import { Link, MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import PageHeader from "../PageHeader";
import { WorkspacePageProvider, useArrivalSignal } from "../workspacePageContext";

describe("PageHeader", () => {
  it("renders title, description, breadcrumbs and actions", () => {
    const { container } = render(
      <MemoryRouter>
        <PageHeader
          title="Cost"
          description="Monthly usage and cost overview."
          breadcrumbs={[{ label: "Admin", to: "/admin" }, { label: "Cost" }]}
          actions={[{ label: "Refresh", onClick: () => undefined, variant: "ghost" }]}
        />
      </MemoryRouter>
    );

    expect(screen.getByRole("heading", { name: "Cost" })).toBeInTheDocument();
    expect(screen.getByText("Monthly usage and cost overview.")).toBeInTheDocument();
    const breadcrumb = screen.getByRole("navigation", { name: "Breadcrumb" });
    expect(breadcrumb).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Admin" })).toHaveAttribute("href", "/admin");
    expect(within(breadcrumb).getByText("Cost")).toHaveAttribute("aria-current", "page");
    expect(within(breadcrumb).getByText("/")).toHaveAttribute("aria-hidden", "true");
    expect(screen.getByRole("button", { name: "Refresh" })).toBeInTheDocument();
    expect(container.querySelector("header")).toHaveClass("ui-page-header-adaptive");
    expect(screen.getByRole("button", { name: "Refresh" }).parentElement).toHaveClass("sm:pt-6");
    expect(container.querySelector("header")).not.toHaveClass("ui-surface-card");
  });

  it("renders secondary actions and right content in the same action area", () => {
    render(
      <MemoryRouter>
        <PageHeader
          title="Storage Spaces"
          rightContent={<span>Current period</span>}
          actions={[{ label: "Export", onClick: () => undefined, variant: "secondary" }]}
        />
      </MemoryRouter>
    );

    expect(screen.getByText("Current period")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Export" })).toHaveClass("ui-button-secondary");
    expect(screen.getByRole("button", { name: "Export" }).parentElement).not.toHaveClass("sm:pt-6");
    expect(screen.getByRole("button", { name: "Export" }).closest("header")).not.toHaveClass("ui-page-header-adaptive", "flex-wrap");
  });

  it("adapts a compact custom action only when requested", () => {
    const { rerender } = render(
      <PageHeader title="Usage history" rightContent={<button type="button">Collect usage</button>} />
    );
    const action = screen.getByRole("button", { name: "Collect usage" });
    expect(action.closest("header")).not.toHaveClass("ui-page-header-adaptive");
    rerender(<PageHeader title="Usage history" adaptiveActions rightContent={<button type="button">Collect usage</button>} />);
    expect(screen.getByRole("button", { name: "Collect usage" }).closest("header")).toHaveClass("ui-page-header-adaptive");
  });

  it("adapts default actions even when the title has an inline badge", () => {
    render(<PageHeader title="Multisite diagnostics" inlineContent={<span>Read only</span>} actions={[{ label: "Refresh" }]} />);
    expect(screen.getByRole("button", { name: "Refresh" }).closest("header")).toHaveClass("ui-page-header-adaptive");
    expect(screen.getByText("Read only")).toBeInTheDocument();
  });

  it("renders page inventory actions with compact listing controls", () => {
    render(
      <MemoryRouter>
        <PageHeader
          title="OpenStack"
          actionPresentation="listing"
          actions={[{ label: "Add cloud", onClick: () => undefined }]}
        />
      </MemoryRouter>
    );

    expect(screen.getByRole("button", { name: "Add cloud" })).toHaveClass(
      "ui-list-action",
      "ui-list-action-primary"
    );
    expect(screen.getByRole("button", { name: "Add cloud" })).not.toHaveClass("ui-button-base");
  });

  it("keeps multiple listing actions together and end-aligned when they wrap", () => {
    render(
      <MemoryRouter>
        <PageHeader
          title="Endpoint status"
          description="Inspect endpoint health and recent checks."
          actionPresentation="listing"
          actions={[
            { label: "Refresh", onClick: () => undefined },
            { label: "Back to endpoints", to: "/admin/endpoint-status", variant: "ghost" },
          ]}
        />
      </MemoryRouter>
    );

    const refresh = screen.getByRole("button", { name: "Refresh" });
    expect(refresh.closest("header")).toHaveClass("flex-wrap");
    expect(refresh.parentElement).toHaveClass("ms-auto", "max-w-full", "justify-end");
    expect(screen.getByRole("link", { name: "Back to endpoints" }).parentElement).toBe(refresh.parentElement);
  });

  it("keeps default actions together and end-aligned when they wrap", () => {
    render(<PageHeader title="Bucket operations" actions={[{ label: "Refresh" }, { label: "Back" }]} />);
    const refresh = screen.getByRole("button", { name: "Refresh" });
    expect(refresh.closest("header")).toHaveClass("flex-wrap");
    expect(refresh.parentElement).toHaveClass("ms-auto", "max-w-full", "justify-end");
  });

  it("keeps compact header actions beside the title on mobile when requested", () => {
    render(
      <MemoryRouter>
        <PageHeader
          title="Manager dashboard"
          breadcrumbs={[{ label: "Manager" }, { label: "Dashboard" }]}
          keepActionsInlineOnMobile
          rightContent={<button type="button">Refresh</button>}
        />
      </MemoryRouter>
    );

    const refresh = screen.getByRole("button", { name: "Refresh" });
    expect(refresh.closest("header")).toHaveClass("flex-row", "justify-between");
    expect(refresh.parentElement).toHaveClass("w-auto", "shrink-0", "justify-end", "pt-5");
  });

  it("passes a11y checks with breadcrumb links and actions [a11y]", async () => {
    const { container } = render(
      <MemoryRouter>
        <PageHeader
          title="Storage Spaces"
          description="Manage end-user storage spaces."
          breadcrumbs={[{ label: "Portal", to: "/portal" }, { label: "Storage Spaces" }]}
          actions={[{ label: "Create", onClick: () => undefined, variant: "primary" }]}
        />
      </MemoryRouter>
    );

    expect(await axe(container)).toHaveNoViolations();
  });

  it("gives the document the localized page title with its workspace and product name", () => {
    const { rerender } = render(
      <WorkspacePageProvider value={{ title: "Manager", arrival: 0 }}>
        <MemoryRouter>
          <PageHeader title="Buckets" />
        </MemoryRouter>
      </WorkspacePageProvider>
    );
    expect(document.title).toBe("Buckets · Manager · BucketReef");

    rerender(
      <WorkspacePageProvider value={{ title: "Manager", arrival: 0 }}>
        <MemoryRouter>
          <PageHeader title="Répertoires" />
        </MemoryRouter>
      </WorkspacePageProvider>
    );
    expect(document.title).toBe("Répertoires · Manager · BucketReef");
  });

  it("keeps the product name in the document title without a workspace", () => {
    render(
      <MemoryRouter>
        <PageHeader title="Sign in" />
      </MemoryRouter>
    );
    expect(document.title).toBe("Sign in · BucketReef");
  });

  it("moves the focus to the new page title when the shell navigation arrives", () => {
    function ArrivalHarness() {
      const location = useLocation();
      const arrival = useArrivalSignal(location.pathname);
      return (
        <WorkspacePageProvider value={{ title: "Manager", arrival }}>
          <Routes>
            <Route
              path="/start"
              element={(
                <>
                  <PageHeader title="Start" />
                  <Link to="/next">Continue</Link>
                </>
              )}
            />
            <Route path="/next" element={<PageHeader title="Next" />} />
          </Routes>
        </WorkspacePageProvider>
      );
    }

    render(
      <MemoryRouter initialEntries={["/start"]}>
        <ArrivalHarness />
      </MemoryRouter>
    );

    const continueLink = screen.getByRole("link", { name: "Continue" });
    continueLink.focus();
    fireEvent.click(continueLink);

    expect(screen.getByRole("heading", { name: "Next" })).toHaveFocus();
  });

  it("keeps the focus in a control when only the query changes", () => {
    function QueryHarness() {
      const location = useLocation();
      const arrival = useArrivalSignal(location.pathname);
      return (
        <WorkspacePageProvider value={{ title: "Manager", arrival }}>
          <Routes>
            <Route
              path="/filtered"
              element={(
                <>
                  <PageHeader title="Filtered" />
                  <button type="button" autoFocus>Filter</button>
                  <Link to="/filtered?page=2">Page 2</Link>
                </>
              )}
            />
          </Routes>
        </WorkspacePageProvider>
      );
    }

    render(
      <MemoryRouter initialEntries={["/filtered"]}>
        <QueryHarness />
      </MemoryRouter>
    );

    const filterButton = screen.getByRole("button", { name: "Filter" });
    expect(filterButton).toHaveFocus();

    fireEvent.click(screen.getByRole("link", { name: "Page 2" }));

    expect(screen.getByRole("heading", { name: "Filtered" })).toBeInTheDocument();
    expect(filterButton).toHaveFocus();
  });

  it("never re-announces a page that remounts on the same pathname", () => {
    function RemountHarness() {
      const [nonce, setNonce] = useState(0);
      const location = useLocation();
      const arrival = useArrivalSignal(location.pathname);
      return (
        <WorkspacePageProvider value={{ title: "Manager", arrival }}>
          <PageHeader key={nonce} title="Filtered" />
          <button type="button" onClick={() => setNonce((current) => current + 1)}>Reset view</button>
        </WorkspacePageProvider>
      );
    }

    render(
      <MemoryRouter initialEntries={["/filtered"]}>
        <RemountHarness />
      </MemoryRouter>
    );

    const resetButton = screen.getByRole("button", { name: "Reset view" });
    resetButton.focus();
    fireEvent.click(resetButton);

    // The remounted heading never takes the keyboard back from the control
    // that launched the same-path view reset.
    expect(screen.getByRole("heading", { name: "Filtered" })).toBeInTheDocument();
    expect(resetButton).toHaveFocus();
  });
});

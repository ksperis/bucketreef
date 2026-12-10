import { render, screen, within } from "@testing-library/react";
import { axe } from "jest-axe";
import { MemoryRouter } from "react-router-dom";
import PageHeader from "../PageHeader";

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
});

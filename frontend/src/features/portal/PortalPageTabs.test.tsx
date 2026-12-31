import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import PortalPageTabs, { PortalTabPanel } from "./PortalPageTabs";

describe("PortalPageTabs", () => {
  it("renders top-level tabs with the shared divider and interaction", () => {
    const onChange = vi.fn();
    const { container } = render(
      <>
        <PortalPageTabs
          tabs={[
            { id: "overview", label: "Overview" },
            { id: "details", label: "Details" },
          ]}
          activeTab="overview"
          onChange={onChange}
          ariaLabel="Page sections"
          idPrefix="portal-test"
        />
        <PortalTabPanel idPrefix="portal-test" tabId="overview">
          Overview content
        </PortalTabPanel>
      </>,
    );

    expect(container.firstElementChild).toHaveClass("border-b");
    expect(screen.getByRole("tablist", { name: "Page sections" })).toBeInTheDocument();
    expect(screen.getByRole("tabpanel")).toHaveAccessibleName("Overview");
    expect(screen.getByRole("tabpanel")).toHaveClass("space-y-4");

    fireEvent.click(screen.getByRole("tab", { name: "Details" }));
    expect(onChange).toHaveBeenCalledWith("details");
  });

  it("moves the keyboard with the selection when no confirmation guards the tabs", () => {
    function PortalSections() {
      const [activeTab, setActiveTab] = useState("overview");
      return (
        <>
          <PortalPageTabs
            tabs={[
              { id: "overview", label: "Overview" },
              { id: "details", label: "Details" },
            ]}
            activeTab={activeTab}
            onChange={setActiveTab}
            ariaLabel="Page sections"
            idPrefix="portal-keyboard"
          />
          <PortalTabPanel idPrefix="portal-keyboard" tabId={activeTab}>
            {activeTab === "overview" ? "Overview content" : "Details content"}
          </PortalTabPanel>
        </>
      );
    }

    render(<PortalSections />);

    const overviewTab = screen.getByRole("tab", { name: "Overview" });
    overviewTab.focus();
    fireEvent.keyDown(overviewTab, { key: "ArrowRight" });

    const detailsTab = screen.getByRole("tab", { name: "Details" });
    expect(detailsTab).toHaveFocus();
    expect(detailsTab).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Details content");

    fireEvent.keyDown(detailsTab, { key: "ArrowRight" });
    expect(overviewTab).toHaveFocus();
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Overview content");
  });
});

import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { buildCephAdminBucket } from "../../test/cephAdmin";
import BucketOpsRowActionsMenu from "./BucketOpsRowActionsMenu";

describe("BucketOpsRowActionsMenu", () => {
  it("opens bucket actions in a bottom sheet on mobile even without expandable details", () => {
    const original = window.matchMedia;
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: query === "(max-width: 767px)", media: query, onchange: null,
      addEventListener: vi.fn(), removeEventListener: vi.fn(),
    }));
    try {
      const onConfigure = vi.fn();
      const bucket = buildCephAdminBucket("bucket-a");
      render(<BucketOpsRowActionsMenu
        bucket={bucket}
        isStorageOps={false}
        selectedEndpointId={7}
        cephAdminBrowserEnabled
        onOpenInBrowser={vi.fn()}
        onConfigure={onConfigure}
      />);
      const trigger = screen.getByRole("button", { name: "Actions for bucket bucket-a" });
      fireEvent.click(trigger);
      expect(screen.getByRole("dialog", { name: "Actions for bucket bucket-a" })).toHaveClass("modal-dialog-bottom-sheet");
      expect(screen.queryByRole("button", { name: "Show details" })).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: /Configure/ }));
      expect(onConfigure).toHaveBeenCalledWith(bucket);
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    } finally {
      window.matchMedia = original;
    }
  });

  it("exposes each unitary RGW Admin Ops bucket action in Ceph Admin", () => {
    const onAdminOps = vi.fn();
    const bucket = buildCephAdminBucket("bucket-a");
    render(
      <BucketOpsRowActionsMenu
        bucket={bucket}
        isStorageOps={false}
        selectedEndpointId={7}
        cephAdminBrowserEnabled
        onOpenInBrowser={vi.fn()}
        onConfigure={vi.fn()}
        onAdminOps={onAdminOps}
      />
    );

    const trigger = screen.getByRole("button", { name: "Actions for bucket bucket-a" });
    expect(trigger).toHaveClass("ui-list-action-icon");
    expect(trigger.className).not.toContain("!h-8");
    expect(trigger.className).not.toContain("!w-8");

    const openMenu = () => fireEvent.click(trigger);
    openMenu();
    expect(screen.getByText("S3 API")).toBeInTheDocument();
    expect(screen.getByText("RGW Admin Ops")).toBeInTheDocument();
    expect(screen.getByText("Destructive RGW Admin Ops")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("menuitem", { name: "Check bucket index…" }));
    openMenu();
    fireEvent.click(screen.getByRole("menuitem", { name: "Unlink bucket…" }));
    openMenu();
    fireEvent.click(screen.getByRole("menuitem", { name: "Link bucket…" }));
    openMenu();
    fireEvent.click(screen.getByRole("menuitem", { name: "Delete bucket…" }));

    expect(onAdminOps.mock.calls).toEqual([
      [bucket, "index-check"],
      [bucket, "unlink-bucket"],
      [bucket, "link-bucket"],
      [bucket, "delete-bucket"],
    ]);
  });
});

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import AccessAuditPage from "./AccessAuditPage";
import AccessAuditTable from "./AccessAuditTable";
import type { AccessAuditRow } from "../../api/accessAudit";

const listAccessAuditMock = vi.fn();
const downloadAccessAuditCsvMock = vi.fn();
const triggerBlobDownloadMock = vi.fn();

vi.mock("../../api/accessAudit", async () => {
  const actual = await vi.importActual<typeof import("../../api/accessAudit")>("../../api/accessAudit");
  return {
    ...actual,
    listAccessAudit: (params: unknown) => listAccessAuditMock(params),
    downloadAccessAuditCsv: (params: unknown) => downloadAccessAuditCsvMock(params),
  };
});

vi.mock("../../utils/download", () => ({
  triggerBlobDownload: (...args: unknown[]) => triggerBlobDownloadMock(...args),
}));

const row: AccessAuditRow = {
  key: "12:platform",
  principal: {
    id: 12,
    email: "user@example.com",
    full_name: "Example User",
    role: "ui_user",
    is_active: true,
  },
  scope: "platform" as const,
  target: { id: null, name: "Platform", identifier: null },
  rights: [
    {
      code: "ceph_admin" as const,
      sources: [{ kind: "direct" as const, group_id: null, group_name: null }],
    },
    {
      code: "storage_ops" as const,
      sources: [{ kind: "group" as const, group_id: 8, group_name: "Storage admins" }],
    },
    {
      code: "manager_bucket_compare" as const,
      sources: [
        { kind: "direct" as const, group_id: null, group_name: null },
        { kind: "group" as const, group_id: 8, group_name: "Storage admins" },
      ],
    },
    {
      code: "manager_bucket_migration" as const,
      sources: [{ kind: "group" as const, group_id: 9, group_name: "Migration team" }],
    },
  ],
};

describe("AccessAuditPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    listAccessAuditMock.mockResolvedValue({ items: [row], total: 1, page: 1, page_size: 25, has_next: false });
    downloadAccessAuditCsvMock.mockResolvedValue(new Blob(["csv"]));
  });

  it("sorts from the wide-screen toolbar and returns to the first page", async () => {
    listAccessAuditMock.mockResolvedValue({ items: [row], total: 60, page: 1, page_size: 25, has_next: true });
    render(
      <MemoryRouter initialEntries={["/admin/access-audit"]}>
        <AccessAuditPage />
      </MemoryRouter>,
    );
    expect(await screen.findByText("Example User")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => expect(listAccessAuditMock).toHaveBeenLastCalledWith(expect.objectContaining({ page: 2 })));

    const fieldSelect = screen.getByLabelText("Sort by");
    expect(fieldSelect).toHaveValue("user");
    fireEvent.change(fieldSelect, { target: { value: "scope" } });
    await waitFor(() => expect(listAccessAuditMock).toHaveBeenLastCalledWith(expect.objectContaining({
      sort_by: "scope",
      sort_dir: "asc",
      page: 1,
    })));

    fireEvent.change(screen.getByLabelText("Direction"), { target: { value: "desc" } });
    await waitFor(() => expect(listAccessAuditMock).toHaveBeenLastCalledWith(expect.objectContaining({
      sort_by: "scope",
      sort_dir: "desc",
      page: 1,
    })));

    // The export follows the same sort parameters as the list.
    fireEvent.click(screen.getByRole("button", { name: "Export CSV" }));
    await waitFor(() => expect(downloadAccessAuditCsvMock).toHaveBeenCalledWith(expect.objectContaining({
      sort_by: "scope",
      sort_dir: "desc",
    })));
  });

  it("sorts from the mobile options sheet while keeping the filters", async () => {
    const original = window.matchMedia;
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: query === "(max-width: 767px)", media: query, onchange: null,
      addEventListener: vi.fn(), removeEventListener: vi.fn(),
    }));
    try {
      render(
        <MemoryRouter initialEntries={["/admin/access-audit?scope=platform"]}>
          <AccessAuditPage />
        </MemoryRouter>,
      );
      expect(await screen.findByText("Example User")).toBeInTheDocument();

      fireEvent.click(screen.getByRole("button", { name: /Filters & sort/ }));
      const sheet = await screen.findByRole("dialog", { name: "Filters & sort" });
      expect(within(sheet).getByLabelText("Sort by")).toHaveValue("user");

      fireEvent.change(within(sheet).getByLabelText("Sort by"), { target: { value: "target" } });
      await waitFor(() => expect(listAccessAuditMock).toHaveBeenLastCalledWith(expect.objectContaining({
        sort_by: "target",
        sort_dir: "asc",
        scope: "platform",
        page: 1,
      })));
      // Sorting from the sheet keeps the active scope filter applied.
      expect(within(sheet).getByLabelText("Filter by scope")).toHaveValue("platform");

      fireEvent.change(within(sheet).getByLabelText("Direction"), { target: { value: "desc" } });
      await waitFor(() => expect(listAccessAuditMock).toHaveBeenLastCalledWith(expect.objectContaining({
        sort_by: "target",
        sort_dir: "desc",
        scope: "platform",
      })));
    } finally {
      window.matchMedia = original;
    }
  });

  it("keeps effective access audit consultative", () => {
    render(<AccessAuditTable rows={[row]} status="ready" emptyMessage="Empty" />);
    expect(screen.queryByRole("columnheader", { name: "Actions" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Revoke Browser self-service" })).not.toBeInTheDocument();
  });

  it("loads URL filters, renders provenance in the rights tooltip, and exports the same filtered view", async () => {
    render(
      <MemoryRouter initialEntries={["/admin/access-audit?scope=platform&source=group&group_id=8"]}>
        <AccessAuditPage />
      </MemoryRouter>,
    );

    expect(await screen.findByText("Example User")).toBeInTheDocument();
    expect(screen.getByText("Context filter: UI Group: Storage admins")).toBeInTheDocument();
    expect(screen.queryByText("Granted via")).not.toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: /Scope/ })).toHaveClass("w-px", "whitespace-nowrap");
    expect(screen.getByText("Platform", { selector: ".ui-badge-base" }).closest("td")).toHaveClass(
      "w-px",
      "whitespace-nowrap",
    );
    expect(screen.getByText("Ceph Admin", { selector: ".ui-badge-base" })).toHaveClass("bg-amber-50");
    expect(screen.getByText("Storage Ops", { selector: ".ui-badge-base" })).toHaveClass("bg-sky-50");
    expect(screen.getByText("Manager · Bucket compare", { selector: ".ui-badge-base" })).toHaveClass("bg-primary-50");
    expect(screen.getByText("+1")).toBeInTheDocument();
    expect(screen.getByText("+1")).toHaveClass("bg-slate-50");
    const rights = screen.getByLabelText("4 effective rights");
    expect(rights).toHaveAccessibleDescription(
      "Effective rights (4)\nCeph Admin — Sources: Direct\nStorage Ops — Sources: UI Group: Storage admins\nManager · Bucket compare — Sources: Direct, UI Group: Storage admins\nManager · Bucket migration — Sources: UI Group: Migration team",
    );
    fireEvent.mouseEnter(rights);
    const tooltip = screen.getByRole("tooltip", { name: "Effective rights details" });
    expect(tooltip.parentElement).toHaveClass("w-[32rem]");
    expect(within(tooltip).getByText("Manager · Bucket migration")).toBeInTheDocument();
    expect(within(tooltip).getAllByText("UI Group: Storage admins")).toHaveLength(2);
    expect(within(tooltip).getByText("UI Group: Migration team")).toBeInTheDocument();
    await waitFor(() => expect(listAccessAuditMock).toHaveBeenCalledWith(expect.objectContaining({
      scope: "platform",
      source: "group",
      group_id: 8,
      page: 1,
      page_size: 25,
    })));

    fireEvent.change(screen.getByLabelText("Filter by right"), { target: { value: "manager_bucket_compare" } });
    await waitFor(() => expect(listAccessAuditMock).toHaveBeenLastCalledWith(expect.objectContaining({
      scope: "platform",
      source: "group",
      group_id: 8,
      right: "manager_bucket_compare",
      page: 1,
    })));

    fireEvent.click(screen.getByRole("button", { name: "Export CSV" }));
    await waitFor(() => expect(downloadAccessAuditCsvMock).toHaveBeenCalledWith(expect.objectContaining({
      scope: "platform",
      source: "group",
      group_id: 8,
      right: "manager_bucket_compare",
    })));
    expect(triggerBlobDownloadMock).toHaveBeenCalledWith("access-audit.csv", expect.any(Blob));
  });

  it("reconciles the current page when the result total shrinks", async () => {
    listAccessAuditMock.mockImplementation(async ({ page }: { page: number }) => ({
      items: [row],
      total: page === 3 ? 25 : 75,
      page,
      page_size: 25,
      has_next: page < 3,
    }));

    render(
      <MemoryRouter initialEntries={["/admin/access-audit"]}>
        <AccessAuditPage />
      </MemoryRouter>,
    );

    expect(await screen.findByText("Example User")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => expect(listAccessAuditMock).toHaveBeenLastCalledWith(expect.objectContaining({ page: 2 })));

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => expect(listAccessAuditMock).toHaveBeenCalledWith(expect.objectContaining({ page: 3 })));
    await waitFor(() => expect(listAccessAuditMock).toHaveBeenLastCalledWith(expect.objectContaining({ page: 1 })));
  });

  it("restores the platform source filter from the URL", async () => {
    render(
      <MemoryRouter initialEntries={["/admin/access-audit?source=platform"]}>
        <AccessAuditPage />
      </MemoryRouter>,
    );

    await waitFor(() => expect(listAccessAuditMock).toHaveBeenCalledWith(expect.objectContaining({
      source: "platform",
      page: 1,
      page_size: 25,
    })));
    expect(screen.getByLabelText("Filter by source")).toHaveValue("platform");
  });

  it("ignores a late response from a previous filter", async () => {
    let resolveInitial: ((value: typeof initialResponse) => void) | undefined;
    const initialResponse = { items: [row], total: 1, page: 1, page_size: 25, has_next: false };
    const filteredRow = {
      ...row,
      key: "13:platform",
      principal: { ...row.principal, id: 13, email: "filtered@example.com", full_name: "Filtered User" },
    };
    listAccessAuditMock
      .mockImplementationOnce(() => new Promise<typeof initialResponse>((resolve) => { resolveInitial = resolve; }))
      .mockResolvedValue({ ...initialResponse, items: [filteredRow] });

    render(
      <MemoryRouter initialEntries={["/admin/access-audit"]}>
        <AccessAuditPage />
      </MemoryRouter>,
    );

    fireEvent.change(screen.getByLabelText("Filter by right"), { target: { value: "ceph_admin" } });
    expect(await screen.findByText("Filtered User")).toBeInTheDocument();

    resolveInitial?.(initialResponse);
    await waitFor(() => expect(screen.queryByText("Example User")).not.toBeInTheDocument());
    expect(screen.getByText("Filtered User")).toBeInTheDocument();
  });

  it("clears the loaded page when a filtered reload fails", async () => {
    render(
      <MemoryRouter initialEntries={["/admin/access-audit"]}>
        <AccessAuditPage />
      </MemoryRouter>,
    );

    expect(await screen.findByText("Example User")).toBeInTheDocument();
    listAccessAuditMock.mockRejectedValueOnce(new Error("unavailable"));
    fireEvent.change(screen.getByLabelText("Filter by right"), { target: { value: "ceph_admin" } });

    expect(await screen.findByRole("alert")).toHaveTextContent("unavailable");
    expect(screen.queryByText("Example User")).not.toBeInTheDocument();
  });
});

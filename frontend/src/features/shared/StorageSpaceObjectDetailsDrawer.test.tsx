import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LanguageProvider } from "../../components/language";
import { setSessionUserCache } from "../../utils/workspaces";
import { OBJECT_PREVIEW_TEXT_MAX_BYTES } from "./ObjectPreview";
import StorageSpaceObjectDetailsDrawer from "./StorageSpaceObjectDetailsDrawer";
import type { PortalWorkspaceSpace } from "../portal/portalWorkspaceModel";

const mocks = vi.hoisted(() => ({
  createLink: vi.fn(),
  deleteObject: vi.fn(),
  downloadObject: vi.fn(),
  downloadObjectBounded: vi.fn(),
  fetchDetail: vi.fn(),
  fetchVersions: vi.fn(),
  listLinks: vi.fn(),
  restoreObject: vi.fn(),
  revokeLink: vi.fn(),
}));

vi.mock("../../api/portal", () => ({
  deletePortalStorageSpaceObject: (...args: unknown[]) => mocks.deleteObject(...args),
  downloadPortalStorageSpaceObject: (...args: unknown[]) => mocks.downloadObject(...args),
  downloadPortalStorageSpaceObjectBounded: (...args: unknown[]) =>
    mocks.downloadObjectBounded(...args),
  fetchPortalStorageSpaceObjectDetail: (...args: unknown[]) => mocks.fetchDetail(...args),
  fetchPortalStorageSpaceObjectVersions: (...args: unknown[]) => mocks.fetchVersions(...args),
  restorePortalStorageSpaceObject: (...args: unknown[]) => mocks.restoreObject(...args),
}));

vi.mock("../../api/portalSharing", () => ({
  createPortalStorageSpacePublicLink: (...args: unknown[]) => mocks.createLink(...args),
  listPortalStorageSpacePublicLinks: (...args: unknown[]) => mocks.listLinks(...args),
  revokePortalStorageSpacePublicLink: (...args: unknown[]) => mocks.revokeLink(...args),
}));

const space: PortalWorkspaceSpace = {
  id: "space-1",
  name: "Research data",
  internalName: "bucket-1",
  nameEditable: true,
  description: "",
  ownerLabel: "Manager",
  collaborators: [],
  collaboratorCount: 0,
  visibility: "shared",
  shareScope: "restricted",
  accountMemberRole: null,
  projectKey: null,
  datasetLabel: null,
  role: "Manager",
  canBrowse: true,
  canDelete: true,
  canTakeOwnership: false,
  status: "Active",
  region: "eu-west-3",
  createdLabel: "2026-01-01",
  shareCount: 0,
  icon: { source: "preset", preset: "archive", url: null, updated_at: null },
};

const baseProps = {
  accountId: 101,
  activeView: "preview" as const,
  canCreatePublicLinks: true,
  canModify: true,
  isDeleted: false,
  objectKey: "reports/2026/report.csv",
  space,
  onClose: vi.fn(),
  onActionOutcome: vi.fn(),
  onMessage: vi.fn(),
  onRefreshObjects: vi.fn(),
  onViewChange: vi.fn(),
};

describe("StorageSpaceObjectDetailsDrawer", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setSessionUserCache(null);
    localStorage.clear();
    Object.defineProperty(window, "matchMedia", {
      configurable: true,
      value: vi.fn((query: string) => ({
        matches: false,
        media: query,
        onchange: null,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    });
    mocks.fetchDetail.mockResolvedValue({
      key: "reports/2026/report.csv",
      name: "report.csv",
      size: 24,
      last_modified: "2026-08-01T10:00:00Z",
      content_type: "text/csv",
      storage_class: "STANDARD",
      encryption: "AES256",
      preview_type: "text",
      preview_text: "id,value\n1,reef",
      preview_unavailable_reason: null,
    });
    mocks.fetchVersions.mockResolvedValue({
      key: "reports/2026/report.csv",
      versioning_status: "Disabled",
      can_restore: false,
      versions: [],
      is_truncated: false,
      next_key_marker: null,
      next_version_id_marker: null,
    });
    mocks.listLinks.mockResolvedValue([]);
    mocks.createLink.mockResolvedValue({
      id: 7,
      storage_space_id: "space-1",
      storage_space_name: "Research data",
      object_name: "report.csv",
      url: "/api/portal/public-links/token/download",
      status: "Active",
      expires_at: null,
    });
  });

  it("loads Preview first and defers History and Sharing", async () => {
    render(<StorageSpaceObjectDetailsDrawer {...baseProps} />);

    const drawer = await screen.findByRole("complementary", { name: "report.csv" });
    expect(
      await within(drawer).findByRole("columnheader", { name: "value" }),
    ).toBeInTheDocument();
    expect(mocks.fetchVersions).not.toHaveBeenCalled();
    expect(mocks.listLinks).not.toHaveBeenCalled();
  });

  it("bounds the preview read when the server provides no preview text", async () => {
    mocks.fetchDetail.mockResolvedValue({
      key: "reports/2026/report.csv",
      name: "report.csv",
      size: 24,
      last_modified: "2026-08-01T10:00:00Z",
      content_type: "text/csv",
      storage_class: "STANDARD",
      encryption: "AES256",
      preview_type: "text",
      preview_text: null,
      preview_unavailable_reason: null,
    });
    mocks.downloadObjectBounded.mockResolvedValue(
      new Blob(["id,value\n1,reef"], { type: "text/csv" }),
    );

    render(<StorageSpaceObjectDetailsDrawer {...baseProps} />);

    const drawer = await screen.findByRole("complementary", { name: "report.csv" });
    expect(
      await within(drawer).findByRole("columnheader", { name: "value" }),
    ).toBeInTheDocument();
    expect(mocks.downloadObjectBounded).toHaveBeenCalledWith(
      101,
      "space-1",
      "reports/2026/report.csv",
      OBJECT_PREVIEW_TEXT_MAX_BYTES,
      expect.any(AbortSignal),
    );
    expect(mocks.downloadObject).not.toHaveBeenCalled();
  });

  it("loads History only when requested and explains disabled versioning", async () => {
    const view = render(<StorageSpaceObjectDetailsDrawer {...baseProps} activeView="preview" />);
    await screen.findByRole("complementary", { name: "report.csv" });

    view.rerender(<StorageSpaceObjectDetailsDrawer {...baseProps} activeView="history" />);

    await waitFor(() => expect(mocks.fetchVersions).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/Version history is disabled/)).toBeInTheDocument();
    expect(mocks.listLinks).not.toHaveBeenCalled();
  });

  it("localizes version restore confirmation actions", async () => {
    setSessionUserCache({ role: "ui_user", authType: "password", ui_language: "fr" });
    mocks.fetchVersions.mockResolvedValue({
      key: "reports/2026/report.csv",
      versioning_status: "Enabled",
      can_restore: true,
      versions: [
        {
          version_id: "v2",
          is_latest: true,
          is_delete_marker: false,
          last_modified: "2026-08-02T10:00:00Z",
          size: 24,
        },
        {
          version_id: "v1",
          is_latest: false,
          is_delete_marker: false,
          last_modified: "2026-08-01T10:00:00Z",
          size: 20,
        },
      ],
      is_truncated: false,
      next_key_marker: null,
      next_version_id_marker: null,
    });

    render(
      <LanguageProvider>
        <StorageSpaceObjectDetailsDrawer {...baseProps} activeView="history" />
      </LanguageProvider>,
    );

    fireEvent.click(await screen.findByRole("button", { name: "Restaurer cette version" }));

    const dialog = await screen.findByRole("dialog", { name: "Restaurer cette version ?" });
    expect(within(dialog).getByRole("button", { name: "Annuler" })).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Fermer" })).toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: "Cancel" })).not.toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: "Close modal" })).not.toBeInTheDocument();
  });

  it("loads Sharing on demand while keeping link actions capability-gated", async () => {
    const view = render(<StorageSpaceObjectDetailsDrawer {...baseProps} activeView="preview" />);
    await screen.findByRole("complementary", { name: "report.csv" });
    view.rerender(<StorageSpaceObjectDetailsDrawer {...baseProps} activeView="sharing" />);

    await waitFor(() => expect(mocks.listLinks).toHaveBeenCalledWith(
      101,
      "space-1",
      { objectKey: "reports/2026/report.csv", includeRevoked: true },
    ));
    expect(screen.getByRole("button", { name: "Create link" })).toBeEnabled();

    view.rerender(
      <StorageSpaceObjectDetailsDrawer
        {...baseProps}
        activeView="sharing"
        canCreatePublicLinks={false}
        space={{ ...space, role: "Viewer" }}
      />,
    );
    expect(screen.getByRole("button", { name: "Create link" })).toBeDisabled();
    expect(screen.getByText(/Only project managers/)).toBeInTheDocument();
  });

  it("owns the public-link creation flow shared by Portal and the full Browser", async () => {
    render(
      <StorageSpaceObjectDetailsDrawer
        {...baseProps}
        activeView="sharing"
        createPublicLinkRequestToken={1}
      />,
    );

    const dialog = await screen.findByRole("dialog", { name: "Create public link" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Create link" }));

    await waitFor(() =>
      expect(mocks.createLink).toHaveBeenCalledWith(101, "space-1", {
        object_key: "reports/2026/report.csv",
        label: "report.csv",
        expires_at: null,
      }),
    );
    expect(await within(dialog).findByText("/api/portal/public-links/token/download")).toBeInTheDocument();
  });

  it("keeps the full path accessible without a redundant copy action", async () => {
    render(<StorageSpaceObjectDetailsDrawer {...baseProps} />);
    const drawer = await screen.findByRole("complementary", { name: "report.csv" });
    expect(within(drawer).getByTitle("reports/2026/report.csv")).toBeInTheDocument();
    expect(within(drawer).getByRole("tabpanel", { name: "Preview" })).toHaveClass("overflow-x-hidden");
    expect(within(drawer).queryByRole("button", { name: "Copy path" })).not.toBeInTheDocument();
  });

  it("ignores stale detail responses after switching objects", async () => {
    const staleDetail = {
      key: "reports/2026/report.csv",
      name: "report.csv",
      size: 24,
      last_modified: "2026-08-01T10:00:00Z",
      content_type: "text/csv",
      storage_class: "STANDARD",
      encryption: "AES256",
      preview_type: "text",
      preview_text: "stale preview",
      preview_unavailable_reason: null,
    };
    let resolveStaleDetail: (value: typeof staleDetail) => void = () => undefined;
    mocks.fetchDetail
      .mockReturnValueOnce(
        new Promise<typeof staleDetail>((resolve) => {
          resolveStaleDetail = resolve;
        }),
      )
      .mockResolvedValueOnce({
        ...staleDetail,
        key: "reports/2026/current.csv",
        name: "current.csv",
        preview_text: "current preview",
      });

    const view = render(<StorageSpaceObjectDetailsDrawer {...baseProps} />);
    view.rerender(
      <StorageSpaceObjectDetailsDrawer
        {...baseProps}
        objectKey="reports/2026/current.csv"
      />,
    );

    expect(
      await screen.findByRole("complementary", { name: "current.csv" }),
    ).toBeInTheDocument();
    expect(await screen.findByText("current preview")).toBeInTheDocument();

    await act(async () => resolveStaleDetail(staleDetail));
    expect(screen.queryByText("stale preview")).not.toBeInTheDocument();
  });

  it("keeps a refused download inside the drawer next to its action", async () => {
    mocks.downloadObject.mockRejectedValue(
      Object.assign(new Error("Request failed with status code 503"), {
        isApiError: true,
        response: { status: 503, data: {} },
      }),
    );
    render(<StorageSpaceObjectDetailsDrawer {...baseProps} />);
    const drawer = await screen.findByRole("complementary", { name: "report.csv" });

    fireEvent.click(within(drawer).getByRole("button", { name: "Download" }));

    const alert = await within(drawer).findByRole("alert");
    expect(alert).toHaveTextContent("Unable to download this file.");
    expect(baseProps.onMessage).not.toHaveBeenCalled();
    expect(baseProps.onActionOutcome).not.toHaveBeenCalled();
  });

  it("announces a successful download inside the drawer", async () => {
    URL.createObjectURL = vi.fn(() => "blob:report");
    URL.revokeObjectURL = vi.fn();
    mocks.downloadObject.mockResolvedValue({
      filename: "report.csv",
      blob: new Blob(["id,value"], { type: "text/csv" }),
    });
    render(<StorageSpaceObjectDetailsDrawer {...baseProps} />);
    const drawer = await screen.findByRole("complementary", { name: "report.csv" });

    fireEvent.click(within(drawer).getByRole("button", { name: "Download" }));

    expect(await within(drawer).findByRole("status")).toHaveTextContent("report.csv downloaded.");
    expect(baseProps.onMessage).not.toHaveBeenCalled();
    expect(baseProps.onActionOutcome).not.toHaveBeenCalled();
  });

  it("keeps the delete confirmation open with the error, then closes it on success", async () => {
    mocks.deleteObject.mockRejectedValueOnce(
      Object.assign(new Error("Request failed with status code 403"), {
        isApiError: true,
        response: { status: 403, data: {} },
      }),
    );
    render(<StorageSpaceObjectDetailsDrawer {...baseProps} />);
    const drawer = await screen.findByRole("complementary", { name: "report.csv" });

    fireEvent.click(within(drawer).getByRole("button", { name: "More" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Delete" }));

    const dialog = await screen.findByRole("dialog", { name: "Delete this file?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete file" }));

    // A refused deletion stays retryable inside the confirmation instead of
    // closing the flow and hiding the error behind the drawer.
    expect(await within(dialog).findByText("Unable to delete this file.")).toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "Delete this file?" })).toBeInTheDocument();
    expect(baseProps.onClose).not.toHaveBeenCalled();

    mocks.deleteObject.mockResolvedValueOnce(undefined);
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete file" }));

    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Delete this file?" })).not.toBeInTheDocument(),
    );
    expect(baseProps.onClose).toHaveBeenCalledTimes(1);
    expect(baseProps.onRefreshObjects).toHaveBeenCalledTimes(1);
    expect(baseProps.onActionOutcome).toHaveBeenCalledWith({
      action: "delete",
      message: "report.csv removed from the file list.",
    });
    expect(baseProps.onMessage).not.toHaveBeenCalled();
  });

  function mockRestorableHistory() {
    mocks.fetchVersions.mockResolvedValue({
      key: "reports/2026/report.csv",
      versioning_status: "Enabled",
      can_restore: true,
      versions: [
        {
          version_id: "v2",
          is_latest: true,
          is_delete_marker: false,
          last_modified: "2026-08-02T10:00:00Z",
          size: 24,
        },
        {
          version_id: "v1",
          is_latest: false,
          is_delete_marker: false,
          last_modified: "2026-08-01T10:00:00Z",
          size: 20,
        },
      ],
      is_truncated: false,
      next_key_marker: null,
      next_version_id_marker: null,
    });
  }

  it("keeps the restore confirmation open on failure and confirms in place on success", async () => {
    mockRestorableHistory();
    mocks.restoreObject.mockRejectedValueOnce(
      Object.assign(new Error("Request failed with status code 403"), {
        isApiError: true,
        response: { status: 403, data: {} },
      }),
    );
    render(<StorageSpaceObjectDetailsDrawer {...baseProps} activeView="history" />);
    fireEvent.click(await screen.findByRole("button", { name: "Restore this version" }));

    const dialog = await screen.findByRole("dialog", { name: "Restore this version?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Restore version" }));

    // A refused restoration stays retryable inside the confirmation.
    expect(await within(dialog).findByText("Unable to restore this version.")).toBeInTheDocument();
    expect(screen.getByRole("dialog", { name: "Restore this version?" })).toBeInTheDocument();

    mocks.restoreObject.mockResolvedValueOnce(undefined);
    fireEvent.click(within(dialog).getByRole("button", { name: "Restore version" }));

    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Restore this version?" })).not.toBeInTheDocument(),
    );
    // The drawer stays open on History: the success is confirmed where the
    // action was launched, without reaching the hosts.
    expect(await screen.findByText("Version restored. It is now the current version.")).toBeInTheDocument();
    expect(baseProps.onClose).not.toHaveBeenCalled();
    expect(baseProps.onActionOutcome).not.toHaveBeenCalled();
  });

  it("announces a restore that closes the drawer at list level", async () => {
    mockRestorableHistory();
    mocks.restoreObject.mockResolvedValueOnce(undefined);
    render(<StorageSpaceObjectDetailsDrawer {...baseProps} activeView="history" isDeleted />);

    fireEvent.click(await screen.findByRole("button", { name: "Restore this version" }));
    const dialog = await screen.findByRole("dialog", { name: "Restore this version?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Restore version" }));

    await waitFor(() => expect(baseProps.onClose).toHaveBeenCalledTimes(1));
    expect(baseProps.onActionOutcome).toHaveBeenCalledWith({
      action: "restore",
      message: "Version restored. It is now the current version.",
    });
    expect(baseProps.onMessage).not.toHaveBeenCalled();
  });

  it("clears the download error when the drawer moves to another object", async () => {
    mocks.downloadObject.mockRejectedValueOnce(
      Object.assign(new Error("Request failed with status code 503"), {
        isApiError: true,
        response: { status: 503, data: {} },
      }),
    );
    const view = render(<StorageSpaceObjectDetailsDrawer {...baseProps} />);
    const drawer = await screen.findByRole("complementary", { name: "report.csv" });

    fireEvent.click(within(drawer).getByRole("button", { name: "Download" }));
    expect(await within(drawer).findByRole("alert")).toHaveTextContent(
      "Unable to download this file.",
    );

    view.rerender(
      <StorageSpaceObjectDetailsDrawer {...baseProps} objectKey="reports/2026/other.csv" />,
    );

    await waitFor(() =>
      expect(screen.queryByText("Unable to download this file.")).not.toBeInTheDocument(),
    );
  });

  it("does not announce a finished download on the next object", async () => {
    URL.createObjectURL = vi.fn(() => "blob:report");
    URL.revokeObjectURL = vi.fn();
    let resolveDownload: (value: { filename: string; blob: Blob }) => void = () => undefined;
    mocks.downloadObject.mockReturnValueOnce(
      new Promise((resolve) => {
        resolveDownload = resolve;
      }),
    );
    const view = render(<StorageSpaceObjectDetailsDrawer {...baseProps} />);
    const drawer = await screen.findByRole("complementary", { name: "report.csv" });

    fireEvent.click(within(drawer).getByRole("button", { name: "Download" }));
    view.rerender(
      <StorageSpaceObjectDetailsDrawer {...baseProps} objectKey="reports/2026/other.csv" />,
    );

    await act(async () =>
      resolveDownload({ filename: "report.csv", blob: new Blob(["id,value"]) }),
    );
    expect(screen.queryByText("report.csv downloaded.")).not.toBeInTheDocument();
    expect(baseProps.onMessage).not.toHaveBeenCalled();
  });
});

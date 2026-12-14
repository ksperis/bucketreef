import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ManagerUserKeysPage from "./ManagerUserKeysPage";

const listKeysMock = vi.fn();
const getUserMock = vi.fn();
const createKeyMock = vi.fn();
const updateMetadataMock = vi.fn();
const useExecutionContextMock = vi.fn();

vi.mock("./ExecutionContextProvider", () => ({
  useExecutionContext: () => useExecutionContextMock(),
}));

vi.mock("../../api/managerIamUsers", async () => {
  const actual = await vi.importActual<typeof import("../../api/managerIamUsers")>("../../api/managerIamUsers");
  return {
    ...actual,
    getIamUser: (...args: unknown[]) => getUserMock(...args),
    listIamAccessKeys: (...args: unknown[]) => listKeysMock(...args),
    createIamAccessKey: (...args: unknown[]) => createKeyMock(...args),
    updateIamAccessKeyMetadata: (...args: unknown[]) => updateMetadataMock(...args),
    updateIamAccessKeyStatus: vi.fn(),
    deleteIamAccessKey: vi.fn(),
  };
});

function renderPage(embedded = false) {
  return render(
    <MemoryRouter initialEntries={["/manager/users/alice/keys"]}>
      <Routes>
        <Route path="/manager/users/:userName/keys" element={<ManagerUserKeysPage embedded={embedded} />} />
      </Routes>
    </MemoryRouter>
  );
}

describe("ManagerUserKeysPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getUserMock.mockResolvedValue({ name: "alice", is_bucketreef_managed: false });
    useExecutionContextMock.mockReturnValue({
      selectedContextKind: "account",
      contextIdForApi: "acc-2",
      requiresContextSelection: true,
      accessMode: "admin",
      managerAccessKeyMetadataEnabled: false,
      managerAccessKeyExpirationEnabled: false,
    });
    listKeysMock.mockResolvedValue([
      {
        access_key_id: "AK-MANAGED",
        status: "Active",
        is_private_access_managed: true,
        managed_connection_id: 81,
      },
    ]);
    createKeyMock.mockResolvedValue({
      access_key_id: "AK-MANUAL",
      secret_access_key: "SECRET-MANUAL",
      status: "Active",
    });
    updateMetadataMock.mockResolvedValue({ name: "updated-name", notes: "Updated notes" });
  });

  it("marks managed keys and blocks direct lifecycle actions in Manager", async () => {
    getUserMock.mockResolvedValue({ name: "alice", is_bucketreef_managed: true });
    renderPage();

    expect(await screen.findByText("AK-MANAGED")).toBeInTheDocument();
    expect(screen.getByText("Personal access")).toHaveAttribute("title", "Managed personal access key");
    expect(screen.getByRole("table")).toHaveClass("!table-auto", "!w-max");
    const row = screen.getByText("AK-MANAGED").closest("tr")!;
    const updateButton = row.querySelector<HTMLButtonElement>('button:not([type="submit"])');
    const deleteButton = Array.from(row.querySelectorAll("button")).find(button => button.textContent === "Delete")!;
    expect(updateButton!.closest("td")).toHaveClass("w-px");
    expect(updateButton!.closest("td")).not.toHaveClass("w-64");
    expect(updateButton).toBeDisabled();
    expect(deleteButton).toBeDisabled();
    expect(screen.getByRole("button", { name: "New key" })).toBeDisabled();
  });

  it("blocks creating keys for a managed identity even when it has no keys", async () => {
    getUserMock.mockResolvedValue({ name: "alice", is_bucketreef_managed: true });
    listKeysMock.mockResolvedValue([]);
    renderPage(true);
    await waitFor(() => expect(getUserMock).toHaveBeenCalled());
    expect(screen.getByRole("button", { name: "New key" })).toBeDisabled();
  });

  it("keeps embedded key actions and count in the shared list toolbar", async () => {
    renderPage(true);

    await screen.findByText("AK-MANAGED");
    const toolbar = screen.getByRole("region", { name: "Keys" });
    expect(toolbar).toHaveAttribute("data-list-variant", "page");
    expect(within(toolbar).getByRole("button", { name: "New key" })).toBeInTheDocument();
    expect(within(toolbar).getByText("1 key")).toBeInTheDocument();
  });

  it("keeps one-time secrets for manual keys but removes Add as S3 Connection", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByText("AK-MANAGED");
    await user.click(screen.getByRole("button", { name: "New key" }));

    await waitFor(() => expect(createKeyMock).toHaveBeenCalledWith("acc-2", "alice"));
    expect(await screen.findByText("AK-MANUAL")).toBeInTheDocument();
    expect(screen.getByText("SECRET-MANUAL")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add as S3 Connection" })).not.toBeInTheDocument();
  });

  it("creates and edits BucketReef metadata when enabled for the account", async () => {
    const user = userEvent.setup();
    useExecutionContextMock.mockReturnValue({
      selectedContextKind: "account",
      contextIdForApi: "acc-2",
      requiresContextSelection: true,
      accessMode: "admin",
      managerAccessKeyMetadataEnabled: true,
    });
    listKeysMock.mockResolvedValue([
      {
        access_key_id: "AK-APP",
        status: "Active",
        name: "backup-service",
        notes: "Nightly backup client",
      },
    ]);

    renderPage();

    expect(await screen.findByText("backup-service")).toBeInTheDocument();
    expect(screen.getByText("Nightly backup client")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "New key" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByLabelText("Notes")).toHaveAccessibleDescription("Optional. Name and notes are stored in BucketReef.");
    await user.type(screen.getByLabelText("Name"), "video-uploader");
    await user.type(screen.getByLabelText("Notes"), "Uploads rendered videos");
    await user.click(screen.getByRole("button", { name: "Create key" }));

    await waitFor(() => {
      expect(createKeyMock).toHaveBeenCalledWith("acc-2", "alice", {
        name: "video-uploader",
        notes: "Uploads rendered videos",
      });
    });

    await user.click(screen.getByRole("button", { name: "Edit details" }));
    expect(screen.getByLabelText("Name")).toHaveValue("backup-service");
    expect(screen.getByLabelText("Notes")).toHaveValue("Nightly backup client");
    await user.clear(screen.getByLabelText("Name"));
    await user.type(screen.getByLabelText("Name"), "backup-primary");
    await user.clear(screen.getByLabelText("Notes"));
    await user.type(screen.getByLabelText("Notes"), "Primary nightly backup client");
    await user.click(screen.getByRole("button", { name: "Save details" }));

    await waitFor(() => {
      expect(updateMetadataMock).toHaveBeenCalledWith("acc-2", "alice", "AK-APP", {
        name: "backup-primary",
        notes: "Primary nightly backup client",
      });
    });
  });

  it("shows and submits provider-side expiration without enabling metadata", async () => {
    const user = userEvent.setup();
    useExecutionContextMock.mockReturnValue({
      selectedContextKind: "account",
      contextIdForApi: "acc-2",
      requiresContextSelection: true,
      accessMode: "admin",
      managerAccessKeyMetadataEnabled: false,
      managerAccessKeyExpirationEnabled: true,
    });
    listKeysMock.mockResolvedValue([
      {
        access_key_id: "AK-APP",
        status: "Active",
        expires_at: "2030-01-15T11:30:00Z",
        expiration_state: "scheduled",
      },
    ]);

    renderPage();

    expect(await screen.findByText("Scheduled")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "New key" }));
    expect(screen.queryByLabelText("Name")).not.toBeInTheDocument();
    const expiration = screen.getByLabelText("Expiration date and time");
    fireEvent.change(expiration, { target: { value: "2030-01-15T12:30" } });
    await user.click(screen.getByRole("button", { name: "Create key" }));

    await waitFor(() => {
      expect(createKeyMock).toHaveBeenCalledWith("acc-2", "alice", {
        expires_at: new Date("2030-01-15T12:30").toISOString(),
      });
    });
  });

  it("keeps an expired inactive key disabled until its expiration changes", async () => {
    useExecutionContextMock.mockReturnValue({
      selectedContextKind: "account",
      contextIdForApi: "acc-2",
      requiresContextSelection: true,
      accessMode: "admin",
      managerAccessKeyMetadataEnabled: false,
      managerAccessKeyExpirationEnabled: true,
    });
    listKeysMock.mockResolvedValue([
      {
        access_key_id: "AK-EXPIRED",
        status: "Inactive",
        expires_at: "2026-01-15T11:30:00Z",
        expiration_state: "enforced",
      },
    ]);

    renderPage();

    expect(await screen.findByText("Expired")).toBeInTheDocument();
    const enable = screen.getByRole("button", { name: "Enable" }) as HTMLButtonElement;
    expect(enable.disabled).toBe(true);
    expect(enable).toHaveAttribute(
      "title",
      "Remove or move the expired access-key expiration before enabling this key",
    );
  });
});

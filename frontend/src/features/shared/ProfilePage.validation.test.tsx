import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SELECTOR_TAGS_PREFERENCE_KEY } from "../../utils/selectorTagsPreference";
import ProfilePage from "./ProfilePage";
import type { S3Connection } from "../../api/connections";

const listConnectionsMock = vi.fn();
const createConnectionMock = vi.fn();
const updateConnectionMock = vi.fn();
const deleteConnectionMock = vi.fn();
const retryManagedCleanupMock = vi.fn();
const validateConnectionCredentialsMock = vi.fn();
const listStorageEndpointsMock = vi.fn();
const fetchCurrentUserMock = vi.fn();
const updateCurrentUserMock = vi.fn();
const uploadCurrentUserAvatarMock = vi.fn();
const deleteCurrentUserAvatarMock = vi.fn();
const fetchUserAvatarImageMock = vi.fn();
const setThemeMock = vi.fn();
const setLanguagePreferenceMock = vi.fn();
const listPrivateConnectionTagDefinitionsMock = vi.fn();
const connectionPermissionsMock = vi.hoisted(() => ({
  canAccess: true,
  canCreateManual: true,
}));

vi.mock("react-router-dom", async () => {
  const actual = await vi.importActual<typeof import("react-router-dom")>("react-router-dom");
  return { ...actual, useSearchParams: () => [new URLSearchParams(), vi.fn()] };
});

function expectBefore(first: Element, second: Element) {
  expect(Boolean(first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
}

function getWorkflowPage(title: string): HTMLElement {
  const page = screen.getByRole("heading", { name: title }).closest(".workflow-page");
  if (!page) throw new Error(`Workflow page not found: ${title}`);
  return page as HTMLElement;
}

vi.mock("../../components/GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({
    generalSettings: {
    },
  }),
}));

vi.mock("../../components/theme", () => ({
  useTheme: () => ({
    theme: "light",
    setTheme: setThemeMock,
  }),
}));

vi.mock("../../components/language", () => ({
  useOptionalLanguage: () => undefined,
  useLanguage: () => ({
    languagePreference: "auto",
    setLanguagePreference: setLanguagePreferenceMock,
  }),
}));

vi.mock("../../api/executionContexts", () => ({
  getWorkspaceAccess: async () => ({
    manager: { available: false }, browser: { available: true }, portal: { available: false }, organization: { available: false },
  }),
}));

vi.mock("../../api/users", () => ({
  fetchCurrentUser: () => fetchCurrentUserMock(),
  updateCurrentUser: (payload: unknown) => updateCurrentUserMock(payload),
  uploadCurrentUserAvatar: (file: File) => uploadCurrentUserAvatarMock(file),
  deleteCurrentUserAvatar: () => deleteCurrentUserAvatarMock(),
}));

vi.mock("../../api/avatarImages", () => ({
  fetchAuthenticatedAvatarImage: (url: string) => fetchUserAvatarImageMock(url),
}));

vi.mock("../../api/connections", () => ({
  listConnections: () => listConnectionsMock(),
  listPrivateConnectionStorageEndpoints: () => listStorageEndpointsMock(),
  createConnection: (payload: unknown) => createConnectionMock(payload),
  updateConnection: (id: number, payload: unknown) => updateConnectionMock(id, payload),
  deleteConnection: (id: number) => deleteConnectionMock(id),
  validateConnectionCredentials: (payload: unknown) => validateConnectionCredentialsMock(payload),
}));

vi.mock("../../api/managedPrivateAccess", () => ({
  retryManagedPrivateAccessCleanup: (id: number) => retryManagedCleanupMock(id),
}));

vi.mock("../../api/tags", () => ({
  listAdminTagDefinitions: vi.fn(),
  listPrivateConnectionTagDefinitions: () => listPrivateConnectionTagDefinitionsMock(),
}));

vi.mock("../../utils/workspaces", () => ({
  WORKSPACE_STORAGE_KEY: "workspace",
  canAccessPrivateConnectionsSection: () => connectionPermissionsMock.canAccess,
  canCreateManualPrivateConnections: () => connectionPermissionsMock.canCreateManual,
  isAdminLikeRole: () => true,
  readStoredUser: () => ({
    role: "ui_admin",
    authType: "password",
  }),
  setSessionUserCache: vi.fn(),
  readStoredWorkspaceId: () => null,
  resolveAvailableWorkspacesWithFlags: () => [],
}));

describe("ProfilePage live validation", () => {
  const makeConnection = (
    overrides: Partial<S3Connection> = {},
  ): S3Connection => ({
    id: 42,
    name: "managed-connection",
    storage_endpoint_id: 2,
    created_by_user_id: 1,
    is_shared: false,
    access_manager: false,
    access_browser: true,
    is_active: true,
    server_managed: false,
    managed_access_state: null,
    rgw_user_uid: null,
    rgw_tenant: null,
    rgw_account_id: null,
    endpoint_url: "https://managed-a.example.test",
    region: "us-east-1",
    provider_hint: "ceph",
    tags: [],
    access_key_id: "AKIA***1234",
    force_path_style: false,
    verify_tls: true,
    capabilities: {},
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-02T00:00:00Z",
    last_used_at: null,
    ...overrides,
  });

  beforeEach(() => {
    URL.createObjectURL = vi.fn(() => "blob:avatar-preview");
    URL.revokeObjectURL = vi.fn();
    connectionPermissionsMock.canAccess = true;
    connectionPermissionsMock.canCreateManual = true;
    listConnectionsMock.mockResolvedValue([]);
    listStorageEndpointsMock.mockResolvedValue([]);
    fetchCurrentUserMock.mockResolvedValue({
      full_name: "Admin User",
      avatar: {
        preference: "auto",
        source: "gravatar",
        url: "https://gravatar.com/avatar/hash?d=404",
        initials: "AU",
      },
    });
    validateConnectionCredentialsMock.mockResolvedValue({
      ok: false,
      severity: "error",
      code: "InvalidAccessKeyId",
      message: "Invalid S3 credentials.",
    });
    updateCurrentUserMock.mockResolvedValue({
      ui_language: null,
      quota_alerts_enabled: true,
      quota_alerts_global_watch: false,
      avatar: {
        preference: "initials",
        source: "initials",
        url: null,
        initials: "AU",
      },
    });
    uploadCurrentUserAvatarMock.mockResolvedValue({
      avatar: {
        preference: "uploaded",
        source: "uploaded",
        url: "/users/1/avatar?v=123",
        initials: "AU",
      },
    });
    deleteCurrentUserAvatarMock.mockResolvedValue({
      avatar: {
        preference: "auto",
        source: "gravatar",
        url: "https://gravatar.com/avatar/hash?d=404",
        initials: "AU",
      },
    });
    fetchUserAvatarImageMock.mockResolvedValue(new Blob(["avatar"], { type: "image/png" }));
    listPrivateConnectionTagDefinitionsMock.mockResolvedValue([
      { id: 901, label: "ops", color_key: "teal", scope: "standard" },
      { id: 902, label: "finance", color_key: "amber", scope: "standard" },
    ]);
    updateConnectionMock.mockResolvedValue(makeConnection());
    deleteConnectionMock.mockResolvedValue(undefined);
    retryManagedCleanupMock.mockResolvedValue(undefined);
  });

  afterEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
  });

  it("uses the standard listing surface and keeps creation in the section header", async () => {
    render(<ProfilePage showSettingsCards={false} showConnectionsSection />);
    await waitFor(() => expect(listConnectionsMock).toHaveBeenCalled());
    const toolbar = screen.getByRole("region", { name: "Private S3 connections" });
    expect(toolbar).toHaveAttribute("data-list-variant", "section");
    expect(toolbar.closest("section")).toHaveClass("ui-listing", "ui-surface-card");
    expect(screen.getByRole("searchbox", { name: "Search connections" })).toBeInTheDocument();
    expect(screen.getByRole("table")).toHaveClass("responsive-data-table");
    expect(within(toolbar).getByRole("button", { name: "Add connection" })).toBeInTheDocument();
  });

  it("uses the shared search control in the compact private connections presentation", async () => {
    render(<ProfilePage showSettingsCards={false} showConnectionsSection />);
    await waitFor(() => expect(listConnectionsMock).toHaveBeenCalled());

    const search = screen.getByRole("searchbox", { name: "Search connections" });
    expect(search).toHaveClass("ui-control", "ui-list-control");
    fireEvent.change(search, { target: { value: "ceph" } });
    expect(search).toHaveValue("ceph");
  });

  it("describes an administrator-managed identity as read-only", async () => {
    render(<ProfilePage showSettingsCards showConnectionsSection={false} />);

    expect(await screen.findByText("Your personal details and profile image.")).toBeInTheDocument();
    expect(screen.getByText("Managed by your administrator.")).toBeInTheDocument();
    expect(screen.queryByText("Update the display name for your account.")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Edit name" })).not.toBeInTheDocument();
  });

  it("selects an avatar source and explains identity-provider fallback", async () => {
    fetchCurrentUserMock.mockResolvedValue({
      full_name: "Admin User",
      avatar: {
        preference: "auto",
        source: "provider",
        url: "https://idp.example.test/admin.png",
        initials: "AU",
      },
    });

    render(<ProfilePage showSettingsCards showConnectionsSection={false} />);

    expect(await screen.findByText("Identity provider", { exact: false })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Edit profile image" }));
    fireEvent.change(screen.getByLabelText("Image source"), { target: { value: "initials" } });
    expect(updateCurrentUserMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /^Save$/ }));

    await waitFor(() => {
      expect(updateCurrentUserMock).toHaveBeenCalledWith({ avatar_preference: "initials" });
    });
    expect(await screen.findByText("Profile image saved.")).toBeInTheDocument();
  });

  it("uploads and removes a profile image", async () => {
    render(
      <ProfilePage showSettingsCards showConnectionsSection={false} />,
    );
    await screen.findByText("Admin User");
    fireEvent.click(screen.getByRole("button", { name: "Edit profile image" }));
    const fileInput = screen.getByLabelText("Choose image");

    const file = new File([new Uint8Array([1, 2, 3])], "avatar.png", {
      type: "image/png",
    });
    fireEvent.change(fileInput, { target: { files: [file] } });
    expect(uploadCurrentUserAvatarMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /^Save$/ }));

    await waitFor(() => {
      expect(uploadCurrentUserAvatarMock).toHaveBeenCalledWith(file);
    });
    await screen.findByText("Profile image saved.");
    fireEvent.click(screen.getByRole("button", { name: "Edit profile image" }));
    fireEvent.click(screen.getByRole("button", { name: "Remove uploaded image" }));
    expect(deleteCurrentUserAvatarMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /^Save$/ }));

    await waitFor(() => {
      expect(deleteCurrentUserAvatarMock).toHaveBeenCalledTimes(1);
    });
    expect(await screen.findByText("Profile image saved.")).toBeInTheDocument();
  });

  it("does not carry a discarded preference draft into the private connections tab", async () => {
    const onDirty = vi.fn();
    const { rerender } = render(<ProfilePage onUnsavedChangesChange={onDirty} />);
    await screen.findByText("Admin User");
    fireEvent.click(screen.getByRole("switch", { name: "Show selector tags" }));
    expect(onDirty).toHaveBeenLastCalledWith(true);
    rerender(<ProfilePage showSettingsCards={false} showConnectionsSection onUnsavedChangesChange={onDirty} />);
    await screen.findByRole("table");
    expect(onDirty).toHaveBeenLastCalledWith(false);
  });

  it("preserves an unavailable preset while loading and freezes a private edit during save", async () => {
    listConnectionsMock.mockResolvedValue([makeConnection()]);
    let resolveEndpoints!: (items: unknown[]) => void;
    listStorageEndpointsMock.mockReturnValue(new Promise((resolve) => { resolveEndpoints = resolve; }));
    let reject!: (error: Error) => void;
    updateConnectionMock.mockImplementationOnce(() => new Promise((_, fail) => { reject = fail; })).mockResolvedValue(makeConnection());
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    try {
      render(<ProfilePage showConnectionsSection />);
      fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
      const preset = screen.getByRole("combobox", { name: "Configured endpoint" });
      expect(preset).toHaveValue("2");
      resolveEndpoints([{ id: 3, name: "Other", endpoint_url: "https://other.example.test", is_default: true }]);
      await waitFor(() => expect(preset).toBeEnabled());
      expect(preset).toHaveValue("2");
      fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
      expect(screen.queryByRole("dialog", { name: "Discard changes?" })).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Edit" }));
      const form = screen.getByRole("form", { name: "Edit private S3 connection" });
      fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Preserved private draft" } });
      fireEvent.submit(form);
      await waitFor(() => expect(updateConnectionMock).toHaveBeenCalledTimes(1));
      for (const control of form.querySelectorAll("input, select, button")) expect(control).toBeDisabled();
      expect(screen.getByRole("button", { name: "Back to connections" })).toBeDisabled();
      fireEvent.submit(form);
      expect(updateConnectionMock).toHaveBeenCalledTimes(1);
      reject(new Error("Fixture failure"));
      await waitFor(() => expect(screen.getByRole("button", { name: "Save" })).toBeEnabled());
      expect(screen.getByLabelText("Name")).toHaveValue("Preserved private draft");
      fireEvent.submit(form);
      await waitFor(() => expect(updateConnectionMock).toHaveBeenCalledTimes(2));
      expect(updateConnectionMock.mock.calls[1]).toEqual(updateConnectionMock.mock.calls[0]);
      expect(updateConnectionMock.mock.calls[0][1].storage_endpoint_id).toBe(2);
    } finally { consoleError.mockRestore(); }
  });

  it("shows validation error without disabling Create connection", async () => {
    render(<ProfilePage showSettingsCards={false} showConnectionsSection />);
    await screen.findByRole("table");

    fireEvent.click(screen.getByRole("button", { name: "Add connection" }));
    await screen.findByText("Add private S3 connection");

    const dialog = getWorkflowPage("Add private S3 connection");
    expect(
      within(dialog).getByText(
        "Configure endpoint access, credentials, and workspace availability for this private connection."
      )
    ).toBeInTheDocument();
    const nameInput = within(dialog).getByLabelText("Name");
    const tagInput = within(dialog).getByRole("textbox", { name: "Add a tag for this private connection" });
    const endpointHeading = within(dialog).getByText("Endpoint");
    expect(tagInput.parentElement?.parentElement?.className).toContain("min-h-10");
    expect(within(dialog).getByText("Tags")).toHaveAttribute("for", tagInput.id);
    expect(within(dialog).queryByText("Private tags are used for filtering and optional selector display.")).not.toBeInTheDocument();
    expectBefore(nameInput, tagInput);
    expectBefore(tagInput, endpointHeading);
    expect(within(dialog).getByRole("radio", { name: "Configured endpoint" })).toBeDisabled();
    expect(within(dialog).getByRole("radio", { name: "Custom endpoint" })).toBeChecked();
    expect(within(dialog).getByRole("combobox", { name: "Provider" })).toHaveValue("");

    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "private-connection" } });
    fireEvent.change(screen.getByLabelText("Endpoint URL"), { target: { value: "https://s3.private.example.test" } });
    fireEvent.change(screen.getByLabelText("Access key ID"), { target: { value: "AKIA-INVALID" } });
    const createSecretInput = screen.getByLabelText("Secret access key");
    expect(createSecretInput).toHaveAttribute("type", "password");
    fireEvent.change(createSecretInput, { target: { value: "SECRET-INVALID" } });

    await waitFor(() => {
      expect(validateConnectionCredentialsMock).toHaveBeenCalledTimes(1);
    }, { timeout: 3000 });
    const createValidationError = await screen.findByText("Invalid S3 credentials.");
    expect(createValidationError).toBeInTheDocument();
    expect(createValidationError).toHaveClass("border-rose-200");
    expect(screen.getByRole("button", { name: "Create connection" })).toBeEnabled();
  });

  it("hides credentials action in private connections table", async () => {
    listConnectionsMock.mockResolvedValue([makeConnection()]);

    render(<ProfilePage showSettingsCards={false} showConnectionsSection />);

    const connectionName = await screen.findByText("managed-connection");
    expect(connectionName.closest("td")).toHaveClass("ui-table-primary");
    expect(connectionName.closest("table")).toHaveClass("ui-data-table-fixed");
    expect(screen.queryByRole("button", { name: "Credentials" })).not.toBeInTheDocument();
  });

  it("keeps lifecycle and metadata editing after revocation while hiding sensitive controls", async () => {
    connectionPermissionsMock.canCreateManual = false;
    listConnectionsMock.mockResolvedValue([makeConnection()]);
    updateConnectionMock.mockResolvedValue(makeConnection({ name: "renamed" }));

    render(<ProfilePage showSettingsCards={false} showConnectionsSection />);

    await screen.findByText("managed-connection");
    expect(screen.queryByRole("button", { name: "Add connection" })).not.toBeInTheDocument();
    expect(listStorageEndpointsMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Deactivate" }));
    await waitFor(() => {
      expect(updateConnectionMock).toHaveBeenCalledWith(42, { is_active: false });
    });

    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const dialog = getWorkflowPage("Edit connection - managed-connection");
    expect(within(dialog).queryByText("Endpoint")).not.toBeInTheDocument();
    expect(within(dialog).queryByLabelText("Access key ID")).not.toBeInTheDocument();
    expect(within(dialog).getByText(/Endpoint, identity, and credentials are locked/)).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("heading", { name: "Discard changes?" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const reopenedDialog = getWorkflowPage("Edit connection - managed-connection");

    fireEvent.change(within(reopenedDialog).getByLabelText("Name"), { target: { value: "renamed" } });
    fireEvent.click(within(reopenedDialog).getByRole("button", { name: "Save" }));

    await waitFor(() => expect(updateConnectionMock).toHaveBeenCalledTimes(2));
    const [, payload] = updateConnectionMock.mock.calls[1] as [number, Record<string, unknown>];
    expect(payload).toMatchObject({
      name: "renamed",
      access_manager: false,
      access_browser: true,
    });
    expect(payload).not.toHaveProperty("storage_endpoint_id");
    expect(payload).not.toHaveProperty("endpoint_url");
    expect(payload).not.toHaveProperty("access_key_id");
    expect(payload).not.toHaveProperty("secret_access_key");
  });

  it("edits a managed connection by changing endpoint preset", async () => {
    listConnectionsMock.mockResolvedValue([makeConnection()]);
    listStorageEndpointsMock.mockResolvedValue([
      { id: 2, name: "Endpoint A", endpoint_url: "https://managed-a.example.test", is_default: true },
      { id: 3, name: "Endpoint B", endpoint_url: "https://managed-b.example.test", is_default: false },
    ]);
    updateConnectionMock.mockResolvedValue(makeConnection({ storage_endpoint_id: 3 }));

    render(<ProfilePage showSettingsCards={false} showConnectionsSection />);
    await screen.findByText("managed-connection");

    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    await screen.findByText("Edit connection - managed-connection");

    const dialog = getWorkflowPage("Edit connection - managed-connection");
    expect(
      within(dialog).getByText(
        "Manage endpoint access, credentials, and workspace availability for this private connection."
      )
    ).toBeInTheDocument();
    const presetRadio = within(dialog).getByRole("radio", { name: "Configured endpoint" }) as HTMLInputElement;
    expect(presetRadio.checked).toBe(true);
    expect(within(dialog).getByRole("radio", { name: "Custom endpoint" })).not.toBeChecked();
    const tagInput = within(dialog).getByRole("textbox", { name: "Add a tag for this private connection" });
    expect(tagInput.parentElement?.parentElement?.className).toContain("min-h-10");
    expect(within(dialog).getByText("Tags")).toHaveAttribute("for", tagInput.id);
    expect(within(dialog).queryByText("Private tags are used for filtering and optional selector display.")).not.toBeInTheDocument();
    expectBefore(within(dialog).getByLabelText("Name"), tagInput);
    expectBefore(tagInput, within(dialog).getByText("Endpoint"));
    expect(within(dialog).queryByRole("combobox", { name: "Provider" })).not.toBeInTheDocument();

    fireEvent.change(within(dialog).getByRole("combobox", { name: "Configured endpoint" }), { target: { value: "3" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(updateConnectionMock).toHaveBeenCalledTimes(1);
    });
    const [id, payload] = updateConnectionMock.mock.calls[0] as [number, Record<string, unknown>];
    expect(id).toBe(42);
    expect(payload).toMatchObject({
      name: "managed-connection",
      storage_endpoint_id: 3,
      access_manager: false,
      access_browser: true,
    });
    expect(payload).not.toHaveProperty("endpoint_url");
    expect(payload).not.toHaveProperty("access_key_id");
    expect(payload).not.toHaveProperty("secret_access_key");
  });

  it("updates credentials from edit modal in custom mode and keeps save non-blocking", async () => {
    listConnectionsMock.mockResolvedValue([makeConnection()]);
    listStorageEndpointsMock.mockResolvedValue([
      { id: 2, name: "Endpoint A", endpoint_url: "https://managed-a.example.test", is_default: true },
    ]);
    updateConnectionMock.mockResolvedValue(makeConnection({ storage_endpoint_id: null, endpoint_url: "https://custom.example.test" }));

    render(<ProfilePage showSettingsCards={false} showConnectionsSection />);
    await screen.findByText("managed-connection");

    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    await screen.findByText("Edit connection - managed-connection");

    const dialog = getWorkflowPage("Edit connection - managed-connection");
    fireEvent.click(within(dialog).getByLabelText("Custom endpoint"));
    const providerSelect = within(dialog).getByRole("combobox", { name: "Provider" });
    expect(providerSelect).toHaveValue("ceph");
    fireEvent.change(providerSelect, { target: { value: "minio" } });
    fireEvent.change(within(dialog).getByLabelText("Endpoint URL"), { target: { value: "https://custom.example.test" } });
    fireEvent.change(within(dialog).getByLabelText("Access key ID"), { target: { value: "AKIA-NEW" } });
    fireEvent.change(within(dialog).getByLabelText("Secret access key"), { target: { value: "SECRET-NEW" } });

    await waitFor(() => {
      expect(validateConnectionCredentialsMock).toHaveBeenCalled();
    }, { timeout: 3000 });
    const editValidationError = await within(dialog).findByText("Invalid S3 credentials.");
    expect(editValidationError).toBeInTheDocument();
    expect(editValidationError).toHaveClass("border-rose-200");

    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(updateConnectionMock).toHaveBeenCalledTimes(1);
    });
    const [, payload] = updateConnectionMock.mock.calls[0] as [number, Record<string, unknown>];
    expect(payload).toMatchObject({
      storage_endpoint_id: null,
      provider_hint: "minio",
      endpoint_url: "https://custom.example.test",
      access_key_id: "AKIA-NEW",
      secret_access_key: "SECRET-NEW",
    });
  });

  it("shows validation error when only one credential field is provided in edit modal", async () => {
    listConnectionsMock.mockResolvedValue([makeConnection()]);
    listStorageEndpointsMock.mockResolvedValue([
      { id: 2, name: "Endpoint A", endpoint_url: "https://managed-a.example.test", is_default: true },
    ]);

    render(<ProfilePage showSettingsCards={false} showConnectionsSection />);
    await screen.findByText("managed-connection");

    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    await screen.findByText("Edit connection - managed-connection");

    const dialog = getWorkflowPage("Edit connection - managed-connection");
    fireEvent.click(within(dialog).getByLabelText("Custom endpoint"));
    fireEvent.change(within(dialog).getByLabelText("Access key ID"), { target: { value: "AKIA-ONLY" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(
        within(dialog).getByText("Provide both access key ID and secret access key to update credentials.")
      ).toBeInTheDocument();
    });
    expect(updateConnectionMock).not.toHaveBeenCalled();
  });

  it("bulk disables selected private connections", async () => {
    listConnectionsMock.mockResolvedValue([
      makeConnection({ id: 41, name: "connection-a" }),
      makeConnection({ id: 42, name: "connection-b" }),
    ]);

    render(<ProfilePage showSettingsCards={false} showConnectionsSection />);
    await screen.findByText("connection-a");

    fireEvent.click(screen.getByLabelText("Select all filtered private connections"));
    fireEvent.click(screen.getByRole("button", { name: "Disable selected" }));

    await waitFor(() => {
      expect(updateConnectionMock).toHaveBeenCalledTimes(2);
    });
    expect(updateConnectionMock).toHaveBeenCalledWith(41, { is_active: false });
    expect(updateConnectionMock).toHaveBeenCalledWith(42, { is_active: false });
  });

  it("bulk activates selected private connections", async () => {
    listConnectionsMock.mockResolvedValue([
      makeConnection({ id: 41, name: "connection-a", is_active: false }),
      makeConnection({ id: 42, name: "connection-b", is_active: false }),
    ]);

    render(<ProfilePage showSettingsCards={false} showConnectionsSection />);
    await screen.findByText("connection-a");

    fireEvent.click(screen.getByLabelText("Select all filtered private connections"));
    fireEvent.click(screen.getByRole("button", { name: "Activate selected" }));

    await waitFor(() => {
      expect(updateConnectionMock).toHaveBeenCalledTimes(2);
    });
    expect(updateConnectionMock).toHaveBeenCalledWith(41, { is_active: true });
    expect(updateConnectionMock).toHaveBeenCalledWith(42, { is_active: true });
  });

  it("selects filtered connections across hidden paginated items", async () => {
    listConnectionsMock.mockResolvedValue(
      Array.from({ length: 12 }, (_, index) =>
        makeConnection({
          id: 100 + index,
          name: `connection-${index + 1}`,
        })
      )
    );

    render(<ProfilePage showSettingsCards={false} showConnectionsSection />);
    await screen.findByText("connection-12");

    fireEvent.click(screen.getByLabelText("Select all filtered private connections"));
    fireEvent.click(screen.getByRole("button", { name: "Disable selected" }));

    await waitFor(() => {
      expect(updateConnectionMock).toHaveBeenCalledTimes(12);
    });
    expect(updateConnectionMock).toHaveBeenCalledWith(100, { is_active: false });
    expect(updateConnectionMock).toHaveBeenCalledWith(111, { is_active: false });
  });

  it("clears private connection selection when changing page", async () => {
    listConnectionsMock.mockResolvedValue(
      Array.from({ length: 30 }, (_, index) =>
        makeConnection({
          id: 200 + index,
          name: `page-connection-${index + 1}`,
        })
      )
    );

    render(<ProfilePage showSettingsCards={false} showConnectionsSection />);
    await screen.findByText("page-connection-12");

    fireEvent.click(screen.getByLabelText("Select private connection page-connection-12"));
    expect(screen.getByRole("button", { name: "Disable selected" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    await waitFor(() => {
      expect(screen.queryByRole("button", { name: "Disable selected" })).not.toBeInTheDocument();
    });
  });

  it("bulk deletes selected private connections after confirmation", async () => {
    listConnectionsMock.mockResolvedValue([
      makeConnection({ id: 41, name: "connection-a" }),
      makeConnection({ id: 42, name: "connection-b" }),
    ]);

    render(<ProfilePage showSettingsCards={false} showConnectionsSection />);
    await screen.findByText("connection-a");

    fireEvent.click(screen.getByLabelText("Select all filtered private connections"));
    fireEvent.click(screen.getByRole("button", { name: "Delete selected" }));

    expect(screen.getByRole("heading", { name: "Delete selected private S3 connections?" })).toBeInTheDocument();
    expect(screen.getByText("Remote buckets and their objects will not be deleted.")).toBeInTheDocument();
    expect(deleteConnectionMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Delete selected connections" }));
    await waitFor(() => {
      expect(deleteConnectionMock).toHaveBeenCalledTimes(2);
    });
    expect(deleteConnectionMock).toHaveBeenCalledWith(41);
    expect(deleteConnectionMock).toHaveBeenCalledWith(42);
  });

  it("confirms a single private connection deletion with its context", async () => {
    listConnectionsMock.mockResolvedValue([
      makeConnection({ id: 41, name: "connection-a", endpoint_url: "https://s3.example.test" }),
    ]);

    render(<ProfilePage showSettingsCards={false} showConnectionsSection />);
    const connectionName = await screen.findByText("connection-a");
    const row = connectionName.closest("tr");
    expect(row).not.toBeNull();

    fireEvent.click(within(row!).getByRole("button", { name: "Delete" }));
    expect(screen.getByRole("heading", { name: "Delete private S3 connection?" })).toBeInTheDocument();
    expect(screen.getByText("https://s3.example.test")).toBeInTheDocument();
    expect(deleteConnectionMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("heading", { name: "Delete private S3 connection?" })).not.toBeInTheDocument();
  });

  it("retains legacy managed connections and warns about remote cleanup before deletion", async () => {
    listConnectionsMock.mockResolvedValue([
      makeConnection({ name: "legacy-connection", server_managed: true, managed_access_state: "active" }),
    ]);

    render(<ProfilePage showSettingsCards={false} showConnectionsSection />);
    const row = (await screen.findByText("legacy-connection")).closest("tr")!;
    expect(within(row).getByText("Legacy managed access")).toBeInTheDocument();
    fireEvent.click(within(row).getByRole("button", { name: "Delete" }));

    expect(screen.getByText("Cleanup of legacy managed access may delete remote access keys and identities.")).toBeInTheDocument();
    expect(screen.getByText("Remote buckets and their objects will not be deleted.")).toBeInTheDocument();
    expect(deleteConnectionMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  });

  it("keeps cleanup retry available for a retained legacy managed connection", async () => {
    connectionPermissionsMock.canCreateManual = false;
    listConnectionsMock.mockResolvedValue([
      makeConnection({ name: "legacy-pending", server_managed: true, managed_access_state: "cleanup_pending" }),
    ]);

    render(<ProfilePage showSettingsCards={false} showConnectionsSection />);
    const row = (await screen.findByText("legacy-pending")).closest("tr")!;
    expect(within(row).getByText("Legacy managed access - cleanup required")).toBeInTheDocument();
    fireEvent.click(within(row).getByRole("button", { name: "Retry cleanup" }));

    await waitFor(() => expect(retryManagedCleanupMock).toHaveBeenCalledWith(42));
    expect(await screen.findByText("Personal access cleanup completed.")).toBeInTheDocument();
  });

  it("saves the selector-tags preference to localStorage", async () => {
    render(<ProfilePage showConnectionsSection={false} />);

    await screen.findByText("Admin User");
    fireEvent.click(screen.getByRole("switch", { name: /show selector tags/i }));
    fireEvent.click(screen.getByRole("button", { name: "Save preferences" }));

    await waitFor(() => {
      expect(localStorage.getItem(SELECTOR_TAGS_PREFERENCE_KEY)).toBe("1");
    });
    expect(screen.getByText("Preferences saved.")).toHaveClass("border-emerald-200");
  });

  it("shows preference save failures with the shared error message treatment", async () => {
    const consoleErrorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    updateCurrentUserMock.mockRejectedValueOnce(new Error("Language save failed"));

    try {
      render(<ProfilePage showConnectionsSection={false} />);

      await screen.findByText("Admin User");
      fireEvent.click(screen.getByRole("switch", { name: /show selector tags/i }));
      fireEvent.click(screen.getByRole("button", { name: "Save preferences" }));

      const errorMessage = await screen.findByText("Unable to save your changes.");
      expect(errorMessage).toHaveClass("border-rose-200");
      expect(consoleErrorSpy).not.toHaveBeenCalled();
      expect(setThemeMock).not.toHaveBeenCalled();
    } finally {
      consoleErrorSpy.mockRestore();
    }
  });

  it("renders private connection tags and includes them in the filter", async () => {
    listConnectionsMock.mockResolvedValue([
      makeConnection({
        id: 41,
        name: "connection-a",
        tags: [
          { id: 1, label: "prod", color_key: "blue", scope: "standard" },
          { id: 2, label: "ops", color_key: "red", scope: "standard" },
        ],
      }),
      makeConnection({
        id: 42,
        name: "connection-b",
        tags: [{ id: 3, label: "test", color_key: "gray", scope: "standard" }],
      }),
    ]);

    render(<ProfilePage showSettingsCards={false} showConnectionsSection />);
    await screen.findByText("connection-a");
    expect(screen.getByText("prod")).toBeInTheDocument();
    expect(screen.getByText("ops")).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText("Name, endpoint, provider, tag..."), {
      target: { value: "ops" },
    });

    expect(screen.getByText("connection-a")).toBeInTheDocument();
    expect(screen.queryByText("connection-b")).not.toBeInTheDocument();
  });

  it("uses the inline private tag editor in the create modal", async () => {
    render(<ProfilePage showSettingsCards={false} showConnectionsSection />);
    await screen.findByRole("table");

    fireEvent.click(screen.getByRole("button", { name: "Add connection" }));
    await screen.findByText("Add private S3 connection");

    const dialog = getWorkflowPage("Add private S3 connection");
    const tagInput = within(dialog).getByRole("textbox", { name: "Add a tag for this private connection" });

    fireEvent.focus(tagInput);
    fireEvent.change(tagInput, {
      target: { value: "ops" },
    });
    fireEvent.click(await within(dialog).findByRole("button", { name: "Add tag ops" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Edit tag ops" }));

    expect(
      within(document.body).getByText("This tag belongs to your private-connection tag catalog.")
    ).toBeInTheDocument();

    fireEvent.change(tagInput, {
      target: { value: "team-a" },
    });
    fireEvent.keyDown(tagInput, { key: "Enter", code: "Enter" });

    expect(within(dialog).getAllByText("team-a").length).toBeGreaterThan(0);
  });
});

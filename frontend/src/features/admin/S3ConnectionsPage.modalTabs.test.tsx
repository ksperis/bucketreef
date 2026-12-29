import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, createMemoryRouter, RouterProvider, useNavigate } from "react-router-dom";
import S3ConnectionsPage from "./S3ConnectionsPage";
import { setSessionUserCache } from "../../utils/workspaces";
import type { S3ConnectionAdminItem } from "../../api/s3ConnectionsAdmin";
import type { TagColorKey, TagDefinitionSummary, TagScope } from "../../api/tags";

const listAdminS3ConnectionsMock = vi.fn();
const createAdminS3ConnectionMock = vi.fn();
const updateAdminS3ConnectionMock = vi.fn();
const deleteAdminS3ConnectionMock = vi.fn();
const validateAdminS3ConnectionCredentialsMock = vi.fn();

const listUserOptionsMock = vi.fn();
const listGroupOptionsMock = vi.fn();
const listStorageEndpointsMock = vi.fn();
const listAdminTagDefinitionsMock = vi.fn();

function expectBefore(first: Element, second: Element) {
  expect(Boolean(first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
}

function getWorkflowPage(title: string): HTMLElement {
  const page = screen.getByRole("heading", { name: title }).closest(".workflow-page");
  if (!page) {
    throw new Error(`Workflow page not found: ${title}`);
  }
  return page as HTMLElement;
}

const makeTag = (
  id: number,
  label: string,
  color_key: TagColorKey = "neutral",
  scope: TagScope = "standard",
): TagDefinitionSummary => ({
  id,
  label,
  color_key,
  scope,
});

vi.mock("../../api/s3ConnectionsAdmin", () => ({
  listAdminS3Connections: (params?: unknown) => listAdminS3ConnectionsMock(params),
  createAdminS3Connection: (payload: unknown) => createAdminS3ConnectionMock(payload),
  updateAdminS3Connection: (id: number, payload: unknown) => updateAdminS3ConnectionMock(id, payload),
  deleteAdminS3Connection: (id: number) => deleteAdminS3ConnectionMock(id),
  validateAdminS3ConnectionCredentials: (payload: unknown) => validateAdminS3ConnectionCredentialsMock(payload),
}));

vi.mock("../../api/users", () => ({
  listUserOptions: (params?: unknown) => listUserOptionsMock(params),
}));

vi.mock("../../api/groups", () => ({
  listGroupOptions: (params?: unknown) => listGroupOptionsMock(params),
}));

vi.mock("../../api/storageEndpoints", () => ({
  listStorageEndpoints: () => listStorageEndpointsMock(),
}));

vi.mock("../../api/tags", () => ({
  listAdminTagDefinitions: (domain: unknown) => listAdminTagDefinitionsMock(domain),
  listPrivateConnectionTagDefinitions: vi.fn(),
}));

const makeConnection = (
  id: number,
  overrides: Partial<S3ConnectionAdminItem> = {},
): S3ConnectionAdminItem => ({
  id,
  name: `connection-${id}`,
  tags: [makeTag(701, "shared", "sky")],
  storage_endpoint_id: null,
  endpoint_url: `https://endpoint-${id}.example.test`,
  is_active: true,
  execution_status: "ready",
  remediation_reason: null,
  capabilities: {},
  rgw_user_uid: null,
  rgw_tenant: null,
  rgw_account_id: null,
  provider_hint: null,
  region: null,
  force_path_style: false,
  verify_tls: true,
  allow_activity_history: null,
  created_by_user_id: 99,
  created_by_email: "owner@example.com",
  created_by_full_name: null,
  created_by_avatar: null,
  user_count: 1,
  user_details: [{
    id: 11,
    email: "u11@example.com",
    manager_access: true,
    browser_access: false,
    full_name: null,
    avatar: null,
  }],
  group_details: [],
  last_used_at: null,
  created_at: null,
  updated_at: null,
  ...overrides,
});

function renderPage() {
  return render(<MemoryRouter><S3ConnectionsPage /></MemoryRouter>);
}

function NavigationProbe() {
  const navigate = useNavigate();
  return <button onClick={() => navigate("/elsewhere")}>Go elsewhere</button>;
}

function renderWithRouter() {
  const router = createMemoryRouter([
    { path: "/admin/s3-connections", element: <><S3ConnectionsPage /><NavigationProbe /></> },
    { path: "/elsewhere", element: <div>Elsewhere page</div> },
  ], { initialEntries: ["/admin/s3-connections"] });
  render(<RouterProvider router={router} />);
  return router;
}

describe("S3ConnectionsPage modal tabs", () => {
  beforeEach(() => {
    vi.clearAllMocks();

    setSessionUserCache({ id: 1 });

    listAdminS3ConnectionsMock.mockResolvedValue({
      items: [makeConnection(1)],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    listUserOptionsMock.mockResolvedValue({
      items: [
        { id: 11, email: "u11@example.com" },
        { id: 12, email: "u12@example.com" },
        { id: 13, email: "u13@example.com" },
        { id: 99, email: "owner@example.com" },
      ],
      total: 4,
      page: 1,
      page_size: 10,
      has_next: false,
    });
    listGroupOptionsMock.mockResolvedValue({
      items: [
        { id: 31, name: "Storage Operators" },
        { id: 32, name: "Data Readers" },
      ],
      total: 2,
      page: 1,
      page_size: 10,
      has_next: false,
    });

    listStorageEndpointsMock.mockResolvedValue([]);
    listAdminTagDefinitionsMock.mockResolvedValue([makeTag(701, "shared", "sky"), makeTag(702, "prod")]);

    createAdminS3ConnectionMock.mockResolvedValue(makeConnection(2));
    updateAdminS3ConnectionMock.mockResolvedValue(makeConnection(1));
    deleteAdminS3ConnectionMock.mockResolvedValue(undefined);
    validateAdminS3ConnectionCredentialsMock.mockResolvedValue({
      ok: true,
      severity: "success",
      message: "Credentials valid",
    });

  });

  afterEach(() => {
    setSessionUserCache(null);
  });

  it("returns to General and focuses an invalid field from an association tab", async () => {
    renderPage();
    await screen.findByText("connection-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByLabelText("Endpoint URL"), { target: { value: "invalid-url" } });
    fireEvent.click(screen.getByRole("tab", { name: "User access" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    const url = screen.getByLabelText("Endpoint URL");
    expect(url).toHaveAccessibleDescription("Enter a valid endpoint URL.");
    await waitFor(() => expect(url).toHaveFocus());
    expect(updateAdminS3ConnectionMock).not.toHaveBeenCalled();
    fireEvent.change(url, { target: { value: "https://corrected.example.test" } });
    expect(url).not.toHaveAttribute("aria-invalid", "true");
  });

  it("freezes the shared draft and association tabs until an identical retry completes", async () => {
    let reject!: (error: Error) => void;
    updateAdminS3ConnectionMock.mockImplementationOnce(() => new Promise((_, fail) => { reject = fail; }));
    renderPage();
    await screen.findByText("connection-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const form = screen.getByRole("form", { name: "Edit S3 connection" });
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Retained draft" } });
    fireEvent.submit(form);
    await waitFor(() => expect(updateAdminS3ConnectionMock).toHaveBeenCalledTimes(1));
    for (const control of form.querySelectorAll("input, select, button")) expect(control).toBeDisabled();
    expect(screen.getByRole("button", { name: "Back to connections" })).toBeDisabled();
    fireEvent.submit(form);
    expect(updateAdminS3ConnectionMock).toHaveBeenCalledTimes(1);
    reject(new Error("Fixture update failed"));
    await screen.findByText("Fixture update failed");
    expect(screen.getByLabelText("Name")).toHaveValue("Retained draft");
    fireEvent.submit(form);
    await waitFor(() => expect(updateAdminS3ConnectionMock).toHaveBeenCalledTimes(2));
    expect(updateAdminS3ConnectionMock.mock.calls[1]).toEqual(updateAdminS3ConnectionMock.mock.calls[0]);
    await waitFor(() => expect(screen.getByRole("form", { name: "Edit S3 connection" })).toBeInTheDocument());
    expect(screen.getByRole("button", { name: "Done" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
  });

  it("renders direct UI users and UI groups in the combined listing column", async () => {
    listAdminS3ConnectionsMock.mockResolvedValueOnce({
      items: [
        makeConnection(1, {
          user_details: [{
            id: 11,
            email: "u11@example.com",
            manager_access: true,
            browser_access: false,
            full_name: null,
            avatar: null,
          }],
          group_details: [{ id: 31, name: "Storage Operators", description: null, avatar: null, manager_access: true, browser_access: false }],
        }),
      ],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();

    expect(await screen.findByRole("columnheader", { name: "UI Users / Groups" })).toBeInTheDocument();
    const table = screen.getByRole("table");
    expect(table).toHaveClass("responsive-data-table");
    const connectionName = await within(table).findByText("connection-1");
    expect(connectionName.closest("td")).toHaveAttribute("data-mobile-primary", "true");
    expect(within(table).getByText("https://endpoint-1.example.test").closest("td")).toHaveAttribute("data-label", "Endpoint");
    expect(within(table).getByText("Active").closest("td")).toHaveAttribute("data-label", "Status");
    expect(within(table).getByTitle("owner@example.com").closest("td")).toHaveAttribute("data-label", "Created by");
    const associations = await screen.findByLabelText("2 linked principals");
    expect(associations).toHaveAccessibleDescription(
      "Linked principals (2)\nUI user: u11@example.com\nUI group: Storage Operators",
    );
    expect(associations).toBeInTheDocument();
    expect(associations.querySelector(".rounded-lg")).toBeInTheDocument();
    expect(associations.closest("td")).toHaveAttribute("data-label", "UI Users / Groups");
    expect(within(table).getByRole("button", { name: "Edit" }).closest("td")).toHaveAttribute("data-mobile-actions", "true");
  });

  it("remediates a connection through the canonical update request", async () => {
    listAdminS3ConnectionsMock.mockResolvedValue({
      items: [
        makeConnection(1, {
          execution_status: "remediation_required",
          remediation_reason: "Manager access requires explicit activation",
          is_active: false,
        }),
      ],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "Activate in Manager" }));

    await waitFor(() => {
      expect(updateAdminS3ConnectionMock).toHaveBeenCalledWith(1, {
        remediation_action: "activate_manager",
      });
    });
  });

  it("keeps linked UI user selections across tabs and submits user_ids", async () => {
    renderPage();

    await screen.findByText("connection-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));

    const generalTab = await screen.findByRole("tab", { name: "General" });
    const usersTab = screen.getByRole("tab", { name: "User access" });
    expect(screen.queryByRole("button", { name: "Tags" })).not.toBeInTheDocument();
    const dialog = getWorkflowPage("Edit connection · connection-1");
    expect(
      within(dialog).getByText(
        "Manage endpoint access, credentials, workspace availability, and UI associations for this S3 connection."
      )
    ).toBeInTheDocument();
    const tagInput = within(dialog).getByRole("textbox", { name: "Add a tag for this S3 connection" });
    expect(tagInput).toBeInTheDocument();
    expect(tagInput.parentElement?.parentElement?.className).toContain("min-h-10");
    const tagLabel = within(dialog).getByText("Tags");
    expect(tagLabel).toHaveAttribute("for", tagInput.id);
    expect(tagLabel.parentElement).toHaveClass("flex", "flex-col", "gap-1");
    expect(
      within(dialog).queryByText("Shared tags are reused across accounts, S3 users and shared connections in the admin-managed domain.")
    ).not.toBeInTheDocument();
    expectBefore(within(dialog).getByDisplayValue("connection-1"), tagInput);
    expectBefore(tagInput, within(dialog).getByText("Endpoint"));
    expect(within(dialog).getByRole("radio", { name: "Configured endpoint" })).toBeDisabled();
    expect(within(dialog).getByRole("radio", { name: "Custom endpoint" })).toBeChecked();
    expect(within(dialog).getByRole("combobox", { name: "Provider" })).toHaveValue("");

    fireEvent.click(usersTab);

    fireEvent.click(screen.getByRole("button", { name: "Add UI users" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "u13@example.com" }));
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));

    fireEvent.click(generalTab);
    fireEvent.click(usersTab);
    expect(screen.getByText("u13@example.com")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(updateAdminS3ConnectionMock).toHaveBeenCalled();
    });

    expect(updateAdminS3ConnectionMock).toHaveBeenCalledWith(
      1,
      expect.objectContaining({
        tags: [expect.objectContaining({ label: "shared", color_key: "sky" })],
        user_ids: [11, 13],
      })
    );
  });

  it("links each shared connection to its filtered access review", async () => {
    renderPage();
    expect(await screen.findByRole("link", { name: "Review access" })).toHaveAttribute(
      "href",
      "/admin/access-audit?scope=s3_connection&target_id=1",
    );
  });

  it("updates metadata and credentials through one Admin request", async () => {
    renderPage();

    await screen.findByText("connection-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));

    const dialog = getWorkflowPage("Edit connection · connection-1");
    fireEvent.change(within(dialog).getByLabelText("Name"), {
      target: { value: "connection-updated" },
    });
    fireEvent.change(within(dialog).getByLabelText("Access key ID"), {
      target: { value: " UPDATED-ACCESS " },
    });
    fireEvent.change(within(dialog).getByLabelText("Secret access key"), {
      target: { value: " UPDATED-SECRET " },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(updateAdminS3ConnectionMock).toHaveBeenCalledTimes(1);
    });
    expect(updateAdminS3ConnectionMock).toHaveBeenCalledWith(
      1,
      expect.objectContaining({
        name: "connection-updated",
        credentials: {
          access_key_id: "UPDATED-ACCESS",
          secret_access_key: "UPDATED-SECRET",
        },
      }),
    );
  });

  it("keeps linked UI group selections across tabs and submits group_ids", async () => {
    renderPage();

    await screen.findByText("connection-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));

    fireEvent.click(await screen.findByRole("tab", { name: "User access" }));
    expect(screen.getByText("u11@example.com")).toBeInTheDocument();
    expect(screen.queryByText("Storage Operators")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Add UI groups" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Storage Operators" }));
    fireEvent.click(screen.getByRole("button", { name: "Add selected" }));

    fireEvent.click(screen.getByRole("tab", { name: "General" }));
    fireEvent.click(screen.getByRole("tab", { name: "User access" }));
    expect(screen.getByText("Storage Operators")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(updateAdminS3ConnectionMock).toHaveBeenCalled();
    });

    expect(updateAdminS3ConnectionMock).toHaveBeenCalledWith(
      1,
      expect.objectContaining({
        group_ids: [31],
      })
    );
  });

  it("keeps users tab actions enabled for shared-only admin connections", async () => {
    renderPage();

    await screen.findByText("connection-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));

    fireEvent.click(screen.getByRole("tab", { name: "User access" }));
    expect(screen.getByRole("button", { name: "Add UI users" })).toBeEnabled();
    const removeButtons = screen.getAllByRole("button", { name: "Remove" });
    removeButtons.forEach((button) => expect(button).toBeEnabled());
    expect(screen.queryByText("Linked UI users are available only for shared visibility.")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Private (owner only)")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Public (visible to all)")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "General" }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "connection-1 updated" } });
    fireEvent.click(screen.getByRole("tab", { name: "User access" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(updateAdminS3ConnectionMock).toHaveBeenCalled();
    });

    expect(updateAdminS3ConnectionMock).toHaveBeenCalledWith(
      1,
      expect.objectContaining({ user_ids: [11] }),
    );
  });

  it("resets edit tab and add-user panel when closing then reopening", async () => {
    renderPage();

    await screen.findByText("connection-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));

    fireEvent.click(await screen.findByRole("tab", { name: "User access" }));
    fireEvent.click(screen.getByRole("button", { name: "Add UI users" }));
    expect(screen.getByPlaceholderText("Search...")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "General" }));
    fireEvent.click(screen.getByRole("button", { name: "Done" }));

    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    await within(getWorkflowPage("Edit connection · connection-1")).findByText("Endpoint");

    fireEvent.click(screen.getByRole("tab", { name: "User access" }));
    expect(screen.getByRole("button", { name: "Add UI users" })).toBeInTheDocument();
    expect(screen.queryByPlaceholderText("Search...")).not.toBeInTheDocument();
  });

  it("creates a shared connection with tags", async () => {
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "Add connection" }));
    await screen.findByRole("heading", { name: "Add S3 connection" });

    const dialog = getWorkflowPage("Add S3 connection");
    expect(
      within(dialog).getByText(
        "Configure endpoint access, credentials, and workspace availability for this S3 connection."
      )
    ).toBeInTheDocument();
    const nameInput = dialog.querySelector("input[required]") as HTMLInputElement | null;
    if (!nameInput) {
      throw new Error("Name input not found");
    }
    expect(nameInput).toHaveClass("ui-control");

    fireEvent.change(nameInput, { target: { value: "tagged-shared-connection" } });
    const tagInput = within(dialog).getByRole("textbox", { name: "Add a tag for this S3 connection" });
    expect(tagInput.parentElement?.parentElement?.className).toContain("min-h-10");
    const tagLabel = within(dialog).getByText("Tags");
    expect(tagLabel).toHaveAttribute("for", tagInput.id);
    expect(tagLabel.parentElement).toHaveClass("flex", "flex-col", "gap-1");
    expect(
      within(dialog).queryByText("Shared tags are reused across accounts, S3 users and shared connections in the admin-managed domain.")
    ).not.toBeInTheDocument();
    expectBefore(nameInput, tagInput);
    expectBefore(tagInput, within(dialog).getByText("Endpoint"));
    expect(within(dialog).getByRole("radio", { name: "Configured endpoint" })).toBeDisabled();
    expect(within(dialog).getByRole("radio", { name: "Custom endpoint" })).toBeChecked();
    const providerSelect = within(dialog).getByRole("combobox", { name: "Provider" });
    expect(providerSelect).toHaveClass("ui-control");
    expect(within(dialog).getByLabelText("Endpoint URL")).toHaveClass("ui-control");
    expect(within(dialog).getByLabelText("Access key ID")).toHaveClass("ui-control");
    expect(within(dialog).getByLabelText("Secret access key")).toHaveClass("ui-control");
    expect(providerSelect).toHaveValue("");
    fireEvent.change(providerSelect, { target: { value: "aws" } });
    fireEvent.change(tagInput, {
      target: { value: "finance" },
    });
    fireEvent.keyDown(tagInput, { key: "Enter", code: "Enter" });
    fireEvent.change(within(dialog).getByPlaceholderText("https://s3.example.com"), {
      target: { value: "https://tagged.example.test" },
    });
    const textInputs = dialog.querySelectorAll("input:not([type='radio']):not([type='checkbox'])");
    fireEvent.change(textInputs[textInputs.length - 2] as HTMLInputElement, { target: { value: "AKIA-TAGGED" } });
    fireEvent.change(textInputs[textInputs.length - 1] as HTMLInputElement, { target: { value: "SECRET-TAGGED" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Create" }));

    await waitFor(() => {
      expect(createAdminS3ConnectionMock).toHaveBeenCalled();
    });
    expect(createAdminS3ConnectionMock).toHaveBeenCalledWith(
      expect.objectContaining({
        name: "tagged-shared-connection",
        provider_hint: "aws",
        tags: [expect.objectContaining({ label: "finance", color_key: "neutral" })],
      })
    );
  });

  it("hides provider for admin connections using an existing endpoint", async () => {
    listStorageEndpointsMock.mockResolvedValue([
      { id: 7, name: "Endpoint A", endpoint_url: "https://endpoint-a.example.test", is_default: true },
    ]);
    listAdminS3ConnectionsMock.mockResolvedValue({
      items: [makeConnection(7, { storage_endpoint_id: 7, endpoint_url: "https://endpoint-a.example.test" })],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();

    await screen.findByText("connection-7");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));

    const dialog = getWorkflowPage("Edit connection · connection-7");
    await within(dialog).findByText("Endpoint");
    expect(within(dialog).getByRole("radio", { name: "Configured endpoint" })).toBeChecked();
    expect(within(dialog).getByRole("radio", { name: "Custom endpoint" })).not.toBeChecked();
    expect(within(dialog).queryByRole("combobox", { name: "Provider" })).not.toBeInTheDocument();
  });
  it("keeps single-deletion failures in a protected confirmation", async () => {
    deleteAdminS3ConnectionMock.mockRejectedValueOnce(new Error("Connection is in use"));
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    const dialog = within(screen.getByRole("dialog", { name: "Delete: connection-1" }));
    expect(deleteAdminS3ConnectionMock).not.toHaveBeenCalled();
    fireEvent.click(dialog.getByRole("button", { name: "Delete" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent("Connection is in use");
    let resolve!: () => void;
    deleteAdminS3ConnectionMock.mockReturnValueOnce(new Promise<void>(done => { resolve = done; }));
    const confirm = dialog.getByRole("button", { name: "Delete" });
    fireEvent.click(confirm);
    fireEvent.click(confirm);
    expect(dialog.getByRole("button", { name: "Cancel" })).toBeDisabled();
    expect(dialog.getByRole("button", { name: "Close modal" })).toBeDisabled();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(deleteAdminS3ConnectionMock).toHaveBeenCalledTimes(2);
    expect(deleteAdminS3ConnectionMock).toHaveBeenLastCalledWith(1);
    await act(async () => resolve());
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("retains only failed connections for an explicitly confirmed bulk retry", async () => {
    listAdminS3ConnectionsMock.mockResolvedValue({ items: [makeConnection(1), makeConnection(2)], total: 2, page: 1, page_size: 25, has_next: false });
    deleteAdminS3ConnectionMock.mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error("Denied"));
    renderPage();
    await screen.findByText("connection-2");
    fireEvent.click(screen.getByRole("checkbox", { name: "Select connection connection-1" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Select connection connection-2" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete selected" }));
    const dialog = within(screen.getByRole("dialog", { name: "Delete selected (2)" }));
    expect(deleteAdminS3ConnectionMock).not.toHaveBeenCalled();
    fireEvent.click(dialog.getByRole("button", { name: "Delete selected connections" }));
    await screen.findByText("1 connection could not be deleted.");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Select connection connection-1" })).not.toBeChecked();
    expect(screen.getByRole("checkbox", { name: "Select connection connection-2" })).toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "Delete selected" }));
    fireEvent.click(within(screen.getByRole("dialog", { name: "Delete selected (1)" })).getByRole("button", { name: "Delete selected connections" }));
    await waitFor(() => expect(deleteAdminS3ConnectionMock.mock.calls).toEqual([[1], [2], [2]]));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("blocks cross-page navigation while a connection edit is dirty and discards on confirm", async () => {
    const router = renderWithRouter();
    await screen.findByText("connection-1");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    const url = await screen.findByLabelText("Endpoint URL");
    fireEvent.change(url, { target: { value: "https://changed.example.test" } });

    fireEvent.click(screen.getByRole("button", { name: "Go elsewhere" }));
    const dialog = await screen.findByRole("dialog", { name: "Discard changes?" });
    expect(router.state.location.pathname).toBe("/admin/s3-connections");

    fireEvent.click(within(dialog).getByRole("button", { name: "Keep editing" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Discard changes?" })).not.toBeInTheDocument());
    expect(router.state.location.pathname).toBe("/admin/s3-connections");
    expect(screen.getByLabelText("Endpoint URL")).toHaveValue("https://changed.example.test");

    fireEvent.click(screen.getByRole("button", { name: "Go elsewhere" }));
    const confirmDialog = await screen.findByRole("dialog", { name: "Discard changes?" });
    fireEvent.click(within(confirmDialog).getByRole("button", { name: "Discard changes" }));
    expect(await screen.findByText("Elsewhere page")).toBeInTheDocument();
    expect(screen.queryByLabelText("Endpoint URL")).not.toBeInTheDocument();
  });

  it("blocks cross-page navigation while a new connection draft is dirty", async () => {
    const router = renderWithRouter();
    await screen.findByText("connection-1");
    fireEvent.click(await screen.findByRole("button", { name: "Add connection" }));
    const name = within(getWorkflowPage("Add S3 connection")).getByLabelText("Name");
    fireEvent.change(name, { target: { value: "draft-connection" } });

    fireEvent.click(screen.getByRole("button", { name: "Go elsewhere" }));
    const dialog = await screen.findByRole("dialog", { name: "Discard changes?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Keep editing" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Discard changes?" })).not.toBeInTheDocument());
    expect(within(getWorkflowPage("Add S3 connection")).getByLabelText("Name")).toHaveValue("draft-connection");
    expect(router.state.location.pathname).toBe("/admin/s3-connections");
  });

  it("navigates away without confirmation when no connection draft is dirty", async () => {
    renderWithRouter();
    await screen.findByText("connection-1");
    fireEvent.click(screen.getByRole("button", { name: "Go elsewhere" }));
    expect(await screen.findByText("Elsewhere page")).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Discard changes?" })).not.toBeInTheDocument();
  });

});

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import S3ConnectionsPage from "./S3ConnectionsPage";
import { setSessionUserCache } from "../../utils/workspaces";
import type { S3ConnectionAdminItem } from "../../api/s3ConnectionsAdmin";
import { ApiError } from "../../api/client";

const listAdminS3ConnectionsMock = vi.fn();
const createAdminS3ConnectionMock = vi.fn();
const updateAdminS3ConnectionMock = vi.fn();
const deleteAdminS3ConnectionMock = vi.fn();
const validateAdminS3ConnectionCredentialsMock = vi.fn();
const listUserOptionsMock = vi.fn();
const listGroupOptionsMock = vi.fn();
const listStorageEndpointsMock = vi.fn();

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

const makeConnection = (
  id: number,
  overrides: Partial<S3ConnectionAdminItem> = {},
): S3ConnectionAdminItem => ({
  id,
  name: `connection-${id}`,
  tags: [],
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
  created_by_user_id: 1,
  created_by_email: "owner@example.test",
  created_by_full_name: null,
  created_by_avatar: null,
  user_count: 0,
  user_details: [],
  group_details: [],
  last_used_at: null,
  created_at: null,
  updated_at: null,
  ...overrides,
});

const renderPage = () => render(
  <MemoryRouter>
    <S3ConnectionsPage />
  </MemoryRouter>
);

describe("S3ConnectionsPage live validation", () => {
  beforeEach(() => {
    listAdminS3ConnectionsMock.mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 25,
      has_next: false,
    });
    listUserOptionsMock.mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 25,
      has_next: false,
    });
    listGroupOptionsMock.mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 25,
      has_next: false,
    });
    listStorageEndpointsMock.mockResolvedValue([]);
    validateAdminS3ConnectionCredentialsMock.mockResolvedValue({
      ok: false,
      severity: "error",
      code: "InvalidAccessKeyId",
      message: "Invalid S3 credentials.",
    });
    updateAdminS3ConnectionMock.mockResolvedValue(makeConnection(1));
    deleteAdminS3ConnectionMock.mockResolvedValue(undefined);
    setSessionUserCache({ id: 1 });
  });

  afterEach(() => {
    vi.clearAllMocks();
    setSessionUserCache(null);
    localStorage.clear();
  });

  it("shows validation error without disabling Create", async () => {
    renderPage();
    await screen.findByRole("button", { name: "Add connection" });

    fireEvent.click(screen.getByRole("button", { name: "Add connection" }));
    await screen.findByRole("heading", { name: "Add S3 connection" });
    fireEvent.click(screen.getByLabelText("Custom endpoint"));

    const createButton = screen.getByRole("button", { name: "Create" });
    const form = createButton.closest("form");
    if (!form) {
      throw new Error("Create modal form not found");
    }
    const textInputs = Array.from(form.querySelectorAll("input")).filter(
      (input) => input.type !== "radio" && input.type !== "checkbox"
    );
    const nameInput = textInputs[0];
    const endpointInput = textInputs.find((input) => input.placeholder === "https://s3.example.com");
    const accessKeyInput = textInputs[textInputs.length - 2];
    const secretKeyInput = textInputs[textInputs.length - 1];
    if (!nameInput || !endpointInput || !accessKeyInput || !secretKeyInput) {
      throw new Error("Expected create modal inputs were not found");
    }

    fireEvent.change(nameInput, { target: { value: "my-connection" } });
    fireEvent.change(endpointInput, { target: { value: "https://s3.example.test" } });
    fireEvent.change(accessKeyInput, { target: { value: "AKIA-INVALID" } });
    fireEvent.change(secretKeyInput, { target: { value: "SECRET-INVALID" } });

    await waitFor(() => {
      expect(validateAdminS3ConnectionCredentialsMock).toHaveBeenCalledTimes(1);
    }, { timeout: 3000 });
    const validationError = await screen.findByText("Invalid S3 credentials.");
    expect(validationError).toBeInTheDocument();
    expect(validationError).toHaveClass("border-rose-200");
    expect(createButton).toBeEnabled();
  });

  it("deactivates selected connections in bulk", async () => {
    listAdminS3ConnectionsMock.mockResolvedValue({
      items: [makeConnection(1), makeConnection(2)],
      total: 2,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();
    await screen.findByText("connection-1");

    fireEvent.click(screen.getByLabelText("Select connection connection-1"));
    fireEvent.click(screen.getByLabelText("Select connection connection-2"));
    fireEvent.click(screen.getByRole("button", { name: "Disable selected" }));

    await waitFor(() => {
      expect(updateAdminS3ConnectionMock).toHaveBeenCalledTimes(2);
    });
    expect(updateAdminS3ConnectionMock).toHaveBeenCalledWith(1, { is_active: false });
    expect(updateAdminS3ConnectionMock).toHaveBeenCalledWith(2, { is_active: false });
  });

  it("activates selected connections in bulk", async () => {
    listAdminS3ConnectionsMock.mockResolvedValue({
      items: [makeConnection(1, { is_active: false }), makeConnection(2, { is_active: false })],
      total: 2,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();
    await screen.findByText("connection-1");

    fireEvent.click(screen.getByLabelText("Select connection connection-1"));
    fireEvent.click(screen.getByLabelText("Select connection connection-2"));
    fireEvent.click(screen.getByRole("button", { name: "Activate selected" }));

    await waitFor(() => {
      expect(updateAdminS3ConnectionMock).toHaveBeenCalledTimes(2);
    });
    expect(updateAdminS3ConnectionMock).toHaveBeenCalledWith(1, { is_active: true });
    expect(updateAdminS3ConnectionMock).toHaveBeenCalledWith(2, { is_active: true });
  });

  it("selects all filtered connections across paginated hidden items", async () => {
    listAdminS3ConnectionsMock.mockImplementation((params?: { page?: number; page_size?: number }) => {
      if (params?.page_size === 200 && params?.page === 2) {
        return Promise.resolve({
          items: [makeConnection(3)],
          total: 3,
          page: 2,
          page_size: 200,
          has_next: false,
        });
      }
      if (params?.page_size === 200) {
        return Promise.resolve({
          items: [makeConnection(1), makeConnection(2)],
          total: 3,
          page: 1,
          page_size: 200,
          has_next: true,
        });
      }
      return Promise.resolve({
        items: [makeConnection(1), makeConnection(2)],
        total: 3,
        page: params?.page ?? 1,
        page_size: params?.page_size ?? 25,
        has_next: true,
      });
    });

    renderPage();
    await screen.findByText("connection-1");

    fireEvent.click(screen.getByLabelText("Select all filtered connections"));
    await screen.findByRole("button", { name: "Disable selected" });
    fireEvent.click(screen.getByRole("button", { name: "Disable selected" }));

    await waitFor(() => {
      expect(updateAdminS3ConnectionMock).toHaveBeenCalledTimes(3);
    });
    expect(updateAdminS3ConnectionMock).toHaveBeenCalledWith(1, { is_active: false });
    expect(updateAdminS3ConnectionMock).toHaveBeenCalledWith(2, { is_active: false });
    expect(updateAdminS3ConnectionMock).toHaveBeenCalledWith(3, { is_active: false });
  });

  it("uses remediation activation for selected remediation-required connections on hidden pages", async () => {
    const firstPage = Array.from({ length: 200 }, (_, index) => makeConnection(index + 1, { is_active: false }));
    listAdminS3ConnectionsMock.mockImplementation((params?: { page?: number; page_size?: number }) => {
      if (params?.page_size === 200 && params?.page === 2) {
        return Promise.resolve({
          items: [makeConnection(201, { is_active: false, execution_status: "remediation_required" })],
          total: 201,
          page: 2,
          page_size: 200,
          has_next: false,
        });
      }
      if (params?.page_size === 200) {
        return Promise.resolve({
          items: firstPage,
          total: 201,
          page: 1,
          page_size: 200,
          has_next: true,
        });
      }
      return Promise.resolve({
        items: firstPage.slice(0, 25),
        total: 201,
        page: params?.page ?? 1,
        page_size: params?.page_size ?? 25,
        has_next: true,
      });
    });

    renderPage();
    await screen.findByText("connection-1");
    fireEvent.click(screen.getByLabelText("Select all filtered connections"));
    fireEvent.click(await screen.findByRole("button", { name: "Activate selected" }));

    await waitFor(() => expect(updateAdminS3ConnectionMock).toHaveBeenCalledTimes(201));
    expect(updateAdminS3ConnectionMock).toHaveBeenCalledWith(201, { remediation_action: "activate_manager" });
  });

  it("reports and refreshes earlier successes when bulk activation step-up is cancelled", async () => {
    listAdminS3ConnectionsMock.mockResolvedValue({
      items: [makeConnection(1, { is_active: false }), makeConnection(2, { is_active: false })],
      total: 2,
      page: 1,
      page_size: 25,
      has_next: false,
    });
    updateAdminS3ConnectionMock
      .mockResolvedValueOnce(makeConnection(1, { is_active: true }))
      .mockRejectedValueOnce(new ApiError("Request failed", {
        response: {
          status: 403,
          data: { detail: "Recent WebAuthn verification required" },
          headers: {},
        },
      }));

    renderPage();
    await screen.findByText("connection-1");
    fireEvent.click(screen.getByLabelText("Select connection connection-1"));
    fireEvent.click(screen.getByLabelText("Select connection connection-2"));
    fireEvent.click(screen.getByRole("button", { name: "Activate selected" }));

    const verificationDialog = await screen.findByRole("dialog", { name: "Verify with passkey" });
    fireEvent.click(within(verificationDialog).getByRole("button", { name: "Cancel" }));

    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Verify with passkey" })).not.toBeInTheDocument());
    expect(screen.getByText("1 connection activated.")).toBeInTheDocument();
    expect(listAdminS3ConnectionsMock).toHaveBeenCalledTimes(2);
  });

  it("clears selection when changing page", async () => {
    listAdminS3ConnectionsMock.mockImplementation((params?: { page?: number; page_size?: number }) => {
      if (params?.page === 2) {
        return Promise.resolve({
          items: [makeConnection(26)],
          total: 26,
          page: 2,
          page_size: 25,
          has_next: false,
        });
      }
      return Promise.resolve({
        items: Array.from({ length: 25 }, (_, index) => makeConnection(index + 1)),
        total: 26,
        page: 1,
        page_size: 25,
        has_next: true,
      });
    });

    renderPage();
    await screen.findByText("connection-1");

    fireEvent.click(screen.getByLabelText("Select connection connection-1"));
    expect(screen.getByRole("button", { name: "Disable selected" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await screen.findByText("connection-26");

    expect(screen.queryByRole("button", { name: "Disable selected" })).not.toBeInTheDocument();
  });

  it("deletes selected connections in bulk with confirmation modal", async () => {
    listAdminS3ConnectionsMock.mockResolvedValue({
      items: [makeConnection(1), makeConnection(2)],
      total: 2,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();
    await screen.findByText("connection-1");

    fireEvent.click(screen.getByLabelText("Select connection connection-1"));
    fireEvent.click(screen.getByLabelText("Select connection connection-2"));
    fireEvent.click(screen.getByRole("button", { name: "Delete selected" }));
    await screen.findByText("Delete selected (2)");
    fireEvent.click(screen.getByRole("button", { name: "Delete selected connections" }));

    await waitFor(() => {
      expect(deleteAdminS3ConnectionMock).toHaveBeenCalledTimes(2);
    });
    expect(deleteAdminS3ConnectionMock).toHaveBeenCalledWith(1);
    expect(deleteAdminS3ConnectionMock).toHaveBeenCalledWith(2);
  });

  it("searches shared connections by tag label", async () => {
    listAdminS3ConnectionsMock.mockImplementation((params?: { search?: string }) => {
      const taggedConnection = makeConnection(1, {
        name: "connection-tagged",
        tags: [{ id: 701, label: "shared", color_key: "sky", scope: "standard" }],
      });
      const plainConnection = makeConnection(2, { name: "connection-plain" });
      const items = params?.search === "shared" ? [taggedConnection] : [taggedConnection, plainConnection];
      return Promise.resolve({
        items,
        total: items.length,
        page: 1,
        page_size: 25,
        has_next: false,
      });
    });

    renderPage();
    await screen.findByText("connection-tagged");
    await screen.findByText("connection-plain");

    expect(screen.getByLabelText("Search")).toHaveAttribute("type", "search");
    expect(screen.getByLabelText("Search")).toHaveAttribute(
      "placeholder",
      "Search name, endpoint, created by, group, or tag..."
    );

    fireEvent.change(screen.getByLabelText("Search"), {
      target: { value: "shared" },
    });

    await waitFor(() => {
      expect(listAdminS3ConnectionsMock).toHaveBeenLastCalledWith(
        expect.objectContaining({
          search: "shared",
        })
      );
    });
    expect(screen.getByText("connection-tagged")).toBeInTheDocument();
    expect(screen.queryByText("connection-plain")).not.toBeInTheDocument();
    expect(screen.getByText("shared").parentElement?.className).toContain("text-[10px]");
  });

  it("keeps exact search and select-all filtered aligned", async () => {
    const exactConnection = makeConnection(1, {
      name: "connection-tagged",
      tags: [{ id: 701, label: "prod", color_key: "sky", scope: "standard" }],
    });
    const containsConnection = makeConnection(2, {
      name: "production-connection",
      tags: [{ id: 702, label: "production", color_key: "slate", scope: "standard" }],
    });

    listAdminS3ConnectionsMock.mockImplementation((params?: { search?: string; search_exact?: boolean; page?: number; page_size?: number }) => {
      const items = params?.search === "prod" && params?.search_exact
        ? [exactConnection]
        : [exactConnection, containsConnection];
      return Promise.resolve({
        items,
        total: items.length,
        page: params?.page ?? 1,
        page_size: params?.page_size ?? 25,
        has_next: false,
      });
    });

    renderPage();
    await screen.findByText("connection-tagged");

    fireEvent.change(screen.getByLabelText("Search"), {
      target: { value: "prod" },
    });

    await screen.findByText("Search contains: prod");
    expect(screen.getByText("production-connection")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Toggle filter match mode" }));

    await screen.findByText("Search exact: prod");
    await waitFor(() => {
      expect(screen.queryByText("production-connection")).not.toBeInTheDocument();
    });
    expect(listAdminS3ConnectionsMock).toHaveBeenLastCalledWith(
      expect.objectContaining({
        page_size: 25,
        search: "prod",
        search_exact: true,
      })
    );

    fireEvent.click(screen.getByLabelText("Select all filtered connections"));
    fireEvent.click(await screen.findByRole("button", { name: "Disable selected" }));

    await waitFor(() => {
      expect(updateAdminS3ConnectionMock).toHaveBeenCalledTimes(1);
    });
    expect(updateAdminS3ConnectionMock).toHaveBeenCalledWith(1, { is_active: false });
  });
});

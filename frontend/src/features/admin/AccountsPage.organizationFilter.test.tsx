/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { transferableAbortController } from "node:util";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import AccountsPage from "./AccountsPage";
import { setSessionUserCache } from "../../utils/workspaces";
import {
  DEFAULT_MANAGER_FEATURE_POLICIES,
  DEFAULT_PROJECT_COLLECTION_POLICIES,
  DEFAULT_PROJECT_FEATURE_POLICIES,
} from "../../api/featurePolicies";

const listS3AccountsMock = vi.fn();
const listStorageEndpointsMock = vi.fn();
const getStorageEndpointMock = vi.fn();
const listUserOptionsMock = vi.fn();
const listGroupOptionsMock = vi.fn();
const listAdminTagDefinitionsMock = vi.fn();
const adminAccountStatsMock = vi.fn();
const listOrganizationOptionsMock = vi.fn();
let organizationsEnabled = false;

vi.mock("./useAdminAccountStats", () => ({
  useAdminAccountStats: (...args: unknown[]) => adminAccountStatsMock(...args),
}));

vi.mock("../../api/accounts", () => ({
  listS3Accounts: (params?: unknown) => listS3AccountsMock(params),
}));

vi.mock("../../api/organizations", () => ({
  listOrganizationOptions: (...args: unknown[]) => listOrganizationOptionsMock(...args),
}));

vi.mock("../../components/GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({
    generalSettings: {
      portal_enabled: false,
      browser_enabled: false,
      managed_rgw_accounts_enabled: true,
      organizations_enabled: organizationsEnabled,
      project_feature_policies: DEFAULT_PROJECT_FEATURE_POLICIES,
      project_collection_policies: DEFAULT_PROJECT_COLLECTION_POLICIES,
      manager_feature_policies: { ...DEFAULT_MANAGER_FEATURE_POLICIES },
    },
    loading: false,
    refresh: vi.fn(),
    setGeneralSettings: vi.fn(),
  }),
}));

vi.mock("../../api/storageEndpoints", () => ({
  listStorageEndpoints: () => listStorageEndpointsMock(),
  getStorageEndpoint: (endpointId: number, options?: unknown) => getStorageEndpointMock(endpointId, options),
}));

vi.mock("../../api/users", () => ({
  listUserOptions: (params?: unknown) => listUserOptionsMock(params),
}));

vi.mock("../../api/groups", () => ({
  listGroupOptions: (params?: unknown) => listGroupOptionsMock(params),
}));

vi.mock("../../api/tags", () => ({
  listAdminTagDefinitions: (domain: unknown) => listAdminTagDefinitionsMock(domain),
  listPrivateConnectionTagDefinitions: vi.fn(),
}));

function renderPage(initialEntries?: string[]) {
  return render(
    <MemoryRouter initialEntries={initialEntries}>
      <AccountsPage />
    </MemoryRouter>,
  );
}

describe("AccountsPage organization filter", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.stubGlobal("AbortController", function () { return transferableAbortController(); });

    organizationsEnabled = false;
    adminAccountStatsMock.mockReturnValue({ stats: null, loading: false, error: null, reload: vi.fn() });
    setSessionUserCache({ id: 1, role: "ui_superadmin" });
    listS3AccountsMock.mockResolvedValue({
      items: [
        {
          id: 1,
          name: "acc-1",
          description: null,
          tags: [],
          rgw_account_id: "RGW000000000000001",
          storage_endpoint_id: 10,
          storage_endpoint_name: "ceph-main",
          storage_endpoint_url: "https://ceph.example.test",
          user_links: [],
          group_links: [],
        },
      ],
      total: 1,
      page: 1,
      page_size: 25,
      has_next: false,
    });
    listStorageEndpointsMock.mockResolvedValue([]);
    getStorageEndpointMock.mockResolvedValue({
      id: 10,
      name: "ceph-main",
      provider: "ceph",
      is_default: true,
      capabilities: { account: true, admin: true, usage: true, metrics: true },
      admin_ops_permissions: { buckets_write: true, accounts_write: true },
    });
    listUserOptionsMock.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 10, has_next: false });
    listGroupOptionsMock.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 10, has_next: false });
    listAdminTagDefinitionsMock.mockResolvedValue([]);
    listOrganizationOptionsMock.mockResolvedValue({
      items: [{ id: 7, name: "Acme" }],
      total: 1,
      page: 1,
      page_size: 100,
      has_next: false,
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    setSessionUserCache(null);
  });

  it("renders the Organization filter in the list toolbar and refetches accounts by the selected organization", async () => {
    organizationsEnabled = true;

    renderPage(["/admin/s3-accounts?organization_id=7"]);

    const select = await screen.findByLabelText("Organization");
    expect(select.closest(".ui-list-toolbar-filters")).not.toBeNull();
    expect((select as HTMLSelectElement).value).toBe("7");
    await waitFor(() =>
      expect(listS3AccountsMock).toHaveBeenCalledWith(expect.objectContaining({ organization_id: 7 })),
    );

    fireEvent.change(select, { target: { value: "" } });

    await waitFor(() => {
      const lastRequest = listS3AccountsMock.mock.calls.at(-1)?.[0] as Record<string, unknown> | undefined;
      expect(lastRequest?.organization_id).toBeUndefined();
    });
  });

  it("shows the organization badge only for accounts attached to an organization", async () => {
    listS3AccountsMock.mockResolvedValue({
      items: [
        {
          id: 1,
          name: "acc-1",
          description: null,
          tags: [],
          rgw_account_id: "RGW000000000000001",
          organization_id: 7,
          organization_name: "Acme",
          storage_endpoint_id: 10,
          storage_endpoint_name: "ceph-main",
          storage_endpoint_url: "https://ceph.example.test",
          user_links: [],
          group_links: [],
        },
        {
          id: 2,
          name: "acc-2",
          description: null,
          tags: [],
          rgw_account_id: "RGW000000000000002",
          organization_id: null,
          organization_name: null,
          storage_endpoint_id: 10,
          storage_endpoint_name: "ceph-main",
          storage_endpoint_url: "https://ceph.example.test",
          user_links: [],
          group_links: [],
        },
      ],
      total: 2,
      page: 1,
      page_size: 25,
      has_next: false,
    });

    renderPage();

    await waitFor(() => expect(screen.getByText("acc-1")).toBeInTheDocument());
    expect(screen.getByLabelText("Organization: Acme")).toBeInTheDocument();
    expect(screen.getAllByLabelText(/^Organization: /)).toHaveLength(1);
  });

  it("renders no active filters summary while filtering by organization or search", async () => {
    organizationsEnabled = true;

    renderPage(["/admin/s3-accounts?organization_id=7"]);

    await screen.findByLabelText("Organization");
    expect(screen.queryByText("Organization: Acme")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Clear all" })).not.toBeInTheDocument();

    const search = screen.getByPlaceholderText("Search by name, RGW ID, user email, group, or tag");
    fireEvent.change(search, { target: { value: "acc" } });
    await waitFor(() =>
      expect(listS3AccountsMock).toHaveBeenCalledWith(expect.objectContaining({ search: "acc" })),
    );
    expect(screen.queryByText("Search contains: acc")).not.toBeInTheDocument();
  });

  it("hides the Organization filter and skips the organization fetch when the feature is disabled", async () => {
    renderPage();

    await waitFor(() => expect(listS3AccountsMock).toHaveBeenCalled());

    expect(screen.queryByLabelText("Organization")).not.toBeInTheDocument();
    expect(listOrganizationOptionsMock).not.toHaveBeenCalled();
  });
});

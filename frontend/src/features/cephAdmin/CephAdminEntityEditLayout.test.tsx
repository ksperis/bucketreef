import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { buildEffectiveUserAccess } from "../../test/effectiveAccess";
import CephAdminAccountEditModal from "./CephAdminAccountEditModal";
import CephAdminUserEditModal from "./CephAdminUserEditModal";
import { setSessionUserCache } from "../../utils/workspaces";

const getCephAdminAccountDetailMock = vi.fn();
const getCephAdminUserDetailMock = vi.fn();
const getCephAdminUserMetricsMock = vi.fn();
const createCephAdminUserKeyMock = vi.fn();
const deleteCephAdminUserKeyMock = vi.fn();
const listCephAdminUserKeysMock = vi.fn();

vi.mock("../../api/cephAdminUserKeys", async () => {
  const actual = await vi.importActual<typeof import("../../api/cephAdminUserKeys")>("../../api/cephAdminUserKeys");
  return {
    ...actual,
    createCephAdminUserKey: (...args: unknown[]) => createCephAdminUserKeyMock(...args),
    deleteCephAdminUserKey: (...args: unknown[]) => deleteCephAdminUserKeyMock(...args),
    listCephAdminUserKeys: (...args: unknown[]) => listCephAdminUserKeysMock(...args),
  };
});

vi.mock("../../api/cephAdminUsers", () => ({
  getCephAdminUserDetail: (...args: unknown[]) =>
    getCephAdminUserDetailMock(...args),
}));

vi.mock("../../api/cephAdminAccounts", () => ({
  getCephAdminAccountDetail: (...args: unknown[]) =>
    getCephAdminAccountDetailMock(...args),
}));

vi.mock("../../api/cephAdminMetrics", () => ({
  getCephAdminUserMetrics: (...args: unknown[]) => getCephAdminUserMetricsMock(...args),
}));

describe("Ceph Admin entity editor layout", () => {
  beforeEach(() => {
    setSessionUserCache(null);
    getCephAdminAccountDetailMock.mockReset();
    getCephAdminUserDetailMock.mockReset();
    getCephAdminUserMetricsMock.mockReset();
    createCephAdminUserKeyMock.mockReset();
    deleteCephAdminUserKeyMock.mockReset();
    listCephAdminUserKeysMock.mockReset();
    localStorage.clear();
    listCephAdminUserKeysMock.mockResolvedValue([]);
    createCephAdminUserKeyMock.mockResolvedValue({
      access_key: "AKIA-EDIT",
      secret_key: "SECRET-EDIT",
    });
    deleteCephAdminUserKeyMock.mockResolvedValue(undefined);
    getCephAdminAccountDetailMock.mockResolvedValue({
      account_id: "RGW12345678901234567",
      account_name: "Analytics",
      tenant: "research",
      email: "analytics@example.com",
      bucket_count: 2,
      user_count: 3,
      max_buckets: 15,
      max_users: 20,
      max_roles: 5,
      max_groups: 5,
      max_access_keys: 4,
      quota: { enabled: true, max_size_bytes: 1024 ** 3, max_objects: 1000 },
      bucket_quota: { enabled: false, max_size_bytes: null, max_objects: null },
    });
    getCephAdminUserDetailMock.mockResolvedValue({
      uid: "analytics-user",
      display_name: "Analytics user",
      email: "analytics-user@example.com",
      account_id: "RGW12345678901234567",
      account_name: "Analytics",
      suspended: false,
      admin: false,
      system: false,
      account_root: false,
      max_buckets: 10,
      op_mask: "read,write",
      default_placement: "default-placement",
      default_storage_class: "STANDARD",
      quota: { enabled: true, max_size_bytes: 1024 ** 3, max_objects: 1000 },
      caps: ["users=read"],
      keys: [],
    });
  });

  it("uses the wide shared drawer for RGW account configuration", async () => {
    const { container } = render(
      <MemoryRouter>
        <CephAdminAccountEditModal
          endpointId={7}
          accountId="RGW12345678901234567"
          canViewMetrics={false}
          onClose={() => undefined}
        />
      </MemoryRouter>
    );

    expect(await screen.findByText("Analytics")).toBeInTheDocument();
    const drawer = screen.getByRole("complementary", { name: "Analytics" });
    expect(drawer).toHaveClass("lg:w-[min(64rem,calc(100vw-24rem))]");
    expect(screen.getByRole("heading", { level: 2, name: "Analytics" })).toBeInTheDocument();
    expect(within(drawer).getByText("RGW12345678901234567")).toBeInTheDocument();
    expect(screen.getByRole("tablist", { name: "Account configuration sections" })).toBeInTheDocument();
    const overview = within(screen.getByRole("tabpanel"));
    expect(overview.getByText("Buckets", { exact: true })).toBeVisible();
    expect(overview.getByText("Storage quota", { exact: true })).toBeVisible();
    expect(await overview.findByText("15", { exact: true })).toBeVisible();
    expect(overview.getByText("research")).toBeVisible();
    expect(overview.queryByText("analytics@example.com")).toBeNull();
    expect(overview.queryByText("Users", { exact: true })).toBeNull();
    expect(container.querySelector(".workflow-page > .rounded-lg.border")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Configuration" }));
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Account name");
  });

  it("loads scoped usage on opening and drops a late response from the previous user", async () => {
    let finishPreviousMetrics!: (data: { bucket_count: number; total_bytes: number }) => void;
    getCephAdminUserMetricsMock
      .mockReturnValueOnce(new Promise(resolve => { finishPreviousMetrics = resolve; }))
      .mockResolvedValueOnce({ bucket_count: 0, total_bytes: 0 });
    const renderModal = (uid: string) => (
      <MemoryRouter>
        <CephAdminUserEditModal endpointId={7} uid={uid} canViewMetrics onClose={() => undefined} />
      </MemoryRouter>
    );
    const { rerender } = render(renderModal("analytics-user"));
    await screen.findByRole("heading", { name: "Analytics user" });
    await waitFor(() => expect(getCephAdminUserMetricsMock).toHaveBeenCalledWith(
      7, "analytics-user", undefined, "RGW12345678901234567",
    ));

    getCephAdminUserDetailMock.mockResolvedValueOnce({
      uid: "second-user", display_name: "Second user", keys: [], caps: [], account_id: null, suspended: null,
      max_buckets: -1, quota: { enabled: false, max_size_bytes: null, max_objects: null },
    });
    rerender(renderModal("second-user"));
    expect(screen.queryByRole("heading", { name: "Analytics user" })).toBeNull();
    expect(screen.getByText("Loading user details...")).toBeVisible();
    await screen.findByRole("heading", { name: "Second user" });
    expect(await screen.findByText("0 B", { exact: true })).toBeVisible();
    expect(getCephAdminUserMetricsMock).toHaveBeenLastCalledWith(7, "second-user", undefined, "");

    await act(async () => finishPreviousMetrics({ bucket_count: 7, total_bytes: 3 * 1024 ** 3 }));
    expect(screen.queryByText("7 buckets")).toBeNull();
    expect(screen.getByText("0 B", { exact: true })).toBeVisible();
    expect(screen.getByText("Bucket creation disabled")).toBeVisible();
    expect(screen.getByText("Quota disabled")).toBeVisible();
    expect(screen.getByText("Unknown")).toBeVisible();
  });

  it("uses the same wide drawer hierarchy for RGW user configuration", async () => {
    const { container } = render(
      <MemoryRouter>
        <CephAdminUserEditModal
          endpointId={7}
          uid="analytics-user"
          canViewMetrics={false}
          onClose={() => undefined}
        />
      </MemoryRouter>
    );

    expect(await screen.findByRole("heading", { name: "Analytics user" })).toBeInTheDocument();
    const drawer = screen.getByRole("complementary", { name: "Analytics user" });
    expect(drawer).toHaveClass("lg:w-[min(64rem,calc(100vw-24rem))]");
    expect(screen.getByRole("heading", { level: 2, name: "Analytics user" })).toBeInTheDocument();
    expect(within(drawer).getByText("analytics-user")).toBeInTheDocument();
    expect(screen.getByRole("tablist", { name: "User configuration sections" })).toBeInTheDocument();
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Analytics");
    const overview = within(screen.getByRole("tabpanel"));
    expect(overview.getByText("Account usage")).toBeVisible();
    expect(overview.getByText("Active").compareDocumentPosition(overview.getByText("Buckets", { exact: true }))).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(overview.getByText("Storage quota", { exact: true })).toBeVisible();
    expect(overview.queryByText("analytics-user@example.com")).toBeNull();
    expect(overview.queryByText("Flags")).toBeNull();
    expect(container.querySelector(".workflow-page > .rounded-lg.border")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Ceph Admin" }));
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Display name");
    expect(screen.queryByRole("heading", { name: "Admin Ops configuration" })).not.toBeInTheDocument();
  });

  it("places loaded-entity navigation in the drawer header", async () => {
    const next = vi.fn();
    render(
      <MemoryRouter>
        <CephAdminAccountEditModal
          endpointId={7}
          accountId="RGW12345678901234567"
          canViewMetrics={false}
          navigation={{ next, position: "1 / 2" }}
          onClose={() => undefined}
        />
      </MemoryRouter>
    );

    expect(await screen.findByText("Analytics")).toBeInTheDocument();
    const navigation = screen.getByRole("group", { name: "Loaded accounts" });
    expect(navigation).toHaveTextContent("1 / 2");
    expect(navigation.closest("header")).toContainElement(navigation);
    fireEvent.click(screen.getByRole("button", { name: "Next account" }));
    expect(next).toHaveBeenCalledOnce();
  });

  it("hides Add as S3 Connection in RGW user key management without manual permission", async () => {
    setSessionUserCache({
      role: "ui_superadmin",
      effective_access: buildEffectiveUserAccess({ can_create_manual_private_connections: false }),
    });
    render(
      <MemoryRouter>
        <CephAdminUserEditModal
          endpointId={7}
          uid="analytics-user"
          canViewMetrics={false}
          onClose={() => undefined}
        />
      </MemoryRouter>
    );

    expect(await screen.findByRole("heading", { name: "Analytics user" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Key Management" }));
    fireEvent.click(screen.getByRole("button", { name: "New key" }));

    expect(await screen.findByText("Key created")).toBeInTheDocument();
    expect(screen.getByText("SECRET-EDIT")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add as S3 Connection" })).not.toBeInTheDocument();
  });

  it("confirms before deleting an RGW user access key", async () => {
    const accessKey = {
      access_key: "AKIA-DELETE",
      status: "enabled",
      created_at: "2026-08-21T12:00:00Z",
      is_private_access_managed: false,
    };
    getCephAdminUserDetailMock.mockResolvedValueOnce({
      uid: "analytics-user",
      display_name: "Analytics user",
      email: "analytics-user@example.com",
      account_id: "RGW12345678901234567",
      account_name: "Analytics",
      suspended: false,
      admin: false,
      system: false,
      account_root: false,
      max_buckets: 10,
      op_mask: "read,write",
      default_placement: "default-placement",
      default_storage_class: "STANDARD",
      quota: { enabled: true, max_size_bytes: 1024 ** 3, max_objects: 1000 },
      caps: ["users=read"],
      keys: [accessKey],
    });
    listCephAdminUserKeysMock.mockResolvedValueOnce([accessKey]).mockResolvedValueOnce([]);

    render(
      <MemoryRouter>
        <CephAdminUserEditModal
          endpointId={7}
          uid="analytics-user"
          canViewMetrics={false}
          onClose={() => undefined}
        />
      </MemoryRouter>
    );

    expect(await screen.findByRole("heading", { name: "Analytics user" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Key Management" }));
    expect(await screen.findByText("AKIA-DELETE")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));

    expect(deleteCephAdminUserKeyMock).not.toHaveBeenCalled();
    const dialog = screen.getByRole("dialog", { name: "Delete access key?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete key" }));

    await waitFor(() => {
      expect(deleteCephAdminUserKeyMock).toHaveBeenCalledWith(7, "analytics-user", "AKIA-DELETE", undefined, "RGW12345678901234567");
    });
  });
});

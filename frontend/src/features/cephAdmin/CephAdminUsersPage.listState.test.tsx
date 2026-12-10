import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, useLocation } from "react-router-dom";
import { ApiError } from "../../api/client";
import { LanguageProvider } from "../../components/language";
import { CLIENT_STORAGE_KEYS } from "../../utils/clientStorage";
import CephAdminUsersPage from "./CephAdminUsersPage";

const listCephAdminUsersMock = vi.fn();
const streamCephAdminUsersMock = vi.fn();
const useCephAdminEndpointMock = vi.fn();

vi.mock("./CephAdminEndpointContext", () => ({
  useCephAdminEndpoint: () => useCephAdminEndpointMock(),
}));

vi.mock("./CephAdminUserCreateModal", () => ({
  default: () => null,
}));

vi.mock("./CephAdminUserEditModal", () => ({
  default: ({
    uid,
    tenant,
    expectedAccountId,
    navigation,
    onClose,
  }: {
    uid: string;
    tenant?: string | null;
    expectedAccountId?: string | null;
    navigation?: { previous?: () => void; next?: () => void; position?: string };
    onClose: () => void;
  }) => (
    <div>
      <div data-testid="selected-user-target">{tenant ?? "default"}:{uid}</div>
      <div data-testid="selected-account-scope">
        {expectedAccountId === undefined ? "unknown" : expectedAccountId ?? "no-account"}
      </div>
      <span data-testid="user-navigation-position">{navigation?.position ?? "no-navigation"}</span>
      <button type="button" onClick={navigation?.previous}>Drawer previous</button>
      <button type="button" onClick={navigation?.next}>Drawer next</button>
      <button type="button" onClick={onClose}>Drawer close</button>
    </div>
  ),
}));

vi.mock("../../api/cephAdminUsers", () => ({
  listCephAdminUsers: (...args: unknown[]) => listCephAdminUsersMock(...args),
  streamCephAdminUsers: (...args: unknown[]) => streamCephAdminUsersMock(...args),
}));

function LocationProbe() {
  const location = useLocation();
  return <span data-testid="location-probe">{location.pathname}{location.search}</span>;
}

function renderPage(initialEntry = "/ceph-admin/users", withLanguageProvider = false) {
  const content = (
    <MemoryRouter initialEntries={[initialEntry]}>
      <CephAdminUsersPage />
      <LocationProbe />
    </MemoryRouter>
  );
  return render(
    withLanguageProvider ? <LanguageProvider>{content}</LanguageProvider> : content
  );
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function getTableOverflowContainer() {
  const container = screen.getByRole("table").parentElement;
  expect(container).not.toBeNull();
  return container as HTMLElement;
}

describe("CephAdminUsersPage list states", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.removeItem(CLIENT_STORAGE_KEYS.languagePreference);
    window.localStorage.removeItem("ceph-admin.user_list.columns.v2");
    streamCephAdminUsersMock.mockResolvedValue({ items: [], total: 0 });
    useCephAdminEndpointMock.mockReturnValue({
      selectedEndpointId: 1,
      selectedEndpoint: {
        id: 1,
        name: "Ceph Endpoint 1",
        capabilities: {},
      },
      selectedEndpointAccess: {
        can_metrics: true,
      },
    });
  });

  it("opens an account user when the Account column is hidden without mistaking missing enrichment for no account", async () => {
    listCephAdminUsersMock.mockResolvedValue({
      items: [{ uid: "alice", tenant: "tenant-a", account_id: null }],
      total: 1,
    });

    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "Configure" }));
    expect(screen.getByTestId("selected-account-scope")).toHaveTextContent("unknown");
    expect(document.querySelector(".workflow-page-host--active")).not.toBeInTheDocument();
    expect(listCephAdminUsersMock).toHaveBeenCalledTimes(1);
  });

  it("passes a loaded account ID to the editor for stale-account protection", async () => {
    window.localStorage.setItem("ceph-admin.user_list.columns.v2", JSON.stringify(["tenant", "account_name"]));
    listCephAdminUsersMock
      .mockResolvedValueOnce({ items: [{ uid: "alice", account_id: null }], total: 1 })
      .mockResolvedValueOnce({ items: [{ uid: "alice", account_id: "RGW123", account_name: "Analytics" }], total: 1 });

    renderPage();

    await screen.findByText("Analytics");
    fireEvent.click(screen.getByRole("button", { name: "Configure" }));
    expect(screen.getByTestId("selected-account-scope")).toHaveTextContent("RGW123");
  });

  it("keeps the account scope unknown if the editor opens while account enrichment is still loading", async () => {
    window.localStorage.setItem("ceph-admin.user_list.columns.v2", JSON.stringify(["tenant", "account_name"]));
    const enrichment = deferred<{ items: { uid: string; account_id: string; account_name: string }[]; total: number }>();
    listCephAdminUsersMock
      .mockResolvedValueOnce({ items: [{ uid: "alice", account_id: null }], total: 1 })
      .mockReturnValueOnce(enrichment.promise);

    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "Configure" }));
    expect(screen.getByTestId("selected-account-scope")).toHaveTextContent("unknown");

    enrichment.resolve({ items: [{ uid: "alice", account_id: "RGW123", account_name: "Analytics" }], total: 1 });
    await screen.findByText("Analytics");
    expect(screen.getByTestId("selected-account-scope")).toHaveTextContent("unknown");
  });

  it("navigates tenant-aware RGW users locally and marks only the viewed row", async () => {
    listCephAdminUsersMock.mockResolvedValueOnce({
      items: [
        { uid: "alice", tenant: "tenant-a", account_id: null },
        { uid: "alice", tenant: "tenant-b", account_id: null },
      ],
      total: 2,
    });

    renderPage("/ceph-admin/users?ep=1&keep=yes");

    const tenantBCell = await screen.findByText("tenant-b");
    const tenantARow = screen.getByText("tenant-a").closest("tr");
    const tenantBRow = tenantBCell.closest("tr");
    fireEvent.click(within(tenantBRow as HTMLElement).getByRole("button", { name: "Configure" }));

    expect(screen.getByTestId("selected-user-target")).toHaveTextContent("tenant-b:alice");
    expect(screen.getByTestId("user-navigation-position")).toHaveTextContent("2 / 2");
    expect(tenantARow).not.toHaveAttribute("data-viewed");
    expect(tenantBRow).toHaveAttribute("data-viewed", "true");
    expect(within(tenantBRow as HTMLElement).getByRole("button", { name: "Configure" })).toHaveAttribute("aria-current", "true");
    expect(screen.getByTestId("location-probe")).toHaveTextContent("/ceph-admin/users?ep=1&keep=yes");

    fireEvent.click(screen.getByRole("button", { name: "Drawer previous" }));
    expect(await screen.findByTestId("selected-user-target")).toHaveTextContent("tenant-a:alice");
    expect(screen.getByTestId("location-probe")).toHaveTextContent("/ceph-admin/users?ep=1&keep=yes");
    expect(screen.getByTestId("location-probe")).not.toHaveTextContent("configure=");

    fireEvent.click(screen.getByRole("button", { name: "Drawer close" }));
    await waitFor(() => {
      expect(screen.queryByTestId("selected-user-target")).not.toBeInTheDocument();
    });
    expect(screen.getByTestId("location-probe")).toHaveTextContent("/ceph-admin/users?ep=1&keep=yes");
    expect(screen.getByTestId("location-probe")).not.toHaveTextContent("configure=");
    expect(screen.getByTestId("location-probe")).not.toHaveTextContent("configure_tenant=");
  });

  it("opens delete User from the row menu and protects the active RGW identity", async () => {
    listCephAdminUsersMock.mockResolvedValueOnce({
      items: [
        { uid: "alice", tenant: "tenant-a", full_name: "Alice" },
        { uid: "ceph-admin", full_name: "Service identity" },
      ],
      total: 2,
    });
    useCephAdminEndpointMock.mockReturnValue({
      selectedEndpointId: 1,
      selectedEndpoint: { id: 1, name: "Ceph Endpoint 1", capabilities: {} },
      selectedEndpointAccess: {
        can_metrics: true,
        can_accounts: true,
        active_rgw_uid: "ceph-admin",
        active_rgw_tenant: null,
      },
    });

    renderPage();

    expect(await screen.findByText("alice")).toBeInTheDocument();
    const menus = screen.getAllByRole("button", { name: /More actions for RGW user/ });
    fireEvent.click(menus[0]);
    fireEvent.click(screen.getByRole("menuitem", { name: "Delete user" }));
    expect(screen.getByRole("heading", { name: "Delete RGW User" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Close modal" }));
    fireEvent.click(menus[1]);
    const deleteActiveIdentity = screen.getByRole("menuitem", { name: /Delete user/ });
    expect(deleteActiveIdentity).toHaveAttribute("aria-disabled", "true");
    expect(deleteActiveIdentity).toHaveTextContent("The active Ceph Admin service identity cannot delete itself");
    fireEvent.click(deleteActiveIdentity);
    expect(screen.queryByRole("heading", { name: "Delete RGW User" })).not.toBeInTheDocument();
  });

  it("preserves mobile More actions, protected identities and focus", async () => {
    const media = vi.spyOn(window, "matchMedia").mockImplementation((query) => ({
      matches: query === "(max-width: 767px)", media: query, onchange: null,
      addEventListener: vi.fn(), removeEventListener: vi.fn(),
    }) as unknown as MediaQueryList);
    try {
      listCephAdminUsersMock.mockResolvedValue({
        items: [
          { uid: "alice", tenant: "tenant-a", full_name: "Alice" },
          { uid: "ceph-admin", full_name: "Service identity" },
        ], total: 2,
      });
      useCephAdminEndpointMock.mockReturnValue({
        selectedEndpointId: 1,
        selectedEndpoint: { id: 1, name: "Ceph Endpoint 1", capabilities: {} },
        selectedEndpointAccess: {
          can_metrics: true, can_accounts: true,
          active_rgw_uid: "ceph-admin", active_rgw_tenant: null,
        },
      });
      renderPage();
      const row = (await screen.findByText("alice")).closest("tr") as HTMLElement;
      const trigger = within(row).getByRole("button", { name: "More actions" });
      fireEvent.click(trigger);
      const sheet = screen.getByRole("dialog", { name: "More actions" });
      expect(sheet).toHaveClass("modal-dialog-bottom-sheet");
      fireEvent.click(within(sheet).getByRole("button", { name: "Delete user" }));
      expect(screen.getByRole("heading", { name: "Delete RGW User" })).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Close modal" }));
      await waitFor(() => expect(trigger).toHaveFocus());

      const protectedRow = screen.getByText("ceph-admin").closest("tr") as HTMLElement;
      const protectedTrigger = within(protectedRow).getByRole("button", { name: "More actions" });
      fireEvent.click(protectedTrigger);
      const protectedSheet = screen.getByRole("dialog", { name: "More actions" });
      const deleteAction = within(protectedSheet).getByRole("button", { name: /Delete user/ });
      expect(deleteAction).toBeDisabled();
      expect(deleteAction).toHaveTextContent("The active Ceph Admin service identity cannot delete itself");
      fireEvent.keyDown(protectedSheet, { key: "Escape" });
      await waitFor(() => expect(protectedTrigger).toHaveFocus());

      fireEvent.click(trigger);
      fireEvent.click(within(screen.getByRole("dialog", { name: "More actions" })).getByRole("button", { name: "Owner buckets" }));
      expect(screen.getByTestId("location-probe")).toHaveTextContent("/ceph-admin/buckets?owner=");
    } finally {
      media.mockRestore();
    }
  });

  it("shows loading state before displaying empty results", async () => {
    const pending = deferred<{ items: never[]; total: number }>();
    listCephAdminUsersMock.mockReturnValueOnce(pending.promise);

    renderPage();

    expect(await screen.findByText("Loading users...")).toBeInTheDocument();

    pending.resolve({ items: [], total: 0 });

    expect(await screen.findByText("No users.")).toBeInTheDocument();
  });

  it("shows empty state when endpoint returns no users", async () => {
    listCephAdminUsersMock.mockResolvedValueOnce({ items: [], total: 0 });

    renderPage();

    expect(await screen.findByText("No users.")).toBeInTheDocument();
  });

  it("explains when active filters return no users", async () => {
    listCephAdminUsersMock.mockResolvedValue({ items: [], total: 0 });

    renderPage();

    expect(await screen.findByText("No users.")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Quick filter"), { target: { value: "missing-user" } });

    expect(await screen.findByText("No users match the current filters.")).toBeInTheDocument();
    expect(screen.queryByText("No users.")).not.toBeInTheDocument();
  });

  it("shows error banner and error row when list loading fails with no rows", async () => {
    listCephAdminUsersMock.mockRejectedValueOnce(new Error("Users API down"));

    renderPage();

    expect(await screen.findByText("Users API down")).toBeInTheDocument();
    expect(screen.getByText("Unable to load users.")).toBeInTheDocument();
    await waitFor(() => {
      expect(listCephAdminUsersMock).toHaveBeenCalled();
    });
  });

  it("shows backend detail when list loading fails with detail payload", async () => {
    listCephAdminUsersMock.mockRejectedValueOnce(new ApiError("Request failed", {
      response: { status: 403, data: { detail: "Forbidden by policy" }, headers: {} },
    }));

    renderPage();

    expect(await screen.findByText("Forbidden by policy")).toBeInTheDocument();
    expect(screen.getByText("Unable to load users.")).toBeInTheDocument();
  });

  it("serializes quota usage percent filters only when metrics are available", async () => {
    listCephAdminUsersMock.mockResolvedValue({ items: [], total: 0 });
    streamCephAdminUsersMock.mockResolvedValue({ items: [], total: 0 });

    renderPage();

    expect(await screen.findByText("No users.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /advanced filter/i }));
    fireEvent.change(screen.getByLabelText("Quota usage size % minimum"), { target: { value: "75" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply filter" }));

    await waitFor(() => {
      expect(streamCephAdminUsersMock).toHaveBeenCalledTimes(1);
    });

    const lastCall = streamCephAdminUsersMock.mock.calls.at(-1);
    expect(JSON.parse(lastCall?.[1]?.advanced_filter as string)).toEqual({
      match: "all",
      rules: [{ field: "quota_usage_size_percent", op: "gte", value: 75 }],
    });
  });

  it("localizes text filter summaries in French", async () => {
    window.localStorage.setItem(CLIENT_STORAGE_KEYS.languagePreference, "fr");
    listCephAdminUsersMock.mockResolvedValue({ items: [], total: 0 });
    streamCephAdminUsersMock.mockResolvedValue({ items: [], total: 0 });

    renderPage("/ceph-admin/users", true);

    expect(await screen.findByText("Aucun utilisateur.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Filtre avancé/i }));
    fireEvent.change(screen.getByLabelText("Nom complet"), { target: { value: "Alice" } });
    expect(screen.getByText("Nom complet contient : Alice")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Appliquer" }));
    expect(await screen.findByText("Nom complet contient : Alice")).toBeInTheDocument();
  });

  it("shows advanced search progress while user filtering is running", async () => {
    listCephAdminUsersMock.mockResolvedValue({ items: [], total: 0 });
    const pending = deferred<{ items: never[]; total: number }>();
    streamCephAdminUsersMock.mockImplementationOnce((...args: unknown[]) => {
      const options = args[2] as
        | {
            onProgress?: (event: {
              request_id: string;
              percent: number;
              stage: string;
              processed: number;
              total: number;
              message: string;
            }) => void;
          }
        | undefined;
      options?.onProgress?.({
        request_id: "progress-1",
        percent: 56,
        stage: "detail_enrichment",
        processed: 42,
        total: 180,
        message: "Loading user details",
      });
      return pending.promise;
    });

    renderPage();

    expect(await screen.findByText("No users.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /advanced filter/i }));
    fireEvent.change(screen.getByPlaceholderText("John Doe"), { target: { value: "Alice" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply filter" }));

    expect(await screen.findByText(/Advanced search in progress/)).toBeInTheDocument();
    expect(screen.getByText(/Loading user details · 42 \/ 180/)).toBeInTheDocument();

    pending.resolve({ items: [], total: 0 });
    await waitFor(() => {
      expect(screen.queryByText(/Advanced search in progress/)).not.toBeInTheDocument();
    });
  });

  it("keeps an indeterminate progress panel when user streaming falls back", async () => {
    listCephAdminUsersMock.mockResolvedValueOnce({ items: [], total: 0 });
    const fallback = deferred<{ items: never[]; total: number }>();
    listCephAdminUsersMock.mockReturnValueOnce(fallback.promise);
    streamCephAdminUsersMock.mockRejectedValueOnce(new Error("stream unavailable"));

    renderPage();

    expect(await screen.findByText("No users.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /advanced filter/i }));
    fireEvent.change(screen.getByPlaceholderText("John Doe"), { target: { value: "Alice" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply filter" }));

    await waitFor(() => {
      expect(screen.getAllByText("Advanced search in progress...").length).toBeGreaterThan(0);
    });

    fallback.resolve({ items: [], total: 0 });
    await waitFor(() => {
      expect(screen.queryAllByText("Advanced search in progress...")).toHaveLength(0);
    });
  });

  it("marks enriched identity filters as medium cost", async () => {
    listCephAdminUsersMock.mockResolvedValue({ items: [], total: 0 });

    renderPage();

    expect(await screen.findByText("No users.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /advanced filter/i }));

    expect(screen.getByLabelText("Medium cost: full name filters require per-user profile lookups.")).toBeInTheDocument();
    expect(screen.getByLabelText("Medium cost: account ID filters require per-user account details.")).toBeInTheDocument();
    expect(screen.getByLabelText("Medium cost: status filters require per-user status details.")).toBeInTheDocument();
  });

  it("hides the horizontal table overflow behind the advanced filter drawer", async () => {
    listCephAdminUsersMock.mockResolvedValue({ items: [], total: 0 });

    renderPage();

    expect(await screen.findByText("No users.")).toBeInTheDocument();
    expect(getTableOverflowContainer()).toHaveClass("overflow-x-hidden", "md:overflow-x-auto");
    expect(screen.getByRole("table")).toHaveClass("!table-auto", "!w-max", "min-w-full", "responsive-data-table");

    fireEvent.click(screen.getByRole("button", { name: /advanced filter/i }));

    const backdrop = screen.getByLabelText("Close advanced filter drawer");
    expect(backdrop).toHaveClass("bg-black/50");
    expect(backdrop).not.toHaveClass("bg-slate-950/45");
    expect(screen.getByText("RGW Users listing").closest(".fixed")).toHaveClass("z-[46]");
    expect(getTableOverflowContainer()).toHaveClass("overflow-x-hidden");
    expect(getTableOverflowContainer()).not.toHaveClass("md:overflow-x-auto");
  });

  it("hides quota usage percent filters when metrics are unavailable", async () => {
    useCephAdminEndpointMock.mockReturnValue({
      selectedEndpointId: 1,
      selectedEndpoint: {
        id: 1,
        name: "Ceph Endpoint 1",
        capabilities: {},
      },
      selectedEndpointAccess: {
        can_metrics: false,
      },
    });
    listCephAdminUsersMock.mockResolvedValue({ items: [], total: 0 });

    renderPage();

    expect(await screen.findByText("No users.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /advanced filter/i }));

    expect(screen.queryByText("Quota usage %")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Quota usage size % >=")).not.toBeInTheDocument();
  });
});

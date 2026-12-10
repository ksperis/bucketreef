import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LanguageProvider } from "../../components/language";
import { CLIENT_STORAGE_KEYS } from "../../utils/clientStorage";
import CephAdminAccountsPage from "./CephAdminAccountsPage";

const useCephAdminEndpointMock = vi.fn();
const listCephAdminAccountsMock = vi.fn();
const streamCephAdminAccountsMock = vi.fn();

vi.mock("./CephAdminEndpointContext", () => ({
  useCephAdminEndpoint: () => useCephAdminEndpointMock(),
}));

vi.mock("./CephAdminAccountCreateModal", () => ({
  default: () => null,
}));

vi.mock("./CephAdminAccountEditModal", () => ({
  default: ({
    accountId,
    navigation,
    onClose,
  }: {
    accountId: string;
    navigation?: { next?: () => void; position?: string };
    onClose: () => void;
  }) => (
    <div>
      <span>Editing account {accountId}</span>
      <span data-testid="account-navigation-position">{navigation?.position ?? "no-navigation"}</span>
      <button type="button" onClick={navigation?.next}>Drawer next</button>
      <button type="button" onClick={onClose}>Drawer close</button>
    </div>
  ),
}));

vi.mock("../../api/cephAdminAccounts", () => ({
  listCephAdminAccounts: (...args: unknown[]) => listCephAdminAccountsMock(...args),
  streamCephAdminAccounts: (...args: unknown[]) => streamCephAdminAccountsMock(...args),
}));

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

function LocationProbe() {
  const location = useLocation();
  return <span data-testid="location-probe">{location.pathname}{location.search}</span>;
}

describe("CephAdminAccountsPage", () => {
  beforeEach(() => {
    window.localStorage.removeItem(CLIENT_STORAGE_KEYS.languagePreference);
    useCephAdminEndpointMock.mockReset();
    listCephAdminAccountsMock.mockReset();
    streamCephAdminAccountsMock.mockReset();
    useCephAdminEndpointMock.mockReturnValue({
      loading: false,
      selectedEndpointId: null,
      selectedEndpoint: null,
      selectedEndpointAccess: null,
      selectedEndpointAccessLoading: false,
      selectedEndpointAccessError: null,
    });
    listCephAdminAccountsMock.mockResolvedValue({
      items: [],
      total: 0,
    });
    streamCephAdminAccountsMock.mockResolvedValue({
      items: [],
      total: 0,
    });
  });

  it("opens the unitary delete Account confirmation from the row menu", async () => {
    useCephAdminEndpointMock.mockReturnValue({
      loading: false,
      selectedEndpointId: 7,
      selectedEndpoint: { id: 7, name: "Ceph A", capabilities: {} },
      selectedEndpointAccess: { can_metrics: true, can_accounts: true },
      selectedEndpointAccessLoading: false,
      selectedEndpointAccessError: null,
    });
    listCephAdminAccountsMock.mockResolvedValue({
      items: [{ account_id: "RGW12345678901234567", account_name: "Analytics" }],
      total: 1,
    });

    render(
      <MemoryRouter>
        <CephAdminAccountsPage />
      </MemoryRouter>
    );

    expect(await screen.findByText("RGW12345678901234567")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Configure" })).toBeVisible();
    fireEvent.click(screen.getByLabelText("More actions for RGW account RGW12345678901234567"));
    fireEvent.click(screen.getByRole("menuitem", { name: "Delete account" }));
    expect(screen.getByRole("heading", { name: "Delete RGW Account" })).toBeInTheDocument();
  });

  it("preserves mobile More actions and the selected account", async () => {
    const media = vi.spyOn(window, "matchMedia").mockImplementation((query) => ({
      matches: query === "(max-width: 767px)", media: query, onchange: null,
      addEventListener: vi.fn(), removeEventListener: vi.fn(),
    }) as unknown as MediaQueryList);
    try {
      useCephAdminEndpointMock.mockReturnValue({
        loading: false, selectedEndpointId: 7,
        selectedEndpoint: { id: 7, name: "Ceph A", capabilities: {} },
        selectedEndpointAccess: { can_metrics: true, can_accounts: true },
        selectedEndpointAccessLoading: false, selectedEndpointAccessError: null,
      });
      listCephAdminAccountsMock.mockResolvedValue({
        items: [{ account_id: "RGW12345678901234567", account_name: "Analytics" }], total: 1,
      });
      render(<MemoryRouter><CephAdminAccountsPage /><LocationProbe /></MemoryRouter>);
      const row = (await screen.findByText("RGW12345678901234567")).closest("tr") as HTMLElement;
      const trigger = within(row).getByRole("button", { name: "More actions" });
      fireEvent.click(trigger);
      const sheet = screen.getByRole("dialog", { name: "More actions" });
      expect(sheet).toHaveClass("modal-dialog-bottom-sheet");
      fireEvent.click(within(sheet).getByRole("button", { name: "Configure" }));
      expect(screen.getByText("Editing account RGW12345678901234567")).toBeInTheDocument();
      expect(trigger).toHaveAttribute("aria-current", "true");
      fireEvent.click(screen.getByRole("button", { name: "Drawer close" }));
      await waitFor(() => expect(trigger).toHaveFocus());

      fireEvent.click(trigger);
      fireEvent.click(within(screen.getByRole("dialog", { name: "More actions" })).getByRole("button", { name: "Delete account" }));
      expect(screen.getByRole("heading", { name: "Delete RGW Account" })).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Close modal" }));
      await waitFor(() => expect(trigger).toHaveFocus());

      fireEvent.click(trigger);
      fireEvent.click(within(screen.getByRole("dialog", { name: "More actions" })).getByRole("button", { name: "Owner buckets" }));
      expect(screen.getByTestId("location-probe")).toHaveTextContent("/ceph-admin/buckets?owner=RGW12345678901234567");
    } finally {
      media.mockRestore();
    }
  });

  it("opens account configuration when a neutral row cell is clicked", async () => {
    useCephAdminEndpointMock.mockReturnValue({
      loading: false,
      selectedEndpointId: 7,
      selectedEndpoint: { id: 7, name: "Ceph A", capabilities: {} },
      selectedEndpointAccess: { can_metrics: true, can_accounts: true },
      selectedEndpointAccessLoading: false,
      selectedEndpointAccessError: null,
    });
    listCephAdminAccountsMock.mockResolvedValue({
      items: [{ account_id: "RGW12345678901234567", account_name: "Analytics" }],
      total: 1,
    });

    render(
      <MemoryRouter>
        <CephAdminAccountsPage />
      </MemoryRouter>
    );

    const accountCell = await screen.findByText("RGW12345678901234567");
    fireEvent.click(accountCell);

    expect(screen.getByText("Editing account RGW12345678901234567")).toBeInTheDocument();
    expect(document.querySelector(".workflow-page-host--active")).not.toBeInTheDocument();
    expect(accountCell.closest("tr")).toHaveAttribute("data-viewed", "true");
    expect(screen.getByRole("button", { name: "Configure" })).toHaveAttribute("aria-current", "true");
  });

  it("navigates across loaded accounts without creating configuration deep-links", async () => {
    useCephAdminEndpointMock.mockReturnValue({
      loading: false,
      selectedEndpointId: 7,
      selectedEndpoint: { id: 7, name: "Ceph A", capabilities: {} },
      selectedEndpointAccess: { can_metrics: true, can_accounts: true },
      selectedEndpointAccessLoading: false,
      selectedEndpointAccessError: null,
    });
    listCephAdminAccountsMock.mockResolvedValue({
      items: [
        { account_id: "RGW11111111111111111", account_name: "One" },
        { account_id: "RGW22222222222222222", account_name: "Two" },
      ],
      total: 2,
    });

    render(
      <MemoryRouter initialEntries={["/ceph-admin/accounts?ep=7&keep=yes"]}>
        <CephAdminAccountsPage />
        <LocationProbe />
      </MemoryRouter>
    );

    const firstAccount = await screen.findByText("RGW11111111111111111");
    fireEvent.click(firstAccount);
    expect(screen.getByText("Editing account RGW11111111111111111")).toBeInTheDocument();
    expect(screen.getByTestId("account-navigation-position")).toHaveTextContent("1 / 2");
    expect(firstAccount.closest("tr")).toHaveAttribute("data-viewed", "true");
    expect(screen.getByTestId("location-probe")).toHaveTextContent("/ceph-admin/accounts?ep=7&keep=yes");

    fireEvent.click(screen.getByRole("button", { name: "Drawer next" }));
    expect(await screen.findByText("Editing account RGW22222222222222222")).toBeInTheDocument();
    expect(screen.getByTestId("location-probe")).toHaveTextContent("/ceph-admin/accounts?ep=7&keep=yes");
    expect(screen.getByTestId("location-probe")).not.toHaveTextContent("configure=");

    fireEvent.click(screen.getByRole("button", { name: "Drawer close" }));
    await waitFor(() => {
      expect(screen.queryByText("Editing account RGW22222222222222222")).not.toBeInTheDocument();
    });
    expect(screen.getByTestId("location-probe")).toHaveTextContent("/ceph-admin/accounts?ep=7&keep=yes");
    expect(screen.getByTestId("location-probe")).not.toHaveTextContent("configure=");
  });

  it("shows an empty state without a page-level context strip when no endpoint is selected", async () => {
    render(
      <MemoryRouter>
        <CephAdminAccountsPage />
      </MemoryRouter>
    );

    expect(screen.getByText("Select a Ceph endpoint before listing RGW accounts")).toBeInTheDocument();
    expect(screen.queryByText("Endpoint context")).not.toBeInTheDocument();
    expect(screen.queryByText("Select a Ceph endpoint first.")).not.toBeInTheDocument();
  });

  it("serializes quota usage percent filters only when metrics are available", async () => {
    useCephAdminEndpointMock.mockReturnValue({
      loading: false,
      selectedEndpointId: 7,
      selectedEndpoint: { id: 7, name: "Ceph A", capabilities: {} },
      selectedEndpointAccess: { can_metrics: true },
      selectedEndpointAccessLoading: false,
      selectedEndpointAccessError: null,
    });
    listCephAdminAccountsMock.mockResolvedValue({ items: [], total: 0 });
    streamCephAdminAccountsMock.mockResolvedValue({ items: [], total: 0 });

    render(
      <MemoryRouter>
        <CephAdminAccountsPage />
      </MemoryRouter>
    );

    expect(await screen.findByText("No accounts.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /advanced filter/i }));
    fireEvent.change(screen.getByLabelText("Quota usage size % minimum"), { target: { value: "80" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply filter" }));

    await waitFor(() => {
      expect(streamCephAdminAccountsMock).toHaveBeenCalledTimes(1);
    });

    const lastCall = streamCephAdminAccountsMock.mock.calls.at(-1);
    expect(lastCall?.[0]).toBe(7);
    expect(JSON.parse(lastCall?.[1]?.advanced_filter as string)).toEqual({
      match: "all",
      rules: [{ field: "quota_usage_size_percent", op: "gte", value: 80 }],
    });
  });

  it("localizes text filter summaries in French", async () => {
    window.localStorage.setItem(CLIENT_STORAGE_KEYS.languagePreference, "fr");
    useCephAdminEndpointMock.mockReturnValue({
      loading: false,
      selectedEndpointId: 7,
      selectedEndpoint: { id: 7, name: "Ceph A", capabilities: {} },
      selectedEndpointAccess: { can_metrics: true },
      selectedEndpointAccessLoading: false,
      selectedEndpointAccessError: null,
    });
    listCephAdminAccountsMock.mockResolvedValue({ items: [], total: 0 });
    streamCephAdminAccountsMock.mockResolvedValue({ items: [], total: 0 });

    render(
      <LanguageProvider>
        <MemoryRouter>
          <CephAdminAccountsPage />
        </MemoryRouter>
      </LanguageProvider>
    );

    expect(await screen.findByText("Aucun compte.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Filtre avancé/i }));
    fireEvent.change(screen.getByLabelText("Nom du compte"), { target: { value: "Alpha" } });
    expect(screen.getByText("Nom du compte contient : Alpha")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Appliquer" }));
    expect(await screen.findByText("Nom du compte contient : Alpha")).toBeInTheDocument();
  });

  it("shows advanced search progress while account filtering is running", async () => {
    useCephAdminEndpointMock.mockReturnValue({
      loading: false,
      selectedEndpointId: 7,
      selectedEndpoint: { id: 7, name: "Ceph A", capabilities: {} },
      selectedEndpointAccess: { can_metrics: true },
      selectedEndpointAccessLoading: false,
      selectedEndpointAccessError: null,
    });
    listCephAdminAccountsMock.mockResolvedValue({ items: [], total: 0 });
    const pending = deferred<{ items: never[]; total: number }>();
    streamCephAdminAccountsMock.mockImplementationOnce((...args: unknown[]) => {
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
        percent: 58,
        stage: "detail_enrichment",
        processed: 5,
        total: 12,
        message: "Loading account details",
      });
      return pending.promise;
    });

    render(
      <MemoryRouter>
        <CephAdminAccountsPage />
      </MemoryRouter>
    );

    expect(await screen.findByText("No accounts.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /advanced filter/i }));
    fireEvent.change(screen.getByPlaceholderText("account-a, account-b"), { target: { value: "Alpha" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply filter" }));

    expect(await screen.findByText(/Advanced search in progress/)).toBeInTheDocument();
    expect(screen.getByText(/Loading account details · 5 \/ 12/)).toBeInTheDocument();

    pending.resolve({ items: [], total: 0 });
    await waitFor(() => {
      expect(screen.queryByText(/Advanced search in progress/)).not.toBeInTheDocument();
    });
  });

  it("marks account profile filters as medium cost", async () => {
    useCephAdminEndpointMock.mockReturnValue({
      loading: false,
      selectedEndpointId: 7,
      selectedEndpoint: { id: 7, name: "Ceph A", capabilities: {} },
      selectedEndpointAccess: { can_metrics: true },
      selectedEndpointAccessLoading: false,
      selectedEndpointAccessError: null,
    });
    listCephAdminAccountsMock.mockResolvedValue({ items: [], total: 0 });

    render(
      <MemoryRouter>
        <CephAdminAccountsPage />
      </MemoryRouter>
    );

    expect(await screen.findByText("No accounts.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /advanced filter/i }));

    expect(screen.getByLabelText("Medium cost: account name filters may require per-account profile lookups.")).toBeInTheDocument();
    expect(screen.getByLabelText("Medium cost: email filters may require per-account profile lookups.")).toBeInTheDocument();
  });

  it("hides the horizontal table overflow behind the advanced filter drawer", async () => {
    useCephAdminEndpointMock.mockReturnValue({
      loading: false,
      selectedEndpointId: 7,
      selectedEndpoint: { id: 7, name: "Ceph A", capabilities: {} },
      selectedEndpointAccess: { can_metrics: true },
      selectedEndpointAccessLoading: false,
      selectedEndpointAccessError: null,
    });
    listCephAdminAccountsMock.mockResolvedValue({ items: [], total: 0 });

    render(
      <MemoryRouter>
        <CephAdminAccountsPage />
      </MemoryRouter>
    );

    expect(await screen.findByText("No accounts.")).toBeInTheDocument();
    expect(getTableOverflowContainer()).toHaveClass("overflow-x-hidden", "md:overflow-x-auto");
    expect(screen.getByRole("table")).toHaveClass("!table-auto", "!w-max", "min-w-full", "responsive-data-table");

    fireEvent.click(screen.getByRole("button", { name: /advanced filter/i }));

    const backdrop = screen.getByLabelText("Close advanced filter drawer");
    expect(backdrop).toHaveClass("bg-black/50");
    expect(backdrop).not.toHaveClass("bg-slate-950/45");
    expect(screen.getByText("RGW Accounts listing").closest(".fixed")).toHaveClass("z-[46]");
    expect(getTableOverflowContainer()).toHaveClass("overflow-x-hidden");
    expect(getTableOverflowContainer()).not.toHaveClass("md:overflow-x-auto");
  });

  it("hides quota usage percent filters when metrics are unavailable", async () => {
    useCephAdminEndpointMock.mockReturnValue({
      loading: false,
      selectedEndpointId: 8,
      selectedEndpoint: { id: 8, name: "Ceph B", capabilities: {} },
      selectedEndpointAccess: { can_metrics: false },
      selectedEndpointAccessLoading: false,
      selectedEndpointAccessError: null,
    });
    listCephAdminAccountsMock.mockResolvedValue({ items: [], total: 0 });

    render(
      <MemoryRouter>
        <CephAdminAccountsPage />
      </MemoryRouter>
    );

    expect(await screen.findByText("No accounts.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /advanced filter/i }));

    expect(screen.queryByText("Quota usage %")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Quota usage size % >=")).not.toBeInTheDocument();
  });
});

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import type {
  AllocationOperation, DelegatedOrganization, DelegatedWorkspaceGrant, OrganizationMember, OrganizationResource,
  StorageAllocation,
} from "../../api/organizations";
import { LanguageProvider } from "../../components/language";
import { OrganizationWorkspaceProvider } from "./OrganizationContext";
import OrganizationResourceEditor from "./OrganizationResourceEditor";

const mocks = vi.hoisted(() => ({
  clientGet: vi.fn(),
  clientPut: vi.fn(),
  clientPost: vi.fn(),
  listDelegatedOrganizations: vi.fn(),
  getDelegatedOrganization: vi.fn(),
  listDelegatedOrganizationMembers: vi.fn(),
  listDelegatedOrganizationGroups: vi.fn(),
  onBack: vi.fn(),
}));

vi.mock("../../api/client", () => ({
  default: { get: mocks.clientGet, put: mocks.clientPut, post: mocks.clientPost },
  isApiError: () => false,
}));

vi.mock("../../api/organizations", async (importOriginal) => ({
  ...await importOriginal<typeof import("../../api/organizations")>(),
  organizationPath: (id: number) => `/organizations/${id}`,
  listDelegatedOrganizations: mocks.listDelegatedOrganizations,
  getDelegatedOrganization: mocks.getDelegatedOrganization,
  listDelegatedOrganizationMembers: mocks.listDelegatedOrganizationMembers,
  listDelegatedOrganizationGroups: mocks.listDelegatedOrganizationGroups,
}));

vi.mock("../../auth/useRecentWebAuthnStepUp", () => ({
  useRecentWebAuthnStepUp: () => ({
    runWithStepUp: (mutation: () => Promise<unknown>) => mutation(),
    verificationDialog: null,
  }),
  isRecentWebAuthnVerificationCancelled: () => false,
}));

vi.mock("../../components/GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({
    generalSettings: {
      manager_enabled: true, portal_enabled: true, browser_enabled: true,
      browser_root_enabled: true, browser_portal_enabled: true, allow_shared_identity_access: true,
    },
  }),
}));

const GIB = 1024 * 1024 * 1024;
const RESOURCE_PATH = "/organizations/1/allocations/5/resources/account/3";

const resource: OrganizationResource = {
  kind: "account", id: 3, name: "Lab account", description: null,
  rgw_identifier: "RGW3", rgw_tenant: "", email: "contact@example.com", quota_bytes: String(2 * GIB),
};

const allocation: StorageAllocation = {
  id: 5, storage_endpoint_id: 5, storage_endpoint_name: "Ceph canonical",
  capacity_bytes: String(4 * GIB), scope_kind: "zone", scope_key: "zone-5",
  assigned_bytes: String(2 * GIB), reserved_bytes: "0",
  available_bytes: String(GIB), reconciliation_required: false, resources: [resource],
};

const labUser: OrganizationMember = {
  id: 9, name: "Lab user", email: "lab.user@example.com", full_name: "Lab user", avatar: null,
  is_active: true, has_local_password: true, can_disable: false, can_update: false, can_enable: false, can_receive_grants: true,
};

const organization: DelegatedOrganization = {
  id: 1, name: "Research", description: null, is_active: true,
  allocations: [allocation],
  user_count: 1, active_user_count: 1, group_count: 0, membership_count: 0,
  can_provision_accounts: true, can_provision_s3_users: false,
};

function workspaceGrant(overrides: Partial<DelegatedWorkspaceGrant> = {}): DelegatedWorkspaceGrant {
  return {
    principal_kind: "user", principal_id: 9, principal_name: "Lab user", can_receive_grants: true,
    manager_role: null, manager_access: false,
    portal_role: null, browser_mode: null, provider_managed: false, ...overrides,
  };
}

function operation(state: AllocationOperation["state"]): AllocationOperation {
  return {
    id: "op-1", resource_id: 3, resource_kind: "account", rgw_identifier: "RGW3", rgw_tenant: "",
    action: "quota", state, target_bytes: String(3 * GIB), reserved_bytes: "0",
  };
}

function deletionOperation(state: AllocationOperation["state"]): AllocationOperation {
  return {
    id: "op-1", resource_id: 3, resource_kind: "account", rgw_identifier: "RGW3", rgw_tenant: "",
    action: "delete", state, target_bytes: null, reserved_bytes: "0",
  };
}

function renderEditor(reconciliationRequired = false, kind: OrganizationResource["kind"] = "account") {
  return render(
    <LanguageProvider>
      <MemoryRouter initialEntries={["/organization/1/accounts"]}>
        <Routes>
          <Route path="/organization/:organizationId/accounts" element={(
            <OrganizationWorkspaceProvider>
              <OrganizationResourceEditor path={RESOURCE_PATH.replace("/account/", `/${kind}/`)} resource={{ ...resource, kind }}
                allocation={{ ...allocation, reconciliation_required: reconciliationRequired }}
                organization={organization} busy={false} onBack={mocks.onBack}
                perform={async (mutation) => { await mutation(); }} />
            </OrganizationWorkspaceProvider>
          )} />
        </Routes>
      </MemoryRouter>
    </LanguageProvider>,
  );
}

/** The workspace shell loads the organization list; the grants and operation polls share the client GET mock. */
function mockClientGet(operationData: AllocationOperation) {
  mocks.clientGet.mockImplementation((url: string) => Promise.resolve({
    data: url.includes("/operations/") ? operationData : [],
  }));
}

async function openTab(user: ReturnType<typeof userEvent.setup>, name: string) {
  await user.click(screen.getByRole("tab", { name }));
  return within(screen.getByRole("tabpanel"));
}

describe("OrganizationResourceEditor", () => {
  beforeEach(() => {
    mocks.clientGet.mockResolvedValue({ data: [] });
    mocks.listDelegatedOrganizations.mockResolvedValue([
      { id: 1, name: "Research", description: null, is_active: true },
    ]);
    mocks.getDelegatedOrganization.mockResolvedValue(organization);
    // The principal picker pages the organization inventories server side.
    mocks.listDelegatedOrganizationMembers.mockImplementation((_id: number, params?: Record<string, unknown>) =>
      Promise.resolve({
        items: [labUser], total: 1, page: Number(params?.page ?? 1),
        page_size: Number(params?.page_size ?? 25), has_next: false,
      }));
    mocks.listDelegatedOrganizationGroups.mockResolvedValue({
      items: [], total: 0, page: 1, page_size: 25, has_next: false,
    });
  });

  afterEach(() => {
    window.localStorage.clear();
    vi.clearAllMocks();
  });

  it("saves the resource name and description", async () => {
    mocks.clientPut.mockResolvedValue({ data: { ...resource, name: "Renamed account", description: "Renamed description" } });
    const user = userEvent.setup();
    renderEditor();

    const details = screen.getByRole("form", { name: "Account details" });
    expect(within(details).getByText("contact@example.com")).toBeVisible();
    await user.clear(within(details).getByLabelText("Name"));
    await user.type(within(details).getByLabelText("Name"), "Renamed account");
    await user.type(within(details).getByLabelText("Description"), "Renamed description");
    await user.click(within(details).getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(mocks.clientPut).toHaveBeenCalledWith(RESOURCE_PATH, {
        name: "Renamed account", description: "Renamed description",
      });
    });
    expect(await screen.findByRole("heading", { name: "Edit Renamed account" })).toBeVisible();
  });

  it("saves a quota change within the available capacity and follows the operation", async () => {
    mocks.clientPut.mockResolvedValue({ data: operation("reserved") });
    mockClientGet(operation("confirmed"));
    const user = userEvent.setup();
    renderEditor();

    const quota = screen.getByRole("form", { name: "Quotas" });
    expect(within(quota).getByLabelText("Storage quota")).toHaveValue(2);
    await user.clear(within(quota).getByLabelText("Storage quota"));
    await user.type(within(quota).getByLabelText("Storage quota"), "3");
    await user.click(within(quota).getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(mocks.clientPut).toHaveBeenCalledWith(`${RESOURCE_PATH}/quota`, {
        quota_bytes: String(3 * GIB), request_id: expect.any(String),
      });
    });
    expect(await within(quota).findByText("reserved (op-1)")).toBeVisible();
    expect(within(quota).getByLabelText("Storage quota")).toBeDisabled();
    await user.click(within(quota).getByRole("button", { name: "Retry" }));
    expect(mocks.clientPut).toHaveBeenNthCalledWith(2, ...mocks.clientPut.mock.calls[0]);

    await openTab(user, "User access");
    await openTab(user, "General");
    await user.click(within(quota).getByRole("button", { name: "Refresh status" }));
    expect(await within(quota).findByText("confirmed (op-1)")).toBeVisible();
    expect(mocks.clientGet).toHaveBeenCalledWith("/organizations/1/allocations/5/operations/op-1");
  });

  it("disables a quota above the available capacity but allows a decrease", async () => {
    const user = userEvent.setup();
    renderEditor();

    const quota = screen.getByRole("form", { name: "Quotas" });
    await user.clear(within(quota).getByLabelText("Storage quota"));
    await user.type(within(quota).getByLabelText("Storage quota"), "4");
    expect(within(quota).getByRole("button", { name: "Save" })).toBeDisabled();

    await user.clear(within(quota).getByLabelText("Storage quota"));
    await user.type(within(quota).getByLabelText("Storage quota"), "1");
    expect(within(quota).getByRole("button", { name: "Save" })).toBeEnabled();
  });

  it("blocks quota increases while the allocation requires reconciliation", async () => {
    const user = userEvent.setup();
    renderEditor(true);

    const quota = screen.getByRole("form", { name: "Quotas" });
    await user.clear(within(quota).getByLabelText("Storage quota"));
    await user.type(within(quota).getByLabelText("Storage quota"), "3");
    expect(within(quota).getByRole("button", { name: "Save" })).toBeDisabled();

    await user.clear(within(quota).getByLabelText("Storage quota"));
    await user.type(within(quota).getByLabelText("Storage quota"), "1");
    expect(within(quota).getByRole("button", { name: "Save" })).toBeEnabled();
  });

  it("disables a zero quota because the backend rejects it", async () => {
    const user = userEvent.setup();
    renderEditor();

    const quota = screen.getByRole("form", { name: "Quotas" });
    await user.clear(within(quota).getByLabelText("Storage quota"));
    await user.type(within(quota).getByLabelText("Storage quota"), "0");
    expect(within(quota).getByRole("button", { name: "Save" })).toBeDisabled();
  });

  /** Opens the delegated principal picker and stages one member as an unsaved grant row. */
  async function addPrincipal(user: ReturnType<typeof userEvent.setup>, access: Awaited<ReturnType<typeof openTab>>, name: string) {
    await user.click(access.getByRole("button", { name: "Add UI users" }));
    await user.click(await access.findByRole("checkbox", { name }));
    await user.click(access.getByRole("button", { name: "Add selected" }));
  }

  it("grants manager access to a selected member", async () => {
    const user = userEvent.setup();
    renderEditor();

    const access = await openTab(user, "User access");
    await addPrincipal(user, access, "Lab user");
    await user.selectOptions(access.getByRole("combobox", { name: "Manager role for Lab user" }), "account_administrator");
    await user.click(access.getByRole("button", { name: "Save grant for Lab user" }));

    await waitFor(() => {
      expect(mocks.clientPut).toHaveBeenCalledWith(`${RESOURCE_PATH}/grants/user/9`, {
        manager_role: "account_administrator", portal_role: null, browser_mode: null,
      });
    });
  });

  it.each([
    ["account", ["", "portal", "personal_iam"]],
    ["s3_user", ["", "personal_key"]],
  ] as const)("shows only the delegated sections and Browser modes for %s", async (kind, modes) => {
    const user = userEvent.setup();
    renderEditor(false, kind);

    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual(["General", "User access", "Delete"]);
    expect(screen.queryByLabelText("Object quota")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Tags")).not.toBeInTheDocument();
    const access = await openTab(user, "User access");
    await addPrincipal(user, access, "Lab user");
    const browserMode = access.getByRole("combobox", { name: "Browser access · Lab user" }) as HTMLSelectElement;
    expect(Array.from(browserMode.options, ({ value }) => value)).toEqual(modes);
    expect(access.getByRole("button", { name: "Save grant for Lab user" })).toBeDisabled();
  });

  it("removes an existing workspace grant", async () => {
    mocks.clientGet.mockResolvedValue({ data: [workspaceGrant({ manager_role: "account_administrator" })] });
    const user = userEvent.setup();
    renderEditor();

    const access = await openTab(user, "User access");
    await user.click(await access.findByRole("button", { name: "Remove grant for Lab user" }));

    await waitFor(() => {
      expect(mocks.clientPut).toHaveBeenCalledWith(`${RESOURCE_PATH}/grants/user/9`, {
        manager_role: null, portal_role: null, browser_mode: null,
      });
    });
  });

  it("explains provider-managed grants without editing them", async () => {
    mocks.clientGet.mockResolvedValue({
      data: [workspaceGrant({ provider_managed: true, manager_role: "account_administrator" })],
    });
    const user = userEvent.setup();
    renderEditor();

    const access = await openTab(user, "User access");

    expect(access.getByText("The provider manages this workspace grant.")).toBeVisible();
    expect(access.queryByRole("button", { name: /Save grant/ })).toBeNull();
    expect(access.queryByRole("button", { name: /Remove grant/ })).toBeNull();
  });

  it("deletes an empty native resource only after confirmation", async () => {
    mocks.clientPost.mockResolvedValue({ data: deletionOperation("confirmed") });
    const user = userEvent.setup();
    renderEditor();

    await user.click((await openTab(user, "Delete")).getByRole("button", { name: "Delete" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete native resource" });
    expect(within(dialog).getByText("Delete this RGW identity only if it is empty.")).toBeVisible();
    expect(mocks.clientPost).not.toHaveBeenCalled();
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));

    await waitFor(() => {
      expect(mocks.clientPost).toHaveBeenCalledWith(`${RESOURCE_PATH}/delete`, {
        confirmed: true, request_id: expect.any(String),
      });
    });
    expect(mocks.onBack).toHaveBeenCalled();
    expect(await screen.findByText("confirmed (op-1)")).toBeVisible();
  });

  it("follows a pending native deletion and refreshes its status", async () => {
    mocks.clientPost.mockResolvedValue({ data: deletionOperation("applying") });
    mockClientGet(deletionOperation("confirmed"));
    const user = userEvent.setup();
    renderEditor();

    await user.click((await openTab(user, "Delete")).getByRole("button", { name: "Delete" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete native resource" });
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));

    expect(await screen.findByText("applying (op-1)")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Refresh status" }));

    expect(await screen.findByText("confirmed (op-1)")).toBeVisible();
    expect(mocks.clientGet).toHaveBeenCalledWith("/organizations/1/allocations/5/operations/op-1");
    expect(mocks.onBack).toHaveBeenCalled();
  });

  it("surfaces a refused native deletion through the inline workflow error", async () => {
    mocks.clientPost.mockRejectedValue(new Error("The native account still holds buckets."));
    const user = userEvent.setup();
    render(
      <LanguageProvider>
        <MemoryRouter initialEntries={["/organization/1/accounts"]}>
          <Routes>
            <Route path="/organization/:organizationId/accounts" element={(
              <OrganizationWorkspaceProvider>
                <OrganizationResourceEditor path={RESOURCE_PATH} resource={resource} allocation={allocation}
                  organization={organization} busy={false} onBack={mocks.onBack}
                  perform={async (mutation, onError) => {
                    try {
                      await mutation();
                    } catch (cause) {
                      onError?.((cause as Error).message);
                    }
                  }} />
              </OrganizationWorkspaceProvider>
            )} />
          </Routes>
        </MemoryRouter>
      </LanguageProvider>,
    );

    await user.click((await openTab(user, "Delete")).getByRole("button", { name: "Delete" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete native resource" });
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));

    expect(await screen.findByText("The native account still holds buckets.")).toBeVisible();
    expect(screen.queryByText("applying (op-1)")).toBeNull();
  });
});

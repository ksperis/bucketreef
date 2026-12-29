import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type {
  AllocationOperation, DelegatedOrganization, DelegatedWorkspaceGrant, OrganizationResource, StorageAllocation,
} from "../../api/organizations";
import { LanguageProvider } from "../../components/language";
import OrganizationResourceEditor from "./OrganizationResourceEditor";

const mocks = vi.hoisted(() => ({
  clientGet: vi.fn(),
  clientPut: vi.fn(),
  clientPost: vi.fn(),
}));

vi.mock("../../api/client", () => ({
  default: { get: mocks.clientGet, put: mocks.clientPut, post: mocks.clientPost },
  isApiError: () => false,
}));

vi.mock("../../api/organizations", () => ({
  organizationPath: (id: number) => `/organizations/${id}`,
}));

vi.mock("../../components/GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({
    generalSettings: {
      manager_enabled: true, portal_enabled: true, browser_enabled: true,
      browser_root_enabled: true, browser_portal_enabled: true,
    },
  }),
}));

const GIB = 1024 * 1024 * 1024;
const RESOURCE_PATH = "/organizations/1/allocations/5/resources/account/3";

const resource: OrganizationResource = {
  kind: "account", id: 3, name: "Lab account", description: null,
  rgw_identifier: "RGW3", rgw_tenant: "", quota_bytes: 2 * GIB,
};

const allocation: StorageAllocation = {
  id: 5, storage_endpoint_id: 5, storage_endpoint_name: "Ceph canonical",
  capacity_bytes: 4 * GIB, scope_kind: "zone", scope_key: "zone-5",
  assigned_bytes: 2 * GIB, reserved_bytes: 0,
  available_bytes: GIB, reconciliation_required: false, resources: [resource],
};

const organization: DelegatedOrganization = {
  id: 1, name: "Research", description: null, is_active: true,
  allocations: [allocation],
  users: [{ id: 9, name: "Lab user", is_active: true, can_disable: false }],
  groups: [],
  can_provision_accounts: true, can_provision_s3_users: false,
};

function workspaceGrant(overrides: Partial<DelegatedWorkspaceGrant> = {}): DelegatedWorkspaceGrant {
  return {
    principal_kind: "user", principal_id: 9, manager_role: null, manager_access: false,
    portal_role: null, browser_mode: null, provider_managed: false, ...overrides,
  };
}

function operation(state: AllocationOperation["state"]): AllocationOperation {
  return {
    id: "op-1", resource_id: 3, resource_kind: "account", rgw_identifier: "RGW3", rgw_tenant: "",
    action: "quota", state, target_bytes: 3 * GIB, reserved_bytes: 0,
  };
}

function deletionOperation(state: AllocationOperation["state"]): AllocationOperation {
  return {
    id: "op-1", resource_id: 3, resource_kind: "account", rgw_identifier: "RGW3", rgw_tenant: "",
    action: "delete", state, target_bytes: null, reserved_bytes: 0,
  };
}

function renderEditor(reconciliationRequired = false) {
  return render(
    <LanguageProvider>
      <OrganizationResourceEditor path={RESOURCE_PATH} resource={resource}
        allocation={{ ...allocation, reconciliation_required: reconciliationRequired }}
        organization={organization} busy={false}
        perform={async (mutation) => { await mutation(); }} />
    </LanguageProvider>,
  );
}

async function openQuotaDialog(reconciliationRequired = false) {
  renderEditor(reconciliationRequired);
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Edit quota" }));
  const dialog = await screen.findByRole("dialog", { name: "Lab account" });
  return { user, dialog };
}

describe("OrganizationResourceEditor", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it("saves the resource name and description", async () => {
    const user = userEvent.setup();
    renderEditor();

    await user.click(screen.getByRole("button", { name: "Edit" }));
    const dialog = await screen.findByRole("dialog", { name: "Lab account" });
    await user.clear(within(dialog).getByLabelText("Name"));
    await user.type(within(dialog).getByLabelText("Name"), "Renamed account");
    await user.type(within(dialog).getByLabelText("Description"), "Renamed description");
    await user.click(within(dialog).getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(mocks.clientPut).toHaveBeenCalledWith(RESOURCE_PATH, {
        name: "Renamed account", description: "Renamed description",
      });
    });
  });

  it("saves a quota change within the available capacity and follows the operation", async () => {
    mocks.clientPut.mockResolvedValue({ data: operation("reserved") });
    mocks.clientGet.mockResolvedValue({ data: operation("confirmed") });
    const { user, dialog } = await openQuotaDialog();

    expect(within(dialog).getByLabelText("Storage quota")).toHaveValue(2);
    await user.clear(within(dialog).getByLabelText("Storage quota"));
    await user.type(within(dialog).getByLabelText("Storage quota"), "3");
    await user.click(within(dialog).getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(mocks.clientPut).toHaveBeenCalledWith(`${RESOURCE_PATH}/quota`, {
        quota_bytes: 3 * GIB, request_id: expect.any(String),
      });
    });
    expect(await within(dialog).findByText("reserved (op-1)")).toBeVisible();

    await user.click(within(dialog).getByRole("button", { name: "Refresh status" }));
    expect(await within(dialog).findByText("confirmed (op-1)")).toBeVisible();
    expect(mocks.clientGet).toHaveBeenCalledWith("/organizations/1/allocations/5/operations/op-1");
  });

  it("disables a quota above the available capacity but allows a decrease", async () => {
    const { user, dialog } = await openQuotaDialog();

    await user.clear(within(dialog).getByLabelText("Storage quota"));
    await user.type(within(dialog).getByLabelText("Storage quota"), "4");
    expect(within(dialog).getByRole("button", { name: "Save" })).toBeDisabled();

    await user.clear(within(dialog).getByLabelText("Storage quota"));
    await user.type(within(dialog).getByLabelText("Storage quota"), "1");
    expect(within(dialog).getByRole("button", { name: "Save" })).toBeEnabled();
  });

  it("blocks quota increases while the allocation requires reconciliation", async () => {
    const { user, dialog } = await openQuotaDialog(true);

    await user.clear(within(dialog).getByLabelText("Storage quota"));
    await user.type(within(dialog).getByLabelText("Storage quota"), "3");
    expect(within(dialog).getByRole("button", { name: "Save" })).toBeDisabled();

    await user.clear(within(dialog).getByLabelText("Storage quota"));
    await user.type(within(dialog).getByLabelText("Storage quota"), "1");
    expect(within(dialog).getByRole("button", { name: "Save" })).toBeEnabled();
  });

  it("disables a zero quota because the backend rejects it", async () => {
    const { user, dialog } = await openQuotaDialog();

    await user.clear(within(dialog).getByLabelText("Storage quota"));
    await user.type(within(dialog).getByLabelText("Storage quota"), "0");
    expect(within(dialog).getByRole("button", { name: "Save" })).toBeDisabled();
  });

  it("grants manager access to a selected member", async () => {
    mocks.clientGet.mockResolvedValue({ data: [] });
    const user = userEvent.setup();
    renderEditor();

    await user.click(screen.getByRole("button", { name: "Workspace access" }));
    const dialog = await screen.findByRole("dialog", { name: "Lab account" });
    await user.selectOptions(within(dialog).getByLabelText("Principal"), "9");
    await user.click(within(dialog).getByRole("checkbox", { name: "Manager" }));
    await user.click(within(dialog).getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(mocks.clientPut).toHaveBeenCalledWith(`${RESOURCE_PATH}/grants/user/9`, {
        manager_role: "account_administrator", portal_role: null, browser_mode: null,
      });
    });
  });

  it("removes an existing workspace grant", async () => {
    mocks.clientGet.mockResolvedValue({ data: [workspaceGrant({ manager_role: "account_administrator" })] });
    const user = userEvent.setup();
    renderEditor();

    await user.click(screen.getByRole("button", { name: "Workspace access" }));
    const dialog = await screen.findByRole("dialog", { name: "Lab account" });
    await user.selectOptions(within(dialog).getByLabelText("Principal"), "9");
    await user.click(within(dialog).getByRole("button", { name: "Remove grant" }));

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

    await user.click(screen.getByRole("button", { name: "Workspace access" }));
    const dialog = await screen.findByRole("dialog", { name: "Lab account" });
    await user.selectOptions(within(dialog).getByLabelText("Principal"), "9");

    expect(within(dialog).getByText("The provider manages this workspace grant.")).toBeVisible();
    expect(within(dialog).queryByRole("button", { name: "Save" })).toBeNull();
    expect(within(dialog).queryByRole("button", { name: "Remove grant" })).toBeNull();
  });

  it("deletes an empty native resource only after confirmation", async () => {
    mocks.clientPost.mockResolvedValue({ data: deletionOperation("confirmed") });
    const user = userEvent.setup();
    renderEditor();

    await user.click(screen.getByRole("button", { name: "Delete" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete native resource" });
    expect(within(dialog).getByText("Delete this RGW identity only if it is empty.")).toBeVisible();
    expect(mocks.clientPost).not.toHaveBeenCalled();
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));

    await waitFor(() => {
      expect(mocks.clientPost).toHaveBeenCalledWith(`${RESOURCE_PATH}/delete`, {
        confirmed: true, request_id: expect.any(String),
      });
    });
    expect(await screen.findByText("confirmed (op-1)")).toBeVisible();
  });

  it("follows a pending native deletion and refreshes its status", async () => {
    mocks.clientPost.mockResolvedValue({ data: deletionOperation("applying") });
    mocks.clientGet.mockResolvedValue({ data: deletionOperation("confirmed") });
    const user = userEvent.setup();
    renderEditor();

    await user.click(screen.getByRole("button", { name: "Delete" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete native resource" });
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));

    expect(await screen.findByText("applying (op-1)")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Refresh status" }));

    expect(await screen.findByText("confirmed (op-1)")).toBeVisible();
    expect(mocks.clientGet).toHaveBeenCalledWith("/organizations/1/allocations/5/operations/op-1");
  });

  it("surfaces a refused native deletion through the mutation error handler", async () => {
    const errors: string[] = [];
    mocks.clientPost.mockRejectedValue(new Error("The native account still holds buckets."));
    const user = userEvent.setup();
    render(
      <LanguageProvider>
        <OrganizationResourceEditor path={RESOURCE_PATH} resource={resource} allocation={allocation}
          organization={organization} busy={false}
          perform={async (mutation, onError) => {
            try {
              await mutation();
            } catch (cause) {
              (onError ?? ((message: string) => errors.push(message)))((cause as Error).message);
            }
          }} />
      </LanguageProvider>,
    );

    await user.click(screen.getByRole("button", { name: "Delete" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete native resource" });
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));

    await waitFor(() => {
      expect(errors).toContain("The native account still holds buckets.");
    });
    expect(screen.queryByText("applying (op-1)")).toBeNull();
  });
});
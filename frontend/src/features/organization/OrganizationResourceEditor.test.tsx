import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type {
  AllocationOperation, DelegatedOrganization, OrganizationResource, StorageAllocation,
} from "../../api/organizations";
import { LanguageProvider } from "../../components/language";
import OrganizationResourceEditor from "./OrganizationResourceEditor";

const mocks = vi.hoisted(() => ({
  clientGet: vi.fn(),
  clientPut: vi.fn(),
}));

vi.mock("../../api/client", () => ({
  default: { get: mocks.clientGet, put: mocks.clientPut },
  isApiError: () => false,
}));

vi.mock("../../api/organizations", () => ({
  organizationPath: (id: number) => `/organizations/${id}`,
}));

const GIB = 1024 * 1024 * 1024;
const RESOURCE_PATH = "/organizations/1/allocations/5/resources/account/3";

const resource: OrganizationResource = {
  kind: "account", id: 3, name: "Lab account", description: null,
  rgw_identifier: "RGW3", rgw_tenant: "", quota_bytes: 2 * GIB,
};

const allocation: StorageAllocation = {
  id: 5, storage_endpoint_id: 5, storage_endpoint_name: "Ceph canonical",
  capacity_bytes: 4 * GIB, assigned_bytes: 2 * GIB, reserved_bytes: 0,
  available_bytes: GIB, reconciliation_required: false, resources: [resource],
};

const organization: DelegatedOrganization = {
  id: 1, name: "Research", description: null, is_active: true,
  allocations: [allocation], users: [], groups: [],
  can_provision_accounts: true, can_provision_s3_users: false,
};

function operation(state: AllocationOperation["state"]): AllocationOperation {
  return {
    id: "op-1", resource_id: 3, resource_kind: "account", rgw_identifier: "RGW3", rgw_tenant: "",
    action: "quota", state, target_bytes: 3 * GIB, reserved_bytes: 0,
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
});
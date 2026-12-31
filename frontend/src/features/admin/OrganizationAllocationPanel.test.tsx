/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AllocationOperation, OrganizationResource, StorageAllocation } from "../../api/organizations";
import { LanguageProvider } from "../../components/language";
import { formatBytes } from "../../utils/format";
import OrganizationAllocationPanel from "./OrganizationAllocationPanel";

const mocks = vi.hoisted(() => ({
  clientGet: vi.fn(),
  clientPut: vi.fn(),
  clientPost: vi.fn(),
  clientDelete: vi.fn(),
}));

vi.mock("../../api/client", () => ({
  default: {
    get: mocks.clientGet, put: mocks.clientPut, post: mocks.clientPost, delete: mocks.clientDelete,
  },
  isApiError: (error: unknown) => Boolean(error && typeof error === "object" && "isApiError" in error),
}));

vi.mock("../../api/accounts", () => ({
  listS3Accounts: vi.fn().mockResolvedValue({
    items: [{ id: 8, name: "Unassigned account" }], total: 1, page: 1, page_size: 25,
  }),
}));

vi.mock("../../api/s3Users", () => ({
  listS3Users: vi.fn().mockResolvedValue({ items: [], total: 0, page: 1, page_size: 25 }),
}));

const GIB = 1024 * 1024 * 1024;
const PATH = "/admin/organizations/1/allocations/5";

const resource: OrganizationResource = {
  kind: "account", id: 3, name: "Lab account", description: null,
  rgw_identifier: "RGW3", rgw_tenant: "", email: null, quota_bytes: String(2 * GIB),
};

function allocation(overrides: Partial<StorageAllocation> = {}): StorageAllocation {
  return {
    id: 5, storage_endpoint_id: 5, storage_endpoint_name: "Ceph canonical",
    capacity_bytes: String(4 * GIB), scope_kind: "zone", scope_key: "zone-a",
    assigned_bytes: String(GIB), reserved_bytes: "0",
    available_bytes: String(3 * GIB), reconciliation_required: false, resources: [resource],
    ...overrides,
  };
}

function operation(state: AllocationOperation["state"]): AllocationOperation {
  return {
    id: "op-1", resource_id: 3, resource_kind: "account", rgw_identifier: "RGW3", rgw_tenant: "",
    action: "quota", state, target_bytes: String(3 * GIB), reserved_bytes: "0",
  };
}

function renderPanel(current = allocation()) {
  return render(
    <LanguageProvider>
      <MemoryRouter>
        <OrganizationAllocationPanel allocation={current} path={PATH} busy={false}
          organizationId={1} perform={async (mutation) => { await mutation(); }} />
      </MemoryRouter>
    </LanguageProvider>,
  );
}

function panel() {
  return within(screen.getByRole("region", { name: "Ceph canonical" }));
}

describe("OrganizationAllocationPanel", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it("shows the capacity state including available bytes", () => {
    renderPanel();

    expect(panel().getByText(formatBytes(4 * GIB))).toBeVisible();
    expect(panel().getByText(formatBytes(3 * GIB))).toBeVisible();
    expect(screen.queryByText("Reconciliation required")).toBeNull();
  });

  it("warns and hides the available capacity when reconciliation is required", () => {
    renderPanel(allocation({ reconciliation_required: true }));

    expect(panel().getByText("Reconciliation required")).toBeVisible();
    expect(panel().queryByText(formatBytes(3 * GIB))).toBeNull();
  });

  it("attaches a previewed native identity and reuses the request ID while the outcome is pending", async () => {
    mocks.clientGet.mockResolvedValue({ data: { blockers: [], quota_bytes: String(2 * GIB), available_bytes: String(3 * GIB) } });
    mocks.clientPost
      .mockResolvedValueOnce({ data: { ...operation("reserved"), action: "attach", resource_id: 8 } })
      .mockResolvedValueOnce({ data: { ...operation("confirmed"), action: "attach", resource_id: 8 } });
    const user = userEvent.setup();
    renderPanel();

    await panel().findByRole("option", { name: "Unassigned account" });
    await user.selectOptions(panel().getByLabelText("Existing resource"), "8");
    await user.click(panel().getByRole("button", { name: "Preview attachment" }));
    expect(mocks.clientGet).toHaveBeenCalledWith(`${PATH}/resources/account/8/preview`);
    const attach = await panel().findByRole("button", { name: "Attach resource" });
    await user.click(attach);
    expect(await panel().findByText("reserved (op-1)")).toBeVisible();

    await user.click(attach);
    expect(await panel().findByText("confirmed (op-1)")).toBeVisible();
    expect(mocks.clientPost).toHaveBeenCalledWith(`${PATH}/resources/account/8/attach`, {
      expected_quota_bytes: String(2 * GIB), request_id: expect.any(String),
    });
    expect(mocks.clientPost).toHaveBeenCalledTimes(2);
    expect(mocks.clientPost.mock.calls[0]).toEqual(mocks.clientPost.mock.calls[1]);
    expect(panel().queryByRole("button", { name: "Attach resource" })).toBeNull();
  });

  it("deletes an empty allocation only after confirmation in provider mode", async () => {
    const user = userEvent.setup();
    renderPanel(allocation({ resources: [] }));

    await user.click(screen.getByRole("button", { name: "Delete allocation" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Delete" }));

    await waitFor(() => {
      expect(mocks.clientDelete).toHaveBeenCalledWith(PATH);
    });
  });

  it("lists provider operations with localized action labels", async () => {
    mocks.clientGet.mockResolvedValue({ data: [operation("reserved")] });
    const user = userEvent.setup();
    renderPanel();

    expect(screen.getByText("Provider controls")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Pending operations" }));

    expect(await screen.findByText("RGW3 · Quota · reserved · op-1")).toBeVisible();
  });

  it("keeps the provider resource list read-only without provisioning or native deletion", () => {
    renderPanel();

    expect(panel().getByText(/Lab account/)).toBeVisible();
    expect(panel().queryByRole("button", { name: "Edit quota" })).toBeNull();
    expect(panel().queryByRole("button", { name: "Delete" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Provision" })).toBeNull();
    expect(screen.queryByText("Restore recorded quota")).toBeNull();
    expect(screen.getByLabelText("Resource type")).toBeVisible();
    expect(screen.getByLabelText("Existing resource")).toBeVisible();
  });
});

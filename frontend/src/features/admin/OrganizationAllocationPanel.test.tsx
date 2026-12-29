/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AllocationOperation, OrganizationResource, OrganizationUsage, StorageAllocation } from "../../api/organizations";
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
  listS3Accounts: vi.fn().mockResolvedValue({ items: [], total: 0, page: 1, page_size: 25 }),
}));

vi.mock("../../api/s3Users", () => ({
  listS3Users: vi.fn().mockResolvedValue({ items: [], total: 0, page: 1, page_size: 25 }),
}));

const GIB = 1024 * 1024 * 1024;
const PATH = "/organizations/1/allocations/5";

const resource: OrganizationResource = {
  kind: "account", id: 3, name: "Lab account", description: null,
  rgw_identifier: "RGW3", rgw_tenant: "", quota_bytes: 2 * GIB,
};

function allocation(overrides: Partial<StorageAllocation> = {}): StorageAllocation {
  return {
    id: 5, storage_endpoint_id: 5, storage_endpoint_name: "Ceph canonical",
    capacity_bytes: 4 * GIB, scope_kind: "zone", scope_key: "zone-a",
    assigned_bytes: GIB, reserved_bytes: 0,
    available_bytes: 3 * GIB, reconciliation_required: false, resources: [resource],
    ...overrides,
  };
}

function operation(state: AllocationOperation["state"]): AllocationOperation {
  return {
    id: "op-1", resource_id: 3, resource_kind: "account", rgw_identifier: "RGW3", rgw_tenant: "",
    action: "quota", state, target_bytes: 3 * GIB, reserved_bytes: 0,
  };
}

function usage(overrides: Partial<OrganizationUsage> = {}): OrganizationUsage {
  return {
    used_bytes: GIB / 4, observed_resources: 1, fresh_resources: 1, total_resources: 1,
    oldest_sample_at: null, latest_sample_at: null, state: "partial", ...overrides,
  };
}

function renderPanel(props: {
  allocation?: StorageAllocation;
  organizationId?: number;
  canProvision?: boolean;
  provisionKinds?: ("account" | "s3_user")[];
  usage?: OrganizationUsage;
  readOnly?: boolean;
} = {}) {
  const { allocation: current = allocation(), organizationId, canProvision = false, provisionKinds, usage: usageRow, readOnly } = props;
  return render(
    <LanguageProvider>
      <MemoryRouter>
        <OrganizationAllocationPanel allocation={current} path={PATH} busy={false}
          canProvision={canProvision} provisionKinds={provisionKinds}
          organizationId={organizationId} usage={usageRow} readOnly={readOnly}
          perform={async (mutation) => { await mutation(); }} />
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

  it("shows the capacity state and hides available bytes while reconciling", () => {
    renderPanel();

    expect(panel().getByText(formatBytes(4 * GIB))).toBeVisible();
    expect(panel().getByText(formatBytes(3 * GIB))).toBeVisible();
    expect(screen.queryByText("Reconciliation required")).toBeNull();
  });

  it("warns and hides the available capacity when reconciliation is required", () => {
    renderPanel({ allocation: allocation({ reconciliation_required: true }) });

    expect(panel().getByText("Reconciliation required")).toBeVisible();
    expect(panel().queryByText(formatBytes(3 * GIB))).toBeNull();
  });

  it("shows the delegated usage hint instead of a zero reading", () => {
    renderPanel({ usage: usage() });

    expect(panel().getByText(formatBytes(GIB / 4))).toBeVisible();
    expect(panel().getByText("Partial coverage")).toBeVisible();
  });

  it("edits a resource quota within the allocation headroom and follows the operation", async () => {
    mocks.clientPut.mockResolvedValue({ data: operation("reserved") });
    mocks.clientGet.mockResolvedValue({ data: operation("confirmed") });
    const user = userEvent.setup();
    renderPanel();

    await user.click(panel().getByRole("button", { name: "Edit quota" }));
    const quota = panel().getByLabelText("Storage quota: Lab account");
    expect(quota).toHaveValue(2);
    await user.clear(quota);
    await user.type(quota, "3");
    await user.click(panel().getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(mocks.clientPut).toHaveBeenCalledWith(`${PATH}/resources/account/3/quota`, {
        quota_bytes: 3 * GIB, request_id: expect.any(String),
      });
    });
    expect(await panel().findByText("reserved (op-1)")).toBeVisible();

    await user.click(panel().getByRole("button", { name: "Refresh status" }));
    expect(await panel().findByText("confirmed (op-1)")).toBeVisible();
    expect(mocks.clientGet).toHaveBeenCalledWith(`${PATH}/operations/op-1`);
  });

  it("blocks quota changes above the available capacity and zero", async () => {
    const user = userEvent.setup();
    renderPanel();

    await user.click(panel().getByRole("button", { name: "Edit quota" }));
    const quota = panel().getByLabelText("Storage quota: Lab account");
    const save = () => panel().getByRole("button", { name: "Save" });

    await user.clear(quota);
    await user.type(quota, "0");
    expect(save()).toBeDisabled();

    await user.clear(quota);
    await user.type(quota, "6");
    expect(save()).toBeDisabled();

    await user.clear(quota);
    await user.type(quota, "1");
    expect(save()).toBeEnabled();
  });

  it("provisions a native resource inside the allocation capacity", async () => {
    mocks.clientPost.mockResolvedValue({ data: operation("reserved") });
    const user = userEvent.setup();
    renderPanel({ canProvision: true, provisionKinds: ["account"] });

    await user.type(panel().getByLabelText("Name"), "Lab account");
    await user.type(panel().getByLabelText("Storage quota"), "2");
    await user.click(panel().getByRole("button", { name: "Provision" }));

    await waitFor(() => {
      expect(mocks.clientPost).toHaveBeenCalledWith(`${PATH}/accounts`, {
        name: "Lab account", quota_bytes: 2 * GIB, request_id: expect.any(String),
      });
    });
    expect(await panel().findByText("reserved (op-1)")).toBeVisible();
  });

  it("deletes an empty allocation only after confirmation in provider mode", async () => {
    const user = userEvent.setup();
    renderPanel({ allocation: allocation({ resources: [] }), organizationId: 1 });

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
    renderPanel({ organizationId: 1 });

    expect(screen.getByText("Provider controls")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Pending operations" }));

    expect(await screen.findByText("RGW3 · Quota · reserved · op-1")).toBeVisible();
  });

  it("keeps the provider resource list read-only without provisioning or native deletion", () => {
    renderPanel({ organizationId: 1, canProvision: true });

    expect(panel().getByText(/Lab account/)).toBeVisible();
    expect(panel().queryByRole("button", { name: "Edit quota" })).toBeNull();
    expect(panel().queryByRole("button", { name: "Delete" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Provision" })).toBeNull();
    expect(screen.queryByText("Restore recorded quota")).toBeNull();
    expect(screen.getByLabelText("Resource type")).toBeVisible();
    expect(screen.getByLabelText("Existing resource")).toBeVisible();
  });

  it("hides quota editing and provisioning in the delegated read-only mode", () => {
    renderPanel({ canProvision: true, provisionKinds: ["account"], readOnly: true });

    expect(panel().getByText(/Lab account/)).toBeVisible();
    expect(panel().queryByRole("button", { name: "Edit quota" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Provision" })).toBeNull();
  });
});
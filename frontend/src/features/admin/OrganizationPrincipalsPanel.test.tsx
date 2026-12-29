/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { OrganizationDetail } from "../../api/organizations";
import { LanguageProvider } from "../../components/language";
import OrganizationPrincipalsPanel from "./OrganizationPrincipalsPanel";

const mocks = vi.hoisted(() => ({
  clientGet: vi.fn(),
  clientPut: vi.fn(),
  clientDelete: vi.fn(),
  listUserOptions: vi.fn(),
  listGroupOptions: vi.fn(),
}));

vi.mock("../../api/client", () => ({
  default: { get: mocks.clientGet, put: mocks.clientPut, delete: mocks.clientDelete },
  isApiError: (error: unknown) => Boolean(error && typeof error === "object" && "isApiError" in error),
}));

vi.mock("../../api/users", () => ({ listUserOptions: mocks.listUserOptions }));
vi.mock("../../api/groups", () => ({ listGroupOptions: mocks.listGroupOptions }));

vi.mock("../../api/organizations", () => ({
  organizationAdminPath: (orgId: number, kind: string, id: number) =>
    `/admin/organizations/${orgId}/administrators/${kind}/${id}`,
  organizationPrincipalPath: (orgId: number, kind: string, id: number) =>
    `/admin/organizations/${orgId}/principals/${kind}/${id}`,
}));

const GIB = 1024 * 1024 * 1024;

const organization: OrganizationDetail = {
  id: 1, name: "Research", description: null, is_active: true,
  user_admins: [{ id: 4, name: "Lab admin" }],
  group_admins: [],
  users: [{ id: 9, name: "Lab user" }],
  groups: [],
  allocations: [{
    id: 5, storage_endpoint_id: 5, storage_endpoint_name: "Ceph canonical",
    capacity_bytes: 4 * GIB, scope_kind: "zone", scope_key: "zone-5",
    assigned_bytes: GIB, reserved_bytes: 0,
    available_bytes: 3 * GIB, reconciliation_required: false, resources: [],
  }],
};

function renderPanel(overrides: Partial<OrganizationDetail> = {}) {
  return render(
    <LanguageProvider>
      <MemoryRouter>
        <OrganizationPrincipalsPanel organization={{ ...organization, ...overrides }} busy={false}
          perform={async (mutation) => { await mutation(); }} />
      </MemoryRouter>
    </LanguageProvider>,
  );
}

async function selectPrincipal() {
  await screen.findByRole("option", { name: "Lab user" });
  await userEvent.setup().selectOptions(screen.getByLabelText("Principal"), "9");
}

describe("OrganizationPrincipalsPanel", () => {
  beforeEach(() => {
    mocks.listUserOptions.mockResolvedValue({
      items: [{ id: 9, full_name: "Lab user", email: "lab@example.com" }],
      total: 1, page: 1, page_size: 25,
    });
    mocks.listGroupOptions.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 25 });
  });

  afterEach(() => {
    vi.clearAllMocks();
  });

  it("links the scoped provider pages and lists the organization administrators", () => {
    renderPanel();

    expect(screen.getByRole("link", { name: /UI Users/ })).toHaveAttribute("href", "/admin/users?organization_id=1");
    expect(screen.getByRole("link", { name: /UI Groups/ })).toHaveAttribute("href", "/admin/groups?organization_id=1");
    expect(screen.getByText("Lab admin")).toBeVisible();
  });

  it("revokes administration from the confirmation-free row action", async () => {
    const user = userEvent.setup();
    renderPanel();

    await user.click(screen.getByRole("button", { name: "Revoke administration" }));

    await waitFor(() => {
      expect(mocks.clientDelete).toHaveBeenCalledWith("/admin/organizations/1/administrators/user/4");
    });
  });

  it("previews an attachment and assigns it once the blockers clear", async () => {
    mocks.clientGet
      .mockResolvedValueOnce({ data: { blockers: ["Tenant mismatch"], quota_bytes: 0 } })
      .mockResolvedValueOnce({ data: { blockers: [], quota_bytes: 2 * GIB } });
    const user = userEvent.setup();
    renderPanel();

    await selectPrincipal();
    await user.click(screen.getByRole("button", { name: "Preview attachment" }));
    expect(await screen.findByText("Tenant mismatch")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Assign to organization" })).toBeNull();

    await user.click(screen.getByRole("button", { name: "Preview attachment" }));
    await user.click(await screen.findByRole("button", { name: "Assign to organization" }));

    await waitFor(() => {
      expect(mocks.clientPut).toHaveBeenCalledWith("/admin/organizations/1/principals/user/9");
    });
  });

  it("grants administration without a preview", async () => {
    const user = userEvent.setup();
    renderPanel();

    await selectPrincipal();
    await user.click(screen.getByRole("button", { name: "Grant administration" }));

    await waitFor(() => {
      expect(mocks.clientPut).toHaveBeenCalledWith("/admin/organizations/1/administrators/user/9");
    });
  });

  it("keeps the attachment preview disabled while the organization is inactive", async () => {
    renderPanel({ is_active: false });
    await selectPrincipal();

    expect(screen.getByRole("button", { name: "Preview attachment" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Grant administration" })).toBeEnabled();
  });
});
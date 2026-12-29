/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { OrganizationDetail } from "../../api/organizations";
import { LanguageProvider } from "../../components/language";
import type { OrganizationAction } from "./OrganizationFields";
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
  users: [{ id: 9, name: "Lab user", full_name: "Lab user", email: "lab@example.com", avatar: null }],
  groups: [{ id: 3, name: "Lab group", description: "Research team", avatar: null }],
  user_admins: [{ id: 4, name: "Lab admin", full_name: "Lab admin", email: "admin@example.com", avatar: null }],
  group_admins: [],
  allocations: [{
    id: 5, storage_endpoint_id: 5, storage_endpoint_name: "Ceph canonical",
    capacity_bytes: 4 * GIB, scope_kind: "zone", scope_key: "zone-5",
    assigned_bytes: GIB, reserved_bytes: 0,
    available_bytes: 3 * GIB, reconciliation_required: false, resources: [],
  }],
};

function renderPanel(overrides: Partial<OrganizationDetail> = {}, perform?: OrganizationAction) {
  return render(
    <LanguageProvider>
      <MemoryRouter>
        <OrganizationPrincipalsPanel
          organization={{ ...organization, ...overrides }}
          busy={false}
          perform={perform ?? (async (mutation) => { await mutation(); })}
        />
      </MemoryRouter>
    </LanguageProvider>,
  );
}

function sectionScope(name: "Members" | "Administrators") {
  const heading = screen.getByRole("heading", { name });
  const scope = heading.closest("section");
  if (!scope) throw new Error(`Missing ${name} section`);
  return within(scope);
}

describe("OrganizationPrincipalsPanel", () => {
  beforeEach(() => {
    mocks.listUserOptions.mockResolvedValue({
      items: [
        { id: 9, email: "lab@example.com", full_name: "Lab user", avatar: null, role: "ui_user" },
        { id: 12, email: "first@example.com", full_name: null, avatar: null, role: "ui_user" },
        { id: 13, email: "second@example.com", full_name: null, avatar: null, role: "ui_user" },
      ],
      total: 3, page: 1, page_size: 25, has_next: false,
    });
    mocks.listGroupOptions.mockResolvedValue({
      items: [
        { id: 3, name: "Lab group", system_key: null, description: "Research team", avatar: null },
        { id: 7, name: "New group", system_key: null, description: null, avatar: null },
      ],
      total: 2, page: 1, page_size: 25, has_next: false,
    });
  });

  afterEach(() => {
    vi.clearAllMocks();
  });

  it("links the scoped provider pages and lists members and administrators with identity", () => {
    renderPanel();

    expect(screen.getByRole("link", { name: /UI Users/ })).toHaveAttribute("href", "/admin/users?organization_id=1");
    expect(screen.getByRole("link", { name: /UI Groups/ })).toHaveAttribute("href", "/admin/groups?organization_id=1");

    const members = sectionScope("Members");
    expect(members.getByText("2 linked")).toBeInTheDocument();
    expect(members.getByText("Lab user")).toBeVisible();
    expect(members.getByText("lab@example.com")).toBeVisible();
    expect(members.getByText("Lab group")).toBeVisible();
    expect(members.getByText("Research team")).toBeVisible();
    expect(members.getByText("UI User")).toBeInTheDocument();
    expect(members.getByText("UI Group")).toBeInTheDocument();
    expect(members.getByRole("columnheader", { name: "Administrator" })).toBeInTheDocument();

    const administrators = sectionScope("Administrators");
    expect(administrators.getByText("1 linked")).toBeInTheDocument();
    expect(administrators.getByText("Lab admin")).toBeVisible();
    expect(administrators.getByText("admin@example.com")).toBeVisible();
    expect(administrators.getByRole("button", { name: "Revoke administration" })).toBeEnabled();
  });

  it("opens the members user picker, hides linked principals, and adds the selection", async () => {
    const user = userEvent.setup();
    renderPanel();

    await user.click(sectionScope("Members").getByRole("button", { name: "Add UI users" }));

    expect(await screen.findByRole("searchbox", { name: "Search UI users" })).toBeVisible();
    await waitFor(() => {
      expect(mocks.listUserOptions).toHaveBeenCalledWith({ page: 1, page_size: 25 });
    });

    const available = await screen.findByRole("checkbox", { name: "first@example.com" });
    expect(screen.queryByRole("checkbox", { name: "lab@example.com" })).toBeNull();

    await user.click(available);
    await user.click(screen.getByRole("button", { name: "Add selected" }));

    await waitFor(() => {
      expect(mocks.clientPut).toHaveBeenCalledWith("/admin/organizations/1/principals/user/12");
    });
    await waitFor(() => {
      expect(screen.queryByRole("searchbox", { name: "Search UI users" })).toBeNull();
    });
  });

  it("searches user options from the picker", async () => {
    const user = userEvent.setup();
    renderPanel();

    await user.click(sectionScope("Members").getByRole("button", { name: "Add UI users" }));
    const search = await screen.findByRole("searchbox", { name: "Search UI users" });
    await user.type(search, "first");

    await waitFor(() => {
      expect(mocks.listUserOptions).toHaveBeenCalledWith({ page: 1, page_size: 25, search: "first" });
    }, { timeout: 2000 });
  });

  it("adds member groups through the group picker", async () => {
    const user = userEvent.setup();
    renderPanel();

    await user.click(sectionScope("Members").getByRole("button", { name: "Add UI groups" }));

    expect(await screen.findByRole("searchbox", { name: "Search UI groups" })).toBeVisible();
    const available = await screen.findByRole("checkbox", { name: "New group" });
    expect(screen.queryByRole("checkbox", { name: "Lab group" })).toBeNull();

    await user.click(available);
    await user.click(screen.getByRole("button", { name: "Add selected" }));

    await waitFor(() => {
      expect(mocks.clientPut).toHaveBeenCalledWith("/admin/organizations/1/principals/group/7");
    });
  });

  it("grants administration to a member platform user from the administrators section", async () => {
    const user = userEvent.setup();
    renderPanel();

    await user.click(sectionScope("Administrators").getByRole("button", { name: "Add UI users" }));

    const member = await screen.findByRole("checkbox", { name: "lab@example.com" });
    await user.click(member);
    await user.click(screen.getByRole("button", { name: "Add selected" }));

    await waitFor(() => {
      expect(mocks.clientPut).toHaveBeenCalledWith("/admin/organizations/1/administrators/user/9");
    });
  });

  it("applies multi-selections sequentially and stops at the first blocker", async () => {
    const user = userEvent.setup();
    const errors: string[] = [];
    mocks.clientPut
      .mockRejectedValueOnce(new Error("Principal has attachments"))
      .mockResolvedValue(undefined);
    renderPanel({}, async (mutation) => {
      try {
        await mutation();
      } catch (cause) {
        errors.push(cause instanceof Error ? cause.message : String(cause));
      }
    });

    await user.click(sectionScope("Members").getByRole("button", { name: "Add UI users" }));
    await user.click(await screen.findByRole("checkbox", { name: "first@example.com" }));
    await user.click(await screen.findByRole("checkbox", { name: "second@example.com" }));
    await user.click(screen.getByRole("button", { name: "Add selected" }));

    await waitFor(() => {
      expect(errors).toEqual(["first@example.com: Principal has attachments"]);
    });
    expect(mocks.clientPut).toHaveBeenCalledTimes(1);
    expect(mocks.clientPut).toHaveBeenCalledWith("/admin/organizations/1/principals/user/12");
  });

  it("revokes administration from the row action", async () => {
    const user = userEvent.setup();
    renderPanel();

    await user.click(screen.getByRole("button", { name: "Revoke administration" }));

    await waitFor(() => {
      expect(mocks.clientDelete).toHaveBeenCalledWith("/admin/organizations/1/administrators/user/4");
    });
  });

  it("keeps member additions disabled while the organization is inactive but allows administration", () => {
    renderPanel({ is_active: false });

    const members = sectionScope("Members");
    expect(members.getByRole("button", { name: "Add UI users" })).toBeDisabled();
    expect(members.getByRole("button", { name: "Add UI groups" })).toBeDisabled();

    const administrators = sectionScope("Administrators");
    expect(administrators.getByRole("button", { name: "Add UI users" })).toBeEnabled();
    expect(administrators.getByRole("button", { name: "Add UI groups" })).toBeEnabled();
  });

  it("closes the picker without mutating when cancelled", async () => {
    const user = userEvent.setup();
    renderPanel();

    await user.click(sectionScope("Members").getByRole("button", { name: "Add UI users" }));
    await screen.findByRole("searchbox", { name: "Search UI users" });
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    await waitFor(() => {
      expect(screen.queryByRole("searchbox", { name: "Search UI users" })).toBeNull();
    });
    expect(mocks.clientPut).not.toHaveBeenCalled();
  });
});
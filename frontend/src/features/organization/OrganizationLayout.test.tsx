import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import type { DelegatedOrganization, OrganizationSummary } from "../../api/organizations";
import { LanguageProvider } from "../../components/language";
import { buildEffectiveUserAccess } from "../../test/effectiveAccess";
import OrganizationLayout, { buildOrganizationNav } from "./OrganizationLayout";
import { parseOrganizationIdParam } from "./OrganizationContext";
import { setSessionUserCache } from "../../utils/workspaces";

const mocks = vi.hoisted(() => ({
  organizations: [] as OrganizationSummary[],
  details: new Map<number, DelegatedOrganization>(),
  listDelegatedOrganizations: vi.fn(),
  getDelegatedOrganization: vi.fn(),
  getWorkspaceAccess: vi.fn().mockResolvedValue({
    admin: { available: true, context_count: 1 },
    ceph_admin: { available: false, context_count: 0 },
    storage_ops: { available: false, context_count: 0 },
    manager: { available: false, context_count: 0 },
    portal: { available: false, context_count: 0 },
    browser: { available: false, context_count: 0 },
    organization: { available: true, context_count: 2 },
    default_workspace: "organization",
  }),
  generalSettings: {
    organizations_enabled: true,
    manager_enabled: true,
    portal_enabled: false,
    browser_enabled: false,
    browser_root_enabled: false,
    cost_enabled: false,
    documentation_base_url: "https://docs.bucketreef.ksperis.com",
  },
}));

vi.mock("../../api/organizations", () => ({
  listDelegatedOrganizations: mocks.listDelegatedOrganizations,
  getDelegatedOrganization: mocks.getDelegatedOrganization,
  organizationPath: (id: number) => `/organizations/${id}`,
}));

vi.mock("../../auth/useRecentWebAuthnStepUp", () => ({
  useRecentWebAuthnStepUp: () => ({
    runWithStepUp: (mutation: () => Promise<unknown>) => mutation(),
    verificationDialog: null,
  }),
  isRecentWebAuthnVerificationCancelled: () => false,
}));

vi.mock("../../api/executionContexts", () => ({
  getWorkspaceAccess: mocks.getWorkspaceAccess,
}));

vi.mock("../../components/GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({
    generalSettings: mocks.generalSettings,
    loading: false,
    runtimeSurfaces: {
      admin: true,
      ceph_admin: false,
      storage_ops: false,
      manager: true,
      portal: false,
      browser: false,
      organization: true,
    },
  }),
}));

vi.mock("../../components/ThemeToggle", () => ({
  default: () => <button type="button">Theme</button>,
}));

function organizationSummary(id: number, name: string): OrganizationSummary {
  return { id, name, description: null, is_active: true };
}

function delegatedOrganization(id: number, name: string): DelegatedOrganization {
  return {
    ...organizationSummary(id, name),
    allocations: [],
    users: [{
      id: 11, name: "Member One", email: "member.one@example.com", full_name: "Member One", avatar: null,
      is_active: true, can_disable: true,
    }],
    groups: [],
    can_provision_accounts: true,
    can_provision_s3_users: false,
  };
}

function renderLayout(path: string) {
  const stub = (name: string) => <div>{name} page</div>;
  return render(
    <LanguageProvider>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/organization/:organizationId" element={<OrganizationLayout />}>
            <Route index element={stub("Dashboard")} />
            <Route path="allocations" element={stub("Allocation")} />
            <Route path="members" element={stub("Members")} />
            <Route path="groups" element={stub("Groups")} />
            <Route path="accounts" element={stub("RGW Accounts")} />
            <Route path="users" element={stub("RGW Users")} />
            <Route path="activity" element={stub("Activity")} />
            <Route path="*" element={stub("Unknown")} />
          </Route>
        </Routes>
      </MemoryRouter>
    </LanguageProvider>,
  );
}

describe("buildOrganizationNav", () => {
  it("links every routed workspace page under the selected organization", () => {
    const sections = buildOrganizationNav(7, (message) => message);
    expect(sections).toHaveLength(1);
    expect(sections[0].links.map((link) => [link.to, link.label])).toEqual([
      ["/organization/7", "Dashboard"],
      ["/organization/7/allocations", "Allocation"],
      ["/organization/7/members", "Members"],
      ["/organization/7/groups", "Groups"],
      ["/organization/7/accounts", "RGW Accounts"],
      ["/organization/7/users", "RGW Users"],
      ["/organization/7/activity", "Activity"],
    ]);
    expect(sections[0].links[0].end).toBe(true);
  });
});

describe("parseOrganizationIdParam", () => {
  it("accepts only positive safe integers", () => {
    expect(parseOrganizationIdParam("7")).toBe(7);
    expect(parseOrganizationIdParam("0")).toBeNull();
    expect(parseOrganizationIdParam("-1")).toBeNull();
    expect(parseOrganizationIdParam("1.5")).toBeNull();
    expect(parseOrganizationIdParam("abc")).toBeNull();
    expect(parseOrganizationIdParam(undefined)).toBeNull();
  });
});

describe("OrganizationLayout", () => {
  beforeEach(() => {
    setSessionUserCache({
      id: 1,
      email: "delegate@example.test",
      full_name: "Delegate",
      role: "ui_user",
      authType: "password",
      effective_access: buildEffectiveUserAccess(),
    });
    mocks.listDelegatedOrganizations.mockImplementation(() => Promise.resolve(mocks.organizations));
    mocks.getDelegatedOrganization.mockImplementation((id: number) => {
      const detail = mocks.details.get(id);
      return detail ? Promise.resolve(detail) : Promise.reject(new Error("not found"));
    });
  });

  afterEach(() => {
    act(() => setSessionUserCache(null));
    window.localStorage.clear();
    mocks.organizations.splice(0, mocks.organizations.length);
    mocks.details.clear();
    vi.clearAllMocks();
  });

  it("renders the delegated organization workspace with navigation and selector", async () => {
    mocks.organizations.push(organizationSummary(1, "Research"), organizationSummary(2, "Engineering"));
    mocks.details.set(1, delegatedOrganization(1, "Research"));
    mocks.details.set(2, delegatedOrganization(2, "Engineering"));
    const user = userEvent.setup();
    const { container } = renderLayout("/organization/1/allocations");

    expect(await screen.findByText("Allocation page")).toBeVisible();
    const nav = screen.getByRole("navigation", { name: "Organization navigation" });
    expect(
      within(nav).getAllByRole("link").map((link) => link.getAttribute("href")),
    ).toEqual([
      "/organization/1",
      "/organization/1/allocations",
      "/organization/1/members",
      "/organization/1/groups",
      "/organization/1/accounts",
      "/organization/1/users",
      "/organization/1/activity",
    ]);
    const topbar = container.querySelector("[data-topbar]") as HTMLElement;
    expect(topbar).not.toBeNull();
    await waitFor(() => {
      expect(within(topbar).getByRole("button", { name: "Select organization" })).toHaveTextContent("Research");
    });
    await user.click(within(topbar).getByRole("button", { name: "Select organization" }));
    await user.click(await screen.findByRole("option", { name: "Engineering" }));
    await waitFor(() => {
      expect(mocks.getDelegatedOrganization).toHaveBeenCalledWith(2, expect.anything());
    });
    await waitFor(() => {
      expect(within(topbar).getByRole("button", { name: "Select organization" })).toHaveTextContent("Engineering");
    });
    expect(window.localStorage.getItem("selectedOrganizationId")).toBe("2");
  });

  it("refuses a deep link to an organization outside the effective delegations", async () => {
    mocks.organizations.push(organizationSummary(1, "Research"));
    mocks.details.set(1, delegatedOrganization(1, "Research"));
    renderLayout("/organization/999/allocations");

    expect(await screen.findByText("Organization not found")).toBeVisible();
    expect(mocks.getDelegatedOrganization).not.toHaveBeenCalled();
    expect(screen.queryByText("Allocation page")).not.toBeInTheDocument();
  });

  it("refuses a malformed organization identifier", async () => {
    mocks.organizations.push(organizationSummary(1, "Research"));
    renderLayout("/organization/not-a-number/members");

    expect(await screen.findByText("Organization not found")).toBeVisible();
    expect(mocks.getDelegatedOrganization).not.toHaveBeenCalled();
  });

  it("shows the empty state without any delegation", async () => {
    renderLayout("/organization/1");

    expect(await screen.findByText("No organization administration access")).toBeVisible();
    expect(mocks.getDelegatedOrganization).not.toHaveBeenCalled();
  });

  it("retries a failed delegation list load", async () => {
    mocks.listDelegatedOrganizations.mockRejectedValueOnce(new Error("offline"));
    renderLayout("/organization/1");

    expect(await screen.findByRole("button", { name: "Retry" })).toBeVisible();
    await userEvent.setup().click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => {
      expect(mocks.listDelegatedOrganizations).toHaveBeenCalledTimes(2);
    });
  });
});
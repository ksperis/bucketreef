import { describe, expect, it } from "vitest";

import {
  ADMIN_PAGE_CONTRACTS,
  CEPH_ADMIN_PAGE_CONTRACTS,
  ORGANIZATION_PAGE_CONTRACTS,
  buildWorkspaceBreadcrumbs,
  buildWorkspacePageBreadcrumbs,
  organizationPageContract,
  organizationPagePath,
  resolveWorkspaceProfilePath,
  resolveWorkspaceIdFromPath,
  workspaceProfilePath,
} from "./workspacePages";

describe("workspace breadcrumb contracts", () => {
  it("links the workspace root whenever the breadcrumb has descendants", () => {
    expect(buildWorkspaceBreadcrumbs("manager", { label: "Buckets" })).toEqual([
      { label: "Manager", to: "/manager" },
      { label: "Buckets" },
    ]);
    expect(buildWorkspaceBreadcrumbs("manager")).toEqual([{ label: "Manager" }]);
  });

  it("links a canonical list page only when a detail or workflow follows it", () => {
    expect(buildWorkspacePageBreadcrumbs("admin", ADMIN_PAGE_CONTRACTS.users)).toEqual([
      { label: "Admin", to: "/admin" },
      { label: "UI Users" },
    ]);
    expect(
      buildWorkspacePageBreadcrumbs("admin", ADMIN_PAGE_CONTRACTS.users, { label: "Edit" }),
    ).toEqual([
      { label: "Admin", to: "/admin" },
      { label: "UI Users", to: "/admin/users" },
      { label: "Edit" },
    ]);
  });

  it("keeps Ceph Admin labels aligned with the sidebar vocabulary", () => {
    expect(buildWorkspacePageBreadcrumbs("ceph-admin", CEPH_ADMIN_PAGE_CONTRACTS.accounts)).toEqual([
      { label: "Ceph Admin", to: "/ceph-admin" },
      { label: "RGW Accounts" },
    ]);
  });

  it("scopes organization page paths under the selected organization id", () => {
    expect(organizationPagePath(7, "dashboard")).toBe("/organization/7");
    expect(organizationPagePath(7, "allocations")).toBe("/organization/7/allocations");
    expect(organizationPagePath(7, "members")).toBe("/organization/7/members");
    expect(organizationPagePath(7, "groups")).toBe("/organization/7/groups");
    expect(organizationPagePath(7, "accounts")).toBe("/organization/7/accounts");
    expect(organizationPagePath(7, "users")).toBe("/organization/7/users");
    expect(organizationPagePath(7, "activity")).toBe("/organization/7/activity");
  });

  it("builds organization breadcrumbs under the workspace root", () => {
    expect(organizationPageContract(7, "members")).toEqual({
      label: ORGANIZATION_PAGE_CONTRACTS.members.label,
      path: "/organization/7/members",
    });
    expect(
      buildWorkspacePageBreadcrumbs("organization", organizationPageContract(7, "members")),
    ).toEqual([
      { label: "Organization", to: "/organization" },
      { label: "Members" },
    ]);
    expect(
      buildWorkspacePageBreadcrumbs(
        "organization",
        organizationPageContract(7, "members"),
        { label: "Member 42" },
      ),
    ).toEqual([
      { label: "Organization", to: "/organization" },
      { label: "Members", to: "/organization/7/members" },
      { label: "Member 42" },
    ]);
  });

  it("resolves every workspace root from nested routes", () => {
    expect(resolveWorkspaceIdFromPath("/browser/profile")).toBe("browser");
    expect(resolveWorkspaceIdFromPath("/storage-ops/buckets/example")).toBe("storage-ops");
    expect(resolveWorkspaceIdFromPath("/unknown/path")).toBe("admin");
  });

  it("builds profile links from canonical workspace paths", () => {
    expect(workspaceProfilePath("manager")).toBe("/manager/profile");
    expect(resolveWorkspaceProfilePath("/portal/storage-spaces")).toBe("/portal/profile");
    expect(resolveWorkspaceProfilePath("/unknown/path")).toBe("/");
  });
});

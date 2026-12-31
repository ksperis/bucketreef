/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import type { PageBreadcrumb } from "../components/PageHeader";
import type { WorkspaceId } from "../utils/workspaces";

type WorkspaceContract = {
  label: string;
  path: string;
};

export type WorkspacePageContract = {
  label: string;
  path: string;
};

export const WORKSPACE_CONTRACTS: Record<WorkspaceId, WorkspaceContract> = {
  admin: { label: "Admin", path: "/admin" },
  "ceph-admin": { label: "Ceph Admin", path: "/ceph-admin" },
  manager: { label: "Manager", path: "/manager" },
  portal: { label: "Portal", path: "/portal" },
  "storage-ops": { label: "Storage Ops", path: "/storage-ops" },
  browser: { label: "Browser", path: "/browser" },
  organization: { label: "Organization", path: "/organization" },
};

function isWorkspaceId(value: string | undefined): value is WorkspaceId {
  return Boolean(value && Object.prototype.hasOwnProperty.call(WORKSPACE_CONTRACTS, value));
}

export function resolveWorkspaceIdFromPath(
  pathname: string,
  fallback: WorkspaceId = "admin",
): WorkspaceId {
  const segment = pathname.split("/")[1] as WorkspaceId | undefined;
  return isWorkspaceId(segment) ? segment : fallback;
}

export function workspaceProfilePath(workspace: WorkspaceId): string {
  if (workspace === "organization") return "/profile";
  return `${WORKSPACE_CONTRACTS[workspace].path}/profile`;
}

export function resolveWorkspaceProfilePath(pathname: string): string {
  if (pathname === "/profile" || pathname === "/profile/") return "/profile";
  const segment = pathname.split("/")[1];
  return isWorkspaceId(segment) ? workspaceProfilePath(segment) : "/";
}

export const ADMIN_PAGE_CONTRACTS = {
  dashboard: { label: "Dashboard", path: "/admin" },
  onboarding: { label: "Getting started", path: "/admin/onboarding" },
  "production-readiness": { label: "Production readiness", path: "/admin/production-readiness" },
  metrics: { label: "Usage & Metrics", path: "/admin/metrics" },
  users: { label: "UI Users", path: "/admin/users" },
  groups: { label: "UI Groups", path: "/admin/groups" },
  organizations: { label: "Organizations", path: "/admin/organizations" },
  "identity-security": { label: "Identity Security", path: "/admin/identity-security" },
  accounts: { label: "RGW Accounts", path: "/admin/s3-accounts" },
  "rgw-users": { label: "RGW Users", path: "/admin/s3-users" },
  "shared-connections": { label: "S3 Connections", path: "/admin/s3-connections" },
  "storage-endpoints": { label: "S3 Endpoints", path: "/admin/storage-endpoints" },
  "endpoint-status": { label: "Endpoint Status", path: "/admin/endpoint-status" },
  "portal-requests": { label: "Portal Requests", path: "/admin/portal-requests" },
  cost: { label: "Cost", path: "/admin/cost" },
  "usage-history": { label: "Usage History", path: "/admin/usage-history" },
  "access-audit": { label: "Access audit", path: "/admin/access-audit" },
  audit: { label: "Audit trail", path: "/admin/audit" },
  "general-settings": { label: "General", path: "/admin/general-settings" },
  "cost-settings": { label: "Cost", path: "/admin/cost-settings" },
  openstack: { label: "OpenStack Clouds", path: "/admin/openstack" },
  "authentication-settings": { label: "Authentication", path: "/admin/authentication-settings" },
  "manager-settings": { label: "Manager", path: "/admin/manager-settings" },
  "browser-settings": { label: "Browser", path: "/admin/browser-settings" },
  "portal-settings": { label: "Portal", path: "/admin/portal-settings" },
  "webhook-settings": { label: "Webhooks", path: "/admin/webhook-settings" },
  "key-rotation": { label: "Key Rotation", path: "/admin/key-rotation" },
  profile: { label: "Profile", path: "/admin/profile" },
} as const satisfies Record<string, WorkspacePageContract>;

export const MANAGER_PAGE_CONTRACTS = {
  dashboard: { label: "Dashboard", path: "/manager" },
  activity: { label: "Activity", path: "/manager/activity" },
  metrics: { label: "Usage & Metrics", path: "/manager/metrics" },
  buckets: { label: "Buckets", path: "/manager/buckets" },
  browser: { label: "Browser", path: "/manager/browser" },
  topics: { label: "SNS Topics", path: "/manager/topics" },
  users: { label: "Users", path: "/manager/users" },
  groups: { label: "Groups", path: "/manager/groups" },
  roles: { label: "Roles", path: "/manager/roles" },
  policies: { label: "Policies", path: "/manager/iam/policies" },
  "ceph-keys": { label: "Access keys", path: "/manager/ceph/keys" },
  "feature-rules": { label: "Feature rules", path: "/manager/feature-rules" },
  compare: { label: "Compare", path: "/manager/bucket-compare" },
  integrity: { label: "Integrity", path: "/manager/bucket-integrity" },
  purge: { label: "Purge", path: "/manager/bucket-purge" },
  migration: { label: "Migration", path: "/manager/migrations" },
  profile: { label: "Profile", path: "/manager/profile" },
} as const satisfies Record<string, WorkspacePageContract>;

export const CEPH_ADMIN_PAGE_CONTRACTS = {
  dashboard: { label: "Dashboard", path: "/ceph-admin" },
  metrics: { label: "Usage & Metrics", path: "/ceph-admin/metrics" },
  multisite: { label: "Multisite", path: "/ceph-admin/multisite" },
  accounts: { label: "RGW Accounts", path: "/ceph-admin/accounts" },
  users: { label: "RGW Users", path: "/ceph-admin/users" },
  buckets: { label: "Buckets", path: "/ceph-admin/buckets" },
  browser: { label: "Browser", path: "/ceph-admin/browser" },
  profile: { label: "Profile", path: "/ceph-admin/profile" },
} as const satisfies Record<string, WorkspacePageContract>;

export const STORAGE_OPS_PAGE_CONTRACTS = {
  dashboard: { label: "Dashboard", path: "/storage-ops" },
  buckets: { label: "Buckets", path: "/storage-ops/buckets" },
  profile: { label: "Profile", path: "/storage-ops/profile" },
} as const satisfies Record<string, WorkspacePageContract>;

/**
 * Delegated organization workspace pages. Paths are scoped under the
 * organization selected in the URL path (`/organization/:organizationId/...`),
 * mirroring the delegated `/api/organizations` scope contract.
 */
export const ORGANIZATION_PAGE_CONTRACTS = {
  dashboard: { label: "Dashboard", path: "" },
  allocations: { label: "Allocation", path: "allocations" },
  members: { label: "Members", path: "members" },
  groups: { label: "Groups", path: "groups" },
  accounts: { label: "RGW Accounts", path: "accounts" },
  users: { label: "RGW Users", path: "users" },
  activity: { label: "Activity", path: "activity" },
} as const satisfies Record<string, WorkspacePageContract>;

export type OrganizationPageId = keyof typeof ORGANIZATION_PAGE_CONTRACTS;

export function organizationPagePath(organizationId: number, page: OrganizationPageId): string {
  const segment = ORGANIZATION_PAGE_CONTRACTS[page].path;
  return segment ? `/organization/${organizationId}/${segment}` : `/organization/${organizationId}`;
}

export function organizationGroupEditorPath(organizationId: number, groupId: number, access = false): string {
  const query = new URLSearchParams({ group: String(groupId) });
  if (access) query.set("tab", "access");
  return `${organizationPagePath(organizationId, "groups")}?${query}`;
}

export function organizationPageContract(
  organizationId: number,
  page: OrganizationPageId,
): WorkspacePageContract {
  return {
    label: ORGANIZATION_PAGE_CONTRACTS[page].label,
    path: organizationPagePath(organizationId, page),
  };
}

export function buildWorkspaceBreadcrumbs(
  workspace: WorkspaceId,
  ...breadcrumbs: PageBreadcrumb[]
): PageBreadcrumb[] {
  const root = WORKSPACE_CONTRACTS[workspace];
  return [
    breadcrumbs.length > 0 ? { label: root.label, to: root.path } : { label: root.label },
    ...breadcrumbs,
  ];
}

export function buildWorkspacePageBreadcrumbs(
  workspace: WorkspaceId,
  page: WorkspacePageContract,
  ...trailingBreadcrumbs: PageBreadcrumb[]
): PageBreadcrumb[] {
  const pageBreadcrumb =
    trailingBreadcrumbs.length > 0 ? { label: page.label, to: page.path } : { label: page.label };
  return buildWorkspaceBreadcrumbs(workspace, pageBreadcrumb, ...trailingBreadcrumbs);
}

export function workspacePageLink(page: WorkspacePageContract): { to: string; label: string } {
  return { to: page.path, label: page.label };
}

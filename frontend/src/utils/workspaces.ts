/*
 * Copyright (c) 2025 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import {
  DEFAULT_RUNTIME_SURFACES,
  type GeneralSettings,
  type RuntimeSurfaces,
} from "../api/appSettings";
import type { WorkspaceAccess } from "../api/executionContexts";
import type {
  EffectiveUserAccess,
  ManagerToolAccess,
  UiPreferencesUpdate,
  UiRole,
  UserAvatarDescriptor,
} from "../api/users";
import { CLIENT_STORAGE_KEYS, readClientStorage } from "./clientStorage";

export const WORKSPACE_STORAGE_KEY = CLIENT_STORAGE_KEYS.selectedWorkspace;
export const SESSION_USER_UPDATED_EVENT = "bucketreef:session-user-updated";
let sessionUserCache: SessionUser | null = null;

const SUPERADMIN_ROLE = "ui_superadmin";
const ADMIN_ROLE = "ui_admin";
const USER_ROLE = "ui_user";

export type WorkspaceId = "admin" | "ceph-admin" | "storage-ops" | "manager" | "portal" | "browser" | "organization";

type WorkspaceOption = {
  id: WorkspaceId;
  label: string;
  path: string;
};

export type WorkspaceContextAvailability = {
  manager: boolean;
  browser: boolean;
  portal?: boolean;
  organization?: boolean;
};

export type SessionUser = {
  id?: number | null;
  email?: string | null;
  full_name?: string | null;
  avatar?: UserAvatarDescriptor | null;
  has_local_password?: boolean | null;
  role?: UiRole | null;
  ui_language?: "en" | "fr" | "de" | "zh" | null;
  ui_preferences?: UiPreferencesUpdate | null;
  effective_access?: EffectiveUserAccess | null;
  authType?: "password" | "s3_session" | "oidc" | "ldap" | null;
  actorType?: string | null;
  accountId?: string | null;
  accountName?: string | null;
  capabilities?: {
    can_manage_buckets?: boolean;
    can_manage_iam?: boolean;
    access_browser?: boolean;
  };
};

type PrivateConnectionAccessUser = {
  effective_access?: Pick<
    EffectiveUserAccess,
    | "can_create_manual_private_connections"
    | "has_owned_private_connections"
  > | null;
};

const ALL_WORKSPACES: WorkspaceOption[] = [
  { id: "admin", label: "Admin (platform)", path: "/admin" },
  { id: "ceph-admin", label: "Ceph Admin (RGW)", path: "/ceph-admin" },
  { id: "storage-ops", label: "Storage Ops", path: "/storage-ops" },
  { id: "manager", label: "Manager (admin tenant)", path: "/manager" },
  { id: "portal", label: "Portal (self-service)", path: "/portal" },
  { id: "browser", label: "Browser (objects)", path: "/browser" },
  { id: "organization", label: "Organization", path: "/organization" },
];

export function isSuperAdminRole(role?: UiRole | null): boolean {
  return role === SUPERADMIN_ROLE;
}

export function isAdminLikeRole(role?: UiRole | null): boolean {
  return role === ADMIN_ROLE || isSuperAdminRole(role);
}

export function getManagerToolAccess(user: SessionUser | null): ManagerToolAccess | null {
  return user?.effective_access?.manager_tool_access ?? null;
}

export function canCreateManualPrivateConnections(user: PrivateConnectionAccessUser | null): boolean {
  return Boolean(user?.effective_access?.can_create_manual_private_connections);
}

function hasOwnedPrivateConnections(user: PrivateConnectionAccessUser | null): boolean {
  return Boolean(user?.effective_access?.has_owned_private_connections);
}

export function canAccessPrivateConnectionsSection(user: PrivateConnectionAccessUser | null): boolean {
  return canCreateManualPrivateConnections(user) || hasOwnedPrivateConnections(user);
}

export function canAccessOpenStackProfileSection(
  user: Pick<SessionUser, "role" | "authType"> | null,
  runtimeSurfaces: Pick<RuntimeSurfaces, "browser" | "manager"> = DEFAULT_RUNTIME_SURFACES,
  openStackEnabled = false,
): boolean {
  return openStackEnabled
    && user?.authType !== "s3_session"
    && (user?.role === "ui_user" || user?.role === "ui_admin" || user?.role === "ui_superadmin")
    && (runtimeSurfaces.browser || runtimeSurfaces.manager);
}

export function readStoredUser(): SessionUser | null {
  return sessionUserCache;
}

export function subscribeSessionUser(listener: () => void): () => void {
  if (typeof window === "undefined") return () => {};
  window.addEventListener(SESSION_USER_UPDATED_EVENT, listener);
  return () => window.removeEventListener(SESSION_USER_UPDATED_EVENT, listener);
}

export function setSessionUserCache(user: SessionUser | null): void {
  sessionUserCache = user;
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(SESSION_USER_UPDATED_EVENT));
  }
}

export function readStoredWorkspaceId(): WorkspaceId | null {
  const stored = readClientStorage(WORKSPACE_STORAGE_KEY);
  if (
    stored === "admin" ||
    stored === "ceph-admin" ||
    stored === "storage-ops" ||
    stored === "manager" ||
    stored === "portal" ||
    stored === "browser" ||
    stored === "organization"
  ) {
    return stored;
  }
  return null;
}

export function hasPortalWorkspaceAccess(user: SessionUser | null): boolean {
  const links = getAccountLinks(user);
  return Boolean(
    links.some((link) => link.portal_role === "portal_user" || link.portal_role === "portal_manager")
  );
}

function getEffectiveAccess(user: SessionUser | null): EffectiveUserAccess | null {
  return user?.effective_access ?? null;
}

function getAccountLinks(user: SessionUser | null): EffectiveUserAccess["account_links"] {
  return getEffectiveAccess(user)?.account_links ?? [];
}

function getS3UserDetails(user: SessionUser | null): EffectiveUserAccess["s3_user_details"] {
  return getEffectiveAccess(user)?.s3_user_details ?? [];
}

function getConnectionDetails(user: SessionUser | null): EffectiveUserAccess["s3_connection_details"] {
  return getEffectiveAccess(user)?.s3_connection_details ?? [];
}

function canAccessCephAdmin(user: SessionUser | null): boolean {
  return Boolean(getEffectiveAccess(user)?.can_access_ceph_admin);
}

function canAccessStorageOps(user: SessionUser | null): boolean {
  return Boolean(getEffectiveAccess(user)?.can_access_storage_ops);
}

function resolveAvailableWorkspaces(
  user: SessionUser | null,
  contextAvailability?: WorkspaceContextAvailability
): WorkspaceOption[] {
  if (!user || !user.role) return [];
  const links = getAccountLinks(user);
  const hasPortalAccess = hasPortalWorkspaceAccess(user);
  if (user.authType === "s3_session") {
    if (user.role !== USER_ROLE) return [];
    const canManager = user.capabilities?.can_manage_iam !== false;
    const canBrowser = user.capabilities?.access_browser !== false;
    return ALL_WORKSPACES.filter((workspace) => {
      if (workspace.id === "manager") return canManager;
      if (workspace.id === "browser") return canBrowser;
      return false;
    });
  }
  const s3UserDetails = getS3UserDetails(user);
  const connectionDetails = getConnectionDetails(user);
  const hasAccountAdmin = links.some(
    (link) => link.manager_role === "account_administrator",
  );
  const hasS3UserAccess = s3UserDetails.length > 0;
  const hasManagerConnectionAccess = connectionDetails.length > 0;
  const hasManagerAccess =
    contextAvailability?.manager ??
    (hasAccountAdmin || hasManagerConnectionAccess || hasS3UserAccess);
  const hasBrowserAccess =
    contextAvailability?.browser ??
    false;
  const resolvedPortalAccess = contextAvailability?.portal ?? hasPortalAccess;

  if (isAdminLikeRole(user.role)) {
    return ALL_WORKSPACES.filter((workspace) => {
      if (workspace.id === "ceph-admin") return canAccessCephAdmin(user);
      if (workspace.id === "storage-ops") return canAccessStorageOps(user) && hasManagerAccess;
      if (workspace.id === "manager") return hasManagerAccess;
      if (workspace.id === "portal") return resolvedPortalAccess;
      if (workspace.id === "browser") return hasBrowserAccess;
      if (workspace.id === "organization") return Boolean(contextAvailability?.organization);
      return workspace.id === "admin";
    });
  }
  if (user.role !== USER_ROLE) return [];

  return ALL_WORKSPACES.filter((workspace) => {
    if (workspace.id === "storage-ops") return canAccessStorageOps(user) && hasManagerAccess;
    if (workspace.id === "manager") return hasManagerAccess;
    if (workspace.id === "portal") return resolvedPortalAccess;
    if (workspace.id === "browser") return hasBrowserAccess;
    if (workspace.id === "organization") return Boolean(contextAvailability?.organization);
    return false;
  });
}

export function resolveAvailableWorkspacesWithFlags(
  user: SessionUser | null,
  generalSettings: GeneralSettings,
  contextAvailability?: WorkspaceContextAvailability,
  runtimeSurfaces: RuntimeSurfaces = DEFAULT_RUNTIME_SURFACES,
): WorkspaceOption[] {
  const filtered = resolveAvailableWorkspaces(user, contextAvailability).filter((workspace) => {
    if (workspace.id === "admin") return runtimeSurfaces.admin;
    if (workspace.id === "ceph-admin") {
      return runtimeSurfaces.ceph_admin && generalSettings.ceph_admin_enabled;
    }
    if (workspace.id === "storage-ops") {
      return runtimeSurfaces.storage_ops && generalSettings.storage_ops_enabled;
    }
    if (workspace.id === "portal") return runtimeSurfaces.portal && generalSettings.portal_enabled;
    if (workspace.id === "organization") return runtimeSurfaces.organization && generalSettings.organizations_enabled;
    if (workspace.id === "manager") return runtimeSurfaces.manager && generalSettings.manager_enabled;
    if (workspace.id === "browser") {
      return runtimeSurfaces.browser && generalSettings.browser_enabled && generalSettings.browser_root_enabled;
    }
    return false;
  });
  return filtered;
}

export function resolveWorkspaceFromPath(pathname: string, options: WorkspaceOption[]): WorkspaceOption | null {
  const segment = pathname.split("/")[1] || "";
  const active = options.find((option) => option.id === segment);
  return active ?? null;
}

function resolveRoleHomePath(
  user: SessionUser | null,
  generalSettings: GeneralSettings,
  runtimeSurfaces: RuntimeSurfaces,
): string {
  if (!user || !user.role) return "/login";
  const adminLike = isAdminLikeRole(user.role);
  if (adminLike && runtimeSurfaces.admin) return "/admin";
  if (!adminLike && user.role !== USER_ROLE) return "/no-access";
  if (user.authType === "s3_session") {
    const canManager = user.capabilities?.can_manage_iam !== false;
    const canBrowser = user.capabilities?.access_browser !== false;
    if (runtimeSurfaces.manager && generalSettings.manager_enabled && canManager) return "/manager";
    if (
      runtimeSurfaces.browser &&
      generalSettings.browser_enabled &&
      generalSettings.browser_root_enabled &&
      canBrowser
    ) {
      return "/browser";
    }
    return "/no-access";
  }
  const links = getAccountLinks(user);
  const hasPortalAccess = hasPortalWorkspaceAccess(user);
  const s3UserDetails = getS3UserDetails(user);
  const connectionDetails = getConnectionDetails(user);
  const hasAccountAdmin = links.some(
    (link) => link.manager_role === "account_administrator",
  );
  const hasS3UserAccess = s3UserDetails.length > 0;
  const hasBrowserAccess = false;
  const hasManagerConnectionAccess = connectionDetails.length > 0;
  const hasManagerAccess =
    hasAccountAdmin ||
    hasManagerConnectionAccess ||
    hasS3UserAccess;

  if (
    adminLike &&
    runtimeSurfaces.ceph_admin &&
    generalSettings.ceph_admin_enabled &&
    canAccessCephAdmin(user)
  ) {
    return "/ceph-admin";
  }
  if (runtimeSurfaces.manager && generalSettings.manager_enabled && hasManagerAccess) return "/manager";
  if (
    runtimeSurfaces.storage_ops &&
    generalSettings.storage_ops_enabled &&
    canAccessStorageOps(user)
  ) {
    return "/storage-ops";
  }
  if (runtimeSurfaces.portal && generalSettings.portal_enabled && hasPortalAccess) return "/portal";
  if (
    runtimeSurfaces.browser &&
    generalSettings.browser_enabled &&
    (
      generalSettings.browser_root_enabled && hasBrowserAccess
    )
  ) {
    return "/browser";
  }
  return "/no-access";
}

export function resolvePostLoginPath(
  user: SessionUser | null,
  generalSettings: GeneralSettings,
  runtimeSurfaces: RuntimeSurfaces = DEFAULT_RUNTIME_SURFACES,
): string {
  const fallbackPath = resolveRoleHomePath(user, generalSettings, runtimeSurfaces);
  if (fallbackPath === "/login" || fallbackPath === "/no-access") {
    return fallbackPath;
  }
  const availableWorkspaces = resolveAvailableWorkspacesWithFlags(
    user,
    generalSettings,
    undefined,
    runtimeSurfaces,
  );
  const preferredWorkspaceId = readStoredWorkspaceId();
  if (preferredWorkspaceId) {
    const preferred = availableWorkspaces.find((workspace) => workspace.id === preferredWorkspaceId);
    if (preferred) {
      return preferred.path;
    }
  }
  return fallbackPath;
}

export function resolvePostLoginPathWithWorkspaceAccess(
  user: SessionUser | null,
  generalSettings: GeneralSettings,
  access: WorkspaceAccess,
  runtimeSurfaces: RuntimeSurfaces = DEFAULT_RUNTIME_SURFACES,
): string {
  if (user?.authType === "s3_session") {
    return resolvePostLoginPath(user, generalSettings, runtimeSurfaces);
  }
  const available = resolveAvailableWorkspacesWithFlags(user, generalSettings, {
    manager: access.manager.available,
    browser: access.browser.available,
    portal: access.portal.available,
    organization: access.organization.available,
  }, runtimeSurfaces).filter((workspace) => {
    if (workspace.id === "admin") return access.admin.available;
    if (workspace.id === "ceph-admin") return access.ceph_admin.available;
    if (workspace.id === "storage-ops") return access.storage_ops.available;
    return true;
  });
  const preferredWorkspaceId = readStoredWorkspaceId();
  const preferred = preferredWorkspaceId
    ? available.find((workspace) => workspace.id === preferredWorkspaceId)
    : null;
  if (preferred) return preferred.path;
  const backendDefault = access.default_workspace
    ? available.find((workspace) => workspace.id === access.default_workspace)
    : null;
  return backendDefault?.path ?? (access.openstack_connect_available ? "/profile?tab=openstack" : "/no-access");
}

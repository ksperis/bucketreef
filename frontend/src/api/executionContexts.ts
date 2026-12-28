/*
 * Copyright (c) 2025 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import client, { timeoutForRequestProfile } from "./client";
import type { BrowserAccessMode, ManagerAccountRole, PortalAccountRole } from "./accountAccess";
import type { TagDefinitionSummary } from "./tags";
import type { PaginatedResponse } from "./types";

export type ExecutionContextKind = "account" | "connection" | "s3_user" | "portal_account" | "openstack_project";

export type ExecutionContextCapabilities = {
  can_manage_iam: boolean;
  sts_capable: boolean;
  admin_api_capable: boolean;
};

export type ExecutionDestination = {
  endpoint_id: number;
  name: string;
  endpoint_url: string;
  provider: "ceph" | "aws" | "other";
  region: string | null;
  realm_id: string | null;
  zonegroup_id: string | null;
  zone_id: string | null;
  is_default: boolean;
  storage_endpoint_capabilities: Record<string, boolean>;
};

export type ExecutionContext = {
  browser_mode?: BrowserAccessMode | null;
  kind: ExecutionContextKind;
  id: string;
  display_name: string;
  connection_scope: "shared" | "private" | null;
  tags: TagDefinitionSummary[];
  endpoint_tags: TagDefinitionSummary[];
  manager_role: ManagerAccountRole | null;
  portal_role: PortalAccountRole | null;
  rgw_account_id: string | null;
  endpoint_id: number | null;
  endpoint_name: string;
  endpoint_is_default: boolean;
  endpoint_provider: "ceph" | "aws" | "other" | null;
  endpoint_url: string;
  storage_endpoint_capabilities: Record<string, boolean>;
  destination_switching_allowed: boolean;
  execution_destinations: ExecutionDestination[];
  capabilities: ExecutionContextCapabilities;
  openstack?: {
    connection_id: string;
    cloud_name: string;
    identity_name: string;
    project_id: string;
    project_name: string;
    region_id: string;
  } | null;
};

type ExecutionContextOption = Pick<
  ExecutionContext,
  "kind" | "id" | "display_name" | "manager_role" | "endpoint_id" | "endpoint_url"
>;

type ExecutionWorkspace = "manager" | "browser";

export async function listExecutionContexts(
  workspace?: ExecutionWorkspace,
  options?: { signal?: AbortSignal }
): Promise<ExecutionContext[]> {
  const { data } = await client.get<ExecutionContext[]>("/me/execution-contexts", {
      params: workspace ? { workspace } : undefined,
      signal: options?.signal,
      timeout: timeoutForRequestProfile("interactive"),
  });
  return data;
}

export async function listExecutionContextOptions(
  workspace: ExecutionWorkspace,
  query: {
    page?: number;
    page_size?: number;
    search?: string;
    exclude_id?: string;
    manager_account_admin_only?: boolean;
  },
  options?: { signal?: AbortSignal },
): Promise<PaginatedResponse<ExecutionContextOption>> {
  const { data } = await client.get<PaginatedResponse<ExecutionContextOption>>("/me/execution-contexts/options", {
    params: { workspace, ...query },
    signal: options?.signal,
    timeout: timeoutForRequestProfile("interactive"),
  });
  return data;
}

export type WorkspaceAccess = {
  openstack_connect_available?: boolean;
  admin: { available: boolean; context_count: number };
  ceph_admin: { available: boolean; context_count: number };
  storage_ops: { available: boolean; context_count: number };
  manager: { available: boolean; context_count: number };
  browser: { available: boolean; context_count: number };
  portal: { available: boolean; context_count: number };
  organization: { available: boolean; context_count: number };
  default_workspace: "admin" | "ceph-admin" | "storage-ops" | "manager" | "portal" | "browser" | "organization" | null;
};

export async function getWorkspaceAccess(): Promise<WorkspaceAccess> {
  const { data } = await client.get<WorkspaceAccess>("/me/workspace-access", {
    timeout: timeoutForRequestProfile("interactive"),
  });
  return data;
}

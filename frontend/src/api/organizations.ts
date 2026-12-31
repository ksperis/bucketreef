/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import client from "./client";
import type { UiGroupAvatarDescriptor } from "./groups";
import type { PaginatedResponse } from "./types";
import type { UserAvatarDescriptor } from "./users";
import type { InviteUserIdentity, UserInvitation } from "./userInvitations";
import type { PasswordResetDetails } from "./userPasswordResets";

export type OrganizationForm = { name: string; description: string | null; is_active: boolean };
export type OrganizationSummary = OrganizationForm & { id: number };
export type AdminOrganizationSummary = OrganizationSummary & { allocation_count: number };
export type OrganizationSortField = "name" | "is_active";
export type OrganizationOption = { id: number; name: string };
export type OrganizationPrincipal = { id: number; name: string };
export type OrganizationUserPrincipal = OrganizationPrincipal & {
  full_name: string | null;
  email: string | null;
  avatar: UserAvatarDescriptor | null;
};
export type OrganizationGroupPrincipal = OrganizationPrincipal & {
  description: string | null;
  avatar: UiGroupAvatarDescriptor | null;
};
export type PrincipalKind = "user" | "group";
export type NativeResourceKind = "account" | "s3_user";

export type OrganizationResource = {
  kind: NativeResourceKind;
  id: number;
  name: string;
  description: string | null;
  rgw_identifier: string;
  rgw_tenant: string;
  email: string | null;
  /** Exact decimal byte string; converts to an approximate number for display only. */
  quota_bytes: string;
};

export type StorageAllocation = {
  id: number;
  storage_endpoint_id: number;
  storage_endpoint_name: string;
  capacity_bytes: string;
  scope_kind: "zone" | "realm";
  scope_key: string;
  assigned_bytes: string;
  reserved_bytes: string;
  available_bytes: string;
  reconciliation_required: boolean;
  resources: OrganizationResource[];
};

export type OrganizationDetail = OrganizationSummary & {
  allocations: StorageAllocation[];
  users: OrganizationUserPrincipal[];
  groups: OrganizationGroupPrincipal[];
  user_admins: OrganizationUserPrincipal[];
  group_admins: OrganizationGroupPrincipal[];
};

export type OrganizationMember = OrganizationPrincipal & {
  email: string;
  full_name: string | null;
  avatar: UserAvatarDescriptor | null;
  is_active: boolean;
  has_local_password: boolean;
  can_disable: boolean;
  can_update: boolean;
  can_enable: boolean;
  can_receive_grants: boolean;
  invitation?: UserInvitation | null;
  password_reset?: PasswordResetDetails | null;
};
export type OrganizationGroup = OrganizationPrincipal & {
  description: string | null;
  members: OrganizationPrincipal[];
  membership_editable: boolean;
};
export type OrganizationMemberGroup = OrganizationPrincipal & { membership_editable: boolean };
export type DelegatedOrganization = OrganizationSummary & {
  allocations: StorageAllocation[];
  user_count: number;
  active_user_count: number;
  group_count: number;
  membership_count: number;
  can_provision_accounts: boolean;
  can_provision_s3_users: boolean;
};
export type OrganizationGrantAccess = {
  manager_role: "account_administrator" | null;
  manager_access: boolean;
  portal_role: "portal_user" | "portal_manager" | null;
  browser_mode: "portal" | "personal_iam" | "personal_key" | "account_root" | "shared_key" | null;
  provider_managed: boolean;
};

export type DelegatedWorkspaceGrant = OrganizationGrantAccess & {
  principal_kind: PrincipalKind;
  principal_id: number;
  principal_name: string;
  can_receive_grants: boolean;
};

export type OrganizationResourceGrant = OrganizationGrantAccess & {
  resource_kind: NativeResourceKind;
  resource_id: number;
  resource_name: string;
};

export type OrganizationMemberGrant = OrganizationResourceGrant & {
  granted_via: "direct" | "group";
  group_id: number | null;
  group_name: string | null;
};

export type DelegatedGrantWrite = {
  manager_role: OrganizationGrantAccess["manager_role"];
  portal_role: OrganizationGrantAccess["portal_role"];
  browser_mode: "portal" | "personal_iam" | null;
} | {
  manager_access: boolean;
  browser_mode: "personal_key" | null;
};

export type DelegatedMemberUpdate = { full_name?: string | null; email?: string };

export type AttachmentPreview = {
  blockers: string[];
  quota_bytes: string | null;
  available_bytes: string | null;
};

export type AllocationOperation = {
  id: string;
  resource_id: number | null;
  resource_kind: NativeResourceKind;
  rgw_identifier: string;
  rgw_tenant: string;
  action: "attach" | "provision" | "quota" | "delete";
  state: "reserved" | "applying" | "uncertain" | "confirmed" | "failed";
  target_bytes: string | null;
  reserved_bytes: string;
};

export type OrganizationUsage = {
  used_bytes: string | null;
  observed_resources: number;
  fresh_resources: number;
  total_resources: number;
  oldest_sample_at: string | null;
  latest_sample_at: string | null;
  state: "empty" | "missing" | "partial" | "stale" | "fresh";
};

export type OrganizationReport = {
  organization_id: number;
  generated_at: string;
  month: string;
  usage: OrganizationUsage;
  cost_enabled: boolean;
  estimated_cost: number | null;
  currency: string | null;
  allocations: {
    allocation_id: number;
    endpoint_name: string;
    usage: OrganizationUsage;
    cost: { total_cost: number | null; currency: string } | null;
    cost_storage_resource_days: number;
    cost_traffic_resource_days: number;
    cost_expected_resource_days: number;
  }[];
};

export type OrganizationAuditEvent = {
  id: number;
  created_at: string;
  action: string;
  actor_id: number | null;
  actor_kind: "delegate" | "provider" | "scheduler" | "recipient";
  status: "success" | "failure" | "partial";
  allocation_id: number | null;
  principal_id: number | null;
  principal_kind: PrincipalKind | null;
  resource_id: number | null;
  resource_kind: NativeResourceKind | null;
  operation_id: string | null;
  previous_bytes: string | null;
  target_bytes: string | null;
  previous_state: string | null;
  outcome: string | null;
};

const providerPath = "/admin/organizations";
const delegatedPath = "/organizations";

export async function listDelegatedOrganizations(signal?: AbortSignal): Promise<OrganizationSummary[]> {
  return (await client.get<OrganizationSummary[]>(delegatedPath, { signal })).data;
}

export async function getDelegatedOrganization(id: number, signal?: AbortSignal): Promise<DelegatedOrganization> {
  return (await client.get<DelegatedOrganization>(organizationPath(id), { signal })).data;
}

export const organizationPath = (orgId: number) => `${delegatedPath}/${orgId}`;

type DelegatedMemberQuery = {
  page?: number;
  page_size?: number;
  search?: string;
  sort_by?: "email" | "name";
  sort_dir?: "asc" | "desc";
};

export async function listDelegatedOrganizationMembers(
  id: number,
  params?: DelegatedMemberQuery,
  signal?: AbortSignal,
): Promise<PaginatedResponse<OrganizationMember>> {
  return (await client.get<PaginatedResponse<OrganizationMember>>(`${organizationPath(id)}/users`, { params, signal })).data;
}

export async function getDelegatedOrganizationMember(
  id: number, userId: number, signal?: AbortSignal,
): Promise<OrganizationMember> {
  return (await client.get<OrganizationMember>(`${organizationPath(id)}/users/${userId}`, { signal })).data;
}

export async function listOrganizationMemberGroups(
  id: number, userId: number, signal: AbortSignal,
): Promise<OrganizationMemberGroup[]> {
  return (await client.get<OrganizationMemberGroup[]>(`${organizationPath(id)}/users/${userId}/groups`, { signal })).data;
}

export async function updateOrganizationMemberGroups(
  id: number, userId: number, changes: { add_group_ids: number[]; remove_group_ids: number[] },
): Promise<OrganizationMemberGroup[]> {
  const { data } = await client.patch<OrganizationMemberGroup[]>(`${organizationPath(id)}/users/${userId}/groups`, changes);
  return data;
}

export async function getDelegatedOrganizationGroup(
  id: number, groupId: number, signal: AbortSignal,
): Promise<OrganizationGroup> {
  return (await client.get<OrganizationGroup>(`${organizationPath(id)}/groups/${groupId}`, { signal })).data;
}

export async function listDelegatedOrganizationGroups(
  id: number,
  params?: { page?: number; page_size?: number; search?: string; available_for_member_id?: number },
  signal?: AbortSignal,
): Promise<PaginatedResponse<OrganizationGroup>> {
  return (await client.get<PaginatedResponse<OrganizationGroup>>(`${organizationPath(id)}/groups`, { params, signal })).data;
}

export async function getOrganizationReport(id: number, month: string, signal: AbortSignal): Promise<OrganizationReport> {
  const { data } = await client.get<OrganizationReport>(`${organizationPath(id)}/report`, {
    signal, params: { month: month || undefined },
  });
  return data;
}

export async function downloadOrganizationReport(id: number, month: string): Promise<Blob> {
  const { data } = await client.get<Blob>(`${organizationPath(id)}/report.csv`, {
    responseType: "blob", params: { month: month || undefined },
  });
  return data;
}

export async function listOrganizationAudit(
  id: number,
  params: { allocation_id?: number; outcome?: string; cursor?: number; limit?: number },
  signal: AbortSignal,
): Promise<OrganizationAuditEvent[]> {
  return (await client.get<OrganizationAuditEvent[]>(`${organizationPath(id)}/audit`, { params, signal })).data;
}

export async function inviteOrganizationMember(id: number, payload: InviteUserIdentity): Promise<OrganizationMember> {
  return (await client.post<OrganizationMember>(`${organizationPath(id)}/users/invitations`, payload)).data;
}

export async function requestOrganizationMemberPasswordReset(id: number, userId: number): Promise<OrganizationMember> {
  return (await client.post<OrganizationMember>(`${organizationPath(id)}/users/${userId}/password-reset`)).data;
}

export async function revokeOrganizationMemberPasswordReset(id: number, userId: number): Promise<OrganizationMember> {
  return (
    await client.post<OrganizationMember>(`${organizationPath(id)}/users/${userId}/password-reset/revoke`, { confirmed: true })
  ).data;
}

export async function updateOrganizationMember(
  id: number, userId: number, payload: DelegatedMemberUpdate,
): Promise<OrganizationMember> {
  return (await client.put<OrganizationMember>(`${organizationPath(id)}/users/${userId}`, payload)).data;
}

export async function setOrganizationMemberActive(
  id: number, userId: number, active: boolean,
): Promise<OrganizationMember> {
  const action = active ? "enable" : "disable";
  return (await client.post<OrganizationMember>(
    `${organizationPath(id)}/users/${userId}/${action}`, { confirmed: true },
  )).data;
}

export async function listOrganizationMemberGrants(
  id: number, userId: number, signal: AbortSignal,
): Promise<OrganizationMemberGrant[]> {
  return (await client.get<OrganizationMemberGrant[]>(`${organizationPath(id)}/users/${userId}/grants`, { signal })).data;
}

export async function listOrganizationGroupGrants(
  id: number, groupId: number, signal: AbortSignal,
): Promise<OrganizationResourceGrant[]> {
  return (await client.get<OrganizationResourceGrant[]>(`${organizationPath(id)}/groups/${groupId}/grants`, { signal })).data;
}

export async function listOrganizationResourceGrants(
  resourcePath: string, signal: AbortSignal,
): Promise<DelegatedWorkspaceGrant[]> {
  return (await client.get<DelegatedWorkspaceGrant[]>(`${resourcePath}/grants`, { signal })).data;
}

export async function setOrganizationResourceGrant(
  resourcePath: string, principalKind: PrincipalKind, principalId: number, payload: DelegatedGrantWrite,
): Promise<void> {
  await client.put(`${resourcePath}/grants/${principalKind}/${principalId}`, payload);
}
export async function listOrganizations(
  params?: {
    page?: number;
    page_size?: number;
    search?: string;
    sort_by?: OrganizationSortField;
    sort_dir?: "asc" | "desc";
  },
  signal?: AbortSignal,
): Promise<PaginatedResponse<AdminOrganizationSummary>> {
  return (await client.get<PaginatedResponse<AdminOrganizationSummary>>(providerPath, { params, signal })).data;
}

export async function listOrganizationOptions(
  params?: { search?: string; page_size?: number },
  signal?: AbortSignal,
): Promise<PaginatedResponse<OrganizationOption>> {
  return (await client.get<PaginatedResponse<OrganizationOption>>(`${providerPath}/options`, { params, signal })).data;
}

export async function getOrganization(id: number, signal?: AbortSignal): Promise<OrganizationDetail> {
  return (await client.get<OrganizationDetail>(`${providerPath}/${id}`, { signal })).data;
}

export async function saveOrganization(form: OrganizationForm, id?: number): Promise<OrganizationSummary> {
  const response = id === undefined
    ? await client.post<OrganizationSummary>(providerPath, form)
    : await client.put<OrganizationSummary>(`${providerPath}/${id}`, form);
  return response.data;
}

export const organizationPrincipalPath = (orgId: number, kind: PrincipalKind, id: number) =>
  `${providerPath}/${orgId}/principals/${kind}/${id}`;

export const organizationAdminPath = (orgId: number, kind: PrincipalKind, id: number) =>
  `${providerPath}/${orgId}/administrators/${kind}/${id}`;

export const organizationAllocationsPath = (orgId: number) => `${providerPath}/${orgId}/allocations`;

export const allocationResourcePath = (allocationPath: string, kind: NativeResourceKind, resourceId: number) =>
  `${allocationPath}/resources/${kind}/${resourceId}`;

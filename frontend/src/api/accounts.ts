/*
 * Copyright (c) 2025 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import client, { timeoutForRequestProfile } from "./client";
import type { PortalSettingsAdminUpdate } from "./appSettings";
import type { PortalAccountSettings } from "./portalAccounts";
import { PaginatedResponse } from "./types";
import type { TagDefinitionInput, TagDefinitionSummary } from "./tags";
import type { UiGroupAvatarDescriptor } from "./groups";
import type { UserAvatarDescriptor } from "./users";
import type { AccountAccessGrant } from "./accountAccess";

export type AccountUserLink = AccountAccessGrant & {
  user_id: number;
  user_email: string | null;
  user_full_name: string | null;
  user_avatar: UserAvatarDescriptor | null;
};

export type AccountGroupLink = AccountAccessGrant & {
  group_id: number;
  group_name: string | null;
  group_description: string | null;
  group_avatar: UiGroupAvatarDescriptor | null;
};

type AccountUserLinkInput = Pick<
  AccountUserLink,
  "user_id" | "manager_role" | "portal_role" | "allow_manager_browser_data_access" | "browser_mode"
>;

type AccountGroupLinkInput = Pick<
  AccountGroupLink,
  "group_id" | "manager_role" | "portal_role" | "allow_manager_browser_data_access" | "browser_mode"
>;

export type S3Account = {
  id: number;
  name: string;
  description?: string | null;
  tags: TagDefinitionSummary[];
  quota_max_size_bytes: number | null;
  quota_max_objects: number | null;
  max_buckets: number | null;
  max_users: number | null;
  max_roles: number | null;
  max_groups: number | null;
  rgw_account_id: string;
  rgw_tenant: string;
  organization_id?: number | null;
  organization_name?: string | null;
  email: string | null;
  used_bytes: number | null;
  used_objects: number | null;
  user_links: AccountUserLink[];
  group_links: AccountGroupLink[];
  bucket_count: number | null;
  rgw_user_count: number | null;
  rgw_user_uids: string[] | null;
  rgw_topic_count: number | null;
  rgw_topics: string[] | null;
  storage_endpoint_id: number;
  storage_endpoint_name: string;
  storage_endpoint_url: string;
  storage_endpoint_is_default: boolean;
  storage_endpoint_capabilities: Record<string, boolean>;
  allow_bucket_quota_management: boolean | null;
  allow_access_key_metadata: boolean | null;
  allow_access_key_expiration: boolean | null;
  allow_activity_history: boolean | null;
  allow_rgw_usage_metrics: boolean | null;
  allow_cost_estimation: boolean | null;
  allow_bucket_usage_stats: boolean | null;
  allow_bucket_usage_stats_collection: boolean | null;
  allow_multisite_endpoint_switching: boolean | null;
  allow_manager_browser_data_access_for_all_admins: boolean | null;
};

export type S3AccountSummary = {
  id: number;
  name: string;
  description?: string | null;
  tags: TagDefinitionSummary[];
  rgw_account_id: string;
  rgw_tenant: string;
  organization_id?: number | null;
  organization_name?: string | null;
  user_links: AccountUserLink[];
  group_links: AccountGroupLink[];
  storage_endpoint_id: number;
  storage_endpoint_name: string;
  storage_endpoint_url: string;
  storage_endpoint_is_default: boolean;
  storage_endpoint_capabilities: Record<string, boolean>;
  allow_bucket_quota_management: boolean | null;
  allow_access_key_metadata: boolean | null;
  allow_access_key_expiration: boolean | null;
  allow_activity_history: boolean | null;
  allow_rgw_usage_metrics: boolean | null;
  allow_cost_estimation: boolean | null;
  allow_bucket_usage_stats: boolean | null;
  allow_bucket_usage_stats_collection: boolean | null;
  allow_multisite_endpoint_switching: boolean | null;
  allow_manager_browser_data_access_for_all_admins: boolean | null;
};

type PaginatedS3AccountsResponse = PaginatedResponse<S3Account>;

type S3AccountSortBy = "name" | "rgw_account_id";

type ListS3AccountsParams = {
  organization_id?: number;
  page?: number;
  page_size?: number;
  search?: string;
  search_exact?: boolean;
  sort_by?: S3AccountSortBy;
  sort_dir?: "asc" | "desc";
  include_quota?: boolean;
  include_rgw_details?: boolean;
};

export async function listS3Accounts(params?: ListS3AccountsParams): Promise<PaginatedS3AccountsResponse> {
  const { data } = await client.get<PaginatedS3AccountsResponse>("/admin/accounts", { params });
  return data;
}

type GetS3AccountOptions = {
  includeUsage?: boolean;
};

export async function getS3Account(accountId: number, options?: GetS3AccountOptions): Promise<S3Account> {
  const params = options?.includeUsage ? { include_usage: options.includeUsage } : undefined;
  const { data } = await client.get<S3Account>(`/admin/accounts/${accountId}`, { params });
  return data;
}

type CreateS3AccountPayload = {
  name: string;
  description?: string | null;
  rgw_tenant: string;
  email?: string | null;
  quota_max_size_bytes?: number | null;
  quota_max_objects?: number | null;
  storage_endpoint_id: number;
  tags?: TagDefinitionInput[];
};

export async function createS3Account(payload: CreateS3AccountPayload): Promise<S3Account> {
  const { data } = await client.post<S3Account>("/admin/accounts", payload);
  return data;
}

type UpdateS3AccountPayload = {
  quota_max_size_bytes?: number | null;
  quota_max_objects?: number | null;
  max_buckets?: number | null;
  max_users?: number | null;
  max_roles?: number | null;
  max_groups?: number | null;
  user_links?: AccountUserLinkInput[];
  group_links?: AccountGroupLinkInput[];
  name?: string;
  description?: string | null;
  email?: string | null;
  storage_endpoint_id?: number;
  tags?: TagDefinitionInput[];
  allow_bucket_quota_management?: boolean | null;
  allow_access_key_metadata?: boolean | null;
  allow_access_key_expiration?: boolean | null;
  allow_activity_history?: boolean | null;
  allow_rgw_usage_metrics?: boolean | null;
  allow_cost_estimation?: boolean | null;
  allow_bucket_usage_stats?: boolean | null;
  allow_bucket_usage_stats_collection?: boolean | null;
  allow_multisite_endpoint_switching?: boolean | null;
  allow_manager_browser_data_access_for_all_admins?: boolean | null;
};

export async function updateS3Account(accountId: number, payload: UpdateS3AccountPayload): Promise<S3Account> {
  const { data } = await client.patch<S3Account>(`/admin/accounts/${accountId}`, payload);
  return data;
}

export async function deleteS3Account(accountId: number, options?: { deleteRgw?: boolean }): Promise<void> {
  const params = options?.deleteRgw ? { delete_rgw: options.deleteRgw } : undefined;
  await client.delete(`/admin/accounts/${accountId}`, { params });
}

type ImportS3AccountPayload = {
  rgw_account_id: string;
  rgw_tenant?: string;
  root_uid?: string;
  name?: string | null;
  email?: string | null;
  storage_endpoint_id: number;
};

export async function importS3Accounts(payload: ImportS3AccountPayload[]): Promise<S3Account[]> {
  const { data } = await client.post<S3Account[]>("/admin/accounts/import", payload, {
    timeout: timeoutForRequestProfile("long_running"),
  });
  return data;
}

export async function fetchAccountPortalSettings(accountId: number): Promise<PortalAccountSettings> {
  const { data } = await client.get<PortalAccountSettings>(`/admin/accounts/${accountId}/portal-settings`);
  return data;
}

export async function updateAccountPortalSettings(
  accountId: number,
  payload: PortalSettingsAdminUpdate
): Promise<PortalAccountSettings> {
  const { data } = await client.patch<PortalAccountSettings>(`/admin/accounts/${accountId}/portal-settings`, payload);
  return data;
}

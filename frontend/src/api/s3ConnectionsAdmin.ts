/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import client from "./client";
import type { ConnectionAccessGrant } from "./accountAccess";
import type {
  S3CredentialsValidationPayload,
  S3CredentialsValidationResult,
} from "./s3CredentialsValidation";
import { PaginatedResponse } from "./types";
import type { TagDefinitionInput, TagDefinitionSummary } from "./tags";
import type { UiGroupAvatarDescriptor } from "./groups";
import type { UserAvatarDescriptor } from "./users";
import type { ConnectionFeatureOverrides } from "./featureOverrides";

export type S3ConnectionUserDetail = ConnectionAccessGrant & {
  id: number;
  email: string;
  full_name: string | null;
  avatar: UserAvatarDescriptor | null;
};

export type S3ConnectionGroupDetail = ConnectionAccessGrant & {
  id: number;
  name: string;
  description: string | null;
  avatar: UiGroupAvatarDescriptor | null;
};

export type S3ConnectionAdminItem = {
  id: number;
  name: string;
  tags: TagDefinitionSummary[];
  storage_endpoint_id: number | null;
  endpoint_url: string;
  is_active: boolean;
  execution_status: "ready" | "remediation_required";
  remediation_reason: string | null;
  capabilities: Record<string, unknown>;
  rgw_user_uid: string | null;
  rgw_tenant: string | null;
  rgw_account_id: string | null;
  provider_hint: string | null;
  region: string | null;
  force_path_style: boolean;
  verify_tls: boolean;
  feature_overrides: ConnectionFeatureOverrides;
  created_by_user_id: number;
  created_by_email: string | null;
  created_by_full_name: string | null;
  created_by_avatar: UserAvatarDescriptor | null;
  user_count: number;
  user_details: S3ConnectionUserDetail[];
  group_details: S3ConnectionGroupDetail[];
  last_used_at: string | null;
  created_at: string | null;
  updated_at: string | null;
};

type PaginatedS3ConnectionsResponse = PaginatedResponse<S3ConnectionAdminItem>;

export type S3ConnectionSummary = {
  id: number;
  name: string;
  created_by_user_id: number;
  is_active: boolean;
  execution_status: "ready" | "remediation_required";
};

type ListS3ConnectionsParams = {
  page?: number;
  page_size?: number;
  search?: string;
  search_exact?: boolean;
  sort_by?: "name" | "endpoint" | "owner" | "last_used_at" | "created_at";
  sort_dir?: "asc" | "desc";
};

export type CreateAdminS3ConnectionPayload = {
  name: string;
  provider_hint?: string | null;
  storage_endpoint_id?: number | null;
  rgw_user_uid?: string | null;
  rgw_tenant?: string | null;
  rgw_account_id?: string | null;
  endpoint_url?: string | null;
  region?: string | null;
  access_key_id: string;
  secret_access_key: string;
  force_path_style?: boolean;
  verify_tls?: boolean;
  tags?: TagDefinitionInput[];
};

export type UpdateAdminS3ConnectionPayload = {
  name?: string;
  group_ids?: number[];
  user_ids?: number[];
  browser_group_ids?: number[];
  browser_user_ids?: number[];
  remediation_action?: "activate_manager";
  provider_hint?: string | null;
  storage_endpoint_id?: number | null;
  is_active?: boolean;
  rgw_user_uid?: string | null;
  rgw_tenant?: string | null;
  rgw_account_id?: string | null;
  endpoint_url?: string;
  region?: string | null;
  force_path_style?: boolean;
  verify_tls?: boolean;
  feature_overrides?: ConnectionFeatureOverrides;
  tags?: TagDefinitionInput[];
  credentials?: {
    access_key_id: string;
    secret_access_key: string;
  };
};

export async function listAdminS3Connections(params?: ListS3ConnectionsParams): Promise<PaginatedS3ConnectionsResponse> {
  const { data } = await client.get<PaginatedS3ConnectionsResponse>("/admin/s3-connections", { params });
  return data;
}

export async function createAdminS3Connection(payload: CreateAdminS3ConnectionPayload): Promise<S3ConnectionAdminItem> {
  const { data } = await client.post<S3ConnectionAdminItem>("/admin/s3-connections", payload);
  return data;
}

export async function updateAdminS3Connection(connectionId: number, payload: UpdateAdminS3ConnectionPayload): Promise<S3ConnectionAdminItem> {
  const { data } = await client.patch<S3ConnectionAdminItem>(`/admin/s3-connections/${connectionId}`, payload);
  return data;
}

export async function deleteAdminS3Connection(connectionId: number): Promise<void> {
  await client.delete(`/admin/s3-connections/${connectionId}`);
}

export async function validateAdminS3ConnectionCredentials(
  payload: S3CredentialsValidationPayload
): Promise<S3CredentialsValidationResult> {
  const { data } = await client.post<S3CredentialsValidationResult>(
    "/admin/s3-connections/validate-credentials",
    payload
  );
  return data;
}

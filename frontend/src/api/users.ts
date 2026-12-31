/*
 * Copyright (c) 2025 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import client, { timeoutForRequestProfile } from "./client";
import { PaginatedResponse } from "./types";
import type { UiLanguage } from "../components/language";
import type { InviteUserIdentity, UserInvitation } from "./userInvitations";
import type {
  AccountAccessGrant,
  AccountBrowserMode,
  AccountRoleGrant,
  ConnectionAccessGrant,
  ManagerAccountRole,
  PortalAccountRole,
  S3UserAccessGrant,
  S3UserBrowserMode,
} from "./accountAccess";

export type UiRole = "ui_superadmin" | "ui_admin" | "ui_user" | "ui_none";
export type AdminUserSortBy = "name" | "role" | "accounts" | "last_login_at";

export type AccountMembership = AccountAccessGrant & {
  account_id: number;
};

export type S3UserMembership = S3UserAccessGrant & {
  s3_user_id: number;
};

type AccountMembershipOut = AccountMembership & { name: string; rgw_account_id: string };

type S3UserMembershipOut = S3UserMembership & { name: string };

export type UiPrincipalStorageAssociationsOut = {
  account_links: AccountMembershipOut[];
  s3_user_links: S3UserMembershipOut[];
  s3_connection_details: (ConnectionAccessGrant & { id: number; name: string })[];
  openstack_cloud_details: { id: number; name: string }[];
};

export type UiPrincipalStorageAssociationsPayload = {
  account_links?: AccountMembership[];
  s3_user_links?: S3UserMembership[];
  s3_connection_ids?: number[];
  browser_s3_connection_ids?: number[];
  openstack_cloud_ids?: number[];
};

export type EffectiveAccountMembership = AccountRoleGrant & {
  account_id: number;
  provenance: {
    direct_manager_role: ManagerAccountRole | null;
    direct_portal_role: PortalAccountRole | null;
    direct_determines_effective_manager_role: boolean;
    direct_determines_effective_portal_role: boolean;
    direct_allow_manager_browser_data_access: boolean;
    groups: Array<{
      group_id: number;
      group_name: string;
      manager_role: ManagerAccountRole | null;
      portal_role: PortalAccountRole | null;
      determines_effective_manager_role: boolean;
      determines_effective_portal_role: boolean;
      allow_manager_browser_data_access: boolean;
    }>;
  };
};

export type ManagerToolAccess = {
  bucket_compare: boolean;
  bucket_integrity_check: boolean;
  bucket_migration: boolean;
  bucket_purge: boolean;
  feature_rules: boolean;
};

export type PlatformAccessFields = {
  can_access_ceph_admin: boolean;
  can_access_storage_ops: boolean;
  can_create_manual_private_connections: boolean;
  allow_multisite_endpoint_switching: boolean;
  manager_tool_access: ManagerToolAccess;
  browser_advanced_features_enabled: boolean;
};

export type UiPreferences = {
  theme: "light" | "dark" | null;
  selected_portal_account_id: string | null;
};

export type UiPreferencesUpdate = Partial<UiPreferences>;

export type UserAvatarPreference = "auto" | "uploaded" | "gravatar" | "initials";
export type UserAvatarSource = "uploaded" | "provider" | "gravatar" | "initials";

export type UserAvatarDescriptor = {
  preference: UserAvatarPreference;
  source: UserAvatarSource;
  url: string | null;
  initials: string;
  updated_at: string | null;
};

export type EffectiveAccountAssociation = {
  account_id: number;
  name: string;
  manager_role: ManagerAccountRole | null;
  portal_role: PortalAccountRole | null;
  allow_manager_browser_data_access: boolean;
  browser_mode: AccountBrowserMode | null;
};

export type EffectiveS3UserAssociation = {
  id: number;
  name: string;
  manager_access: boolean;
  allow_manager_browser_data_access: boolean;
  browser_mode: S3UserBrowserMode | null;
};

export type EffectiveS3ConnectionAssociation = {
  id: number;
  name: string;
  manager_access: boolean;
  browser_access: boolean;
};

export type EffectiveUserAccess = PlatformAccessFields & {
  group_can_access_ceph_admin: boolean;
  group_can_access_storage_ops: boolean;
  group_can_create_manual_private_connections: boolean;
  group_allow_multisite_endpoint_switching: boolean;
  group_browser_advanced_features_enabled: boolean;
  has_owned_private_connections: boolean;
  group_manager_tool_access: ManagerToolAccess;
  account_links: EffectiveAccountMembership[];
  account_associations: EffectiveAccountAssociation[];
  s3_user_associations: EffectiveS3UserAssociation[];
  s3_connection_associations: EffectiveS3ConnectionAssociation[];
};

export type User = PlatformAccessFields & UiPrincipalStorageAssociationsOut & {
  id: number;
  email: string;
  full_name: string | null;
  picture_url: string | null;
  avatar: UserAvatarDescriptor;
  has_local_password: boolean;
  is_active: boolean;
  is_admin: boolean;
  role: UiRole;
  organization_id?: number | null;
  organization_name?: string | null;
  ui_language: "en" | "fr" | "de" | "zh" | null;
  quota_alerts_enabled: boolean;
  quota_alerts_global_watch: boolean;
  ui_preferences: UiPreferences;
  group_details: { id: number; name: string }[];
  effective_access: EffectiveUserAccess;
  last_login_at: string | null;
  invitation?: UserInvitation | null;
};

export type UserSummary = {
  id: number;
  email: string;
  full_name: string | null;
  avatar: UserAvatarDescriptor | null;
  role: UiRole;
};

export type CreateUserPayload = PlatformAccessFields & UiPrincipalStorageAssociationsPayload & {
  email: string;
  full_name?: string | null;
  password: string;
  role: UiRole;
  group_ids?: number[];
};

export type LdapImportMatchedUser = {
  id: number;
  email: string;
  full_name: string | null;
  role: UiRole;
};

export type LdapImportSearchItem = {
  selection_token: string;
  provider_id: string;
  email: string | null;
  full_name: string | null;
  directory_dn: string;
  identity_state: "available" | "linked" | "revoked";
  linked_user: LdapImportMatchedUser | null;
  email_match_user: LdapImportMatchedUser | null;
};

type LdapImportSearchResponse = {
  items: LdapImportSearchItem[];
  truncated: boolean;
};

type LdapImportCreatePayload = Omit<CreateUserPayload, "password"> & {
  // Deliver a welcome message once the federated account is created; the
  // account signs in through the directory, never through this UI password.
  send_welcome_email?: boolean;
  language?: UiLanguage;
};

type LdapImportUserPayload =
  | {
      selection_token: string;
      action: "create";
      create: LdapImportCreatePayload;
    }
  | {
      selection_token: string;
      action: "link" | "restore";
      target_user_id: number;
    };

export type UpdateUserPayload = Partial<PlatformAccessFields> & UiPrincipalStorageAssociationsPayload & {
  email?: string;
  full_name?: string | null;
  avatar_preference?: UserAvatarPreference;
  ui_language?: "en" | "fr" | "de" | "zh" | null;
  quota_alerts_enabled?: boolean;
  quota_alerts_global_watch?: boolean;
  password?: string;
  role?: UiRole;
  is_active?: boolean;
  group_ids?: number[];
};

type UpdateCurrentUserPayload = {
  full_name?: string | null;
  avatar_preference?: UserAvatarPreference;
  ui_language?: "en" | "fr" | "de" | "zh" | null;
  quota_alerts_enabled?: boolean;
  quota_alerts_global_watch?: boolean;
  ui_preferences?: UiPreferencesUpdate;
  current_password?: string;
  new_password?: string;
};

type PaginatedUsersResponse = PaginatedResponse<User>;

type ListUsersParams = {
  organization_id?: number;
  page?: number;
  page_size?: number;
  search?: string;
  sort_by?: AdminUserSortBy;
  sort_dir?: "asc" | "desc";
};

export async function listUsers(params?: ListUsersParams): Promise<PaginatedUsersResponse> {
  const { data } = await client.get<PaginatedUsersResponse>("/admin/users", { params });
  return data;
}

export async function listUserOptions(params: {
  page?: number;
  page_size?: number;
  search?: string;
} = {}): Promise<PaginatedResponse<UserSummary>> {
  const { data } = await client.get<PaginatedResponse<UserSummary>>("/admin/users/options", { params });
  return data;
}

export async function createUser(payload: CreateUserPayload): Promise<User> {
  const { data } = await client.post<User>("/admin/users", payload);
  return data;
}

export async function inviteUser(payload: Omit<CreateUserPayload, "password"> & InviteUserIdentity): Promise<User> {
  return (await client.post<User>("/admin/users/invitations", payload)).data;
}

export async function searchLdapUsers(providerId: string, query: string): Promise<LdapImportSearchResponse> {
  const { data } = await client.get<LdapImportSearchResponse>("/admin/users/ldap/search", {
    params: { provider_id: providerId, q: query },
  });
  return data;
}

export async function importLdapUser(payload: LdapImportUserPayload): Promise<User> {
  const { data } = await client.post<User>("/admin/users/ldap/import", payload);
  return data;
}

/** Simple OIDC sign-in instructions for an address with no account yet: the
 * first OIDC sign-in provisions it. Nothing is stored server-side (204). */
export async function sendOidcSigninInstructions(payload: {
  email: string;
  provider_id: string;
  language: UiLanguage;
}): Promise<void> {
  await client.post("/admin/users/oidc-signin-instructions", payload);
}

export async function updateUser(userId: number, payload: UpdateUserPayload): Promise<User> {
  const { data } = await client.patch<User>(`/admin/users/${userId}`, payload);
  return data;
}

export async function deleteUser(userId: number): Promise<void> {
  await client.delete(`/admin/users/${userId}`);
}

export async function uploadUserAvatar(userId: number, file: File): Promise<User> {
  const formData = new FormData();
  formData.append("file", file);
  return (await client.put<User>(`/admin/users/${userId}/avatar`, formData)).data;
}

export async function deleteUserAvatar(userId: number): Promise<User> {
  return (await client.delete<User>(`/admin/users/${userId}/avatar`)).data;
}

export async function fetchCurrentUser(): Promise<User> {
  const { data } = await client.get<User>("/users/me", {
    timeout: timeoutForRequestProfile("interactive"),
  });
  return data;
}

export async function updateCurrentUser(payload: UpdateCurrentUserPayload): Promise<User> {
  const { data } = await client.patch<User>("/users/me", payload);
  return data;
}

export async function uploadCurrentUserAvatar(file: File): Promise<User> {
  const formData = new FormData();
  formData.append("file", file);
  const { data } = await client.put<User>("/users/me/avatar", formData);
  return data;
}

export async function deleteCurrentUserAvatar(): Promise<User> {
  const { data } = await client.delete<User>("/users/me/avatar");
  return data;
}

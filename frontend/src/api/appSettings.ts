/*
 * Copyright (c) 2025 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import client, { isApiError, timeoutForRequestProfile } from "./client";
import type { ManagerFeaturePolicies, PortalFeaturePolicies, ProjectCollectionPolicies, ProjectFeaturePolicies } from "./featurePolicies";
import type { StorageEndpointPublic } from "./storageEndpoints";
import { extractApiErrorCode } from "../utils/apiError";
export type { FeaturePolicy, FeatureState, ManagerFeaturePolicies, PortalFeaturePolicies } from "./featurePolicies";

/** Optimistic-concurrency revision header of the persisted settings document.
 * Response headers are lowercased by the client; requests match case-insensitively. */
const APP_SETTINGS_REVISION_HEADER = "x-app-settings-revision";


export type PortalConfiguration = {
  feature_policies: PortalFeaturePolicies;
  server_access_log_retention_days: number;
  max_portal_user_access_keys: number;
  bucket_defaults: PortalBucketDefaults;
};

export type PortalSettings = PortalConfiguration & {
  cost_estimation_enabled: boolean;
  allow_private_storage_space_create: boolean;
  allow_portal_named_bucket_create: boolean;
  allow_portal_user_access_key_create: boolean;
  allow_portal_user_external_sharing: boolean;
  server_access_logging_enabled: boolean;
  server_access_log_retention_days: number;
  storage_space_version_cleanup_enabled: boolean;
  max_portal_user_access_keys: number;
  bucket_defaults: PortalBucketDefaults;
};

export type PortalBucketDefaults = {
  versioning: boolean;
  enable_cors: boolean;
  enable_lifecycle: boolean;
  noncurrent_version_expiration_days: number;
  cors_allowed_origins: string[];
};

export type PortalBucketDefaultsOverride = {
  versioning?: boolean | null;
  enable_cors?: boolean | null;
  enable_lifecycle?: boolean | null;
  noncurrent_version_expiration_days?: number | null;
  cors_allowed_origins?: string[] | null;
};

export type PortalSettingsOverride = {
  cost_estimation_enabled?: boolean | null;
  allow_private_storage_space_create?: boolean | null;
  allow_portal_named_bucket_create?: boolean | null;
  allow_portal_user_access_key_create?: boolean | null;
  allow_portal_user_external_sharing?: boolean | null;
  server_access_logging_enabled?: boolean | null;
  storage_space_version_cleanup_enabled?: boolean | null;
  bucket_defaults?: PortalBucketDefaultsOverride | null;
};

export type PortalSettingsAdminUpdate = {
  override?: PortalSettingsOverride;
  delegated_to_portal_managers?: boolean;
  portal_collaborator_role_management_delegated?: boolean;
  portal_collaborator_addition_delegated?: boolean;
};

export type GeneralConfiguration = {
  project_feature_policies: ProjectFeaturePolicies;
  project_collection_policies: ProjectCollectionPolicies;
  rgw_account_id_prefix: string;
  allow_managed_rgw_tenant_creation: boolean;
  documentation_base_url: string;
  manager_enabled: boolean;
  managed_rgw_accounts_enabled: boolean;
  managed_rgw_users_enabled: boolean;
  shared_s3_connections_enabled: boolean;
  private_s3_connections_enabled: boolean;
  openstack_enabled: boolean;
  ceph_admin_enabled: boolean;
  storage_ops_enabled: boolean;
  browser_enabled: boolean;
  browser_root_enabled: boolean;
  allow_shared_identity_access?: boolean;
  browser_manager_enabled: boolean;
  browser_portal_enabled: boolean;
  browser_ceph_admin_enabled: boolean;
  portal_enabled: boolean;
  organizations_enabled: boolean;
  cost_enabled: boolean;
  endpoint_status_enabled: boolean;
  quota_alerts_enabled: boolean;
  usage_history_enabled: boolean;
  allow_login_access_keys: boolean;
  allow_login_endpoint_list: boolean;
  allow_login_custom_endpoint: boolean;
  require_passkey_for_admins: boolean;
  require_passkey_for_users: boolean;
  allow_user_profile_name_edit: boolean;
  allow_user_external_identity_link: boolean;
  allow_user_external_identity_unlink: boolean;
  allow_public_password_reset_request: boolean;
};

export type GeneralSettings = GeneralConfiguration & {
  manager_feature_policies: ManagerFeaturePolicies;
  // Non-secret runtime status of the shared email relay, projected by
  // GET /settings/general for the Admin and Organisation invitation/reset
  // blocks. Optional because it is view-only, never part of the editable
  // document a save round-trips.
  smtp_configured?: boolean;
};

export type RuntimeSurfaces = {
  admin: boolean;
  ceph_admin: boolean;
  storage_ops: boolean;
  manager: boolean;
  portal: boolean;
  browser: boolean;
  organization: boolean;
};

export const DEFAULT_RUNTIME_SURFACES: RuntimeSurfaces = {
  admin: true,
  ceph_admin: true,
  storage_ops: true,
  manager: true,
  portal: true,
  browser: true,
  organization: true,
};

export type GeneralFeatureLock = {
  forced: boolean;
  value?: boolean | null;
  source?: string | null;
};

export type GeneralFeatureLocks = {
  organizations_enabled?: GeneralFeatureLock;
  manager_enabled: GeneralFeatureLock;
  managed_rgw_accounts_enabled: GeneralFeatureLock;
  managed_rgw_users_enabled: GeneralFeatureLock;
  shared_s3_connections_enabled: GeneralFeatureLock;
  private_s3_connections_enabled: GeneralFeatureLock;
  openstack_enabled: GeneralFeatureLock;
  ceph_admin_enabled: GeneralFeatureLock;
  storage_ops_enabled: GeneralFeatureLock;
  browser_enabled: GeneralFeatureLock;
  portal_enabled: GeneralFeatureLock;
  cost_enabled: GeneralFeatureLock;
  endpoint_status_enabled: GeneralFeatureLock;
};

export type BrandingSettings = {
  primary_color: string;
  login_logo_url: string | null;
};

export type ManagerSettings = {
  feature_policies: ManagerFeaturePolicies;
  bucket_migration_parallelism_default: number;
  bucket_migration_parallelism_max: number;
  bucket_migration_max_active_per_endpoint: number;
};

export type QuotaNotificationSettings = {
  threshold_percent: number;
  include_subject_contact_email: boolean;
  smtp_host?: string | null;
  smtp_port: number;
  smtp_username?: string | null;
  smtp_from_email?: string | null;
  smtp_from_name?: string | null;
  smtp_starttls: boolean;
  smtp_timeout_seconds: number;
};

export type BrowserSettings = {
  allow_direct_uploads: boolean;
  allow_sts_uploads: boolean;
  allow_proxy_transfers: boolean;
  direct_upload_parallelism: number;
  proxy_upload_parallelism: number;
  direct_download_parallelism: number;
  proxy_download_parallelism: number;
  other_operations_parallelism: number;
  streaming_zip_threshold_mb: number;
};

export type AppSettings = {
  general: GeneralConfiguration;
  portal: PortalConfiguration;
  manager: ManagerSettings;
  quota_notifications: QuotaNotificationSettings;
  browser: BrowserSettings;
  branding: BrandingSettings;
};

type QuotaNotificationTestEmailResult = {
  recipient: string;
};

export type LoginSettings = {
  allow_login_access_keys: boolean;
  allow_login_endpoint_list: boolean;
  allow_login_custom_endpoint: boolean;
  default_endpoint_url: string | null;
  endpoints: StorageEndpointPublic[];
  login_logo_url: string | null;
  allow_password_reset_request: boolean;
};

export type AppSettingsSnapshot = {
  settings: AppSettings;
  revision: number;
};

export async function fetchAppSettings(): Promise<AppSettingsSnapshot> {
  const response = await client.get<AppSettings>("/admin/settings");
  const revision = Number(response.headers[APP_SETTINGS_REVISION_HEADER]);
  // The bundled backend always exposes the revision; fall back to the initial
  // revision so a malformed header degrades to one conservative conflict
  // instead of silently disabling the precondition.
  return { settings: response.data, revision: Number.isSafeInteger(revision) && revision > 0 ? revision : 1 };
}

export async function fetchDefaultAppSettings(): Promise<AppSettings> {
  const { data } = await client.get<AppSettings>("/admin/settings/defaults");
  return data;
}

export async function fetchGeneralFeatureLocks(): Promise<GeneralFeatureLocks> {
  const { data } = await client.get<GeneralFeatureLocks>("/admin/settings/general-feature-locks");
  return data;
}

export async function fetchGeneralSettings(): Promise<GeneralSettings> {
  const { data } = await client.get<GeneralSettings>("/settings/general", {
    timeout: timeoutForRequestProfile("interactive"),
  });
  return data;
}

export async function fetchRuntimeSurfaces(): Promise<RuntimeSurfaces> {
  const { data } = await client.get<RuntimeSurfaces>("/settings/runtime-surfaces", {
    timeout: timeoutForRequestProfile("interactive"),
  });
  return data;
}

export async function fetchLoginSettings(): Promise<LoginSettings> {
  const { data } = await client.get<LoginSettings>("/settings/login", {
    timeout: timeoutForRequestProfile("interactive"),
  });
  return data;
}

export async function fetchBrandingSettings(): Promise<BrandingSettings> {
  const { data } = await client.get<BrandingSettings>("/settings/branding");
  return data;
}

export async function updateAppSettings(
  payload: AppSettings,
  expectedRevision?: number,
): Promise<AppSettings> {
  const { data } = await client.put<AppSettings>("/admin/settings", payload, {
    headers: expectedRevision === undefined
      ? undefined
      : { [APP_SETTINGS_REVISION_HEADER]: String(expectedRevision) },
  });
  return data;
}

/** True when the server rejected the save because the settings moved past the
 * revision the draft was based on (HTTP 409 with the `stale_revision` code). */
export function isAppSettingsRevisionConflict(error: unknown): boolean {
  return (
    isApiError(error) &&
    error.response?.status === 409 &&
    extractApiErrorCode(error) === "stale_revision"
  );
}

export async function sendQuotaNotificationTestEmail(
  payload: QuotaNotificationSettings
): Promise<QuotaNotificationTestEmailResult> {
  const { data } = await client.post<QuotaNotificationTestEmailResult>("/admin/settings/quota-notifications/test-email", payload);
  return data;
}

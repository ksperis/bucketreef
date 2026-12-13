/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { AppSettings, GeneralSettings, PortalConfiguration, PortalSettings, PortalSettingsOverride } from "./appSettings";

export type FeaturePolicy = "disabled" | "targeted" | "default_on";
export type FeatureState = { enabled: boolean; source: "platform" | "resource" | "direct" | "group"; blocked_reason: string | null };
export type ManagerFeaturePolicies = {
  rgw_usage_metrics: FeaturePolicy;
  cost_estimation: FeaturePolicy;
  activity_history: FeaturePolicy;
  bucket_compare: FeaturePolicy;
  bucket_integrity_check: FeaturePolicy;
  bucket_migration: FeaturePolicy;
  bucket_purge: FeaturePolicy;
  feature_rules: FeaturePolicy;
  bucket_quota_management: FeaturePolicy;
  ceph_s3_user_keys: FeaturePolicy;
  access_key_metadata: FeaturePolicy;
  access_key_expiration: FeaturePolicy;
  manager_browser_data_access: FeaturePolicy;
  managed_private_connection_provisioning: FeaturePolicy;
  rgw_multisite_endpoint_switching: FeaturePolicy;
};
export const DEFAULT_MANAGER_FEATURE_POLICIES: ManagerFeaturePolicies = {
  rgw_usage_metrics: "default_on",
  cost_estimation: "targeted",
  activity_history: "default_on",
  bucket_compare: "targeted",
  bucket_integrity_check: "targeted",
  bucket_migration: "disabled",
  bucket_purge: "disabled",
  feature_rules: "targeted",
  bucket_quota_management: "disabled",
  ceph_s3_user_keys: "targeted",
  access_key_metadata: "targeted",
  access_key_expiration: "targeted",
  manager_browser_data_access: "disabled",
  managed_private_connection_provisioning: "disabled",
  rgw_multisite_endpoint_switching: "targeted",
};

export type ProjectFeaturePolicies = {
  bucket_usage_stats: FeaturePolicy;
};
export const DEFAULT_PROJECT_FEATURE_POLICIES: ProjectFeaturePolicies = {
  bucket_usage_stats: "default_on",
};

export type ProjectCollectionPolicies = {
  bucket_usage_stats: FeaturePolicy;
};
export const DEFAULT_PROJECT_COLLECTION_POLICIES: ProjectCollectionPolicies = {
  bucket_usage_stats: "targeted",
};

export type PortalFeaturePolicies = {
  cost_estimation: FeaturePolicy;
  private_storage_space_create: FeaturePolicy;
  named_bucket_create: FeaturePolicy;
  user_access_key_create: FeaturePolicy;
  user_external_sharing: FeaturePolicy;
  server_access_logging: FeaturePolicy;
  storage_space_version_cleanup: FeaturePolicy;
};
export const DEFAULT_PORTAL_FEATURE_POLICIES: PortalFeaturePolicies = {
  cost_estimation: "targeted",
  private_storage_space_create: "default_on",
  named_bucket_create: "targeted",
  user_access_key_create: "default_on",
  user_external_sharing: "targeted",
  server_access_logging: "default_on",
  storage_space_version_cleanup: "default_on",
};

const PORTAL_FEATURE_FIELDS = [
  ["cost_estimation_enabled", "cost_estimation"],
  ["allow_private_storage_space_create", "private_storage_space_create"],
  ["allow_portal_named_bucket_create", "named_bucket_create"],
  ["allow_portal_user_access_key_create", "user_access_key_create"],
  ["allow_portal_user_external_sharing", "user_external_sharing"],
  ["server_access_logging_enabled", "server_access_logging"],
  ["storage_space_version_cleanup_enabled", "storage_space_version_cleanup"],
] as const;
type PortalFeatureField = (typeof PORTAL_FEATURE_FIELDS)[number][0];

function resolveFeaturePolicyState(
  policy: FeaturePolicy,
  override: boolean | null | undefined,
): FeatureState {
  if (policy === "disabled") {
    return { enabled: false, source: "platform", blocked_reason: "platform_disabled" };
  }
  return {
    enabled: override ?? policy === "default_on",
    source: override == null ? "platform" : "resource",
    blocked_reason: override === false
      ? "resource_disabled"
      : override == null && policy === "targeted"
        ? "activation_required"
        : null,
  };
}

export function resolvePortalFeatureStates(
  configuration: PortalConfiguration,
  override: PortalSettingsOverride = {},
): Record<string, FeatureState> {
  return Object.fromEntries(PORTAL_FEATURE_FIELDS.map(([field, feature]) => [
    field,
    resolveFeaturePolicyState(configuration.feature_policies[feature], override[field]),
  ])) as Record<string, FeatureState>;
}

export function isFeaturePolicyAvailable(policy: FeaturePolicy): boolean {
  return policy !== "disabled";
}

export function projectGeneralSettings(settings: AppSettings): GeneralSettings {
  const policies = settings.manager.feature_policies;
  return { ...settings.general, manager_feature_policies: policies };
}

export function resolvePortalSettings(configuration: PortalConfiguration, override: PortalSettingsOverride = {}): PortalSettings {
  const flags = Object.fromEntries(PORTAL_FEATURE_FIELDS.map(([field, feature]) => {
    const policy = configuration.feature_policies[feature];
    return [field, policy !== "disabled" && (override[field] ?? policy === "default_on")];
  })) as Pick<PortalSettings, PortalFeatureField>;
  return { ...configuration, ...flags, bucket_defaults: { ...configuration.bucket_defaults,
    ...Object.fromEntries(Object.entries(override.bucket_defaults ?? {}).filter(([, value]) => value != null)) } };
}

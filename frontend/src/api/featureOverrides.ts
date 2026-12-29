/*
 * Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0
 */

/**
 * Resource feature overrides.
 *
 * The API persists one `feature_overrides` JSON object per managed resource
 * (S3 account, RGW user, shared S3 connection): an absent key inherits the
 * platform policy, `true`/`false` is an explicit override and a payload entry
 * set to `null` restores inheritance. Admin forms keep their historical
 * `allow_*` field names; this module is the single mapping between those
 * fields and the API dictionaries, at read and at write time.
 */

export const ACCOUNT_FEATURE_KEYS = [
  "bucket_quota_management",
  "access_key_metadata",
  "access_key_expiration",
  "activity_history",
  "rgw_usage_metrics",
  "cost_estimation",
  "bucket_usage_stats",
  "bucket_usage_stats_collection",
  "rgw_multisite_endpoint_switching",
  "manager_browser_data_access",
] as const;

export const USER_FEATURE_KEYS = [
  "bucket_quota_management",
  "ceph_s3_user_keys",
  "access_key_metadata",
  "access_key_expiration",
  "activity_history",
  "rgw_usage_metrics",
  "cost_estimation",
  "bucket_usage_stats",
  "bucket_usage_stats_collection",
  "rgw_multisite_endpoint_switching",
  "manager_browser_data_access",
] as const;

export const CONNECTION_FEATURE_KEYS = ["activity_history"] as const;

export type AccountFeatureKey = (typeof ACCOUNT_FEATURE_KEYS)[number];
export type UserFeatureKey = (typeof USER_FEATURE_KEYS)[number];
export type ConnectionFeatureKey = (typeof CONNECTION_FEATURE_KEYS)[number];

export type AccountFeatureOverrides = Partial<
  Record<AccountFeatureKey, boolean | null>
>;
export type UserFeatureOverrides = Partial<Record<UserFeatureKey, boolean | null>>;
export type ConnectionFeatureOverrides = Partial<
  Record<ConnectionFeatureKey, boolean | null>
>;

export type AccountFeatureFields = {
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

export type UserFeatureFields = AccountFeatureFields & {
  allow_access_key_management: boolean | null;
};

export type ConnectionFeatureFields = {
  allow_activity_history: boolean | null;
};

export function accountFeatureFields(
  overrides: AccountFeatureOverrides,
): AccountFeatureFields {
  return {
    allow_bucket_quota_management: overrides.bucket_quota_management ?? null,
    allow_access_key_metadata: overrides.access_key_metadata ?? null,
    allow_access_key_expiration: overrides.access_key_expiration ?? null,
    allow_activity_history: overrides.activity_history ?? null,
    allow_rgw_usage_metrics: overrides.rgw_usage_metrics ?? null,
    allow_cost_estimation: overrides.cost_estimation ?? null,
    allow_bucket_usage_stats: overrides.bucket_usage_stats ?? null,
    allow_bucket_usage_stats_collection:
      overrides.bucket_usage_stats_collection ?? null,
    allow_multisite_endpoint_switching:
      overrides.rgw_multisite_endpoint_switching ?? null,
    allow_manager_browser_data_access_for_all_admins:
      overrides.manager_browser_data_access ?? null,
  };
}

export function userFeatureFields(overrides: UserFeatureOverrides): UserFeatureFields {
  return {
    ...accountFeatureFields(overrides),
    allow_access_key_management: overrides.ceph_s3_user_keys ?? null,
  };
}

export function connectionFeatureFields(
  overrides: ConnectionFeatureOverrides,
): ConnectionFeatureFields {
  return {
    allow_activity_history: overrides.activity_history ?? null,
  };
}

/**
 * Account update payload overrides: the two project features are always
 * submitted; the eight Manager features only when the caller may manage them.
 */
export function accountFeatureOverrides(
  fields: AccountFeatureFields,
  includeManagerFeatures: boolean,
): AccountFeatureOverrides {
  const overrides: AccountFeatureOverrides = {
    bucket_usage_stats: fields.allow_bucket_usage_stats,
    bucket_usage_stats_collection: fields.allow_bucket_usage_stats_collection,
  };
  if (!includeManagerFeatures) {
    return overrides;
  }
  return {
    ...overrides,
    bucket_quota_management: fields.allow_bucket_quota_management,
    access_key_metadata: fields.allow_access_key_metadata,
    access_key_expiration: fields.allow_access_key_expiration,
    activity_history: fields.allow_activity_history,
    rgw_usage_metrics: fields.allow_rgw_usage_metrics,
    cost_estimation: fields.allow_cost_estimation,
    rgw_multisite_endpoint_switching:
      fields.allow_multisite_endpoint_switching,
    manager_browser_data_access:
      fields.allow_manager_browser_data_access_for_all_admins,
  };
}

export function userFeatureOverrides(
  fields: UserFeatureFields,
  includeManagerFeatures: boolean,
): UserFeatureOverrides {
  const overrides = accountFeatureOverrides(fields, includeManagerFeatures);
  return includeManagerFeatures
    ? { ...overrides, ceph_s3_user_keys: fields.allow_access_key_management }
    : overrides;
}

export function connectionFeatureOverrides(
  fields: ConnectionFeatureFields,
): ConnectionFeatureOverrides {
  return {
    activity_history: fields.allow_activity_history,
  };
}

/**
 * Merge semantics of the API dictionaries: entries of ``patch`` win over the
 * current overrides, entries set to ``null`` (or missing from storage) restore
 * platform inheritance and are dropped from the stored dictionary.
 */
export function mergeFeatureOverrides<T extends Record<string, boolean | null | undefined>>(
  current: T | null | undefined,
  patch: T | null | undefined,
): T {
  const merged: Record<string, boolean | null | undefined> = {
    ...(current ?? {}),
    ...(patch ?? {}),
  };
  for (const key of Object.keys(merged)) {
    if (merged[key] === null || merged[key] === undefined) {
      delete merged[key];
    }
  }
  return merged as T;
}
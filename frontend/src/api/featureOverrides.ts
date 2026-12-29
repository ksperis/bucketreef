/*
 * Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0
 */

/**
 * Resource feature overrides.
 *
 * The API persists one `feature_overrides` JSON object per managed resource
 * (S3 account, RGW user, shared S3 connection): an absent key inherits the
 * platform policy, `true`/`false` is an explicit override and a payload entry
 * set to `null` restores inheritance.
 */

const accountFeatureDefaults = {
  bucket_quota_management: null,
  access_key_metadata: null,
  access_key_expiration: null,
  activity_history: null,
  rgw_usage_metrics: null,
  cost_estimation: null,
  bucket_usage_stats: null,
  bucket_usage_stats_collection: null,
  rgw_multisite_endpoint_switching: null,
  manager_browser_data_access: null,
};

type AccountFeatureKey = keyof typeof accountFeatureDefaults;
type UserFeatureKey = AccountFeatureKey | "ceph_s3_user_keys";

export type AccountFeatureOverrides = Partial<Record<AccountFeatureKey, boolean | null>>;
export type UserFeatureOverrides = Partial<Record<UserFeatureKey, boolean | null>>;
export type ConnectionFeatureOverrides = Partial<Record<"activity_history", boolean | null>>;

// Keep inherited values explicit in drafts so resetting a field to inheritance
// restores the same form state, even when the API omitted its key.
export function accountFeatureDraft(
  overrides: AccountFeatureOverrides,
): Required<AccountFeatureOverrides> {
  return { ...accountFeatureDefaults, ...overrides };
}

export function userFeatureDraft(overrides: UserFeatureOverrides = {}): Required<UserFeatureOverrides> {
  return { ...accountFeatureDefaults, ceph_s3_user_keys: null, ...overrides };
}

export function nativeFeatureOverridePayload<T extends AccountFeatureOverrides>(
  overrides: T,
  includeManagerFeatures: boolean,
): T | Pick<AccountFeatureOverrides, "bucket_usage_stats" | "bucket_usage_stats_collection"> {
  const { bucket_usage_stats, bucket_usage_stats_collection } = overrides;
  return includeManagerFeatures
    ? overrides
    : { bucket_usage_stats, bucket_usage_stats_collection };
}

/**
 * Mirror API merge semantics for the demo: omitted keys keep their values,
 * and explicit null entries restore inheritance.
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

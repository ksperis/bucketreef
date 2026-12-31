/*
 * Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0
 */

/**
 * Resource feature overrides.
 *
 * The API persists one `feature_overrides` JSON object per managed resource
 * (S3 account, RGW user, shared S3 connection): an absent key inherits the
 * platform policy, `true`/`false` is an explicit override and a payload entry
 * set to `null` restores inheritance. Keys outside a resource type's set are
 * rejected by the API; the key mirrors below keep the demo aligned with that
 * contract.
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

const userOnlyFeatureKeys = ["ceph_s3_user_keys"] as const;
type UserFeatureKey = AccountFeatureKey | (typeof userOnlyFeatureKeys)[number];

export const connectionFeatureKeys = ["activity_history"] as const;
type ConnectionFeatureKey = (typeof connectionFeatureKeys)[number];

export type AccountFeatureOverrides = Partial<Record<AccountFeatureKey, boolean | null>>;
export type UserFeatureOverrides = Partial<Record<UserFeatureKey, boolean | null>>;
export type ConnectionFeatureOverrides = Partial<Record<ConnectionFeatureKey, boolean | null>>;

// Runtime mirrors of the per-resource-type key sets the API validates.
export const accountFeatureKeys: readonly AccountFeatureKey[] =
  Object.keys(accountFeatureDefaults) as AccountFeatureKey[];
export const userFeatureKeys: readonly UserFeatureKey[] = [
  ...accountFeatureKeys,
  ...userOnlyFeatureKeys,
];

// Project-policy features stay in every native override payload; the remaining
// manager-policy features require the manager-feature permission.
export const projectFeatureKeys = [
  "bucket_usage_stats",
  "bucket_usage_stats_collection",
] as const;
export type ProjectFeatureKey = (typeof projectFeatureKeys)[number];

// Keep inherited values explicit in drafts so resetting a field to inheritance
// restores the same form state, even when the API omitted its key.
export function accountFeatureDraft(
  overrides: AccountFeatureOverrides,
): Required<AccountFeatureOverrides> {
  return { ...accountFeatureDefaults, ...overrides };
}

export function userFeatureDraft(overrides: UserFeatureOverrides = {}): Required<UserFeatureOverrides> {
  return {
    ...accountFeatureDefaults,
    ...Object.fromEntries(userOnlyFeatureKeys.map((key) => [key, null])),
    ...overrides,
  } as Required<UserFeatureOverrides>;
}

export function connectionFeatureDraft(
  overrides: ConnectionFeatureOverrides = {},
): Required<ConnectionFeatureOverrides> {
  return Object.fromEntries(
    connectionFeatureKeys.map((key) => [key, overrides[key] ?? null]),
  ) as Required<ConnectionFeatureOverrides>;
}

export function nativeFeatureOverridePayload<T extends AccountFeatureOverrides>(
  overrides: T,
  includeManagerFeatures: boolean,
): T | Pick<AccountFeatureOverrides, ProjectFeatureKey> {
  if (includeManagerFeatures) return overrides;
  return Object.fromEntries(
    projectFeatureKeys.map((key) => [key, overrides[key]]),
  ) as Pick<AccountFeatureOverrides, ProjectFeatureKey>;
}

/**
 * Mirror API merge semantics for the demo: omitted keys keep their values,
 * and explicit null entries restore inheritance. Rejecting keys outside a
 * resource type stays with the demo request handlers.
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

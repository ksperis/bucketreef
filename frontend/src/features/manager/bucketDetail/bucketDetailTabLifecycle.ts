/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { useCallback, useRef } from "react";

import type { BucketDetailTabId } from "./bucketDetailSurface";

export type BucketDetailFeatureKey =
  | "accessLogging"
  | "acl"
  | "cors"
  | "encryption"
  | "lifecycle"
  | "notifications"
  | "objectLock"
  | "policy"
  | "publicAccess"
  | "quota"
  | "replication"
  | "tags"
  | "versioning"
  | "website";

export type BucketDetailFeatureLifecycleState = {
  dirty: boolean;
  load: () => Promise<void>;
  loading: boolean;
  saving: boolean;
};

export type BucketDetailTabLifecycleFeatures = Record<
  BucketDetailFeatureKey,
  BucketDetailFeatureLifecycleState
>;

// Features whose editors open inside SettingsFormDialog own their own
// unsaved-changes prompt, so an open draft does not raise the page-level
// prompt. Their drafts are still protected from Refresh reloads.
const MODAL_EDITED_FEATURES: ReadonlySet<BucketDetailFeatureKey> = new Set([
  "cors",
  "encryption",
  "lifecycle",
  "notifications",
  "replication",
]);

// The CORS modal owns its pending-write prompt as well, so an in-flight CORS
// save does not mark the page busy.
const BUSY_EXEMPT_FEATURES: ReadonlySet<BucketDetailFeatureKey> = new Set([
  "cors",
]);

// Features each tab refreshes and reports loading for. The quota key maps to
// the bucket metadata load (refresh + loading) because the quota editor reads
// its limits from the bucket metadata.
const TAB_FEATURES: Record<BucketDetailTabId, BucketDetailFeatureKey[]> = {
  overview: [
    "quota",
    "versioning",
    "objectLock",
    "tags",
    "lifecycle",
    "policy",
    "acl",
    "cors",
    "replication",
    "encryption",
    "publicAccess",
    "website",
    "accessLogging",
    "notifications",
  ],
  objects: [],
  properties: [
    "versioning",
    "objectLock",
    "tags",
    "encryption",
    "website",
    "accessLogging",
    "notifications",
  ],
  permissions: ["publicAccess", "acl", "policy", "cors"],
  "data-management": ["lifecycle", "replication"],
  "usage-metrics": ["quota"],
};

export function resolveBucketDetailTabFeatureKeys(
  tab: BucketDetailTabId,
): BucketDetailFeatureKey[] {
  return TAB_FEATURES[tab];
}

export function hasBucketDetailUnsavedChanges(
  features: BucketDetailTabLifecycleFeatures,
): boolean {
  return (Object.keys(features) as BucketDetailFeatureKey[]).some(
    (key) => !MODAL_EDITED_FEATURES.has(key) && features[key].dirty,
  );
}

export function isBucketDetailConfigurationBusy(
  features: BucketDetailTabLifecycleFeatures,
): boolean {
  return (Object.keys(features) as BucketDetailFeatureKey[]).some(
    (key) => !BUSY_EXEMPT_FEATURES.has(key) && features[key].saving,
  );
}

type UseBucketDetailTabLifecycleOptions = {
  activeTab: BucketDetailTabId;
  features: BucketDetailTabLifecycleFeatures;
  objects: {
    load: () => Promise<void>;
    loading: boolean;
  };
  usageStats: {
    load: () => Promise<void>;
    loading: boolean;
    recalculating: boolean;
  };
};

/**
 * Tab lifecycle of the bucket detail page: which features each tab refreshes,
 * which flags report the active tab as loading, and the clean-only reload
 * guard shared by tab changes and the Refresh action. Dirty and saving flags
 * are read through a ref so draft edits never retrigger the load effect.
 */
export function useBucketDetailTabLifecycle({
  activeTab,
  features,
  objects,
  usageStats,
}: UseBucketDetailTabLifecycleOptions) {
  const featuresRef = useRef(features);
  featuresRef.current = features;

  // The objects and usage-stats refreshers are stable controller callbacks;
  // destructured so the refresh callback does not depend on the wrapper
  // objects rebuilt on every render.
  const { load: loadObjects } = objects;
  const { load: loadUsageStatsTab } = usageStats;

  const refreshActiveTab = useCallback(async () => {
    const loadClean = (feature: BucketDetailFeatureKey) => {
      const current = featuresRef.current[feature];
      return current.dirty || current.saving ? Promise.resolve() : current.load();
    };
    if (activeTab === "objects") {
      await loadObjects();
      return;
    }
    const loads = TAB_FEATURES[activeTab].map(loadClean);
    if (activeTab === "usage-metrics") {
      loads.push(loadUsageStatsTab());
    }
    await Promise.all(loads);
  }, [activeTab, loadObjects, loadUsageStatsTab]);

  let activeTabLoading: boolean;
  if (activeTab === "objects") {
    activeTabLoading = objects.loading;
  } else if (activeTab === "usage-metrics") {
    activeTabLoading =
      TAB_FEATURES[activeTab].some((key) => features[key].loading) ||
      usageStats.loading ||
      usageStats.recalculating;
  } else {
    activeTabLoading = TAB_FEATURES[activeTab].some(
      (key) => features[key].loading,
    );
  }

  return { activeTabLoading, refreshActiveTab };
}
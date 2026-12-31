import { act, renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { BucketDetailTabId } from "../bucketDetailSurface";
import {
  hasBucketDetailUnsavedChanges,
  isBucketDetailConfigurationBusy,
  resolveBucketDetailTabFeatureKeys,
  useBucketDetailTabLifecycle,
  type BucketDetailFeatureKey,
  type BucketDetailTabLifecycleFeatures,
} from "../bucketDetailTabLifecycle";

const FEATURE_KEYS: BucketDetailFeatureKey[] = [
  "accessLogging",
  "acl",
  "cors",
  "encryption",
  "lifecycle",
  "notifications",
  "objectLock",
  "policy",
  "publicAccess",
  "quota",
  "replication",
  "tags",
  "versioning",
  "website",
];

type FeatureOverrides = Partial<{
  dirty: boolean;
  loading: boolean;
  saving: boolean;
}>;

function buildFeatures(
  overrides: Partial<Record<BucketDetailFeatureKey, FeatureOverrides>> = {},
): BucketDetailTabLifecycleFeatures {
  const entries = FEATURE_KEYS.map((key) => [
    key,
    {
      dirty: false,
      load: vi.fn(async () => undefined),
      loading: false,
      saving: false,
      ...overrides[key],
    },
  ]);
  return Object.fromEntries(entries) as BucketDetailTabLifecycleFeatures;
}

function renderLifecycle(options: {
  activeTab?: BucketDetailTabId;
  features?: BucketDetailTabLifecycleFeatures;
  objectsLoading?: boolean;
  usageStatsLoading?: boolean;
  usageStatsRecalculating?: boolean;
} = {}) {
  const objectsLoad = vi.fn(async () => undefined);
  const usageStatsLoad = vi.fn(async () => undefined);
  const { result, rerender } = renderHook(
    (props: { features: BucketDetailTabLifecycleFeatures }) =>
      useBucketDetailTabLifecycle({
        activeTab: options.activeTab ?? "permissions",
        features: props.features,
        objects: { load: objectsLoad, loading: options.objectsLoading ?? false },
        usageStats: {
          load: usageStatsLoad,
          loading: options.usageStatsLoading ?? false,
          recalculating: options.usageStatsRecalculating ?? false,
        },
      }),
    { initialProps: { features: options.features ?? buildFeatures() } },
  );
  return { result, rerender, objectsLoad, usageStatsLoad };
}

describe("bucketDetailTabLifecycle", () => {
  it("maps each tab to its feature keys", () => {
    expect(resolveBucketDetailTabFeatureKeys("permissions")).toEqual([
      "publicAccess",
      "acl",
      "policy",
      "cors",
    ]);
    expect(resolveBucketDetailTabFeatureKeys("objects")).toEqual([]);
    expect(resolveBucketDetailTabFeatureKeys("usage-metrics")).toEqual([
      "quota",
    ]);
  });

  it("refreshes only the clean features of the active tab", async () => {
    const features = buildFeatures({
      policy: { dirty: true },
      cors: { saving: true },
    });
    const { result, objectsLoad } = renderLifecycle({
      activeTab: "permissions",
      features,
    });

    await act(async () => {
      await result.current.refreshActiveTab();
    });

    expect(features.publicAccess.load).toHaveBeenCalledTimes(1);
    expect(features.acl.load).toHaveBeenCalledTimes(1);
    expect(features.policy.load).not.toHaveBeenCalled();
    expect(features.cors.load).not.toHaveBeenCalled();
    expect(features.versioning.load).not.toHaveBeenCalled();
    expect(objectsLoad).not.toHaveBeenCalled();
  });

  it("refreshes objects through the objects loader without touching features", async () => {
    const features = buildFeatures();
    const { result, objectsLoad } = renderLifecycle({
      activeTab: "objects",
      features,
    });

    await act(async () => {
      await result.current.refreshActiveTab();
    });

    expect(objectsLoad).toHaveBeenCalledTimes(1);
    for (const key of FEATURE_KEYS) {
      expect(features[key].load).not.toHaveBeenCalled();
    }
  });

  it("refreshes quota and usage stats together on the metrics tab", async () => {
    const features = buildFeatures();
    const { result, usageStatsLoad } = renderLifecycle({
      activeTab: "usage-metrics",
      features,
    });

    await act(async () => {
      await result.current.refreshActiveTab();
    });

    expect(features.quota.load).toHaveBeenCalledTimes(1);
    expect(usageStatsLoad).toHaveBeenCalledTimes(1);
    expect(features.versioning.load).not.toHaveBeenCalled();
  });

  it("skips the dirty quota metadata but still refreshes usage stats", async () => {
    const features = buildFeatures({ quota: { dirty: true } });
    const { result, usageStatsLoad } = renderLifecycle({
      activeTab: "usage-metrics",
      features,
    });

    await act(async () => {
      await result.current.refreshActiveTab();
    });

    expect(features.quota.load).not.toHaveBeenCalled();
    expect(usageStatsLoad).toHaveBeenCalledTimes(1);
  });

  it("reports loading from the active tab features only", () => {
    const idle = renderLifecycle({
      activeTab: "permissions",
      features: buildFeatures(),
    });
    expect(idle.result.current.activeTabLoading).toBe(false);

    const loading = renderLifecycle({
      activeTab: "permissions",
      features: buildFeatures({ policy: { loading: true } }),
    });
    expect(loading.result.current.activeTabLoading).toBe(true);

    const objectsIdle = renderLifecycle({
      activeTab: "objects",
      features: buildFeatures({ policy: { loading: true } }),
      objectsLoading: false,
    });
    expect(objectsIdle.result.current.activeTabLoading).toBe(false);

    const objectsLoading = renderLifecycle({
      activeTab: "objects",
      objectsLoading: true,
    });
    expect(objectsLoading.result.current.activeTabLoading).toBe(true);

    const metricsRecalculating = renderLifecycle({
      activeTab: "usage-metrics",
      usageStatsRecalculating: true,
    });
    expect(metricsRecalculating.result.current.activeTabLoading).toBe(true);

    const overviewQuotaLoading = renderLifecycle({
      activeTab: "overview",
      features: buildFeatures({ quota: { loading: true } }),
    });
    expect(overviewQuotaLoading.result.current.activeTabLoading).toBe(true);
  });

  it("keeps modal-edited drafts out of the page unsaved-changes prompt", () => {
    expect(hasBucketDetailUnsavedChanges(buildFeatures())).toBe(false);
    expect(
      hasBucketDetailUnsavedChanges(buildFeatures({ cors: { dirty: true } })),
    ).toBe(false);
    expect(
      hasBucketDetailUnsavedChanges(
        buildFeatures({ lifecycle: { dirty: true } }),
      ),
    ).toBe(false);
    expect(
      hasBucketDetailUnsavedChanges(
        buildFeatures({ versioning: { dirty: true } }),
      ),
    ).toBe(true);
    expect(
      hasBucketDetailUnsavedChanges(buildFeatures({ quota: { dirty: true } })),
    ).toBe(true);
  });

  it("keeps the CORS save out of the page busy flag", () => {
    expect(isBucketDetailConfigurationBusy(buildFeatures())).toBe(false);
    expect(
      isBucketDetailConfigurationBusy(buildFeatures({ cors: { saving: true } })),
    ).toBe(false);
    expect(
      isBucketDetailConfigurationBusy(buildFeatures({ tags: { saving: true } })),
    ).toBe(true);
    expect(
      isBucketDetailConfigurationBusy(
        buildFeatures({ lifecycle: { saving: true } }),
      ),
    ).toBe(true);
  });

  it("keeps the refresh callback stable across draft edits", () => {
    const { result, rerender } = renderLifecycle({
      features: buildFeatures(),
    });
    const first = result.current.refreshActiveTab;

    rerender({ features: buildFeatures({ versioning: { dirty: true } }) });

    expect(result.current.refreshActiveTab).toBe(first);
  });
});
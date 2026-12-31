/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { useEffect, useMemo } from "react";
import type {
  AdvancedFilterState,
  FeatureKey,
  TextMatchMode,
} from "./bucketOpsAdvancedFilterModel";
import type { BucketOpsApi } from "./bucketOpsApi";
import { buildBucketOpsListingProjection } from "./bucketOpsListingProjection";
import type { ColumnId, SortField } from "./bucketOpsListState";
import { useBucketOpsCacheRefresh } from "./useBucketOpsCacheRefresh";
import { useBucketOpsListing } from "./useBucketOpsListing";
import { useBucketOpsSelection } from "./useBucketOpsSelection";

type UseBucketOpsScopedListingOptions = {
  advancedApplied: AdvancedFilterState | null;
  advancedFilterParam?: string;
  api: Pick<BucketOpsApi, "listBuckets" | "refreshBucketListingCache" | "streamBuckets">;
  bucketsStateStorageKey: string;
  clearTagTooltip: () => void;
  effectiveQuickFilterMode: TextMatchMode;
  effectiveQuickSearchValue: string;
  extractError: (err: unknown) => string;
  featureColumnIds: FeatureKey[];
  isStorageOps: boolean;
  ownerQueryFilter: string | null;
  page: number;
  pageSize: number;
  reloadUiTags: () => Promise<unknown>;
  resetBucketTooltipState: () => void;
  scopeId: number | null;
  sort: { field: SortField; direction: "asc" | "desc" };
  tagFilters: number[];
  tagFilterMode: "any" | "all";
  usageFeatureEnabled: boolean;
  visibleColumns: ColumnId[];
};

/**
 * Owns the bucket listing pipeline scoped to one endpoint/context surface:
 * the listing projection, the paginated fetch, the selection bound to the
 * current filtered query, and the cached-listing refresh.
 *
 * Invalidation events are explicit:
 * - a scope switch (endpoint or context change, surface change, or owner
 *   query filter change) clears the selection, since selected buckets may
 *   not exist in the new scope;
 * - a filter, tag, sort or stats-requirement change invalidates the cached
 *   resolved selection through the selection query key;
 * - a cache refresh flushes the UI caches, invalidates the selection, and
 *   reloads the listing with a fresh read carried by the request itself.
 */
export function useBucketOpsScopedListing({
  advancedApplied,
  advancedFilterParam,
  api,
  bucketsStateStorageKey,
  clearTagTooltip,
  effectiveQuickFilterMode,
  effectiveQuickSearchValue,
  extractError,
  featureColumnIds,
  isStorageOps,
  ownerQueryFilter,
  page,
  pageSize,
  reloadUiTags,
  resetBucketTooltipState,
  scopeId,
  sort,
  tagFilters,
  tagFilterMode,
  usageFeatureEnabled,
  visibleColumns,
}: UseBucketOpsScopedListingOptions) {
  const { listBuckets, refreshBucketListingCache, streamBuckets } = api;
  const {
    baseRequiresStats,
    detailLoadingColumnIds,
    exportWithStats,
    includeParams,
    requiresStats,
  } = useMemo(
    () =>
      buildBucketOpsListingProjection({
        advancedApplied,
        featureColumnIds,
        isStorageOps,
        sortField: sort.field,
        usageFeatureEnabled,
        visibleColumns,
      }),
    [
      advancedApplied,
      featureColumnIds,
      isStorageOps,
      sort.field,
      usageFeatureEnabled,
      visibleColumns,
    ],
  );

  const {
    items,
    total,
    loading,
    loadingDetails,
    advancedProgress,
    error,
    statsAvailable,
    statsScopeId,
    statsWarning,
    listingCoverage,
    setError,
    refresh: refreshBuckets,
    refreshFresh: refreshBucketsFresh,
  } = useBucketOpsListing({
    selectedScopeId: scopeId,
    page,
    pageSize,
    filterValue: effectiveQuickSearchValue,
    advancedFilterParam,
    advancedSearchEnabled: Boolean(advancedFilterParam),
    sort,
    includeParams,
    requiresStats,
    baseRequiresStats,
    uiTagIds: tagFilters,
    uiTagMatch: tagFilterMode,
    extractError,
    listBuckets,
    streamBuckets,
  });

  const selection = useBucketOpsSelection({
    advancedFilterParam,
    extractError,
    filterValue: effectiveQuickSearchValue,
    isStorageOps,
    items,
    listBuckets,
    quickFilterMode: effectiveQuickFilterMode,
    scopeId,
    setError,
    sort,
    tagFilters,
    tagFilterMode,
    total,
    withStats: baseRequiresStats,
  });

  const { invalidateSelectionCache, resetSelectedBuckets } = selection;

  // Scope switches (endpoint/context change, surface change, owner query
  // filter change) invalidate the current selection: selected buckets may
  // not exist in the new scope.
  useEffect(() => {
    resetSelectedBuckets();
  }, [bucketsStateStorageKey, ownerQueryFilter, resetSelectedBuckets, scopeId]);

  const {
    cacheRefreshLoading,
    clearBucketListingUiCaches,
    refreshBucketListing,
  } = useBucketOpsCacheRefresh({
    clearTagTooltip,
    extractError,
    invalidateSelectionCache,
    refreshBucketListingCache,
    refreshBucketsFresh,
    reloadUiTags,
    resetBucketTooltipState,
    scopeId,
    setError,
  });

  return {
    detailLoadingColumnIds,
    exportWithStats,
    includeParams,
    items,
    total,
    loading,
    loadingDetails,
    advancedProgress,
    error,
    statsAvailable,
    statsScopeId,
    statsWarning,
    listingCoverage,
    setError,
    refreshBuckets,
    ...selection,
    cacheRefreshLoading,
    clearBucketListingUiCaches,
    refreshBucketListing,
  };
}
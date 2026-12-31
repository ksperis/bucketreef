/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */

export type BucketListingSortBy = "name" | "tenant" | "owner" | "used_bytes" | "object_count";

export type BucketListingParams = {
  page?: number;
  page_size?: number;
  filter?: string;
  advanced_filter?: string;
  sort_by?: BucketListingSortBy;
  sort_dir?: "asc" | "desc";
  include?: string[];
  with_stats?: boolean;
  ui_tag_ids?: number[];
  ui_tag_match?: "any" | "all";
  force_refresh?: boolean;
};

// One structured query serves both bucket listing surfaces: direct reads and
// SSE streams carry the same JSON body, so no transport decision depends on
// the serialized query length.
export function buildBucketListingRequestBody(
  params?: BucketListingParams
): BucketListingParams | undefined {
  if (!params) return undefined;
  return {
    page: params.page,
    page_size: params.page_size,
    filter: typeof params.filter === "string" && params.filter.trim().length > 0 ? params.filter : undefined,
    advanced_filter:
      typeof params.advanced_filter === "string" && params.advanced_filter.trim().length > 0
        ? params.advanced_filter
        : undefined,
    sort_by: typeof params.sort_by === "string" && params.sort_by.trim().length > 0 ? params.sort_by : undefined,
    sort_dir: typeof params.sort_dir === "string" && params.sort_dir.trim().length > 0 ? params.sort_dir : undefined,
    include: Array.isArray(params.include) && params.include.length > 0 ? params.include : undefined,
    with_stats: params.with_stats,
    ui_tag_ids: Array.isArray(params.ui_tag_ids) && params.ui_tag_ids.length > 0 ? params.ui_tag_ids : undefined,
    ui_tag_match: params.ui_tag_match,
    force_refresh: params.force_refresh ? true : undefined,
  };
}

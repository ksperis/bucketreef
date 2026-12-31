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

// Stay well below common proxy/browser URL limits when advanced_filter expands
// into large exact-match bucket lists.
export const BUCKET_LISTING_POST_QUERY_THRESHOLD = 4000;

export function buildBucketListingQuery(params?: BucketListingParams): URLSearchParams {
  const query = new URLSearchParams();
  if (!params) return query;
  if (params.page !== undefined) query.set("page", String(params.page));
  if (params.page_size !== undefined) query.set("page_size", String(params.page_size));
  if (typeof params.filter === "string" && params.filter.trim().length > 0) query.set("filter", params.filter);
  if (typeof params.advanced_filter === "string" && params.advanced_filter.trim().length > 0) {
    query.set("advanced_filter", params.advanced_filter);
  }
  if (typeof params.sort_by === "string" && params.sort_by.trim().length > 0) query.set("sort_by", params.sort_by);
  if (typeof params.sort_dir === "string" && params.sort_dir.trim().length > 0) query.set("sort_dir", params.sort_dir);
  if (Array.isArray(params.include) && params.include.length > 0) query.set("include", params.include.join(","));
  if (params.with_stats !== undefined) query.set("with_stats", params.with_stats ? "true" : "false");
  params.ui_tag_ids?.forEach((id) => query.append("ui_tag_ids", String(id)));
  if (params.ui_tag_match) query.set("ui_tag_match", params.ui_tag_match);
  if (params.force_refresh) query.set("force_refresh", "true");
  return query;
}

export function shouldUsePostBucketListing(params?: BucketListingParams): boolean {
  return buildBucketListingQuery(params).toString().length > BUCKET_LISTING_POST_QUERY_THRESHOLD;
}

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

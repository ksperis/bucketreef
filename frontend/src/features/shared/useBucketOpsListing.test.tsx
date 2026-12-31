/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { CephAdminBucket, PaginatedCephAdminBucketsResponse } from "../../api/cephAdminBuckets";
import {
  INACTIVE_ADVANCED_PROGRESS,
} from "./advancedFilterShared";
import { useBucketOpsListing } from "./useBucketOpsListing";

function bucketResponse(names: string[]): PaginatedCephAdminBucketsResponse {
  return {
    items: names.map((name) => ({ name, tenant: null } as CephAdminBucket)),
    total: names.length,
    page: 1,
    page_size: 25,
    has_next: false,
    stats_available: true,
    stats_warning: null,
  };
}

function longAdvancedFilter() {
  return JSON.stringify({
    match: "all",
    rules: [
      {
        field: "name",
        op: "in",
        value: Array.from({ length: 600 }, (_, index) => `bucket-${String(index).padStart(4, "0")}`),
      },
    ],
  });
}

function setup() {
  const listBuckets = vi.fn().mockResolvedValue(bucketResponse(["alpha"]));
  const streamBuckets = vi.fn().mockResolvedValue(bucketResponse(["alpha"]));
  const props = {
    selectedScopeId: 7,
    page: 1,
    pageSize: 25,
    filterValue: "",
    advancedFilterParam: undefined as string | undefined,
    advancedSearchEnabled: false,
    sort: { field: "name" as const, direction: "asc" as const },
    includeParams: [] as string[],
    requiresStats: false,
    baseRequiresStats: false,
    uiTagIds: [] as number[],
    uiTagMatch: "any" as const,
    extractError: (error: unknown) => (error instanceof Error ? error.message : "listing failed"),
    listBuckets,
    streamBuckets,
  };
  return { props, listBuckets, streamBuckets };
}

describe("useBucketOpsListing advanced search transport", () => {
  it.each([
    ["simple", '{"match":"all","rules":[{"field":"name","op":"eq","value":"bucket-a"}]}'],
    ["long multi-rule", longAdvancedFilter()],
  ] as const)("keeps real progress for a %s advanced filter", async (_label, advancedFilterParam) => {
    const { props, listBuckets, streamBuckets } = setup();
    let resolveStream: ((value: PaginatedCephAdminBucketsResponse) => void) | undefined;
    streamBuckets.mockImplementation(async (_scopeId, _params, options) => {
      options?.onProgress?.({
        request_id: "r1",
        percent: 40,
        stage: "scan_entries",
        processed: 4,
        total: 10,
      });
      return new Promise((resolve) => {
        resolveStream = resolve;
      });
    });

    const { result } = renderHook(() =>
      useBucketOpsListing({ ...props, advancedFilterParam, advancedSearchEnabled: true })
    );

    await waitFor(() => expect(streamBuckets).toHaveBeenCalledTimes(1));
    const streamParams = streamBuckets.mock.calls[0]?.[1];
    expect(streamParams).toMatchObject({
      advanced_filter: advancedFilterParam,
      page: 1,
      page_size: 25,
      sort_by: "name",
      sort_dir: "asc",
    });
    // The progress event reaches the UI while the stream is still running.
    await waitFor(() =>
      expect(result.current.advancedProgress).toMatchObject({
        active: true,
        determinate: true,
        percent: 40,
        stage: "scan_entries",
      })
    );

    await act(async () => {
      resolveStream?.(bucketResponse(["alpha"]));
    });

    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(listBuckets).not.toHaveBeenCalled();
    expect(result.current.items.map((item) => item.name)).toEqual(["alpha"]);
    expect(result.current.error).toBeNull();
    expect(result.current.advancedProgress).toEqual(INACTIVE_ADVANCED_PROGRESS);
  });

  it("falls back to the direct read when the stream fails", async () => {
    const { props, listBuckets, streamBuckets } = setup();
    streamBuckets.mockRejectedValue(new Error("stream down"));

    const { result } = renderHook(() =>
      useBucketOpsListing({
        ...props,
        advancedFilterParam: '{"match":"all","rules":[]}',
        advancedSearchEnabled: true,
      })
    );

    await waitFor(() => expect(listBuckets).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.items.map((item) => item.name)).toEqual(["alpha"]);
    expect(result.current.error).toBeNull();
    expect(result.current.advancedProgress).toEqual(INACTIVE_ADVANCED_PROGRESS);
  });

  it("stays silent when a newer read cancels the stream in flight", async () => {
    const { props, streamBuckets } = setup();
    const pendingSignals: AbortSignal[] = [];
    streamBuckets.mockImplementation((_scopeId, _params, options) => {
      const signal = options?.signal;
      return new Promise((_resolve, reject) => {
        if (!signal) {
          reject(new Error("missing signal"));
          return;
        }
        pendingSignals.push(signal);
        signal.addEventListener(
          "abort",
          () => reject(signal.reason ?? new DOMException("aborted", "AbortError")),
          { once: true },
        );
      });
    });

    const { result, rerender } = renderHook(
      (hookProps: Parameters<typeof useBucketOpsListing>[0]) => useBucketOpsListing(hookProps),
      {
        initialProps: {
          ...props,
          advancedFilterParam: '{"match":"all","rules":[]}',
          advancedSearchEnabled: true,
        },
      }
    );

    await waitFor(() => expect(pendingSignals).toHaveLength(1));
    rerender({
      ...props,
      page: 2,
      advancedFilterParam: '{"match":"all","rules":[]}',
      advancedSearchEnabled: true,
    });
    await waitFor(() => expect(pendingSignals).toHaveLength(2));

    // The superseded read was cancelled by the newer one, not failed.
    expect(pendingSignals[0].aborted).toBe(true);
    expect(result.current.error).toBeNull();
    expect(result.current.loading).toBe(true);
  });
});

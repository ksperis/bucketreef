import { beforeEach, describe, expect, it, vi } from "vitest";

const clientMock = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
}));

vi.mock("./client", () => ({
  default: clientMock,
}));

vi.mock("./sseApiStream", () => ({
  resolveApiBaseUrl: vi.fn(() => "/api"),
  streamApiResultWithSse: vi.fn(),
}));

import { buildBucketListingRequestBody } from "./bucketListingTransport";
import { listCephAdminBuckets, refreshCephAdminBucketListingCache } from "./cephAdminBuckets";
import { listStorageOpsBuckets, refreshStorageOpsBucketListingCache } from "./storageOps";

const emptyResponse = {
  items: [],
  total: 0,
  page: 1,
  page_size: 25,
  has_next: false,
};

function buildLongAdvancedFilter(size: number) {
  return JSON.stringify({
    match: "all",
    rules: [
      {
        field: "name",
        op: "in",
        value: Array.from({ length: size }, (_, index) => `bucket-${String(index).padStart(4, "0")}`),
      },
    ],
  });
}

describe("bucket listing transport", () => {
  beforeEach(() => {
    clientMock.get.mockReset();
    clientMock.post.mockReset();
    clientMock.get.mockResolvedValue({ data: emptyResponse });
    clientMock.post.mockResolvedValue({ data: emptyResponse });
  });

  it("sends one structured body for a short Ceph Admin listing", async () => {
    await listCephAdminBuckets(7, {
      page: 1,
      page_size: 25,
      advanced_filter: '{"match":"all","rules":[{"field":"name","op":"eq","value":"bucket-a"}]}',
      with_stats: true,
    });

    expect(clientMock.post).toHaveBeenCalledWith(
      "/ceph-admin/endpoints/7/buckets/query",
      expect.objectContaining({
        page: 1,
        page_size: 25,
        advanced_filter: '{"match":"all","rules":[{"field":"name","op":"eq","value":"bucket-a"}]}',
        with_stats: true,
      }),
      expect.any(Object)
    );
    expect(clientMock.get).not.toHaveBeenCalled();
  });

  it("keeps the same structured body for a long multi-rule Ceph Admin filter", async () => {
    const params = {
      page: 2,
      page_size: 50,
      advanced_filter: buildLongAdvancedFilter(600),
      include: ["owner_name", "owner_quota"],
      sort_by: "used_bytes" as const,
      sort_dir: "desc" as const,
      with_stats: false,
    };

    await listCephAdminBuckets(7, params);

    expect(clientMock.post).toHaveBeenCalledWith(
      "/ceph-admin/endpoints/7/buckets/query",
      expect.objectContaining({
        page: 2,
        page_size: 50,
        advanced_filter: params.advanced_filter,
        include: ["owner_name", "owner_quota"],
        sort_by: "used_bytes",
        sort_dir: "desc",
        with_stats: false,
      }),
      expect.any(Object)
    );
    expect(clientMock.get).not.toHaveBeenCalled();
  });

  it("sends one structured body for Storage Ops listings", async () => {
    const params = {
      page: 1,
      page_size: 25,
      advanced_filter: buildLongAdvancedFilter(600),
      with_stats: false,
    };

    await listStorageOpsBuckets(1, params);

    expect(clientMock.post).toHaveBeenCalledWith(
      "/storage-ops/buckets/query",
      expect.objectContaining({
        advanced_filter: params.advanced_filter,
        with_stats: false,
      }),
      expect.any(Object)
    );
    expect(clientMock.get).not.toHaveBeenCalled();
  });

  it("flushes Ceph Admin bucket listing cache via POST", async () => {
    await refreshCephAdminBucketListingCache(7);

    expect(clientMock.post).toHaveBeenCalledWith("/ceph-admin/endpoints/7/buckets/cache/refresh");
    expect(clientMock.get).not.toHaveBeenCalled();
  });

  it("flushes Storage Ops bucket listing cache via POST", async () => {
    await refreshStorageOpsBucketListingCache(1);

    expect(clientMock.post).toHaveBeenCalledWith("/storage-ops/buckets/cache/refresh");
    expect(clientMock.get).not.toHaveBeenCalled();
  });

  it("normalizes the shared structured query", () => {
    const body = buildBucketListingRequestBody({
      page: 1,
      filter: "   ",
      advanced_filter: "",
      include: [],
      ui_tag_ids: [3],
      ui_tag_match: "all",
      with_stats: false,
      force_refresh: false,
    });

    expect(body).toMatchObject({
      page: 1,
      ui_tag_ids: [3],
      ui_tag_match: "all",
      with_stats: false,
    });
    expect(body?.filter).toBeUndefined();
    expect(body?.advanced_filter).toBeUndefined();
    expect(body?.include).toBeUndefined();
    expect(body?.force_refresh).toBeUndefined();
  });

  it("carries force_refresh in the structured body", async () => {
    await listStorageOpsBuckets(1, {
      page: 1,
      page_size: 25,
      with_stats: false,
      force_refresh: true,
    });

    expect(clientMock.post).toHaveBeenCalledWith(
      "/storage-ops/buckets/query",
      expect.objectContaining({
        with_stats: false,
        force_refresh: true,
      }),
      expect.any(Object)
    );
  });
});

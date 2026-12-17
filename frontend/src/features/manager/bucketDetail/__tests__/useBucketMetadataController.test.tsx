import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useBucketMetadataController } from "../useBucketMetadataController";

const apiMocks = vi.hoisted(() => ({
  getBucketStats: vi.fn(),
  getCephAdminBucketMetadata: vi.fn(),
  listCephAdminBuckets: vi.fn(),
}));

vi.mock("../../../../api/bucketDetails", () => ({
  managerBucketDetails: {
    getBucketStats: (...args: unknown[]) => apiMocks.getBucketStats(...args),
  },
}));

vi.mock("../../../../api/cephAdminBuckets", () => ({
  listCephAdminBuckets: (...args: unknown[]) =>
    apiMocks.listCephAdminBuckets(...args),
}));

vi.mock("../../../../api/cephAdminBucketDetails", () => ({
  getCephAdminBucketMetadata: (...args: unknown[]) => apiMocks.getCephAdminBucketMetadata(...args),
}));

function renderMetadata(
  overrides: Partial<Parameters<typeof useBucketMetadataController>[0]> = {},
) {
  return renderHook(() =>
    useBucketMetadataController({
      contextId: "acc-1",
      bucketName: "reports",
      cephAdmin: false,
      enabled: true,
      endpointId: null,
      withStats: true,
      ...overrides,
    }),
  );
}

describe("useBucketMetadataController", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    apiMocks.getCephAdminBucketMetadata.mockResolvedValue({ creation_date: null });
  });

  it("loads one Manager bucket through the dedicated stats endpoint", async () => {
    apiMocks.getBucketStats.mockResolvedValue({
      name: "reports",
      object_count: 12,
      used_bytes: 4096,
    });
    const { result } = renderMetadata();

    await act(async () => result.current.refresh());

    expect(apiMocks.getBucketStats).toHaveBeenCalledWith(
      "acc-1",
      "reports",
      { with_stats: true },
    );
    expect(result.current.bucket).toMatchObject({
      name: "reports",
      object_count: 12,
      used_bytes: 4096,
    });
    expect(result.current.error).toBeNull();
  });

  it("loads and normalizes Ceph Admin bucket metadata", async () => {
    apiMocks.getCephAdminBucketMetadata.mockResolvedValue({ creation_date: "2026-11-05T14:44:20Z" });
    apiMocks.listCephAdminBuckets.mockResolvedValue({
      items: [
        {
          name: "reports",
          tenant: "tenant_a",
          object_count: null,
          used_bytes: null,
        },
      ],
    });
    const { result } = renderMetadata({ cephAdmin: true, cephAdminTenant: "tenant_a", endpointId: 7 });

    await act(async () => result.current.refresh());

    expect(apiMocks.listCephAdminBuckets).toHaveBeenCalledWith(7, {
      filter: "reports",
      include: ["owner_quota", "owner_quota_usage"],
      page: 1,
      page_size: 50,
      with_stats: true,
    });
    expect(apiMocks.getCephAdminBucketMetadata).toHaveBeenCalledWith(7, "reports", "tenant_a");
    expect(result.current.bucket).toEqual({
      name: "reports",
      tenant: "tenant_a",
      creation_date: "2026-11-05T14:44:20Z",
      object_count: undefined,
      used_bytes: undefined,
    });
  });

  it("keeps Ceph Admin inventory data when the creation date lookup fails", async () => {
    apiMocks.getCephAdminBucketMetadata.mockRejectedValueOnce(new Error("Metadata unavailable"));
    apiMocks.listCephAdminBuckets.mockResolvedValue({ items: [{ name: "reports", owner: "rgw-user" }] });
    const { result } = renderMetadata({ cephAdmin: true, endpointId: 7 });

    await act(async () => result.current.refresh());

    expect(result.current.bucket).toMatchObject({ name: "reports", owner: "rgw-user" });
    expect(result.current.bucket?.creation_date).toBeUndefined();
    expect(result.current.error).toBeNull();
  });

  it("reports failures without discarding current same-context metadata", async () => {
    apiMocks.getBucketStats
      .mockResolvedValueOnce({ name: "reports", object_count: 12 })
      .mockRejectedValueOnce(new Error("metadata failed"));
    const { result } = renderMetadata();

    await act(async () => result.current.refresh());
    await act(async () => result.current.refresh());

    expect(result.current.bucket).toEqual({
      name: "reports",
      object_count: 12,
    });
    expect(result.current.error).toBe("metadata failed");
  });

  it("ignores metadata returned for a previous account context", async () => {
    let resolveOldBucket!: (value: { name: string }) => void;
    const oldBucket = new Promise<{ name: string }>((resolve) => {
      resolveOldBucket = resolve;
    });
    apiMocks.getBucketStats
      .mockReturnValueOnce(oldBucket)
      .mockResolvedValueOnce({ name: "new-bucket" });
    const initial = { contextId: "acc-1", bucketName: "old-bucket" };
    const { result, rerender } = renderHook(
      (props: typeof initial) =>
        useBucketMetadataController({
          ...props,
          cephAdmin: false,
          enabled: true,
          endpointId: null,
          withStats: true,
        }),
      { initialProps: initial },
    );

    let pendingOldLoad!: Promise<void>;
    act(() => {
      pendingOldLoad = result.current.refresh();
    });
    rerender({ contextId: "acc-2", bucketName: "new-bucket" });
    await act(async () => result.current.refresh());

    await act(async () => {
      resolveOldBucket({ name: "old-bucket" });
      await pendingOldLoad;
    });

    expect(result.current.bucket).toEqual({ name: "new-bucket" });
    expect(result.current.loading).toBe(false);
  });

  it("does not access APIs without an enabled bucket context", async () => {
    const disabled = renderMetadata({ enabled: false });
    const missingEndpoint = renderMetadata({
      cephAdmin: true,
      endpointId: null,
    });

    await act(async () => disabled.result.current.refresh());
    await act(async () => missingEndpoint.result.current.refresh());

    expect(apiMocks.getBucketStats).not.toHaveBeenCalled();
    expect(apiMocks.listCephAdminBuckets).not.toHaveBeenCalled();
    expect(disabled.result.current.bucket).toBeNull();
    expect(missingEndpoint.result.current.bucket).toBeNull();
  });
});

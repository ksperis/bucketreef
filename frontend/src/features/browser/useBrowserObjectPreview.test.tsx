import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  OBJECT_PREVIEW_MAX_BYTES,
  OBJECT_PREVIEW_TEXT_MAX_BYTES,
  type ObjectPreviewLoadResult,
} from "../shared/ObjectPreview";
import { useBrowserObjectPreview } from "./useBrowserObjectPreview";

const apiMocks = vi.hoisted(() => ({
  fetchObjectMetadata: vi.fn(),
  proxyDownloadBounded: vi.fn(),
}));

vi.mock("../../api/browserObjects", async () => {
  const actual =
    await vi.importActual<typeof import("../../api/browserObjects")>(
      "../../api/browserObjects",
    );
  return {
    ...actual,
    fetchObjectMetadata: (...args: unknown[]) =>
      apiMocks.fetchObjectMetadata(...args),
  };
});

vi.mock("../../api/browserTransfers", () => ({
  proxyDownloadBounded: (...args: unknown[]) =>
    apiMocks.proxyDownloadBounded(...args),
}));

const baseOptions = {
  contextId: "acc-1",
  bucketName: "bucket-a",
  metadataLoaded: false,
  objectKey: "docs/report.txt",
  objectName: "report.txt",
  presignObjectRequest: vi.fn(),
  useProxyTransfers: false,
} as const;

describe("useBrowserObjectPreview", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("loads proxy previews with the current encryption and workspace context", async () => {
    const blob = new Blob(["preview"], { type: "text/plain" });
    apiMocks.proxyDownloadBounded.mockResolvedValue(blob);
    const { result } = renderHook(() =>
      useBrowserObjectPreview({
        ...baseOptions,
        requestOptions: { workspaceSurface: "manager" },
        sseCustomerKeyBase64: "customer-key",
        useProxyTransfers: true,
      }),
    );
    const controller = new AbortController();

    await act(async () => {
      await expect(
        result.current.loadBlob(controller.signal, OBJECT_PREVIEW_TEXT_MAX_BYTES),
      ).resolves.toEqual({ blob, contentType: "text/plain" });
    });
    expect(apiMocks.proxyDownloadBounded).toHaveBeenCalledWith(
      "acc-1",
      "bucket-a",
      "docs/report.txt",
      OBJECT_PREVIEW_TEXT_MAX_BYTES,
      controller.signal,
      "customer-key",
      { workspaceSurface: "manager" },
    );
    expect(baseOptions.presignObjectRequest).not.toHaveBeenCalled();
  });

  it("loads a direct preview through an inline signed URL with a ranged bounded read", async () => {
    const presignObjectRequest = vi.fn().mockResolvedValue({
      url: "https://objects.example.test/report.txt",
      method: "GET",
      expires_in: 900,
      headers: { "x-preview": "value" },
    });
    const fetchMock = vi.fn().mockResolvedValue(
      new Response("preview", { headers: { "content-type": "image/png" } }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const { result } = renderHook(() =>
      useBrowserObjectPreview({ ...baseOptions, presignObjectRequest }),
    );
    const controller = new AbortController();

    let loaded: ObjectPreviewLoadResult | undefined;
    await act(async () => {
      loaded = await result.current.loadBlob(controller.signal, OBJECT_PREVIEW_MAX_BYTES);
    });
    expect(presignObjectRequest).toHaveBeenCalledWith("bucket-a", {
      key: "docs/report.txt",
      operation: "get_object",
      expires_in: 900,
      response_content_disposition: expect.stringContaining("inline;"),
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "https://objects.example.test/report.txt",
      {
        headers: { "x-preview": "value", Range: `bytes=0-${OBJECT_PREVIEW_MAX_BYTES}` },
        signal: controller.signal,
      },
    );
    expect(loaded?.contentType).toBe("image/png");
    expect(await loaded?.blob.text()).toBe("preview");

    fetchMock.mockResolvedValueOnce(new Response("denied", { status: 403 }));
    await act(async () => {
      await expect(
        result.current.loadBlob(controller.signal, OBJECT_PREVIEW_MAX_BYTES),
      ).rejects.toThrow("Preview download failed.");
    });
  });

  it("uses loaded content type metadata without another API request", async () => {
    const { result } = renderHook(() =>
      useBrowserObjectPreview({
        ...baseOptions,
        metadataContentType: "application/pdf",
        metadataLoaded: true,
      }),
    );

    await act(async () => {
      await expect(
        result.current.resolveContentType(new AbortController().signal),
      ).resolves.toBe("application/pdf");
    });
    expect(apiMocks.fetchObjectMetadata).not.toHaveBeenCalled();
  });

  it("resolves missing metadata and suppresses only non-abort failures", async () => {
    apiMocks.fetchObjectMetadata
      .mockResolvedValueOnce({ content_type: "text/csv" })
      .mockRejectedValueOnce(new Error("metadata unavailable"))
      .mockRejectedValueOnce(new Error("request aborted"));
    const { result } = renderHook(() =>
      useBrowserObjectPreview({ ...baseOptions }),
    );

    await act(async () => {
      await expect(
        result.current.resolveContentType(new AbortController().signal),
      ).resolves.toBe("text/csv");
      await expect(
        result.current.resolveContentType(new AbortController().signal),
      ).resolves.toBeNull();
    });

    const abortedController = new AbortController();
    abortedController.abort();
    await act(async () => {
      await expect(
        result.current.resolveContentType(abortedController.signal),
      ).rejects.toThrow("request aborted");
    });
    expect(apiMocks.fetchObjectMetadata).toHaveBeenNthCalledWith(
      1,
      "acc-1",
      "bucket-a",
      "docs/report.txt",
      null,
      undefined,
      expect.any(AbortSignal),
      undefined,
    );
  });
});

vi.mock("./browserDirectTransfer", async () => {
  const actual = await vi.importActual<typeof import("./browserDirectTransfer")>("./browserDirectTransfer");
  return { ...actual, createBrowserDirectFetch: () => (url: string, init?: RequestInit) => fetch(url, init) };
});

import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  downloadBrowserTransferBlob,
  downloadBrowserTransferStream,
  uploadBrowserTransferBlob,
} from "./browserObjectTransferTransport";
import {
  clearExecutionDestinationState,
  setExecutionDestinationForContext,
} from "../../api/executionDestinationState";

const apiMocks = vi.hoisted(() => ({
  presignObject: vi.fn(),
  proxyDownload: vi.fn(),
  proxyUpload: vi.fn(),
}));

vi.mock("../../api/browserTransfers", async () => {
  const actual = await vi.importActual<typeof import("../../api/browserTransfers")>(
    "../../api/browserTransfers",
  );
  return {
    ...actual,
    presignObject: (...args: unknown[]) => apiMocks.presignObject(...args),
    proxyDownload: (...args: unknown[]) => apiMocks.proxyDownload(...args),
    proxyUpload: (...args: unknown[]) => apiMocks.proxyUpload(...args),
  };
});

const fetchMock = vi.fn();

describe("browser object transfer transport", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    clearExecutionDestinationState();
    vi.stubGlobal("fetch", fetchMock);
    apiMocks.proxyUpload.mockResolvedValue(undefined);
  });

  it("downloads direct blobs through the context presigner", async () => {
    const signal = new AbortController().signal;
    const directPresign = vi.fn().mockResolvedValue({
      url: "https://download.test/report.csv",
      method: "GET",
      expires_in: 900,
      headers: { "X-Signed": "yes" },
    });
    fetchMock.mockResolvedValue(new Response("content", { status: 200 }));

    const blob = await downloadBrowserTransferBlob({
      selector: "acc-1",
      bucket: "reports",
      key: "monthly.csv",
      mode: "direct",
      signal,
      directPresign,
    });

    expect(directPresign).toHaveBeenCalledWith({
      key: "monthly.csv",
      operation: "get_object",
      expires_in: 900,
    });
    expect(apiMocks.presignObject).not.toHaveBeenCalled();
    expect(fetchMock).toHaveBeenCalledWith(
      "https://download.test/report.csv",
      { headers: { "X-Signed": "yes" }, signal },
    );
    expect(blob.size).toBe(7);
  });

  it("delegates proxy blob downloads with the complete execution context", async () => {
    const signal = new AbortController().signal;
    const expected = new Blob(["proxy"]);
    apiMocks.proxyDownload.mockResolvedValue(expected);

    const blob = await downloadBrowserTransferBlob({
      selector: "acc-2",
      bucket: "archives",
      key: "backup.tar",
      mode: "proxy",
      signal,
      sseCustomerKeyBase64: "secret",
      options: { workspaceSurface: "manager" },
    });

    expect(blob).toBe(expected);
    expect(apiMocks.proxyDownload).toHaveBeenCalledWith(
      "acc-2",
      "archives",
      "backup.tar",
      signal,
      "secret",
      { workspaceSurface: "manager" },
      undefined,
    );
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("streams proxy downloads through an authenticated Browser request", async () => {
    const signal = new AbortController().signal;
    fetchMock.mockResolvedValue(new Response("stream", { status: 200 }));
    setExecutionDestinationForContext("acc-3", 44);

    const stream = await downloadBrowserTransferStream({
      selector: "acc-3",
      bucket: "bucket name",
      key: "folder/report.csv",
      mode: "proxy",
      signal,
      options: { workspaceSurface: "manager" },
    });

    const [url, request] = fetchMock.mock.calls[0] as [
      string,
      RequestInit,
    ];
    const parsedUrl = new URL(url);
    expect(parsedUrl.pathname).toBe("/api/browser/buckets/bucket%20name/download");
    expect(parsedUrl.searchParams.get("key")).toBe("folder/report.csv");
    expect(parsedUrl.searchParams.get("context_id")).toBe("acc-3");
    expect(parsedUrl.searchParams.get("execution_endpoint_id")).toBe("44");
    expect(request.credentials).toBe("include");
    expect(request.signal).toBe(signal);
    expect(new Headers(request.headers).get("X-S3-Workspace")).toBe("manager-browser");
    expect(stream).toBeInstanceOf(ReadableStream);
  });

  it("refreshes the session before retrying a proxy stream download", async () => {
    fetchMock
      .mockResolvedValueOnce(new Response("", { status: 401 }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
      .mockResolvedValueOnce(new Response("stream", { status: 200 }));

    const stream = await downloadBrowserTransferStream({
      selector: "acc-7",
      bucket: "reports",
      key: "monthly.csv",
      mode: "proxy",
      options: { workspaceSurface: "manager" },
    });

    expect(fetchMock).toHaveBeenCalledTimes(3);
    const [initialUrl, initialRequest] = fetchMock.mock.calls[0] as [string, RequestInit];
    const [refreshUrl, refreshRequest] = fetchMock.mock.calls[1] as [string, RequestInit];
    const [retryUrl, retryRequest] = fetchMock.mock.calls[2] as [string, RequestInit];
    expect(new URL(initialUrl).pathname).toBe("/api/browser/buckets/reports/download");
    expect(new URL(refreshUrl).pathname).toBe("/api/auth/refresh");
    expect(new URL(retryUrl).pathname).toBe("/api/browser/buckets/reports/download");
    expect(initialRequest.credentials).toBe("include");
    expect(retryRequest.credentials).toBe("include");
    expect(new Headers(initialRequest.headers).get("X-S3-Workspace")).toBe("manager-browser");
    expect(new Headers(retryRequest.headers).get("X-S3-Workspace")).toBe("manager-browser");
    expect(refreshRequest.method).toBe("POST");
    expect(stream).toBeInstanceOf(ReadableStream);
  });

  it("uses the account presigner for direct cross-context streams", async () => {
    apiMocks.presignObject.mockResolvedValue({
      url: "https://download.test/stream",
      method: "GET",
      expires_in: 900,
      headers: { "X-Signed": "yes" },
    });
    fetchMock.mockResolvedValue(new Response("stream", { status: 200 }));

    const stream = await downloadBrowserTransferStream({
      selector: "acc-5",
      bucket: "source",
      key: "large.bin",
      mode: "direct",
      sseCustomerKeyBase64: "secret",
      options: { workspaceSurface: "portal" },
    });

    expect(apiMocks.presignObject).toHaveBeenCalledWith(
      "acc-5",
      "source",
      {
        key: "large.bin",
        operation: "get_object",
        expires_in: 900,
      },
      "secret",
      { workspaceSurface: "portal" },
    );
    expect(fetchMock).toHaveBeenCalledWith(
      "https://download.test/stream",
      { headers: { "X-Signed": "yes" }, signal: undefined },
    );
    expect(stream).toBeInstanceOf(ReadableStream);
  });

  it("uploads direct blobs with an explicit PUT object contract", async () => {
    const blob = new Blob(["payload"], { type: "text/plain" });
    const signal = new AbortController().signal;
    apiMocks.presignObject.mockResolvedValue({
      url: "https://upload.test/object",
      method: "PUT",
      expires_in: 1800,
      headers: { "X-Signed": "yes" },
    });
    fetchMock.mockResolvedValue(new Response(null, { status: 200 }));

    await uploadBrowserTransferBlob({
      selector: "acc-4",
      bucket: "target",
      key: "copied.txt",
      mode: "direct",
      blob,
      contentType: "text/plain",
      signal,
      sseCustomerKeyBase64: "secret",
      options: { workspaceSurface: "portal" },
    });

    expect(apiMocks.presignObject).toHaveBeenCalledWith(
      "acc-4",
      "target",
      {
        key: "copied.txt",
        operation: "put_object",
        content_type: "text/plain",
        expires_in: 1800,
      },
      "secret",
      { workspaceSurface: "portal" },
    );
    expect(fetchMock).toHaveBeenCalledWith("https://upload.test/object", {
      method: "PUT",
      headers: { "X-Signed": "yes", "Content-Type": "text/plain" },
      body: blob,
      signal,
    });
  });

  it("delegates proxy blob uploads with a stable fallback filename", async () => {
    const blob = new Blob(["payload"]);

    await uploadBrowserTransferBlob({
      selector: "acc-6",
      bucket: "target",
      key: "folder/",
      mode: "proxy",
      blob,
      options: { workspaceSurface: "manager" },
    });

    expect(apiMocks.proxyUpload).toHaveBeenCalledWith(
      "acc-6",
      "target",
      "folder/",
      blob,
      undefined,
      undefined,
      undefined,
      "upload.bin",
      { workspaceSurface: "manager" },
    );
    expect(apiMocks.presignObject).not.toHaveBeenCalled();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

vi.mock("./browserDirectTransfer", async () => {
  const actual = await vi.importActual<typeof import("./browserDirectTransfer")>("./browserDirectTransfer");
  return { ...actual, createBrowserDirectFetch: () => (url: string, init?: RequestInit) => fetch(url, init) };
});

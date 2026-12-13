/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { buildApiRequestUrl } from "./client";
import { buildJsonPostRequestInit, openSseStream } from "./sseApiStream";

afterEach(() => {
  document.cookie = "csrf_token=; Max-Age=0; path=/";
  vi.restoreAllMocks();
});

describe("buildApiRequestUrl for SSE endpoints", () => {
  it("builds API stream URLs with query parameters", () => {
    const url = new URL(buildApiRequestUrl("/manager/jobs/stream", {
      context_id: "conn-7",
      limit: 25,
      skipped: undefined,
    }));

    expect(url.pathname).toBe("/api/manager/jobs/stream");
    expect(url.searchParams.get("context_id")).toBe("conn-7");
    expect(url.searchParams.get("limit")).toBe("25");
    expect(url.searchParams.has("skipped")).toBe(false);
  });

  it("preserves URLSearchParams encoding", () => {
    const params = new URLSearchParams({ search: "a b", tenant: "acme/dev" });
    const url = new URL(buildApiRequestUrl("/ceph-admin/users/stream", params));

    expect(url.pathname).toBe("/api/ceph-admin/users/stream");
    expect(url.search).toBe("?search=a+b&tenant=acme%2Fdev");
  });
});

describe("openSseStream", () => {
  it("preserves the request body and abort signal while adding authenticated SSE headers", async () => {
    document.cookie = "csrf_token=csrf-value; path=/";
    const controller = new AbortController();
    const body = new ReadableStream<Uint8Array>({
      start(streamController) {
        streamController.close();
      },
    });
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(body, {
      status: 200,
      headers: { "Content-Type": "text/event-stream" },
    }));

    await openSseStream({
      url: buildApiRequestUrl("/manager/jobs/stream"),
      signal: controller.signal,
      streamFailedLabel: "Job stream failed",
      requestInit: buildJsonPostRequestInit({ job_id: "job-1" }),
    });

    const [requestUrl, requestInit] = fetchMock.mock.calls[0];
    const headers = new Headers(requestInit?.headers);
    expect(String(requestUrl)).toContain("/api/manager/jobs/stream");
    expect(requestInit?.method).toBe("POST");
    expect(requestInit?.credentials).toBe("include");
    expect(requestInit?.signal).toBe(controller.signal);
    expect(requestInit?.body).toBe(JSON.stringify({ job_id: "job-1" }));
    expect(headers.get("Accept")).toBe("text/event-stream");
    expect(headers.get("Content-Type")).toBe("application/json");
    expect(headers.get("X-CSRF-Token")).toBe("csrf-value");
  });
});

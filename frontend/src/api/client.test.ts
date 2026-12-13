/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import client, {
  API_REQUEST_TIMEOUT_MS,
  AUTH_REFRESH_TIMEOUT_MS,
  buildApiRequestUrl,
  buildApiRequestHeaders,
  buildApiFetchHeaders,
  buildApiUrl,
  INTERACTIVE_REQUEST_TIMEOUT_MS,
  timeoutForRequestProfile,
} from "./client";
import { CLIENT_STORAGE_KEYS } from "../utils/clientStorage";
import { readStoredUser, setSessionUserCache } from "../utils/workspaces";
import { openSseStream } from "./sseApiStream";
import {
  clearExecutionDestinationState,
  setExecutionDestinationForContext,
} from "./executionDestinationState";

beforeEach(() => {
  localStorage.clear();
  clearExecutionDestinationState();
  setSessionUserCache(null);
  document.cookie = "csrf_token=; Max-Age=0; path=/";
  vi.restoreAllMocks();
});

describe("API request profiles", () => {
  it("keeps business requests unbounded and explicit profiles stable", () => {
    expect(API_REQUEST_TIMEOUT_MS).toBe(0);
    expect(client.defaults.timeout).toBe(0);
    expect(timeoutForRequestProfile("interactive")).toBe(15_000);
    expect(timeoutForRequestProfile("long_running")).toBe(0);
    expect(AUTH_REFRESH_TIMEOUT_MS).toBe(8_000);
    expect(INTERACTIVE_REQUEST_TIMEOUT_MS).toBe(15_000);
  });

  it("uses cookies and CSRF without permitting a browser Bearer header", async () => {
    document.cookie = "csrf_token=csrf-value; path=/";
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    await client.post("/users/me", { display_name: "Updated" }, {
      headers: { Authorization: "Bearer forbidden-ui-token" },
    });

    const [, init] = fetchMock.mock.calls[0];
    const headers = new Headers(init?.headers);
    expect(init?.credentials).toBe("include");
    expect(headers.get("X-CSRF-Token")).toBe("csrf-value");
    expect(headers.has("Authorization")).toBe(false);
  });

  it("adds CSRF only to unsafe methods", () => {
    document.cookie = "csrf_token=csrf-value; path=/";
    expect(buildApiRequestHeaders("GET").has("X-CSRF-Token")).toBe(false);
    expect(buildApiRequestHeaders("POST").get("X-CSRF-Token")).toBe("csrf-value");
  });

  it("builds authenticated fetch requests from the shared API contract", () => {
    setSessionUserCache({ authType: "s3_session" });
    localStorage.setItem(
      CLIENT_STORAGE_KEYS.s3SessionEndpoint,
      "https://s3.example.test",
    );

    expect(buildApiFetchHeaders({ "X-Request-Scope": "browser" })).toEqual({
      "X-Request-Scope": "browser",
      "X-S3-Endpoint": "https://s3.example.test",
    });
    const url = new URL(buildApiUrl("/browser/buckets/data/download", { key: "a/b", empty: null }));
    expect(url.pathname).toBe("/api/browser/buckets/data/download");
    expect(url.searchParams.get("key")).toBe("a/b");
    expect(url.searchParams.has("empty")).toBe(false);
  });

  it("injects the selected execution endpoint for Manager and standalone Browser requests with a context", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    setExecutionDestinationForContext("account-1", 42);

    window.history.replaceState({}, "", "/manager/browser");
    await client.get("/browser/buckets", { params: { context_id: "account-1" } });
    let url = new URL(String(fetchMock.mock.calls.at(-1)?.[0]));
    expect(url.searchParams.get("execution_endpoint_id")).toBe("42");

    await client.get("/manager/context", {
      params: { context_id: "account-1", execution_endpoint_id: 77 },
    });
    url = new URL(String(fetchMock.mock.calls.at(-1)?.[0]));
    expect(url.searchParams.get("execution_endpoint_id")).toBe("77");

    window.history.replaceState({}, "", "/browser");
    await client.get("/browser/buckets", { params: { context_id: "account-1" } });
    url = new URL(String(fetchMock.mock.calls.at(-1)?.[0]));
    expect(url.searchParams.get("execution_endpoint_id")).toBe("42");

    window.history.replaceState({}, "", "/portal");
    await client.get("/browser/buckets", { params: { context_id: "account-1" } });
    url = new URL(String(fetchMock.mock.calls.at(-1)?.[0]));
    expect(url.searchParams.has("execution_endpoint_id")).toBe(false);
  });
});


describe("session refresh failures", () => {
  it("preserves the session and original request when refresh is temporarily unavailable", async () => {
    setSessionUserCache({ id: 42, email: "reader@example.test", authType: "password" });
    const fetchMock = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response("", { status: 401 }))
      .mockResolvedValueOnce(new Response("", { status: 503 }));
    await expect(client.get("/users/me")).rejects.toMatchObject({ response: { status: 503 } });
    expect(readStoredUser()?.id).toBe(42);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
  it("clears authentication after refresh explicitly denies the session", async () => {
    window.history.replaceState({}, "", "/login");
    setSessionUserCache({ id: 42, authType: "password" });
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response("", { status: 401 }))
      .mockResolvedValueOnce(new Response("", { status: 401 }));
    await expect(client.get("/users/me")).rejects.toMatchObject({ response: { status: 401 } });
    expect(readStoredUser()).toBeNull();
  });
  it("does not retain an invalid session when the retried request is still unauthorized", async () => {
    window.history.replaceState({}, "", "/login");
    setSessionUserCache({ id: 42, authType: "password" });
    const fetchMock = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response("", { status: 401 }))
      .mockResolvedValueOnce(new Response("", { status: 200 }))
      .mockResolvedValueOnce(new Response("", { status: 401 }));
    await expect(client.get("/users/me")).rejects.toMatchObject({ response: { status: 401 } });
    expect(readStoredUser()).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("coordinates one cookie refresh across HTTP and SSE requests", async () => {
    setSessionUserCache({ id: 42, email: "reader@example.test", authType: "password" });

    const originalLocks = Object.getOwnPropertyDescriptor(navigator, "locks");
    let lockTail = Promise.resolve();
    Object.defineProperty(navigator, "locks", {
      configurable: true,
      value: {
        request: async <T>(
          _name: string,
          _options: { mode: "exclusive" },
          callback: () => Promise<T>,
        ): Promise<T> => {
          const previous = lockTail;
          let release = () => {};
          lockTail = new Promise<void>((resolve) => {
            release = resolve;
          });
          await previous;
          try {
            return await callback();
          } finally {
            release();
          }
        },
      },
    });

    const pendingInitial: Array<(response: Response) => void> = [];
    const requestCounts = new Map<string, number>();
    let refreshCount = 0;
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.includes("/auth/refresh")) {
        refreshCount += 1;
        return Promise.resolve(new Response(null, { status: 204 }));
      }

      const requestCount = requestCounts.get(url) ?? 0;
      requestCounts.set(url, requestCount + 1);
      if (requestCount === 0) {
        return new Promise<Response>((resolve) => {
          pendingInitial.push(resolve);
          if (pendingInitial.length === 2) {
            pendingInitial.forEach((resolveInitial) => resolveInitial(new Response("", { status: 401 })));
          }
        });
      }

      if (url.includes("/manager/jobs/stream")) {
        const body = new ReadableStream<Uint8Array>({
          start(controller) {
            controller.close();
          },
        });
        return Promise.resolve(new Response(body, {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        }));
      }

      return Promise.resolve(new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }));
    });

    const controller = new AbortController();
    try {
      await Promise.all([
        client.get("/users/me"),
        openSseStream({
          url: buildApiRequestUrl("/manager/jobs/stream"),
          signal: controller.signal,
          streamFailedLabel: "Job stream failed",
        }),
      ]);
    } finally {
      if (originalLocks) Object.defineProperty(navigator, "locks", originalLocks);
      else Reflect.deleteProperty(navigator, "locks");
    }

    expect(refreshCount).toBe(1);
    expect(fetchMock).toHaveBeenCalledTimes(5);
    expect(readStoredUser()?.id).toBe(42);

    const streamCalls = fetchMock.mock.calls.filter(([input]) => String(input).includes("/manager/jobs/stream"));
    expect(streamCalls).toHaveLength(2);
    const retryInit = streamCalls[1][1];
    expect(retryInit?.signal).toBe(controller.signal);
    expect(retryInit?.credentials).toBe("include");
    expect(new Headers(retryInit?.headers).get("Accept")).toBe("text/event-stream");
  });
});

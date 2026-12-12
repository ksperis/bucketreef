import type { Page, Request, Route } from "@playwright/test";
import { afterEach, describe, expect, it, vi } from "vitest";

import { buildBaseRules } from "./fixtures/base";
import { adminUser, portalUser, storageUser, superAdminUser } from "./fixtures/users";
import { registerApiMocks } from "./mockApi";

function mockPage() {
  let handler: Parameters<Page["route"]>[1];
  const page = {
    route: vi.fn(async (_pattern: string, callback: typeof handler) => {
      handler = callback;
    }),
  } as unknown as Page;

  const dispatch = async (path: string, method = "GET", body: string | null = null) => {
    const request = {
      url: () => `http://localhost:4173${path}`,
      method: () => method,
      postData: () => body,
    } as Request;
    const fulfill = vi.fn();
    const continueRequest = vi.fn();
    const route = {
      request: () => request,
      fulfill,
      continue: continueRequest,
    } as unknown as Route;
    await handler(route, request);
    return { fulfill, continueRequest };
  };
  return { page, dispatch };
}

describe("documentation API mocks", () => {
  afterEach(() => vi.useRealTimers());

  it("restores the explicit user through a complete, non-expired session response", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2030-02-03T10:00:00Z"));
    const { page, dispatch } = mockPage();
    const registry = await registerApiMocks(page, [], "portal", portalUser);

    const session = await dispatch("/api/auth/session");
    expect(JSON.parse(session.fulfill.mock.calls[0][0].body)).toEqual({
      authenticated: true,
      user: portalUser,
      session: null,
      auth_session: {
        id: "docs-portal",
        principal_type: "user",
        auth_type: "password",
        created_at: "2030-02-03T10:00:00.000Z",
        last_activity_at: "2030-02-03T10:00:00.000Z",
        mfa_verified_at: null,
        ip_address: null,
        user_agent: null,
        revoked_at: null,
        revoke_reason: null,
        current: true,
        user_id: portalUser.id,
        s3_session_id: null,
        idle_expires_at: "2030-02-03T11:00:00.000Z",
        absolute_expires_at: "2030-02-04T10:00:00.000Z",
      },
    });
    const currentUser = await dispatch("/api/users/me");
    expect(JSON.parse(currentUser.fulfill.mock.calls[0][0].body)).toEqual(portalUser);
    expect(() => registry.assertNoUnmatched()).not.toThrow();
  });

  it("does not infer a session from a rule name", async () => {
    const { page, dispatch } = mockPage();
    const registry = await registerApiMocks(page, [
      { id: "current-user", path: /^\/users\/me$/, body: portalUser },
    ], "anonymous");

    const session = await dispatch("/api/auth/session");
    expect(session.fulfill).toHaveBeenCalledWith(expect.objectContaining({ status: 500 }));
    expect(() => registry.assertNoUnmatched()).toThrow("GET /auth/session");
  });

  it("keeps explicit scenario overrides ahead of default session responses", async () => {
    const { page, dispatch } = mockPage();
    const registry = await registerApiMocks(page, [
      { id: "expired-session", path: /^\/auth\/session$/, status: 401, body: { detail: "Session expired" } },
    ], "expired", portalUser);

    const session = await dispatch("/api/auth/session");
    expect(session.fulfill).toHaveBeenCalledWith(expect.objectContaining({ status: 401 }));
    expect(() => registry.assertNoUnmatched()).not.toThrow();
  });

  it("passes Vite API source modules through without treating them as backend calls", async () => {
    const { page, dispatch } = mockPage();
    const registry = await registerApiMocks(page, [], "source-modules");
    const source = await dispatch("/src/api/users.ts");

    expect(source.continueRequest).toHaveBeenCalledOnce();
    expect(source.fulfill).not.toHaveBeenCalled();
    expect(() => registry.assertNoUnmatched()).not.toThrow();
  });

  it("passes the real query, HTTP method, and request body to a matching response callback", async () => {
    const { page, dispatch } = mockPage();
    const registry = await registerApiMocks(page, [{
      id: "echo",
      path: /^\/echo$/,
      method: "POST",
      body: ({ url, method, requestBodyText }) => ({
        key: url.searchParams.get("key"), method, payload: JSON.parse(requestBodyText),
      }),
    }], "echo");
    const response = await dispatch("/api/echo?key=reports%2Fannual+report.csv", "POST", '{"page":2}');

    expect(JSON.parse(response.fulfill.mock.calls[0][0].body)).toEqual({
      key: "reports/annual report.csv", method: "POST", payload: { page: 2 },
    });
    expect(() => registry.assertNoUnmatched()).not.toThrow();
  });

  it.each([
    { user: superAdminUser, manager: ["101", "s3u-901", "conn-701"], browser: [] },
    { user: adminUser, manager: ["101", "s3u-903", "conn-701"], browser: [] },
    { user: storageUser, manager: ["s3u-904", "conn-701"], browser: ["s3u-904"] },
    { user: portalUser, manager: [], browser: [] },
  ])("projects the granted contexts and matching workspace counts for $user.email", async ({ user, manager, browser }) => {
    const { page, dispatch } = mockPage();
    const registry = await registerApiMocks(page, buildBaseRules(), "contexts", user);
    const read = async (path: string) => JSON.parse((await dispatch(`/api${path}`)).fulfill.mock.calls[0][0].body);
    const managerContexts = await read("/me/execution-contexts?workspace=manager");
    const browserContexts = await read("/me/execution-contexts?workspace=browser");
    expect(managerContexts.map((context: { id: string }) => context.id)).toEqual(manager);
    expect(browserContexts.map((context: { id: string }) => context.id)).toEqual(browser);
    expect(browserContexts.every((context: { browser_mode: string }) => context.browser_mode === "personal_key")).toBe(true);
    expect(await read("/me/workspace-access")).toMatchObject({
      manager: { available: manager.length > 0, context_count: manager.length },
      browser: { available: browser.length > 0, context_count: browser.length },
    });
    expect(() => registry.assertNoUnmatched()).not.toThrow();
  });

  it("paginates execution options using the same granted catalog and backend option projection", async () => {
    const { page, dispatch } = mockPage();
    const registry = await registerApiMocks(page, buildBaseRules(), "options", adminUser);
    const read = async (query: string) => JSON.parse((await dispatch(`/api/me/execution-contexts/options?workspace=manager&${query}`)).fulfill.mock.calls[0][0].body);
    expect(await read("exclude_id=101&page_size=1")).toEqual({
      items: [{ kind: "connection", id: "conn-701", display_name: "BlueHarbor Shared Connection", manager_role: null, endpoint_id: 12, endpoint_url: "https://s3-archive.docs.example.com" }],
      total: 2, page: 1, page_size: 1, has_next: true,
    });
    expect(await read("exclude_id=101&page_size=1&page=2")).toMatchObject({
      items: [{ id: "s3u-903" }], total: 2, page: 2, page_size: 1, has_next: false,
    });
    expect(await read("search=%20ARCHIVE%20&manager_account_admin_only=true")).toMatchObject({
      items: [{ id: "conn-701" }], total: 1, has_next: false,
    });
    expect(await read("search=absent")).toMatchObject({ items: [], total: 0, has_next: false });
    expect(() => registry.assertNoUnmatched()).not.toThrow();
  });

  it("returns no body for empty successful responses", async () => {
    const { page, dispatch } = mockPage();
    await registerApiMocks(page, [{ id: "empty", path: /^\/empty$/, body: undefined }], "empty");
    const response = await dispatch("/api/empty");
    expect(response.fulfill).toHaveBeenCalledWith({ status: 204 });
  });
});

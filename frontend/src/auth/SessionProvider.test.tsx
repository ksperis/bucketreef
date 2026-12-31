/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AuthUser, CurrentSessionResponse } from "../api/auth";
import { ApiError } from "../api/client";
import { buildEffectiveUserAccess, buildManagerToolAccess } from "../test/effectiveAccess";
import { getManagerToolAccess, readStoredUser, setSessionUserCache } from "../utils/workspaces";
import { fetchCurrentSession } from "../api/auth";
import { SessionProvider, shouldBootstrapSession, useSession } from "./SessionProvider";
import { SESSION_ENDED_STORAGE_KEY } from "./sessionEvents";

vi.mock("../api/auth", () => ({
  fetchCurrentSession: vi.fn(),
}));

function testUser(id: number, email: string, role: AuthUser["role"]): AuthUser {
  return {
    id,
    email,
    full_name: null,
    picture_url: null,
    avatar: {
      preference: "auto",
      source: "initials",
      url: null,
      initials: email.slice(0, 1).toUpperCase(),
      updated_at: null,
    },
    has_local_password: true,
    is_active: true,
    is_admin: role === "ui_admin" || role === "ui_superadmin",
    role,
    can_access_ceph_admin: false,
    can_access_storage_ops: false,
    can_create_manual_private_connections: false,
    allow_multisite_endpoint_switching: false,
    manager_tool_access: buildManagerToolAccess(),
    browser_advanced_features_enabled: false,
    ui_language: null,
    quota_alerts_enabled: false,
    quota_alerts_global_watch: false,
    ui_preferences: { theme: null, selected_portal_account_id: null },
    account_links: [],
    group_details: [],
    s3_user_links: [],
    s3_connection_details: [],
    openstack_cloud_details: [],
    effective_access: buildEffectiveUserAccess(),
    last_login_at: null,
  };
}

function currentSession(user: AuthUser, id = "test-session"): CurrentSessionResponse {
  return {
    authenticated: true,
    user,
    session: null,
    auth_session: {
      id,
      principal_type: "user",
      auth_type: "password",
      created_at: "2026-09-27T17:00:00Z",
      last_activity_at: "2026-09-27T17:30:00Z",
      idle_expires_at: "2026-09-27T18:00:00Z",
      absolute_expires_at: "2026-09-28T18:00:00Z",
      mfa_verified_at: null,
      ip_address: null,
      user_agent: null,
      revoked_at: null,
      revoke_reason: null,
      current: true,
      user_id: user.id,
      s3_session_id: null,
    },
  };
}

function SessionState() {
  const { loading } = useSession();
  return <span>{loading ? "loading" : "ready"}</span>;
}

function AuthenticationState() {
  const { authenticated, bootstrapError, refresh } = useSession();
  return <><span>{authenticated ? "authenticated" : "signed out"}</span>
    {bootstrapError ? <span>Service unavailable</span> : null}
    <button onClick={() => { void refresh(); }}>Retry session</button></>;
}

function MigrationAccessState() {
  const { authenticated, user } = useSession();
  return <span>{authenticated && getManagerToolAccess(user)?.bucket_migration ? "Migration allowed" : "Migration denied"}</span>;
}

it("updates effective Manager tool rights in the active session when the user cache changes", async () => {
  const initialUser = testUser(42, "manager@example.test", "ui_user");
  vi.mocked(fetchCurrentSession).mockReset().mockResolvedValueOnce(currentSession(initialUser));
  window.history.replaceState({}, "", "/manager/migrations");
  render(<SessionProvider><AuthenticationState /><MigrationAccessState /></SessionProvider>);
  await screen.findByText("authenticated");
  expect(screen.getByText("Migration denied")).toBeInTheDocument();

  act(() => setSessionUserCache({
    ...readStoredUser(),
    effective_access: buildEffectiveUserAccess({ manager_tool_access: { bucket_migration: true } }),
  }));
  expect(screen.getByText("Migration allowed")).toBeInTheDocument();

  act(() => setSessionUserCache({
    ...readStoredUser(),
    effective_access: buildEffectiveUserAccess(),
  }));
  expect(screen.getByText("Migration denied")).toBeInTheDocument();
  expect(fetchCurrentSession).toHaveBeenCalledTimes(1);
});

describe("SessionProvider OIDC bootstrap", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.history.replaceState({}, "", "/");
  });

  it("recognizes only provider callback paths", () => {
    expect(shouldBootstrapSession("/oidc/google/callback")).toBe(false);
    expect(shouldBootstrapSession("/oidc/google/callback/")).toBe(false);
    expect(shouldBootstrapSession("/identity/link/attempt-1")).toBe(false);
    expect(shouldBootstrapSession("/identity/link/attempt-1/")).toBe(false);
    expect(shouldBootstrapSession("/setup/first-admin")).toBe(false);
    expect(shouldBootstrapSession("/accept-invitation")).toBe(false);
    expect(shouldBootstrapSession("/reset-password")).toBe(false);
    expect(shouldBootstrapSession("/reset-password/")).toBe(false);
    expect(shouldBootstrapSession("/oidc/google/start")).toBe(true);
    expect(shouldBootstrapSession("/login")).toBe(true);
  });

  it("does not restore a session before the OIDC code exchange", async () => {
    window.history.replaceState({}, "", "/oidc/google/callback?code=code&state=state");

    render(
      <SessionProvider>
        <SessionState />
      </SessionProvider>,
    );

    await waitFor(() => expect(screen.getByText("ready")).toBeInTheDocument());
    expect(fetchCurrentSession).not.toHaveBeenCalled();
  });

  it("clears the session when another tab broadcasts logout", async () => {
    vi.mocked(fetchCurrentSession).mockResolvedValueOnce(
      currentSession(testUser(1, "admin@example.test", "ui_admin"), "session-1"),
    );

    render(
      <SessionProvider>
        <AuthenticationState />
      </SessionProvider>,
    );

    await waitFor(() => expect(screen.getByText("authenticated")).toBeInTheDocument());
    fireEvent(
      window,
      new StorageEvent("storage", {
        key: SESSION_ENDED_STORAGE_KEY,
        newValue: "1727456400000:0.5",
      }),
    );

    await waitFor(() => expect(screen.getByText("signed out")).toBeInTheDocument());
  });
});


describe("SessionProvider recovery", () => {
  const session = currentSession(testUser(42, "reader@example.test", "ui_user"));
  it("preserves an authenticated session after a temporary outage and retries", async () => {
    vi.mocked(fetchCurrentSession).mockReset().mockResolvedValueOnce(session)
      .mockRejectedValueOnce(new ApiError("Unavailable", { response: { status: 503, data: {}, headers: {} } }))
      .mockResolvedValueOnce(session);
    render(<SessionProvider><AuthenticationState /></SessionProvider>);
    await screen.findByText("authenticated");
    fireEvent.click(screen.getByText("Retry session"));
    await screen.findByText("Service unavailable");
    expect(screen.getByText("authenticated")).toBeInTheDocument();
    expect(readStoredUser()?.id).toBe(42);
    fireEvent.click(screen.getByText("Retry session"));
    await waitFor(() => expect(screen.queryByText("Service unavailable")).not.toBeInTheDocument());
    expect(readStoredUser()?.id).toBe(42);
  });
  it.each([401, 403, 419])("clears a session rejected with %s", async (status) => {
    vi.mocked(fetchCurrentSession).mockReset().mockResolvedValueOnce(session)
      .mockRejectedValueOnce(new ApiError("Denied", { response: { status, data: {}, headers: {} } }));
    render(<SessionProvider><AuthenticationState /></SessionProvider>);
    await screen.findByText("authenticated");
    fireEvent.click(screen.getByText("Retry session"));
    await screen.findByText("signed out");
    expect(readStoredUser()).toBeNull();
    expect(screen.queryByText("Service unavailable")).not.toBeInTheDocument();
  });
});

describe("SessionProvider read generations", () => {
  function deferred<T>() {
    let resolve!: (value: T) => void;
    const promise = new Promise<T>((res) => {
      resolve = res;
    });
    return { promise, resolve };
  }

  it("does not resurrect a session that ended while its read was in flight", async () => {
    vi.mocked(fetchCurrentSession).mockReset();
    const read = deferred<CurrentSessionResponse>();
    vi.mocked(fetchCurrentSession).mockReturnValueOnce(read.promise);
    window.history.replaceState({}, "", "/");

    render(
      <SessionProvider>
        <AuthenticationState />
        <SessionState />
      </SessionProvider>,
    );

    await waitFor(() => expect(screen.getByText("loading")).toBeInTheDocument());
    fireEvent(
      window,
      new StorageEvent("storage", {
        key: SESSION_ENDED_STORAGE_KEY,
        newValue: "1727456400000:0.5",
      }),
    );
    expect(screen.getByText("ready")).toBeInTheDocument();
    expect(readStoredUser()).toBeNull();

    await act(async () => {
      read.resolve(currentSession(testUser(7, "late@example.test", "ui_user"), "session-late"));
    });

    // The superseded read returns neither the session nor the user cache, and
    // its loading flag no longer owns the settled state.
    expect(screen.getByText("signed out")).toBeInTheDocument();
    expect(screen.getByText("ready")).toBeInTheDocument();
    expect(readStoredUser()).toBeNull();
    expect(fetchCurrentSession).toHaveBeenCalledTimes(1);
  });

  it("keeps the newest session when concurrent reads resolve in reverse order", async () => {
    vi.mocked(fetchCurrentSession).mockReset();
    const oldest = deferred<CurrentSessionResponse>();
    const newest = deferred<CurrentSessionResponse>();
    vi.mocked(fetchCurrentSession)
      .mockReturnValueOnce(oldest.promise)
      .mockReturnValueOnce(newest.promise);
    window.history.replaceState({}, "", "/");

    render(
      <SessionProvider>
        <AuthenticationState />
        <SessionState />
      </SessionProvider>,
    );

    await waitFor(() => expect(fetchCurrentSession).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole("button", { name: "Retry session" }));
    await waitFor(() => expect(fetchCurrentSession).toHaveBeenCalledTimes(2));

    await act(async () => {
      newest.resolve(currentSession(testUser(2, "newest@example.test", "ui_user"), "session-newest"));
    });
    await waitFor(() => expect(screen.getByText("authenticated")).toBeInTheDocument());
    expect(readStoredUser()?.id).toBe(2);

    await act(async () => {
      oldest.resolve(currentSession(testUser(1, "oldest@example.test", "ui_admin"), "session-oldest"));
    });

    // The late stale read must not overwrite the newest session state.
    expect(readStoredUser()?.id).toBe(2);
    expect(screen.getByText("authenticated")).toBeInTheDocument();
    expect(screen.getByText("ready")).toBeInTheDocument();
  });
});

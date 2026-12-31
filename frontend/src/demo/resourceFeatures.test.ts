import { describe, expect, it } from "vitest";
import { adminS3Users } from "./adminS3Users";
import { governance } from "./governance";
import { currentUser, type DemoRequest } from "./http";
import { readModels } from "./readModels";
import { createSeed, type DemoState, type Persona } from "./state";

function request(
  state: DemoState,
  persona: Persona,
  path: string,
  method = "GET",
  body: Record<string, unknown> = {},
): DemoRequest {
  const url = new URL(`https://demo.test/api${path}`);
  return { state, persona, user: currentUser(state, persona), url, path: url.pathname.slice(4), method, body, request: new Request(url, { method }) };
}

describe("demo resource feature flags", () => {
  it("disables managed RGW Users and shared connections while retaining private connections", async () => {
    const state = createSeed();
    const expected = { managed_rgw_users_enabled: false, shared_s3_connections_enabled: false, private_s3_connections_enabled: true };
    expect(await readModels(request(state, "admin", "/settings/general"))!.json()).toMatchObject(expected);
    expect((await readModels(request(state, "admin", "/admin/settings"))!.json()).general).toMatchObject(expected);
    const contexts = await readModels(request(state, "manager", "/me/execution-contexts?workspace=manager"))!.json();
    expect(contexts).toEqual(expect.arrayContaining([expect.objectContaining({ kind: "account" })]));
    expect(contexts.every((context: { kind: string; connection_scope: string }) => context.kind !== "s3_user" && context.connection_scope !== "shared")).toBe(true);
    const access = await readModels(request(state, "manager", "/me/workspace-access"))!.json();
    expect(access.manager.context_count).toBe(contexts.length);
    const browserContexts = await readModels(request(state, "browser-user", "/me/execution-contexts?workspace=browser"))!.json();
    expect(browserContexts).toEqual([expect.objectContaining({ id: "conn-303", connection_scope: "private" })]);
    expect(await governance(request(state, "manager", "/connections"))!.json()).toEqual([]);
    expect(await governance(request(state, "browser-user", "/connections"))!.json()).toEqual([expect.objectContaining({ id: 303, is_shared: false })]);
  });
  it("exposes the settings revision header for optimistic concurrency", () => {
    const state = createSeed();
    const response = readModels(request(state, "admin", "/admin/settings"))!;
    expect(response.headers.get("x-app-settings-revision")).toBe("1");
    expect(
      readModels(request(state, "admin", "/admin/settings/defaults"))!.headers.get("x-app-settings-revision"),
    ).toBeNull();
  });
});

describe("demo feature override merge parity", () => {
  const forbidden = expect.objectContaining({ status: 422 });

  it("merges account patches with omission, inheritance and per-type rejection", async () => {
    const state = createSeed();
    const account = state.accounts[0];
    account.feature_overrides = { bucket_quota_management: true, activity_history: false };
    const path = `/admin/accounts/${account.id}`;

    await governance(request(state, "admin", path, "PATCH", {
      feature_overrides: { activity_history: null },
    }));
    expect(account.feature_overrides).toEqual({ bucket_quota_management: true });

    await governance(request(state, "admin", path, "PATCH", {
      feature_overrides: { access_key_metadata: false },
    }));
    expect(account.feature_overrides).toEqual({
      bucket_quota_management: true,
      access_key_metadata: false,
    });

    expect(() => governance(request(state, "admin", path, "PATCH", {
      feature_overrides: { ceph_s3_user_keys: true },
    }))).toThrow(forbidden);
    expect(account.feature_overrides).toEqual({
      bucket_quota_management: true,
      access_key_metadata: false,
    });
  });

  it("merges RGW user patches including the user-only key", async () => {
    const state = createSeed();
    const rgwUser = state.s3Users[0];
    rgwUser.feature_overrides = { activity_history: true };
    const path = `/admin/s3-users/${rgwUser.id}`;

    await adminS3Users(request(state, "admin", path, "PATCH", {
      feature_overrides: { ceph_s3_user_keys: false, activity_history: null },
    }));
    expect(rgwUser.feature_overrides).toEqual({ ceph_s3_user_keys: false });

    expect(() => adminS3Users(request(state, "admin", path, "PATCH", {
      feature_overrides: { not_a_feature_key: true },
    }))).toThrow(forbidden);
    expect(rgwUser.feature_overrides).toEqual({ ceph_s3_user_keys: false });
  });

  it("keeps shared connection overrides limited to activity history", async () => {
    const state = createSeed();
    const connection = state.connections.find(candidate => candidate.is_shared)!;
    connection.feature_overrides = { activity_history: false };
    const path = `/admin/s3-connections/${connection.id}`;

    await governance(request(state, "admin", path, "PATCH", {
      feature_overrides: { activity_history: null },
    }));
    expect(connection.feature_overrides).toEqual({});

    await governance(request(state, "admin", path, "PATCH", {
      feature_overrides: { activity_history: true },
    }));
    expect(connection.feature_overrides).toEqual({ activity_history: true });

    expect(() => governance(request(state, "admin", path, "PATCH", {
      feature_overrides: { rgw_usage_metrics: true },
    }))).toThrow(forbidden);
    expect(connection.feature_overrides).toEqual({ activity_history: true });
  });
});

import { describe, expect, it } from "vitest";
import { governance } from "./governance";
import { currentUser, type DemoRequest } from "./http";
import { readModels } from "./readModels";
import { createSeed, type Persona } from "./state";

function request(state: ReturnType<typeof createSeed>, persona: Persona, path: string): DemoRequest {
  const url = new URL(`https://demo.test/api${path}`);
  return { state, persona, user: currentUser(state, persona), url, path: url.pathname.slice(4), method: "GET", body: {}, request: new Request(url) };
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

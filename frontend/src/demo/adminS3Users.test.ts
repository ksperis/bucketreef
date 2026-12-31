import { describe, expect, it } from "vitest";

import { buildDemoAccessAuditRows } from "./accessAudit";
import { adminS3Users } from "./adminS3Users";
import type { DemoRequest } from "./http";
import { readModels } from "./readModels";
import {
  demoAssignedS3UserCount,
  demoS3UserStats,
  listDemoS3Users,
} from "./s3Users";
import { createSeed, type DemoState } from "./state";
import { demoUserView } from "./userProjection";

function request(
  state: DemoState,
  path: string,
  method = "GET",
  body: Record<string, unknown> = {},
): DemoRequest {
  const url = new URL(`https://demo.invalid/api${path}`);
  return {
    state,
    path: url.pathname.slice(4),
    method,
    body,
    request: new Request(url, { method }),
    url,
    persona: "admin",
    user: state.users[0],
  };
}

async function data(response: Response | undefined) {
  expect(response).toBeDefined();
  return response!.json();
}

describe("demo RGW users", () => {
  it("seeds the six canonical users and representative associations", () => {
    const state = createSeed();
    const users = listDemoS3Users(state);

    expect(users.map(user => user.rgw_user_uid)).toEqual([
      "helios-analytics",
      "helios-backup",
      "northwind-reader",
      "media-editor",
      "analytics-reader",
      "ops-backup",
    ]);
    expect(users.filter(user => user.storage_endpoint_id === state.accounts[0].storage_endpoint_id)).toHaveLength(4);
    expect(users.find(user => user.rgw_user_uid === "helios-analytics")?.user_links).toEqual([
      expect.objectContaining({
        user_full_name: "Sam Martin",
        allow_manager_browser_data_access: false,
      }),
    ]);
    expect(users.find(user => user.rgw_user_uid === "helios-backup")?.group_links).toEqual([
      expect.objectContaining({ group_name: "Engineering" }),
    ]);
    expect(users.find(user => user.rgw_user_uid === "media-editor")?.group_links).toEqual([
      expect.objectContaining({ group_name: "Design", allow_manager_browser_data_access: false }),
    ]);
    expect(users.find(user => user.rgw_user_uid === "ops-backup")?.user_links).toEqual([]);
    expect(users.find(user => user.rgw_user_uid === "ops-backup")?.group_links).toEqual([]);
    expect(demoAssignedS3UserCount(state)).toBe(2);
  });

  it("updates editable fields and synchronizes direct and group associations without changing the RGW UID", async () => {
    const state = createSeed();
    const target = state.s3Users.find(user => user.rgw_user_uid === "helios-analytics")!;
    const originalUid = target.rgw_user_uid;
    const jordan = state.users.find(user => user.full_name === "Jordan Martin")!;
    const research = state.groups.find(group => group.name === "Research")!;

    const response = adminS3Users(request(state, `/admin/s3-users/${target.id}`, "PATCH", {
      name: "Helios Analytics Updated",
      rgw_user_uid: "must-not-change",
      user_links: [{ user_id: jordan.id, manager_access: true, allow_manager_browser_data_access: false }],
      group_links: [{ group_id: research.id, manager_access: true, allow_manager_browser_data_access: true }],
    }));
    const updated = await data(response);

    expect(updated.name).toBe("Helios Analytics Updated");
    expect(updated.rgw_user_uid).toBe(originalUid);
    expect(target.rgw_user_uid).toBe(originalUid);
    expect(updated.user_links).toEqual([
      expect.objectContaining({ user_id: jordan.id, manager_access: true, allow_manager_browser_data_access: false }),
    ]);
    expect(updated.group_links).toEqual([
      expect.objectContaining({ group_id: research.id, manager_access: true, allow_manager_browser_data_access: true }),
    ]);
    expect(state.users.find(user => user.full_name === "Sam Martin")?.s3_user_links)
      .not.toEqual(expect.arrayContaining([expect.objectContaining({ s3_user_id: target.id })]));
    expect(demoUserView(state, jordan).effective_access.s3_user_associations)
      .toContainEqual(expect.objectContaining({
        id: target.id, name: "Helios Analytics Updated", manager_access: true,
      }));
    expect(buildDemoAccessAuditRows(state)).toEqual(expect.arrayContaining([
      expect.objectContaining({
        principal: expect.objectContaining({ id: jordan.id }),
        scope: "rgw_user",
        target: expect.objectContaining({ id: target.id, name: "Helios Analytics Updated" }),
      }),
    ]));
  });

  it("rejects RGW User associations without explicit Manager access", () => {
    for (const associations of [
      { user_links: [{ user_id: 2, allow_manager_browser_data_access: false }] },
      { group_links: [{ group_id: 202, allow_manager_browser_data_access: false }] },
    ]) {
      const state = createSeed();
      expect(() => adminS3Users(request(state, `/admin/s3-users/${state.s3Users[0].id}`, "PATCH", associations)))
        .toThrow("Manager access must be specified");
    }
  });

  it("serves deterministic usage and derived summary counters", async () => {
    const state = createSeed();
    const target = state.s3Users[0];
    const expected = demoS3UserStats(state, target);

    const usage = await data(readModels(request(state, `/admin/stats/s3-user?user_id=${target.id}`)));
    expect(usage).toEqual(expected);

    const summary = await data(readModels(request(state, "/admin/stats/summary")));
    expect(summary.total_s3_users).toBe(6);
    expect(summary.assigned_s3_users).toBe(2);
  });

  it("supports listing, creating, toggling, deleting and rotating demo access keys", async () => {
    const state = createSeed();
    const target = state.s3Users[0];

    const initial = await data(adminS3Users(request(state, `/admin/s3-users/${target.id}/keys`)));
    expect(initial).toHaveLength(1);
    expect(initial[0]).toMatchObject({ is_ui_managed: true, is_active: true });

    const created = await data(adminS3Users(request(state, `/admin/s3-users/${target.id}/keys`, "POST")));
    expect(created.secret_access_key).toMatch(/^DEMO_ONLY_SECRET_/);
    expect(JSON.stringify(target.keys)).not.toContain(created.secret_access_key);

    const disabled = await data(adminS3Users(request(
      state,
      `/admin/s3-users/${target.id}/keys/${created.access_key_id}/status`,
      "PUT",
      { active: false },
    )));
    expect(disabled).toMatchObject({ is_active: false, status: "Inactive" });

    const deleteResponse = adminS3Users(request(
      state,
      `/admin/s3-users/${target.id}/keys/${created.access_key_id}`,
      "DELETE",
    ));
    expect(deleteResponse?.status).toBe(204);
    expect(target.keys.map(key => key.access_key_id)).not.toContain(created.access_key_id);

    const previousInterfaceKey = target.keys.find(key => key.is_ui_managed)!.access_key_id;
    await data(adminS3Users(request(state, `/admin/s3-users/${target.id}/rotate-keys`, "POST")));
    expect(target.keys.find(key => key.is_ui_managed)?.access_key_id).not.toBe(previousInterfaceKey);
  });
});

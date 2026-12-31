import { describe, expect, it } from "vitest";
import { governance } from "./governance";
import { currentUser, type DemoRequest } from "./http";
import { createSeed, demoConnectionUser, settings } from "./state";
import { demoUserView } from "./userProjection";

function request(state: ReturnType<typeof createSeed>, path: string): DemoRequest {
  return {
    state,
    path,
    method: "GET",
    body: {},
    url: new URL(`https://demo.test/api${path}`),
    request: new Request("https://demo.test"),
    persona: "admin",
    user: currentUser(state, "admin"),
  };
}

describe("demo user projection", () => {
  it("disables Bucket Compare globally, including existing direct and group grants", () => {
    const state = createSeed();
    const user = currentUser(state, "manager");
    const projected = demoUserView(state, user);

    expect(user.full_name).toBe("Sam Martin");
    expect(user.manager_tool_access.bucket_compare).toBe(false);
    expect(projected.effective_access.manager_tool_access.bucket_compare).toBe(false);
    expect(state.users[7].manager_tool_access.bucket_compare).toBe(false);
    expect(settings.manager.feature_policies.bucket_compare).toBe("disabled");
    user.manager_tool_access.bucket_compare = true;
    for (const group of state.groups) group.manager_tool_access.bucket_compare = true;
    for (const candidate of state.users) {
      const access = demoUserView(state, candidate).effective_access;
      expect(access.manager_tool_access.bucket_compare).toBe(false);
      expect(access.group_manager_tool_access?.bucket_compare).toBe(false);
    }
  });

  it("projects inherited Manager rights and account provenance from UI groups", () => {
    const state = createSeed();
    const user = state.users[7];
    const designGroup = state.groups.find(group => group.name === "Design");
    expect(designGroup).toBeDefined();
    designGroup!.manager_tool_access = {
      bucket_compare: false,
      bucket_integrity_check: false,
      bucket_migration: false,
      bucket_purge: false,
      feature_rules: true,
    };

    const projected = demoUserView(state, user);

    expect(projected.effective_access.manager_tool_access.feature_rules).toBe(true);
    expect(projected.effective_access.group_manager_tool_access?.feature_rules).toBe(true);
    const inheritedAccount = projected.effective_access.account_links.find(
      link => link.account_id === state.accounts[0].id,
    );
    expect(inheritedAccount).toEqual(expect.objectContaining({
      manager_role: "account_administrator",
      portal_role: null,
    }));
    expect(inheritedAccount).not.toHaveProperty("browser_mode");
    expect(inheritedAccount?.provenance.groups).toEqual([
      expect.objectContaining({
        group_id: designGroup?.id,
        group_name: "Design",
        determines_effective_manager_role: true,
      }),
    ]);
  });

  it("projects current account details from direct grants only", () => {
    const state = createSeed();
    const user = state.users[7];
    const account = state.accounts[0];
    user.account_links = [];
    expect(demoUserView(state, user).account_links).toEqual([]);

    user.account_links = [{
      account_id: account.id,
      manager_role: null,
      portal_role: null,
      allow_manager_browser_data_access: false,
      browser_mode: "account_root",
    }];
    account.name = "Renamed account";
    expect(demoUserView(state, user).account_links).toEqual([{
      ...user.account_links[0],
      name: "Renamed account",
      rgw_account_id: account.rgw_account_id,
    }]);

    user.account_links = [];
    expect(demoUserView(state, user).account_links).toEqual([]);
  });

  it("returns the current resource labels and direct grants for both principal types", async () => {
    const state = createSeed();
    const user = state.users[7];
    const group = state.groups[2];
    const account = state.accounts[0];
    const rgwUser = state.s3Users[0];
    for (const principal of [user, group]) {
      principal.account_links = [{ account_id: account.id, manager_role: null, portal_role: null,
        browser_mode: "account_root", allow_manager_browser_data_access: false }];
      principal.s3_user_links = [{ s3_user_id: rgwUser.id, manager_access: true,
        browser_mode: "personal_key", allow_manager_browser_data_access: false }];
    }
    account.name = "Renamed Account";
    rgwUser.name = "Renamed RGW User";
    for (const path of [`/admin/users/${user.id}`, `/admin/groups/${group.id}`]) {
      const projection = await governance(request(state, path))!.json();
      expect(projection.account_links).toEqual([{ ...user.account_links[0],
        name: account.name, rgw_account_id: account.rgw_account_id }]);
      expect(projection.s3_user_links).toEqual([{ ...user.s3_user_links[0], name: rgwUser.name }]);
      expect(projection).not.toHaveProperty("account_details");
      expect(projection).not.toHaveProperty("s3_user_details");
    }
  });

  it("returns account association metadata after updates with grant-only payloads", async () => {
    const state = createSeed();
    const account = state.accounts[0];
    const group = state.groups[2];
    const user = state.users[7];
    const update = request(state, `/admin/accounts/${account.id}`);
    update.method = "PATCH";
    const grant = {
      manager_role: "account_administrator",
      portal_role: null,
      allow_manager_browser_data_access: false,
    };
    update.body = {
      group_links: [{ group_id: group.id, ...grant }],
      user_links: [{ user_id: user.id, ...grant }],
    };
    const projected = await governance(update)!.json();
    expect(projected.group_links).toEqual([expect.objectContaining({
      group_id: group.id,
      group_name: group.name,
      group_description: group.description,
      group_avatar: group.avatar,
    })]);
    expect(projected.user_links).toEqual([expect.objectContaining({
      user_id: user.id,
      user_email: user.email,
      user_full_name: user.full_name,
      user_avatar: user.avatar,
    })]);
  });

  it("projects persisted browser grants from direct and group links", () => {
    const state = createSeed();
    const user = state.users[5];
    const group = state.groups.find(candidate => candidate.name === "Platform")!;
    const account = state.accounts[0];
    const rgwUser = state.s3Users[0];
    const connection = state.connections.find(candidate => candidate.is_shared)!;

    // Direct Browser-only account grant; the group adds a lower-priority mode.
    user.account_links = [{
      account_id: account.id,
      manager_role: null,
      portal_role: null,
      allow_manager_browser_data_access: false,
      browser_mode: "personal_iam",
    }];
    group.account_links = [{
      account_id: account.id,
      manager_role: null,
      portal_role: null,
      allow_manager_browser_data_access: false,
      browser_mode: "portal",
    }];
    // Direct personal key plus inherited shared key: the highest mode wins.
    user.s3_user_links = [{
      s3_user_id: rgwUser.id,
      manager_access: false,
      browser_mode: "personal_key",
      allow_manager_browser_data_access: false,
    }];
    group.s3_user_links = [{
      s3_user_id: rgwUser.id,
      manager_access: false,
      browser_mode: "shared_key",
      allow_manager_browser_data_access: false,
    }];
    // Browser-only shared connection access.
    connection.user_details = [
      ...connection.user_details.filter(member => member.id !== user.id),
      { ...demoConnectionUser(user), manager_access: false, browser_access: true },
    ];

    const projected = demoUserView(state, user);

    // Effective membership stays empty: no Manager/Portal role was granted.
    expect(projected.effective_access.account_links).toEqual([]);
    // The canonical projections merge both axes per resource ID, keeping the
    // highest-priority mode from the persisted direct and group grants.
    expect(projected.effective_access.account_associations).toEqual([
      {
        account_id: account.id,
        name: account.name,
        manager_role: null,
        portal_role: null,
        allow_manager_browser_data_access: false,
        browser_mode: "personal_iam",
      },
    ]);
    expect(projected.effective_access.s3_user_associations).toEqual([
      {
        id: rgwUser.id,
        name: rgwUser.name,
        manager_access: false,
        allow_manager_browser_data_access: false,
        browser_mode: "shared_key",
      },
    ]);
    expect(projected.effective_access.s3_connection_associations).toContainEqual({
      id: connection.id, name: connection.name, manager_access: false, browser_access: true,
    });
  });

  it("serves canonical user DTOs while keeping the options endpoint summarized", async () => {
    const state = createSeed();
    const listResponse = governance(request(state, "/admin/users"));
    expect(listResponse).toBeDefined();
    const list = await listResponse!.json();
    expect(list.items[0].effective_access).toEqual(expect.objectContaining({
      account_links: expect.any(Array),
      manager_tool_access: expect.any(Object),
    }));

    const detailResponse = governance(request(state, `/admin/users/${state.users[0].id}`));
    expect(detailResponse).toBeDefined();
    expect(await detailResponse!.json()).toHaveProperty("effective_access");

    const optionsResponse = governance(request(state, "/admin/users/options"));
    expect(optionsResponse).toBeDefined();
    const options = await optionsResponse!.json();
    expect(options.items[0]).toEqual(expect.objectContaining({
      id: state.users[0].id,
      email: state.users[0].email,
      role: state.users[0].role,
    }));
    expect(options.items[0]).not.toHaveProperty("effective_access");
    expect(options.items[0]).not.toHaveProperty("account_links");
  });
});

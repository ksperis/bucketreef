import { describe, expect, it } from "vitest";
import { buckets } from "./buckets";
import { governance } from "./governance";
import { currentUser, type DemoRequest } from "./http";
import { revokeAdministratorBrowserGrants, updateAdministratorGrants, updateMemberGrants } from "./persistence";
import { readModels } from "./readModels";
import { createSeed, settings, type Persona } from "./state";

function request(
  state: ReturnType<typeof createSeed>,
  persona: Persona,
  path: string,
): DemoRequest {
  const url = new URL(`https://demo.test/api${path}`);
  return {
    state,
    url,
    path: url.pathname.slice(4),
    method: "GET",
    body: {},
    request: new Request(url),
    persona,
    user: currentUser(state, persona),
  };
}

describe("demo profile workspaces", () => {
  it("keeps Sam Martin's Alpine Analytics Manager access without granting Browser access", async () => {
    const state = createSeed();
    const manager = request(state, "manager", "/manager/buckets?context_id=104");
    expect(manager.user.full_name).toBe("Sam Martin");
    expect(buckets(manager)?.status).toBe(200);
    const standalone = request(state, "manager", "/browser/buckets?context_id=104");
    expect(() => buckets(standalone)).toThrow(expect.objectContaining({ status: 403 }));

    const embedded = request(state, "manager", "/browser/buckets?context_id=104");
    embedded.request = new Request(embedded.url, { headers: { "X-S3-Workspace": "manager-browser" } });
    expect(() => buckets(embedded)).toThrow(expect.objectContaining({ status: 403 }));

    const previous = settings.general.browser_manager_enabled;
    const grant = state.accounts.find(account => account.id === 104)!.user_links.find(link => link.user_id === manager.user.id)!;
    try {
      settings.general.browser_manager_enabled = true;
      expect(() => buckets(embedded)).toThrow(expect.objectContaining({ status: 403 }));
      grant.allow_manager_browser_data_access = true;
      expect(buckets(embedded)?.status).toBe(200);
      settings.general.browser_manager_enabled = false;
      expect(() => buckets(embedded)).toThrow(expect.objectContaining({ status: 403 }));
    } finally {
      settings.general.browser_manager_enabled = previous;
    }
  });
  it.each([
    ["admin", ["admin"], "admin"],
    ["manager", ["manager"], "manager"],
    ["member", ["browser", "portal"], "portal"],
    ["project-manager", ["browser", "portal"], "portal"],
    ["browser-user", ["browser"], "browser"],
    ["ceph-admin", ["admin", "ceph_admin"], "ceph-admin"],
  ] as const)("restricts %s to its workspaces", async (persona, expected, defaultWorkspace) => {
    const state = createSeed();
    const response = readModels(request(state, persona, "/me/workspace-access"));
    const access = await response!.json();
    const available = Object.entries(access)
      .filter(([, value]) => typeof value === "object" && value !== null && "available" in value && value.available)
      .map(([workspace]) => workspace).sort();
    expect(available).toEqual(expected);
    expect(access.default_workspace).toBe(defaultWorkspace);
    const general = await readModels(request(state, persona, "/settings/general"))!.json();
    expect(general.browser_root_enabled).toBe(true);
    if (persona === "manager") expect(general.browser_manager_enabled).toBe(false);
    if (persona === "ceph-admin") expect(general.browser_ceph_admin_enabled).toBe(true);
  });
  it("keeps administrator rights and account grants consistent with Admin", async () => {
    const state = createSeed();
    for (const [persona, id, cephAdmin] of [["admin", 1, false], ["ceph-admin", 5, true]] as const) {
      const user = await governance(request(state, "admin", `/admin/users/${id}`))!.json();
      expect(user.is_admin).toBe(true);
      expect(user.can_access_ceph_admin).toBe(cephAdmin);
      expect(user.account_links).toEqual([]);
      expect(user.s3_user_links).toEqual([]);
      expect(state.accounts.flatMap(account => account.user_links).some(link => link.user_id === id)).toBe(false);
      expect(user.effective_access).toMatchObject({
        can_access_ceph_admin: cephAdmin,
        account_links: [], s3_user_details: [], s3_connection_details: [],
        has_owned_private_connections: false,
      });
      const workspace = await readModels(request(state, persona, "/me/workspace-access"))!.json();
      expect(workspace.admin.available).toBe(true);
      expect(workspace.ceph_admin.available).toBe(cephAdmin);
    }
    const update = request(state, "admin", "/admin/users/1");
    update.method = "PATCH";
    update.body = { can_access_ceph_admin: true, account_links: [{ account_id: 101, manager_role: null, portal_role: "portal_user", allow_manager_browser_data_access: false, browser_mode: "portal" }] };
    governance(update);
    const access = await readModels(request(state, "admin", "/me/workspace-access"))!.json();
    expect(access).toMatchObject({
      admin: { available: true }, ceph_admin: { available: true },
      portal: { available: true }, browser: { available: true },
    });
    update.body = { can_access_ceph_admin: false, account_links: [] };
    governance(update);
    const revoked = await readModels(request(state, "admin", "/me/workspace-access"))!.json();
    expect(revoked).toMatchObject({ ceph_admin: { available: false }, portal: { available: false }, browser: { available: false } });
  });

  it("revokes all saved Browser grants for Alex without changing other personas", async () => {
    const state = createSeed();
    const admin = currentUser(state, "admin");
    expect(admin.full_name).toBe("Alex Martin");
    const update = (path: string, body: Record<string, unknown>) => {
      const patch = request(state, "admin", path);
      patch.method = "PATCH";
      patch.body = body;
      governance(patch);
    };
    update("/admin/groups/203", { account_links: [{ account_id: 101, manager_role: null, portal_role: null, browser_mode: "personal_iam", allow_manager_browser_data_access: false }] });
    update("/admin/groups/204", { s3_user_links: [{ s3_user_id: 10100, manager_access: false, browser_mode: "personal_key", allow_manager_browser_data_access: false }] });
    update("/admin/groups/202", { browser_s3_connection_ids: [301] });
    update("/admin/users/1", {
      account_links: [
        { account_id: 101, manager_role: null, portal_role: null, browser_mode: "personal_iam", allow_manager_browser_data_access: false },
        { account_id: 104, manager_role: "account_administrator", portal_role: null, browser_mode: "personal_iam", allow_manager_browser_data_access: false },
      ],
      s3_user_links: [
        { s3_user_id: 10100, manager_access: false, browser_mode: "personal_key", allow_manager_browser_data_access: false },
        { s3_user_id: 10200, manager_access: true, browser_mode: "personal_key", allow_manager_browser_data_access: false },
      ],
      group_ids: [202, 203, 204, 206],
      s3_connection_ids: [302], browser_s3_connection_ids: [301, 302],
    });
    const privateConnection = { ...structuredClone(state.connections.find(connection => connection.id === 303)!), id: 304, created_by_user_id: admin.id, access_manager: true };
    state.connections.push(privateConnection);
    const otherUsers = structuredClone(state.users.filter(user => user.id !== admin.id));
    const otherGroupMembers = structuredClone(state.groups.map(group => group.user_details.filter(member => member.id !== admin.id)));
    const otherAccountLinks = structuredClone(state.accounts.map(account => account.user_links.filter(link => link.user_id !== admin.id)));
    const otherConnections = structuredClone(state.connections.filter(connection => connection.id !== 304).map(connection => connection.user_details.filter(member => member.id !== admin.id)));
    expect(await readModels(request(state, "admin", "/me/workspace-access"))!.json()).toMatchObject({ browser: { available: true } });

    revokeAdministratorBrowserGrants(state);

    expect(await readModels(request(state, "admin", "/me/workspace-access"))!.json()).toMatchObject({ admin: { available: true }, browser: { available: false, context_count: 0 } });
    expect(await readModels(request(state, "admin", "/me/execution-contexts?workspace=browser"))!.json()).toEqual([]);
    for (const context of ["101", "104", "s3u-10100", "s3u-10200", "conn-301", "conn-302", "conn-304"]) {
      expect(() => buckets(request(state, "admin", `/browser/buckets?context_id=${context}`))).toThrow(expect.objectContaining({ status: 403 }));
    }
    expect(admin.account_links).toEqual([{ account_id: 104, manager_role: "account_administrator", portal_role: null, browser_mode: null, allow_manager_browser_data_access: false }]);
    expect(admin.s3_user_links).toEqual([{ s3_user_id: 10200, manager_access: true, browser_mode: null, allow_manager_browser_data_access: false }]);
    expect(admin.group_details).toEqual([{ id: 206, name: "Contractors" }]);
    expect(admin.s3_connection_details).toMatchObject([{ id: 302, manager_access: true, browser_access: false }]);
    expect(privateConnection).toMatchObject({ access_manager: true, access_browser: false });
    expect(state.users.filter(user => user.id !== admin.id)).toEqual(otherUsers);
    expect(state.groups.map(group => group.user_details.filter(member => member.id !== admin.id))).toEqual(otherGroupMembers);
    expect(state.accounts.map(account => account.user_links.filter(link => link.user_id !== admin.id))).toEqual(otherAccountLinks);
    expect(state.connections.filter(connection => connection.id !== 304).map(connection => connection.user_details.filter(member => member.id !== admin.id))).toEqual(otherConnections);
    expect(await readModels(request(state, "browser-user", "/me/workspace-access"))!.json()).toMatchObject({ browser: { available: true, context_count: 1 } });
  });

  it("preserves tool grants when unrelated Admin edits are made", async () => {
    const state = createSeed();
    const update = request(state, "admin", "/admin/users/2");
    update.method = "PATCH";
    update.body = { full_name: "Sam Martin" };
    const user = await governance(update)!.json();
    expect(user.effective_access.manager_tool_access.bucket_compare).toBe(false);
    update.body = { manager_tool_access: { bucket_compare: true } };
    const granted = await governance(update)!.json();
    expect(granted.manager_tool_access.bucket_compare).toBe(true);
    expect(granted.effective_access.manager_tool_access.bucket_compare).toBe(false);
  });

  it("revokes saved Member Manager grants and keeps Portal and Browser available", async () => {
    const state = createSeed();
    const member = currentUser(state, "member");
    expect(member.full_name).toBe("Jordan Martin");
    const update = request(state, "admin", `/admin/users/${member.id}`);
    update.method = "PATCH";
    update.body = {
      account_links: [
        { account_id: 101, manager_role: "account_administrator", portal_role: "portal_user", allow_manager_browser_data_access: true, browser_mode: "portal" },
        { account_id: 102, manager_role: null, portal_role: "portal_user", allow_manager_browser_data_access: false, browser_mode: "portal" },
        { account_id: 103, manager_role: "account_administrator", portal_role: null, allow_manager_browser_data_access: true },
      ],
      s3_user_links: [{ s3_user_id: 10200, manager_access: true, allow_manager_browser_data_access: false }],
      group_ids: [204, 206],
    };
    governance(update);
    const before = await readModels(request(state, "member", "/me/workspace-access"))!.json();
    expect(before.manager.available).toBe(true);
    const researchGroup = state.groups.find(group => group.id === 204)!;
    const otherMembers = researchGroup.user_details.filter(user => user.id !== member.id);
    const researchGrants = structuredClone(researchGroup.s3_user_links);

    updateMemberGrants(state);

    const user = await governance(request(state, "admin", `/admin/users/${member.id}`))!.json();
    expect(user.account_links).toEqual([101, 102].map(account_id => {
      const { name, rgw_account_id } = state.accounts.find(account => account.id === account_id)!;
      return { account_id, name, rgw_account_id, manager_role: null, portal_role: "portal_user", allow_manager_browser_data_access: false, browser_mode: "portal" };
    }));
    expect(user.s3_user_links).toEqual([]);
    expect(user.effective_access.s3_user_details).toEqual([]);
    expect(user.group_details).toEqual([{ id: 206, name: "Contractors" }]);
    expect(researchGroup.user_details).toEqual(otherMembers);
    expect(researchGroup.s3_user_links).toEqual(researchGrants);
    expect(state.accounts[0].user_links.find(link => link.user_id === member.id)).toMatchObject({ manager_role: null, portal_role: "portal_user", allow_manager_browser_data_access: false });
    expect(state.accounts[2].user_links.some(link => link.user_id === member.id)).toBe(false);
    const access = await readModels(request(state, "member", "/me/workspace-access"))!.json();
    expect(access).toMatchObject({ manager: { available: false, context_count: 0 }, portal: { available: true, context_count: 2 }, browser: { available: true, context_count: 2 }, default_workspace: "portal" });
  });

  it("repairs saved administrator associations and preserves other demo edits", async () => {
    const state = createSeed();
    for (const id of [1, 5]) {
      const update = request(state, "admin", `/admin/users/${id}`);
      update.method = "PATCH";
      update.body = {
        can_access_ceph_admin: true,
        account_links: [{ account_id: 101, manager_role: null, portal_role: "portal_user", allow_manager_browser_data_access: false }],
        s3_user_links: [{ s3_user_id: 10100, manager_access: true, allow_manager_browser_data_access: false }],
        group_ids: [202, 203, 206],
      };
      const user = await governance(update)!.json();
      expect(user.effective_access.account_links).not.toEqual([]);
      expect(user.effective_access.s3_user_details).not.toEqual([]);
    }
    state.users[1].full_name = "Saved local manager";
    const otherUsers = structuredClone(state.users.filter(user => user.id !== 1 && user.id !== 5));
    const otherAccountLinks = structuredClone(state.accounts.flatMap(account => account.user_links.filter(link => link.user_id !== 1 && link.user_id !== 5)));
    const buckets = state.buckets;

    updateAdministratorGrants(state);

    for (const [persona, id, cephAdmin] of [["admin", 1, false], ["ceph-admin", 5, true]] as const) {
      const user = await governance(request(state, "admin", `/admin/users/${id}`))!.json();
      expect(user).toMatchObject({
        can_access_ceph_admin: cephAdmin,
        account_links: [], s3_user_links: [], group_details: [{ id: 206, name: "Contractors" }],
        effective_access: { can_access_ceph_admin: cephAdmin, account_links: [], s3_user_details: [] },
      });
      const access = await readModels(request(state, persona, "/me/workspace-access"))!.json();
      expect(access).toMatchObject({ admin: { available: true }, ceph_admin: { available: cephAdmin }, manager: { available: false }, portal: { available: false }, browser: { available: false } });
    }
    expect(state.users.filter(user => user.id !== 1 && user.id !== 5)).toEqual(otherUsers);
    expect(state.accounts.flatMap(account => account.user_links)).toEqual(otherAccountLinks);
    expect(state.buckets).toBe(buckets);
  });
});

describe("demo browser-only persona", () => {
  it("exposes only Browser through the owned private connection", async () => {
    const state = createSeed();
    const user = currentUser(state, "browser-user");
    expect(user.id).toBe(6);
    expect(user.account_links).toEqual([]);

    const workspaceResponse = readModels(request(state, "browser-user", "/me/workspace-access"));
    expect(workspaceResponse).toBeDefined();
    const workspace = await workspaceResponse!.json();
    expect(workspace).toMatchObject({
      manager: { available: false, context_count: 0 },
      portal: { available: false, context_count: 0 },
      browser: { available: true, context_count: 1 },
      default_workspace: "browser",
    });

    const contextsResponse = readModels(request(state, "browser-user", "/me/execution-contexts?workspace=browser"));
    expect(contextsResponse).toBeDefined();
    expect(await contextsResponse!.json()).toEqual([
      expect.objectContaining({
        kind: "connection",
        id: "conn-303",
        display_name: "Helios S3 access",
        connection_scope: "private",
        manager_role: null,
        portal_role: null,
      }),
    ]);

    const bucketsResponse = buckets(request(state, "browser-user", "/browser/buckets?context_id=conn-303"));
    expect(bucketsResponse).toBeDefined();
    const bucketList = await bucketsResponse!.json();
    expect(bucketList.items).toEqual(expect.arrayContaining([
      expect.objectContaining({ name: "helios-documents" }),
    ]));

    const usageResponse = readModels(request(state, "browser-user", "/browser/usage-summary?context_id=conn-303"));
    expect(usageResponse).toBeDefined();
    expect(await usageResponse!.json()).toMatchObject({
      available: true,
      label: "Helios Retail",
    });
  });

  it("preserves independent direct and inherited shared connection grants", async () => {
    const state = createSeed();
    const user = state.users[1];
    const group = state.groups.find(group => group.user_details.some(member => member.id === user.id))!;
    const connection = state.connections[0];

    const update = request(state, "admin", `/admin/s3-connections/${connection.id}`);
    update.method = "PATCH";
    update.body = { user_ids: [], browser_user_ids: [user.id], group_ids: [], browser_group_ids: [group.id] };
    const browserOnly = await governance(update)!.json();
    expect(browserOnly.user_details).toMatchObject([{ id: user.id, manager_access: false, browser_access: true }]);
    expect(browserOnly.group_details).toMatchObject([{ id: group.id, manager_access: false, browser_access: true }]);

    const readUser = request(state, "admin", `/admin/users/${user.id}`);
    let projected = await governance(readUser)!.json();
    expect(projected.s3_connection_details).toContainEqual({
      id: connection.id, name: connection.name, manager_access: false, browser_access: true,
    });
    expect(projected.effective_access.s3_connection_details).not.toContainEqual({
      id: connection.id, name: connection.name,
    });
    expect(projected.effective_access.browser_s3_connection_details).toContainEqual({
      id: connection.id, name: connection.name,
    });

    update.body = { group_ids: [group.id] };
    const inherited = await governance(update)!.json();
    expect(inherited.group_details).toMatchObject([{ id: group.id, manager_access: true, browser_access: true }]);
    expect(inherited.user_details).toMatchObject([{ id: user.id, manager_access: false, browser_access: true }]);
    projected = await governance(readUser)!.json();
    expect(projected.effective_access.s3_connection_details).toContainEqual({
      id: connection.id, name: connection.name,
    });
  });

  it("keeps the private Browser connection out of the Admin inventory", async () => {
    const state = createSeed();
    const adminResponse = governance(request(state, "admin", "/admin/s3-connections"));
    expect(adminResponse).toBeDefined();
    const adminConnections = await adminResponse!.json();
    expect(adminConnections.items.map((connection: { id: number }) => connection.id)).toEqual([301, 302]);

    const privateResponse = governance(request(state, "browser-user", "/connections"));
    expect(privateResponse).toBeDefined();
    const privateConnections = await privateResponse!.json();
    expect(privateConnections.map((connection: { id: number }) => connection.id)).toEqual([303]);
    expect(privateConnections[0]).not.toHaveProperty("demo_backing_account_id");
  });
});

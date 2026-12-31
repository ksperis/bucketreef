import type { ConnectionAccessGrant } from "../api/accountAccess";
import type { S3Account } from "../api/accounts";
import type { AccountFeatureOverrides, ConnectionFeatureOverrides } from "../api/featureOverrides";
import { accountFeatureKeys, connectionFeatureKeys, mergeFeatureOverrides } from "../api/featureOverrides";
import type { StorageEndpoint } from "../api/storageEndpoints";
import type { NativeS3Access } from "../api/nativeS3Access";
import { bucketView, createDemoGroup, createDemoUser, demoConnectionUser, demoGroupUser, emptyIam, personaIds, refreshConnectionDetails, settings, tools, type DemoConnection, type DemoGroup, type DemoState, type DemoUser } from "./state";
import { demoBrowserAccountMode, demoBrowserS3UserMode, DemoError, done, json, page, required, requireRgwUserManagerAccess, safeFields, textField, validateFeatureOverrideKeys, type DemoRequest } from "./http";
import { demoGroupView, demoUserSummary, demoUserView } from "./userProjection";

function synchronizeLinks(c: DemoRequest, source: "users" | "accounts" | "groups") {
  const { state } = c;
  if (source === "users") for (const a of state.accounts) a.user_links = state.users.flatMap(u => (u.account_links ?? []).filter(l => l.account_id === a.id).map(l => ({ ...l, user_id: u.id, user_email: u.email, user_full_name: u.full_name, user_avatar: u.avatar })));
  if (source === "accounts") {
    for (const u of state.users) u.account_links = state.accounts.flatMap(a => a.user_links.filter(l => l.user_id === u.id).map(l => ({ ...l, account_id: a.id })));
    for (const g of state.groups) g.account_links = state.accounts.flatMap(a => a.group_links.filter(l => l.group_id === g.id).map(l => ({ ...l, account_id: a.id })));
  }
  if (source === "groups") for (const a of state.accounts) a.group_links = state.groups.flatMap(g => g.account_links.filter(l => l.account_id === a.id).map(l => ({ ...l, group_id: g.id, group_name: g.name, group_description: g.description, group_avatar: g.avatar })));
  for (const u of state.users) u.group_details = state.groups.filter(g => g.user_details.some(m => m.id === u.id)).map(g => ({ id: g.id, name: g.name }));
}

function userGroups(c: DemoRequest, user: DemoUser, ids: unknown) {
  if (!Array.isArray(ids)) return;
  for (const group of c.state.groups) {
    group.user_details = group.user_details.filter(u => u.id !== user.id);
    if (ids.includes(group.id)) group.user_details.push(demoGroupUser(user));
  }
}

function validateRgwUserLinks(body: Record<string, unknown>): void {
  if (Array.isArray(body.s3_user_links)) {
    body.s3_user_links.forEach(requireRgwUserManagerAccess);
  }
}

function userConnections(c: DemoRequest) {
  return c.state.connections.filter(connection =>
    !connection.is_shared && connection.created_by_user_id === c.user.id
  );
}

function connectionView(state: DemoState, connection: DemoConnection) {
  const { demo_backing_account_id: _demoBackingAccountId, ...view } = connection;
  return {
    ...view,
    group_details: view.group_details.flatMap(link => {
      const group = state.groups.find(item => item.id === link.id);
      return group ? [{ ...link, name: group.name, description: group.description, avatar: group.avatar }] : [];
    }),
  };
}

function updatePrincipalConnections(state: DemoState, principal: DemoUser | DemoGroup, body: Record<string, unknown>) {
  const managerIds = body.s3_connection_ids;
  const browserIds = body.browser_s3_connection_ids;
  if (!Array.isArray(managerIds) && !Array.isArray(browserIds)) return;
  for (const connection of state.connections.filter((item) => item.is_shared)) {
    const manager = Array.isArray(managerIds) ? (managerIds.includes(connection.id) ? [principal.id] : []) : undefined;
    const browser = Array.isArray(browserIds) ? (browserIds.includes(connection.id) ? [principal.id] : []) : undefined;
    if ("email" in principal) {
      const current = connection.user_details.filter((item) => item.id === principal.id);
      connection.user_details = [
        ...connection.user_details.filter((item) => item.id !== principal.id),
        ...delegatedConnectionLinks(current, [demoConnectionUser(principal)], manager, browser),
      ];
      connection.user_count = connection.user_details.length;
    } else {
      const current = connection.group_details.filter((item) => item.id === principal.id);
      connection.group_details = [
        ...connection.group_details.filter((item) => item.id !== principal.id),
        ...delegatedConnectionLinks(current, [{ id: principal.id, name: principal.name, description: principal.description, avatar: principal.avatar }], manager, browser),
      ];
    }
  }
  refreshConnectionDetails(state);
}

export function accountView(c: DemoRequest, a: S3Account): S3Account {
  const buckets = c.state.buckets.filter(b => b.accountId === a.id).map(bucketView);
  const rgwUsers = c.state.s3Users.filter(user => user.accountId === a.id);
  const endpoint = required(c.state.endpoints.find(e => e.id === a.storage_endpoint_id));
  return { ...a, storage_endpoint_name: endpoint.name, storage_endpoint_url: endpoint.endpoint_url,
    user_links: a.user_links.flatMap(link => {
      const user = c.state.users.find(item => item.id === link.user_id);
      return user ? [{ ...link, user_email: user.email, user_full_name: user.full_name, user_avatar: user.avatar }] : [];
    }),
    group_links: a.group_links.flatMap(link => {
      const group = c.state.groups.find(item => item.id === link.group_id);
      return group ? [{ ...link, group_name: group.name, group_description: group.description, group_avatar: group.avatar }] : [];
    }),
    bucket_count: buckets.length, used_bytes: buckets.reduce((n, b) => n + (b.used_bytes ?? 0), 0),
    rgw_user_count: rgwUsers.length, rgw_user_uids: rgwUsers.map(user => user.rgw_user_uid), rgw_topics: [], rgw_topic_count: 0 };
}

export function governance(c: DemoRequest): Response | undefined {
  const { path, method, state } = c; const body = safeFields(c.body);
  if (path === "/admin/users/options" && method === "GET") {
    return json(page(state.users.map(demoUserSummary), c.url));
  }
  const userMatch = path.match(/^\/admin\/users(?:\/(\d+))?$/);
  if (userMatch) {
    const id = Number(userMatch[1]); const user = state.users.find(u => u.id === id);
    if (method === "GET") {
      if (userMatch[1]) return json(demoUserView(state, required(user)));
      const result = page(state.users, c.url);
      return json({ ...result, items: result.items.map(item => demoUserView(state, item)) });
    }
    if (method === "POST" && !userMatch[1]) {
      validateRgwUserLinks(body);
      const email = textField(body, "email"); if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) throw new DemoError(422, "Enter a valid email address");
      if (state.users.some(u => u.email === email)) throw new DemoError(409, "This email already exists");
      const created = createDemoUser({
        ...(body as Partial<DemoUser>),
        id: state.nextId++,
        email,
        role: (body.role as DemoUser["role"]) ?? "ui_user",
        ui_language: "en",
        account_links: (body.account_links as DemoUser["account_links"]) ?? [],
        group_details: [],
        manager_tool_access: { ...tools, ...(body.manager_tool_access as Partial<DemoUser["manager_tool_access"]>) },
      });
      state.users.push(created);
      userGroups(c, created, body.group_ids);
      updatePrincipalConnections(state, created, body);
      synchronizeLinks(c, "users");
      return json(demoUserView(state, created), 201);
    }
    if (method === "PATCH" && user) {
      validateRgwUserLinks(body);
      const managerToolAccess = { ...user.manager_tool_access, ...(body.manager_tool_access as Partial<DemoUser["manager_tool_access"]>) };
      Object.assign(user, body, { manager_tool_access: managerToolAccess, can_access_storage_ops: false });
      user.is_admin = user.role === "ui_admin" || user.role === "ui_superadmin";
      updatePrincipalConnections(state, user, body);
      userGroups(c, user, body.group_ids); synchronizeLinks(c, "users"); return json(demoUserView(state, user));
    }
    if (method === "DELETE" && user) {
      if (Object.values(personaIds).includes(id)) throw new DemoError(409, "The six demo identities are reserved. Create another user to try deletion.");
      userGroups(c, user, []); state.users = state.users.filter(u => u.id !== id); synchronizeLinks(c, "users"); return done();
    }
  }
  if (path === "/admin/groups/options" && method === "GET") {
    return json(page(
      state.groups.map(({ id, name, system_key, avatar }) => ({ id, name, system_key, avatar })),
      c.url,
    ));
  }
  const groupMatch = path.match(/^\/admin\/groups(?:\/(\d+))?$/);
  if (groupMatch) {
    let group = state.groups.find(g => g.id === Number(groupMatch[1]));
    if (method === "GET") {
      if (groupMatch[1]) return json(demoGroupView(state, required(group)));
      const result = page(state.groups, c.url);
      return json({ ...result, items: result.items.map(item => demoGroupView(state, item)) });
    }
    const creatingGroup = method === "POST" && !groupMatch[1];
    if (creatingGroup || (method === "PATCH" && group)) validateRgwUserLinks(body);
    if (creatingGroup) { group = createDemoGroup({ id: state.nextId++, name: textField(body, "name") }); state.groups.push(group); }
    if ((creatingGroup || method === "PATCH") && group) {
      const managerToolAccess = { ...group.manager_tool_access, ...(body.manager_tool_access as Partial<DemoGroup["manager_tool_access"]>) };
      Object.assign(group, body as Partial<DemoGroup>);
      group.manager_tool_access = managerToolAccess; group.can_access_storage_ops = false;
      if (Array.isArray(body.user_ids)) group.user_details = state.users.filter(u => (body.user_ids as number[]).includes(u.id)).map(demoGroupUser);
      updatePrincipalConnections(state, group, body);
      synchronizeLinks(c, "groups"); return json(demoGroupView(state, group), creatingGroup ? 201 : 200);
    }
    if (method === "DELETE" && group) { state.groups = state.groups.filter(g => g !== group); synchronizeLinks(c, "groups"); return done(); }
  }
  const accountMatch = path.match(/^\/admin\/accounts(?:\/(\d+))?$/);
  if (accountMatch) {
    let account = state.accounts.find(a => a.id === Number(accountMatch[1]));
    if (method === "GET") return json(accountMatch[1] ? accountView(c, required(account)) : page(state.accounts.map(a => accountView(c, a)), c.url));
    const creatingAccount = method === "POST" && !accountMatch[1];
    if (creatingAccount) {
      const endpoint = required(state.endpoints.find(e => e.id === Number(body.storage_endpoint_id)));
      const id = state.nextId++;
      const prefix = settings.general.rgw_account_id_prefix;
      const suffixLength = 17 - prefix.length;
      account = { id, name: textField(body, "name"), rgw_account_id: `RGW${prefix}${String(id).padStart(suffixLength, "0").slice(-suffixLength)}`, rgw_tenant: "", user_links: [], group_links: [], tags: [],
        quota_max_size_bytes: null, quota_max_objects: null, max_buckets: null, max_users: null, max_roles: null, max_groups: null,
        email: null, used_bytes: null, used_objects: null, bucket_count: null,
        rgw_user_count: null, rgw_user_uids: null, rgw_topic_count: null, rgw_topics: null,
        storage_endpoint_id: endpoint.id, storage_endpoint_name: endpoint.name, storage_endpoint_url: endpoint.endpoint_url,
        storage_endpoint_is_default: endpoint.is_default, storage_endpoint_capabilities: endpoint.capabilities,
        feature_overrides: { bucket_quota_management: true } };
      state.accounts.push(account); state.iam[id] = emptyIam();
    }
    if ((creatingAccount || method === "PATCH") && account) {
      const { feature_overrides, ...accountFields } = body;
      validateFeatureOverrideKeys(feature_overrides, accountFeatureKeys);
      Object.assign(account, accountFields, {
        feature_overrides: mergeFeatureOverrides(
          account.feature_overrides,
          feature_overrides as AccountFeatureOverrides | undefined,
        ),
      });
      synchronizeLinks(c, "accounts"); return json(accountView(c, account), creatingAccount ? 201 : 200);
    }
    if (method === "DELETE" && account) {
      if (state.buckets.some(b => b.accountId === account.id)) throw new DemoError(409, "Delete this account's buckets first");
      state.accounts = state.accounts.filter(a => a !== account); synchronizeLinks(c, "accounts"); return done();
    }
  }
  if (path === "/admin/storage-endpoints/meta" && method === "GET") return json({ managed_by_deployment: false });
  if (path === "/admin/storage-endpoints/detect-features") throw new DemoError(403, "Endpoint detection requires a real network connection. Configure this demo endpoint manually.");
  const endpointMatch = path.match(/^\/admin\/storage-endpoints(?:\/(\d+)(?:\/(tags|default))?)?$/);
  if (endpointMatch) {
    let endpoint = state.endpoints.find(e => e.id === Number(endpointMatch[1]));
    if (method === "GET") return json(endpointMatch[1] ? required(endpoint) : state.endpoints);
    const creatingEndpoint = method === "POST" && !endpointMatch[1];
    if (creatingEndpoint) { endpoint = { ...structuredClone(state.endpoints[0]), id: state.nextId++, name: textField(body, "name"), endpoint_url: textField(body, "endpoint_url"), is_default: false }; state.endpoints.push(endpoint); }
    const updatingEndpoint = method === "PATCH" && endpoint && !endpointMatch[2];
    const updatingEndpointSubresource = method === "PUT" && endpoint && Boolean(endpointMatch[2]);
    if ((creatingEndpoint || updatingEndpoint || updatingEndpointSubresource) && endpoint) {
      Object.assign(endpoint, body as Partial<StorageEndpoint>);
      if (endpointMatch[2] === "default") for (const e of state.endpoints) e.is_default = e === endpoint;
      endpoint.updated_at = new Date().toISOString(); return json(endpoint, creatingEndpoint ? 201 : 200);
    }
    if (method === "DELETE" && endpoint) {
      if (state.accounts.some(a => a.storage_endpoint_id === endpoint.id)) throw new DemoError(409, "This endpoint still has accounts");
      state.endpoints = state.endpoints.filter(e => e !== endpoint); return done();
    }
  }
  if (path === "/connections/managed-access" && method === "GET") {
    const managed: NativeS3Access[] = [];
    for (const account of state.accounts) {
      if (demoBrowserAccountMode(state, c.user, account) === "personal_iam") {
        managed.push({ id: null, resource_kind: "account", resource_id: account.id, resource_name: account.name,
          mode: "personal_iam", state: "active", browser_available: true });
      }
    }
    for (const user of state.s3Users) {
      if (demoBrowserS3UserMode(state, c.user, user.id) === "personal_key") {
        managed.push({ id: null, resource_kind: "s3_user", resource_id: user.id, resource_name: user.name,
          mode: "personal_key", state: "active", browser_available: true });
      }
    }
    return json(managed);
  }
  if (path === "/connections/storage-endpoints" && method === "GET") return json(state.endpoints);
  if (["/connections/validate-credentials", "/admin/s3-connections/validate-credentials"].includes(path) && method === "POST") return json({ ok: false, severity: "warning", code: "demo_declaration_only", message: "Demo declaration only. Credentials are discarded and no connection is attempted; you can still save this record." });
  const connectionMatch = path.match(/^\/(?:admin\/s3-connections|connections)(?:\/(\d+))?$/);
  if (connectionMatch) {
    const adminConnections = state.connections.filter(connection => connection.is_shared);
    const visibleConnections = path.startsWith("/admin/") ? adminConnections : userConnections(c);
    const connection = visibleConnections.find(v => v.id === Number(connectionMatch[1]));
    if (method === "GET") {
      if (path === "/connections") return json(visibleConnections.map(item => connectionView(state, item)));
      if (connectionMatch[1]) return json(connectionView(state, required(connection)));
      const result = page(visibleConnections, c.url);
      return json({ ...result, items: result.items.map(item => connectionView(state, item)) });
    }
    if (method === "POST" && !connectionMatch[1]) {
      const endpoint = state.endpoints.find(e => e.id === Number(body.storage_endpoint_id));
      const isAdminConnection = path.startsWith("/admin/");
      const now = new Date().toISOString();
      const created: typeof state.connections[number] = {
        ...body,
        id: state.nextId++,
        name: textField(body, "name"),
        endpoint_url: endpoint?.endpoint_url ?? textField(body, "endpoint_url"),
        storage_endpoint_id: endpoint?.id ?? null,
        is_active: true,
        execution_status: "ready",
        remediation_reason: null,
        capabilities: {},
        rgw_user_uid: typeof body.rgw_user_uid === "string" ? body.rgw_user_uid : null,
        rgw_tenant: typeof body.rgw_tenant === "string" ? body.rgw_tenant : null,
        rgw_account_id: typeof body.rgw_account_id === "string" ? body.rgw_account_id : null,
        provider_hint: typeof body.provider_hint === "string" ? body.provider_hint : null,
        region: typeof body.region === "string" ? body.region : endpoint?.region ?? null,
        force_path_style: body.force_path_style === true,
        verify_tls: body.verify_tls !== false,
        feature_overrides: {},
        created_by_user_id: c.user.id,
        created_by_email: c.user.email,
        created_by_full_name: c.user.full_name,
        created_by_avatar: c.user.avatar,
        user_count: 0,
        user_details: [],
        group_details: [],
        tags: [],
        last_used_at: null,
        created_at: now,
        updated_at: null,
        access_key_id: "DEMO_NOT_A_REAL_KEY",
        is_shared: isAdminConnection,
        access_manager: isAdminConnection ? true : body.access_manager === true,
        access_browser: isAdminConnection ? false : body.access_browser !== false,
        server_managed: false,
        managed_access_state: null,
        demo_backing_account_id: null,
      };
      state.connections.push(created); return json(connectionView(state, created), 201);
    }
    if (method === "PATCH" && connection) {
      const { feature_overrides, ...connectionFields } = body;
      validateFeatureOverrideKeys(feature_overrides, connectionFeatureKeys);
      Object.assign(connection, connectionFields, {
        feature_overrides: mergeFeatureOverrides(
          connection.feature_overrides,
          feature_overrides as ConnectionFeatureOverrides | undefined,
        ),
        access_key_id: "DEMO_NOT_A_REAL_KEY",
      });
      connection.user_details = delegatedConnectionLinks(connection.user_details, state.users.map(demoConnectionUser),
        body.user_ids, body.browser_user_ids);
      connection.group_details = delegatedConnectionLinks(connection.group_details, state.groups.map(({ id, name, description, avatar }) => ({ id, name, description, avatar })),
        body.group_ids, body.browser_group_ids);
      connection.user_count = connection.user_details.length;
      connection.updated_at = new Date().toISOString();
      refreshConnectionDetails(state);
      return json(connectionView(state, connection));
    }
    if (method === "DELETE" && connection) {
      state.connections = state.connections.filter(v => v !== connection);
      refreshConnectionDetails(state);
      return done();
    }
  }
  return undefined;
}

function delegatedConnectionLinks<T extends { id: number }>(
  previous: (T & ConnectionAccessGrant)[], options: T[], managerIds: unknown, browserIds: unknown,
): (T & ConnectionAccessGrant)[] {
  if (!Array.isArray(managerIds) && !Array.isArray(browserIds)) return previous;
  const saved = new Map(previous.map((link) => [link.id, link]));
  return options.flatMap((item) => {
    const link = saved.get(item.id);
    const manager_access = Array.isArray(managerIds) ? managerIds.includes(item.id) : Boolean(link?.manager_access);
    const browser_access = Array.isArray(browserIds) ? browserIds.includes(item.id) : Boolean(link?.browser_access);
    return manager_access || browser_access ? [{ ...item, manager_access, browser_access }] : [];
  });
}

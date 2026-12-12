import {
  type AccessAuditRight,
  type AccessAuditRightCode,
  type AccessAuditRow,
  type AccessAuditScope,
} from "../api/accessAudit";
import type { UiGroup } from "../api/groups";
import { demoBrowserAccountMode, demoBrowserS3UserMode, resolveDemoAccountGrant } from "./http";
import {
  demoS3UserResources,
  resolveDemoAccountManagerBrowserAccess,
  resolveDemoS3UserManagerBrowserAccess,
  type DemoManagerBrowserAccessSource,
} from "./managerBrowserAccess";
import { listDemoS3Users } from "./s3Users";
import { demoGroupsForUser, settings, type DemoState, type DemoUser } from "./state";

type AuditSource = AccessAuditRight["sources"][number];
type AuditTarget = AccessAuditRow["target"];

const demoRightLabels = {
  ceph_admin: "Ceph Admin",
  storage_ops: "Storage Ops",
  manager_bucket_compare: "Manager · Bucket compare",
  manager_bucket_integrity_check: "Manager · Integrity check",
  manager_bucket_migration: "Manager · Bucket migration",
  manager_feature_rules: "Manager · Feature rules",
  manager_bucket_purge: "Manager · Bucket purge",
  private_connection_create: "Create manual private connections",
  managed_private_connection_provision: "Provision managed private connections",
  browser_advanced_features: "Browser advanced features",
  account_administrator: "Account administrator",
  portal_manager: "Portal manager",
  portal_user: "Portal user",
  manager_browser_data_access: "Manager Browser data access",
  rgw_user_access: "RGW user access",
  shared_connection_access: "Shared S3 connection access",
  browser_portal: "Browser · Portal access",
  browser_personal_iam: "Browser · Personal IAM access",
  browser_account_root: "Browser · Account Root access",
  browser_personal_key: "Browser · Personal key access",
  browser_shared_key: "Browser · Shared key access",
  browser_connection: "Browser · Shared S3 connection",
} satisfies Record<AccessAuditRightCode, string>;

export function demoAccessAuditRightLabel(code: AccessAuditRightCode): string {
  return demoRightLabels[code];
}

const managerToolRights = {
  bucket_compare: "manager_bucket_compare",
  bucket_integrity_check: "manager_bucket_integrity_check",
  bucket_migration: "manager_bucket_migration",
  feature_rules: "manager_feature_rules",
  bucket_purge: "manager_bucket_purge",
} as const satisfies Record<string, AccessAuditRightCode>;

function directSource(): AuditSource {
  return { kind: "direct", group_id: null, group_name: null };
}

function groupSource(group: UiGroup): AuditSource {
  return { kind: "group", group_id: group.id, group_name: group.name };
}

function managerBrowserAuditSource(source: DemoManagerBrowserAccessSource): AuditSource {
  if (source.kind === "direct") return directSource();
  if (source.kind === "group") return groupSource(source.group);
  return { kind: source.kind, group_id: null, group_name: null };
}

function flagSources(
  userValue: unknown,
  groups: UiGroup[],
  groupValue: (group: UiGroup) => unknown,
): AuditSource[] {
  return [
    ...(userValue ? [directSource()] : []),
    ...groups.filter(group => groupValue(group)).map(groupSource),
  ];
}

function addRight(
  rows: Map<string, AccessAuditRow>,
  user: DemoUser,
  scope: AccessAuditScope,
  target: AuditTarget,
  code: AccessAuditRightCode,
  sources: AuditSource[],
  selection?: Pick<AccessAuditRight, "selected" | "blocked_reason">,
): void {
  if (sources.length === 0) return;
  const key = scope === "platform" ? `${user.id}:platform` : `${user.id}:${scope}:${target.id}`;
  let row = rows.get(key);
  if (!row) {
    row = {
      key,
      principal: {
        id: user.id,
        email: user.email,
        full_name: user.full_name,
        role: user.role,
        is_active: user.is_active !== false,
      },
      scope,
      target,
      rights: [],
    };
    rows.set(key, row);
  }
  const existing = row.rights.find(right => right.code === code);
  if (existing) {
    for (const source of sources) {
      if (!existing.sources.some(candidate => candidate.kind === source.kind && candidate.group_id === source.group_id)) {
        existing.sources.push(source);
      }
    }
    return;
  }
  row.rights.push({ code, sources: [...sources], ...selection });
}

function addPlatformRows(rows: Map<string, AccessAuditRow>, user: DemoUser, groups: UiGroup[]): void {
  const supportsManagerTools = user.role !== "ui_none";
  const supportsCephAdmin = user.role === "ui_admin" || user.role === "ui_superadmin";
  const target: AuditTarget = { id: null, name: "Platform", identifier: null };

  if (supportsCephAdmin) {
    addRight(rows, user, "platform", target, "ceph_admin", flagSources(
      user.can_access_ceph_admin,
      groups,
      group => group.can_access_ceph_admin,
    ));
  }
  if (supportsManagerTools) {
    addRight(rows, user, "platform", target, "storage_ops", flagSources(
      user.can_access_storage_ops,
      groups,
      group => group.can_access_storage_ops,
    ));
    addRight(rows, user, "platform", target, "private_connection_create", flagSources(
      user.can_create_manual_private_connections,
      groups,
      group => group.can_create_manual_private_connections,
    ));
    addRight(rows, user, "platform", target, "managed_private_connection_provision", flagSources(
      user.can_provision_managed_private_connections,
      groups,
      group => group.can_provision_managed_private_connections,
    ));
    for (const [tool, code] of Object.entries(managerToolRights) as Array<[
      keyof NonNullable<DemoUser["manager_tool_access"]>,
      AccessAuditRightCode,
    ]>) {
      addRight(rows, user, "platform", target, code, flagSources(
        user.manager_tool_access?.[tool],
        groups,
        group => group.manager_tool_access[tool],
      ));
    }
  }
  addRight(rows, user, "platform", target, "browser_advanced_features", flagSources(
    user.browser_advanced_features_enabled,
    groups,
    group => group.browser_advanced_features_enabled,
  ));
}

function addAccountRows(rows: Map<string, AccessAuditRow>, state: DemoState, user: DemoUser): void {
  for (const account of state.accounts) {
    const resolved = resolveDemoAccountGrant(state, account, user.id);
    const sourcesFor = (predicate: (link: typeof resolved.sources[number]["link"]) => boolean) => resolved.sources
      .filter(source => predicate(source.link))
      .map(source => source.kind === "direct" ? directSource() : groupSource(source.group));
    const managerSources = sourcesFor(link => link.manager_role === "account_administrator");
    const portalSources = resolved.portal_role
      ? sourcesFor(link => link.portal_role === resolved.portal_role)
      : [];
    const browserSources = resolveDemoAccountManagerBrowserAccess(state, account, user)
      .sources.map(managerBrowserAuditSource);
    const target = { id: account.id, name: account.name, identifier: account.rgw_account_id };
    addRight(rows, user, "rgw_account", target, "account_administrator", managerSources);
    if (resolved.portal_role) addRight(rows, user, "rgw_account", target, resolved.portal_role, portalSources);
    addRight(rows, user, "rgw_account", target, "manager_browser_data_access", browserSources);
    for (const mode of ["portal", "personal_iam", "account_root"] as const) {
      addRight(rows, user, "rgw_account", target, `browser_${mode}`, sourcesFor(link => link.browser_mode === mode), {
        selected: demoBrowserAccountMode(state, user, account) === mode,
        blocked_reason: mode === "account_root" && !settings.general.allow_shared_identity_access ? "shared_identity_disabled" : null,
      });
    }
  }
}

function addS3UserRows(rows: Map<string, AccessAuditRow>, state: DemoState, user: DemoUser, groups: UiGroup[]): void {
  for (const rgwUser of demoS3UserResources(state)) {
    const direct = user.s3_user_links?.find(link => link.s3_user_id === rgwUser.id);
    const inherited = groups.flatMap(group => group.s3_user_links
      .filter(link => link.s3_user_id === rgwUser.id)
      .map(link => ({ group, link })));
    const accessSources = [
      ...(direct && direct.manager_access !== false ? [directSource()] : []),
      ...inherited.filter(({ link }) => link.manager_access !== false).map(({ group }) => groupSource(group)),
    ];
    const browserSources = resolveDemoS3UserManagerBrowserAccess(state, rgwUser, user)
      .sources.map(managerBrowserAuditSource);
    const target = { id: rgwUser.id, name: rgwUser.name, identifier: rgwUser.rgw_user_uid };
    addRight(rows, user, "rgw_user", target, "rgw_user_access", accessSources);
    addRight(rows, user, "rgw_user", target, "manager_browser_data_access", browserSources);
    for (const mode of ["personal_key", "shared_key"] as const) {
      addRight(rows, user, "rgw_user", target, `browser_${mode}`, [
        ...(direct?.browser_mode === mode ? [directSource()] : []),
        ...inherited.filter(({ link }) => link.browser_mode === mode).map(({ group }) => groupSource(group)),
      ], {
        selected: demoBrowserS3UserMode(state, user, rgwUser.id) === mode,
        blocked_reason: mode === "shared_key" && !settings.general.allow_shared_identity_access ? "shared_identity_disabled" : null,
      });
    }
  }
}

function addConnectionRows(rows: Map<string, AccessAuditRow>, state: DemoState, user: DemoUser, groups: UiGroup[]): void {
  for (const connection of state.connections.filter(candidate => candidate.is_shared)) {
    const direct = connection.user_details.find(member => member.id === user.id);
    const inherited = groups.flatMap(group => connection.group_details
      .filter(candidate => candidate.id === group.id)
      .map(link => ({ group, link })));
    const target = { id: connection.id, name: connection.name, identifier: null };
    addRight(rows, user, "s3_connection", target, "shared_connection_access", [
      ...(direct && direct.manager_access !== false ? [directSource()] : []),
      ...inherited.filter(({ link }) => link.manager_access !== false).map(({ group }) => groupSource(group)),
    ]);
    addRight(rows, user, "s3_connection", target, "browser_connection", [
      ...(direct?.browser_access ? [directSource()] : []),
      ...inherited.filter(({ link }) => link.browser_access).map(({ group }) => groupSource(group)),
    ], { selected: connection.is_active && settings.general.shared_s3_connections_enabled });
  }
}

export function buildDemoAccessAuditRows(state: DemoState): AccessAuditRow[] {
  const rows = new Map<string, AccessAuditRow>();
  for (const user of state.users) {
    const groups = demoGroupsForUser(state, user.id);
    addPlatformRows(rows, user, groups);
    addAccountRows(rows, state, user);
    addS3UserRows(rows, state, user, groups);
    addConnectionRows(rows, state, user, groups);
  }
  return [...rows.values()];
}

export { listDemoS3Users };

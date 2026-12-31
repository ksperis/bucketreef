import type {
  EffectiveAccountAssociation,
  EffectiveAccountMembership,
  EffectiveS3ConnectionAssociation,
  EffectiveS3UserAssociation,
  EffectiveUserAccess,
  ManagerToolAccess,
  User,
  UserSummary,
  UiPrincipalStorageAssociationsOut,
} from "../api/users";
import type { AccountBrowserMode, S3UserBrowserMode } from "../api/accountAccess";
import type { UiGroup } from "../api/groups";
import { resolveDemoAccountGrant } from "./http";
import { resolveDemoAccountManagerBrowserAccess } from "./managerBrowserAccess";
import { demoS3UserResources } from "./s3Users";
import { demoGroupsForUser, settings, type DemoGroup, type DemoState, type DemoUser } from "./state";

const ACCOUNT_BROWSER_MODE_PRIORITY: Record<AccountBrowserMode, number> = {
  portal: 1,
  personal_iam: 2,
  account_root: 3,
};
const S3_USER_BROWSER_MODE_PRIORITY: Record<S3UserBrowserMode, number> = {
  personal_key: 1,
  shared_key: 2,
};

const MANAGER_TOOLS = [
  "bucket_compare",
  "bucket_integrity_check",
  "bucket_migration",
  "bucket_purge",
  "feature_rules",
] as const satisfies ReadonlyArray<keyof ManagerToolAccess>;

function hasFeatureGrant(
  user: DemoUser,
  groups: ReturnType<typeof demoGroupsForUser>,
  field: keyof Pick<
    DemoUser,
    | "can_access_ceph_admin"
    | "can_access_storage_ops"
    | "can_create_manual_private_connections"
    | "allow_multisite_endpoint_switching"
    | "browser_advanced_features_enabled"
  >,
): boolean {
  return Boolean(user[field] || groups.some(group => group[field]));
}

function managerToolAccess(
  user: DemoUser,
  groups: ReturnType<typeof demoGroupsForUser>,
): { effective: ManagerToolAccess; inherited: ManagerToolAccess } {
  const roleSupportsTools = user.role !== "ui_none";
  const effective = {} as ManagerToolAccess;
  const inherited = {} as ManagerToolAccess;
  for (const tool of MANAGER_TOOLS) {
    const policy = settings.manager.feature_policies[tool];
    const directGrant = Boolean(user.manager_tool_access?.[tool]);
    const groupGrant = groups.some(group => group.manager_tool_access[tool]);
    const enabled = roleSupportsTools
      && policy !== "disabled"
      && (policy === "default_on" || directGrant || groupGrant);
    effective[tool] = enabled;
    inherited[tool] = enabled && groupGrant;
  }
  return { effective, inherited };
}

function effectiveAccountLinks(state: DemoState, user: DemoUser): EffectiveAccountMembership[] {
  return state.accounts.flatMap(account => {
    const resolved = resolveDemoAccountGrant(state, account, user.id);
    if (!resolved.manager_role && !resolved.portal_role) return [];
    const direct = resolved.sources.find(source => source.kind === "direct")?.link;
    const groups = resolved.sources
      .filter(source => source.kind === "group")
      .map(source => ({
        group_id: source.group.id,
        group_name: source.group.name,
        manager_role: source.link.manager_role,
        portal_role: source.link.portal_role,
        allow_manager_browser_data_access: source.link.allow_manager_browser_data_access,
        determines_effective_manager_role: Boolean(
          source.link.manager_role
          && source.link.manager_role === resolved.manager_role,
        ),
        determines_effective_portal_role: Boolean(
          source.link.portal_role
          && source.link.portal_role === resolved.portal_role,
        ),
      }))
      .sort((left, right) => left.group_name.localeCompare(right.group_name) || left.group_id - right.group_id);
    const managerBrowserAllowed = resolveDemoAccountManagerBrowserAccess(
      state,
      account,
      user,
    ).allowed;
    return [{
      account_id: account.id,
      manager_role: resolved.manager_role,
      portal_role: resolved.portal_role,
      allow_manager_browser_data_access: managerBrowserAllowed,
      provenance: {
        direct_manager_role: direct?.manager_role ?? null,
        direct_portal_role: direct?.portal_role ?? null,
        direct_determines_effective_manager_role: Boolean(
          direct?.manager_role
          && direct.manager_role === resolved.manager_role,
        ),
        direct_determines_effective_portal_role: Boolean(
          direct?.portal_role
          && direct.portal_role === resolved.portal_role,
        ),
        direct_allow_manager_browser_data_access: direct?.allow_manager_browser_data_access ?? false,
        groups,
      },
    }];
  });
}

function effectiveAccountAssociations(
  state: DemoState,
  user: DemoUser,
): EffectiveAccountAssociation[] {
  const membershipById = new Map(
    effectiveAccountLinks(state, user).map((link) => [link.account_id, link]),
  );
  const modesByAccount = new Map<number, AccountBrowserMode>();
  const consider = (accountId: number, mode: AccountBrowserMode | null | undefined) => {
    if (!mode) return;
    const current = modesByAccount.get(accountId);
    if (!current || ACCOUNT_BROWSER_MODE_PRIORITY[mode] > ACCOUNT_BROWSER_MODE_PRIORITY[current]) {
      modesByAccount.set(accountId, mode);
    }
  };
  for (const link of user.account_links ?? []) consider(link.account_id, link.browser_mode);
  for (const group of demoGroupsForUser(state, user.id)) {
    for (const link of group.account_links ?? []) consider(link.account_id, link.browser_mode);
  }
  const accountIds = [...new Set([
    ...membershipById.keys(),
    ...modesByAccount.keys(),
  ])].sort((left, right) => left - right);
  return accountIds.map((accountId) => {
    const membership = membershipById.get(accountId);
    return {
      account_id: accountId,
      name: state.accounts.find(account => account.id === accountId)?.name ?? `Account #${accountId}`,
      manager_role: membership?.manager_role ?? null,
      portal_role: membership?.portal_role ?? null,
      allow_manager_browser_data_access: membership?.allow_manager_browser_data_access ?? false,
      browser_mode: modesByAccount.get(accountId) ?? null,
    };
  });
}

function effectiveS3UserAssociations(
  state: DemoState,
  user: DemoUser,
): EffectiveS3UserAssociation[] {
  const links = [
    ...(user.s3_user_links ?? []),
    ...demoGroupsForUser(state, user.id).flatMap(group => group.s3_user_links ?? []),
  ];
  const modesById = new Map<number, S3UserBrowserMode>();
  const consider = (s3UserId: number, mode: S3UserBrowserMode | null | undefined) => {
    if (!mode) return;
    const current = modesById.get(s3UserId);
    if (!current || S3_USER_BROWSER_MODE_PRIORITY[mode] > S3_USER_BROWSER_MODE_PRIORITY[current]) {
      modesById.set(s3UserId, mode);
    }
  };
  for (const link of links) consider(link.s3_user_id, link.browser_mode);
  const s3UserIds = [...new Set(links.map(link => link.s3_user_id))].sort((left, right) => left - right);
  const names = new Map(demoS3UserResources(state).map(rgwUser => [rgwUser.id, rgwUser.name]));
  return s3UserIds.map(s3UserId => ({
    id: s3UserId,
    name: names.get(s3UserId) ?? `S3 User #${s3UserId}`,
    manager_access: links.some(
      link => link.s3_user_id === s3UserId && link.manager_access,
    ),
    allow_manager_browser_data_access: links.some(
      link => link.s3_user_id === s3UserId && link.allow_manager_browser_data_access,
    ),
    browser_mode: modesById.get(s3UserId) ?? null,
  }));
}

function effectiveS3ConnectionAssociations(
  state: DemoState,
  user: DemoUser,
): EffectiveS3ConnectionAssociation[] {
  const groupIds = new Set(demoGroupsForUser(state, user.id).map(group => group.id));
  return state.connections
    .filter(connection => connection.is_shared)
    .flatMap(connection => {
      const links = [...connection.user_details.filter(member => member.id === user.id),
        ...connection.group_details.filter(group => groupIds.has(group.id))];
      if (links.length === 0) return [];
      return [{
        id: connection.id,
        name: connection.name,
        manager_access: links.some(link => link.manager_access),
        browser_access: links.some(link => link.browser_access),
      }];
    })
    .sort((left, right) => left.id - right.id);
}

function demoEffectiveAccess(state: DemoState, user: DemoUser): EffectiveUserAccess {
  const groups = demoGroupsForUser(state, user.id);
  const roleSupportsTools = user.role !== "ui_none";
  const tools = managerToolAccess(user, groups);
  const groupCephAdmin = groups.some(group => group.can_access_ceph_admin);
  const groupStorageOps = groups.some(group => group.can_access_storage_ops);
  const groupManualConnections = groups.some(group => group.can_create_manual_private_connections);
  const groupMultisiteSwitching = groups.some(group => group.allow_multisite_endpoint_switching);
  const groupBrowserAdvanced = groups.some(group => group.browser_advanced_features_enabled);
  return {
    can_access_ceph_admin: (user.role === "ui_admin" || user.role === "ui_superadmin")
      && hasFeatureGrant(user, groups, "can_access_ceph_admin"),
    can_access_storage_ops: roleSupportsTools
      && hasFeatureGrant(user, groups, "can_access_storage_ops"),
    can_create_manual_private_connections: roleSupportsTools
      && hasFeatureGrant(user, groups, "can_create_manual_private_connections"),
    allow_multisite_endpoint_switching: roleSupportsTools
      && hasFeatureGrant(user, groups, "allow_multisite_endpoint_switching"),
    group_can_access_ceph_admin:
      (user.role === "ui_admin" || user.role === "ui_superadmin") && groupCephAdmin,
    group_can_access_storage_ops: roleSupportsTools && groupStorageOps,
    group_can_create_manual_private_connections: roleSupportsTools && groupManualConnections,
    group_allow_multisite_endpoint_switching: roleSupportsTools && groupMultisiteSwitching,
    group_browser_advanced_features_enabled: groupBrowserAdvanced,
    has_owned_private_connections: state.connections.some(connection =>
      !connection.is_shared && connection.created_by_user_id === user.id),
    manager_tool_access: tools.effective,
    group_manager_tool_access: tools.inherited,
    browser_advanced_features_enabled: hasFeatureGrant(user, groups, "browser_advanced_features_enabled"),
    account_links: effectiveAccountLinks(state, user),
    account_associations: effectiveAccountAssociations(state, user),
    s3_user_associations: effectiveS3UserAssociations(state, user),
    s3_connection_associations: effectiveS3ConnectionAssociations(state, user),
  };
}

function demoPrincipalStorageAssociations(
  state: DemoState, principal: DemoUser | DemoGroup,
): Pick<UiPrincipalStorageAssociationsOut, "account_links" | "s3_user_links"> {
  return {
    account_links: principal.account_links.flatMap(link => {
      const account = state.accounts.find(candidate => candidate.id === link.account_id);
      if (!account) return [];
      const { account_id, manager_role, portal_role, browser_mode, allow_manager_browser_data_access } = link;
      return [{ account_id, manager_role, portal_role, browser_mode, allow_manager_browser_data_access,
        name: account.name, rgw_account_id: account.rgw_account_id }];
    }),
    s3_user_links: principal.s3_user_links.map(link => {
      const user = state.s3Users.find(candidate => candidate.id === link.s3_user_id);
      const { s3_user_id, manager_access, browser_mode, allow_manager_browser_data_access } = link;
      return { s3_user_id, manager_access, browser_mode, allow_manager_browser_data_access,
        name: user?.name || `S3 User #${s3_user_id}` };
    }),
  };
}

export function demoUserView(state: DemoState, user: DemoUser): User {
  return { ...user, ...demoPrincipalStorageAssociations(state, user), effective_access: demoEffectiveAccess(state, user) };
}

export function demoGroupView(state: DemoState, group: DemoGroup): UiGroup {
  return { ...group, ...demoPrincipalStorageAssociations(state, group) };
}

export function demoUserSummary(user: DemoUser): UserSummary {
  return {
    id: user.id,
    email: user.email,
    full_name: user.full_name,
    avatar: user.avatar,
    role: user.role,
  };
}

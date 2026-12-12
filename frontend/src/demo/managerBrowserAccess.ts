import type { FeaturePolicy } from "../api/featurePolicies";
import type { S3Account } from "../api/accounts";
import type { UiGroup } from "../api/groups";
import { resolveDemoAccountGrant } from "./http";
import { demoS3UserResources, type DemoS3UserResource } from "./s3Users";
import { demoGroupsForUser, settings, type DemoState, type DemoUser } from "./state";

export type DemoManagerBrowserAccessSource =
  | { kind: "direct" }
  | { kind: "group"; group: UiGroup }
  | { kind: "resource" | "platform" };

function resolveDemoManagerBrowserAutomaticAccess(
  policy: FeaturePolicy,
  override: boolean | null,
): { enabled: boolean; source: "resource" | "platform" | null } {
  if (policy === "disabled") return { enabled: false, source: null };
  if (override !== null) {
    return { enabled: override, source: override ? "resource" : null };
  }
  return {
    enabled: policy === "default_on",
    source: policy === "default_on" ? "platform" : null,
  };
}

function automaticSource(
  override: boolean | null,
  eligible: boolean,
): DemoManagerBrowserAccessSource[] {
  if (!eligible) return [];
  const automatic = resolveDemoManagerBrowserAutomaticAccess(
    settings.manager.feature_policies.manager_browser_data_access,
    override,
  );
  return automatic.enabled && automatic.source ? [{ kind: automatic.source }] : [];
}

export function resolveDemoAccountManagerBrowserAccess(
  state: DemoState,
  account: S3Account,
  user: DemoUser,
): { allowed: boolean; sources: DemoManagerBrowserAccessSource[] } {
  const resolved = resolveDemoAccountGrant(state, account, user.id);
  const explicit = resolved.sources
    .filter(source => source.link.manager_role === "account_administrator"
      && source.link.allow_manager_browser_data_access)
    .map<DemoManagerBrowserAccessSource>(source => source.kind === "direct"
      ? { kind: "direct" }
      : { kind: "group", group: source.group });
  const automatic = automaticSource(
    account.allow_manager_browser_data_access_for_all_admins,
    resolved.manager_role === "account_administrator",
  );
  const sources = [...explicit, ...automatic];
  return { allowed: sources.length > 0, sources };
}

export { demoS3UserResources };

export function resolveDemoS3UserManagerBrowserAccess(
  state: DemoState,
  rgwUser: DemoS3UserResource,
  user: DemoUser,
): { allowed: boolean; sources: DemoManagerBrowserAccessSource[] } {
  const groups = demoGroupsForUser(state, user.id);
  const direct = user.s3_user_links?.find(link => link.s3_user_id === rgwUser.id);
  const inherited = groups.flatMap(group => group.s3_user_links
    .filter(link => link.s3_user_id === rgwUser.id)
    .map(link => ({ group, link })));
  const explicit: DemoManagerBrowserAccessSource[] = [
    ...(direct?.manager_access && direct.allow_manager_browser_data_access ? [{ kind: "direct" as const }] : []),
    ...inherited
      .filter(({ link }) => link.manager_access && link.allow_manager_browser_data_access)
      .map(({ group }) => ({ kind: "group" as const, group })),
  ];
  const automatic = automaticSource(
    rgwUser.allow_manager_browser_data_access_for_all_admins,
    Boolean(direct?.manager_access || inherited.some(({ link }) => link.manager_access)),
  );
  const sources = [...explicit, ...automatic];
  return { allowed: sources.length > 0, sources };
}

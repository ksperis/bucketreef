import { afterEach, describe, expect, it } from "vitest";
import {
  demoS3UserResources,
  resolveDemoAccountManagerBrowserAccess,
  resolveDemoS3UserManagerBrowserAccess,
} from "./managerBrowserAccess";
import { createSeed, settings } from "./state";

const originalPolicy = settings.manager.feature_policies.manager_browser_data_access;

afterEach(() => {
  settings.manager.feature_policies.manager_browser_data_access = originalPolicy;
});

describe("demo Manager Browser access", () => {
  it("seeds every Account and RGW User association without Manager Browser data access", () => {
    const state = createSeed();
    const associationGrants = [
      ...state.users.flatMap(user => [
        ...user.account_links.map(link => link.allow_manager_browser_data_access),
        ...user.s3_user_links.map(link => link.allow_manager_browser_data_access),
      ]),
      ...state.groups.flatMap(group => [
        ...group.account_links.map(link => link.allow_manager_browser_data_access),
        ...group.s3_user_links.map(link => link.allow_manager_browser_data_access),
      ]),
      ...state.accounts.flatMap(account => [
        ...account.user_links.map(link => link.allow_manager_browser_data_access),
        ...account.group_links.map(link => link.allow_manager_browser_data_access),
      ]),
    ];

    expect(associationGrants.every(granted => granted === false)).toBe(true);
    expect(settings.general.browser_manager_enabled).toBe(false);
  });

  it("keeps explicit Account grants additive when the automatic policy is disabled", () => {
    const state = createSeed();
    const user = state.users[1];
    const account = state.accounts[0];
    for (const link of account.user_links) {
      if (link.user_id === user.id) link.allow_manager_browser_data_access = true;
    }
    for (const link of account.group_links) link.allow_manager_browser_data_access = true;
    settings.manager.feature_policies.manager_browser_data_access = "disabled";

    const access = resolveDemoAccountManagerBrowserAccess(state, account, user);

    expect(access.allowed).toBe(true);
    expect(access.sources.map(source => source.kind)).toEqual(["direct", "group"]);
  });

  it("resolves targeted and default-on Account automatic access with resource overrides", () => {
    const state = createSeed();
    const user = state.users[1];
    const account = state.accounts[0];
    for (const link of account.user_links) link.allow_manager_browser_data_access = false;
    for (const link of account.group_links) link.allow_manager_browser_data_access = false;

    settings.manager.feature_policies.manager_browser_data_access = "targeted";
    expect(resolveDemoAccountManagerBrowserAccess(state, account, user)).toEqual({
      allowed: false,
      sources: [],
    });

    account.allow_manager_browser_data_access_for_all_admins = true;
    expect(resolveDemoAccountManagerBrowserAccess(state, account, user).sources.map(source => source.kind))
      .toEqual(["resource"]);

    settings.manager.feature_policies.manager_browser_data_access = "default_on";
    account.allow_manager_browser_data_access_for_all_admins = null;
    expect(resolveDemoAccountManagerBrowserAccess(state, account, user).sources.map(source => source.kind))
      .toEqual(["platform"]);

    account.allow_manager_browser_data_access_for_all_admins = false;
    expect(resolveDemoAccountManagerBrowserAccess(state, account, user)).toEqual({
      allowed: false,
      sources: [],
    });
  });

  it("applies the same additive policy to RGW User grants", () => {
    const state = createSeed();
    const user = state.users[1];
    const account = state.accounts[0];
    const rgwUserId = account.id * 100;
    user.s3_user_links = [{ s3_user_id: rgwUserId, manager_access: true, allow_manager_browser_data_access: true }];

    settings.manager.feature_policies.manager_browser_data_access = "disabled";
    let rgwUser = demoS3UserResources(state).find(candidate => candidate.id === rgwUserId)!;
    expect(resolveDemoS3UserManagerBrowserAccess(state, rgwUser, user).sources.map(source => source.kind))
      .toEqual(["direct"]);

    user.s3_user_links[0].allow_manager_browser_data_access = false;
    settings.manager.feature_policies.manager_browser_data_access = "targeted";
    state.s3Users.find(candidate => candidate.id === rgwUserId)!.allow_manager_browser_data_access_for_all_admins = true;
    rgwUser = demoS3UserResources(state).find(candidate => candidate.id === rgwUserId)!;
    expect(resolveDemoS3UserManagerBrowserAccess(state, rgwUser, user).sources.map(source => source.kind))
      .toEqual(["resource"]);

    settings.manager.feature_policies.manager_browser_data_access = "default_on";
    state.s3Users.find(candidate => candidate.id === rgwUserId)!.allow_manager_browser_data_access_for_all_admins = null;
    rgwUser = demoS3UserResources(state).find(candidate => candidate.id === rgwUserId)!;
    expect(resolveDemoS3UserManagerBrowserAccess(state, rgwUser, user).sources.map(source => source.kind))
      .toEqual(["platform"]);

    state.s3Users.find(candidate => candidate.id === rgwUserId)!.allow_manager_browser_data_access_for_all_admins = false;
    user.s3_user_links[0].allow_manager_browser_data_access = true;
    rgwUser = demoS3UserResources(state).find(candidate => candidate.id === rgwUserId)!;
    expect(resolveDemoS3UserManagerBrowserAccess(state, rgwUser, user).sources.map(source => source.kind))
      .toEqual(["direct"]);
  });

  it("does not grant embedded Manager Browser access to a Browser-only RGW User association", () => {
    const state = createSeed();
    const user = state.users[1];
    const rgwUserId = state.accounts[0].id * 100;
    user.s3_user_links = [{ s3_user_id: rgwUserId, manager_access: false, browser_mode: "personal_key", allow_manager_browser_data_access: false }];
    settings.manager.feature_policies.manager_browser_data_access = "default_on";
    const rgwUser = demoS3UserResources(state).find(candidate => candidate.id === rgwUserId)!;
    expect(resolveDemoS3UserManagerBrowserAccess(state, rgwUser, user)).toEqual({ allowed: false, sources: [] });
  });
});

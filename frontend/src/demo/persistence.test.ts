import { describe, expect, it } from "vitest";
import { disableManagerBrowserAssociationGrants, removeRedundantPrincipalStorageDetails } from "./persistence";
import { createSeed } from "./state";

describe("demo persistence migrations", () => {
  it("drops redundant principal labels without changing direct grants", () => {
    const state = createSeed();
    const principals = [...state.users, ...state.groups];
    const original = JSON.parse(JSON.stringify(principals));
    for (const principal of principals) {
      Object.assign(principal, { account_details: [{ id: 1, name: "stale" }], s3_user_details: [{ id: 2, name: "stale" }] });
    }
    removeRedundantPrincipalStorageDetails(state);
    expect(JSON.parse(JSON.stringify(principals))).toEqual(original);
  });

  it("removes Manager Browser data-access grants from every Account and RGW User association", () => {
    const state = createSeed();
    for (const principal of [...state.users, ...state.groups]) {
      for (const link of principal.account_links) link.allow_manager_browser_data_access = true;
      for (const link of principal.s3_user_links) link.allow_manager_browser_data_access = true;
    }
    for (const account of state.accounts) {
      for (const link of [...account.user_links, ...account.group_links]) {
        link.allow_manager_browser_data_access = true;
      }
    }

    disableManagerBrowserAssociationGrants(state);

    expect(state.users.flatMap(user => [
      ...user.account_links.map(link => link.allow_manager_browser_data_access),
      ...user.s3_user_links.map(link => link.allow_manager_browser_data_access),
    ]).every(granted => granted === false)).toBe(true);
    expect(state.groups.flatMap(group => [
      ...group.account_links.map(link => link.allow_manager_browser_data_access),
      ...group.s3_user_links.map(link => link.allow_manager_browser_data_access),
    ]).every(granted => granted === false)).toBe(true);
    expect(state.accounts.flatMap(account => [
      ...account.user_links.map(link => link.allow_manager_browser_data_access),
      ...account.group_links.map(link => link.allow_manager_browser_data_access),
    ]).every(granted => granted === false)).toBe(true);
  });
});

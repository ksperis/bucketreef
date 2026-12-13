import { describe, expect, it } from "vitest";
import { disableManagerBrowserAssociationGrants } from "./persistence";
import { createSeed } from "./state";

describe("demo persistence migrations", () => {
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

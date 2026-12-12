/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { AccountAccessGrant } from "../../api/accountAccess";
import type { AccountMembership } from "../../api/users";

export type AdminAccountSelection = AccountAccessGrant & {
  id: number;
};

export function editableAccountLinks<T extends AccountAccessGrant>(links: T[], browserVisible: boolean): T[] {
  if (browserVisible) return links;
  return links.filter((link) => link.manager_role || link.portal_role)
    .map((link) => ({ ...link, browser_mode: undefined }));
}

export function accountMembershipsToSelections(
  links: AccountMembership[],
): AdminAccountSelection[] {
  return links.map((link) => ({
    id: Number(link.account_id),
    manager_role: link.manager_role,
    portal_role: link.portal_role,
    browser_mode: link.browser_mode,
    allow_manager_browser_data_access: link.allow_manager_browser_data_access,
  }));
}

export function accountSelectionsToMemberships(
  selections: AdminAccountSelection[],
): AccountMembership[] {
  return selections.map(({ id, ...access }) => ({
    account_id: id,
    ...access,
  }));
}

export type ManagerAccountRole = "account_administrator";
export type PortalAccountRole = "portal_user" | "portal_manager";
export type AccountBrowserMode = "portal" | "personal_iam" | "account_root";
export type S3UserBrowserMode = "personal_key" | "shared_key";
export type BrowserAccessMode = AccountBrowserMode | S3UserBrowserMode | "connection";

export type S3UserAccessGrant = {
  allow_manager_browser_data_access: boolean;
  manager_access: boolean;
  browser_mode?: S3UserBrowserMode | null;
};

export type ConnectionAccessGrant = {
  manager_access: boolean;
  browser_access: boolean;
};

export type AccountRoleGrant = {
  manager_role: ManagerAccountRole | null;
  portal_role: PortalAccountRole | null;
  allow_manager_browser_data_access: boolean;
};

export type AccountAccessGrant = AccountRoleGrant & {
  browser_mode?: AccountBrowserMode | null;
};

const ACCOUNT_ACCESS_REQUIRED_MESSAGE =
  "Choose at least one role for this association.";

export function getAccountAccessRequiredMessage(): string {
  return ACCOUNT_ACCESS_REQUIRED_MESSAGE;
}

export const MANAGER_ACCOUNT_ROLE_OPTIONS: Array<{
  value: ManagerAccountRole | "";
  label: string;
}> = [
  { value: "", label: "No Manager access" },
  { value: "account_administrator", label: "Account administrator" },
];

export const PORTAL_ACCOUNT_ROLE_OPTIONS: Array<{
  value: PortalAccountRole | "";
  label: string;
}> = [
  { value: "", label: "No Portal access" },
  { value: "portal_user", label: "Portal user" },
  { value: "portal_manager", label: "Portal manager" },
];

export function parseManagerAccountRole(value: string): ManagerAccountRole | null {
  if (value === "") return null;
  if (value === "account_administrator") return value;
  throw new Error(`Invalid Manager account role: ${value}`);
}

export function parsePortalAccountRole(value: string): PortalAccountRole | null {
  if (value === "") return null;
  if (value === "portal_user" || value === "portal_manager") return value;
  throw new Error(`Invalid Portal account role: ${value}`);
}

export function hasAccountAccessRole(grant: AccountAccessGrant): boolean {
  return grant.manager_role !== null || grant.portal_role !== null || Boolean(grant.browser_mode);
}

export function defaultAccountAccessGrant(): AccountAccessGrant {
  return { manager_role: null, portal_role: null, allow_manager_browser_data_access: false };
}

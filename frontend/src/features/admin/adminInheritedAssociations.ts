/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import type { AccessAuditRow, AccessAuditRightCode, AccessAuditScope } from "../../api/accessAudit";
import type { AccountBrowserMode, BrowserAccessMode, S3UserBrowserMode } from "../../api/accountAccess";

export type AdminInheritedGroupSource = {
  id: number;
  name: string | null;
};

/** Rights a single UI group grants to one resource; rendered as its own row. */
export type AdminInheritedGroupAssociation = {
  group: AdminInheritedGroupSource;
  manager: boolean;
  portalRole?: "portal_manager" | "portal_user";
  /** Highest-priority persisted browser mode granted by this group, if any. */
  browserMode?: BrowserAccessMode | null;
};

export type AdminInheritedAssociation = {
  id: number;
  /** Label resolved by the access audit; callers prefer their own catalog labels. */
  label: string;
  entries: AdminInheritedGroupAssociation[];
};

export type AdminInheritedAssociations = {
  accounts: Map<number, AdminInheritedAssociation>;
  s3Users: Map<number, AdminInheritedAssociation>;
  connections: Map<number, AdminInheritedAssociation>;
};

/** Mirrors the backend BROWSER_MODE_PRIORITY used by the persisted-grant projections. */
const ACCOUNT_BROWSER_MODE_PRIORITY: Record<AccountBrowserMode, number> = {
  portal: 1,
  personal_iam: 2,
  account_root: 3,
};

const S3_USER_BROWSER_MODE_PRIORITY: Record<S3UserBrowserMode, number> = {
  personal_key: 1,
  shared_key: 2,
};

const ACCOUNT_BROWSER_MODES: Record<string, AccountBrowserMode> = {
  browser_portal: "portal",
  browser_personal_iam: "personal_iam",
  browser_account_root: "account_root",
};

const S3_USER_BROWSER_MODES: Record<string, S3UserBrowserMode> = {
  browser_personal_key: "personal_key",
  browser_shared_key: "shared_key",
};

function keepHighestPriority<T extends string>(
  current: T | null | undefined,
  candidate: T | null | undefined,
  priority: Record<string, number>,
): T | null | undefined {
  if (candidate == null) return current;
  if (current == null) return candidate;
  return (priority[candidate] ?? 0) >= (priority[current] ?? 0) ? candidate : current;
}

function applyAuditRight(
  entry: AdminInheritedGroupAssociation,
  scope: AccessAuditScope,
  code: AccessAuditRightCode,
): void {
  if (scope === "rgw_account") {
    if (code === "account_administrator") entry.manager = true;
    if (code === "portal_manager") entry.portalRole = "portal_manager";
    if (code === "portal_user" && entry.portalRole == null) entry.portalRole = "portal_user";
    const mode = ACCOUNT_BROWSER_MODES[code];
    if (mode) {
      entry.browserMode = keepHighestPriority(entry.browserMode, mode, ACCOUNT_BROWSER_MODE_PRIORITY);
    }
    return;
  }
  if (scope === "rgw_user") {
    if (code === "rgw_user_access") entry.manager = true;
    const mode = S3_USER_BROWSER_MODES[code];
    if (mode) {
      entry.browserMode = keepHighestPriority(entry.browserMode, mode, S3_USER_BROWSER_MODE_PRIORITY);
    }
    return;
  }
  if (scope === "s3_connection") {
    if (code === "shared_connection_access") entry.manager = true;
    if (code === "browser_connection") entry.browserMode = "connection";
  }
}

/**
 * Projects access-audit rows of a single UI user into per-resource inherited
 * (group-sourced) associations, one entry per contributing UI group. Resources
 * granted only through direct links are omitted: the association editor
 * already renders those.
 */
export function buildAdminInheritedAssociations(
  rows: readonly AccessAuditRow[],
): AdminInheritedAssociations {
  const buckets: AdminInheritedAssociations = {
    accounts: new Map(),
    s3Users: new Map(),
    connections: new Map(),
  };
  for (const row of rows) {
    if (row.scope === "platform") continue;
    const targetId = row.target.id;
    if (targetId == null) continue;
    const bucket = row.scope === "rgw_account"
      ? buckets.accounts
      : row.scope === "rgw_user"
        ? buckets.s3Users
        : buckets.connections;
    const rowGroups = new Map<number, AdminInheritedGroupSource>();
    for (const right of row.rights) {
      for (const source of right.sources) {
        if (source.kind !== "group" || source.group_id == null) continue;
        const existing = rowGroups.get(source.group_id);
        if (!existing || (!existing.name && source.group_name)) {
          rowGroups.set(source.group_id, { id: source.group_id, name: source.group_name });
        }
      }
    }
    if (rowGroups.size === 0) continue;
    let entry = bucket.get(targetId);
    if (!entry) {
      entry = { id: targetId, label: row.target.name, entries: [] };
      bucket.set(targetId, entry);
    }
    for (const group of rowGroups.values()) {
      let groupEntry = entry.entries.find((candidate) => candidate.group.id === group.id);
      if (!groupEntry) {
        groupEntry = { group, manager: false, browserMode: null };
        entry.entries.push(groupEntry);
      } else if (!groupEntry.group.name && group.name) {
        groupEntry.group = group;
      }
      for (const right of row.rights) {
        const granted = right.sources.some(
          (source) => source.kind === "group" && source.group_id === group.id,
        );
        if (!granted) continue;
        applyAuditRight(groupEntry, row.scope, right.code);
      }
    }
    if (!entry.label && row.target.name) entry.label = row.target.name;
  }
  return buckets;
}

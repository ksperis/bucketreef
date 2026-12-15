/* Copyright (c) 2026 Laurent Barbe. Licensed under the Apache License, Version 2.0. */
import type { S3Account } from "../api/accounts";
import type { DemoState } from "./state";

export function resolveDemoAccountGrant(state: DemoState, account: S3Account, userId: number) {
  const direct = account.user_links.find(link => link.user_id === userId);
  const inherited = account.group_links.flatMap(link => {
    const group = state.groups.find(candidate => candidate.id === link.group_id && candidate.user_details?.some(user => user.id === userId));
    return group ? [{ kind: "group" as const, group, link }] : [];
  });
  const sources = [
    ...(direct ? [{ kind: "direct" as const, link: direct }] : []),
    ...inherited,
  ];
  const grants = sources.map(source => source.link);
  return {
    manager_role: grants.some(l => l.manager_role === "account_administrator") ? "account_administrator" as const : null,
    portal_role: grants.some(l => l.portal_role === "portal_manager") ? "portal_manager" as const : grants.some(l => l.portal_role === "portal_user") ? "portal_user" as const : null,
    sources,
  };
}

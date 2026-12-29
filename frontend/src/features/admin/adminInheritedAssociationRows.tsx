/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import type { ReactNode } from "react";

import { ListActionLink, ListActions, ListBadge } from "../../components/list/ListControls";
import { buildAdminPrincipalEditHref } from "./adminPrincipalEditLink";
import type { AdminInheritedAssociation, AdminInheritedGroupSource } from "./adminInheritedAssociations";
import type { AdminUnifiedAssociationRow } from "./AdminUnifiedAssociations";
import type { UserText } from "./userMessage";

function groupName(group: AdminInheritedGroupSource, text: UserText): string {
  return group.name ?? text("groupById", { id: group.id });
}

/** Provenance badges shown next to a resource that a UI group also grants. */
export function inheritedGroupBadges(
  entry: AdminInheritedAssociation,
  { also }: { also: boolean },
  text: UserText,
): ReactNode[] {
  return entry.groups.map((group) => (
    <ListBadge key={group.id} tone="info" className="whitespace-nowrap">
      {also
        ? text("alsoViaUiGroup", { name: groupName(group, text) })
        : text("viaUiGroup", { name: groupName(group, text) })}
    </ListBadge>
  ));
}

/** Read-only replacement for the Advanced/Remove actions on inherited rows. */
export function InheritedGroupEditActions({
  groups,
  text,
}: {
  groups: AdminInheritedGroupSource[];
  text: UserText;
}) {
  return (
    <ListActions>
      {groups.map((group) => {
        const name = groupName(group, text);
        const ariaLabel = text("editGroupAria", { name });
        return (
          <ListActionLink
            key={group.id}
            to={buildAdminPrincipalEditHref({ id: group.id, kind: "group", search: "" })}
            aria-label={ariaLabel}
            title={ariaLabel}
          >
            {groups.length === 1 ? text("editGroup") : name}
          </ListActionLink>
        );
      })}
    </ListActions>
  );
}

type InheritedAssociationRowOptions = {
  key: string;
  label: string;
  typeLabel: string;
  entry: AdminInheritedAssociation;
  managerLabel: string | null;
  portalLabel?: string | null;
  browserLabel: string | null;
  text: UserText;
};

/** Builds a read-only table row for an association granted only through UI groups. */
export function buildInheritedAssociationRow({
  key,
  label,
  typeLabel,
  entry,
  managerLabel,
  portalLabel,
  browserLabel,
  text,
}: InheritedAssociationRowOptions): AdminUnifiedAssociationRow {
  return {
    key,
    resource: (
      <span className="flex min-w-0 flex-wrap items-center gap-1.5">
        <span>{label}</span>
        {inheritedGroupBadges(entry, { also: false }, text)}
      </span>
    ),
    type: typeLabel,
    manager: managerLabel,
    portal: portalLabel ?? null,
    browser: browserLabel,
    browserUngated: browserLabel != null,
    actions: <InheritedGroupEditActions groups={entry.groups} text={text} />,
  };
}

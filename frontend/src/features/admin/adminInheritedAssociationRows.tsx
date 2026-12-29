/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { ListActionLink, ListActions, ListBadge } from "../../components/list/ListControls";
import { buildAdminPrincipalEditHref } from "./adminPrincipalEditLink";
import type { AdminInheritedGroupAssociation, AdminInheritedGroupSource } from "./adminInheritedAssociations";
import type { AdminUnifiedAssociationRow } from "./AdminUnifiedAssociations";
import type { UserText } from "./userMessage";

function groupName(group: AdminInheritedGroupSource, text: UserText): string {
  return group.name ?? text("groupById", { id: group.id });
}

/** Builds a read-only table row for associations granted by one UI group. */
export function buildInheritedAssociationRow({
  key,
  resourceKey,
  label,
  typeLabel,
  entry,
  managerLabel,
  portalLabel,
  browserLabel,
  text,
}: {
  key: string;
  resourceKey: string;
  label: string;
  typeLabel: string;
  entry: AdminInheritedGroupAssociation;
  managerLabel: string | null;
  portalLabel?: string | null;
  browserLabel: string | null;
  text: UserText;
}): AdminUnifiedAssociationRow {
  const name = groupName(entry.group, text);
  const ariaLabel = text("editGroupAria", { name });
  return {
    key,
    resourceKey,
    resource: (
      <span className="flex min-w-0 flex-wrap items-center gap-1.5">
        <span>{label}</span>
        <ListBadge tone="info" className="whitespace-nowrap">
          {text("viaUiGroup", { name })}
        </ListBadge>
      </span>
    ),
    type: typeLabel,
    manager: managerLabel,
    portal: portalLabel ?? null,
    browser: browserLabel,
    browserUngated: browserLabel != null,
    actions: (
      <ListActions>
        <ListActionLink
          to={buildAdminPrincipalEditHref({ id: entry.group.id, kind: "group", search: "" })}
          aria-label={ariaLabel}
          title={ariaLabel}
        >
          {text("editGroup")}
        </ListActionLink>
      </ListActions>
    ),
  };
}

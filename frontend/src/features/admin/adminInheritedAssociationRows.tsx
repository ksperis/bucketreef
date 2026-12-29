/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { ListActionLink, ListActions, ListBadge } from "../../components/list/ListControls";
import UiSelect from "../../components/ui/UiSelect";
import { buildAdminPrincipalEditHref } from "./adminPrincipalEditLink";
import type { AdminInheritedGroupAssociation, AdminInheritedGroupSource } from "./adminInheritedAssociations";
import type { AdminUnifiedAssociationRow } from "./AdminUnifiedAssociations";
import type { UserText } from "./userMessage";

function groupName(group: AdminInheritedGroupSource, text: UserText): string {
  return group.name ?? text("groupById", { id: group.id });
}

/** Neutral styling for read-only selects showing persisted (inherited) rights. */
const readOnlyAccessClass =
  "cursor-not-allowed border-slate-300 bg-slate-50 font-medium text-slate-600 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300";

/**
 * Disabled single-option select keeping inherited or non-selectable rights
 * visually aligned with the editable role selectors of direct rows.
 */
export function ReadOnlyAccessSelect({
  ariaLabel,
  value,
  fieldClassName,
}: {
  ariaLabel: string;
  value: string;
  fieldClassName?: string;
}) {
  return (
    <UiSelect
      size="compact"
      disabled
      aria-label={ariaLabel}
      fieldClassName={fieldClassName}
      className={readOnlyAccessClass}
      defaultValue={value}
    >
      <option value={value}>{value}</option>
    </UiSelect>
  );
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
    manager: managerLabel
      ? <ReadOnlyAccessSelect ariaLabel={`Manager role for ${label}`} value={managerLabel} fieldClassName="w-full md:w-48" />
      : null,
    portal: portalLabel
      ? <ReadOnlyAccessSelect ariaLabel={`Portal role for ${label}`} value={portalLabel} fieldClassName="w-full md:w-44" />
      : null,
    browser: browserLabel
      ? <ReadOnlyAccessSelect ariaLabel={`Browser access · ${label}`} value={browserLabel} fieldClassName="w-full md:min-w-36" />
      : null,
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

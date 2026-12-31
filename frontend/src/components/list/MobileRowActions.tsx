/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import type { ComponentPropsWithoutRef, MouseEvent } from "react";
import { useNavigate, type NavigateFunction } from "react-router-dom";
import { interpolateText, useI18n } from "../../i18n";
import UiActionMenu, { type UiActionMenuItem } from "../ui/UiActionMenu";
import { ListActionLink } from "./ListControls";
import { getDefaultActionRow } from "./defaultRowAction";

export type MobileRowAction = Omit<UiActionMenuItem, "onSelect"> & { isDefault?: boolean } & (
  { to: string; onSelect?: never } | { onSelect: () => void; to?: never }
);
export type MobileRowTriggerAttributes = {
  "data-ceph-admin-configure-row-key"?: string;
  "aria-current"?: "true";
};

function runAction(action: MobileRowAction, navigate: NavigateFunction) {
  if (action.to !== undefined) navigate(action.to);
  else action.onSelect();
}

export function MobileDefaultActionRow({
  action, onClick, ...attributes
}: ComponentPropsWithoutRef<"tr"> & { action?: MobileRowAction }) {
  const navigate = useNavigate();
  const enabled = Boolean(action && !action.disabled);

  function handleClick(event: MouseEvent<HTMLTableRowElement>) {
    onClick?.(event);
    if (!action || getDefaultActionRow(event) !== event.currentTarget) return;
    event.preventDefault();
    runAction(action, navigate);
  }

  return <tr {...attributes} data-mobile-default-action={enabled || undefined} onClick={enabled ? handleClick : onClick} />;
}

export default function MobileRowActions({ actions, triggerAttributes, rowLabel }: {
  actions: MobileRowAction[];
  triggerAttributes?: MobileRowTriggerAttributes;
  /** Row identity, so the trigger and the sheet name their target. */
  rowLabel?: string;
}) {
  const navigate = useNavigate();
  const { t } = useI18n();
  if (!actions.length) return null;
  const single = actions.length === 1 ? actions[0] : undefined;
  if (single?.to && !single.disabled) {
    return (
      <ListActionLink
        to={single.to}
        iconOnly
        variant="ghost"
        aria-label={rowLabel ? `${single.label} ${rowLabel}` : single.label}
        title={rowLabel ? `${single.label} ${rowLabel}` : single.label}
      >
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
          <path d="m9 6 6 6-6 6" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </ListActionLink>
    );
  }
  return (
    <UiActionMenu
      presentation="bottom-sheet"
      ariaLabel={
        rowLabel
          ? interpolateText(
              t({
                en: "More actions for {target}",
                fr: "Plus d’actions pour {target}",
                de: "Weitere Aktionen für {target}",
                zh: "{target} 的更多操作",
              }),
              { target: rowLabel },
            )
          : t({ en: "More actions", fr: "Plus d’actions", de: "Weitere Aktionen", zh: "更多操作" })
      }
      trigger={<span aria-hidden="true">⋮</span>}
      triggerClassName="ui-list-action ui-list-action-icon ui-list-action-ghost"
      triggerAttributes={triggerAttributes}
      sections={[{
        id: "actions",
        items: actions.map((action) => ({
          ...action,
          onSelect: () => runAction(action, navigate),
        })),
      }]}
    />
  );
}

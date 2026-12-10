/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import type { MouseEvent } from "react";

const interactiveRowTargetSelector = [
  "a[href]",
  "button",
  "input",
  "select",
  "textarea",
  "label",
  "summary",
  "[contenteditable='true']",
  "[data-table-row-click-ignore='true']",
  "[role='button']",
  "[role='link']",
  "[role='checkbox']",
  "[role='switch']",
  "[role='menuitem']",
  "[role='menuitemcheckbox']",
  "[role='menuitemradio']",
  "[role='option']",
  "[role='radio']",
  "[role='tab']",
  "[role='textbox']",
  "[role='searchbox']",
  "[role='treeitem']",
  "[role='combobox']",
  "[role='scrollbar']",
  "[role='slider']",
  "[role='spinbutton']",
  "[aria-controls]",
  "[aria-expanded]",
  "[aria-haspopup]",
  "[tabindex]:not([tabindex='-1'])",
].join(",");

export function getDefaultActionRow(event: MouseEvent<HTMLTableSectionElement | HTMLTableRowElement>) {
  const { target } = event;
  if (event.defaultPrevented || !(target instanceof Element)) return null;

  const row = target.closest("tr");
  if (!row || row.dataset.expandedRow === "true" || !event.currentTarget.contains(row)) return null;
  const interactiveTarget = target.closest(interactiveRowTargetSelector);
  if (interactiveTarget && row.contains(interactiveTarget)) return null;

  const selection = target.ownerDocument.defaultView?.getSelection();
  if (selection && !selection.isCollapsed) return null;

  return row;
}

export const dataTableDefaultActionProps = {
  "data-table-default-action": "true",
} as const;

export function handleDefaultRowAction(event: MouseEvent<HTMLTableSectionElement>) {
  const action = getDefaultActionRow(event)?.querySelector<HTMLElement>("[data-table-default-action='true']");
  if (!action || action.matches(":disabled, [aria-disabled='true']")) return;
  action.click();
}

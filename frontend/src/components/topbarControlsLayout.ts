/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import type { ReactNode } from "react";

type TopbarControlId = "workspace" | "account" | "organization" | "endpoint" | "region" | "destination";

export type TopbarControlRenderMode = "icon" | "icon_label";

export type TopbarControlDescriptor = {
  id: TopbarControlId;
  icon: ReactNode;
  selectedLabel: string | null;
  priority: number;
  estimatedIconWidth: number;
  estimatedLabelWidth: number;
  keepLabel?: boolean;
  renderControl: (mode: TopbarControlRenderMode) => ReactNode;
};

export const TOPBAR_CONTROL_GAP = 8;

type TopbarControlSize = {
  id: TopbarControlId;
  iconWidth: number;
  labelWidth: number;
  preferredWidth: number;
  keepLabel?: boolean;
};

/** Controls arrive in the order in which their labels should be kept. */
export function sizeTopbarControls(controls: TopbarControlSize[], availableWidth: number, profileWidth: number) {
  const gapWidth = Math.max(0, controls.length - 1) * TOPBAR_CONTROL_GAP;
  const preferredWidth = controls.reduce((width, control) => width + control.preferredWidth, gapWidth);
  const showProfileDetails = preferredWidth + profileWidth <= availableWidth;
  const row = controls.map((control) => ({
    ...control,
    width: control.keepLabel ? control.labelWidth : control.iconWidth,
    mode: (control.keepLabel ? "icon_label" : "icon") as TopbarControlRenderMode,
  }));
  let remainingWidth = availableWidth - (showProfileDetails ? profileWidth : 0)
    - row.reduce((width, control) => width + control.width, gapWidth);

  if (remainingWidth < 0) return { row, fits: false, showProfileDetails };

  for (const control of row) {
    if (control.mode === "icon_label") continue;
    const extraWidth = control.labelWidth - control.width;
    if (extraWidth > remainingWidth) break;
    control.mode = "icon_label";
    control.width += extraWidth;
    remainingWidth -= extraWidth;
  }

  for (const control of row) {
    if (control.mode === "icon") continue;
    const extraWidth = Math.min(remainingWidth, control.preferredWidth - control.width);
    control.width += extraWidth;
    remainingWidth -= extraWidth;
  }

  return { row, fits: true, showProfileDetails };
}

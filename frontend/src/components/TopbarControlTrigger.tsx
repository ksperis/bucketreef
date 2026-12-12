/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { ReactNode, useId, type KeyboardEvent as ReactKeyboardEvent, type MouseEvent as ReactMouseEvent, type Ref } from "react";
import { ChevronDownIcon } from "./topbarIcons";

type TopbarControlTriggerProps = {
  mode: "icon" | "icon_label";
  label: string;
  value: string;
  icon?: ReactNode;
  open?: boolean;
  disabled?: boolean;
  ariaLabel: string;
  listboxId?: string;
  title?: string;
  rightAddon?: ReactNode;
  onClick?: (event: ReactMouseEvent<HTMLButtonElement>) => void;
  onKeyDown?: (event: ReactKeyboardEvent<HTMLButtonElement>) => void;
  className?: string;
  iconModeClassName?: string;
  iconSlotClassName?: string;
  buttonRef?: Ref<HTMLButtonElement>;
};

type TopbarStaticControlProps = {
  mode: "icon" | "icon_label";
  label: string;
  value: string;
  icon?: ReactNode;
  ariaLabel: string;
  title?: string;
  className?: string;
  valueClassName?: string;
  iconSlotClassName?: string;
};

export default function TopbarControlTrigger({
  mode,
  label,
  value,
  icon,
  open = false,
  disabled = false,
  ariaLabel,
  listboxId,
  title,
  rightAddon,
  onClick,
  onKeyDown,
  className,
  iconModeClassName,
  iconSlotClassName,
  buttonRef,
}: TopbarControlTriggerProps) {
  const iconOnly = mode === "icon";
  const valueId = useId();

  return (
    <button
      ref={buttonRef}
      type="button"
      aria-label={ariaLabel}
      aria-describedby={iconOnly ? valueId : undefined}
      aria-haspopup={listboxId ? "listbox" : undefined}
      aria-expanded={listboxId ? open : undefined}
      aria-controls={open ? listboxId : undefined}
      title={title}
      disabled={disabled}
      onClick={onClick}
      onKeyDown={onKeyDown}
      className={
        className ??
        `shell-control shell-touch-target shell-topbar-trigger rounded-lg ${
          iconOnly ? iconModeClassName ?? "shell-topbar-trigger-icon h-9 w-9" : "shell-topbar-trigger-label h-10"
        } ${open ? "shell-control-active" : ""}`
      }
    >
      {iconOnly ? (
        <>
          <span className="shell-icon-muted">{icon}</span>
          <span id={valueId} className="sr-only">{value}</span>
        </>
      ) : (
        <>
          {icon ? (
            <span
              data-slot="topbar-control-icon"
              className={
                iconSlotClassName ??
                "shell-menu-muted shell-icon-muted shell-topbar-control-icon"
              }
            >
              {icon}
            </span>
          ) : null}
          <div className="shell-topbar-control-copy">
            <span className="shell-muted-text shell-topbar-control-label font-medium">{label}</span>
            <span
              data-slot="topbar-trigger-value"
              className="shell-topbar-control-value"
            >
              {value}
            </span>
          </div>
          {rightAddon ? (
            <div
              data-slot="topbar-trigger-addon"
              className="shell-topbar-trigger-addon"
            >
              {rightAddon}
            </div>
          ) : null}
          <ChevronDownIcon
            className={`shell-icon-muted shell-topbar-trigger-chevron ${open ? "rotate-180" : ""}`}
          />
        </>
      )}
    </button>
  );
}

export function TopbarStaticControl({
  mode,
  label,
  value,
  icon,
  ariaLabel,
  title,
  className,
  valueClassName,
  iconSlotClassName,
}: TopbarStaticControlProps) {
  const iconOnly = mode === "icon";
  const controlClassName = `shell-control-static shell-touch-target shell-topbar-static rounded-lg ${
    iconOnly ? "shell-topbar-static-icon h-9 w-9" : "shell-topbar-static-label h-10"
  } ${className ?? ""}`;

  if (iconOnly) {
    return (
      <div role="group" aria-label={ariaLabel} title={title ?? value} className={controlClassName}>
        <span className="shell-icon-muted" aria-hidden="true">{icon}</span>
        <span className="sr-only">{value}</span>
      </div>
    );
  }

  return (
    <div role="group" aria-label={ariaLabel} title={title ?? value} className={controlClassName}>
      {icon ? (
        <span
          data-slot="topbar-control-icon"
          className={
            iconSlotClassName ??
            "shell-menu-muted shell-icon-muted shell-topbar-control-icon"
          }
        >
          {icon}
        </span>
      ) : null}
      <div className="shell-topbar-control-copy">
        <span className="shell-muted-text shell-topbar-control-label font-medium">{label}</span>
        <span
          data-slot="topbar-static-value"
          className={`shell-topbar-control-value ${valueClassName ?? ""}`}
        >
          {value}
        </span>
      </div>
    </div>
  );
}

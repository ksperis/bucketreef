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
        `shell-control shell-touch-target inline-flex items-center rounded-lg border text-left transition focus:outline-none focus-visible:ring-2 focus-visible:ring-primary-400 disabled:cursor-not-allowed disabled:opacity-60 ${
          iconOnly ? iconModeClassName ?? "h-9 w-9 justify-center px-0" : "h-10 w-full gap-2.5 px-3"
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
                "shell-menu-muted shell-icon-muted flex h-6 w-6 shrink-0 items-center justify-center rounded-md"
              }
            >
              {icon}
            </span>
          ) : null}
          <div className="min-w-0 flex-1 leading-tight">
            <span className="shell-muted-text block truncate text-[10px] font-medium">{label}</span>
            <span
              data-slot="topbar-trigger-value"
              className="mt-0.5 block min-w-0 truncate text-[12px] font-semibold leading-4 text-[var(--shell-text)]"
            >
              {value}
            </span>
          </div>
          {rightAddon ? (
            <div
              data-slot="topbar-trigger-addon"
              className="ml-1.5 flex min-w-0 max-w-[12rem] shrink-0 items-center overflow-hidden"
            >
              {rightAddon}
            </div>
          ) : null}
          <ChevronDownIcon
            className={`shell-icon-muted h-4 w-4 shrink-0 transition-transform ${open ? "rotate-180" : ""}`}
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
  const controlClassName = `shell-control-static shell-touch-target inline-flex items-center rounded-lg border text-left ${
    iconOnly ? "h-9 w-9 justify-center px-0" : "h-10 min-w-[12rem] gap-2.5 px-3"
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
            "shell-menu-muted shell-icon-muted flex h-6 w-6 shrink-0 items-center justify-center rounded-md"
          }
        >
          {icon}
        </span>
      ) : null}
      <div className="min-w-0 flex-1 leading-tight">
        <span className="shell-muted-text block truncate text-[10px] font-medium">{label}</span>
        <span
          data-slot="topbar-static-value"
          className={`mt-0.5 block min-w-0 truncate text-[12px] font-semibold leading-4 text-[var(--shell-text)] ${
            valueClassName ?? ""
          }`}
        >
          {value}
        </span>
      </div>
    </div>
  );
}

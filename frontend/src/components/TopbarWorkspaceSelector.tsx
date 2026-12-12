/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import {
  type KeyboardEvent as ReactKeyboardEvent,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";

import type { WorkspaceSwitcherModel } from "./EnvironmentSwitcher";
import type { TopbarControlRenderMode } from "./topbarControlsLayout";
import TopbarControlTrigger, { TopbarStaticControl } from "./TopbarControlTrigger";
import { CheckIcon, WorkspaceIcon } from "./topbarIcons";
import AnchoredPortalMenu from "./ui/AnchoredPortalMenu";
import { useDismissibleLayer } from "./ui/useDismissibleLayer";
import { useShellI18n, type ShellText } from "./shellMessages";

type TopbarWorkspaceSelectorProps = {
  section?: string;
  workspaceSwitcher?: WorkspaceSwitcherModel | null;
  mode?: TopbarControlRenderMode;
};

function compactWorkspaceLabel(label: string | null | undefined, text: ShellText): string {
  const normalized = (label ?? "").replace(/\s*\([^)]*\)\s*$/, "").trim();
  if (!normalized) return text("workspace");
  if (normalized.toLowerCase() === "administration") return text("admin");
  return normalized;
}

export default function TopbarWorkspaceSelector({
  section,
  workspaceSwitcher,
  mode = "icon_label",
}: TopbarWorkspaceSelectorProps) {
  const { text } = useShellI18n();
  const [menuOpen, setMenuOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuSurfaceRef = useRef<HTMLDivElement | null>(null);
  const listboxRef = useRef<HTMLDivElement | null>(null);
  const listboxId = useId();

  const options = useMemo(() => workspaceSwitcher?.options ?? [], [workspaceSwitcher]);
  const selectedIndex = useMemo(() => {
    if (!workspaceSwitcher) return -1;
    return options.findIndex((option) => option.value === workspaceSwitcher.currentWorkspaceId);
  }, [options, workspaceSwitcher]);

  useDismissibleLayer({
    open: menuOpen,
    insideRefs: [triggerRef, menuSurfaceRef],
    onDismiss: (reason) => {
      setMenuOpen(false);
      if (reason === "escape") triggerRef.current?.focus();
    },
    preventEscapeDefault: true,
  });

  useEffect(() => {
    if (!menuOpen) return;
    setActiveIndex(selectedIndex >= 0 ? selectedIndex : options.length > 0 ? 0 : -1);
    requestAnimationFrame(() => {
      listboxRef.current?.focus();
    });
  }, [menuOpen, options.length, selectedIndex]);

  useEffect(() => {
    if (!menuOpen) return;
    if (options.length === 0) {
      setActiveIndex(-1);
      return;
    }
    if (activeIndex < 0 || activeIndex >= options.length) {
      setActiveIndex(0);
    }
  }, [activeIndex, menuOpen, options.length]);

  const activateByIndex = (index: number) => {
    if (!workspaceSwitcher) return;
    if (index < 0 || index >= options.length) return;
    const option = options[index];
    setMenuOpen(false);
    if (option.value !== workspaceSwitcher.currentWorkspaceId) {
      workspaceSwitcher.onChange(option.value);
    }
    triggerRef.current?.focus();
  };

  const handleListboxKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Escape") {
      event.preventDefault();
      setMenuOpen(false);
      triggerRef.current?.focus();
      return;
    }
    if (event.key === "Tab") {
      setMenuOpen(false);
      return;
    }
    if (options.length === 0) return;

    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActiveIndex((current) => (current < 0 ? 0 : (current + 1) % options.length));
      return;
    }
    if (event.key === "ArrowUp") {
      event.preventDefault();
      setActiveIndex((current) =>
        current < 0 ? options.length - 1 : (current - 1 + options.length) % options.length
      );
      return;
    }
    if (event.key === "Home") {
      event.preventDefault();
      setActiveIndex(0);
      return;
    }
    if (event.key === "End") {
      event.preventDefault();
      setActiveIndex(options.length - 1);
      return;
    }
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      if (activeIndex >= 0) activateByIndex(activeIndex);
    }
  };

  const label = text("workspace");
  const value = compactWorkspaceLabel(workspaceSwitcher?.currentWorkspaceLabel ?? section, text);

  if (!workspaceSwitcher) {
    return (
      <div className="shell-workspace-selector">
        <TopbarStaticControl
          mode={mode}
          label={label}
          value={value}
          icon={mode === "icon" ? <WorkspaceIcon className="h-4 w-4" /> : undefined}
          ariaLabel={`${label} · ${value}`}
        />
      </div>
    );
  }

  return (
    <div className="shell-workspace-selector shell-workspace-selector-interactive">
      <TopbarControlTrigger
        buttonRef={triggerRef}
        mode={mode}
        label={label}
        value={value}
        icon={mode === "icon" ? <WorkspaceIcon className="h-4 w-4" aria-hidden="true" /> : options[selectedIndex]?.icon}
        open={menuOpen}
        onClick={() => setMenuOpen((open) => !open)}
        ariaLabel={text("switchWorkspace")}
        listboxId={listboxId}
        title={value}
        onKeyDown={(event) => {
          if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
          event.preventDefault();
          setMenuOpen(true);
        }}
      />

      {menuOpen && (
        <AnchoredPortalMenu
          open={menuOpen}
          anchorRef={triggerRef}
          placement="bottom-start"
          minWidth={240}
          className="shell-menu shell-workspace-menu"
        >
          <div ref={menuSurfaceRef}>
            <div
              id={listboxId}
              ref={listboxRef}
              className="shell-workspace-menu-list"
              role="listbox"
              tabIndex={0}
              aria-label={text("switchWorkspace")}
              aria-activedescendant={activeIndex >= 0 ? `${listboxId}-option-${activeIndex}` : undefined}
              onKeyDown={handleListboxKeyDown}
            >
              {options.map((option, index) => {
                const active = workspaceSwitcher.currentWorkspaceId === option.value;
                const highlighted = options[activeIndex]?.value === option.value;
                return (
                  <button
                    key={option.value}
                    id={`${listboxId}-option-${index}`}
                    type="button"
                    role="option"
                    aria-selected={active}
                    tabIndex={-1}
                    onMouseEnter={() => setActiveIndex(index)}
                    onClick={() => activateByIndex(index)}
                    className={`shell-workspace-option ${
                      active
                        ? "shell-menu-item-active"
                        : highlighted
                          ? "shell-menu-item-highlighted"
                          : "shell-menu-item"
                    }`}
                  >
                    <span className="shell-workspace-option-icon">
                      {active ? <CheckIcon className="h-4 w-4" /> : null}
                    </span>
                    {option.icon && (
                      <span className="shell-icon-muted shell-workspace-option-icon">{option.icon}</span>
                    )}
                    <span className="shell-workspace-option-copy">
                      <span className="shell-workspace-option-label ui-caption">{option.label}</span>
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        </AnchoredPortalMenu>
      )}
    </div>
  );
}

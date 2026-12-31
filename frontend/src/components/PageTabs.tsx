/*
 * Copyright (c) 2025 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { type KeyboardEvent, type ReactNode, useEffect, useId, useRef } from "react";
import { cx, uiCardClass, uiDividerClass } from "./ui/styles";

export type PageTab = {
  id: string;
  label: string;
  content?: ReactNode;
  disabled?: boolean;
};

type PageTabsProps = {
  tabs: readonly PageTab[];
  activeTab: string;
  onChange: (id: string) => void;
  headerActions?: ReactNode;
  stackHeaderActionsOnMobile?: boolean;
  variant?: "card" | "bar" | "line";
  ariaLabel?: string;
  idPrefix?: string;
};

function pageTabId(idPrefix: string, tabId: string): string {
  return `${idPrefix}-tab-${tabId}`;
}

function pageTabPanelId(idPrefix: string, tabId: string): string {
  return `${idPrefix}-panel-${tabId}`;
}

export function PageTabPanel({
  idPrefix,
  tabId,
  children,
  className,
}: {
  idPrefix: string;
  tabId: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section
      id={pageTabPanelId(idPrefix, tabId)}
      role="tabpanel"
      aria-labelledby={pageTabId(idPrefix, tabId)}
      className={className}
    >
      {children}
    </section>
  );
}

export default function PageTabs({
  tabs,
  activeTab,
  onChange,
  headerActions,
  stackHeaderActionsOnMobile = false,
  variant = "card",
  ariaLabel,
  idPrefix,
}: PageTabsProps) {
  const generatedIdPrefix = useId();
  const resolvedIdPrefix = idPrefix ?? `page-tabs-${generatedIdPrefix}`;

  // Keyboard requests wait for the controlled selection before focus follows
  // them, so a refused change never leaves focus on a tab that stays
  // unselected while an accepted one synchronizes focus with the panel.
  const pendingKeyboardTab = useRef<string | null>(null);
  const tabButtons = useRef(new Map<string, HTMLButtonElement>());

  useEffect(() => {
    const requested = pendingKeyboardTab.current;
    if (!requested) return;
    if (activeTab !== requested) {
      // The selection moved elsewhere: the request was refused or superseded
      // and the active tab keeps the keyboard focus.
      pendingKeyboardTab.current = null;
      return;
    }
    pendingKeyboardTab.current = null;
    tabButtons.current.get(requested)?.focus();
  }, [activeTab]);

  const handleKeyDown = (event: KeyboardEvent<HTMLButtonElement>, tabId: string) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;

    const enabledTabs = tabs.filter((tab) => !tab.disabled);
    const currentIndex = enabledTabs.findIndex((tab) => tab.id === tabId);
    if (currentIndex < 0) return;

    let nextIndex = currentIndex;
    if (event.key === "Home") nextIndex = 0;
    if (event.key === "End") nextIndex = enabledTabs.length - 1;
    if (event.key === "ArrowLeft") nextIndex = (currentIndex - 1 + enabledTabs.length) % enabledTabs.length;
    if (event.key === "ArrowRight") nextIndex = (currentIndex + 1) % enabledTabs.length;

    event.preventDefault();
    pendingKeyboardTab.current = enabledTabs[nextIndex].id;
    onChange(enabledTabs[nextIndex].id);
  };

  const tabList = (
    <div
      className={cx(
        "flex min-w-0 flex-1 flex-wrap",
        Boolean(headerActions) && stackHeaderActionsOnMobile && "max-lg:basis-full",
        variant === "line" ? "gap-x-2 gap-y-1" : "gap-2",
      )}
      role="tablist"
      aria-label={ariaLabel}
    >
      {tabs.map((tab) => {
        const isActive = tab.id === activeTab;
        const controlsPanel = Boolean(idPrefix || tab.content !== undefined);
        return (
          <button
            key={tab.id}
            ref={(node) => {
              if (node) tabButtons.current.set(tab.id, node);
              else tabButtons.current.delete(tab.id);
            }}
            type="button"
            role="tab"
            aria-selected={isActive}
            aria-controls={controlsPanel ? pageTabPanelId(resolvedIdPrefix, tab.id) : undefined}
            id={pageTabId(resolvedIdPrefix, tab.id)}
            tabIndex={isActive ? 0 : -1}
            disabled={tab.disabled}
            onClick={() => onChange(tab.id)}
            onKeyDown={(event) => handleKeyDown(event, tab.id)}
            className={[
              "px-2.5 py-1.5 ui-caption font-semibold transition focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-primary-700 dark:focus-visible:outline-primary-200",
              variant === "line"
                ? "min-h-11 min-w-0 max-w-full break-words border-b-[3px] lg:min-h-8"
                : "rounded-md",
              variant === "line"
                ? isActive
                  ? "border-primary bg-transparent text-primary-700 dark:border-primary-400 dark:text-primary-200"
                  : "border-transparent text-[var(--ui-text-muted)] enabled:hover:bg-[var(--ui-hover)] enabled:hover:text-[var(--ui-text)]"
                : isActive
                  ? "bg-[var(--ui-selected-bg)] text-primary dark:text-[var(--ui-text)]"
                  : "text-[var(--ui-text-muted)] enabled:hover:bg-[var(--ui-hover)] enabled:hover:text-[var(--ui-text)]",
              tab.disabled ? "opacity-50" : "",
            ].join(" ")}
          >
            {tab.label}
          </button>
        );
      })}
    </div>
  );
  const activeContent = tabs.find((tab) => tab.id === activeTab)?.content;

  if (variant === "bar" || variant === "line") {
    const tabBar = (
      <div
        className={cx(
          "flex min-w-0 flex-wrap items-center justify-between gap-2",
          variant === "line" && "border-b",
          variant === "line" && uiDividerClass,
        )}
      >
        {tabList}
        {headerActions ? (
          <div className={cx("flex min-w-0 flex-wrap items-center gap-2", stackHeaderActionsOnMobile && "max-lg:w-full max-lg:justify-end")}>
            {headerActions}
          </div>
        ) : null}
      </div>
    );
    if (!activeContent) return tabBar;
    return (
      <div>
        {tabBar}
        <PageTabPanel idPrefix={resolvedIdPrefix} tabId={activeTab} className="mt-4">
          {activeContent}
        </PageTabPanel>
      </div>
    );
  }

  return (
    <div className={cx("overflow-hidden", uiCardClass)}>
      <div className={cx("flex flex-wrap items-center justify-between gap-2 border-b px-3 py-2", uiDividerClass)}>
        {tabList}
        {headerActions ? <div className="flex items-center gap-2">{headerActions}</div> : null}
      </div>
      {activeContent && (
        <PageTabPanel idPrefix={resolvedIdPrefix} tabId={activeTab} className="p-3">
          {activeContent}
        </PageTabPanel>
      )}
    </div>
  );
}

/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { useEffect, useId, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useMediaQuery } from "../hooks/useMediaQuery";
import { closeMessage, useI18n } from "../i18n";
import Modal from "./Modal";
import { ListActionButton } from "./list/ListControls";
import { ListOptionsContext } from "./list/ListOptionsContext";
import { SearchIcon } from "../features/browser/browserIcons";
import { cx, uiMutedTextClass, uiToolbarClass, uiToolbarSecondaryClass } from "./ui/styles";

export type ListToolbarProps = {
  variant: "page" | "section";
  title: ReactNode;
  description?: ReactNode;
  headingActions?: ReactNode;
  countLabel?: ReactNode;
  search?: ReactNode;
  filters?: ReactNode;
  columns?: ReactNode;
  actions?: ReactNode;
  mobileSort?: ReactNode;
  secondaryContent?: ReactNode;
  activeFilters?: ReactNode;
  activeFilterCount?: number;
  onResetFilters?: () => void;
  /** Embedded dialogs may retain their existing inline controls. */
  inlineMobileControls?: boolean;
  className?: string;
};

/** Both variants share the same search, filters, tools, then count layout. */
export default function ListToolbar({
  variant, title, description, headingActions, countLabel,
  search, filters, columns, actions, mobileSort, secondaryContent, className,
  activeFilters, activeFilterCount = 0, onResetFilters, inlineMobileControls = false,
}: ListToolbarProps) {
  const headingId = useId();
  const { t } = useI18n();
  const mobile = useMediaQuery("(max-width: 767px)") && !inlineMobileControls;
  const [optionsOpen, setOptionsOpen] = useState(false);
  const closeOptions = () => setOptionsOpen(false);
  const hasOptions = Boolean(filters || columns || actions || mobileSort || activeFilterCount > 0 || onResetFilters);
  const optionsLabel = filters || mobileSort || activeFilters
    ? t({ en: "Filters & sort", fr: "Filtres et tri", de: "Filter und Sortierung", zh: "筛选和排序" })
    : t({ en: "List options", fr: "Options de liste", de: "Listenoptionen", zh: "列表选项" });
  const closeLabel = t(closeMessage);
  useEffect(() => {
    if (!mobile || !hasOptions) setOptionsOpen(false);
  }, [mobile, hasOptions]);
  const hasControls = search || hasOptions || countLabel != null;

  return (
    <div
      className={cx("ui-list-toolbar", uiToolbarClass, className)}
      data-list-variant={variant}
      data-mobile-options={mobile || undefined}
      role="region"
      aria-labelledby={variant === "section" ? headingId : undefined}
      aria-label={variant === "page" && typeof title === "string" ? title : undefined}
    >
      {variant === "section" ? (
        <div className="ui-list-toolbar-heading">
          <div className="min-w-0">
            <h2 id={headingId} className="ui-list-toolbar-title">{title}</h2>
            {description ? <p className={cx("ui-caption mt-1", uiMutedTextClass)}>{description}</p> : null}
          </div>
          {headingActions ? <div className="ui-list-toolbar-heading-actions">{headingActions}</div> : null}
        </div>
      ) : null}
      {hasControls ? (
        <div className="ui-list-toolbar-body">
          {search ? (
            <div className="ui-list-toolbar-search">
              <SearchIcon aria-hidden="true" className="ui-list-toolbar-search-icon" />
              {search}
            </div>
          ) : null}
          {mobile ? (
            hasOptions && (
              <ListActionButton
                iconOnly
                className="ui-list-options-trigger"
                aria-label={activeFilterCount > 0 ? `${optionsLabel} (${activeFilterCount})` : optionsLabel}
                aria-haspopup="dialog"
                aria-expanded={optionsOpen}
                onClick={(event) => {
                  event.currentTarget.focus();
                  setOptionsOpen(true);
                }}
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
                  <path d="M4 6h16M4 12h16M4 18h16" />
                  <circle cx="9" cy="6" r="2" fill="var(--ui-surface)" />
                  <circle cx="15" cy="12" r="2" fill="var(--ui-surface)" />
                  <circle cx="9" cy="18" r="2" fill="var(--ui-surface)" />
                </svg>
                {activeFilterCount > 0 && <span className="ui-list-options-badge" aria-hidden="true">{activeFilterCount}</span>}
              </ListActionButton>
            )
          ) : (
            <>
              {filters ? <div className="ui-list-toolbar-filters">{filters}</div> : null}
              {columns || actions || mobileSort ? (
                <div className="ui-list-toolbar-tools">{columns}{actions}{mobileSort}</div>
              ) : null}
            </>
          )}
          {countLabel != null ? <span className="ui-list-toolbar-count">{countLabel}</span> : null}
        </div>
      ) : null}
      {secondaryContent || (!mobile && activeFilters) ? (
        <div className={cx("ui-list-toolbar-secondary", uiToolbarSecondaryClass)}>
          {!mobile && activeFilters}{secondaryContent}
        </div>
      ) : null}
      {mobile && hasOptions && optionsOpen && createPortal(
        <Modal
          title={optionsLabel}
          variant="bottom-sheet"
          className="ui-list-toolbar ui-list-mobile-options"
          closeLabel={closeLabel}
          closeAriaLabel={closeLabel}
          onClose={closeOptions}
        >
          <ListOptionsContext.Provider value={closeOptions}>
            <div className="ui-list-options-content">
              {filters && <div className="ui-list-toolbar-filters">{filters}</div>}
              {activeFilters}
              {onResetFilters && (
                <ListActionButton className="ui-list-options-reset" onClick={onResetFilters} disabled={activeFilterCount === 0}>
                  {t({ en: "Reset filters", fr: "Réinitialiser les filtres", de: "Filter zurücksetzen", zh: "重置筛选" })}
                </ListActionButton>
              )}
              {mobileSort}
              {columns && <div className="ui-list-options-columns">{columns}</div>}
              {actions && (
                <div className="ui-list-options-actions" onClick={(event) => {
                  if (event.target instanceof Element && event.target.closest("button, a[href]")) closeOptions();
                }}>{actions}</div>
              )}
            </div>
          </ListOptionsContext.Provider>
        </Modal>,
        document.body,
      )}
    </div>
  );
}

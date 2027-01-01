/*
 * Copyright (c) 2025 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { ListActionButton, ListActionLink } from "./list/ListControls";
import { type ReactNode, type MouseEventHandler, useEffect, useRef, type RefObject } from "react";
import { Link, useInRouterContext, useLocation } from "react-router-dom";
import UiButton, { UiButtonLink, type UiButtonVariant } from "./ui/UiButton";
import { useI18n } from "../i18n";
import { cx, uiMutedTextClass, uiTitleTextClass } from "./ui/styles";
import { PRODUCT_NAME } from "../constants/product";
import {
  composeDocumentTitle,
  markDocumentTitlePage,
  useWorkspaceArrival,
  useWorkspaceTitle,
} from "./workspacePageContext";

export type PageBreadcrumb = { label: string; to?: string; onClick?: MouseEventHandler<HTMLAnchorElement> };
type Action = {
  label: string;
  onClick?: () => void;
  to?: string;
  variant?: "primary" | "secondary" | "ghost" | "danger" | "neutral";
  disabled?: boolean;
  title?: string;
};

export type PageHeaderProps = {
  title: string;
  description?: ReactNode;
  breadcrumbs?: PageBreadcrumb[];
  breadcrumbLabel?: string;
  actions?: Action[];
  actionPresentation?: "default" | "listing";
  adaptiveActions?: boolean;
  inlineContent?: ReactNode;
  metaContent?: ReactNode;
  rightContent?: ReactNode;
  keepActionsInlineOnMobile?: boolean;
};

// The page heading is the arrival point of a shell navigation: focus moves
// to it when the workspace reaches another page. A remount or a same-path
// view reset keeps the arrival value it mounted with, so the page is never
// re-announced after a draft guard.
function PageArrivalFocus({ headingRef }: { headingRef: RefObject<HTMLHeadingElement | null> }) {
  const { pathname } = useLocation();
  const arrival = useWorkspaceArrival();
  const mountedWithArrival = useRef(arrival);

  useEffect(() => {
    markDocumentTitlePage(pathname);
    if (arrival === mountedWithArrival.current) return;
    headingRef.current?.focus();
  }, [arrival, pathname, headingRef]);

  return null;
}

export default function PageHeader({
  title,
  description,
  breadcrumbs = [],
  breadcrumbLabel,
  actions = [],
  actionPresentation = "default",
  adaptiveActions,
  inlineContent,
  metaContent,
  rightContent,
  keepActionsInlineOnMobile = false,
}: PageHeaderProps) {
  const { t } = useI18n();
  const inRouterContext = useInRouterContext();
  const workspaceTitle = useWorkspaceTitle();
  const headingRef = useRef<HTMLHeadingElement | null>(null);

  useEffect(() => {
    document.title = composeDocumentTitle(title, workspaceTitle, PRODUCT_NAME);
  }, [title, workspaceTitle]);
  const canAdaptActions = (adaptiveActions ?? !rightContent) && !keepActionsInlineOnMobile;
  const actionCount = actions.length + (rightContent ? 1 : 0);
  const adaptiveSingleAction = canAdaptActions && actionCount === 1;
  const wrapActions = canAdaptActions && actionCount > 1;
  const resolvedBreadcrumbLabel = breadcrumbLabel ?? t({ en: "Breadcrumb", fr: "Fil d’Ariane", de: "Navigationspfad", zh: "面包屑导航" });
  const renderActions = () =>
    actions.map((action) => {
      if (actionPresentation === "listing") {
        const variant = action.variant === "neutral" ? "secondary" : action.variant ?? "primary";
        return action.to ? (
          <ListActionLink
            key={action.label}
            to={action.to}
            variant={variant}
            aria-disabled={action.disabled || undefined}
            title={action.title}
          >
            {action.label}
          </ListActionLink>
        ) : (
          <ListActionButton key={action.label} onClick={action.onClick} variant={variant} disabled={action.disabled} title={action.title}>
            {action.label}
          </ListActionButton>
        );
      }
      const variant: UiButtonVariant = action.variant ?? "primary";
      if (action.to) {
        return (
          <UiButtonLink
            key={action.label}
            to={action.to}
            variant={variant}
            size="sm"
            disabled={action.disabled}
            title={action.title}
          >
            {action.label}
          </UiButtonLink>
        );
      }
      return (
        <UiButton
          key={action.label}
          onClick={action.onClick}
          variant={variant}
          size="sm"
          disabled={action.disabled}
          title={action.title}
        >
          {action.label}
        </UiButton>
      );
    });

  return (
    <header className={wrapActions ? "flex flex-wrap items-center gap-3" : cx(
      "sm:flex-row sm:items-start sm:justify-between",
      adaptiveSingleAction ? "grid gap-x-3 gap-y-1 sm:flex sm:gap-3" : "flex gap-3",
      keepActionsInlineOnMobile ? "flex-row items-start justify-between" : "flex-col",
      adaptiveSingleAction && "ui-page-header-adaptive",
    )}>
      <div className={cx("ui-page-header-copy min-w-0", wrapActions && "flex-[1_1_12rem] [overflow-wrap:anywhere]")}>
        {breadcrumbs.length > 0 && (
          <nav
            aria-label={resolvedBreadcrumbLabel}
            className={cx("mb-1 flex flex-wrap items-center gap-1.5 text-[11px] font-semibold leading-4", adaptiveSingleAction && "max-sm:mb-0", uiMutedTextClass)}
          >
            {breadcrumbs.map((bc, idx) => (
              <span key={`${bc.label}-${idx}`} className="flex min-w-0 max-w-full items-center gap-1.5 [overflow-wrap:anywhere]">
                {bc.to && inRouterContext ? (
                  <Link
                    to={bc.to}
                    onClick={bc.onClick}
                    className="transition hover:text-primary-700 dark:hover:text-primary-200"
                  >
                    {bc.label}
                  </Link>
                ) : bc.to ? (
                  <a
                    href={bc.to}
                    onClick={bc.onClick}
                    className="transition hover:text-primary-700 dark:hover:text-primary-200"
                  >
                    {bc.label}
                  </a>
                ) : (
                  <span aria-current={idx === breadcrumbs.length - 1 ? "page" : undefined}>{bc.label}</span>
                )}
                {idx < breadcrumbs.length - 1 && <span aria-hidden="true" className="shrink-0 opacity-55">/</span>}
              </span>
            ))}
          </nav>
        )}
        <div className="ui-page-header-title flex min-w-0 flex-wrap items-center gap-2">
          <h1 ref={headingRef} tabIndex={-1} className={cx("min-w-0 text-[17px] font-bold leading-6 [overflow-wrap:anywhere]", uiTitleTextClass)}>{title}</h1>
          {inlineContent ? <div className="ui-wrap-row">{inlineContent}</div> : null}
        </div>
        {description ? <p className={cx("ui-page-header-description mt-1 max-w-3xl text-xs leading-5", adaptiveSingleAction && "max-sm:mt-0", uiMutedTextClass)}>{description}</p> : null}
        {metaContent ? <div className="ui-page-header-meta mt-2 min-w-0">{metaContent}</div> : null}
      </div>
      {rightContent || actions.length > 0 ? (
        <div
          className={cx(
            "ui-page-header-actions flex flex-wrap items-center gap-2",
            wrapActions ? "ms-auto w-max max-w-full justify-end" : cx(
              "sm:w-auto sm:justify-end",
              keepActionsInlineOnMobile ? "w-auto shrink-0 justify-end" : "w-full",
              adaptiveSingleAction && "max-sm:w-auto max-sm:justify-end",
              breadcrumbs.length > 0 && (keepActionsInlineOnMobile ? "pt-5 sm:pt-6" : "sm:pt-6")
            )
          )}
        >
          {rightContent}
          {renderActions()}
        </div>
      ) : null}
      {inRouterContext ? <PageArrivalFocus headingRef={headingRef} /> : null}
    </header>
  );
}

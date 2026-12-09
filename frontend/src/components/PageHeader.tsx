/*
 * Copyright (c) 2025 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { ListActionButton, ListActionLink } from "./list/ListControls";
import { ReactNode, type MouseEventHandler } from "react";
import { Link, useInRouterContext } from "react-router-dom";
import UiButton, { UiButtonLink, type UiButtonVariant } from "./ui/UiButton";
import { useI18n } from "../i18n";
import { cx, uiMutedTextClass, uiTitleTextClass } from "./ui/styles";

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
  inlineContent?: ReactNode;
  metaContent?: ReactNode;
  rightContent?: ReactNode;
  keepActionsInlineOnMobile?: boolean;
};

export default function PageHeader({
  title,
  description,
  breadcrumbs = [],
  breadcrumbLabel,
  actions = [],
  actionPresentation = "default",
  inlineContent,
  metaContent,
  rightContent,
  keepActionsInlineOnMobile = false,
}: PageHeaderProps) {
  const { t } = useI18n();
  const inRouterContext = useInRouterContext();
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
    <header className={cx(
      "flex gap-3 sm:flex-row sm:items-start sm:justify-between",
      keepActionsInlineOnMobile ? "flex-row items-start justify-between" : "flex-col",
    )}>
      <div className="min-w-0">
        {breadcrumbs.length > 0 && (
          <nav
            aria-label={resolvedBreadcrumbLabel}
            className={cx("mb-1 flex flex-wrap items-center gap-1.5 text-[11px] font-semibold leading-4", uiMutedTextClass)}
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
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <h1 className={cx("min-w-0 text-[17px] font-bold leading-6 [overflow-wrap:anywhere]", uiTitleTextClass)}>{title}</h1>
          {inlineContent ? <div className="flex flex-wrap items-center gap-2">{inlineContent}</div> : null}
        </div>
        {description ? <p className={cx("mt-1 max-w-3xl text-xs leading-5", uiMutedTextClass)}>{description}</p> : null}
        {metaContent ? <div className="mt-2 min-w-0">{metaContent}</div> : null}
      </div>
      {rightContent || actions.length > 0 ? (
        <div
          className={cx(
            "flex flex-wrap items-center gap-2 sm:w-auto sm:justify-end",
            keepActionsInlineOnMobile ? "w-auto shrink-0 justify-end" : "w-full",
            breadcrumbs.length > 0 && (keepActionsInlineOnMobile ? "pt-5 sm:pt-6" : "sm:pt-6")
          )}
        >
          {rightContent}
          {renderActions()}
        </div>
      ) : null}
    </header>
  );
}

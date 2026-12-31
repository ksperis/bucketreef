/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { Fragment, useState, type HTMLAttributes, type ReactNode } from "react";

import { useMediaQuery } from "../../hooks/useMediaQuery";
import { useI18n } from "../../i18n";
import MobileRowActions, { MobileDefaultActionRow, type MobileRowAction, type MobileRowTriggerAttributes } from "./MobileRowActions";
import { compactMobileDetailIds } from "./compactMobileColumns";
import { handleDefaultRowAction } from "./defaultRowAction";

import PaginationControls, { type PaginationControlsProps } from "../PaginationControls";
import SortableHeader from "../SortableHeader";
import TableEmptyState from "../TableEmptyState";
import { tableActionColumnClasses } from "../tableActionClasses";
import { cx } from "../ui/styles";
import type { ListTableStatus } from "./listTableStatus";

type SortDirection = "asc" | "desc";

export { dataTableDefaultActionProps } from "./defaultRowAction";

export type DataTableColumn<Row, SortField extends string = string> = {
  id: string;
  label: string;
  header?: ReactNode;
  field?: SortField | null;
  align?: "left" | "right";
  headerClassName?: string;
  cellClassName?: string;
  primary?: boolean;
  mobileLabel?: string;
  mobileRole?: "primary" | "actions";
  actionWidth?: "compact" | "wide";
  mobileHidden?: boolean;
  /** Secondary information stays available from the row's mobile actions. */
  mobileDetail?: boolean;
  mobileRender?: (row: Row) => ReactNode;
  mobileActions?: (row: Row) => MobileRowAction[];
  mobileActionAttributes?: (row: Row) => MobileRowTriggerAttributes;
  /** Names the row in its mobile action labels; declare it on the identity column. */
  rowLabel?: (row: Row) => string;
  /** Short, independent metadata may share a mobile card row. */
  mobileLayout?: "compact";
  render: (row: Row) => ReactNode;
};

type DataTableSort<SortField extends string> = {
  field: SortField;
  direction: SortDirection;
  onSort: (field: SortField) => void;
};

type DataTableRowAttributes = Omit<HTMLAttributes<HTMLTableRowElement>, "children" | "className"> & {
  [key: `data-${string}`]: string | number | boolean | undefined;
};

type DataTableShellProps<Row, SortField extends string = string> = {
  columns: Array<DataTableColumn<Row, SortField>>;
  rows: Row[];
  rowKey: (row: Row) => string | number;
  status: ListTableStatus;
  loadingMessage: string;
  errorMessage: string;
  emptyMessage: string;
  sort?: DataTableSort<SortField>;
  pagination?: PaginationControlsProps;
  primaryColumnId?: string;
  tableLayout?: "auto" | "fixed";
  tableClassName?: string;
  containerClassName?: string;
  tbodyClassName?: string;
  rowClassName?: string | ((row: Row) => string | undefined);
  rowAttributes?: (row: Row) => DataTableRowAttributes;
  expandedRow?: (row: Row) => ReactNode;
  expandedRowClassName?: string | ((row: Row) => string | undefined);
  overflowXHidden?: boolean;
  responsiveCards?: boolean;
  compactMobile?: boolean;
  stickyActions?: boolean;
};

export default function DataTableShell<Row, SortField extends string = string>({
  columns,
  rows,
  rowKey,
  status,
  loadingMessage,
  errorMessage,
  emptyMessage,
  sort,
  pagination,
  primaryColumnId,
  tableLayout = "auto",
  tableClassName,
  containerClassName,
  tbodyClassName,
  rowClassName = "",
  rowAttributes,
  expandedRow,
  expandedRowClassName = "ui-table-expanded",
  overflowXHidden = false,
  responsiveCards = false,
  compactMobile = false,
  stickyActions = true,
}: DataTableShellProps<Row, SortField>) {
  const mobile = useMediaQuery("(max-width: 767px)", { enabled: compactMobile });
  const { t } = useI18n();
  const [detailRows, setDetailRows] = useState<Set<string | number>>(() => new Set());
  const detailIds = compactMobile ? compactMobileDetailIds(columns, (column) =>
    !column.mobileHidden && !column.primary && column.id !== primaryColumnId &&
    !column.mobileRole && column.id !== "select",
  ) : new Set<string>();
  const hasMobileDetails = detailIds.size > 0;
  const mobileActionColumn = compactMobile ? columns.find((column) => column.mobileActions) : undefined;
  // The identity column names its rows in the mobile action labels.
  const identityColumn = columns.find((column) => column.primary || column.id === primaryColumnId);
  const resolveRowClassName = (row: Row) => (typeof rowClassName === "function" ? rowClassName(row) : rowClassName);
  const resolveExpandedRowClassName = (row: Row) =>
    typeof expandedRowClassName === "function" ? expandedRowClassName(row) : expandedRowClassName;
  const containerOverflowClass = responsiveCards
    ? overflowXHidden
      ? "overflow-x-hidden"
      : "overflow-x-hidden md:overflow-x-auto"
    : overflowXHidden
      ? "overflow-x-hidden"
      : "overflow-x-auto";
  const horizontalScrollbarClearanceClass = overflowXHidden
    ? ""
    : responsiveCards
      ? "md:pb-2"
      : "pb-2";
  const actionColumnClasses = (column: DataTableColumn<Row, SortField>) => cx(
    tableActionColumnClasses,
    tableLayout === "fixed"
      ? column.actionWidth === "compact" ? "w-44" : "w-64"
      : "w-px"
  );

  return (
    <>
      <div
        className={cx(
          "overflow-y-hidden",
          containerOverflowClass,
          horizontalScrollbarClearanceClass,
          containerClassName,
        )}
      >
        <table
          className={cx(
            "ui-data-table ui-data-table-fixed min-w-full",
            tableLayout === "auto" && "!table-auto !w-max",
            responsiveCards && "responsive-data-table",
            compactMobile && "compact-mobile-list",
            tableClassName
          )}
        >
          <thead>
            <tr>
              {columns.map((column) => (
                column.header || column.mobileRole === "actions" ? (
                  <th
                    key={column.id}
                    data-table-actions={stickyActions && column.mobileRole === "actions" ? "true" : undefined}
                    className={cx(
                      "ui-table-header",
                      column.mobileRole === "actions" && actionColumnClasses(column),
                      (column.align ?? "left") === "right" ? "text-right" : "text-left",
                      column.headerClassName
                    )}
                  >
                    <div className={cx("flex items-center", (column.align ?? "left") === "right" ? "justify-end" : "gap-1")}>
                      {column.header ?? column.label}
                    </div>
                  </th>
                ) : (
                  <SortableHeader
                    key={column.id}
                    label={column.label}
                    field={column.field ?? null}
                    activeField={sort?.field ?? null}
                    direction={sort?.direction ?? "asc"}
                    align={column.align ?? "left"}
                    className={column.headerClassName ?? ""}
                    onSort={sort?.onSort}
                  />
                )
              ))}
            </tr>
          </thead>
          <tbody
            className={tbodyClassName}
            onClick={handleDefaultRowAction}
          >
            {status === "loading" && <TableEmptyState colSpan={columns.length} message={loadingMessage} />}
            {status === "error" && <TableEmptyState colSpan={columns.length} message={errorMessage} tone="error" />}
            {status === "empty" && <TableEmptyState colSpan={columns.length} message={emptyMessage} />}
            {rows.map((row) => {
              const key = rowKey(row);
              const expandedContent = expandedRow?.(row);
              const detailsOpen = detailRows.has(key);
              const detailAction: MobileRowAction = {
                id: "details",
                label: detailsOpen
                  ? t({ en: "Hide details", fr: "Masquer les détails", de: "Details ausblenden", zh: "隐藏详情" })
                  : t({ en: "Show details", fr: "Afficher les détails", de: "Details anzeigen", zh: "显示详情" }),
                onSelect: () => setDetailRows((current) => {
                  const next = new Set(current);
                  if (next.has(key)) next.delete(key);
                  else next.add(key);
                  return next;
                }),
              };
              const mobileActions = mobile ? mobileActionColumn?.mobileActions?.(row) : undefined;
              const rowLabel = identityColumn?.rowLabel?.(row);
              const attributes = {
                className: resolveRowClassName(row),
                ...rowAttributes?.(row),
                "data-mobile-details-open": compactMobile && detailsOpen ? "true" : undefined,
              };
              const cells = (
                <>
                    {columns.map((column) => {
                      const align = column.align ?? "left";
                      const cellBase = align === "right"
                        ? "text-right"
                        : "";
                      const isPrimary = column.primary || column.id === primaryColumnId;
                      const mobileRole = column.mobileRole ?? (isPrimary ? "primary" : undefined);
                      const mobileLabel = column.mobileLabel ?? column.label;
                      const textClass = isPrimary
                        ? "ui-table-primary"
                        : "ui-table-secondary";
                      return (
                        <td
                          key={`${key}:${column.id}`}
                          className={cx(
                            cellBase,
                            textClass,
                            mobileRole === "actions" && actionColumnClasses(column),
                            column.cellClassName
                          )}
                          data-label={responsiveCards && !mobileRole && !column.mobileHidden && !(compactMobile && column.id === "select") ? mobileLabel : undefined}
                          data-mobile-select={compactMobile && column.id === "select" ? "true" : undefined}
                          data-mobile-detail={detailIds.has(column.id) ? "true" : undefined}
                          data-mobile-primary={responsiveCards && mobileRole === "primary" ? "true" : undefined}
                          data-mobile-actions={responsiveCards && mobileRole === "actions" ? "true" : undefined}
                          data-mobile-hidden={responsiveCards && column.mobileHidden ? "true" : undefined}
                          data-mobile-layout={responsiveCards && !mobileRole ? column.mobileLayout : undefined}
                          data-table-actions={stickyActions && mobileRole === "actions" ? "true" : undefined}
                        >
                          {mobileActions && column === mobileActionColumn ? (
                            <MobileRowActions
                              actions={hasMobileDetails ? [...mobileActions, detailAction] : mobileActions}
                              triggerAttributes={column.mobileActionAttributes?.(row)}
                              rowLabel={rowLabel}
                            />
                          ) : mobile && column.mobileRender ? column.mobileRender(row) : column.render(row)}
                        </td>
                      );
                    })}
                    {mobile && hasMobileDetails && !mobileActionColumn ? (
                      <td data-mobile-actions="true">
                        <MobileRowActions actions={[detailAction]} rowLabel={rowLabel} />
                      </td>
                    ) : null}
                </>
              );
              return (
                <Fragment key={key}>
                  {mobileActionColumn ? (
                    <MobileDefaultActionRow {...attributes} action={mobileActions?.find((action) => action.isDefault)}>
                      {cells}
                    </MobileDefaultActionRow>
                  ) : <tr {...attributes}>{cells}</tr>}
                  {expandedContent ? (
                    <tr className={resolveExpandedRowClassName(row)} data-expanded-row="true">
                      <td colSpan={columns.length} className="ui-table-secondary">
                        {expandedContent}
                      </td>
                    </tr>
                  ) : null}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
      {pagination ? (
        <PaginationControls
          page={pagination.page}
          pageSize={pagination.pageSize}
          total={pagination.total}
          onPageChange={pagination.onPageChange}
          onPageSizeChange={pagination.onPageSizeChange}
          pageSizeOptions={pagination.pageSizeOptions}
          disabled={pagination.disabled}
        />
      ) : null}
    </>
  );
}

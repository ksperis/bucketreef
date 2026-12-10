/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { useState, type ReactNode } from "react";
import type { CephAdminBucket } from "../../api/cephAdminBuckets";
import type { ListTableStatus } from "../../components/list/listTableStatus";
import { compactMobileDetailIds } from "../../components/list/compactMobileColumns";
import { handleDefaultRowAction } from "../../components/list/defaultRowAction";
import SortableHeader from "../../components/SortableHeader";
import TableEmptyState from "../../components/TableEmptyState";
import { useMediaQuery } from "../../hooks/useMediaQuery";
import type { SortField } from "./bucketOpsListState";
import { isStatsSortField } from "./bucketOpsPresentation";
import "./bucketOpsTable.css";
import { useSharedI18n } from "./sharedI18n";

export type BucketOpsTableColumn = {
  id: string;
  label: string;
  field?: SortField | null;
  align?: "left" | "right";
  expensive?: boolean;
  header?: ReactNode;
  headerClassName?: string;
  cellClassName?: string;
  mobileDetail?: boolean;
  mobileLayout?: "compact";
  render: (bucket: CephAdminBucket, details?: BucketOpsMobileDetails) => ReactNode;
};

export type BucketOpsMobileDetails = { open: boolean; toggle: () => void };

type BucketOpsTableProps = {
  columns: readonly BucketOpsTableColumn[];
  detailLoadingColumnIds: ReadonlySet<string>;
  items: readonly CephAdminBucket[];
  loadingDetails: boolean;
  onSort: (field: SortField) => void;
  showAdvancedFilter: boolean;
  responsiveCards?: boolean;
  sort: { field: SortField; direction: "asc" | "desc" };
  status: ListTableStatus;
  usageFeatureEnabled: boolean;
  isViewed?: (bucket: CephAdminBucket) => boolean;
};

const expensiveColumnClass = "bg-amber-50/60 dark:bg-amber-900/20";
const defaultColumnMinWidthClass = "min-w-[9rem]";
function pinnedColumnClass(columnId: string) {
  if (columnId === "select") return "bucket-ops-table-select";
  if (columnId === "name") return "bucket-ops-table-name";
  return "";
}

function headerClassName(
  column: BucketOpsTableColumn,
  loadingDetails: boolean,
  detailLoadingColumnIds: ReadonlySet<string>,
) {
  const minWidthClass =
    column.id !== "select" && !column.headerClassName
      ? defaultColumnMinWidthClass
      : "";
  const detailLoadingClass =
    loadingDetails && detailLoadingColumnIds.has(column.id)
      ? "animate-pulse"
      : "";
  return `${minWidthClass} ${column.headerClassName ?? ""} ${column.expensive ? expensiveColumnClass : ""} ${detailLoadingClass} ${pinnedColumnClass(column.id)}`;
}

function cellClassName(
  column: BucketOpsTableColumn,
  loadingDetails: boolean,
  detailLoadingColumnIds: ReadonlySet<string>,
) {
  const align = column.align ?? (column.id === "actions" ? "right" : "left");
  const cellBase =
    align === "right"
      ? "px-6 py-4 text-right"
      : column.id === "select"
        ? "w-10 px-3 py-4"
        : "px-6 py-4";
  const textClass =
    column.id === "select"
      ? ""
      : column.id === "name"
        ? "ui-table-primary"
        : "ui-table-secondary";
  const detailLoadingCellClass =
    loadingDetails && detailLoadingColumnIds.has(column.id)
      ? column.expensive
        ? "animate-pulse bg-amber-100/70 dark:bg-amber-900/30"
        : "animate-pulse bg-slate-100/70 dark:bg-slate-800/60"
      : "";
  return `${cellBase} ${textClass} ${column.cellClassName ?? ""} ${column.expensive ? expensiveColumnClass : ""} ${detailLoadingCellClass} ${pinnedColumnClass(column.id)}`;
}

export default function BucketOpsTable({
  columns,
  detailLoadingColumnIds,
  items,
  loadingDetails,
  onSort,
  showAdvancedFilter,
  responsiveCards = false,
  sort,
  status,
  usageFeatureEnabled,
  isViewed,
}: BucketOpsTableProps) {
  const { text: surfaceText } = useSharedI18n();
  const mobile = useMediaQuery("(max-width: 767px)", { enabled: responsiveCards });
  const [detailRows, setDetailRows] = useState<Set<string>>(() => new Set());
  const detailIds = responsiveCards ? compactMobileDetailIds(columns, (column) =>
    !["select", "name", "actions"].includes(column.id),
  ) : new Set<string>();
  const hasMobileDetails = detailIds.size > 0;
  return (
    <div
      role="region"
      aria-label={surfaceText("Bucket list")}
      tabIndex={showAdvancedFilter ? -1 : 0}
      className={`bucket-ops-table-scroll ${showAdvancedFilter ? "overflow-x-hidden" : "overflow-x-auto"}`}
    >
      <table
        className={`ui-data-table !table-auto !w-max min-w-full divide-y divide-slate-200 dark:divide-slate-800 ${
          responsiveCards ? "responsive-data-table compact-mobile-list bucket-ops-table-responsive" : ""
        }`}
      >
        <thead className="bg-slate-50 dark:bg-slate-900/50">
          <tr>
            {columns.map((column) => {
              const className = headerClassName(
                column,
                loadingDetails,
                detailLoadingColumnIds,
              );
              if (column.header || !column.field) {
                return (
                  <th
                    key={column.id}
                    className={`${
                      column.align === "right" ? "text-right" : "text-left"
                    } ${column.id === "select" ? "w-10" : ""} ${className}`}
                  >
                    <div className="flex items-start">
                      {column.header ?? surfaceText(column.label)}
                    </div>
                  </th>
                );
              }
              return (
                <SortableHeader
                  key={column.id}
                  label={surfaceText(column.label)}
                  field={column.field}
                  activeField={sort.field}
                  direction={sort.direction}
                  align={
                    column.align ??
                    (column.id === "actions" ? "right" : "left")
                  }
                  className={className}
                  onSort={
                    usageFeatureEnabled || !isStatsSortField(column.field)
                      ? onSort
                      : undefined
                  }
                />
              );
            })}
          </tr>
        </thead>
        <tbody onClick={handleDefaultRowAction} className={responsiveCards ? "md:divide-y divide-slate-200 dark:divide-slate-800" : "divide-y divide-slate-200 dark:divide-slate-800"}>
          {status === "loading" && (
            <TableEmptyState
              colSpan={columns.length}
              message={surfaceText("Loading buckets...")}
            />
          )}
          {status === "error" && (
            <TableEmptyState
              colSpan={columns.length}
              message={surfaceText("Unable to load buckets.")}
              tone="error"
            />
          )}
          {status === "empty" && (
            <TableEmptyState colSpan={columns.length} message={surfaceText("No buckets.")} />
          )}
          {items.map((bucket) => {
            const viewed = isViewed?.(bucket) === true;
            const key = JSON.stringify([bucket.tenant ?? "", bucket.name]);
            const detailsOpen = detailRows.has(key);
            const details = mobile && hasMobileDetails ? {
              open: detailsOpen,
              toggle: () => setDetailRows((current) => {
                const next = new Set(current);
                if (next.has(key)) next.delete(key);
                else next.add(key);
                return next;
              }),
            } : undefined;
            return (
            <tr
              key={key}
              data-viewed={viewed || undefined}
              data-mobile-details-open={responsiveCards && detailsOpen ? "true" : undefined}
              className="ui-current-item group hover:bg-slate-50 dark:hover:bg-slate-800/40"
            >
              {columns.map((column) => (
                <td
                  key={`${bucket.name}:${column.id}`}
                  className={cellClassName(
                    column,
                    loadingDetails,
                    detailLoadingColumnIds,
                  )}
                  data-label={
                    responsiveCards && !["select", "name", "actions"].includes(column.id)
                      ? surfaceText(column.label)
                      : undefined
                  }
                  data-mobile-actions={
                    responsiveCards && column.id === "actions" ? "true" : undefined
                  }
                  data-mobile-primary={
                    responsiveCards && column.id === "name" ? "true" : undefined
                  }
                  data-mobile-select={
                    responsiveCards && column.id === "select" ? "true" : undefined
                  }
                  data-mobile-detail={detailIds.has(column.id) ? "true" : undefined}
                  data-mobile-layout={responsiveCards ? column.mobileLayout : undefined}
                >
                  {column.render(bucket, column.id === "actions" ? details : undefined)}
                </td>
              ))}
            </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { useMemo } from "react";
import { useNavigate } from "react-router-dom";

import { type BucketMigrationListItem, type BucketMigrationStatus } from "../../../api/managerMigrations";
import DataTableShell, {
  dataTableDefaultActionProps,
  type DataTableColumn,
} from "../../../components/list/DataTableShell";
import { ListActionButton } from "../../../components/list/ListControls";
import { resolveListTableStatus } from "../../../components/list/listTableStatus";
import ListPageSection from "../../../components/list/ListPageSection";
import PageBanner from "../../../components/PageBanner";
import PageEmptyState from "../../../components/PageEmptyState";
import PageShell from "../../../components/PageShell";
import UiBadge from "../../../components/ui/UiBadge";
import UiButton from "../../../components/ui/UiButton";
import { cx } from "../../../components/ui/styles";
import { RefreshIcon } from "../../browser/browserIcons";
import { useExecutionContext } from "../ExecutionContextProvider";
import { managerPageBreadcrumbs } from "../managerBreadcrumbs";
import { useManagerContexts } from "../useManagerContexts";
import { useManagerMigrationsList } from "./hooks";
import {
  formatDateTime,
} from "./shared";

import { migrationLabel } from "./MigrationWorkflow";
import { useManagerI18n } from "../managerI18n";

const SORT_PRIORITY: Record<BucketMigrationStatus, number> = {
  running: 0,
  queued: 1,
  pause_requested: 2,
  cancel_requested: 3,
  paused: 4,
  awaiting_cutover: 5,
  draft: 6,
  failed: 7,
  completed_with_errors: 8,
  canceled: 9,
  completed: 10,
};

export default function ManagerMigrationsListPage() {
  const { text } = useManagerI18n();
  const navigate = useNavigate();
  const { selectedContextId, requiresContextSelection } = useExecutionContext();
  const sourceContextId = selectedContextId ?? "";

  const { contextLabelById, contextsLoading, contextsError } = useManagerContexts();
  const { migrations, migrationsLoading, migrationsError, refresh } = useManagerMigrationsList(sourceContextId);

  const sortedMigrations = useMemo(
    () =>
      [...migrations].sort((left, right) => {
      const priorityLeft = SORT_PRIORITY[left.status] ?? 99;
      const priorityRight = SORT_PRIORITY[right.status] ?? 99;
      if (priorityLeft !== priorityRight) return priorityLeft - priorityRight;
      return right.id - left.id;
    }),
    [migrations]
  );

  const columns = useMemo<DataTableColumn<BucketMigrationListItem>[]>(() => [
    {
      id: "id",
      label: text("Migration"),
      primary: true,
      render: (migration) => (
        <span className="font-medium text-[var(--ui-text)]">#{migration.id}</span>
      ),
    },
    {
      id: "status",
      label: text("Status"),
      headerClassName: "w-px whitespace-nowrap",
      cellClassName: "w-px whitespace-nowrap",
      render: (migration) => (
        <UiBadge tone={migration.failed_items || migration.preparation_status === "blocked" ? "warning" : "info"}>
          {text(migrationLabel(migration))}
        </UiBadge>
      ),
    },
    {
      id: "contexts",
      label: text("Contexts"),
      render: (migration) => {
        const path = `${contextLabelById.get(migration.source_context_id) ?? migration.source_context_id} -> ${contextLabelById.get(migration.target_context_id) ?? migration.target_context_id}`;
        return (
          <div className="min-w-0">
            <div className="truncate" title={path}>{path}</div>
          </div>
        );
      },
    },
    {
      id: "summary",
      label: text("Summary"),
      render: (migration) => migration.status === "draft"
        ? text("{checked}/{total} checked", { checked: migration.preparation_completed_items, total: migration.total_items })
        : text("{verified} verified · {failed} failed · {awaiting} awaiting cutover · {canceled} canceled", {
            verified: migration.completed_items,
            failed: migration.failed_items,
            awaiting: migration.awaiting_items,
            canceled: migration.canceled_items,
          }),
    },
    {
      id: "updated",
      label: text("Updated"),
      headerClassName: "w-px whitespace-nowrap",
      cellClassName: "w-px whitespace-nowrap",
      render: (migration) => formatDateTime(migration.updated_at),
    },
    {
      id: "actions",
      label: text("Actions"),
      align: "right",
      mobileRole: "actions",
      render: (migration) => (
        <ListActionButton
          type="button"
          onClick={() => navigate(`/manager/migrations/${migration.id}`)}
          {...dataTableDefaultActionProps}
        >
          {text("Open")}
        </ListActionButton>
      ),
    },
  ], [contextLabelById, navigate, text]);

  // One explicit consultation state: initial loading, a confirmed failure
  // with a way to retry, a confirmed empty list, or the loaded list. A failed
  // refresh keeps the last loaded results and qualifies them instead.
  const tableStatus = resolveListTableStatus({
    loading: migrationsLoading,
    error: migrationsError,
    rowCount: sortedMigrations.length,
  });
  const staleResults = Boolean(migrationsError) && sortedMigrations.length > 0;

  return (
    <PageShell
      actionPresentation="listing"
      title={text("Bucket Migration")}
      description={text("Track migrations and open an operational view for each run.")}
      breadcrumbs={managerPageBreadcrumbs(text, "migration")}
      actions={[
        {
          label: text("New migration"),
          onClick: () => navigate("/manager/migrations/new"),
        },
      ]}
    >
      {contextsLoading && <PageBanner tone="info">{text("Loading contexts…")}</PageBanner>}
      {contextsError && <PageBanner tone="error">{text(contextsError)}</PageBanner>}

      {!requiresContextSelection ? (
        <PageEmptyState
          title={text("Bucket migration is unavailable in session mode")}
          description={text("This tool needs a persistent execution context so it can resolve source and target inventories before launching a migration.")}
          primaryAction={{ label: text("Open buckets"), to: "/manager/buckets" }}
          tone="warning"
        />
      ) : !sourceContextId ? (
        <PageEmptyState
          title={text("Select a source context before opening bucket migrations")}
          description={text("Choose an execution context to list migration runs that originate from it and to start a new migration.")}
          primaryAction={{ label: text("Open dashboard"), to: "/manager" }}
          tone="warning"
        />
      ) : (
        <ListPageSection
          variant="page"
          title={text("Migrations")}
          countLabel={text(sortedMigrations.length === 1 ? "{count} result loaded" : "{count} results loaded", { count: sortedMigrations.length })}
          actions={
            <UiButton
              variant="secondary"
              size="xs"
              leftIcon={<RefreshIcon className={cx("h-3.5 w-3.5", migrationsLoading && "animate-spin")} />}
              onClick={() => void refresh()}
              disabled={migrationsLoading}
            >
              {text("Refresh")}
            </UiButton>
          }
        >
          {staleResults ? (
            <PageBanner tone="warning">
              {text("The migration list could not be refreshed; showing the last loaded results.")}
            </PageBanner>
          ) : null}
          <DataTableShell
            columns={columns}
            rows={sortedMigrations}
            rowKey={(migration) => migration.id}
            status={tableStatus}
            loadingMessage={text("Loading migrations...")}
            errorMessage={migrationsError ?? text("Unable to load migrations.")}
            emptyMessage={text("No migrations yet.")}
            responsiveCards
          />
        </ListPageSection>
      )}
    </PageShell>
  );
}
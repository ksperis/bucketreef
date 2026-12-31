/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import type { ReactNode } from "react";

import DataTableShell, { type DataTableColumn } from "../../components/list/DataTableShell";
import type { ListTableStatus } from "../../components/list/listTableStatus";
import { useShowBrowserRights } from "./BrowserAccessModeSelect";
import {
  AdminAssociationSectionHeader,
  adminAssociationTableContainerClass,
} from "../admin/AdminAssociationPicker";

export type WorkspaceAccessRow = {
  key: string;
  /**
   * Stable identity of the underlying resource, shared by the direct row and
   * its inherited group rows so counters can count distinct resources.
   */
  resourceKey?: string;
  resource: ReactNode;
  type: ReactNode;
  manager: ReactNode;
  portal?: ReactNode;
  browser?: ReactNode;
  /**
   * Informational browser cells (inherited group grants) stay visible even
   * when the browser feature toggle hides the browser controls.
   */
  browserUngated?: boolean;
  actions: ReactNode;
};

type WorkspaceAccessAddAction = {
  key: string;
  label: ReactNode;
  onAction: () => void;
  disabled?: boolean;
};

type WorkspaceAccessTableProps = {
  title: string;
  rows: WorkspaceAccessRow[];
  resourceLabel: string;
  typeLabel: string;
  managerLabel: string;
  portalLabel: string;
  showPortal?: boolean;
  actionsLabel: string;
  emptyMessage: string;
  status?: ListTableStatus;
  statusMessage?: string;
  countLabel: ReactNode;
  addActions: WorkspaceAccessAddAction[];
  picker?: ReactNode;
};

export default function WorkspaceAccessTable({
  title,
  rows,
  resourceLabel,
  typeLabel,
  managerLabel,
  portalLabel,
  showPortal = true,
  actionsLabel,
  emptyMessage,
  status = rows.length ? "ready" : "empty",
  statusMessage = emptyMessage,
  countLabel,
  addActions,
  picker,
}: WorkspaceAccessTableProps) {
  const showBrowser = useShowBrowserRights();
  const hasBrowserContent = rows.some((row) => row.browser != null);
  const showBrowserColumn = hasBrowserContent
    && (showBrowser || rows.some((row) => row.browser != null && row.browserUngated));
  const columns: DataTableColumn<WorkspaceAccessRow>[] = [
    {
      id: "resource",
      label: resourceLabel,
      primary: true,
      cellClassName: "min-w-[220px] max-w-[320px]",
      render: (row) => row.resource,
    },
    {
      id: "type",
      label: typeLabel,
      render: (row) => row.type,
    },
    {
      id: "manager",
      label: managerLabel,
      render: (row) => row.manager,
    },
    ...(showPortal ? [{
      id: "portal",
      label: portalLabel,
      render: (row: WorkspaceAccessRow) => row.portal,
    }] : []),
    ...(showBrowserColumn ? [{
      id: "browser",
      label: "Browser",
      render: (row: WorkspaceAccessRow) => row.browser,
    }] : []),
    {
      id: "actions",
      label: actionsLabel,
      align: "right",
      mobileRole: "actions",
      render: (row) => row.actions,
    },
  ];

  return (
    <div className="space-y-3">
      <AdminAssociationSectionHeader
        title={title}
        countLabel={countLabel}
        actions={addActions}
      />
      {picker}
      <DataTableShell
        columns={columns}
        rows={rows}
        rowKey={(row) => row.key}
        status={status}
        loadingMessage={statusMessage}
        errorMessage={statusMessage}
        emptyMessage={emptyMessage}
        containerClassName={adminAssociationTableContainerClass}
        responsiveCards
      />
    </div>
  );
}

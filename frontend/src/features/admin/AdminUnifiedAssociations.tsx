/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import type { ReactNode } from "react";

import DataTableShell, { type DataTableColumn } from "../../components/list/DataTableShell";
import { useShowBrowserRights } from "../shared/BrowserAccessModeSelect";
import {
  AdminAssociationSectionHeader,
  adminAssociationTableContainerClass,
} from "./AdminAssociationPicker";

export type AdminUnifiedAssociationRow = {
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

type AdminUnifiedAssociationAddAction = {
  key: string;
  label: ReactNode;
  onAction: () => void;
  disabled?: boolean;
};

type AdminUnifiedAssociationsProps = {
  title: string;
  rows: AdminUnifiedAssociationRow[];
  resourceLabel: string;
  typeLabel: string;
  managerLabel: string;
  portalLabel: string;
  showPortal?: boolean;
  actionsLabel: string;
  emptyMessage: string;
  countLabel: ReactNode;
  addActions: AdminUnifiedAssociationAddAction[];
  picker?: ReactNode;
};

export default function AdminUnifiedAssociations({
  title,
  rows,
  resourceLabel,
  typeLabel,
  managerLabel,
  portalLabel,
  showPortal = true,
  actionsLabel,
  emptyMessage,
  countLabel,
  addActions,
  picker,
}: AdminUnifiedAssociationsProps) {
  const showBrowser = useShowBrowserRights();
  const hasBrowserContent = rows.some((row) => row.browser != null);
  const showBrowserColumn = hasBrowserContent
    && (showBrowser || rows.some((row) => row.browser != null && row.browserUngated));
  const columns: DataTableColumn<AdminUnifiedAssociationRow>[] = [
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
      render: (row: AdminUnifiedAssociationRow) => row.portal,
    }] : []),
    ...(showBrowserColumn ? [{
      id: "browser",
      label: "Browser",
      render: (row: AdminUnifiedAssociationRow) => row.browser,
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
        status={rows.length ? "ready" : "empty"}
        loadingMessage={emptyMessage}
        errorMessage={emptyMessage}
        emptyMessage={emptyMessage}
        containerClassName={adminAssociationTableContainerClass}
        responsiveCards
      />
    </div>
  );
}

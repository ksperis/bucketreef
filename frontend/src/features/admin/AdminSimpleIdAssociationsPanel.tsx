/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import type { Dispatch, ReactNode, SetStateAction } from "react";

import DataTableShell, { type DataTableColumn } from "../../components/list/DataTableShell";
import { ListActions, ListActionButton } from "../../components/list/ListControls";
import {
  AdminAssociationCheckboxPicker,
  AdminAssociationSectionHeader,
  adminAssociationTableContainerClass,
  type AdminAssociationPickerState,
} from "./AdminAssociationPicker";
import type { AdminPrincipalPresentation } from "./AdminPrincipalIdentity";

export type AdminSimpleIdAssociationsState = AdminAssociationPickerState & {
  selected: number[];
  setSelected: Dispatch<SetStateAction<number[]>>;
  browserSelected?: number[];
  setBrowserSelected?: Dispatch<SetStateAction<number[]>>;
  labelById: Map<number, string>;
  principalById?: Map<number, AdminPrincipalPresentation>;
};

type AdminSimpleIdAssociationsPanelProps = {
  state: AdminSimpleIdAssociationsState;
  maxVisibleOptions: number;
  primaryLabel: string;
  actionsLabel: string;
  removeLabel: string;
  loadingMessage: string;
  emptyMessage: string;
  pickerTitle: string;
  searchHint: string;
  fallbackLabel: (id: number) => string;
  searchAriaLabel?: string;
  pickerEmptyMessage?: string;
  normalizeSelection?: (ids: number[]) => number[];
  readOnly?: boolean;
  renderPrincipal?: (id: number, label: string) => ReactNode;
  removalUnavailable?: (id: number) => string | undefined;
  section?: {
    title: string;
    countLabel: ReactNode;
    actionLabel: ReactNode;
  };
};

export default function AdminSimpleIdAssociationsPanel({
  state,
  maxVisibleOptions,
  primaryLabel,
  actionsLabel,
  removeLabel,
  loadingMessage,
  emptyMessage,
  pickerTitle,
  searchHint,
  fallbackLabel,
  searchAriaLabel,
  pickerEmptyMessage,
  normalizeSelection = (ids) => ids,
  readOnly = false,
  renderPrincipal = (_id, label) => label,
  removalUnavailable,
  section,
}: AdminSimpleIdAssociationsPanelProps) {
  const columns: DataTableColumn<number>[] = [
    {
      id: "principal",
      label: primaryLabel,
      primary: true,
      render: (id) => renderPrincipal(id, state.labelById.get(id) ?? fallbackLabel(id)),
    },
    {
      id: "actions",
      label: actionsLabel,
      align: "right",
      mobileRole: "actions",
      render: (id) => removalUnavailable?.(id) ?? (
        <ListActions>
          <ListActionButton
            type="button"
            variant="danger"
            onClick={() =>
              state.setSelected((current) => current.filter((selectedId) => selectedId !== id))
            }
          >
            {removeLabel}
          </ListActionButton>
        </ListActions>
      ),
    },
  ];
  const visibleColumns = readOnly ? columns.slice(0, 1) : columns;

  return (
    <div className="space-y-3">
      {section ? (
        <AdminAssociationSectionHeader
          title={section.title}
          countLabel={section.countLabel}
          actionLabel={readOnly ? undefined : section.actionLabel}
          onAction={() => state.setShowPanel((current) => !current)}
        />
      ) : null}
      {!readOnly && state.showPanel ? (
        <AdminAssociationCheckboxPicker
          state={state}
          title={pickerTitle}
          hint={searchHint}
          searchAriaLabel={searchAriaLabel}
          maxVisibleOptions={maxVisibleOptions}
          loadingLabel={loadingMessage}
          emptyLabel={pickerEmptyMessage}
          onAdd={(ids) => state.setSelected((current) => normalizeSelection([...current, ...ids]))}
        />
      ) : null}
      <DataTableShell
        columns={visibleColumns}
        rows={state.selected}
        rowKey={(id) => id}
        status={state.selected.length ? "ready" : "empty"}
        loadingMessage={loadingMessage}
        errorMessage={emptyMessage}
        emptyMessage={emptyMessage}
        containerClassName={adminAssociationTableContainerClass}
        responsiveCards
      />
    </div>
  );
}

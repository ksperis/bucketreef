/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useState } from "react";
import type { OrganizationPrincipal } from "../../api/organizations";
import type { PaginatedResponse } from "../../api/types";
import usePaginatedOptions, { type PaginatedOptionsQuery } from "../../hooks/usePaginatedOptions";
import type { AdminAssociationPickerState } from "../admin/AdminAssociationPicker";
import useAdminAssociationPickerState from "../admin/useAdminAssociationPickerState";
import { useOrganizationInventoryRefresh, useOrganizationWorkspace } from "./OrganizationContext";

/** Adapt a scoped inventory to the shared association picker, keeping choices across pages. */
export default function useOrganizationAssociationPicker<T extends OrganizationPrincipal>(
  load: (query: PaginatedOptionsQuery) => Promise<PaginatedResponse<T>>,
  { enabled = true, initiallyOpen = false, include, optionLabel = (row) => row.name }: {
    enabled?: boolean;
    initiallyOpen?: boolean;
    include?: (row: T) => boolean;
    optionLabel?: (row: T) => string;
  } = {},
) {
  const { revision } = useOrganizationWorkspace();
  const picker = useAdminAssociationPickerState(initiallyOpen);
  const candidates = usePaginatedOptions(load, { enabled: enabled && picker.open });
  const [picked, setPicked] = useState(() => new Map<number, T>());
  useOrganizationInventoryRefresh(revision, candidates.refresh);

  const options = candidates.items.filter((row) => include?.(row) ?? true);
  const labelled = options.map((row) => ({ id: row.id, label: optionLabel(row) }));
  const reset = () => {
    picker.reset();
    candidates.setSearch("");
    candidates.setPage(1);
  };
  const state: AdminAssociationPickerState = {
    available: labelled,
    visible: labelled,
    search: candidates.search,
    setSearch: candidates.setSearch,
    loading: candidates.loading,
    error: candidates.error,
    onRetry: candidates.refresh,
    showPanel: picker.open,
    setShowPanel: (open) => {
      if (typeof open === "function" ? open(picker.open) : open) picker.setOpen(true);
      else reset();
    },
    selections: picker.selections,
    setSelections: picker.setSelections,
    toggleSelection: (id) => {
      const option = options.find((row) => row.id === id);
      if (!option) return;
      setPicked((previous) => new Map(previous).set(id, option));
      picker.toggleSelection(id);
    },
    pagination: {
      page: candidates.page, pageSize: candidates.pageSize, total: candidates.total,
      onPageChange: candidates.setPage, onPageSizeChange: candidates.setPageSize,
    },
  };

  return { state, picked, reset, loaded: candidates.loaded, pageSize: candidates.pageSize };
}

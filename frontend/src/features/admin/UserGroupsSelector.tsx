/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import type { Dispatch, SetStateAction } from "react";
import type { UiGroupSummary } from "../../api/groups";
import UiUserGroupsPanel from "../shared/UiUserGroupsPanel";

type UserGroupsSelectorProps = {
  groups: UiGroupSummary[];
  groupsLoaded: boolean;
  groupsLoading: boolean;
  maxVisibleOptions: number;
  selectedIds: number[];
  setSelectedIds: Dispatch<SetStateAction<number[]>>;
  search: string;
  setSearch: (value: string) => void;
  visibleGroups: UiGroupSummary[];
  showPanel: boolean;
  setShowPanel: Dispatch<SetStateAction<boolean>>;
  selections: number[];
  setSelections: Dispatch<SetStateAction<number[]>>;
  pagination?: {
    page: number;
    pageSize: number;
    total: number;
    onPageChange: (page: number) => void;
    onPageSizeChange: (pageSize: number) => void;
  };
};

export default function UserGroupsSelector({
  groups,
  groupsLoaded,
  groupsLoading,
  maxVisibleOptions,
  selectedIds,
  setSelectedIds,
  search,
  setSearch,
  visibleGroups,
  showPanel,
  setShowPanel,
  selections,
  setSelections,
  pagination,
}: UserGroupsSelectorProps) {
  const groupById = new Map(groups.map((group) => [group.id, group]));
  const available = visibleGroups.map((group) => ({ id: group.id, label: group.name }));

  return (
    <UiUserGroupsPanel
      state={{
        selected: selectedIds,
        setSelected: setSelectedIds,
        labelById: new Map(
          [...groupById.entries()].map(([id, group]) => [id, group.name]),
        ),
        available,
        visible: available.slice(0, maxVisibleOptions),
        search,
        setSearch,
        loading: groupsLoading,
        showPanel,
        setShowPanel,
        selections,
        setSelections,
        toggleSelection: (id) =>
          setSelections((current) =>
            current.includes(id)
              ? current.filter((selectedId) => selectedId !== id)
              : [...current, id],
          ),
        pagination,
      }}
      maxVisibleOptions={maxVisibleOptions}
      groupsLoaded={groupsLoaded}
    />
  );
}

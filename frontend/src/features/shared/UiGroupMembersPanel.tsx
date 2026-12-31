/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import AdminSimpleIdAssociationsPanel, { type AdminSimpleIdAssociationsState } from "../admin/AdminSimpleIdAssociationsPanel";
import { useGroupsI18n } from "../admin/groupsMessage";

export default function UiGroupMembersPanel({ state, pageSize, readOnly, searchHint }: {
  state: AdminSimpleIdAssociationsState;
  pageSize: number;
  readOnly?: boolean;
  searchHint?: string;
}) {
  const { text } = useGroupsI18n();
  return (
    <AdminSimpleIdAssociationsPanel state={state} maxVisibleOptions={pageSize} readOnly={readOnly}
      primaryLabel={text("user")} actionsLabel={text("actions")} removeLabel={text("remove")}
      loadingMessage={text("loadingUsers")} emptyMessage={text("noLinkedUsers")}
      pickerTitle={text("addUiUsers")} searchHint={searchHint ?? text("filterByEmail")}
      fallbackLabel={(id) => text("userNumber", { id })} searchAriaLabel={text("searchGroupMembers")}
      pickerEmptyMessage={text("noUsersAvailable")}
      normalizeSelection={(ids) => [...new Set(ids)].sort((left, right) => left - right)}
      section={{
        title: text("members"),
        countLabel: text("linkedCount", { count: state.selected.length }),
        actionLabel: state.showPanel ? text("close") : text("addUiUsers"),
      }} />
  );
}

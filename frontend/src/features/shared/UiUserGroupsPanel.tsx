/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { ComponentProps } from "react";
import AdminSimpleIdAssociationsPanel from "../admin/AdminSimpleIdAssociationsPanel";
import { useUserI18n } from "../admin/userMessage";

type Props = Pick<ComponentProps<typeof AdminSimpleIdAssociationsPanel>,
  "state" | "maxVisibleOptions" | "renderPrincipal" | "removalUnavailable"> & {
  groupsLoaded: boolean;
};

export default function UiUserGroupsPanel({ groupsLoaded, ...props }: Props) {
  const { text } = useUserI18n();
  const { state } = props;
  return (
    <AdminSimpleIdAssociationsPanel
      {...props}
      primaryLabel={text("group")}
      actionsLabel={text("actions")}
      removeLabel={text("remove")}
      loadingMessage={text("loadingGroups")}
      emptyMessage={text("noLinkedGroups")}
      pickerTitle={text("addUiGroups")}
      searchHint={text("searchByName")}
      fallbackLabel={(id) => text("groupById", { id })}
      searchAriaLabel={text("searchUiGroups")}
      pickerEmptyMessage={text(groupsLoaded ? "noUiGroupsAvailable" : "noResults")}
      normalizeSelection={(ids) => [...new Set(ids)].sort((left, right) => left - right)}
      section={{
        title: text("linkedUiGroups"),
        countLabel: text("linkedCount", { count: state.selected.length }),
        actionLabel: text(state.showPanel ? "close" : "addUiGroups"),
      }}
    />
  );
}

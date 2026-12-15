/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import {
  AdminAssociationCheckboxPicker,
  resetAdminAssociationPicker,
} from "./AdminAssociationPicker";
import type {
  AdminRgwUserAccessAssociationsState,
} from "./AdminRgwUserAccessAssociationsPanel";
import type { AdminRgwUserAccessLink } from "./adminRgwUserAccessAssociationModel";
import AdminPrincipalIdentity from "./AdminPrincipalIdentity";
import AdminUnifiedAssociations from "./AdminUnifiedAssociations";
import { useAdminI18n } from "./adminI18n";
import { buildRgwUserAssociationRows } from "./AdminRgwUserAssociationRows";

type Props<TUserLink extends AdminRgwUserAccessLink, TGroupLink extends AdminRgwUserAccessLink> = {
  users: AdminRgwUserAccessAssociationsState<TUserLink>;
  groups: AdminRgwUserAccessAssociationsState<TGroupLink>;
  maxVisibleOptions: number;
  ensureUsers: () => void;
  ensureGroups: () => void;
};

export default function AdminRgwUserUiAccess<
  TUserLink extends AdminRgwUserAccessLink,
  TGroupLink extends AdminRgwUserAccessLink,
>({ users, groups, maxVisibleOptions, ensureUsers, ensureGroups }: Props<TUserLink, TGroupLink>) {
  const { text } = useAdminI18n();

  const openUsers = () => {
    resetAdminAssociationPicker(groups);
    users.setSelections([]);
    users.setShowPanel(true);
    ensureUsers();
  };
  const openGroups = () => {
    resetAdminAssociationPicker(users);
    groups.setSelections([]);
    groups.setShowPanel(true);
    ensureGroups();
  };

  const userRows = buildRgwUserAssociationRows(users, {
    keyPrefix: "user",
    typeLabel: text("UI User"),
    removeLabel: text("Remove"),
    fallbackLabel: (id) => text("User #{id}", { id }),
    renderResource: (id, label) => (
      <AdminPrincipalIdentity
        principal={users.principalById?.get(id) ?? { kind: "user", email: label, fallback: label }}
      />
    ),
  });
  const groupRows = buildRgwUserAssociationRows(groups, {
    keyPrefix: "group",
    typeLabel: text("UI Group"),
    removeLabel: text("Remove"),
    fallbackLabel: (id) => text("Group #{id}", { id }),
    renderResource: (id, label) => (
      <AdminPrincipalIdentity
        principal={groups.principalById?.get(id) ?? { kind: "group", name: label, fallback: label }}
      />
    ),
  });

  const renderPicker = <TLink extends AdminRgwUserAccessLink>(
    state: AdminRgwUserAccessAssociationsState<TLink>,
    kind: "users" | "groups",
  ) => (
    <AdminAssociationCheckboxPicker
      state={state}
      title={text(kind === "users" ? "Add UI users" : "Add UI groups")}
      hint={text(kind === "users" ? "(filter by email)" : "(filter by name)")}
      searchAriaLabel={text(kind === "users" ? "Search UI users" : "Search UI groups")}
      maxVisibleOptions={maxVisibleOptions}
      loadingLabel={text(kind === "users" ? "Loading UI users..." : "Loading UI groups...")}
      onAdd={(ids) => {
        state.setSelected((current) => [
          ...current,
          ...ids.map(state.adapter.createLink),
        ]);
      }}
    />
  );

  const rows = [...userRows, ...groupRows];
  return (
    <AdminUnifiedAssociations
      title={text("User access")}
      rows={rows}
      resourceLabel={text("Principal")}
      typeLabel={text("Type")}
      managerLabel={text("Manager")}
      portalLabel={text("Portal")}
      showPortal={false}
      actionsLabel={text("Actions")}
      emptyMessage={text("No user access is linked yet.")}
      countLabel={text("{count} linked", { count: rows.length })}
      addActions={[
        { key: "users", label: text("Add UI users"), onAction: openUsers },
        { key: "groups", label: text("Add UI groups"), onAction: openGroups },
      ]}
      picker={users.showPanel ? renderPicker(users, "users") : groups.showPanel ? renderPicker(groups, "groups") : undefined}
    />
  );
}

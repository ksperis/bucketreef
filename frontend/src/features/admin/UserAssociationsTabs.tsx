/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import type { S3UserMembership } from "../../api/users";
import { defaultAccountAccessGrant, hasAccountAccessRole } from "../../api/accountAccess";
import { useGeneralSettings } from "../../components/GeneralSettingsContext";
import { ListActionButton } from "../../components/list/ListControls";
import { buildAccountAssociationRow } from "./AdminAccountAssociationRow";
import {
  AdminAssociationAccessPickerTable,
  AdminAssociationCheckboxPicker,
  AdminAssociationPickerPanel,
  resetAdminAssociationPicker,
} from "./AdminAssociationPicker";
import type { AdminRgwUserAccessAssociationsState } from "./AdminRgwUserAccessAssociationsPanel";
import type { AdminSimpleIdAssociationsState } from "./AdminSimpleIdAssociationsPanel";
import type { AdminAccountAssociationsState } from "./AdminAccountAssociationsPanel";
import AdminUnifiedAssociations, {
  type AdminUnifiedAssociationRow,
} from "./AdminUnifiedAssociations";
import { useUserI18n, type UserText } from "./userMessage";
import type { StorageAssociationKind } from "./useAdminStorageAssociationEditorState";
import { buildRgwUserAssociationRows } from "./AdminRgwUserAssociationRows";
import { useShowBrowserRights } from "./BrowserAccessModeSelect";
import { ConnectionBrowserAccess, ConnectionManagerAccess, connectionAssociationIds, removeConnectionAssociation } from "./ConnectionWorkspaceAccess";
import { associationSummaryText } from "./associationSummaryMessage";
import { browserAccessModeLabel } from "./AssociationSummary";
import type { AdminInheritedAssociation, AdminInheritedAssociations } from "./adminInheritedAssociations";
import { buildInheritedAssociationRow, inheritedGroupBadges } from "./adminInheritedAssociationRows";

function withGroupProvenance(
  row: AdminUnifiedAssociationRow,
  entry: AdminInheritedAssociation | undefined,
  text: UserText,
): AdminUnifiedAssociationRow {
  if (!entry || entry.groups.length === 0) return row;
  return {
    ...row,
    resource: (
      <span className="flex min-w-0 flex-wrap items-center gap-1.5">
        {row.resource}
        {inheritedGroupBadges(entry, { also: true }, text)}
      </span>
    ),
  };
}

type UserAssociationsTabsProps = {
  maxVisibleOptions: number;
  accountsEnabled?: boolean;
  s3UsersEnabled?: boolean;
  connectionsEnabled?: boolean;
  accounts: AdminAccountAssociationsState;
  s3Users: AdminRgwUserAccessAssociationsState<S3UserMembership>;
  connections: AdminSimpleIdAssociationsState;
  openstack?: AdminSimpleIdAssociationsState;
  inherited?: AdminInheritedAssociations | null;
  onOpenPicker: (kind: StorageAssociationKind) => void;
  onEnsureOptions: (kind: StorageAssociationKind) => void;
};

export default function UserAssociationsTabs({
  maxVisibleOptions,
  accountsEnabled = true,
  s3UsersEnabled = true,
  connectionsEnabled = true,
  accounts,
  s3Users,
  connections,
  openstack,
  inherited,
  onOpenPicker,
  onEnsureOptions,
}: UserAssociationsTabsProps) {
  const { locale, text } = useUserI18n();
  const { generalSettings } = useGeneralSettings();
  const showBrowser = useShowBrowserRights();
  const defaultAccess = defaultAccountAccessGrant();
  const showManagerRole = generalSettings.managed_rgw_accounts_enabled;
  const showPortalRole =
    generalSettings.portal_enabled || accounts.selected.some((entry) => entry.portal_role);

  const accountRows: AdminUnifiedAssociationRow[] = accountsEnabled
    ? accounts.selected.map((entry) => {
        const label = accounts.optionsById.get(entry.id)?.name ?? text("accountById", { id: entry.id });
        const row = buildAccountAssociationRow({
          key: `account-${entry.id}`,
          label,
          resource: label,
          errorId: `admin-account-access-${entry.id}-error`,
          typeLabel: text("rgwAccount"),
          grant: entry,
          update: (grant) => accounts.setSelected((current) =>
            current.map((item) => item.id === entry.id ? { ...item, ...grant } : item)),
          remove: () => accounts.setSelected((current) => current.filter((item) => item.id !== entry.id)),
          removeLabel: text("remove"),
          showManagerRole,
          showPortalRole,
        });
        return withGroupProvenance(row, inherited?.accounts.get(entry.id), text);
      })
    : [];

  const inheritedAccountRows: AdminUnifiedAssociationRow[] = accountsEnabled && inherited
    ? [...inherited.accounts.values()]
        .filter((entry) => !accounts.selected.some((item) => item.id === entry.id))
        .map((entry) => buildInheritedAssociationRow({
          key: `inherited-account-${entry.id}`,
          label: accounts.optionsById.get(entry.id)?.name ?? entry.label ?? text("accountById", { id: entry.id }),
          typeLabel: text("rgwAccount"),
          entry,
          managerLabel: entry.manager ? associationSummaryText("accountAdministrator", locale) : null,
          portalLabel: entry.portalRole
            ? associationSummaryText(entry.portalRole === "portal_manager" ? "portalManager" : "portalUser", locale)
            : null,
          browserLabel: entry.browserMode && entry.browserMode !== "connection"
            ? browserAccessModeLabel(entry.browserMode, locale)
            : null,
          text,
        }))
    : [];

  const directS3UserIds = s3UsersEnabled
    ? s3Users.selected.map((entry) => s3Users.adapter.getId(entry))
    : [];
  const s3UserRows = s3UsersEnabled
    ? buildRgwUserAssociationRows(s3Users, {
        keyPrefix: "rgw-user",
        typeLabel: text("rgwUser"),
        removeLabel: text("remove"),
        fallbackLabel: (id) => text("userById", { id }),
      }).map((row, index) => withGroupProvenance(row, inherited?.s3Users.get(directS3UserIds[index]), text))
    : [];

  const inheritedS3UserRows: AdminUnifiedAssociationRow[] = s3UsersEnabled && inherited
    ? [...inherited.s3Users.values()]
        .filter((entry) => !directS3UserIds.includes(entry.id))
        .map((entry) => buildInheritedAssociationRow({
          key: `inherited-rgw-user-${entry.id}`,
          label: s3Users.labelById.get(entry.id) ?? entry.label ?? text("userById", { id: entry.id }),
          typeLabel: text("rgwUser"),
          entry,
          managerLabel: entry.manager ? text("access") : null,
          browserLabel: entry.browserMode && entry.browserMode !== "connection"
            ? browserAccessModeLabel(entry.browserMode, locale)
            : null,
          text,
        }))
    : [];

  const directConnectionIds = connectionsEnabled
    ? connectionAssociationIds(connections).filter((id) => showBrowser || connections.selected.includes(id))
    : [];
  const connectionRows: AdminUnifiedAssociationRow[] = connectionsEnabled
    ? directConnectionIds.map((id) => withGroupProvenance({
        key: `connection-${id}`,
        resource: connections.labelById.get(id) ?? text("connectionById", { id }),
        type: text("s3Connection"),
        manager: <ConnectionManagerAccess state={connections} id={id} label={connections.labelById.get(id) ?? String(id)} />,
        browser: <ConnectionBrowserAccess state={connections} id={id} label={connections.labelById.get(id) ?? String(id)} />,
        actions: (
          <ListActionButton
            type="button"
            variant="danger"
            onClick={() => removeConnectionAssociation(connections, id, showBrowser)}
          >
            {text("remove")}
          </ListActionButton>
        ),
      }, inherited?.connections.get(id), text))
    : [];

  const inheritedConnectionRows: AdminUnifiedAssociationRow[] = connectionsEnabled && inherited
    ? [...inherited.connections.values()]
        .filter((entry) => !directConnectionIds.includes(entry.id))
        .map((entry) => buildInheritedAssociationRow({
          key: `inherited-connection-${entry.id}`,
          label: connections.labelById.get(entry.id) ?? entry.label ?? text("connectionById", { id: entry.id }),
          typeLabel: text("s3Connection"),
          entry,
          managerLabel: entry.manager ? text("access") : null,
          browserLabel: entry.browserMode ? associationSummaryText("browserAccess", locale) : null,
          text,
        }))
    : [];

  const openStackRows: AdminUnifiedAssociationRow[] = openstack
    ? openstack.selected.map((id) => ({
        key: `openstack-${id}`,
        resource: openstack.labelById.get(id) ?? text("cloudById", { id }),
        type: text("openStackCloud"),
        manager: text("openStackAccess"),
        actions: (
          <ListActionButton
            type="button"
            variant="danger"
            onClick={() =>
              openstack.setSelected((current) => current.filter((selectedId) => selectedId !== id))
            }
          >
            {text("remove")}
          </ListActionButton>
        ),
      }))
    : [];

  const open = (kind: StorageAssociationKind) => {
    onOpenPicker(kind);
    onEnsureOptions(kind);
  };

  let picker = null;
  if (accountsEnabled && accounts.showPanel) {
    const invalidSelection = accounts.selections.some(
      (id) => !hasAccountAccessRole(accounts.accountAccessChoice[id] ?? defaultAccess),
    );
    picker = (
      <AdminAssociationPickerPanel
        title={text("addRgwAccounts")}
        hint={text("searchByName")}
        search={accounts.search}
        onSearchChange={accounts.setSearch}
        loading={accounts.loading}
        availableCount={accounts.available.length}
        maxVisibleOptions={maxVisibleOptions}
        selectedCount={accounts.selections.length}
        loadingLabel={text("loadingAccounts")}
        pagination={accounts.pagination}
        addDisabled={accounts.selections.length === 0 || invalidSelection}
        onCancel={() => resetAdminAssociationPicker(accounts)}
        onAdd={() => {
          if (!accounts.selections.length || invalidSelection) return;
          const next = accounts.selections.map((id) => ({
            id,
            ...(accounts.accountAccessChoice[id] ?? defaultAccess),
            allow_manager_browser_data_access: false,
          }));
          accounts.setSelected((current) => [...current, ...next]);
          resetAdminAssociationPicker(accounts);
        }}
      >
        <AdminAssociationAccessPickerTable
          title={text("availableAccounts")}
          principalLabel={text("account")}
          options={accounts.visible.map((option) => ({
            id: option.id,
            label: option.label,
            selected: accounts.selections.includes(option.id),
            access: accounts.accountAccessChoice[option.id] ?? defaultAccess,
          }))}
          onToggle={accounts.toggleSelection}
          onAccessChange={(id, access) =>
            accounts.setAccountAccessChoice((current) => ({ ...current, [id]: access }))
          }
        />
      </AdminAssociationPickerPanel>
    );
  } else if (s3UsersEnabled && s3Users.showPanel) {
    picker = (
      <AdminAssociationCheckboxPicker
        state={s3Users}
        title={text("addRgwUsers")}
        hint={text("searchByName")}
        maxVisibleOptions={maxVisibleOptions}
        loadingLabel={text("loadingUsers")}
        onAdd={(ids) => {
          s3Users.setSelected((current) => [
            ...current,
            ...ids.map(s3Users.adapter.createLink),
          ]);
        }}
      />
    );
  } else if (connectionsEnabled && connections.showPanel) {
    picker = (
      <AdminAssociationCheckboxPicker
        state={connections}
        title={text("addS3Connections")}
        hint={text("sharedConnectionsOnly")}
        maxVisibleOptions={maxVisibleOptions}
        loadingLabel={text("loadingConnections")}
        onAdd={(ids) => connections.setSelected((current) => [...new Set([...current, ...ids])])}
      />
    );
  } else if (openstack?.showPanel) {
    picker = (
      <AdminAssociationCheckboxPicker
        state={openstack}
        title={text("addOpenStackClouds")}
        hint={text("searchByName")}
        maxVisibleOptions={maxVisibleOptions}
        loadingLabel={text("loadingOpenStackClouds")}
        onAdd={(ids) => openstack.setSelected((current) => [...new Set([...current, ...ids])])}
      />
    );
  }

  const rows = [
    ...accountRows,
    ...inheritedAccountRows,
    ...s3UserRows,
    ...inheritedS3UserRows,
    ...connectionRows,
    ...inheritedConnectionRows,
    ...openStackRows,
  ];
  return (
    <AdminUnifiedAssociations
      title={text("resourceAccess")}
      rows={rows}
      resourceLabel={text("resource")}
      typeLabel={text("type")}
      managerLabel={text("manager")}
      portalLabel={text("portal")}
      actionsLabel={text("actions")}
      emptyMessage={text("noResourceAccess")}
      countLabel={text("linkedCount", { count: rows.length })}
      addActions={[
        ...(accountsEnabled ? [{ key: "accounts", label: text("addRgwAccounts"), onAction: () => open("accounts") }] : []),
        ...(s3UsersEnabled ? [{ key: "s3-users", label: text("addRgwUsers"), onAction: () => open("s3_users") }] : []),
        ...(connectionsEnabled ? [{ key: "connections", label: text("addS3Connections"), onAction: () => open("connections") }] : []),
        ...(openstack ? [{ key: "openstack", label: text("addOpenStackClouds"), onAction: () => open("openstack") }] : []),
      ]}
      picker={picker}
    />
  );
}

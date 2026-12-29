/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useState } from "react";
import { Link } from "react-router-dom";
import client from "../../api/client";
import { listGroupOptions } from "../../api/groups";
import {
  organizationAdminPath, organizationPrincipalPath,
  type OrganizationDetail, type OrganizationGroupPrincipal, type OrganizationUserPrincipal, type PrincipalKind,
} from "../../api/organizations";
import type { PaginatedResponse } from "../../api/types";
import { listUserOptions } from "../../api/users";
import DataTableShell, { type DataTableColumn } from "../../components/list/DataTableShell";
import { ListActions, ListActionButton } from "../../components/list/ListControls";
import { SettingsSection } from "../../components/settings/SettingsLayout";
import { uiMutedTextClass } from "../../components/ui/styles";
import usePaginatedOptions, { type PaginatedOptionsQuery } from "../../hooks/usePaginatedOptions";
import { extractApiError, isRecentWebAuthnRequired } from "../../utils/apiError";
import {
  AdminAssociationCheckboxOptions, AdminAssociationPickerPanel, AdminAssociationSectionHeader,
  adminAssociationTableContainerClass,
} from "./AdminAssociationPicker";
import AdminPrincipalIdentity, { type AdminPrincipalPresentation } from "./AdminPrincipalIdentity";
import { useAdminI18n } from "./adminI18n";
import type { OrganizationAction } from "./OrganizationFields";

type PickerSection = "members" | "administrators";
type PickerState = { section: PickerSection; kind: PrincipalKind };
type PrincipalOption = { id: number; label: string; presentation: AdminPrincipalPresentation };

const loadUsers = async (query: PaginatedOptionsQuery): Promise<PaginatedResponse<PrincipalOption>> => {
  const response = await listUserOptions(query);
  return {
    ...response,
    items: response.items.map((user) => ({
      id: user.id,
      label: user.email,
      presentation: {
        kind: "user",
        email: user.email,
        fullName: user.full_name,
        avatar: user.avatar,
        fallback: user.email,
      },
    })),
  };
};

const loadGroups = async (query: PaginatedOptionsQuery): Promise<PaginatedResponse<PrincipalOption>> => {
  const response = await listGroupOptions(query);
  return {
    ...response,
    items: response.items.map((group) => ({
      id: group.id,
      label: group.name,
      presentation: {
        kind: "group",
        name: group.name,
        description: group.description ?? null,
        avatar: group.avatar,
        fallback: group.name,
      },
    })),
  };
};

type MemberRow = {
  key: string;
  principal: AdminPrincipalPresentation;
  typeLabel: string;
  isAdmin: boolean;
};

type AdministratorRow = {
  key: string;
  principal: AdminPrincipalPresentation;
  typeLabel: string;
  kind: PrincipalKind;
  principalId: number;
};

function userPresentation(user: OrganizationUserPrincipal): AdminPrincipalPresentation {
  return {
    kind: "user",
    email: user.email,
    fullName: user.full_name,
    avatar: user.avatar,
    fallback: user.name,
  };
}

function groupPresentation(group: OrganizationGroupPrincipal): AdminPrincipalPresentation {
  return {
    kind: "group",
    name: group.name,
    description: group.description,
    avatar: group.avatar,
    fallback: group.name,
  };
}

export default function OrganizationPrincipalsPanel({ organization, busy, perform }: {
  organization: OrganizationDetail;
  busy: boolean;
  perform: OrganizationAction;
}) {
  const { text } = useAdminI18n();
  const [picker, setPicker] = useState<PickerState | null>(null);
  const [selections, setSelections] = useState<number[]>([]);
  const userCatalog = usePaginatedOptions(loadUsers, { enabled: picker?.kind === "user" });
  const groupCatalog = usePaginatedOptions(loadGroups, { enabled: picker?.kind === "group" });

  const userAdminIds = new Set(organization.user_admins.map((row) => row.id));
  const groupAdminIds = new Set(organization.group_admins.map((row) => row.id));

  const closePicker = () => {
    setPicker(null);
    setSelections([]);
  };
  const openPicker = (section: PickerSection, kind: PrincipalKind) => {
    setSelections([]);
    setPicker({ section, kind });
  };

  const memberRows: MemberRow[] = [
    ...organization.users.map((user) => ({
      key: `member-user-${user.id}`,
      principal: userPresentation(user),
      typeLabel: text("UI User"),
      isAdmin: userAdminIds.has(user.id),
    })),
    ...organization.groups.map((group) => ({
      key: `member-group-${group.id}`,
      principal: groupPresentation(group),
      typeLabel: text("UI Group"),
      isAdmin: groupAdminIds.has(group.id),
    })),
  ];

  const administratorRows: AdministratorRow[] = [
    ...organization.user_admins.map((user) => ({
      key: `admin-user-${user.id}`,
      principal: userPresentation(user),
      typeLabel: text("UI User"),
      kind: "user" as const,
      principalId: user.id,
    })),
    ...organization.group_admins.map((group) => ({
      key: `admin-group-${group.id}`,
      principal: groupPresentation(group),
      typeLabel: text("UI Group"),
      kind: "group" as const,
      principalId: group.id,
    })),
  ];

  const memberColumns: DataTableColumn<MemberRow>[] = [
    {
      id: "principal",
      label: text("Principal"),
      primary: true,
      cellClassName: "min-w-[220px] max-w-[320px]",
      render: (row) => <AdminPrincipalIdentity principal={row.principal} />,
    },
    {
      id: "type",
      label: text("Type"),
      render: (row) => row.typeLabel,
    },
    {
      id: "administrator",
      label: text("Administrator"),
      render: (row) => (row.isAdmin
        ? text("Administrator")
        : <span className={uiMutedTextClass}>—</span>),
    },
  ];

  const administratorColumns: DataTableColumn<AdministratorRow>[] = [
    {
      id: "principal",
      label: text("Principal"),
      primary: true,
      cellClassName: "min-w-[220px] max-w-[320px]",
      render: (row) => <AdminPrincipalIdentity principal={row.principal} />,
    },
    {
      id: "type",
      label: text("Type"),
      render: (row) => row.typeLabel,
    },
    {
      id: "actions",
      label: text("Actions"),
      align: "right",
      mobileRole: "actions",
      render: (row) => (
        <ListActions>
          <ListActionButton
            type="button"
            variant="danger"
            disabled={busy}
            onClick={() => void perform(async () => {
              await client.delete(organizationAdminPath(organization.id, row.kind, row.principalId));
            })}
          >
            {text("Revoke administration")}
          </ListActionButton>
        </ListActions>
      ),
    },
  ];

  const catalog = picker?.kind === "user" ? userCatalog : picker?.kind === "group" ? groupCatalog : null;
  const linkedIds = picker
    ? picker.section === "members"
      ? picker.kind === "user"
        ? new Set(organization.users.map((row) => row.id))
        : new Set(organization.groups.map((row) => row.id))
      : picker.kind === "user" ? userAdminIds : groupAdminIds
    : new Set<number>();
  const available = catalog ? catalog.items.filter((option) => !linkedIds.has(option.id)) : [];

  const addSelected = () => {
    if (!picker || !catalog || !selections.length) return;
    const { section, kind } = picker;
    const ids = [...selections];
    const labels = new Map(catalog.items.map((option) => [option.id, option.label]));
    closePicker();
    // Apply the selection in order inside one step-up window: a rejected
    // principal stops the batch and surfaces its blocker in the page banner.
    void perform(async () => {
      for (const id of ids) {
        const target = section === "members"
          ? organizationPrincipalPath(organization.id, kind, id)
          : organizationAdminPath(organization.id, kind, id);
        try {
          await client.put(target);
        } catch (cause) {
          if (isRecentWebAuthnRequired(cause)) throw cause;
          throw new Error(`${labels.get(id) ?? `#${id}`}: ${extractApiError(cause, text("Could not save changes"))}`);
        }
      }
    });
  };

  const pickerPanel = picker && catalog ? (
    <AdminAssociationPickerPanel
      title={text(picker.kind === "user" ? "Add UI users" : "Add UI groups")}
      hint={text(picker.kind === "user" ? "(filter by email)" : "(filter by name)")}
      search={catalog.search}
      onSearchChange={catalog.setSearch}
      searchAriaLabel={text(picker.kind === "user" ? "Search UI users" : "Search UI groups")}
      loading={catalog.loading}
      error={catalog.error}
      onRetry={catalog.refresh}
      loadingLabel={text(picker.kind === "user" ? "Loading UI users..." : "Loading UI groups...")}
      availableCount={available.length}
      maxVisibleOptions={catalog.pageSize}
      selectedCount={selections.length}
      pagination={{
        page: catalog.page,
        pageSize: catalog.pageSize,
        total: catalog.total,
        onPageChange: catalog.setPage,
        onPageSizeChange: catalog.setPageSize,
      }}
      onCancel={closePicker}
      onAdd={addSelected}
      addDisabled={busy || catalog.loading || Boolean(catalog.error) || !selections.length}
    >
      <AdminAssociationCheckboxOptions
        options={available}
        selectedIds={selections}
        onToggle={(id) => setSelections((current) => (
          current.includes(id) ? current.filter((selected) => selected !== id) : [...current, id]
        ))}
        getLabel={(option) => option.label}
      />
    </AdminAssociationPickerPanel>
  ) : null;

  const membersAddDisabled = busy || !organization.is_active;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-3">
        <Link to={`/admin/users?organization_id=${organization.id}`}>{text("UI Users")} ({organization.users.length})</Link>
        <Link to={`/admin/groups?organization_id=${organization.id}`}>{text("UI Groups")} ({organization.groups.length})</Link>
      </div>
      <SettingsSection presentation="compact" title={text("Administrators")}>
        <div className="space-y-3">
          <AdminAssociationSectionHeader
            title={text("Administrators")}
            countLabel={text("{count} linked", { count: administratorRows.length })}
            actions={[
              { key: "users", label: text("Add UI users"), onAction: () => openPicker("administrators", "user"), disabled: busy },
              { key: "groups", label: text("Add UI groups"), onAction: () => openPicker("administrators", "group"), disabled: busy },
            ]}
          />
          {picker?.section === "administrators" ? pickerPanel : null}
          <DataTableShell
            columns={administratorColumns}
            rows={administratorRows}
            rowKey={(row) => row.key}
            status={administratorRows.length ? "ready" : "empty"}
            loadingMessage={text("No administrators")}
            errorMessage={text("No administrators")}
            emptyMessage={text("No administrators")}
            containerClassName={adminAssociationTableContainerClass}
            responsiveCards
          />
        </div>
      </SettingsSection>
      <SettingsSection presentation="compact" title={text("Members")}>
        <div className="space-y-3">
          <AdminAssociationSectionHeader
            title={text("Members")}
            countLabel={text("{count} linked", { count: memberRows.length })}
            actions={[
              { key: "users", label: text("Add UI users"), onAction: () => openPicker("members", "user"), disabled: membersAddDisabled },
              { key: "groups", label: text("Add UI groups"), onAction: () => openPicker("members", "group"), disabled: membersAddDisabled },
            ]}
          />
          {picker?.section === "members" ? pickerPanel : null}
          <DataTableShell
            columns={memberColumns}
            rows={memberRows}
            rowKey={(row) => row.key}
            status={memberRows.length ? "ready" : "empty"}
            loadingMessage={text("No members")}
            errorMessage={text("No members")}
            emptyMessage={text("No members")}
            containerClassName={adminAssociationTableContainerClass}
            responsiveCards
          />
        </div>
      </SettingsSection>
    </div>
  );
}
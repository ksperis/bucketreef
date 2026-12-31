/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { AdminUserSortBy, User } from "../../api/users";
import UserAvatar from "../../components/UserAvatar";
import ToolbarSearchInput from "../../components/ToolbarSearchInput";
import DataTableShell, {
  dataTableDefaultActionProps,
  type DataTableColumn,
} from "../../components/list/DataTableShell";
import ListPageSection from "../../components/list/ListPageSection";
import { ListActions, ListActionButton, ListActionLink, ListBadge } from "../../components/list/ListControls";
import TableSortControls from "../../components/list/TableSortControls";
import { resolveListTableStatus } from "../../components/list/listTableStatus";
import { cx, uiMutedTextClass } from "../../components/ui/styles";
import { intlLocale } from "../../i18n";
import { formatLocalDateTime } from "../../utils/dateTime";
import { isAdminLikeRole } from "../../utils/workspaces";
import {
  CompactAssociationSummary,
  accountAssociationRoleLabels,
  connectionBrowserRoleLabels,
  s3UserBrowserRoleLabels,
  type CompactAssociationCategory,
} from "./AssociationSummary";
import { buildAccessAuditHref } from "./accessAuditLink";
import type { UsersText } from "./usersMessage";
import type { UiLanguage } from "../../components/language";
import type { AdminOrganizationListFilter } from "./useAdminOrganizationFilter";
import OrganizationBadge from "./OrganizationBadge";
import { UserInvitationBadge } from "../shared/UserInvitationPanel";

type Props = {
  users: User[];
  accountOptionsById: ReadonlyMap<number, { name: string }>;
  locale: UiLanguage;
  text: UsersText;
  roleLabel: (role: User["role"]) => string;
  cephAdminFeatureEnabled: boolean;
  currentUserId: number | null;
  currentIsSuperAdmin: boolean;
  busyId: number | null;
  loading: boolean;
  error: string | null;
  totalUsers: number;
  filter: string;
  onFilterChange: (value: string) => void;
  organizationFilter?: AdminOrganizationListFilter;
  sort: { field: AdminUserSortBy; direction: "asc" | "desc" };
  onSort: (field: AdminUserSortBy) => void;
  page: number;
  pageSize: number;
  onPageChange: (page: number) => void;
  onPageSizeChange: (pageSize: number) => void;
  onEdit: (user: User) => void;
  onDelete: (user: User) => void;
};

export default function AdminUsersList({
  users,
  accountOptionsById,
  locale,
  text,
  roleLabel,
  cephAdminFeatureEnabled,
  currentUserId,
  currentIsSuperAdmin,
  busyId,
  loading,
  error,
  totalUsers,
  filter,
  onFilterChange,
  organizationFilter,
  sort,
  onSort,
  page,
  pageSize,
  onPageChange,
  onPageSizeChange,
  onEdit,
  onDelete,
}: Props) {
  const formatLastLogin = (value?: string | null) =>
    formatLocalDateTime(value, intlLocale(locale));

  const renderAssociationSummary = (user: User) => {
    const access = user.effective_access;
    const accountItems = access.account_associations.map((association) => {
      const label =
        accountOptionsById.get(association.account_id)?.name ?? association.name;
      return {
        id: association.account_id,
        label,
        role_labels: accountAssociationRoleLabels(
          {
            id: association.account_id,
            label,
            manager_role: association.manager_role,
            portal_role: association.portal_role,
            browser_mode: association.browser_mode,
          },
          locale,
        ),
      };
    });
    const s3UserItems = access.s3_user_associations.map((association) => ({
      id: association.id,
      label: association.name,
      role_labels: s3UserBrowserRoleLabels(association.browser_mode, locale),
    }));
    const connectionItems = access.s3_connection_associations.map((association) => ({
      id: association.id,
      label: association.name,
      role_labels: connectionBrowserRoleLabels(association.browser_access, locale),
    }));
    const categories: CompactAssociationCategory[] = [
      {
        id: "accounts",
        label: text("accounts"),
        itemLabel: text("rgwAccount"),
        items: accountItems,
      },
      { id: "s3_users", label: text("rgwUsers"), itemLabel: text("rgwUser"), items: s3UserItems },
      { id: "connections", label: text("s3Connections"), itemLabel: text("s3Connection"), items: connectionItems },
    ];
    return <CompactAssociationSummary categories={categories} />;
  };

  const columns: Array<DataTableColumn<User, AdminUserSortBy>> = [
    {
      id: "user",
      label: text("user"),
      field: "name",
      primary: true,
      rowLabel: (user) => user.full_name?.trim() || user.email,
      render: (user) => {
        const fullName = user.full_name?.trim();
        return (
          <span className="flex min-w-0 items-center gap-2.5">
            <UserAvatar avatar={user.avatar} name={fullName || user.email} email={user.email} size="md" decorative />
            <span className="min-w-0">
              <span className="flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-0.5">
                <span className="min-w-0 break-words">{fullName || user.email}</span>
                <OrganizationBadge name={user.organization_name} />
                {user.invitation && <UserInvitationBadge invitation={user.invitation} />}
              </span>
              {fullName && (
                <span className={cx("block break-all text-[11px] font-medium", uiMutedTextClass)}>
                  {user.email}
                </span>
              )}
            </span>
          </span>
        );
      },
    },
    {
      id: "role",
      label: text("role"),
      field: "role",
      mobileLayout: "compact",
      render: (user) => (
        <div className="ui-wrap-row">
          <span>{roleLabel(user.role)}</span>
          {cephAdminFeatureEnabled &&
            isAdminLikeRole(user.role) &&
            user.can_access_ceph_admin && (
              <ListBadge tone="warning" className="uppercase tracking-wide">
                {text("cephAdmin")}
              </ListBadge>
            )}
        </div>
      ),
    },
    {
      id: "last_login_at",
      mobileDetail: true,
      label: text("lastLogin"),
      field: "last_login_at",
      mobileLayout: "compact",
      render: (user) => formatLastLogin(user.last_login_at),
    },
    {
      id: "associations",
      mobileDetail: true,
      label: text("storageAssociations"),
      field: "accounts",
      mobileLabel: text("links"),
      render: renderAssociationSummary,
    },
    {
      id: "actions",
      label: text("actions"),
      align: "right",
      field: null,
      mobileRole: "actions",
      mobileActions: (user) => {
        const isCurrentUser = currentUserId !== null && user.id === currentUserId;
        const canManage = currentIsSuperAdmin || (user.role !== "ui_admin" && user.role !== "ui_superadmin");
        return [
          { id: "edit", isDefault: true, label: text("edit"), onSelect: () => onEdit(user), disabled: !canManage },
          { id: "review", label: text("reviewAccess"), to: buildAccessAuditHref({ userId: user.id }) },
          { id: "delete", label: busyId === user.id ? text("deleting") : text("delete"), onSelect: () => onDelete(user), danger: true,
            disabled: busyId === user.id || isCurrentUser || !canManage,
            disabledReason: isCurrentUser ? text("cannotDeleteSelf") : !canManage ? text("standardUsersOnly") : undefined },
        ];
      },
      cellClassName: "min-w-[220px]",
      render: (user) => {
        const isCurrentUser = currentUserId !== null && user.id === currentUserId;
        const canManage = currentIsSuperAdmin || (user.role !== "ui_admin" && user.role !== "ui_superadmin");
        return (
          <ListActions>
            <ListActionButton type="button" onClick={() => onEdit(user)} disabled={!canManage} {...dataTableDefaultActionProps}>
              {text("edit")}
            </ListActionButton>
            <ListActionLink to={buildAccessAuditHref({ userId: user.id })}>{text("reviewAccess")}</ListActionLink>
            <ListActionButton
              type="button"
              onClick={() => onDelete(user)}
              variant="danger"
              disabled={busyId === user.id || isCurrentUser || !canManage}
              title={isCurrentUser ? text("cannotDeleteSelf") : !canManage ? text("standardUsersOnly") : undefined}
            >
              {busyId === user.id ? text("deleting") : text("delete")}
            </ListActionButton>
          </ListActions>
        );
      },
    },
  ];
  const tableStatus = resolveListTableStatus({ loading, error, rowCount: users.length });

  return (
    <ListPageSection
      variant="page"
      mobileSort={(
        <TableSortControls
          columns={columns}
          sort={{ field: sort.field, direction: sort.direction, onSort }}
          labels={{
            sortBy: text("sortBy"),
            direction: text("direction"),
            ascending: text("ascending"),
            descending: text("descending"),
          }}
        />
      )}
      title={text("users")}
      countLabel={text(totalUsers === 1 ? "entryCount" : "entriesCount", { count: totalUsers })}
      search={(
        <ToolbarSearchInput
          value={filter}
          onChange={onFilterChange}
          placeholder={text("searchPlaceholder")}
          className="min-w-0 flex-1 sm:w-64 md:w-72"
        />
      )}
      filters={organizationFilter?.control}
      activeFilterCount={organizationFilter?.active ? 1 : 0}
      onResetFilters={organizationFilter?.onClear}
    >
      <DataTableShell
        columns={columns}
        rows={users}
        rowKey={(user) => user.id}
        status={tableStatus}
        loadingMessage={text("loadingUsers")}
        errorMessage={text("loadError")}
        emptyMessage={filter.trim() ? text("noMatches") : text("noUsers")}
        primaryColumnId="user"
        responsiveCards
        compactMobile
        tableClassName="ui-data-table"
        sort={{ field: sort.field, direction: sort.direction, onSort }}
        pagination={{
          page,
          pageSize,
          total: totalUsers,
          onPageChange,
          onPageSizeChange,
          disabled: loading,
        }}
      />
    </ListPageSection>
  );
}

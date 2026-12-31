import { useGeneralSettings } from "../../components/GeneralSettingsContext";
/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import ListToolbar from "../../components/ListToolbar";
import ToolbarSearchInput from "../../components/ToolbarSearchInput";
import PaginationControls from "../../components/PaginationControls";
import { ListActionButton, ListActions } from "../../components/list/ListControls";
import {
  useId,
  type Dispatch,
  type ReactNode,
  type SetStateAction,
} from "react";
import PageTabs, { PageTabPanel } from "../../components/PageTabs";
import {
  hasAccountAccessRole,
  type AccountAccessGrant,
} from "../../api/accountAccess";

import UiButton from "../../components/ui/UiButton";
import UiCheckboxField from "../../components/ui/UiCheckboxField";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import { cx, uiCardMutedClass, uiMutedTextClass, uiTableContainerClass } from "../../components/ui/styles";
import {
  AccountAccessRoleValidationMessage,
  ManagerAccountRoleSelect,
  BrowserAccountRoleSelect,
  PortalAccountRoleSelect,
} from "../shared/AccountAccessRoleSelectors";
import { useShowBrowserRights } from "../shared/BrowserAccessModeSelect";
import type { AdminAssociationOption } from "./adminAssociationOptions";
import { useAdminAssociationI18n } from "./adminAssociationMessages";
import "./adminAssociations.css";

const adminAssociationAddPanelClass = cx(uiCardMutedClass, "space-y-2 px-3 py-2");
export const adminAssociationPanelClass = "mt-3 min-w-0 space-y-3";
export const adminAssociationTableContainerClass = uiTableContainerClass;

export type AdminAssociationPickerState = {
  available: AdminAssociationOption[];
  visible: AdminAssociationOption[];
  search: string;
  setSearch: (value: string) => void;
  loading: boolean;
  error?: string | null;
  onRetry?: () => void;
  showPanel: boolean;
  setShowPanel: Dispatch<SetStateAction<boolean>>;
  selections: number[];
  setSelections: Dispatch<SetStateAction<number[]>>;
  toggleSelection: (id: number) => void;
  pagination?: {
    page: number;
    pageSize: number;
    total: number;
    onPageChange: (page: number) => void;
    onPageSizeChange: (pageSize: number) => void;
  };
};

export function resetAdminAssociationPicker(state: AdminAssociationPickerState) {
  state.setShowPanel(false);
  state.setSelections([]);
  state.setSearch("");
}

const adminAssociationOptionLabelClass = "flex items-center gap-2 ui-body text-slate-700 dark:text-slate-200";
const adminAssociationAccountOptionLabelClass =
  "flex min-w-48 items-center gap-2 ui-body text-slate-700 dark:text-slate-200";
const adminAssociationOptionRowClass = (selected: boolean) =>
  `flex items-center justify-between rounded-md px-2 py-1 ${
    selected ? "bg-[var(--ui-selected-bg)]" : "hover:bg-[var(--ui-hover)]"
  }`;

type AdminAssociationOptionCheckboxProps = Omit<
  React.ComponentProps<typeof UiCheckboxField>,
  "checkboxClassName"
> & {
  account?: boolean;
};

function AdminAssociationOptionCheckbox({
  account = false,
  className,
  ...props
}: AdminAssociationOptionCheckboxProps) {
  return (
    <UiCheckboxField
      {...props}
      className={cx(
        account ? adminAssociationAccountOptionLabelClass : adminAssociationOptionLabelClass,
        className,
      )}
    />
  );
}

type AdminAssociationSectionHeaderProps = {
  title: string;
  countLabel: ReactNode;
  actionLabel?: ReactNode;
  onAction?: () => void;
  actions?: Array<{
    key: string;
    label: ReactNode;
    onAction: () => void;
    disabled?: boolean;
  }>;
};

export function AdminAssociationSectionHeader({
  title,
  countLabel,
  actionLabel,
  onAction,
  actions,
}: AdminAssociationSectionHeaderProps) {
  return (
    <div
      className="admin-association-section-header flex min-w-0 flex-wrap items-center justify-between gap-2"
      role="region"
      aria-label={title}
    >
      <span className={cx("ui-caption", uiMutedTextClass)}>{countLabel}</span>
      <ListActions>
        {actions?.map((action) => (
          <ListActionButton
            key={action.key}
            onClick={action.onAction}
            disabled={action.disabled}
          >
            {action.label}
          </ListActionButton>
        ))}
        {actionLabel != null && onAction ? (
          <ListActionButton onClick={onAction}>{actionLabel}</ListActionButton>
        ) : null}
      </ListActions>
    </div>
  );
}

type AdminAssociationTab<T extends string> = {
  id: T;
  label: string;
  count: number;
  actionLabel: string;
  onAction: () => void;
  hint?: string;
  content: ReactNode;
};

/** Association counts and actions belong to their subtab, above its unframed table. */
export function AdminAssociationTabs<T extends string>({
  tabs,
  activeTab,
  onChange,
}: {
  tabs: AdminAssociationTab<T>[];
  activeTab: T;
  onChange: (tab: T) => void;
}) {
  const idPrefix = `admin-associations-${useId().replaceAll(":", "")}`;
  const { text } = useAdminAssociationI18n();
  const active = tabs.find((tab) => tab.id === activeTab);
  return (
    <div className="admin-association-tabs min-w-0 space-y-3">
      <PageTabs
        variant="bar"
        ariaLabel={text("associationTypes")}
        idPrefix={idPrefix}
        tabs={tabs.map(({ id, label }) => ({ id, label }))}
        activeTab={activeTab}
        onChange={(id) => onChange(id as T)}
      />
      <PageTabPanel idPrefix={idPrefix} tabId={activeTab} className="min-w-0">
        {active ? (
          <div className="space-y-3">
            <AdminAssociationSectionHeader
              title={active.label}
              countLabel={text("linkedCount", { count: active.count })}
              actionLabel={active.actionLabel}
              onAction={active.onAction}
            />
            {active.hint ? (
              <p className={cx("ui-caption", uiMutedTextClass)}>{active.hint}</p>
            ) : null}
            {active.content}
          </div>
        ) : null}
      </PageTabPanel>
    </div>
  );
}

type AdminAssociationLinkedTableProps = {
  title: string;
  toolbar?: Omit<AdminAssociationSectionHeaderProps, "title">;
  headers: Array<{ label: ReactNode; align?: "left" | "right" }>;
  hasItems: boolean;
  emptyLabel: ReactNode;
  rows: ReactNode;
  picker?: ReactNode;
};

export function AdminAssociationLinkedTable({
  title,
  toolbar,
  headers,
  hasItems,
  emptyLabel,
  rows,
  picker,
}: AdminAssociationLinkedTableProps) {
  return (
    <div className="space-y-3">
      {toolbar ? <AdminAssociationSectionHeader title={title} {...toolbar} /> : null}
      <div className={adminAssociationTableContainerClass}>
        <table className="ui-data-table" aria-label={title}>
          <thead>
            <tr>
              {headers.map((header, index) => (
                <th
                  key={index}
                  className={
                    header.align === "right"
                      ? "w-px whitespace-nowrap text-right"
                      : "text-left"
                  }
                >
                  {header.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {hasItems ? (
              rows
            ) : (
              <tr>
                <td colSpan={headers.length} className="ui-table-secondary">
                  {emptyLabel}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {picker}
    </div>
  );
}

type AdminAssociationAccessPickerOption = {
  id: number;
  label: string;
  selected: boolean;
  access: AccountAccessGrant;
};

type AdminAssociationAccessPickerTableProps = {
  title: string;
  principalLabel: string;
  options: readonly AdminAssociationAccessPickerOption[];
  onToggle: (id: number) => void;
  onAccessChange: (id: number, access: AccountAccessGrant) => void;
};

/**
 * Account-scoped association pickers use the same column model as linked
 * association tables so role labels are defined once in the header.
 */
export function AdminAssociationAccessPickerTable({
  title,
  principalLabel,
  options,
  onToggle,
  onAccessChange,
}: AdminAssociationAccessPickerTableProps) {
  const { generalSettings } = useGeneralSettings();
  const showManagerRole = generalSettings.managed_rgw_accounts_enabled;
  const showBrowserRole = useShowBrowserRights();
  const showPortalRole = generalSettings.portal_enabled || options.some(({ access }) => access.portal_role);
  const prefix = "admin-association-picker-" + useId().replaceAll(":", "");
  const { text } = useAdminAssociationI18n();
  if (options.length === 0) return null;

  return (
    <div className={adminAssociationTableContainerClass}>
      <table className="ui-data-table" aria-label={title}>
        <thead>
          <tr>
            <th className="text-left">{principalLabel}</th>
            {showManagerRole && <th className="text-left">{text("managerRole")}</th>}
            {showPortalRole && <th className="text-left">{text("portalRole")}</th>}
            {showBrowserRole && <th className="text-left">Browser</th>}
          </tr>
        </thead>
        <tbody>
          {options.map((option) => {
            const invalid = option.selected && !hasAccountAccessRole(option.access);
            const errorId = prefix + "-" + option.id + "-error";
            return (
              <tr
                key={option.id}
                className={
                  option.selected
                    ? "bg-[var(--ui-selected-bg)]"
                    : "hover:bg-[var(--ui-hover)]"
                }
              >
                <td className="ui-table-primary min-w-[220px]">
                  <AdminAssociationOptionCheckbox
                    account
                    checked={option.selected}
                    onChange={() => onToggle(option.id)}
                  >
                    <span className="break-words">{option.label}</span>
                  </AdminAssociationOptionCheckbox>
                  {invalid ? (
                    <AccountAccessRoleValidationMessage
                      id={errorId}
                      value={option.access}
                    />
                  ) : null}
                </td>
                {showManagerRole && <td>
                  <ManagerAccountRoleSelect
                    label={option.label}
                    value={option.access}
                    onChange={(access) => onAccessChange(option.id, access)}
                    showLabel={false}
                    fieldClassName="w-full md:w-52"
                    invalid={invalid}
                    describedBy={invalid ? errorId : undefined}
                  />
                </td>}
                {showPortalRole && <td>
                  <PortalAccountRoleSelect
                    label={option.label}
                    value={option.access}
                    onChange={(access) => onAccessChange(option.id, access)}
                    showLabel={false}
                    fieldClassName="w-full md:w-44"
                    invalid={invalid}
                    describedBy={invalid ? errorId : undefined}
                  />
                </td>}
                {showBrowserRole && <td>
                  <BrowserAccountRoleSelect
                    label={option.label}
                    value={option.access}
                    onChange={(access) => onAccessChange(option.id, access)}
                    invalid={invalid}
                    describedBy={invalid ? errorId : undefined}
                  />
                </td>}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

type AdminAssociationCheckboxOptionsProps<T extends { id: number }> = {
  options: readonly T[];
  selectedIds: readonly number[];
  onToggle: (id: number) => void;
  getLabel: (option: T) => ReactNode;
};

export function AdminAssociationCheckboxOptions<T extends { id: number }>({
  options,
  selectedIds,
  onToggle,
  getLabel,
}: AdminAssociationCheckboxOptionsProps<T>) {
  return (
    <>
      {options.map((option) => {
        const isSelected = selectedIds.includes(option.id);
        return (
          <div key={option.id} className={adminAssociationOptionRowClass(isSelected)}>
            <AdminAssociationOptionCheckbox
              checked={isSelected}
              onChange={() => onToggle(option.id)}
            >
              <span>{getLabel(option)}</span>
            </AdminAssociationOptionCheckbox>
          </div>
        );
      })}
    </>
  );
}

type AdminAssociationPickerPanelProps = {
  title: ReactNode;
  hint?: ReactNode;
  search: string;
  onSearchChange: (value: string) => void;
  loading: boolean;
  error?: ReactNode;
  onRetry?: () => void;
  availableCount: number;
  maxVisibleOptions: number;
  selectedCount: number;
  onCancel: () => void;
  onAdd: () => void;
  addDisabled: boolean;
  loadingLabel: ReactNode;
  searchAriaLabel?: string;
  emptyLabel?: ReactNode;
  addLabel?: ReactNode;
  children: ReactNode;
  pagination?: {
    page: number;
    pageSize: number;
    total: number;
    onPageChange: (page: number) => void;
    onPageSizeChange?: (pageSize: number) => void;
    pageSizeOptions?: number[];
  };
};

type AdminAssociationCheckboxPickerProps = Pick<
  AdminAssociationPickerPanelProps,
  "title" | "hint" | "loadingLabel" | "searchAriaLabel" | "emptyLabel" | "maxVisibleOptions"
> & {
  state: AdminAssociationPickerState;
  onAdd: (ids: number[]) => void;
};

export function AdminAssociationCheckboxPicker({
  state,
  onAdd,
  ...labels
}: AdminAssociationCheckboxPickerProps) {
  return (
    <AdminAssociationPickerPanel
      {...labels}
      search={state.search}
      onSearchChange={state.setSearch}
      loading={state.loading}
      error={state.error}
      onRetry={state.onRetry}
      availableCount={state.available.length}
      selectedCount={state.selections.length}
      pagination={state.pagination}
      addDisabled={state.selections.length === 0 || Boolean(state.error)}
      onCancel={() => resetAdminAssociationPicker(state)}
      onAdd={() => {
        if (!state.selections.length || state.error) return;
        onAdd(state.selections);
        resetAdminAssociationPicker(state);
      }}
    >
      <AdminAssociationCheckboxOptions
        options={state.visible}
        selectedIds={state.selections}
        onToggle={state.toggleSelection}
        getLabel={(option) => option.label}
      />
    </AdminAssociationPickerPanel>
  );
}

export function AdminAssociationPickerPanel({
  title,
  hint,
  search,
  onSearchChange,
  loading,
  error,
  onRetry,
  availableCount,
  maxVisibleOptions,
  selectedCount,
  onCancel,
  onAdd,
  addDisabled,
  loadingLabel,
  searchAriaLabel,
  emptyLabel,
  addLabel,
  children,
  pagination,
}: AdminAssociationPickerPanelProps) {
  const { text } = useAdminAssociationI18n();
  const resolvedEmptyLabel = emptyLabel ?? text("noResults");
  const resolvedAddLabel = addLabel ?? text("addSelected");
  return (
    <div className={adminAssociationAddPanelClass}>
      <ListToolbar variant="section" title={title} description={hint}
        search={<ToolbarSearchInput label={searchAriaLabel ?? text("search")} value={search} onChange={onSearchChange} placeholder={text("searchPlaceholder")} />}
      />
      <div className="max-h-48 space-y-1 overflow-y-auto pr-1">
        {error ? (
          <UiInlineMessage tone="error" role="alert">
            {error}
            {onRetry ? (
              <UiButton className="ml-2" variant="secondary" size="xs" onClick={onRetry}>
                {text("retry")}
              </UiButton>
            ) : null}
          </UiInlineMessage>
        ) : null}
        {loading ? <p className={cx("ui-caption", uiMutedTextClass)}>{loadingLabel}</p> : null}
        {!loading && !error && availableCount === 0 ? <p className={cx("ui-caption", uiMutedTextClass)}>{resolvedEmptyLabel}</p> : null}
        {!error ? children : null}
        {!pagination && availableCount > maxVisibleOptions ? (
          <p className={cx("ui-caption", uiMutedTextClass)}>
            {text("showingFirstMatches", { count: maxVisibleOptions })}
          </p>
        ) : null}
      </div>
      {pagination ? (
        <PaginationControls
          page={pagination.page}
          pageSize={pagination.pageSize}
          total={pagination.total}
          onPageChange={pagination.onPageChange}
          onPageSizeChange={pagination.onPageSizeChange}
          pageSizeOptions={pagination.pageSizeOptions}
          disabled={loading}
        />
      ) : null}
      <div className="ui-wrap-between">
        <span className={cx("ui-caption", uiMutedTextClass)}>{text("selectedCount", { count: selectedCount })}</span>
        <div className="flex items-center gap-2">
          <UiButton variant="secondary" size="xs" onClick={onCancel}>
            {text("cancel")}
          </UiButton>
          <UiButton size="xs" disabled={addDisabled} onClick={onAdd}>
            {resolvedAddLabel}
          </UiButton>
        </div>
      </div>
    </div>
  );
}

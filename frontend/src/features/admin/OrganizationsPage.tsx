/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { type FormEvent, useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import client from "../../api/client";
import {
  getOrganization, listOrganizations, organizationAllocationsPath, saveOrganization,
  type AdminOrganizationSummary, type OrganizationDetail, type OrganizationForm, type OrganizationSortField,
} from "../../api/organizations";
import { listStorageEndpoints, type StorageEndpoint } from "../../api/storageEndpoints";
import { useRecentWebAuthnStepUp } from "../../auth/useRecentWebAuthnStepUp";
import { useGeneralSettings } from "../../components/GeneralSettingsContext";
import PageBanner from "../../components/PageBanner";
import PageHeader from "../../components/PageHeader";
import ToolbarSearchInput from "../../components/ToolbarSearchInput";
import WorkflowPage, { workflowPageHostClass } from "../../components/WorkflowPage";
import WorkflowTabs from "../../components/WorkflowTabs";
import DataTableShell, {
  dataTableDefaultActionProps,
  type DataTableColumn,
} from "../../components/list/DataTableShell";
import { ListActions, ListActionButton, ListBadge } from "../../components/list/ListControls";
import ListPageSection from "../../components/list/ListPageSection";
import TableSortControls from "../../components/list/TableSortControls";
import { resolveListTableStatus } from "../../components/list/listTableStatus";
import { SettingsItem, SettingsSection, SettingsSwitch } from "../../components/settings/SettingsLayout";
import SettingsForm from "../../components/settings/SettingsForm";
import { SettingsPersistentEditActions, useSettingsCloseGuard } from "../../components/settings/SettingsControls";
import SettingsNavigationGuard from "../../components/settings/SettingsNavigationGuard";
import { useSettingsDraft } from "../../components/settings/useSettingsDraft";
import { useConfirmActionDialog } from "../../components/useConfirmActionDialog";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import UiInput from "../../components/ui/UiInput";
import UiSelect from "../../components/ui/UiSelect";
import UiTextarea from "../../components/ui/UiTextarea";
import { uiMutedTextClass } from "../../components/ui/styles";
import { extractApiError } from "../../utils/apiError";
import { quotaValueToBytes, type QuotaSizeUnit } from "../../utils/quotaUnits";
import { useAdminPageBreadcrumbs } from "./adminBreadcrumbs";
import { useAdminI18n } from "./adminI18n";
import OrganizationAllocationPanel from "./OrganizationAllocationPanel";
import { OrganizationQuotaInput, type OrganizationAction } from "./OrganizationFields";
import OrganizationPrincipalsPanel from "./OrganizationPrincipalsPanel";
import useAdminPaginatedListController from "./useAdminPaginatedListController";
import useAdminPaginatedListState from "./useAdminPaginatedListState";

const initialForm: OrganizationForm = { name: "", description: null, is_active: true };

type OrganizationEditorTab = "general" | "members" | "allocations";

// Mirror the backend allocation admission rules: a standalone zone endpoint
// scopes by zone; a fully qualified multisite endpoint scopes by realm.
// Ineligible Ceph endpoints stay listed in the allocation menu, disabled with
// the reason, so the admission rule is visible at the point of use.
function allocationEndpointScope(endpoint: StorageEndpoint): { kind: "zone" | "realm"; key: string } | null {
  if (endpoint.provider !== "ceph") return null;
  if (endpoint.realm_id) {
    return endpoint.zonegroup_id && endpoint.zone_id ? { kind: "realm", key: endpoint.realm_id } : null;
  }
  return endpoint.zone_id && !endpoint.zonegroup_id ? { kind: "zone", key: endpoint.zone_id } : null;
}

function allocationIneligibilityReason(endpoint: StorageEndpoint): "No topology declared" | "Partial identity" {
  return endpoint.realm_id || endpoint.zonegroup_id || endpoint.zone_id ? "Partial identity" : "No topology declared";
}

function allocationScopeLabel(scope: { kind: "zone" | "realm"; key: string }, endpoint: StorageEndpoint): string {
  return scope.kind === "realm"
    ? `${endpoint.realm_id} · ${endpoint.zonegroup_id} · ${endpoint.zone_id}`
    : scope.key;
}

export default function OrganizationsPage() {
  const { text } = useAdminI18n();
  const breadcrumbs = useAdminPageBreadcrumbs();
  const { generalSettings } = useGeneralSettings();
  const { runWithStepUp, verificationDialog } = useRecentWebAuthnStepUp();
  const { requestConfirmation, confirmationDialog } = useConfirmActionDialog();
  const [params, setParams] = useSearchParams();
  const [creating, setCreating] = useState(false);
  const [pendingParams, setPendingParams] = useState<Record<string, string> | null>(null);
  const [detail, setDetail] = useState<OrganizationDetail | null>(null);
  const [endpoints, setEndpoints] = useState<StorageEndpoint[]>([]);
  const [endpointId, setEndpointId] = useState(0);
  const [capacity, setCapacity] = useState("");
  const [unit, setUnit] = useState<QuotaSizeUnit>("TiB");
  const [tab, setTab] = useState<OrganizationEditorTab>("general");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const { draft: form, setDraft: setForm, accept: acceptForm, dirty: formDirty } = useSettingsDraft<OrganizationForm>(initialForm);
  const orgId = Number(params.get("organization_id")) || 0;
  const editorOpen = orgId > 0 || creating;
  const capacityBytes = quotaValueToBytes(capacity, unit);
  const refresh = () => setRevision((value) => value + 1);

  const {
    filter,
    sort,
    page,
    pageSize,
    ensurePageInRange,
    handleFilterChange,
    handleSort: toggleSort,
    handlePageChange,
    handlePageSizeChange,
  } = useAdminPaginatedListState<OrganizationSortField>({
    initialSort: { field: "name", direction: "asc" },
  });
  const loadOrganizationsPage = useCallback(() => {
    const quick = filter.trim();
    return listOrganizations({
      page,
      page_size: pageSize,
      search: quick || undefined,
      sort_by: sort.field,
      sort_dir: sort.direction,
    });
  }, [filter, page, pageSize, sort.direction, sort.field]);
  const formatOrganizationsError = useCallback(
    (cause: unknown) => extractApiError(cause, text("Could not load organizations")),
    [text],
  );
  const {
    items: organizations,
    total: totalOrganizations,
    loading: loadingOrganizations,
    error: organizationsError,
    refresh: refreshOrganizations,
  } = useAdminPaginatedListController({
    loadPage: loadOrganizationsPage,
    ensurePageInRange,
    formatError: formatOrganizationsError,
  });

  const openOrganization = (organization: AdminOrganizationSummary) => {
    setCreating(false);
    setTab("general");
    setParams({ organization_id: String(organization.id) });
  };

  const openCreate = () => {
    setCreating(true);
    setDetail(null);
    setTab("general");
    acceptForm(initialForm);
    setError(null);
  };

  const closeEditor = () => {
    setCreating(false);
    setTab("general");
    setDetail(null);
    acceptForm(initialForm);
    if (orgId) setPendingParams({});
  };

  // The unsaved-changes route guard blocks a navigation issued in the same
  // commit as the draft reset; apply selection changes after that commit.
  useEffect(() => {
    if (!pendingParams) return;
    setPendingParams(null);
    setParams(pendingParams);
  }, [pendingParams, setParams]);

  useEffect(() => {
    if (!editorOpen) return;
    let active = true;
    const abort = new AbortController();
    void Promise.all([
      listStorageEndpoints(), orgId ? getOrganization(orgId, abort.signal) : Promise.resolve(null),
    ]).then(([storageEndpoints, organization]) => {
      if (!active) return;
      setEndpoints(storageEndpoints.filter((endpoint) => endpoint.provider === "ceph"));
      setDetail(organization);
      acceptForm(organization ? {
        name: organization.name, description: organization.description, is_active: organization.is_active,
      } : initialForm);
    }).catch((cause) => {
      if (active) setError(extractApiError(cause, text("Could not load organizations")));
    });
    return () => { active = false; abort.abort(); };
  }, [acceptForm, editorOpen, orgId, revision, text]);

  const perform: OrganizationAction = async (mutation) => {
    setBusy(true);
    setError(null);
    try {
      await runWithStepUp(mutation);
      refresh();
      void refreshOrganizations();
    } catch (cause) {
      setError(extractApiError(cause, text("Could not save changes")));
    } finally {
      setBusy(false);
    }
  };

  const hasUnsavedChanges = editorOpen && formDirty;
  const closeGuard = useSettingsCloseGuard({
    hasUnsavedChanges,
    title: text("Discard changes?"),
    description: text("Your changes have not been saved."),
    cancelLabel: text("Keep editing"),
    confirmLabel: text("Discard changes"),
    closeLabel: text("Close"),
    onClose: closeEditor,
    disabled: busy,
  });

  const submitGeneral = async (event: FormEvent) => {
    event.preventDefault();
    await perform(async () => {
      const saved = await saveOrganization(form, orgId || undefined);
      acceptForm({ name: saved.name, description: saved.description, is_active: saved.is_active });
      if (!orgId) {
        setCreating(false);
        setPendingParams({ organization_id: String(saved.id) });
      }
    });
  };

  const allocationsPath = orgId ? organizationAllocationsPath(orgId) : "";
  const organizationTableColumns: Array<DataTableColumn<AdminOrganizationSummary, OrganizationSortField>> = [
    {
      id: "name",
      label: text("Name"),
      field: "name",
      primary: true,
      cellClassName: "min-w-[280px] max-w-[420px]",
      render: (organization) => {
        const description = organization.description?.trim();
        return (
          <div className="min-w-0">
            <span className="min-w-0 md:truncate">{organization.name}</span>
            {description && (
              <div className="ui-caption mt-0.5 text-[var(--ui-text-muted)] md:truncate" title={description}>
                {description}
              </div>
            )}
          </div>
        );
      },
    },
    {
      id: "status",
      label: text("Status"),
      field: "is_active",
      mobileLayout: "compact",
      render: (organization) => (
        <ListBadge tone={organization.is_active ? "success" : "neutral"}>
          {organization.is_active ? text("Active") : text("Inactive")}
        </ListBadge>
      ),
    },
    {
      id: "allocations",
      label: text("Allocations"),
      align: "right",
      mobileLayout: "compact",
      render: (organization) => organization.allocation_count,
    },
    {
      id: "actions",
      label: text("Actions"),
      align: "right",
      mobileRole: "actions",
      mobileActions: (organization) => [
        { id: "edit", isDefault: true, label: text("Edit"), onSelect: () => openOrganization(organization) },
      ],
      render: (organization) => (
        <ListActions>
          <ListActionButton type="button" onClick={() => openOrganization(organization)}
            {...dataTableDefaultActionProps}>
            {text("Edit")}
          </ListActionButton>
        </ListActions>
      ),
    },
  ];
  const organizationTableStatus = resolveListTableStatus({
    loading: loadingOrganizations,
    error: organizationsError,
    rowCount: organizations.length,
  });
  return (
    <div className={workflowPageHostClass(editorOpen)}>
      {editorOpen && <SettingsNavigationGuard dirty={hasUnsavedChanges} onDiscard={closeEditor}
        title={text("Discard changes?")} description={text("Your changes have not been saved.")}
        confirmLabel={text("Discard changes")} cancelLabel={text("Keep editing")} closeLabel={text("Close")} />}
      {editorOpen ? (
        <WorkflowPage
          title={detail?.name ?? text("New organization")}
          breadcrumbs={breadcrumbs("organizations", { label: creating ? text("Create") : text("Edit") })}
          backLabel={text("Back")}
          onBack={closeGuard.requestClose}
          backDisabled={busy}
          contentClassName="settings-compact settings-form"
          contentVariant="plain"
          width="wide"
        >
          {error && <UiInlineMessage tone="error" className="mb-3">{error}</UiInlineMessage>}
          {orgId && !detail ? <p role="status">{text("Loading…")}</p> : (
            <SettingsForm label={creating ? text("New organization") : detail?.name ?? text("Organization")}
              busy={busy} onSubmit={submitGeneral} onCancel={closeGuard.requestClose}
              submitLabel={text("Save")} busyLabel={text("Saving...")}
              actions={creating ? <>
                <UiButton variant="secondary" disabled={busy} onClick={closeGuard.requestClose}>{text("Cancel")}</UiButton>
                <UiButton type="submit" disabled={busy || !form.name.trim()}>{text("Save")}</UiButton>
              </> : (
                <SettingsPersistentEditActions dirty={formDirty} busy={busy} onCancel={closeGuard.requestClose}
                  saveLabel={text("Save")} savingLabel={text("Saving...")} cancelLabel={text("Cancel")} doneLabel={text("Done")} />
              )}>
              <WorkflowTabs<OrganizationEditorTab>
                activeTab={tab}
                onTabChange={setTab}
                ariaLabel={text("Organization configuration sections")}
                idPrefix="admin-organization-editor"
                tabs={[
                  { id: "general", label: text("General") },
                  ...(orgId ? [
                    { id: "members" as const, label: text("Members and administrators") },
                    { id: "allocations" as const, label: text("Allocations") },
                  ] : []),
                ]}
              >
                {tab === "general" && (
                  <SettingsSection presentation="compact" title={text("Organization")}>
                    <div className="settings-fields">
                      <UiInput label={text("Name")} value={form.name} required maxLength={255}
                        onChange={(event) => setForm({ ...form, name: event.target.value })} />
                      <UiTextarea label={text("Description")} value={form.description ?? ""} maxLength={2000}
                        onChange={(event) => setForm({ ...form, description: event.target.value || null })} />
                      <SettingsItem title={text("Active")} action={
                        <SettingsSwitch ariaLabel={text("Active")} checked={form.is_active}
                          onChange={(value) => setForm({ ...form, is_active: value })} />
                      } />
                      {detail && <div><UiButton type="button" variant="danger" disabled={busy} onClick={() => requestConfirmation({
                        title: text("Delete organization"), description: text("Delete this empty organization?"),
                        confirmLabel: text("Delete"),
                        onConfirm: () => perform(async () => {
                          await client.delete(`/admin/organizations/${detail.id}`);
                          closeEditor();
                        }),
                      })}>{text("Delete")}</UiButton></div>}
                    </div>
                  </SettingsSection>
                )}
                {tab === "members" && detail && (
                  <OrganizationPrincipalsPanel key={detail.id} organization={detail} busy={busy} perform={perform} />
                )}
                {tab === "allocations" && detail && (
                  <>
                    <SettingsSection presentation="compact" title={text("Add allocation")}>
                      <div className="flex flex-wrap items-end gap-3">
                        <UiSelect label={text("S3 Endpoint")} value={endpointId}
                          onChange={(event) => setEndpointId(Number(event.target.value))}>
                          <option value={0}>{text("Select")}</option>
                          {endpoints.map((endpoint) => {
                            const scope = allocationEndpointScope(endpoint);
                            if (!scope) {
                              return (
                                <option key={endpoint.id} value={endpoint.id} disabled>
                                  {`${endpoint.name} — ${text(allocationIneligibilityReason(endpoint))}`}
                                </option>
                              );
                            }
                            const allocated = detail.allocations.some(
                              (allocation) => allocation.scope_kind === scope.kind
                                && allocation.scope_key === scope.key,
                            );
                            return (
                              <option key={endpoint.id} value={endpoint.id} disabled={allocated}>
                                {`${endpoint.name} (${allocationScopeLabel(scope, endpoint)})${allocated ? ` — ${text("Already allocated")}` : ""}`}
                              </option>
                            );
                          })}
                        </UiSelect>
                        <OrganizationQuotaInput label={text("Capacity")} value={capacity} unit={unit} onValue={setCapacity} onUnit={setUnit} />
                        <UiButton disabled={busy || !endpointId || !capacityBytes || !detail.is_active} onClick={() => void perform(async () => {
                          await client.post(allocationsPath, { storage_endpoint_id: endpointId, capacity_bytes: capacityBytes });
                          setEndpointId(0);
                          setCapacity("");
                        })}>{text("Add allocation")}</UiButton>
                      </div>
                      {!endpoints.some((endpoint) => allocationEndpointScope(endpoint) !== null) && (
                        <p className={uiMutedTextClass}>
                          {text("No eligible Ceph endpoint is registered. An allocation endpoint must declare a standalone zone, or a realm with its zonegroup and zone.")}
                        </p>
                      )}
                    </SettingsSection>
                    {detail.allocations.map((allocation) => (
                      <OrganizationAllocationPanel key={allocation.id} allocation={allocation}
                        path={`${allocationsPath}/${allocation.id}`}
                        organizationId={detail.id} busy={busy} canProvision={detail.is_active && generalSettings.organizations_enabled}
                        perform={perform} />
                    ))}
                  </>
                )}
              </WorkflowTabs>
            </SettingsForm>
          )}
          {closeGuard.confirmationDialog}
        </WorkflowPage>
      ) : (
        <>
          <PageHeader actionPresentation="listing" title={text("Organizations")}
            description={text("Govern which UI principals and storage resources belong to an organization.")}
            breadcrumbs={breadcrumbs("organizations")}
            actions={[{ label: text("New organization"), onClick: openCreate, disabled: busy }]} />
          {organizationsError && <PageBanner tone="error">{organizationsError}</PageBanner>}
          <ListPageSection
            variant="page"
            mobileSort={<TableSortControls columns={organizationTableColumns}
              sort={{ field: sort.field, direction: sort.direction, onSort: toggleSort }} />}
            title={text("Organizations")}
            countLabel={text(totalOrganizations === 1 ? "{count} entry" : "{count} entries", { count: totalOrganizations })}
            search={
              <ToolbarSearchInput
                value={filter}
                onChange={handleFilterChange}
                placeholder={text("Search by name or description")}
                className="w-full sm:w-64 md:w-72"
              />
            }
          >
            <DataTableShell
              columns={organizationTableColumns}
              rows={organizations}
              rowKey={(organization) => organization.id}
              status={organizationTableStatus}
              loadingMessage={text("Loading…")}
              errorMessage={text("Could not load organizations")}
              emptyMessage={text("No organizations")}
              sort={{ field: sort.field, direction: sort.direction, onSort: toggleSort }}
              primaryColumnId="name"
              responsiveCards
              compactMobile
              tableClassName="ui-data-table"
              pagination={{
                page,
                pageSize,
                total: totalOrganizations,
                onPageChange: handlePageChange,
                onPageSizeChange: handlePageSizeChange,
                disabled: loadingOrganizations,
              }}
            />
          </ListPageSection>
        </>
      )}
      {confirmationDialog}
      {verificationDialog}
    </div>
  );
}
/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useCallback, useState, type FormEvent } from "react";
import client from "../../api/client";
import type {
  AllocationOperation, DelegatedOrganization, DelegatedWorkspaceGrant, NativeResourceKind, OrganizationGroup,
  OrganizationMember, OrganizationResource, PrincipalKind, StorageAllocation,
} from "../../api/organizations";
import {
  listDelegatedOrganizationGroups, listDelegatedOrganizationMembers, organizationPath, setOrganizationResourceGrant,
} from "../../api/organizations";
import PaginationControls from "../../components/PaginationControls";
import ToolbarSearchInput from "../../components/ToolbarSearchInput";
import { WorkflowSection } from "../../components/WorkflowPage";
import { useSettingsCloseGuard } from "../../components/settings/SettingsControls";
import SettingsNavigationGuard from "../../components/settings/SettingsNavigationGuard";
import { settingsLabels } from "../../components/settings/settingsLabels";
import { useSettingsDraft } from "../../components/settings/useSettingsDraft";
import { useConfirmActionDialog } from "../../components/useConfirmActionDialog";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import UiSelect from "../../components/ui/UiSelect";
import { uiMutedTextClass } from "../../components/ui/styles";
import usePaginatedOptions, { type PaginatedOptionsQuery } from "../../hooks/usePaginatedOptions";
import { quotaBytesToUnitValue, quotaValueToBytes, type QuotaSizeUnit } from "../../utils/quotaUnits";
import { useAdminI18n } from "../admin/adminI18n";
import { useI18n } from "../../i18n";
import { canSetAllocationQuota, type OrganizationAction } from "../admin/OrganizationFields";
import useAllocationRequests, { allocationOperationPending } from "../shared/useAllocationRequests";
import RgwIdentityDetails from "../shared/RgwIdentityDetails";
import RgwIdentityEditor, { type RgwEditorTab } from "../shared/RgwIdentityEditor";
import RgwQuotaFields from "../shared/RgwQuotaFields";
import { useOrganizationPageBreadcrumbs } from "./organizationBreadcrumbs";
import OrganizationGrantFields from "./OrganizationGrantFields";
import useOrganizationRead from "./useOrganizationRead";

type Props = {
  path: string;
  resource: OrganizationResource;
  allocation: StorageAllocation;
  organization: DelegatedOrganization;
  busy: boolean;
  perform: OrganizationAction;
  onBack: () => void;
};

/**
 * The delegated editor supplies only the scoped fields and actions to the
 * shared page. Quota and deletion keep their allocation operation receipts.
 */
export default function OrganizationResourceEditor({
  path, resource, allocation, organization, busy, perform, onBack,
}: Props) {
  const { text } = useAdminI18n();
  const { t } = useI18n();
  const breadcrumbs = useOrganizationPageBreadcrumbs();
  const { requestConfirmation, confirmationDialog } = useConfirmActionDialog();
  const [tab, setTab] = useState<RgwEditorTab>("general");
  const details = useSettingsDraft(() => ({ name: resource.name, description: resource.description ?? "" }));
  // Exact decimal seeding: re-converting the input reproduces the stored quota.
  const quota = useSettingsDraft(() => ({ value: quotaBytesToUnitValue(resource.quota_bytes, "GiB"), unit: "GiB" as QuotaSizeUnit }));
  const [quotaOperation, setQuotaOperation] = useState<AllocationOperation | null>(null);
  const [deletion, setDeletion] = useState<AllocationOperation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const requests = useAllocationRequests();
  const allocationPath = `${organizationPath(organization.id)}/allocations/${allocation.id}`;
  const runInWorkflow: OrganizationAction = (mutation, onError) => {
    setError(null);
    return perform(mutation, onError ?? setError);
  };
  const quotaPending = quotaOperation !== null && allocationOperationPending(quotaOperation);
  const deletionPending = deletion !== null && allocationOperationPending(deletion);
  const quotaBytes = quotaValueToBytes(quota.draft.value, quota.draft.unit);
  const dirty = details.dirty || (quota.dirty && !quotaPending);
  const labels = settingsLabels(t);
  const discardLabels = {
    title: labels.discardTitle, description: labels.discardDescription, cancelLabel: labels.keepEditing,
    confirmLabel: labels.discard, closeLabel: labels.close,
  };
  const closeGuard = useSettingsCloseGuard({ hasUnsavedChanges: dirty, disabled: busy, onClose: onBack, ...discardLabels });

  const receiveQuota = (result: AllocationOperation) => {
    setQuotaOperation(result);
    if (result.state === "confirmed") quota.accept(quota.draft);
  };
  const receiveDeletion = (result: AllocationOperation) => {
    setDeletion(result);
    if (result.state === "confirmed") onBack();
  };
  const refreshOperation = (current: AllocationOperation, receive: (result: AllocationOperation) => void) =>
    void runInWorkflow(async () => {
      receive(await requests.refresh(allocationPath, current.id));
    });
  const confirmDeletion = () => {
    requestConfirmation({
      title: text("Delete native resource"),
      description: text("Delete this RGW identity only if it is empty."),
      confirmLabel: text("Delete"),
      onConfirm: () => runInWorkflow(async () => {
        receiveDeletion(await requests.submit("post", `${path}/delete`, { confirmed: true }));
      }),
    });
  };
  const canSaveDetails = details.dirty && Boolean(details.draft.name.trim()) && !deletionPending;
  const retryQuota = quotaOperation?.state === "reserved";
  const canSaveQuota = !deletionPending && (retryQuota ||
    (!quotaPending && canSetAllocationQuota(allocation, resource.quota_bytes, quotaBytes)));
  const saveDetails = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy || !canSaveDetails) return;
    void runInWorkflow(async () => {
      const { data } = await client.put<OrganizationResource>(path, {
        name: details.draft.name.trim(), description: details.draft.description.trim() || null,
      });
      details.accept({ name: data.name, description: data.description ?? "" });
    });
  };
  const saveQuota = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    // A reserved operation owns its headroom. It can only be retried with the same target.
    const targetBytes = retryQuota ? quotaOperation.target_bytes : quotaBytes;
    if (busy || !canSaveQuota || targetBytes === null) return;
    void runInWorkflow(async () => {
      receiveQuota(await requests.submit("put", `${path}/quota`, { quota_bytes: targetBytes }));
    });
  };
  const operationStatus = (current: AllocationOperation, receive: (result: AllocationOperation) => void) => (
    <div className="space-y-2">
      <UiInlineMessage tone={current.state === "confirmed" ? "success" : current.state === "failed" ? "error" : "warning"}>
        {text(current.state)} ({current.id})
      </UiInlineMessage>
      {allocationOperationPending(current) && (
        <UiButton size="sm" variant="secondary" disabled={busy} onClick={() => refreshOperation(current, receive)}>
          {text("Refresh status")}
        </UiButton>
      )}
    </div>
  );

  return (
    <>
      <SettingsNavigationGuard dirty={dirty} discardDisabled={busy} {...discardLabels} />
      <RgwIdentityEditor
        identity={{ kind: resource.kind, name: details.baseline.name, identifier: resource.rgw_identifier,
          tenant: resource.rgw_tenant, endpointName: allocation.storage_endpoint_name, organizationName: organization.name }}
        breadcrumbs={breadcrumbs(resource.kind === "account" ? "accounts" : "users", { label: details.baseline.name })}
        backLabel={text("Back")} backDisabled={busy} onBack={closeGuard.requestClose}
        notice={error && <UiInlineMessage tone="error" role="alert">{error}</UiInlineMessage>}
        view={{
          activeTab: tab, onTabChange: setTab, busy, keepMounted: true,
          panels: {
            general: (
              <div className="settings-stack">
                <form aria-label={text(resource.kind === "account" ? "Account details" : "User details")} onSubmit={saveDetails}>
                  <fieldset disabled={busy || deletionPending} className="min-w-0">
                    <RgwIdentityDetails kind={resource.kind} email={{ value: resource.email ?? "" }}
                      name={{ value: details.draft.name, required: true, maxLength: 255,
                        onChange: (name) => details.setDraft((previous) => ({ ...previous, name })) }}
                      description={{ value: details.draft.description,
                        onChange: (description) => details.setDraft((previous) => ({ ...previous, description })) }} />
                    <UiButton type="submit" disabled={!canSaveDetails}>{text("Save")}</UiButton>
                  </fieldset>
                </form>
                <form aria-label={text("Quotas")} className="space-y-2" onSubmit={saveQuota}>
                  <RgwQuotaFields storageValue={quota.draft.value} storageUnit={quota.draft.unit}
                    disabled={busy || quotaPending || deletionPending}
                    onStorageValueChange={(value) => quota.setDraft((previous) => ({ ...previous, value }))}
                    onStorageUnitChange={(unit) => quota.setDraft((previous) => ({ ...previous, unit }))} />
                  {quotaOperation && operationStatus(quotaOperation, receiveQuota)}
                  <UiButton type="submit" disabled={busy || !canSaveQuota}>{text(retryQuota ? "Retry" : "Save")}</UiButton>
                </form>
              </div>
            ),
            ui_access: <GrantEditor kind={resource.kind} path={path} organizationId={organization.id}
              busy={busy || deletionPending} perform={runInWorkflow} />,
            deletion: (
              <WorkflowSection title={text("Delete native resource")}
                description={text("Delete this RGW identity only if it is empty.")}>
                {deletion && operationStatus(deletion, receiveDeletion)}
                <UiButton variant="danger" disabled={busy || quotaPending || (deletionPending && deletion.state !== "reserved")}
                  onClick={confirmDeletion}>
                  {text("Delete")}
                </UiButton>
              </WorkflowSection>
            ),
          },
        }}
      />
      {closeGuard.confirmationDialog}
      {confirmationDialog}
    </>
  );
}

/**
 * Principal picker for workspace grants. The organization inventories
 * paginate server side, so the picker searches and pages them instead of
 * embedding every member and group in the organization detail.
 */
function GrantEditor({ kind: resourceKind, path, organizationId, busy, perform }: {
  kind: NativeResourceKind;
  path: string;
  organizationId: number;
  busy: boolean;
  perform: OrganizationAction;
}) {
  const { text } = useAdminI18n();
  const [kind, setKind] = useState<PrincipalKind>("user");
  const [selected, setSelected] = useState<{ id: number; name: string; canGrant: boolean } | null>(null);
  const loadGrants = useCallback(async (signal: AbortSignal) =>
    (await client.get<DelegatedWorkspaceGrant[]>(`${path}/grants`, { signal })).data, [path]);
  const { data: grants, error, retry } = useOrganizationRead(loadGrants, text("Could not load workspace grants."));
  const loadUsers = useCallback(
    (query: PaginatedOptionsQuery) => listDelegatedOrganizationMembers(organizationId, query),
    [organizationId],
  );
  const loadGroups = useCallback(
    (query: PaginatedOptionsQuery) => listDelegatedOrganizationGroups(organizationId, query),
    [organizationId],
  );
  const userOptions = usePaginatedOptions<OrganizationMember>(loadUsers, { enabled: kind === "user" });
  const groupOptions = usePaginatedOptions<OrganizationGroup>(loadGroups, { enabled: kind === "group" });
  const options = kind === "user" ? userOptions : groupOptions;
  if (error) return <UiInlineMessage tone="error" role="alert">{error}{" "}
    <UiButton variant="secondary" onClick={retry}>{text("Retry")}</UiButton>
  </UiInlineMessage>;
  if (!grants) return <p role="status">{text("Loading…")}</p>;
  const existing = grants.find((grant) => grant.principal_kind === kind && grant.principal_id === selected?.id);
  return (
    <div className="space-y-3">
      <UiSelect label={text("Principal type")} value={kind} disabled={busy} onChange={(event) => {
        setKind(event.target.value as PrincipalKind);
        setSelected(null);
      }}>
        <option value="user">{text("UI Users")}</option>
        <option value="group">{text("UI Groups")}</option>
      </UiSelect>
      <fieldset className="space-y-2">
        <legend>{text("Principal")}</legend>
        <ToolbarSearchInput value={options.search} onChange={options.setSearch}
          placeholder={kind === "user" ? text("Search members") : text("Search groups")}
          className="w-full sm:w-64 md:w-72" />
        {options.loading && <p role="status">{text("Loading…")}</p>}
        {options.error && <UiInlineMessage tone="error">{options.error}</UiInlineMessage>}
        <ul className="max-h-44 space-y-1 overflow-y-auto">
          {options.items.map((row) => (
            <li key={row.id}>
              <UiButton type="button" variant={row.id === selected?.id ? "primary" : "ghost"} disabled={busy}
                className="w-full justify-start" onClick={() => setSelected({
                  id: row.id, name: row.name,
                  canGrant: kind === "group" || ("can_receive_grants" in row && row.can_receive_grants),
                })}>
                {row.name}
              </UiButton>
            </li>
          ))}
          {!options.items.length && !options.loading && (
            <li className={uiMutedTextClass}>{options.search.trim() ? text("No matches") : text("No members")}</li>
          )}
        </ul>
        <PaginationControls
          page={options.page}
          pageSize={options.pageSize}
          total={options.total}
          onPageChange={options.setPage}
          onPageSizeChange={options.setPageSize}
          disabled={busy}
        />
      </fieldset>
      {existing?.provider_managed && <p>{text("The provider manages this workspace grant.")}</p>}
      {selected && !existing?.provider_managed && <OrganizationGrantFields
        key={`${kind}:${selected.id}:${JSON.stringify(existing ?? null)}`}
        kind={resourceKind} label={selected.name} existing={existing} disabled={busy} allowGrant={selected.canGrant}
        save={(payload) => void perform(async () => {
          await setOrganizationResourceGrant(path, kind, selected.id, payload);
          retry();
        })} />}
    </div>
  );
}

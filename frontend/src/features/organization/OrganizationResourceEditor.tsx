/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useCallback, useEffect, useState } from "react";
import client from "../../api/client";
import type {
  AllocationOperation, DelegatedOrganization, DelegatedWorkspaceGrant, OrganizationGroup, OrganizationMember,
  OrganizationResource, PrincipalKind, StorageAllocation,
} from "../../api/organizations";
import {
  listDelegatedOrganizationGroups, listDelegatedOrganizationMembers, organizationPath,
} from "../../api/organizations";
import { useGeneralSettings } from "../../components/GeneralSettingsContext";
import PaginationControls from "../../components/PaginationControls";
import ToolbarSearchInput from "../../components/ToolbarSearchInput";
import WorkflowPage, { WorkflowSection } from "../../components/WorkflowPage";
import { useConfirmActionDialog } from "../../components/useConfirmActionDialog";
import UiButton from "../../components/ui/UiButton";
import UiCheckboxField from "../../components/ui/UiCheckboxField";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import UiInput from "../../components/ui/UiInput";
import UiSelect from "../../components/ui/UiSelect";
import UiTextarea from "../../components/ui/UiTextarea";
import { uiMutedTextClass } from "../../components/ui/styles";
import usePaginatedOptions, { type PaginatedOptionsQuery } from "../../hooks/usePaginatedOptions";
import { quotaBytesToUnitValue, quotaValueToBytes, type QuotaSizeUnit } from "../../utils/quotaUnits";
import { useAdminI18n } from "../admin/adminI18n";
import { OrganizationQuotaInput, canSetAllocationQuota, type OrganizationAction } from "../admin/OrganizationFields";
import useAllocationRequests, { allocationOperationPending } from "../shared/useAllocationRequests";
import { useOrganizationPageBreadcrumbs } from "./organizationBreadcrumbs";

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
 * Full-page editor for one delegated RGW identity. The sections mirror the
 * delegated ledger: identity metadata is a plain update, while quota and
 * deletion run tracked allocation operations with a status refresh.
 */
export default function OrganizationResourceEditor({
  path, resource, allocation, organization, busy, perform, onBack,
}: Props) {
  const { text } = useAdminI18n();
  const breadcrumbs = useOrganizationPageBreadcrumbs();
  const { requestConfirmation, confirmationDialog } = useConfirmActionDialog();
  const [name, setName] = useState(resource.name);
  const [description, setDescription] = useState(resource.description ?? "");
  // Exact decimal seeding: re-converting the input reproduces the stored quota.
  const [quota, setQuota] = useState(() => quotaBytesToUnitValue(resource.quota_bytes, "GiB"));
  const [quotaUnit, setQuotaUnit] = useState<QuotaSizeUnit>("GiB");
  const [grants, setGrants] = useState<DelegatedWorkspaceGrant[] | null>(null);
  const [operation, setOperation] = useState<AllocationOperation | null>(null);
  const [deletion, setDeletion] = useState<AllocationOperation | null>(null);
  const [dialogError, setDialogError] = useState<string | null>(null);
  const requests = useAllocationRequests();
  const allocationPath = `${organizationPath(organization.id)}/allocations/${allocation.id}`;
  const runInWorkflow: OrganizationAction = (mutation, onError) => perform(mutation, onError ?? setDialogError);
  const loadGrants = async () => {
    const { data } = await client.get<DelegatedWorkspaceGrant[]>(`${path}/grants`);
    setGrants(data);
  };
  useEffect(() => {
    const abort = new AbortController();
    void client.get<DelegatedWorkspaceGrant[]>(`${path}/grants`, { signal: abort.signal })
      .then(({ data }) => { if (!abort.signal.aborted) setGrants(data); })
      .catch(() => { if (!abort.signal.aborted) setGrants([]); });
    return () => abort.abort();
  }, [path]);
  const pollOperation = (target: "quota" | "deletion", current: AllocationOperation) =>
    void runInWorkflow(async () => {
      const data = await requests.refresh(allocationPath, current.id);
      if (target === "quota") setOperation(data);
      else {
        setDeletion(data);
        if (data.state === "confirmed") onBack();
      }
    });
  const confirmDeletion = () => {
    requestConfirmation({
      title: text("Delete native resource"),
      description: text("Delete this RGW identity only if it is empty."),
      confirmLabel: text("Delete"),
      onConfirm: () => perform(async () => {
        setDialogError(null);
        const result = await requests.submit("post", `${path}/delete`, { confirmed: true });
        setDeletion(result);
        if (result.state === "confirmed") onBack();
      }, setDialogError),
    });
  };
  const quotaBytes = quotaValueToBytes(quota, quotaUnit);
  const canSetQuota = canSetAllocationQuota(allocation, resource.quota_bytes, quotaBytes);
  const nameDirty = name !== resource.name || description !== (resource.description ?? "");
  return (
    <WorkflowPage title={resource.name}
      breadcrumbs={breadcrumbs(resource.kind === "account" ? "accounts" : "users", { label: resource.name })}
      backLabel={text("Back")} backDisabled={busy} onBack={onBack}>
      <div className="space-y-4">
        {dialogError && <UiInlineMessage tone="error">{dialogError}</UiInlineMessage>}
        <WorkflowSection title={text(resource.kind === "account" ? "Account details" : "User details")}
          description={<code className="break-all font-mono text-xs">{resource.rgw_identifier}</code>}>
          <form className="space-y-3" onSubmit={(event) => {
            event.preventDefault();
            void runInWorkflow(async () => {
              await client.put(path, { name: name.trim(), description: description.trim() || null });
            });
          }}>
            <UiInput label={text("Name")} value={name} maxLength={255} required disabled={busy}
              onChange={(event) => setName(event.target.value)} />
            <UiTextarea label={text("Description")} value={description} maxLength={2000} disabled={busy}
              onChange={(event) => setDescription(event.target.value)} />
            <UiButton type="submit" disabled={busy || !name.trim() || !nameDirty}>{text("Save")}</UiButton>
          </form>
        </WorkflowSection>
        <WorkflowSection title={text("Storage quota")}>
          <form className="space-y-3" onSubmit={(event) => {
            event.preventDefault();
            if (busy || !canSetQuota || quotaBytes === null) return;
            void runInWorkflow(async () => {
              setOperation(await requests.submit("put", `${path}/quota`, { quota_bytes: quotaBytes }));
            });
          }}>
            <OrganizationQuotaInput label={text("Storage quota")} value={quota} unit={quotaUnit}
              onValue={setQuota} onUnit={setQuotaUnit} />
            {operation && (
              <div className="space-y-2">
                <UiInlineMessage tone={operation.state === "confirmed" ? "success" : "warning"}>
                  {text(operation.state)} ({operation.id})
                </UiInlineMessage>
                {allocationOperationPending(operation) &&
                  <UiButton size="sm" variant="secondary" disabled={busy} onClick={() => pollOperation("quota", operation)}>
                    {text("Refresh status")}
                  </UiButton>}
              </div>
            )}
            <UiButton type="submit" disabled={busy || !canSetQuota}>{text("Save")}</UiButton>
          </form>
        </WorkflowSection>
        <WorkflowSection title={text("Workspace access")}>
          {grants === null ? <p role="status">{text("Loading…")}</p> : (
            <GrantEditor account={resource.kind === "account"} path={path} organizationId={organization.id}
              grants={grants} onSaved={loadGrants} busy={busy} perform={runInWorkflow} />
          )}
        </WorkflowSection>
        <WorkflowSection title={text("Delete native resource")}
          description={text("Delete this RGW identity only if it is empty.")}>
          <div className="space-y-2">
            {deletion && (
              <div className="space-y-2">
                <UiInlineMessage tone={deletion.state === "confirmed" ? "success" : deletion.state === "failed" ? "error" : "warning"}>
                  {text(deletion.state)} ({deletion.id})
                </UiInlineMessage>
                {allocationOperationPending(deletion) &&
                  <UiButton size="sm" variant="secondary" disabled={busy} onClick={() => pollOperation("deletion", deletion)}>
                    {text("Refresh status")}
                  </UiButton>}
              </div>
            )}
            <UiButton variant="danger" disabled={busy} onClick={confirmDeletion}>{text("Delete")}</UiButton>
          </div>
        </WorkflowSection>
      </div>
      {confirmationDialog}
    </WorkflowPage>
  );
}

/**
 * Principal picker for workspace grants. The organization inventories
 * paginate server side, so the picker searches and pages them instead of
 * embedding every member and group in the organization detail.
 */
function GrantEditor({ account, path, organizationId, grants, onSaved, busy, perform }: {
  account: boolean;
  path: string;
  organizationId: number;
  grants: DelegatedWorkspaceGrant[];
  onSaved: () => Promise<void>;
  busy: boolean;
  perform: OrganizationAction;
}) {
  const { text } = useAdminI18n();
  const { generalSettings } = useGeneralSettings();
  const [kind, setKind] = useState<PrincipalKind>("user");
  const [id, setId] = useState<number | null>(null);
  const [selectedUser, setSelectedUser] = useState<OrganizationMember | null>(null);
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
  const existing = grants.find((grant) => grant.principal_kind === kind && grant.principal_id === id);
  const select = (row: { id: number; name: string }) => {
    setId(row.id);
    setSelectedUser(kind === "user" ? (row as OrganizationMember) : null);
  };
  return (
    <div className="space-y-3">
      <UiSelect label={text("Principal type")} value={kind} disabled={busy} onChange={(event) => {
        setKind(event.target.value as PrincipalKind);
        setId(null);
        setSelectedUser(null);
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
              <UiButton type="button" variant={row.id === id ? "primary" : "ghost"} disabled={busy}
                className="w-full justify-start" onClick={() => select(row)}>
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
      {id !== null && !existing?.provider_managed && <GrantFields
        key={`${kind}:${id}:${JSON.stringify(existing ?? null)}`}
        account={account} existing={existing} disabled={busy}
        allowGrant={kind === "user" ? selectedUser?.is_active !== false : true}
        managerEnabled={generalSettings.manager_enabled} portalEnabled={generalSettings.portal_enabled}
        browserEnabled={generalSettings.browser_enabled && generalSettings.browser_root_enabled}
        portalBrowserEnabled={generalSettings.browser_portal_enabled}
        save={(payload) => void perform(async () => {
          await client.put(`${path}/grants/${kind}/${id}`, payload);
          await onSaved();
        })} />}
    </div>
  );
}

function GrantFields({ account, existing, disabled, allowGrant, managerEnabled, portalEnabled, browserEnabled,
  portalBrowserEnabled, save }: {
  account: boolean;
  existing?: DelegatedWorkspaceGrant;
  disabled: boolean;
  allowGrant: boolean;
  managerEnabled: boolean;
  portalEnabled: boolean;
  browserEnabled: boolean;
  portalBrowserEnabled: boolean;
  save: (payload: Record<string, unknown>) => void;
}) {
  const { text } = useAdminI18n();
  const [manager, setManager] = useState(Boolean(existing?.manager_access || existing?.manager_role));
  const [portal, setPortal] = useState(existing?.portal_role ?? "");
  const [browser, setBrowser] = useState(existing?.browser_mode ?? "");
  const accountPayload = {
    manager_role: manager ? "account_administrator" : null,
    portal_role: portal || null,
    browser_mode: browser || null,
  };
  return (
    <form className="space-y-3" onSubmit={(event) => {
      event.preventDefault();
      save(account ? accountPayload : { manager_access: manager, browser_mode: browser || null });
    }}>
      {allowGrant && <fieldset disabled={disabled} className="space-y-3">
        {(managerEnabled || manager) && <UiCheckboxField checked={manager}
          onChange={(event) => setManager(event.target.checked)}>{text("Manager")}</UiCheckboxField>}
        {account && (portalEnabled || portal) && <UiSelect label={text("Portal role")} value={portal}
          onChange={(event) => setPortal(event.target.value as typeof portal)}>
          <option value="">{text("None")}</option>
          <option value="portal_user">{text("Portal user")}</option>
          <option value="portal_manager">{text("Portal manager")}</option>
        </UiSelect>}
        {(browserEnabled || browser) && <UiSelect label={text("Browser mode")} value={browser}
          onChange={(event) => setBrowser(event.target.value as typeof browser)}>
          <option value="">{text("None")}</option>
          {account
            ? <>
              {(portalEnabled && portalBrowserEnabled || browser === "portal") &&
                <option value="portal">{text("Portal")}</option>}
              <option value="personal_iam">{text("Personal IAM")}</option>
            </>
            : <option value="personal_key">{text("Personal key")}</option>}
        </UiSelect>}
        <UiButton type="submit" disabled={disabled}>{text("Save")}</UiButton>
      </fieldset>}
      {existing && <UiButton variant="secondary" disabled={disabled} onClick={() => save(account
        ? { manager_role: null, portal_role: null, browser_mode: null }
        : { manager_access: false, browser_mode: null })}>{text("Remove grant")}</UiButton>}
    </form>
  );
}

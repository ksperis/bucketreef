/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useRef, useState, type FormEvent } from "react";
import client from "../../api/client";
import {
  allocationResourcePath, organizationPath,
  type AllocationOperation, type NativeResourceKind, type OrganizationResource,
  type StorageAllocation,
} from "../../api/organizations";
import PageHeader from "../../components/PageHeader";
import ToolbarSearchInput from "../../components/ToolbarSearchInput";
import DataTableShell, {
  dataTableDefaultActionProps, type DataTableColumn,
} from "../../components/list/DataTableShell";
import ListPageSection from "../../components/list/ListPageSection";
import { ListActionButton, ListActions } from "../../components/list/ListControls";
import { resolveListTableStatus } from "../../components/list/listTableStatus";
import SettingsForm from "../../components/settings/SettingsForm";
import { SettingsDialog } from "../../components/settings/SettingsControls";
import { uiMutedTextClass } from "../../components/ui/styles";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import UiInput from "../../components/ui/UiInput";
import UiSelect from "../../components/ui/UiSelect";
import UiTextarea from "../../components/ui/UiTextarea";
import { formatBytes } from "../../utils/format";
import { quotaValueToBytes, type QuotaSizeUnit } from "../../utils/quotaUnits";
import { useAdminI18n } from "../admin/adminI18n";
import {
  OrganizationQuotaInput, allocationHasQuotaHeadroom, usageStateLabel,
} from "../admin/OrganizationFields";
import OrganizationResourceEditor from "./OrganizationResourceEditor";
import { useOrganizationPageBreadcrumbs } from "./organizationBreadcrumbs";
import { useOrganizationWorkspace } from "./OrganizationContext";
import { useOrganizationReport } from "./OrganizationReporting";

type Props = { kind: NativeResourceKind };
type ResourceRow = { allocation: StorageAllocation; resource: OrganizationResource };
type EditingResource = { allocationId: number; kind: NativeResourceKind; resourceId: number };

/**
 * Delegated RGW identity inventory for one native resource kind. Rows are
 * derived from the delegated allocations (client-side MVP scope) and every
 * mutation stays behind the delegated allocation ledger: creation reserves
 * capacity, quota and deletion run tracked ledger operations.
 */
export default function OrganizationResourceList({ kind }: Props) {
  const { text, intlLocale } = useAdminI18n();
  const { organization, busy, perform, revision, refreshDetail } = useOrganizationWorkspace();
  const breadcrumbs = useOrganizationPageBreadcrumbs();
  const { report, error: reportError } = useOrganizationReport(organization?.id ?? 0, "", revision);
  const [filter, setFilter] = useState("");
  const [allocationId, setAllocationId] = useState<number | null>(null);
  const [editing, setEditing] = useState<EditingResource | null>(null);
  const [creating, setCreating] = useState(false);
  const [createAllocationId, setCreateAllocationId] = useState<number | null>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [email, setEmail] = useState("");
  const [quota, setQuota] = useState("1");
  const [quotaUnit, setQuotaUnit] = useState<QuotaSizeUnit>("GiB");
  const [maxObjects, setMaxObjects] = useState("");
  const [operation, setOperation] = useState<AllocationOperation | null>(null);
  const [dialogError, setDialogError] = useState<string | null>(null);
  const attempts = useRef(new Map<string, string>());
  if (!organization) return null;
  const isAccount = kind === "account";
  const base = organizationPath(organization.id);
  const canProvision = isAccount ? organization.can_provision_accounts : organization.can_provision_s3_users;
  const provisionableAllocations = organization.allocations.filter(allocationHasQuotaHeadroom);
  const rows: ResourceRow[] = organization.allocations.flatMap((allocation) => allocation.resources
    .filter((resource) => resource.kind === kind)
    .map((resource) => ({ allocation, resource })));
  const filterOptions = organization.allocations.filter(
    (allocation) => allocation.resources.some((resource) => resource.kind === kind),
  );
  const query = filter.trim().toLowerCase();
  const visible = (allocationId === null ? rows : rows.filter((row) => row.allocation.id === allocationId))
    .filter(({ resource }) => !query || [resource.name, resource.description ?? "", resource.rgw_identifier]
      .some((value) => value.toLowerCase().includes(query)));
  const editingAllocation = editing ? organization.allocations.find((row) => row.id === editing.allocationId) : undefined;
  const editingResource = editing && editingAllocation
    ? editingAllocation.resources.find(
        (resource) => resource.kind === editing.kind && resource.id === editing.resourceId,
      )
    : undefined;
  const createAllocation = provisionableAllocations.find((row) => row.id === createAllocationId) ?? provisionableAllocations[0];
  const quotaBytes = quotaValueToBytes(quota, quotaUnit);
  const canSubmitCreation = Boolean(createAllocation) && Boolean(name.trim()) && quotaBytes !== null
    && quotaBytes > 0 && quotaBytes <= (createAllocation?.available_bytes ?? 0);
  // A non-final ledger operation stays pinned to the allocation it was
  // submitted against: "Refresh status" queries the operation under that
  // allocation id, so switching the selection while it is pending would
  // mix two ids and 404.
  const pendingCreation = operation !== null && !["confirmed", "failed"].includes(operation.state);

  const openCreate = () => {
    setCreateAllocationId(provisionableAllocations[0]?.id ?? null);
    setName("");
    setDescription("");
    setEmail("");
    setQuota("1");
    setQuotaUnit("GiB");
    setMaxObjects("");
    setOperation(null);
    setDialogError(null);
    setCreating(true);
  };
  const closeCreate = () => {
    setCreating(false);
    setOperation(null);
    setDialogError(null);
  };
  const submitCreation = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!createAllocation || quotaBytes === null || !canSubmitCreation) return;
    void perform(async () => {
      setDialogError(null);
      const signature = JSON.stringify([createAllocation.id, name, description, email, quotaBytes, maxObjects]);
      const requestId = attempts.current.get(signature) ?? crypto.randomUUID();
      attempts.current.set(signature, requestId);
      const { data: result } = await client.post<AllocationOperation>(
        `${base}/allocations/${createAllocation.id}/${isAccount ? "accounts" : "s3-users"}`,
        {
          name: name.trim(), description: description.trim() || null, email: email.trim() || null,
          quota_bytes: quotaBytes, quota_max_objects: maxObjects === "" ? null : Number(maxObjects),
          request_id: requestId,
        },
      );
      setOperation(result);
      if (result.state === "confirmed") {
        attempts.current.delete(signature);
        closeCreate();
      }
    }, setDialogError);
  };
  const refreshCreationOperation = () => {
    if (!operation || !createAllocation) return;
    void perform(async () => {
      const { data } = await client.get<AllocationOperation>(
        `${base}/allocations/${createAllocation.id}/operations/${operation.id}`,
      );
      setOperation(data);
      if (data.state === "confirmed") {
        for (const [signature, id] of attempts.current) {
          if (id === data.id) attempts.current.delete(signature);
        }
        closeCreate();
      }
    }, setDialogError);
  };

  const columns: Array<DataTableColumn<ResourceRow>> = [
    {
      id: "name",
      label: text("Name"),
      primary: true,
      cellClassName: "min-w-[240px]",
      render: ({ resource }) => (
        <div className="min-w-0">
          <span className="block md:truncate">{resource.name}</span>
          {resource.description?.trim() && (
            <span className={`mt-0.5 block md:truncate ${uiMutedTextClass}`} title={resource.description}>
              {resource.description}
            </span>
          )}
        </div>
      ),
    },
    {
      id: "rgw-id",
      mobileDetail: true,
      label: text("RGW ID"),
      cellClassName: "min-w-[180px]",
      render: ({ resource }) => <code className="break-all font-mono text-xs">{resource.rgw_identifier}</code>,
    },
    {
      id: "endpoint",
      label: text("Endpoint"),
      cellClassName: "min-w-[160px]",
      render: ({ allocation }) => allocation.storage_endpoint_name,
    },
    {
      id: "quota",
      label: text("Storage quota"),
      cellClassName: "whitespace-nowrap",
      render: ({ resource }) => formatBytes(resource.quota_bytes, intlLocale),
    },
    {
      id: "usage",
      mobileDetail: true,
      label: text("Usage"),
      cellClassName: "min-w-[140px]",
      render: ({ allocation }) => {
        const usage = report?.allocations.find((row) => row.allocation_id === allocation.id)?.usage;
        return usage
          ? <span className={uiMutedTextClass}>{text(usageStateLabel[usage.state])}</span>
          : <span className={uiMutedTextClass}>—</span>;
      },
    },
    {
      id: "actions",
      label: text("Actions"),
      align: "right",
      mobileRole: "actions",
      mobileActions: ({ allocation, resource }) => [{
        id: "edit",
        isDefault: true,
        label: text("Edit"),
        onSelect: () => setEditing({ allocationId: allocation.id, kind, resourceId: resource.id }),
      }],
      cellClassName: "min-w-[120px]",
      render: ({ allocation, resource }) => (
        <ListActions>
          <ListActionButton type="button" disabled={busy} {...dataTableDefaultActionProps}
            onClick={() => setEditing({ allocationId: allocation.id, kind, resourceId: resource.id })}>
            {text("Edit")}
          </ListActionButton>
        </ListActions>
      ),
    },
  ];
  const tableStatus = resolveListTableStatus({ loading: false, error: null, rowCount: visible.length });

  if (editing && editingAllocation && editingResource) {
    return (
      <OrganizationResourceEditor resource={editingResource} allocation={editingAllocation} organization={organization}
        path={allocationResourcePath(`${base}/allocations/${editingAllocation.id}`, editingResource.kind, editingResource.id)}
        busy={busy} perform={perform} onBack={() => setEditing(null)} />
    );
  }

  return (
    <div className="space-y-4">
      <PageHeader actionPresentation="listing"
        title={text(isAccount ? "RGW Accounts" : "RGW Users")} breadcrumbs={breadcrumbs(isAccount ? "accounts" : "users")}
        actions={canProvision && provisionableAllocations.length > 0
          ? [{ label: text(isAccount ? "Create RGW account" : "Create RGW user"), onClick: openCreate }]
          : undefined} />
      {reportError != null && <UiInlineMessage tone="error">
        {text("Could not load organization report")}{" "}
        <UiButton variant="secondary" onClick={refreshDetail}>{text("Retry")}</UiButton>
      </UiInlineMessage>}
      <ListPageSection
        variant="page"
        title={text(isAccount ? "RGW Accounts" : "RGW Users")}
        countLabel={text(visible.length === 1 ? "{count} entry" : "{count} entries", { count: visible.length })}
        search={(
          <ToolbarSearchInput value={filter} onChange={setFilter}
            placeholder={text(isAccount
              ? "Search by name, description, or RGW ID"
              : "Search by name, description, or UID")}
            className="w-full sm:w-64 md:w-72" />
        )}
        filters={filterOptions.length > 1 ? (
          <UiSelect label={text("Allocation")} value={allocationId ?? ""}
            onChange={(event) => setAllocationId(Number(event.target.value) || null)}>
            <option value="">{text("All allocations")}</option>
            {filterOptions.map((allocation) => (
              <option key={allocation.id} value={allocation.id}>{allocation.storage_endpoint_name}</option>
            ))}
          </UiSelect>
        ) : undefined}
      >
        <DataTableShell
          columns={columns}
          rows={visible}
          rowKey={({ resource }) => `${kind}:${resource.id}`}
          status={tableStatus}
          loadingMessage={text("Loading…")}
          errorMessage={text(isAccount ? "Unable to load RGW accounts." : "Unable to load RGW users.")}
          emptyMessage={query ? text("No matches") : text(isAccount ? "No RGW accounts" : "No RGW users")}
          primaryColumnId="name"
          responsiveCards
          compactMobile
          tableClassName="ui-data-table"
        />
      </ListPageSection>
      {creating && createAllocation && (
        <SettingsDialog title={text(isAccount ? "Create RGW account" : "Create RGW user")}
          onClose={closeCreate} closeDisabled={busy}>
          <SettingsForm label={text(isAccount ? "Create RGW account" : "Create RGW user")} presentation="dialog"
            busy={busy} onSubmit={submitCreation} onCancel={closeCreate}
            submitLabel={text(isAccount ? "Create RGW account" : "Create RGW user")} busyLabel={text("Creating...")}
            submitDisabled={!canSubmitCreation}>
            {dialogError && <UiInlineMessage tone="error" role="alert">{dialogError}</UiInlineMessage>}
            <UiSelect label={text("Allocation")} value={createAllocation.id} disabled={busy || pendingCreation}
              onChange={(event) => setCreateAllocationId(Number(event.target.value))}>
              {provisionableAllocations.map((allocation) => (
                <option key={allocation.id} value={allocation.id}>{allocation.storage_endpoint_name}</option>
              ))}
            </UiSelect>
            <UiInput label={text("Name")} value={name} maxLength={255} required disabled={busy}
              onChange={(event) => setName(event.target.value)} />
            <UiTextarea label={text("Description")} value={description} maxLength={2000} disabled={busy}
              onChange={(event) => setDescription(event.target.value)} />
            <UiInput label={text("Email contact")} type="email" value={email} disabled={busy}
              onChange={(event) => setEmail(event.target.value)} />
            <OrganizationQuotaInput label={text("Storage quota")} value={quota} unit={quotaUnit}
              onValue={setQuota} onUnit={setQuotaUnit} />
            <UiInput label={text("Object quota")} type="number" min="0" step="1" value={maxObjects} disabled={busy}
              onChange={(event) => setMaxObjects(event.target.value)} />
            {operation && (
              <div className="space-y-2">
                <UiInlineMessage tone={operation.state === "confirmed" ? "success" : "warning"}>
                  {text(operation.state)} ({operation.id})
                </UiInlineMessage>
                {pendingCreation && (
                  <UiButton size="sm" variant="secondary" disabled={busy} onClick={refreshCreationOperation}>
                    {text("Refresh status")}
                  </UiButton>
                )}
              </div>
            )}
          </SettingsForm>
        </SettingsDialog>
      )}
    </div>
  );
}

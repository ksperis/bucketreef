/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import client from "../../api/client";
import { listS3Accounts } from "../../api/accounts";
import { listS3Users } from "../../api/s3Users";
import {
  allocationResourcePath,
  type AllocationOperation, type AttachmentPreview, type NativeResourceKind, type OrganizationResource,
  type OrganizationUsage, type StorageAllocation,
} from "../../api/organizations";
import InlineSummary from "../../components/InlineSummary";
import { SettingsSection } from "../../components/settings/SettingsLayout";
import { useConfirmActionDialog } from "../../components/useConfirmActionDialog";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import UiInput from "../../components/ui/UiInput";
import UiSelect from "../../components/ui/UiSelect";
import { formatBytes } from "../../utils/format";
import { QUOTA_SIZE_UNIT_BYTES, quotaValueToBytes, type QuotaSizeUnit } from "../../utils/quotaUnits";
import { useAdminI18n } from "./adminI18n";
import {
  OrganizationInventoryPicker, OrganizationQuotaInput, allocationHasQuotaHeadroom, canSetAllocationQuota,
  type OrganizationAction,
} from "./OrganizationFields";

type Props = {
  allocation: StorageAllocation;
  path: string;
  busy: boolean;
  canProvision: boolean;
  provisionKinds?: NativeResourceKind[];
  perform: OrganizationAction;
  organizationId?: number;
  resourceActions?: (resource: OrganizationResource) => ReactNode;
  usage?: OrganizationUsage;
};

export default function OrganizationAllocationPanel({
  allocation, path, busy, canProvision, provisionKinds, perform, organizationId, resourceActions, usage,
}: Props) {
  const { text, intlLocale } = useAdminI18n();
  const { requestConfirmation, confirmationDialog } = useConfirmActionDialog();
  const attempts = useRef(new Map<string, string>());
  const [cap, setCap] = useState(String(allocation.capacity_bytes / QUOTA_SIZE_UNIT_BYTES.GiB));
  const [capUnit, setCapUnit] = useState<QuotaSizeUnit>("GiB");
  const [quota, setQuota] = useState("");
  const [quotaUnit, setQuotaUnit] = useState<QuotaSizeUnit>("GiB");
  const [resourceKind, setResourceKind] = useState<NativeResourceKind>(provisionKinds?.[0] ?? "account");
  const [name, setName] = useState("");
  const [selected, setSelected] = useState(0);
  const [preview, setPreview] = useState<AttachmentPreview | null>(null);
  const [editing, setEditing] = useState<OrganizationResource | null>(null);
  const [ops, setOps] = useState<AllocationOperation[] | null>(null);
  const [operation, setOperation] = useState<AllocationOperation | null>(null);
  const provider = organizationId !== undefined;
  const resourceKinds = provider ? ["account", "s3_user"] as const : provisionKinds ?? [];
  const provisionKind = resourceKinds.includes(resourceKind) ? resourceKind : resourceKinds[0];
  const capacityBytes = quotaValueToBytes(cap, capUnit);
  const quotaBytes = quotaValueToBytes(quota, quotaUnit);
  const resourceUrl = allocationResourcePath(path, resourceKind, selected);
  const canIncreaseQuota = allocationHasQuotaHeadroom(allocation);
  const canSetQuota = editing !== null && canSetAllocationQuota(allocation, editing.quota_bytes, quotaBytes);

  useEffect(() => {
    setCap(String(allocation.capacity_bytes / QUOTA_SIZE_UNIT_BYTES.GiB));
    setCapUnit("GiB");
  }, [allocation.capacity_bytes]);

  function mutate(url: string, method: "post" | "put", body: Record<string, unknown>, provision = false) {
    return perform(async () => {
      const signature = JSON.stringify([url, method, body]);
      const requestId = attempts.current.get(signature) ?? crypto.randomUUID();
      attempts.current.set(signature, requestId);
      const data = provision && provider
        ? { operation: { request_id: requestId }, payload: body }
        : { ...body, request_id: requestId };
      const { data: result } = await client[method]<AllocationOperation>(url, data);
      setOperation(result);
      if (result.state === "confirmed") {
        attempts.current.delete(signature);
        setEditing(null);
        setPreview(null);
      }
    });
  }

  const confirmDeletion = (resource?: OrganizationResource) => {
    requestConfirmation({
      title: resource ? text("Delete native resource") : text("Delete allocation"),
      description: resource ? text("Delete this RGW identity only if it is empty.") : text("Delete this empty allocation?"),
      confirmLabel: text("Delete"),
      onConfirm: () => resource
        ? mutate(`${allocationResourcePath(path, resource.kind, resource.id)}/delete`, "post", { confirmed: true })
        : perform(() => client.delete(path)),
    });
  };

  return (
    <SettingsSection presentation="compact" title={allocation.storage_endpoint_name}>
      <div className="space-y-4">
        <InlineSummary items={[
          { label: text("Capacity"), value: formatBytes(allocation.capacity_bytes, intlLocale) },
          { label: text("Assigned"), value: formatBytes(allocation.assigned_bytes, intlLocale) },
          ...(!provider ? [{
            label: text("Usage"),
            value: usage?.used_bytes != null ? formatBytes(usage.used_bytes, intlLocale) : text("Unavailable"),
            hint: usage ? text(usageStateLabel[usage.state]) : undefined,
          }] : []),
          { label: text("Reserved"), value: formatBytes(allocation.reserved_bytes, intlLocale) },
          {
            label: text("Available"),
            value: allocation.reconciliation_required ? null : formatBytes(allocation.available_bytes, intlLocale),
          },
        ]} />
        {allocation.reconciliation_required && <UiInlineMessage tone="warning">{text("Reconciliation required")}</UiInlineMessage>}
        {operation && <div className="space-y-2">
          <UiInlineMessage tone={operation.state === "confirmed" ? "success" : "warning"}>
            {text(operation.state)} ({operation.id})
          </UiInlineMessage>
          {!provider && ["reserved", "applying", "uncertain"].includes(operation.state) &&
            <UiButton size="sm" variant="secondary" disabled={busy} onClick={() => void perform(async () => {
              const { data } = await client.get<AllocationOperation>(`${path}/operations/${operation.id}`);
              setOperation(data);
              if (data.state === "confirmed" || data.state === "failed") {
                for (const [signature, id] of attempts.current) {
                  if (id === data.id) attempts.current.delete(signature);
                }
              }
            })}>{text("Refresh status")}</UiButton>}
        </div>}
        {!!allocation.resources.length && <ul className="space-y-2">
          {allocation.resources.map((resource) => (
            <li key={`${resource.kind}:${resource.id}`} className="flex flex-wrap items-center justify-between gap-2">
              <span>{resource.name} · {formatBytes(resource.quota_bytes, intlLocale)}</span>
              <div className="flex flex-wrap gap-2">
                <UiButton size="sm" variant="secondary" disabled={busy} onClick={() => {
                  setEditing(resource);
                  setQuota(String(resource.quota_bytes / QUOTA_SIZE_UNIT_BYTES.GiB));
                  setQuotaUnit("GiB");
                }}>{text("Edit quota")}</UiButton>
                {provider && allocation.reconciliation_required && <UiButton size="sm" variant="secondary" disabled={busy}
                  onClick={() => void mutate(
                    `${allocationResourcePath(path, resource.kind, resource.id)}/restore-quota`, "post",
                    { quota_bytes: resource.quota_bytes },
                  )}>{text("Restore recorded quota")}</UiButton>}
                {provider && <UiButton size="sm" variant="danger" disabled={busy}
                  onClick={() => confirmDeletion(resource)}>{text("Delete")}</UiButton>}
                {resourceActions?.(resource)}
              </div>
            </li>
          ))}
        </ul>}
        {editing && <div className="flex flex-wrap items-end gap-2">
          <OrganizationQuotaInput label={`${text("Storage quota")}: ${editing.name}`} value={quota} unit={quotaUnit}
            onValue={setQuota} onUnit={setQuotaUnit} />
          <UiButton disabled={busy || (provider ? !quotaBytes : !canSetQuota)} onClick={() => void mutate(
            `${allocationResourcePath(path, editing.kind, editing.id)}/quota`, "put", { quota_bytes: quotaBytes },
          )}>{text("Save")}</UiButton>
          <UiButton variant="secondary" onClick={() => setEditing(null)}>{text("Cancel")}</UiButton>
        </div>}
        {(provider || (canProvision && provisionKind && canIncreaseQuota)) && <div className="space-y-2">
          <UiSelect label={text("Resource type")} value={provisionKind} onChange={(event) => {
            setResourceKind(event.target.value as NativeResourceKind);
            setSelected(0);
            setPreview(null);
          }}>
            {resourceKinds.map((kind) => <option key={kind} value={kind}>
              {text(kind === "account" ? "RGW Accounts" : "RGW Users")}
            </option>)}
          </UiSelect>
          {canProvision && !editing && <div className="flex flex-wrap items-end gap-2">
            <UiInput label={text("Name")} value={name} onChange={(event) => setName(event.target.value)} />
            <OrganizationQuotaInput label={text("Storage quota")} value={quota} unit={quotaUnit}
              onValue={setQuota} onUnit={setQuotaUnit} />
            <UiButton disabled={!name.trim() || !quotaBytes || busy || (!provider && quotaBytes > allocation.available_bytes)}
              onClick={() => void mutate(
              `${path}/${provisionKind === "account" ? "accounts" : "s3-users"}`, "post",
              provider
                ? { name, rgw_tenant: "", storage_endpoint_id: allocation.storage_endpoint_id, quota_max_size_bytes: quotaBytes }
                : { name, quota_bytes: quotaBytes },
              true,
            )}>{text("Provision")}</UiButton>
          </div>}
        </div>}
        {provider && <details className="space-y-2">
          <summary>{text("Provider controls")}</summary>
          <div className="flex flex-wrap items-end gap-2">
            <OrganizationQuotaInput label={text("Capacity")} value={cap} unit={capUnit}
              onValue={setCap} onUnit={setCapUnit} />
            <UiButton variant="secondary" disabled={!capacityBytes || capacityBytes === allocation.capacity_bytes || busy}
              onClick={() => void perform(() => client.put(path, { capacity_bytes: capacityBytes }))}>
              {text("Resize allocation")}
            </UiButton>
            <UiButton variant="danger" disabled={busy || !!allocation.resources.length || !!allocation.reserved_bytes}
              onClick={() => confirmDeletion()}>{text("Delete allocation")}</UiButton>
          </div>
          <OrganizationInventoryPicker key={resourceKind} label={text("Existing resource")} selected={selected}
            load={resourceKind === "account" ? listS3Accounts : listS3Users} onSelect={(id) => {
              setSelected(id);
              setPreview(null);
            }} />
          <UiButton size="sm" variant="secondary" disabled={!selected || busy}
            onClick={() => void perform(async () => setPreview((await client.get<AttachmentPreview>(`${resourceUrl}/preview`)).data))}>
            {text("Preview attachment")}
          </UiButton>
          {preview && (preview.blockers.length ? (
            <UiInlineMessage tone="warning">{preview.blockers.join(" ")}</UiInlineMessage>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              <span>{text("Storage quota")}: {formatBytes(preview.quota_bytes, intlLocale)}</span>
              <UiButton size="sm" disabled={busy} onClick={() => void mutate(
                `${resourceUrl}/attach`, "post", { expected_quota_bytes: preview.quota_bytes },
              )}>{text("Attach resource")}</UiButton>
            </div>
          ))}
          <div className="flex flex-wrap gap-2">
            <UiButton size="sm" variant="secondary" disabled={busy} onClick={() => void perform(async () => {
              await client.post(`${path}/reconcile`);
              setOps((await client.get<AllocationOperation[]>(`${path}/operations`)).data);
            })}>{text("Reconcile")}</UiButton>
            <UiButton size="sm" variant="secondary" disabled={busy} onClick={() => void perform(async () => {
              setOps((await client.get<AllocationOperation[]>(`${path}/operations`)).data);
            })}>{text("Pending operations")}</UiButton>
          </div>
          {ops && <ul>
            {ops.map((op) => (
              <li key={op.id} className="flex flex-wrap items-center justify-between gap-2">
                <span>{op.rgw_identifier} · {text(op.action === "attach" ? "Attach"
                  : op.action === "provision" ? "Provision"
                  : op.action === "quota" ? "Quota" : "Delete")} · {text(op.state)} · {op.id}</span>
                {op.state === "uncertain" && op.action !== "delete" && op.action !== "attach" &&
                  <UiButton size="sm" variant="secondary" disabled={busy} onClick={() => requestConfirmation({
                    title: text("Verify external recovery"),
                    description: text("Confirm that no native write is in flight and that the previous RGW state was restored."),
                    confirmLabel: text("Verify"),
                    onConfirm: () => perform(async () => {
                      await client.post(`${path}/operations/${op.id}/verify-reverted`, { confirmed: true, request_id: op.id });
                      setOps((current) => current?.filter((item) => item.id !== op.id) ?? []);
                    }),
                  })}>{text("Verify external recovery")}</UiButton>}
              </li>
            ))}
            {!ops.length && <li>{text("No pending operations")}</li>}
          </ul>}
          <div className="flex flex-wrap gap-3">
            <Link to={`/admin/s3-accounts?organization_id=${organizationId}`}>{text("RGW Accounts")}</Link>
            <Link to={`/admin/s3-users?organization_id=${organizationId}`}>{text("RGW Users")}</Link>
          </div>
        </details>}
      </div>
      {confirmationDialog}
    </SettingsSection>
  );
}

export const usageStateLabel: Record<OrganizationUsage["state"], string> = {
  empty: "No resources",
  missing: "No usage samples",
  partial: "Partial coverage",
  stale: "Stale usage",
  fresh: "Recent usage",
};

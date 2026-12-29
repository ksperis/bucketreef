/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import client from "../../api/client";
import { listS3Accounts } from "../../api/accounts";
import { listS3Users } from "../../api/s3Users";
import {
  allocationResourcePath,
  type AllocationOperation, type AttachmentPreview, type NativeResourceKind, type StorageAllocation,
} from "../../api/organizations";
import { SettingsItem } from "../../components/settings/SettingsLayout";
import { useConfirmActionDialog } from "../../components/useConfirmActionDialog";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import UiSelect from "../../components/ui/UiSelect";
import { formatBytes } from "../../utils/format";
import { QUOTA_SIZE_UNIT_BYTES, quotaValueToBytes, type QuotaSizeUnit } from "../../utils/quotaUnits";
import OrganizationAllocationSummary from "../shared/OrganizationAllocationSummary";
import { useAdminI18n } from "./adminI18n";
import { OrganizationInventoryPicker, OrganizationQuotaInput, type OrganizationAction } from "./OrganizationFields";

type Props = {
  allocation: StorageAllocation;
  path: string;
  busy: boolean;
  perform: OrganizationAction;
  organizationId: number;
};

export default function OrganizationAllocationPanel({ allocation, path, busy, perform, organizationId }: Props) {
  const { text, intlLocale } = useAdminI18n();
  const { requestConfirmation, confirmationDialog } = useConfirmActionDialog();
  const attempts = useRef(new Map<string, string>());
  const [cap, setCap] = useState(String(allocation.capacity_bytes / QUOTA_SIZE_UNIT_BYTES.GiB));
  const [capUnit, setCapUnit] = useState<QuotaSizeUnit>("GiB");
  const [resourceKind, setResourceKind] = useState<NativeResourceKind>("account");
  const [selected, setSelected] = useState(0);
  const [preview, setPreview] = useState<AttachmentPreview | null>(null);
  const [ops, setOps] = useState<AllocationOperation[] | null>(null);
  const [operation, setOperation] = useState<AllocationOperation | null>(null);
  const capacityBytes = quotaValueToBytes(cap, capUnit);
  const resourceUrl = allocationResourcePath(path, resourceKind, selected);

  useEffect(() => {
    setCap(String(allocation.capacity_bytes / QUOTA_SIZE_UNIT_BYTES.GiB));
    setCapUnit("GiB");
  }, [allocation.capacity_bytes]);

  function attachResource(expectedQuotaBytes: number | null) {
    return perform(async () => {
      const signature = JSON.stringify([resourceUrl, expectedQuotaBytes]);
      const requestId = attempts.current.get(signature) ?? crypto.randomUUID();
      attempts.current.set(signature, requestId);
      const { data: result } = await client.post<AllocationOperation>(`${resourceUrl}/attach`, {
        expected_quota_bytes: expectedQuotaBytes, request_id: requestId,
      });
      setOperation(result);
      if (result.state === "confirmed") {
        attempts.current.delete(signature);
        setPreview(null);
      }
    });
  }

  const confirmAllocationDeletion = () => {
    requestConfirmation({
      title: text("Delete allocation"),
      description: text("Delete this empty allocation?"),
      confirmLabel: text("Delete"),
      onConfirm: () => perform(() => client.delete(path)),
    });
  };

  async function loadOperations() {
    const { data } = await client.get<AllocationOperation[]>(`${path}/operations`);
    setOps(data);
  }

  return (
    <OrganizationAllocationSummary allocation={allocation}>
      {operation && <UiInlineMessage tone={operation.state === "confirmed" ? "success" : "warning"}>
        {text(operation.state)} ({operation.id})
      </UiInlineMessage>}
      <SettingsItem title={text("Provider controls")}>
        <div className="space-y-2">
          <div className="flex flex-wrap items-end gap-2">
            <OrganizationQuotaInput label={text("Capacity")} value={cap} unit={capUnit}
              onValue={setCap} onUnit={setCapUnit} />
            <UiButton variant="secondary" disabled={!capacityBytes || capacityBytes === allocation.capacity_bytes || busy}
              onClick={() => void perform(() => client.put(path, { capacity_bytes: capacityBytes }))}>
              {text("Resize allocation")}
            </UiButton>
            <UiButton variant="danger" disabled={busy || !!allocation.resources.length || !!allocation.reserved_bytes}
              onClick={confirmAllocationDeletion}>{text("Delete allocation")}</UiButton>
          </div>
          <UiSelect label={text("Resource type")} value={resourceKind} onChange={(event) => {
            setResourceKind(event.target.value as NativeResourceKind);
            setSelected(0);
            setPreview(null);
          }}>
            <option value="account">{text("RGW Accounts")}</option>
            <option value="s3_user">{text("RGW Users")}</option>
          </UiSelect>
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
              <UiButton size="sm" disabled={busy} onClick={() => void attachResource(preview.quota_bytes)}>
                {text("Attach resource")}
              </UiButton>
            </div>
          ))}
          <div className="flex flex-wrap gap-2">
            <UiButton size="sm" variant="secondary" disabled={busy} onClick={() => void perform(async () => {
              await client.post(`${path}/reconcile`);
              await loadOperations();
            })}>{text("Reconcile")}</UiButton>
            <UiButton size="sm" variant="secondary" disabled={busy} onClick={() => void perform(loadOperations)}>
              {text("Pending operations")}
            </UiButton>
          </div>
          {ops && <ul>
            {ops.map((op) => (
              <li key={op.id} className="flex flex-wrap items-center justify-between gap-2">
                <span>{op.rgw_identifier} · {text(op.action === "attach" ? "Attach"
                  : op.action === "provision" ? "Provision"
                  : op.action === "quota" ? "Quota" : "Delete")} · {text(op.state)} · {op.id}</span>
                {op.state === "uncertain" && (op.action === "quota" || op.action === "provision") &&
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
        </div>
      </SettingsItem>
      {confirmationDialog}
    </OrganizationAllocationSummary>
  );
}

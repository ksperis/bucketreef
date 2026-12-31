/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useState, type FormEvent } from "react";
import client from "../../api/client";
import type {
  AllocationOperation, DelegatedOrganization, OrganizationResource, StorageAllocation,
} from "../../api/organizations";
import { organizationPath } from "../../api/organizations";
import { WorkflowSection } from "../../components/WorkflowPage";
import { useSettingsCloseGuard } from "../../components/settings/SettingsControls";
import SettingsNavigationGuard from "../../components/settings/SettingsNavigationGuard";
import { settingsLabels } from "../../components/settings/settingsLabels";
import { useSettingsDraft } from "../../components/settings/useSettingsDraft";
import { useConfirmActionDialog } from "../../components/useConfirmActionDialog";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import { quotaBytesToUnitValue, quotaValueToBytes, type QuotaSizeUnit } from "../../utils/quotaUnits";
import { useAdminI18n } from "../admin/adminI18n";
import { useI18n } from "../../i18n";
import { canSetAllocationQuota, type OrganizationAction } from "../admin/OrganizationFields";
import useAllocationRequests, { allocationOperationPending } from "../shared/useAllocationRequests";
import RgwIdentityDetails from "../shared/RgwIdentityDetails";
import RgwIdentityEditor, { type RgwEditorTab } from "../shared/RgwIdentityEditor";
import RgwQuotaFields from "../shared/RgwQuotaFields";
import { useOrganizationPageBreadcrumbs } from "./organizationBreadcrumbs";
import OrganizationResourceGrants from "./OrganizationResourceGrants";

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
  const [grantsDirty, setGrantsDirty] = useState(false);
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
  const dirty = details.dirty || (quota.dirty && !quotaPending) || grantsDirty;
  const labels = settingsLabels(t);
  const discardLabels = {
    title: labels.discardTitle, description: labels.discardDescription, cancelLabel: labels.keepEditing,
    confirmLabel: labels.discard, closeLabel: labels.close,
  };
  const closeGuard = useSettingsCloseGuard({ hasUnsavedChanges: dirty, disabled: busy, onClose: onBack, ...discardLabels });
  const changeTab = (next: RgwEditorTab) => {
    if (next === tab) return;
    if (!grantsDirty) {
      setTab(next);
      return;
    }
    requestConfirmation({
      ...discardLabels,
      onConfirm: () => {
        setGrantsDirty(false);
        setTab(next);
      },
    });
  };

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
          activeTab: tab, onTabChange: changeTab, busy, keepMounted: true,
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
            ui_access: tab === "ui_access" && <OrganizationResourceGrants kind={resource.kind} path={path}
              organizationId={organization.id} disabled={deletionPending} onDirtyChange={setGrantsDirty} />,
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

/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import client from "../../api/client";
import {
  getOrganization, listOrganizations, organizationAllocationsPath, saveOrganization,
  type OrganizationDetail, type OrganizationForm, type OrganizationSummary,
} from "../../api/organizations";
import { listStorageEndpoints, type StorageEndpoint } from "../../api/storageEndpoints";
import { useRecentWebAuthnStepUp } from "../../auth/useRecentWebAuthnStepUp";
import { useGeneralSettings } from "../../components/GeneralSettingsContext";
import PageHeader from "../../components/PageHeader";
import { SettingsItem, SettingsSection, SettingsSwitch } from "../../components/settings/SettingsLayout";
import { useConfirmActionDialog } from "../../components/useConfirmActionDialog";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import UiInput from "../../components/ui/UiInput";
import UiSelect from "../../components/ui/UiSelect";
import UiTextarea from "../../components/ui/UiTextarea";
import { extractApiError } from "../../utils/apiError";
import { quotaValueToBytes, type QuotaSizeUnit } from "../../utils/quotaUnits";
import { useAdminPageBreadcrumbs } from "./adminBreadcrumbs";
import { useAdminI18n } from "./adminI18n";
import OrganizationAllocationPanel from "./OrganizationAllocationPanel";
import { OrganizationQuotaInput, type OrganizationAction } from "./OrganizationFields";
import OrganizationPrincipalsPanel from "./OrganizationPrincipalsPanel";

const initialForm: OrganizationForm = { name: "", description: null, is_active: true };

export default function OrganizationsPage() {
  const { text } = useAdminI18n();
  const breadcrumbs = useAdminPageBreadcrumbs();
  const { generalSettings } = useGeneralSettings();
  const { runWithStepUp, verificationDialog } = useRecentWebAuthnStepUp();
  const { requestConfirmation, confirmationDialog } = useConfirmActionDialog();
  const [params, setParams] = useSearchParams();
  const [orgs, setOrgs] = useState<OrganizationSummary[]>([]);
  const [detail, setDetail] = useState<OrganizationDetail | null>(null);
  const [endpoints, setEndpoints] = useState<StorageEndpoint[]>([]);
  const [endpointId, setEndpointId] = useState(0);
  const [capacity, setCapacity] = useState("");
  const [unit, setUnit] = useState<QuotaSizeUnit>("TiB");
  const [form, setForm] = useState(initialForm);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  const orgId = Number(params.get("organization_id"));
  const capacityBytes = quotaValueToBytes(capacity, unit);
  const refresh = () => setRevision((value) => value + 1);
  const selectOrg = (id: number) => {
    setDetail(null);
    setForm(initialForm);
    setEndpointId(0);
    setParams(id ? { organization_id: String(id) } : {});
  };

  useEffect(() => {
    let active = true;
    const abort = new AbortController();
    setLoading(true);
    void Promise.all([
      listOrganizations(), listStorageEndpoints(), orgId ? getOrganization(orgId, abort.signal) : Promise.resolve(null),
    ]).then(([organizations, storageEndpoints, organization]) => {
      if (!active) return;
      setOrgs(organizations);
      setEndpoints(storageEndpoints.filter((endpoint) => endpoint.provider === "ceph" && !!endpoint.zone_id && !endpoint.realm_id));
      setDetail(organization);
      setForm(organization ? {
        name: organization.name, description: organization.description, is_active: organization.is_active,
      } : initialForm);
    }).catch((cause) => {
      if (active) setError(extractApiError(cause, "Could not load organizations"));
    }).finally(() => {
      if (active) setLoading(false);
    });
    return () => { active = false; abort.abort(); };
  }, [orgId, revision]);

  const perform: OrganizationAction = async (mutation) => {
    setBusy(true);
    setError(null);
    try {
      await runWithStepUp(mutation);
      refresh();
    } catch (cause) {
      setError(extractApiError(cause, text("Could not save changes")));
    } finally {
      setBusy(false);
    }
  };

  const allocationsPath = organizationAllocationsPath(orgId);
  return (
    <div className="space-y-4">
      <PageHeader title={text("Organizations")} breadcrumbs={breadcrumbs("organizations")}
        actions={[{ label: text("New organization"), variant: "secondary", onClick: () => selectOrg(0), disabled: busy }]} />
      {error && <UiInlineMessage tone="error">{error}</UiInlineMessage>}
      <UiSelect label={text("Organization")} value={orgId} disabled={loading || busy}
        onChange={(event) => selectOrg(Number(event.target.value))}>
        <option value={0}>{text("New organization")}</option>
        {orgs.map((org) => <option key={org.id} value={org.id}>{org.name}</option>)}
      </UiSelect>
      {loading && !detail ? <p role="status">{text("Loading…")}</p> : (
        <SettingsSection presentation="compact" title={detail?.name ?? text("New organization")}>
          <form className="space-y-3" onSubmit={(event) => {
            event.preventDefault();
            void perform(async () => selectOrg((await saveOrganization(form, orgId || undefined)).id));
          }}>
            <UiInput label={text("Name")} value={form.name} required maxLength={255}
              onChange={(event) => setForm({ ...form, name: event.target.value })} />
            <UiTextarea label={text("Description")} value={form.description ?? ""} maxLength={2000}
              onChange={(event) => setForm({ ...form, description: event.target.value || null })} />
            <SettingsItem title={text("Active")} action={
              <SettingsSwitch ariaLabel={text("Active")} checked={form.is_active}
                onChange={(value) => setForm({ ...form, is_active: value })} />
            } />
            <div className="flex flex-wrap gap-2">
              <UiButton type="submit" disabled={busy || !form.name.trim()}>{text("Save")}</UiButton>
              {detail && <UiButton variant="danger" disabled={busy} onClick={() => requestConfirmation({
                title: text("Delete organization"), description: text("Delete this empty organization?"), confirmLabel: text("Delete"),
                onConfirm: () => perform(async () => {
                  await client.delete(`/admin/organizations/${detail.id}`);
                  selectOrg(0);
                }),
              })}>{text("Delete")}</UiButton>}
            </div>
          </form>
        </SettingsSection>
      )}
      {detail && (
        <>
          <OrganizationPrincipalsPanel key={detail.id} organization={detail} busy={busy} perform={perform} />
          <SettingsSection presentation="compact" title={text("Add allocation")}>
            <div className="flex flex-wrap items-end gap-3">
              <UiSelect label={text("S3 Endpoint")} value={endpointId}
                onChange={(event) => setEndpointId(Number(event.target.value))}>
                <option value={0}>{text("Select")}</option>
                {endpoints.filter((endpoint) => !detail.allocations.some(
                  (allocation) => allocation.storage_endpoint_id === endpoint.id,
                )).map((endpoint) => <option key={endpoint.id} value={endpoint.id}>{endpoint.name}</option>)}
              </UiSelect>
              <OrganizationQuotaInput label={text("Capacity")} value={capacity} unit={unit} onValue={setCapacity} onUnit={setUnit} />
              <UiButton disabled={busy || !endpointId || !capacityBytes || !detail.is_active} onClick={() => void perform(async () => {
                await client.post(allocationsPath, { storage_endpoint_id: endpointId, capacity_bytes: capacityBytes });
                setEndpointId(0);
                setCapacity("");
              })}>{text("Add allocation")}</UiButton>
            </div>
          </SettingsSection>
          {detail.allocations.map((allocation) => (
            <OrganizationAllocationPanel key={allocation.id} allocation={allocation} path={`${allocationsPath}/${allocation.id}`}
              organizationId={detail.id} busy={busy} canProvision={detail.is_active && generalSettings.organizations_enabled}
              perform={perform} />
          ))}
        </>
      )}
      {confirmationDialog}
      {verificationDialog}
    </div>
  );
}

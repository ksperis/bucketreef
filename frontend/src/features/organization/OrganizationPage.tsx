/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  allocationResourcePath, getDelegatedOrganization, listDelegatedOrganizations, organizationPath,
  type DelegatedOrganization, type NativeResourceKind, type OrganizationSummary,
} from "../../api/organizations";
import { useRecentWebAuthnStepUp } from "../../auth/useRecentWebAuthnStepUp";
import { useGeneralSettings } from "../../components/GeneralSettingsContext";
import Layout from "../../components/Layout";
import PageHeader from "../../components/PageHeader";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import UiSelect from "../../components/ui/UiSelect";
import { extractApiError } from "../../utils/apiError";
import { useAdminI18n } from "../admin/adminI18n";
import OrganizationAllocationPanel from "../admin/OrganizationAllocationPanel";
import type { OrganizationAction } from "../admin/OrganizationFields";
import OrganizationMembers from "./OrganizationMembers";
import OrganizationAudit, { OrganizationReportSummary, useOrganizationReport } from "./OrganizationReporting";
import OrganizationResourceEditor from "./OrganizationResourceEditor";

function OrganizationWorkspace() {
  const { text } = useAdminI18n();
  const [params, setParams] = useSearchParams();
  const [organizations, setOrganizations] = useState<OrganizationSummary[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const requested = params.get("organization_id");
  const selected = requested === null && organizations?.length === 1 ? organizations[0].id : Number(requested);
  const organization = organizations?.find((row) => row.id === selected);

  useEffect(() => {
    const abort = new AbortController();
    void listDelegatedOrganizations(abort.signal).then(setOrganizations).catch((cause) => {
      if (!abort.signal.aborted) setLoadError(extractApiError(cause, text("Could not load organizations")));
    });
    return () => abort.abort();
  }, [revision, text]);

  return (
    <div className="space-y-4">
      <PageHeader title={text("Organization")} />
      {loadError && <UiInlineMessage tone="error">
        {loadError}{" "}
        <UiButton variant="secondary" onClick={() => {
          setLoadError(null);
          setRevision((value) => value + 1);
        }}>{text("Retry")}</UiButton>
      </UiInlineMessage>}
      {organizations === null && !loadError && <p role="status">{text("Loading…")}</p>}
      {organizations?.length === 0 && <UiInlineMessage tone="info">{text("No organization administration access")}</UiInlineMessage>}
      {!!organizations?.length && <UiSelect label={text("Select organization")} value={organization?.id ?? ""}
        disabled={busy} onChange={(event) => {
          setParams(event.target.value ? { organization_id: event.target.value } : {});
        }}>
        <option value="">{text("Select")}</option>
        {organizations.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
      </UiSelect>}
      {!!organizations?.length && requested !== null && !organization &&
        <UiInlineMessage tone="error">{text("Organization not found")}</UiInlineMessage>}
      {organization && <OrganizationDetail key={organization.id} id={organization.id} busy={busy} setBusy={setBusy} />}
    </div>
  );
}

function OrganizationDetail({ id, busy, setBusy }: { id: number; busy: boolean; setBusy: (busy: boolean) => void }) {
  const { text } = useAdminI18n();
  const { runWithStepUp, verificationDialog } = useRecentWebAuthnStepUp({
    title: text("Verify with passkey"),
    description: text("Confirm your identity to continue this sensitive action in the current session."),
    cancel: text("Cancel"),
  });
  const [detail, setDetail] = useState<DelegatedOrganization | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [mutationError, setMutationError] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const [month, setMonth] = useState("");
  const { report, error: reportError } = useOrganizationReport(id, month, revision);
  useEffect(() => {
    const abort = new AbortController();
    void getDelegatedOrganization(id, abort.signal).then(setDetail).catch((cause) => {
      if (abort.signal.aborted) return;
      setDetail(null);
      setLoadError(extractApiError(cause, text("Could not load organizations")));
    });
    return () => abort.abort();
  }, [id, revision, text]);

  const perform: OrganizationAction = async (mutation, onError = setMutationError) => {
    setBusy(true);
    setMutationError(null);
    try {
      await runWithStepUp(mutation);
      setRevision((value) => value + 1);
    } catch (cause) {
      onError(extractApiError(cause, text("Could not save changes")));
    } finally {
      setBusy(false);
    }
  };
  if (loadError) return <UiInlineMessage tone="error">{loadError}{" "}
    <UiButton variant="secondary" onClick={() => {
      setLoadError(null);
      setRevision((value) => value + 1);
    }}>{text("Retry")}</UiButton>
  </UiInlineMessage>;
  if (!detail) return <p role="status">{text("Loading…")}</p>;

  const base = organizationPath(id);
  const provisionKinds: NativeResourceKind[] = [];
  if (detail.can_provision_accounts) provisionKinds.push("account");
  if (detail.can_provision_s3_users) provisionKinds.push("s3_user");
  return (
    <div className="space-y-4">
      <PageHeader title={detail.name} description={detail.description ?? undefined} />
      {mutationError && <UiInlineMessage tone="error">{mutationError}</UiInlineMessage>}
      {reportError != null && <UiInlineMessage tone="error">
        {extractApiError(reportError, text("Could not load organization report"))}{" "}
        <UiButton variant="secondary" onClick={() => setRevision((value) => value + 1)}>{text("Retry")}</UiButton>
      </UiInlineMessage>}
      {report && <OrganizationReportSummary id={id} report={report} month={month} onMonth={setMonth} />}
      {!detail.allocations.length && <UiInlineMessage tone="info">{text("No storage allocations")}</UiInlineMessage>}
      {detail.allocations.map((allocation) => {
        const path = `${base}/allocations/${allocation.id}`;
        return <OrganizationAllocationPanel key={allocation.id} allocation={allocation} path={path}
          busy={busy} canProvision={provisionKinds.length > 0} provisionKinds={provisionKinds} perform={perform}
          usage={report?.allocations.find((row) => row.allocation_id === allocation.id)?.usage}
          resourceActions={(resource) => <OrganizationResourceEditor resource={resource} organization={detail}
            path={allocationResourcePath(path, resource.kind, resource.id)} busy={busy} perform={perform} />} />;
      })}
      <OrganizationMembers organization={detail} busy={busy} perform={perform} />
      <OrganizationAudit organization={detail} revision={revision} />
      {verificationDialog}
    </div>
  );
}

export default function OrganizationPage() {
  const { generalSettings, loading } = useGeneralSettings();
  const { text } = useAdminI18n();
  return <Layout headerTitle={text("Organization")} hideHeader hideSidebar>
    {loading ? <p role="status">{text("Loading…")}</p> : generalSettings.organizations_enabled
      ? <OrganizationWorkspace />
      : <UiInlineMessage tone="info">{text("Organization administration is disabled")}</UiInlineMessage>}
  </Layout>;
}

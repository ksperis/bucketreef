/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import {
  allocationResourcePath, organizationPath, type NativeResourceKind,
} from "../../api/organizations";
import PageHeader from "../../components/PageHeader";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import { useAdminI18n } from "../admin/adminI18n";
import OrganizationAllocationPanel from "../admin/OrganizationAllocationPanel";
import { useOrganizationPageBreadcrumbs } from "./organizationBreadcrumbs";
import { useOrganizationReport } from "./OrganizationReporting";
import OrganizationResourceEditor from "./OrganizationResourceEditor";
import { useOrganizationWorkspace } from "./OrganizationContext";

export default function OrganizationStoragePage() {
  const { text } = useAdminI18n();
  const { organization, busy, perform, revision, refreshDetail } = useOrganizationWorkspace();
  const breadcrumbs = useOrganizationPageBreadcrumbs();
  const { report, error: reportError } = useOrganizationReport(organization?.id ?? 0, "", revision);
  if (!organization) return null;
  const base = organizationPath(organization.id);
  const provisionKinds: NativeResourceKind[] = [];
  if (organization.can_provision_accounts) provisionKinds.push("account");
  if (organization.can_provision_s3_users) provisionKinds.push("s3_user");
  return (
    <div className="space-y-4">
      <PageHeader title={text("Storage")} breadcrumbs={breadcrumbs("storage")} />
      {reportError != null && <UiInlineMessage tone="error">
        {text("Could not load organization report")}{" "}
        <UiButton variant="secondary" onClick={refreshDetail}>{text("Retry")}</UiButton>
      </UiInlineMessage>}
      {!organization.allocations.length && <UiInlineMessage tone="info">{text("No storage allocations")}</UiInlineMessage>}
      {organization.allocations.map((allocation) => {
        const path = `${base}/allocations/${allocation.id}`;
        return <OrganizationAllocationPanel key={allocation.id} allocation={allocation} path={path}
          busy={busy} canProvision={provisionKinds.length > 0} provisionKinds={provisionKinds} perform={perform}
          usage={report?.allocations.find((row) => row.allocation_id === allocation.id)?.usage}
          resourceActions={(resource) => <OrganizationResourceEditor resource={resource} allocation={allocation}
            organization={organization}
            path={allocationResourcePath(path, resource.kind, resource.id)} busy={busy} perform={perform} />} />;
      })}
    </div>
  );
}
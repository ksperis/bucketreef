/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useState } from "react";
import {
  allocationResourcePath, organizationPath, type NativeResourceKind,
} from "../../api/organizations";
import { organizationPagePath } from "../../navigation/workspacePages";
import PageHeader from "../../components/PageHeader";
import { SettingsSection } from "../../components/settings/SettingsLayout";
import { uiMutedTextClass } from "../../components/ui/styles";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import UiSelect from "../../components/ui/UiSelect";
import { formatBytes } from "../../utils/format";
import { useAdminI18n } from "../admin/adminI18n";
import { usageStateLabel } from "../admin/OrganizationAllocationPanel";
import { useOrganizationPageBreadcrumbs } from "./organizationBreadcrumbs";
import { useOrganizationWorkspace } from "./OrganizationContext";
import { useOrganizationReport } from "./OrganizationReporting";
import OrganizationResourceEditor from "./OrganizationResourceEditor";

type Props = { kind: NativeResourceKind };

/** Flat inventory of one native resource kind derived from the delegated allocations. */
export default function OrganizationResourceList({ kind }: Props) {
  const { text, intlLocale } = useAdminI18n();
  const { organization, busy, perform, revision, refreshDetail } = useOrganizationWorkspace();
  const breadcrumbs = useOrganizationPageBreadcrumbs();
  const { report, error: reportError } = useOrganizationReport(organization?.id ?? 0, "", revision);
  const [allocationId, setAllocationId] = useState<number | null>(null);
  if (!organization) return null;
  const isAccount = kind === "account";
  const rows = organization.allocations.flatMap((allocation) => allocation.resources
    .filter((resource) => resource.kind === kind)
    .map((resource) => ({ allocation, resource })));
  const filterOptions = organization.allocations.filter(
    (allocation) => allocation.resources.some((resource) => resource.kind === kind),
  );
  const visible = allocationId === null ? rows : rows.filter((row) => row.allocation.id === allocationId);
  const canProvision = isAccount ? organization.can_provision_accounts : organization.can_provision_s3_users;
  return (
    <div className="space-y-4">
      <PageHeader title={text(isAccount ? "RGW Accounts" : "RGW Users")} breadcrumbs={breadcrumbs(isAccount ? "accounts" : "users")}
        actions={canProvision
          ? [{ label: text(isAccount ? "Add RGW Accounts" : "Add RGW Users"), to: organizationPagePath(organization.id, "storage") }]
          : undefined} />
      {reportError != null && <UiInlineMessage tone="error">
        {text("Could not load organization report")}{" "}
        <UiButton variant="secondary" onClick={refreshDetail}>{text("Retry")}</UiButton>
      </UiInlineMessage>}
      {filterOptions.length > 1 && <UiSelect label={text("Allocation")} value={allocationId ?? ""}
        onChange={(event) => setAllocationId(Number(event.target.value) || null)}>
        <option value="">{text("All allocations")}</option>
        {filterOptions.map((allocation) => (
          <option key={allocation.id} value={allocation.id}>{allocation.storage_endpoint_name}</option>
        ))}
      </UiSelect>}
      <SettingsSection presentation="compact" title={text(isAccount ? "RGW Accounts" : "RGW Users")}>
        <ul className="space-y-2">
          {visible.map(({ allocation, resource }) => {
            const usage = report?.allocations.find((row) => row.allocation_id === allocation.id)?.usage;
            return <li className="flex flex-wrap items-center justify-between gap-2" key={`${resource.kind}:${resource.id}`}>
              <span>
                <strong>{resource.name}</strong>
                <span className={uiMutedTextClass}>
                  {` · ${formatBytes(resource.quota_bytes, intlLocale)} · ${allocation.storage_endpoint_name}`}
                  {usage && ` · ${text(usageStateLabel[usage.state])}`}
                </span>
              </span>
              <div className="flex flex-wrap gap-2">
                <OrganizationResourceEditor resource={resource} allocation={allocation} organization={organization}
                  path={allocationResourcePath(
                    `${organizationPath(organization.id)}/allocations/${allocation.id}`, resource.kind, resource.id,
                  )} busy={busy} perform={perform} />
              </div>
            </li>;
          })}
          {!visible.length && <li>{text(isAccount ? "No RGW accounts" : "No RGW users")}</li>}
        </ul>
      </SettingsSection>
    </div>
  );
}
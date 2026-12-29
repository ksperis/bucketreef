/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import PageHeader from "../../components/PageHeader";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import { useAdminI18n } from "../admin/adminI18n";
import OrganizationAllocationSummary from "../shared/OrganizationAllocationSummary";
import { useOrganizationPageBreadcrumbs } from "./organizationBreadcrumbs";
import { useOrganizationReport } from "./OrganizationReporting";
import { useOrganizationWorkspace } from "./OrganizationContext";

/**
 * Read-only capacity view: the provider owns allocations and the delegated
 * RGW pages own every identity mutation, so this page only reports quota,
 * assigned, reserved and honest usage state per allocation.
 */
export default function OrganizationAllocationsPage() {
  const { text } = useAdminI18n();
  const { organization, revision, refreshDetail } = useOrganizationWorkspace();
  const breadcrumbs = useOrganizationPageBreadcrumbs();
  const { report, error: reportError } = useOrganizationReport(organization?.id ?? 0, "", revision);
  if (!organization) return null;
  return (
    <div className="space-y-4">
      <PageHeader title={text("Allocation")} breadcrumbs={breadcrumbs("allocations")} />
      {reportError != null && <UiInlineMessage tone="error">
        {text("Could not load organization report")}{" "}
        <UiButton variant="secondary" onClick={refreshDetail}>{text("Retry")}</UiButton>
      </UiInlineMessage>}
      {!organization.allocations.length && <UiInlineMessage tone="info">{text("No storage allocations")}</UiInlineMessage>}
      {organization.allocations.map((allocation) => (
        <OrganizationAllocationSummary key={allocation.id} allocation={allocation}
          usage={report?.allocations.find((row) => row.allocation_id === allocation.id)?.usage ?? null} />
      ))}
    </div>
  );
}

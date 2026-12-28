/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useState } from "react";
import { Link } from "react-router-dom";
import InlineSummary from "../../components/InlineSummary";
import PageHeader from "../../components/PageHeader";
import { SettingsSection } from "../../components/settings/SettingsLayout";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import { organizationPagePath } from "../../navigation/workspacePages";
import { formatBytes } from "../../utils/format";
import { usageStateLabel } from "../admin/OrganizationAllocationPanel";
import { useAdminI18n } from "../admin/adminI18n";
import { useOrganizationPageBreadcrumbs } from "./organizationBreadcrumbs";
import { useOrganizationReport, OrganizationReportSummary } from "./OrganizationReporting";
import { useOrganizationWorkspace } from "./OrganizationContext";

/**
 * Workspace home page: per-allocation capacity state with honest usage
 * coverage, reconciliation and pending-operation warnings, and shortcuts to
 * the delegated management pages. Mutations stay on the Storage page.
 */
export default function OrganizationDashboardPage() {
  const { text, intlLocale } = useAdminI18n();
  const { organization, revision, refreshDetail } = useOrganizationWorkspace();
  const breadcrumbs = useOrganizationPageBreadcrumbs();
  const [month, setMonth] = useState("");
  const { report, error: reportError } = useOrganizationReport(organization?.id ?? 0, month, revision);
  if (!organization) return null;
  return (
    <div className="space-y-4">
      <PageHeader title={organization.name} description={organization.description ?? undefined}
        breadcrumbs={breadcrumbs("dashboard")} />
      <div className="flex flex-wrap gap-3">
        <Link to={organizationPagePath(organization.id, "members")}>{text("Members")}</Link>
        <Link to={organizationPagePath(organization.id, "groups")}>{text("Groups")}</Link>
        <Link to={organizationPagePath(organization.id, "storage")}>{text("Storage")}</Link>
      </div>
      {reportError != null && <UiInlineMessage tone="error">
        {text("Could not load organization report")}{" "}
        <UiButton variant="secondary" onClick={refreshDetail}>{text("Retry")}</UiButton>
      </UiInlineMessage>}
      {report && <OrganizationReportSummary id={organization.id} report={report} month={month} onMonth={setMonth} />}
      {!organization.allocations.length && <UiInlineMessage tone="info">{text("No storage allocations")}</UiInlineMessage>}
      {organization.allocations.map((allocation) => {
        const usage = report?.allocations.find((row) => row.allocation_id === allocation.id)?.usage;
        return (
          <SettingsSection key={allocation.id} presentation="compact" title={allocation.storage_endpoint_name}>
            <div className="space-y-3">
              <InlineSummary items={[
                { label: text("Capacity"), value: formatBytes(allocation.capacity_bytes, intlLocale) },
                { label: text("Assigned"), value: formatBytes(allocation.assigned_bytes, intlLocale) },
                { label: text("Reserved"), value: formatBytes(allocation.reserved_bytes, intlLocale) },
                {
                  label: text("Available"),
                  value: allocation.reconciliation_required ? null : formatBytes(allocation.available_bytes, intlLocale),
                },
                {
                  label: text("Usage"),
                  value: usage?.used_bytes != null ? formatBytes(usage.used_bytes, intlLocale) : text("Unavailable"),
                  hint: usage ? text(usageStateLabel[usage.state]) : undefined,
                },
              ]} />
              {allocation.reconciliation_required &&
                <UiInlineMessage tone="warning">{text("Reconciliation required")}</UiInlineMessage>}
              {allocation.reserved_bytes > 0 &&
                <UiInlineMessage tone="warning">{text("Pending operations")}: {formatBytes(allocation.reserved_bytes, intlLocale)}</UiInlineMessage>}
            </div>
          </SettingsSection>
        );
      })}
    </div>
  );
}
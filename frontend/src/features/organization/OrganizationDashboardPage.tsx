/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useState } from "react";
import PageHeader from "../../components/PageHeader";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import { useAdminI18n } from "../admin/adminI18n";
import { useOrganizationPageBreadcrumbs } from "./organizationBreadcrumbs";
import { useOrganizationReport, OrganizationReportSummary } from "./OrganizationReporting";
import { useOrganizationWorkspace } from "./OrganizationContext";

export default function OrganizationDashboardPage() {
  const { text } = useAdminI18n();
  const { organization, revision, refreshDetail } = useOrganizationWorkspace();
  const breadcrumbs = useOrganizationPageBreadcrumbs();
  const [month, setMonth] = useState("");
  const { report, error: reportError } = useOrganizationReport(organization?.id ?? 0, month, revision);
  if (!organization) return null;
  return (
    <div className="space-y-4">
      <PageHeader title={organization.name} description={organization.description ?? undefined}
        breadcrumbs={breadcrumbs("dashboard")} />
      {reportError != null && <UiInlineMessage tone="error">
        {text("Could not load organization report")}{" "}
        <UiButton variant="secondary" onClick={refreshDetail}>{text("Retry")}</UiButton>
      </UiInlineMessage>}
      {report && <OrganizationReportSummary id={organization.id} report={report} month={month} onMonth={setMonth} />}
    </div>
  );
}
/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import PageHeader from "../../components/PageHeader";
import { useAdminI18n } from "../admin/adminI18n";
import { useOrganizationPageBreadcrumbs } from "./organizationBreadcrumbs";
import OrganizationAudit from "./OrganizationReporting";
import { useOrganizationWorkspace } from "./OrganizationContext";

export default function OrganizationActivityPage() {
  const { text } = useAdminI18n();
  const { organization, revision } = useOrganizationWorkspace();
  const breadcrumbs = useOrganizationPageBreadcrumbs();
  if (!organization) return null;
  return (
    <div className="space-y-4">
      <PageHeader title={text("Activity")} breadcrumbs={breadcrumbs("activity")} />
      <OrganizationAudit organization={organization} revision={revision} />
    </div>
  );
}
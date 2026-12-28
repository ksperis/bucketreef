/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import client from "../../api/client";
import { organizationPath } from "../../api/organizations";
import PageHeader from "../../components/PageHeader";
import { SettingsSection } from "../../components/settings/SettingsLayout";
import UiButton from "../../components/ui/UiButton";
import { useConfirmActionDialog } from "../../components/useConfirmActionDialog";
import { useAdminI18n } from "../admin/adminI18n";
import { useOrganizationPageBreadcrumbs } from "./organizationBreadcrumbs";
import { useOrganizationWorkspace } from "./OrganizationContext";

export default function OrganizationMembersPage() {
  const { text } = useAdminI18n();
  const { organization, busy, perform } = useOrganizationWorkspace();
  const { requestConfirmation, confirmationDialog } = useConfirmActionDialog();
  const breadcrumbs = useOrganizationPageBreadcrumbs();
  if (!organization) return null;
  const base = organizationPath(organization.id);
  return (
    <div className="space-y-4">
      <PageHeader title={text("Members")} breadcrumbs={breadcrumbs("members")} />
      <SettingsSection presentation="compact" title={text("UI Users")}>
        <ul className="space-y-2">
          {organization.users.map((user) => <li className="flex flex-wrap items-center justify-between gap-2" key={user.id}>
            <span>{user.name} · {text(user.is_active ? "Active" : "Inactive")}</span>
            {user.can_disable && <UiButton size="sm" variant="danger" disabled={busy} onClick={() => requestConfirmation({
              title: text("Disable member"),
              description: text("Revoke this member’s UI sessions and workspace access."),
              confirmLabel: text("Disable"),
              onConfirm: () => perform(() => client.post(`${base}/users/${user.id}/disable`, { confirmed: true })),
            })}>{text("Disable")}</UiButton>}
          </li>)}
          {!organization.users.length && <li>{text("No members")}</li>}
        </ul>
      </SettingsSection>
      {confirmationDialog}
    </div>
  );
}
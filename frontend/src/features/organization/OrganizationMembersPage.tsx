/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useEffect, useState } from "react";
import client from "../../api/client";
import {
  listOrganizationMemberGrants, organizationPath,
  type OrganizationMember, type OrganizationMemberGrant,
} from "../../api/organizations";
import type { UiLanguage } from "../../components/language";
import PageHeader from "../../components/PageHeader";
import { SettingsSection } from "../../components/settings/SettingsLayout";
import WorkflowPage, { WorkflowSection } from "../../components/WorkflowPage";
import { uiMutedTextClass } from "../../components/ui/styles";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import { useConfirmActionDialog } from "../../components/useConfirmActionDialog";
import { extractApiError } from "../../utils/apiError";
import { type AdminTextValues, useAdminI18n } from "../admin/adminI18n";
import { BROWSER_ACCESS_LABELS } from "../shared/browserAccessLabels";
import { useOrganizationPageBreadcrumbs } from "./organizationBreadcrumbs";
import { useOrganizationWorkspace } from "./OrganizationContext";

export default function OrganizationMembersPage() {
  const { text } = useAdminI18n();
  const { organization, busy, perform } = useOrganizationWorkspace();
  const { requestConfirmation, confirmationDialog } = useConfirmActionDialog();
  const breadcrumbs = useOrganizationPageBreadcrumbs();
  const [selectedId, setSelectedId] = useState<number | null>(null);
  if (!organization) return null;
  const member = organization.users.find((row) => row.id === selectedId) ?? null;
  const base = organizationPath(organization.id);
  const disable = (target: OrganizationMember) => requestConfirmation({
    title: text("Disable member"),
    description: text("Revoke this member’s UI sessions and workspace access."),
    confirmLabel: text("Disable"),
    onConfirm: () => perform(() => client.post(`${base}/users/${target.id}/disable`, { confirmed: true })),
  });
  if (member) return (
    <WorkflowPage title={member.name}
      breadcrumbs={breadcrumbs("members", { label: member.name })}
      backLabel={text("Back")} backDisabled={busy} onBack={() => setSelectedId(null)}>
      <div className="space-y-4">
        <p>{text(member.is_active ? "Active" : "Inactive")}</p>
        {!member.is_active && <p className={uiMutedTextClass}>{text("The provider creates and re-enables members.")}</p>}
        {member.can_disable && <UiButton variant="danger" disabled={busy} onClick={() => disable(member)}>
          {text("Disable")}
        </UiButton>}
        <WorkflowSection title={text("Received grants")}>
          <MemberGrants organizationId={organization.id} member={member} />
        </WorkflowSection>
      </div>
      {confirmationDialog}
    </WorkflowPage>
  );
  return (
    <div className="space-y-4">
      <PageHeader title={text("Members")} breadcrumbs={breadcrumbs("members")} />
      <SettingsSection presentation="compact" title={text("UI Users")}>
        <p className={uiMutedTextClass}>{text("The provider creates and re-enables members.")}</p>
        <ul className="space-y-2">
          {organization.users.map((user) => <li className="flex flex-wrap items-center justify-between gap-2" key={user.id}>
            <span>{user.name} · {text(user.is_active ? "Active" : "Inactive")}</span>
            <div className="flex flex-wrap gap-2">
              <UiButton size="sm" variant="secondary" onClick={() => setSelectedId(user.id)}>{text("View")}</UiButton>
              {user.can_disable && <UiButton size="sm" variant="danger" disabled={busy} onClick={() => disable(user)}>
                {text("Disable")}
              </UiButton>}
            </div>
          </li>)}
          {!organization.users.length && <li>{text("No members")}</li>}
        </ul>
      </SettingsSection>
      {confirmationDialog}
    </div>
  );
}

function MemberGrants({ organizationId, member }: { organizationId: number; member: OrganizationMember }) {
  const { locale, text } = useAdminI18n();
  const [grants, setGrants] = useState<OrganizationMemberGrant[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const abort = new AbortController();
    void listOrganizationMemberGrants(organizationId, member.id, abort.signal).then((rows) => {
      if (!abort.signal.aborted) {
        setGrants(rows);
        setError(null);
      }
    }).catch((cause) => {
      if (!abort.signal.aborted) setError(extractApiError(cause, text("Could not load workspace grants.")));
    });
    return () => abort.abort();
  }, [organizationId, member.id, retry, text]);
  if (error) return <UiInlineMessage tone="error">{error}{" "}
    <UiButton variant="secondary" onClick={() => {
      setError(null);
      setRetry((value) => value + 1);
    }}>{text("Retry")}</UiButton>
  </UiInlineMessage>;
  if (grants === null) return <p role="status">{text("Loading…")}</p>;
  if (!grants.length) return <p>{text("No workspace grants")}</p>;
  return (
    <ul className="space-y-2">
      {grants.map((grant) => <li
        key={`${grant.resource_kind}:${grant.resource_id}:${grant.granted_via}:${grant.group_id ?? 0}`}
      >
        <strong>{grant.resource_name}</strong>
        {` · ${text(grant.resource_kind === "account" ? "Account" : "RGW user")}`}
        <span className={uiMutedTextClass}>
          {` · ${grantLabels(grant, text, locale).join(" · ")}`}
          {` · ${grant.granted_via === "group"
            ? text("Via {group}", { group: grant.group_name ?? "" })
            : text("Direct")}`}
          {grant.provider_managed && ` · ${text("The provider manages this workspace grant.")}`}
        </span>
      </li>)}
    </ul>
  );
}

function grantLabels(
  grant: OrganizationMemberGrant,
  text: (message: string, values?: AdminTextValues) => string,
  locale: UiLanguage,
): string[] {
  const labels: string[] = [];
  if (grant.manager_role === "account_administrator") labels.push(text("Account administrator"));
  else if (grant.manager_access) labels.push(text("Manager"));
  if (grant.portal_role) labels.push(text(grant.portal_role === "portal_manager" ? "Portal manager" : "Portal user"));
  if (grant.browser_mode) labels.push(BROWSER_ACCESS_LABELS[grant.browser_mode][locale]);
  return labels;
}
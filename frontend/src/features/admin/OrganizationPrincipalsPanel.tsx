/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useState } from "react";
import { Link } from "react-router-dom";
import client from "../../api/client";
import { listGroupOptions } from "../../api/groups";
import { listUserOptions } from "../../api/users";
import {
  organizationAdminPath, organizationPrincipalPath,
  type AttachmentPreview, type OrganizationDetail, type PrincipalKind,
} from "../../api/organizations";
import { SettingsSection } from "../../components/settings/SettingsLayout";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import UiSelect from "../../components/ui/UiSelect";
import { useAdminI18n } from "./adminI18n";
import { OrganizationInventoryPicker, type OrganizationAction } from "./OrganizationFields";

async function loadUsers(query: Parameters<typeof listUserOptions>[0]) {
  const result = await listUserOptions(query);
  return { ...result, items: result.items.map((user) => ({ id: user.id, name: user.full_name || user.email })) };
}

export default function OrganizationPrincipalsPanel({ organization, busy, perform }: {
  organization: OrganizationDetail;
  busy: boolean;
  perform: OrganizationAction;
}) {
  const { text } = useAdminI18n();
  const [kind, setKind] = useState<PrincipalKind>("user");
  const [principalId, setPrincipalId] = useState(0);
  const [preview, setPreview] = useState<AttachmentPreview | null>(null);
  const principalUrl = organizationPrincipalPath(organization.id, kind, principalId);
  const showPreview = () => perform(async () => {
    setPreview((await client.get<AttachmentPreview>(`${principalUrl}/preview`)).data);
  });
  const grant = () => perform(async () => {
    await client.put(organizationAdminPath(organization.id, kind, principalId));
    setPreview(null);
  });
  const assign = () => perform(async () => {
    await client.put(principalUrl);
    setPreview(null);
    setPrincipalId(0);
  });

  return (
    <SettingsSection presentation="compact" title={text("Members and administrators")}>
      <div className="grid gap-3 md:grid-cols-2">
        <div className="space-y-2">
          <div className="flex flex-wrap gap-3">
            <Link to={`/admin/users?organization_id=${organization.id}`}>{text("UI Users")} ({organization.users.length})</Link>
            <Link to={`/admin/groups?organization_id=${organization.id}`}>{text("UI Groups")} ({organization.groups.length})</Link>
          </div>
          <ul className="space-y-1">
            {(["user", "group"] as const).flatMap((adminKind) =>
              (adminKind === "user" ? organization.user_admins : organization.group_admins).map((principal) => (
                <li key={`${adminKind}:${principal.id}`} className="flex flex-wrap items-center justify-between gap-2">
                  <span>{principal.name}</span>
                  <UiButton size="sm" variant="secondary" disabled={busy} onClick={() => void perform(async () => {
                    await client.delete(organizationAdminPath(organization.id, adminKind, principal.id));
                  })}>{text("Revoke administration")}</UiButton>
                </li>
              )),
            )}
          </ul>
        </div>
        <div className="space-y-2">
          <UiSelect label={text("Principal type")} value={kind} onChange={(event) => {
            setKind(event.target.value as PrincipalKind);
            setPrincipalId(0);
            setPreview(null);
          }}>
            <option value="user">{text("UI Users")}</option>
            <option value="group">{text("UI Groups")}</option>
          </UiSelect>
          <OrganizationInventoryPicker key={kind} label={text("Principal")}
            load={kind === "user" ? loadUsers : listGroupOptions} selected={principalId} onSelect={(id) => {
              setPrincipalId(id);
              setPreview(null);
            }} />
          <div className="flex flex-wrap gap-2">
            <UiButton size="sm" variant="secondary" disabled={!organization.is_active || !principalId || busy}
              onClick={() => void showPreview()}>{text("Preview attachment")}</UiButton>
            <UiButton size="sm" variant="secondary" disabled={!principalId || busy}
              onClick={() => void grant()}>{text("Grant administration")}</UiButton>
          </div>
          {preview && (preview.blockers.length ? (
            <UiInlineMessage tone="warning">{preview.blockers.join(" ")}</UiInlineMessage>
          ) : (
            <UiButton size="sm" disabled={busy} onClick={() => void assign()}>{text("Assign to organization")}</UiButton>
          ))}
        </div>
      </div>
    </SettingsSection>
  );
}

/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useState } from "react";
import client from "../../api/client";
import { organizationPath, type DelegatedOrganization, type OrganizationGroup } from "../../api/organizations";
import { SettingsSection } from "../../components/settings/SettingsLayout";
import UiButton from "../../components/ui/UiButton";
import UiCheckboxField from "../../components/ui/UiCheckboxField";
import UiInput from "../../components/ui/UiInput";
import UiTextarea from "../../components/ui/UiTextarea";
import { useConfirmActionDialog } from "../../components/useConfirmActionDialog";
import { useAdminI18n } from "../admin/adminI18n";
import type { OrganizationAction } from "../admin/OrganizationFields";

type Props = { organization: DelegatedOrganization; busy: boolean; perform: OrganizationAction };
type GroupDraft = Omit<OrganizationGroup, "id"> & { id?: number };

export default function OrganizationMembers({ organization, busy, perform }: Props) {
  const { text } = useAdminI18n();
  const { requestConfirmation, confirmationDialog } = useConfirmActionDialog();
  const [group, setGroup] = useState<GroupDraft | null>(null);
  const base = organizationPath(organization.id);
  return (
    <>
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
      <SettingsSection presentation="compact" title={text("UI Groups")}>
        <div className="space-y-3">
          <ul className="space-y-2">
            {organization.groups.map((row) => <li className="flex flex-wrap items-center justify-between gap-2" key={row.id}>
              <span>{row.name}</span>
              <div className="flex flex-wrap gap-2">
                <UiButton size="sm" variant="secondary" disabled={busy} onClick={() => setGroup(row)}>{text("Edit")}</UiButton>
                {row.membership_editable && <UiButton size="sm" variant="danger" disabled={busy}
                  onClick={() => requestConfirmation({
                    title: text("Delete group"),
                    description: text("Remove this group and its workspace grants?"),
                    confirmLabel: text("Delete"),
                    onConfirm: () => perform(async () => {
                      await client.delete(`${base}/groups/${row.id}`, { data: { confirmed: true } });
                      setGroup(null);
                    }),
                  })}>{text("Delete")}</UiButton>}
              </div>
            </li>)}
          </ul>
          {group ? <form className="space-y-3" onSubmit={(event) => {
            event.preventDefault();
            void perform(async () => {
              const payload = {
                name: group.name, description: group.description,
                ...(group.membership_editable ? { user_ids: group.user_ids } : {}),
              };
              if (group.id) await client.put(`${base}/groups/${group.id}`, payload);
              else await client.post(`${base}/groups`, payload);
              setGroup(null);
            });
          }}>
            <UiInput label={text("Group name")} value={group.name} maxLength={255} required disabled={busy}
              onChange={(event) => setGroup({ ...group, name: event.target.value })} />
            <UiTextarea label={text("Description")} value={group.description ?? ""} maxLength={2000} disabled={busy}
              onChange={(event) => setGroup({ ...group, description: event.target.value || null })} />
            <fieldset disabled={busy || !group.membership_editable}>
              <legend>{text("Members")}</legend>
              <div className="flex flex-wrap gap-4">
                {organization.users.map((user) => <UiCheckboxField key={user.id}
                  checked={group.user_ids.includes(user.id)} onChange={(event) => {
                    setGroup({
                      ...group, user_ids: event.target.checked
                        ? [...group.user_ids, user.id]
                        : group.user_ids.filter((id) => id !== user.id),
                    });
                  }}>{user.name}</UiCheckboxField>)}
              </div>
            </fieldset>
            {!group.membership_editable && <p>{text("The provider manages membership of this group.")}</p>}
            <div className="flex flex-wrap gap-2">
              <UiButton type="submit" disabled={busy || !group.name.trim()}>{text("Save")}</UiButton>
              <UiButton variant="secondary" disabled={busy} onClick={() => setGroup(null)}>{text("Cancel")}</UiButton>
            </div>
          </form> : <UiButton variant="secondary" disabled={busy} onClick={() =>
            setGroup({ name: "", description: null, user_ids: [], membership_editable: true })
          }>{text("New group")}</UiButton>}
        </div>
      </SettingsSection>
      {confirmationDialog}
    </>
  );
}

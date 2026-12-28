/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useState } from "react";
import client from "../../api/client";
import { organizationPath, type OrganizationGroup } from "../../api/organizations";
import PageHeader from "../../components/PageHeader";
import SettingsForm from "../../components/settings/SettingsForm";
import { SettingsButton, SettingsPersistentEditActions } from "../../components/settings/SettingsControls";
import SettingsNavigationGuard from "../../components/settings/SettingsNavigationGuard";
import { SettingsSection } from "../../components/settings/SettingsLayout";
import WorkflowPage from "../../components/WorkflowPage";
import { uiMutedTextClass } from "../../components/ui/styles";
import UiButton from "../../components/ui/UiButton";
import UiCheckboxField from "../../components/ui/UiCheckboxField";
import UiInput from "../../components/ui/UiInput";
import UiTextarea from "../../components/ui/UiTextarea";
import { useConfirmActionDialog } from "../../components/useConfirmActionDialog";
import { useAdminI18n } from "../admin/adminI18n";
import { useOrganizationPageBreadcrumbs } from "./organizationBreadcrumbs";
import { useOrganizationWorkspace } from "./OrganizationContext";

type GroupDraft = Omit<OrganizationGroup, "id"> & { id?: number };
type GroupEditor = { draft: GroupDraft; initial: GroupDraft };

const emptyDraft = (): GroupDraft => ({ name: "", description: null, user_ids: [], membership_editable: true });

export default function OrganizationGroupsPage() {
  const { text } = useAdminI18n();
  const { organization, busy, perform } = useOrganizationWorkspace();
  const { requestConfirmation, confirmationDialog } = useConfirmActionDialog();
  const breadcrumbs = useOrganizationPageBreadcrumbs();
  const [editor, setEditor] = useState<GroupEditor | null>(null);
  if (!organization) return null;
  const base = organizationPath(organization.id);
  const dirty = editor !== null && JSON.stringify(editor.draft) !== JSON.stringify(editor.initial);
  const updateDraft = (draft: GroupDraft) => setEditor((current) => (current ? { ...current, draft } : current));
  const closeEditor = () => {
    if (!dirty) {
      setEditor(null);
      return;
    }
    requestConfirmation({
      title: text("Discard changes?"),
      description: text("Your changes have not been saved."),
      confirmLabel: text("Discard changes"),
      onConfirm: () => setEditor(null),
    });
  };
  if (editor) {
    const { draft } = editor;
    return (
      <>
        <SettingsNavigationGuard dirty={dirty} onDiscard={() => setEditor(null)}
          title={text("Discard changes?")} description={text("Your changes have not been saved.")}
          confirmLabel={text("Discard changes")} cancelLabel={text("Keep editing")} />
        <WorkflowPage
          title={draft.id ? text("Edit group") : text("New group")}
          breadcrumbs={breadcrumbs("groups", { label: draft.id ? text("Edit") : text("New group") })}
          backLabel={text("Back")} backDisabled={busy} onBack={closeEditor}
          contentClassName="settings-compact settings-form"
          contentVariant="plain"
          width="wide"
        >
          <SettingsForm label={draft.id ? text("Edit group") : text("New group")} busy={busy}
            onSubmit={(event) => {
              event.preventDefault();
              void perform(async () => {
                const payload = {
                  name: draft.name, description: draft.description,
                  ...(draft.membership_editable ? { user_ids: draft.user_ids } : {}),
                };
                if (draft.id) await client.put(`${base}/groups/${draft.id}`, payload);
                else await client.post(`${base}/groups`, payload);
                setEditor(null);
              });
            }}
            onCancel={closeEditor} submitLabel={text("Save")} busyLabel={text("Saving...")}
            actions={draft.id ? (
              <SettingsPersistentEditActions dirty={dirty} busy={busy} disabled={!draft.name.trim()}
                onCancel={closeEditor} saveLabel={text("Save")} savingLabel={text("Saving...")}
                cancelLabel={text("Cancel")} doneLabel={text("Done")} />
            ) : <>
              <SettingsButton variant="secondary" disabled={busy} onClick={closeEditor}>{text("Cancel")}</SettingsButton>
              <SettingsButton type="submit" disabled={busy || !draft.name.trim()}>{busy ? text("Saving...") : text("Save")}</SettingsButton>
            </>}>
            <div className="space-y-3">
              <UiInput label={text("Group name")} value={draft.name} maxLength={255} required
                onChange={(event) => updateDraft({ ...draft, name: event.target.value })} />
              <UiTextarea label={text("Description")} value={draft.description ?? ""} maxLength={2000}
                onChange={(event) => updateDraft({ ...draft, description: event.target.value || null })} />
              <fieldset disabled={!draft.membership_editable}>
                <legend>{text("Members")}</legend>
                <div className="flex flex-wrap gap-4">
                  {organization.users.map((user) => <UiCheckboxField key={user.id}
                    checked={draft.user_ids.includes(user.id)} onChange={(event) => updateDraft({
                      ...draft,
                      user_ids: event.target.checked
                        ? [...draft.user_ids, user.id]
                        : draft.user_ids.filter((id) => id !== user.id),
                    })}>{user.name}</UiCheckboxField>)}
                </div>
              </fieldset>
              {!draft.membership_editable && <p>{text("The provider manages membership of this group.")}</p>}
            </div>
          </SettingsForm>
          {confirmationDialog}
        </WorkflowPage>
      </>
      );
  }
  return (
    <div className="space-y-4">
      <PageHeader title={text("Groups")} breadcrumbs={breadcrumbs("groups")} />
      <SettingsSection presentation="compact" title={text("UI Groups")}>
        <div className="space-y-3">
          <ul className="space-y-2">
            {organization.groups.map((row) => <li className="flex flex-wrap items-center justify-between gap-2" key={row.id}>
              <span>
                {row.name}
                <span className={uiMutedTextClass}>
                  {` · ${row.user_ids.length
                    ? row.user_ids.map((id) => organization.users.find((user) => user.id === id)?.name ?? String(id)).join(", ")
                    : text("No members")}`}
                </span>
              </span>
              <div className="flex flex-wrap gap-2">
                <UiButton size="sm" variant="secondary" disabled={busy}
                  onClick={() => setEditor({ draft: { ...row }, initial: row })}>{text("Edit")}</UiButton>
                {row.membership_editable && <UiButton size="sm" variant="danger" disabled={busy}
                  onClick={() => requestConfirmation({
                    title: text("Delete group"),
                    description: text("Remove this group and its workspace grants?"),
                    confirmLabel: text("Delete"),
                    onConfirm: () => perform(async () => {
                      await client.delete(`${base}/groups/${row.id}`, { data: { confirmed: true } });
                      setEditor(null);
                    }),
                  })}>{text("Delete")}</UiButton>}
              </div>
            </li>)}
            {!organization.groups.length && <li>{text("No groups")}</li>}
          </ul>
          <UiButton variant="secondary" disabled={busy}
            onClick={() => setEditor({ draft: emptyDraft(), initial: emptyDraft() })}>{text("New group")}</UiButton>
        </div>
      </SettingsSection>
      {confirmationDialog}
    </div>
  );
}
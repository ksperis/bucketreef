/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useState } from "react";
import client from "../../api/client";
import { organizationPath, type OrganizationGroup } from "../../api/organizations";
import GroupAvatar from "../../components/GroupAvatar";
import PageHeader from "../../components/PageHeader";
import ToolbarSearchInput from "../../components/ToolbarSearchInput";
import DataTableShell, {
  dataTableDefaultActionProps, type DataTableColumn,
} from "../../components/list/DataTableShell";
import ListPageSection from "../../components/list/ListPageSection";
import { ListActionButton, ListActions } from "../../components/list/ListControls";
import { resolveListTableStatus } from "../../components/list/listTableStatus";
import SettingsForm from "../../components/settings/SettingsForm";
import { SettingsButton, SettingsPersistentEditActions } from "../../components/settings/SettingsControls";
import SettingsNavigationGuard from "../../components/settings/SettingsNavigationGuard";
import WorkflowPage from "../../components/WorkflowPage";
import { uiMutedTextClass } from "../../components/ui/styles";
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
  const [filter, setFilter] = useState("");
  if (!organization) return null;
  const base = organizationPath(organization.id);
  const remove = (group: OrganizationGroup) => requestConfirmation({
    title: text("Delete group"),
    description: text("Remove this group and its workspace grants?"),
    confirmLabel: text("Delete"),
    onConfirm: () => perform(async () => {
      await client.delete(`${base}/groups/${group.id}`, { data: { confirmed: true } });
      setEditor(null);
    }),
  });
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
  const query = filter.trim().toLowerCase();
  const visible = organization.groups.filter((group) => !query
    || [group.name, group.description ?? ""].some((value) => value.toLowerCase().includes(query)));
  const columns: Array<DataTableColumn<OrganizationGroup>> = [
    {
      id: "name",
      label: text("Name"),
      primary: true,
      cellClassName: "min-w-[240px]",
      render: (group) => (
        <div className="flex w-full min-w-0 items-center gap-2.5">
          <GroupAvatar name={group.name} size="md" decorative />
          <span className="min-w-0">
            <span className="block md:truncate">{group.name}</span>
            {group.description?.trim() && (
              <span className={`mt-0.5 block md:truncate ${uiMutedTextClass}`} title={group.description}>
                {group.description}
              </span>
            )}
          </span>
        </div>
      ),
    },
    {
      id: "members",
      label: text("Members"),
      cellClassName: "min-w-[200px]",
      render: (group) => (group.user_ids.length
        ? (
          <span className={`md:line-clamp-2 ${uiMutedTextClass}`} title={group.user_ids
            .map((id) => organization.users.find((user) => user.id === id)?.name ?? String(id))
            .join(", ")}>
            {group.user_ids
              .map((id) => organization.users.find((user) => user.id === id)?.name ?? String(id))
              .join(", ")}
          </span>
        )
        : <span className={uiMutedTextClass}>{text("No members")}</span>),
    },
    {
      id: "actions",
      label: text("Actions"),
      align: "right",
      mobileRole: "actions",
      mobileActions: (group) => [
        {
          id: "edit",
          isDefault: true,
          label: text("Edit"),
          onSelect: () => setEditor({ draft: { ...group }, initial: group }),
        },
        ...(group.membership_editable
          ? [{ id: "delete", label: text("Delete"), onSelect: () => remove(group) }]
          : []),
      ],
      cellClassName: "min-w-[160px]",
      render: (group) => (
        <ListActions>
          <ListActionButton type="button" disabled={busy} {...dataTableDefaultActionProps}
            onClick={() => setEditor({ draft: { ...group }, initial: group })}>
            {text("Edit")}
          </ListActionButton>
          {group.membership_editable && <ListActionButton type="button" variant="danger" disabled={busy} onClick={() => remove(group)}>
            {text("Delete")}
          </ListActionButton>}
        </ListActions>
      ),
    },
  ];
  const tableStatus = resolveListTableStatus({ loading: false, error: null, rowCount: visible.length });

  return (
    <div className="space-y-4">
      <PageHeader actionPresentation="listing" title={text("Groups")} breadcrumbs={breadcrumbs("groups")}
        actions={[{ label: text("New group"), disabled: busy, onClick: () => setEditor({ draft: emptyDraft(), initial: emptyDraft() }) }]} />
      <ListPageSection
        variant="page"
        title={text("Groups")}
        countLabel={text(visible.length === 1 ? "{count} entry" : "{count} entries", { count: visible.length })}
        search={(
          <ToolbarSearchInput value={filter} onChange={setFilter}
            placeholder={text("Search by name or description")}
            className="w-full sm:w-64 md:w-72" />
        )}
      >
        <DataTableShell
          columns={columns}
          rows={visible}
          rowKey={({ id }) => `group:${id}`}
          status={tableStatus}
          loadingMessage={text("Loading…")}
          errorMessage={text("Unable to load groups.")}
          emptyMessage={query ? text("No matches") : text("No groups")}
          primaryColumnId="name"
          responsiveCards
          compactMobile
          tableClassName="ui-data-table"
        />
      </ListPageSection>
      {confirmationDialog}
    </div>
  );
}

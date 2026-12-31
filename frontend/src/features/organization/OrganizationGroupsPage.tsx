/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import client from "../../api/client";
import {
  getDelegatedOrganizationGroup, listDelegatedOrganizationGroups, listDelegatedOrganizationMembers, organizationPath,
  type DelegatedOrganization, type OrganizationGroup, type OrganizationMember,
} from "../../api/organizations";
import GroupAvatar from "../../components/GroupAvatar";
import PageHeader from "../../components/PageHeader";
import PaginationControls from "../../components/PaginationControls";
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
import WorkflowTabs from "../../components/WorkflowTabs";
import { uiMutedTextClass } from "../../components/ui/styles";
import UiCheckboxField from "../../components/ui/UiCheckboxField";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import UiInput from "../../components/ui/UiInput";
import UiTextarea from "../../components/ui/UiTextarea";
import { useConfirmActionDialog } from "../../components/useConfirmActionDialog";
import usePaginatedOptions, { type PaginatedOptionsQuery } from "../../hooks/usePaginatedOptions";
import { useAdminI18n } from "../admin/adminI18n";
import { useOrganizationPageBreadcrumbs } from "./organizationBreadcrumbs";
import { parseOrganizationIdParam, useOrganizationInventoryRefresh, useOrganizationWorkspace } from "./OrganizationContext";
import OrganizationPrincipalGrants from "./OrganizationPrincipalGrants";
import useOrganizationRead from "./useOrganizationRead";

type GroupDraft = Omit<OrganizationGroup, "id"> & { id?: number };
type GroupEditor = { draft: GroupDraft; initial: GroupDraft };
type GroupTab = "details" | "access";

const emptyDraft = (): GroupDraft => ({ name: "", description: null, members: [], membership_editable: true });

export default function OrganizationGroupsPage() {
  const { organization, organizationId } = useOrganizationWorkspace();
  const [params, setParams] = useSearchParams();
  const groupId = parseOrganizationIdParam(params.get("group") ?? undefined);
  const initialTab = params.get("tab") === "access" ? "access" : "details";
  const closeLink = useCallback(() => {
    setParams((previous) => {
      const next = new URLSearchParams(previous);
      next.delete("group");
      next.delete("tab");
      return next;
    }, { replace: true });
  }, [setParams]);
  if (!organization || organization.id !== organizationId) return null;
  return <OrganizationGroups key={`${organization.id}:${groupId ?? ""}:${initialTab}`} organization={organization}
    linkedGroupId={groupId} initialTab={initialTab} closeLink={closeLink} />;
}

function OrganizationGroups({ organization, linkedGroupId, initialTab, closeLink }: {
  organization: DelegatedOrganization;
  linkedGroupId: number | null;
  initialTab: GroupTab;
  closeLink: () => void;
}) {
  const { text } = useAdminI18n();
  const { busy, perform, revision } = useOrganizationWorkspace();
  const { requestConfirmation, confirmationDialog } = useConfirmActionDialog();
  const breadcrumbs = useOrganizationPageBreadcrumbs();
  const [localEditor, setEditor] = useState<GroupEditor | null>(null);
  const [tab, setTab] = useState<GroupTab>(initialTab);
  const [leavingLink, setLeavingLink] = useState(false);
  const organizationId = organization.id;
  const loadLinkedGroup = useCallback((signal: AbortSignal) =>
    linkedGroupId === null ? Promise.resolve(null) : getDelegatedOrganizationGroup(organizationId, linkedGroupId, signal),
  [linkedGroupId, organizationId]);
  const linked = useOrganizationRead(loadLinkedGroup, text("Could not load group."));
  const editor = localEditor ?? (linked.data && { draft: linked.data, initial: linked.data });
  const close = () => {
    setEditor(null);
    if (linkedGroupId !== null) setLeavingLink(true);
  };
  useEffect(() => {
    if (leavingLink) closeLink();
  }, [leavingLink, closeLink]);
  // The listing paginates and searches server side; the context revision only
  // refreshes this inventory after a mutation.
  const loadGroups = useCallback(
    (query: PaginatedOptionsQuery) => listDelegatedOrganizationGroups(organizationId, query),
    [organizationId],
  );
  const inventory = usePaginatedOptions<OrganizationGroup>(loadGroups, { enabled: linkedGroupId === null });
  useOrganizationInventoryRefresh(revision, inventory.refresh);
  // The membership editor picks members through the same paginated inventory;
  // selected members stay visible above the searchable page of candidates.
  const loadCandidates = useCallback(
    (query: PaginatedOptionsQuery) => listDelegatedOrganizationMembers(organizationId, query),
    [organizationId],
  );
  const candidates = usePaginatedOptions<OrganizationMember>(loadCandidates, {
    enabled: editor !== null && editor.draft.membership_editable && tab === "details",
  });
  useOrganizationInventoryRefresh(revision, candidates.refresh);
  const base = organizationPath(organizationId);
  const remove = (group: OrganizationGroup) => requestConfirmation({
    title: text("Delete group"),
    description: text("Remove this group and its workspace grants?"),
    confirmLabel: text("Delete"),
    onConfirm: () => perform(async () => {
      await client.delete(`${base}/groups/${group.id}`, { data: { confirmed: true } });
      close();
    }),
  });
  const dirty = !leavingLink && editor !== null && JSON.stringify(editor.draft) !== JSON.stringify(editor.initial);
  const updateDraft = (draft: GroupDraft) => {
    if (editor) setEditor({ ...editor, draft });
  };
  const closeEditor = () => {
    if (!dirty) {
      close();
      return;
    }
    requestConfirmation({
      title: text("Discard changes?"),
      description: text("Your changes have not been saved."),
      confirmLabel: text("Discard changes"),
      onConfirm: close,
    });
  };
  if (editor) {
    const { draft } = editor;
    const selectedIds = new Set(draft.members.map((member) => member.id));
    const form = <SettingsForm label={draft.id ? text("Edit group") : text("New group")} busy={busy}
            onSubmit={(event) => {
              event.preventDefault();
              void perform(async () => {
                const payload = {
                  name: draft.name, description: draft.description,
                  ...(draft.membership_editable
                    ? { user_ids: draft.members.map((member) => member.id) }
                    : {}),
                };
                if (draft.id) await client.put(`${base}/groups/${draft.id}`, payload);
                else await client.post(`${base}/groups`, payload);
                close();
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
                  {draft.members.map((member) => <UiCheckboxField key={member.id} checked
                    onChange={(event) => updateDraft({
                      ...draft,
                      members: event.target.checked
                        ? draft.members
                        : draft.members.filter((row) => row.id !== member.id),
                    })}>{member.name}</UiCheckboxField>)}
                </div>
                <div className="mt-3 space-y-2">
                  <ToolbarSearchInput value={candidates.search} onChange={candidates.setSearch}
                    placeholder={text("Search members")}
                    className="w-full sm:w-64 md:w-72" />
                  {candidates.loading && <p role="status">{text("Loading…")}</p>}
                  {candidates.error && <UiInlineMessage tone="error">{candidates.error}</UiInlineMessage>}
                  <div className="flex flex-wrap gap-4">
                    {candidates.items.filter((row) => !selectedIds.has(row.id)).map((row) => (
                      <UiCheckboxField key={row.id} checked={false}
                        onChange={(event) => updateDraft({
                          ...draft,
                          members: event.target.checked
                            ? [...draft.members, { id: row.id, name: row.name }]
                            : draft.members,
                        })}>{row.name}</UiCheckboxField>
                    ))}
                    {!candidates.items.length && !candidates.loading && (
                      <p className={uiMutedTextClass}>
                        {candidates.search.trim() ? text("No matches") : text("No members")}
                      </p>
                    )}
                  </div>
                  <PaginationControls
                    page={candidates.page}
                    pageSize={candidates.pageSize}
                    total={candidates.total}
                    onPageChange={candidates.setPage}
                    onPageSizeChange={candidates.setPageSize}
                    disabled={busy}
                  />
                </div>
              </fieldset>
              {!draft.membership_editable && <p>{text("The provider manages membership of this group.")}</p>}
            </div>
          </SettingsForm>;
    return (
      <>
        <SettingsNavigationGuard dirty={dirty} discardDisabled={busy}
          title={text("Discard changes?")} description={text("Your changes have not been saved.")}
          confirmLabel={text("Discard changes")} cancelLabel={text("Keep editing")} />
        <WorkflowPage
          title={draft.id ? text("Edit group") : text("New group")}
          breadcrumbs={breadcrumbs("groups", { label: draft.id ? editor.initial.name : text("New group") })}
          backLabel={text("Back")} backDisabled={busy} onBack={closeEditor}
          contentClassName="settings-compact settings-form"
          contentVariant="plain"
          width="wide"
        >
          {draft.id ? (
            <WorkflowTabs<GroupTab> activeTab={tab} onTabChange={setTab} ariaLabel={text("Group settings")}
              tabs={[
                { id: "details", label: text("Group details"), disabled: busy },
                { id: "access", label: text("Resource access"), disabled: busy },
              ]}>
              {tab === "details" ? form : <OrganizationPrincipalGrants organization={organization}
                principalKind="group" principalId={draft.id} allowGrant />}
            </WorkflowTabs>
          ) : form}
          {confirmationDialog}
        </WorkflowPage>
      </>
    );
  }
  if (linkedGroupId !== null) {
    return (
      <WorkflowPage title={text("Edit group")} breadcrumbs={breadcrumbs("groups", { label: text("Edit") })}
        backLabel={text("Back")} onBack={closeLink}>
        {linked.error ? <UiInlineMessage tone="error" role="alert">{linked.error}{" "}
          <UiButton variant="secondary" onClick={linked.retry}>{text("Retry")}</UiButton>
        </UiInlineMessage> : <p role="status">{text("Loading…")}</p>}
      </WorkflowPage>
    );
  }
  const query = inventory.search.trim();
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
      render: (group) => (group.members.length
        ? (
          <span className={`md:line-clamp-2 ${uiMutedTextClass}`} title={group.members
            .map((member) => member.name)
            .join(", ")}>
            {group.members
              .map((member) => member.name)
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
          onSelect: () => { setTab("details"); setEditor({ draft: { ...group }, initial: group }); },
        },
        ...(group.membership_editable
          ? [{ id: "delete", label: text("Delete"), onSelect: () => remove(group) }]
          : []),
      ],
      cellClassName: "min-w-[160px]",
      render: (group) => (
        <ListActions>
          <ListActionButton type="button" disabled={busy} {...dataTableDefaultActionProps}
            onClick={() => { setTab("details"); setEditor({ draft: { ...group }, initial: group }); }}>
            {text("Edit")}
          </ListActionButton>
          {group.membership_editable && <ListActionButton type="button" variant="danger" disabled={busy} onClick={() => remove(group)}>
            {text("Delete")}
          </ListActionButton>}
        </ListActions>
      ),
    },
  ];
  const tableStatus = resolveListTableStatus({
    loading: inventory.loading, error: inventory.error, rowCount: inventory.items.length,
  });

  return (
    <div className="space-y-4">
      <PageHeader actionPresentation="listing" title={text("Groups")} breadcrumbs={breadcrumbs("groups")}
        actions={[{ label: text("New group"), disabled: busy, onClick: () => setEditor({ draft: emptyDraft(), initial: emptyDraft() }) }]} />
      <ListPageSection
        variant="page"
        title={text("Groups")}
        countLabel={text(inventory.total === 1 ? "{count} entry" : "{count} entries", { count: inventory.total })}
        search={(
          <ToolbarSearchInput value={inventory.search} onChange={inventory.setSearch}
            placeholder={text("Search by name or description")}
            className="w-full sm:w-64 md:w-72" />
        )}
      >
        <DataTableShell
          columns={columns}
          rows={inventory.items}
          rowKey={({ id }) => `group:${id}`}
          status={tableStatus}
          loadingMessage={text("Loading…")}
          errorMessage={text("Unable to load groups.")}
          emptyMessage={query ? text("No matches") : text("No groups")}
          primaryColumnId="name"
          responsiveCards
          compactMobile
          tableClassName="ui-data-table"
          pagination={{
            page: inventory.page,
            pageSize: inventory.pageSize,
            total: inventory.total,
            onPageChange: inventory.setPage,
            onPageSizeChange: inventory.setPageSize,
            disabled: inventory.loading,
          }}
        />
      </ListPageSection>
      {confirmationDialog}
    </div>
  );
}

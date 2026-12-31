/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useCallback, useState } from "react";
import client from "../../api/client";
import {
  listDelegatedOrganizationMembers, organizationPath, type DelegatedOrganization, type OrganizationGroup,
} from "../../api/organizations";
import { useSettingsDraft } from "../../components/settings/useSettingsDraft";
import { useSettingsFormController } from "../../components/settings/useSettingsFormController";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import usePaginatedOptions, { type PaginatedOptionsQuery } from "../../hooks/usePaginatedOptions";
import type { AdminSimpleIdAssociationsState } from "../admin/AdminSimpleIdAssociationsPanel";
import { useAdminI18n } from "../admin/adminI18n";
import useAdminAssociationPickerState from "../admin/useAdminAssociationPickerState";
import UiGroupEditor, { type UiGroupEditorTab } from "../shared/UiGroupEditor";
import UiGroupIdentityFields from "../shared/UiGroupIdentityFields";
import UiGroupMembersPanel from "../shared/UiGroupMembersPanel";
import { useOrganizationInventoryRefresh, useOrganizationWorkspace } from "./OrganizationContext";
import OrganizationPrincipalGrants from "./OrganizationPrincipalGrants";
import { useOrganizationPageBreadcrumbs } from "./organizationBreadcrumbs";

type Props = {
  organization: DelegatedOrganization;
  group?: OrganizationGroup;
  initialTab: UiGroupEditorTab;
  onClose: () => void;
};

export default function OrganizationGroupEditor({ organization, group, initialTab, onClose }: Props) {
  const { text } = useAdminI18n();
  const { busy, perform, revision } = useOrganizationWorkspace();
  const breadcrumbs = useOrganizationPageBreadcrumbs();
  const [tab, setTab] = useState<UiGroupEditorTab>(initialTab);
  const [error, setError] = useState<string | null>(null);
  const [memberNames, setMemberNames] = useState(() => new Map(group?.members.map((member) => [member.id, member.name])));
  const form = useSettingsDraft(() => ({
    name: group?.name ?? "",
    description: group?.description ?? "",
    userIds: group?.members.map((member) => member.id) ?? [],
  }));
  const membershipEditable = group?.membership_editable ?? true;
  const picker = useAdminAssociationPickerState();
  const loadCandidates = useCallback(
    (query: PaginatedOptionsQuery) => listDelegatedOrganizationMembers(organization.id, query),
    [organization.id],
  );
  const candidates = usePaginatedOptions(loadCandidates, { enabled: membershipEditable && picker.open && tab === "members" });
  useOrganizationInventoryRefresh(revision, candidates.refresh);

  const selectedIds = new Set(form.draft.userIds);
  const options = candidates.items.filter(({ id }) => !selectedIds.has(id)).map(({ id, name }) => ({ id, label: name }));
  const members: AdminSimpleIdAssociationsState = {
    selected: form.draft.userIds,
    setSelected: (update) => form.setDraft((previous) => ({
      ...previous, userIds: typeof update === "function" ? update(previous.userIds) : update,
    })),
    labelById: memberNames,
    available: options,
    visible: options,
    search: candidates.search,
    setSearch: candidates.setSearch,
    loading: candidates.loading,
    error: candidates.error,
    onRetry: candidates.refresh,
    showPanel: picker.open,
    setShowPanel: (open) => {
      const next = typeof open === "function" ? open(picker.open) : open;
      picker.setOpen(next);
      if (!next) picker.setSelections([]);
    },
    selections: picker.selections,
    setSelections: picker.setSelections,
    toggleSelection: (id) => {
      const option = options.find((row) => row.id === id);
      if (option) setMemberNames((previous) => new Map(previous).set(id, option.label));
      picker.toggleSelection(id);
    },
    pagination: {
      page: candidates.page, pageSize: candidates.pageSize, total: candidates.total,
      onPageChange: candidates.setPage, onPageSizeChange: candidates.setPageSize,
    },
  };
  const dirty = form.dirty || picker.selections.length > 0;
  const submitDisabled = !form.draft.name.trim() || Boolean(group && !form.dirty) || picker.selections.length > 0;
  const controller = useSettingsFormController({
    dirty,
    busy,
    disabled: submitDisabled,
    onClose,
    onSubmit: () => {
      setError(null);
      return perform(async () => {
        const path = `${organizationPath(organization.id)}/groups`;
        const payload = {
          name: form.draft.name,
          description: form.draft.description || null,
          ...(membershipEditable ? { user_ids: form.draft.userIds } : {}),
        };
        if (group) await client.put(`${path}/${group.id}`, payload);
        else await client.post(path, payload);
        onClose();
      }, setError);
    },
  });
  const title = text(group ? "Edit group" : "New group");

  return (
    <>
      {controller.navigationGuard}
      <UiGroupEditor title={title} organizationName={organization.name}
        breadcrumbs={breadcrumbs("groups", { label: group?.name ?? title })}
        backLabel={text("Back")} onClose={controller.requestClose}
        activeTab={tab} onTabChange={setTab} busy={controller.locked}
        editing={Boolean(group)} dirty={dirty}
        submitDisabled={submitDisabled} onSubmit={controller.submit}
        notice={error && <UiInlineMessage tone="error" role="alert">{error}</UiInlineMessage>}
        general={<UiGroupIdentityFields name={form.draft.name} description={form.draft.description}
          nameLabel={text("Group name")} maxNameLength={255} maxDescriptionLength={2000}
          onNameChange={(name) => form.setDraft((previous) => ({ ...previous, name }))}
          onDescriptionChange={(description) => form.setDraft((previous) => ({ ...previous, description }))} />}
        members={(
          <>
            <UiGroupMembersPanel state={members} pageSize={candidates.pageSize} readOnly={!membershipEditable}
              searchHint={text("Search by name or email")} />
            {!membershipEditable && <p>{text("The provider manages membership of this group.")}</p>}
          </>
        )}
        resourceAccess={group ? { standalone: true, content: (
          <OrganizationPrincipalGrants organization={organization} principalKind="group" principalId={group.id} allowGrant />
        ) } : undefined}
      />
      {controller.confirmationDialog}
    </>
  );
}

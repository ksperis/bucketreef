/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useCallback, useState } from "react";
import client from "../../api/client";
import {
  listDelegatedOrganizationMembers, organizationPath, type DelegatedOrganization, type OrganizationGroup,
} from "../../api/organizations";
import { equalSettings, useSettingsDraft } from "../../components/settings/useSettingsDraft";
import { useSettingsFormController } from "../../components/settings/useSettingsFormController";
import { useConfirmActionDialog } from "../../components/useConfirmActionDialog";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import type { PaginatedOptionsQuery } from "../../hooks/usePaginatedOptions";
import type { AdminSimpleIdAssociationsState } from "../admin/AdminSimpleIdAssociationsPanel";
import { useAdminI18n } from "../admin/adminI18n";
import UiGroupEditor, { type UiGroupEditorTab } from "../shared/UiGroupEditor";
import UiGroupIdentityFields from "../shared/UiGroupIdentityFields";
import UiGroupMembersPanel from "../shared/UiGroupMembersPanel";
import { useOrganizationWorkspace } from "./OrganizationContext";
import OrganizationPrincipalGrants from "./OrganizationPrincipalGrants";
import { useOrganizationPageBreadcrumbs } from "./organizationBreadcrumbs";
import useOrganizationAssociationPicker from "./useOrganizationAssociationPicker";

type Props = {
  organization: DelegatedOrganization;
  group?: OrganizationGroup;
  initialTab: UiGroupEditorTab;
  onClose: () => void;
};

export default function OrganizationGroupEditor({ organization, group, initialTab, onClose }: Props) {
  const { text } = useAdminI18n();
  const { busy, perform } = useOrganizationWorkspace();
  const breadcrumbs = useOrganizationPageBreadcrumbs();
  const { requestConfirmation, confirmationDialog } = useConfirmActionDialog();
  const [tab, setTab] = useState<UiGroupEditorTab>(initialTab);
  const [grantsDirty, setGrantsDirty] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const form = useSettingsDraft(() => ({
    name: group?.name ?? "",
    description: group?.description ?? "",
    userIds: group?.members.map((member) => member.id) ?? [],
  }));
  const membershipEditable = group?.membership_editable ?? true;
  const loadCandidates = useCallback(
    (query: PaginatedOptionsQuery) => listDelegatedOrganizationMembers(organization.id, query),
    [organization.id],
  );
  const selectedIds = new Set(form.draft.userIds);
  const picker = useOrganizationAssociationPicker(loadCandidates, {
    enabled: membershipEditable && tab === "members",
    include: ({ id }) => !selectedIds.has(id),
  });
  const members: AdminSimpleIdAssociationsState = {
    ...picker.state,
    selected: form.draft.userIds,
    setSelected: (update) => form.setDraft((previous) => ({
      ...previous, userIds: typeof update === "function" ? update(previous.userIds) : update,
    })),
    labelById: new Map([...picker.picked.values(), ...(group?.members ?? [])].map(({ id, name }) => [id, name])),
  };
  const selecting = members.selections.length > 0;
  const dirty = form.dirty || selecting || grantsDirty;
  const submitDisabled = !form.draft.name.trim() || Boolean(group && !form.dirty) || selecting;
  const controller = useSettingsFormController({
    dirty,
    busy,
    disabled: submitDisabled,
    onClose,
    onSubmit: () => {
      setError(null);
      return perform(async () => {
        const path = `${organizationPath(organization.id)}/groups`;
        const membershipChanged = !equalSettings(form.draft.userIds, form.baseline.userIds);
        const payload = {
          name: form.draft.name,
          description: form.draft.description || null,
          ...(membershipEditable && (!group || membershipChanged) ? { user_ids: form.draft.userIds } : {}),
        };
        if (group) await client.put(`${path}/${group.id}`, payload);
        else await client.post(path, payload);
        onClose();
      }, setError);
    },
  });
  const title = text(group ? "Edit group" : "New group");
  const changeTab = (next: UiGroupEditorTab) => {
    if (next === tab) return;
    if (!grantsDirty) {
      setTab(next);
      return;
    }
    requestConfirmation({
      title: controller.labels.discardTitle, description: controller.labels.discardDescription,
      confirmLabel: controller.labels.discard, cancelLabel: controller.labels.keepEditing,
      onConfirm: () => {
        setGrantsDirty(false);
        setTab(next);
      },
    });
  };

  return (
    <>
      {controller.navigationGuard}
      <UiGroupEditor title={title} organizationName={organization.name}
        breadcrumbs={breadcrumbs("groups", { label: group?.name ?? title })}
        backLabel={text("Back")} onClose={controller.requestClose}
        activeTab={tab} onTabChange={changeTab} busy={controller.locked}
        editing={Boolean(group)} dirty={dirty}
        submitDisabled={submitDisabled} onSubmit={controller.submit}
        notice={error && <UiInlineMessage tone="error" role="alert">{error}</UiInlineMessage>}
        general={<UiGroupIdentityFields name={form.draft.name} description={form.draft.description}
          nameLabel={text("Group name")} maxNameLength={255} maxDescriptionLength={2000}
          onNameChange={(name) => form.setDraft((previous) => ({ ...previous, name }))}
          onDescriptionChange={(description) => form.setDraft((previous) => ({ ...previous, description }))} />}
        members={(
          <>
            <UiGroupMembersPanel state={members} pageSize={picker.pageSize} readOnly={!membershipEditable}
              searchHint={text("Search by name or email")} />
            {!membershipEditable && <p>{text("The provider manages membership of this group.")}</p>}
          </>
        )}
        resourceAccess={group ? { standalone: true, content: (
          <OrganizationPrincipalGrants organization={organization} principalKind="group" principalId={group.id}
            allowGrant onDirtyChange={setGrantsDirty} />
        ) } : undefined}
      />
      {controller.confirmationDialog}
      {confirmationDialog}
    </>
  );
}

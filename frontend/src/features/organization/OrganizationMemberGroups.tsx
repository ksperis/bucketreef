/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  listDelegatedOrganizationGroups, listOrganizationMemberGroups, updateOrganizationMemberGroups,
  type OrganizationMemberGroup,
} from "../../api/organizations";
import { SettingsActions } from "../../components/settings/SettingsControls";
import { useSettingsDraft } from "../../components/settings/useSettingsDraft";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import type { PaginatedOptionsQuery } from "../../hooks/usePaginatedOptions";
import { organizationGroupEditorPath } from "../../navigation/workspacePages";
import { useAdminI18n } from "../admin/adminI18n";
import UiUserGroupsPanel from "../shared/UiUserGroupsPanel";
import { useOrganizationWorkspace } from "./OrganizationContext";
import useOrganizationAssociationPicker from "./useOrganizationAssociationPicker";
import useOrganizationRead from "./useOrganizationRead";

type Props = {
  organizationId: number;
  userId: number;
  onDirtyChange: (dirty: boolean) => void;
};

export default function OrganizationMemberGroups(props: Props) {
  const { text } = useAdminI18n();
  const { organizationId, userId } = props;
  const load = useCallback((signal: AbortSignal) => listOrganizationMemberGroups(organizationId, userId, signal),
    [organizationId, userId]);
  const { data: groups, error, retry } = useOrganizationRead(load, text("Could not load groups."));
  if (error) return <UiInlineMessage tone="error" role="alert">{error}{" "}
    <UiButton variant="secondary" onClick={retry}>{text("Retry")}</UiButton>
  </UiInlineMessage>;
  if (!groups) return <p role="status">{text("Loading…")}</p>;
  return <MemberGroupEditor {...props} initialGroups={groups} />;
}

function MemberGroupEditor({ organizationId, userId, initialGroups, onDirtyChange }: Props & {
  initialGroups: OrganizationMemberGroup[];
}) {
  const { text } = useAdminI18n();
  const { busy, perform } = useOrganizationWorkspace();
  const [groups, setGroups] = useState(initialGroups);
  const [error, setError] = useState<string | null>(null);
  const form = useSettingsDraft(() => initialGroups.map(({ id }) => id));
  const load = useCallback(
    (query: PaginatedOptionsQuery) => listDelegatedOrganizationGroups(organizationId, {
      ...query, available_for_member_id: userId,
    }), [organizationId, userId],
  );
  const selectedIds = new Set(form.draft);
  const picker = useOrganizationAssociationPicker(load, { include: (group) => !selectedIds.has(group.id) });
  const baselineIds = new Set(groups.map(({ id }) => id));
  const added = form.draft.filter((id) => !baselineIds.has(id));
  const removed = groups.filter(({ id }) => !selectedIds.has(id)).map(({ id }) => id);
  const changed = added.length > 0 || removed.length > 0;
  const selecting = picker.state.selections.length > 0;
  const dirty = changed || selecting;
  const labels = new Map([...picker.picked.values(), ...groups].map(({ id, name }) => [id, name]));
  const protectedIds = new Set(groups.filter(({ membership_editable }) => !membership_editable).map(({ id }) => id));
  useEffect(() => onDirtyChange(dirty), [dirty, onDirtyChange]);

  const save = () => {
    setError(null);
    void perform(async () => {
      const updated = await updateOrganizationMemberGroups(organizationId, userId, {
        add_group_ids: added, remove_group_ids: removed,
      });
      setGroups(updated);
      form.accept(updated.map(({ id }) => id));
      picker.reset();
    }, setError);
  };

  return (
    <div className="space-y-3">
      {error && <UiInlineMessage tone="error" role="alert">{error}</UiInlineMessage>}
      <fieldset disabled={busy} className="min-w-0">
        <UiUserGroupsPanel
          state={{ ...picker.state, selected: form.draft, setSelected: form.setDraft, labelById: labels }}
          groupsLoaded={picker.loaded} maxVisibleOptions={picker.pageSize}
          renderPrincipal={(id, label) => baselineIds.has(id)
            ? <Link className="underline" to={organizationGroupEditorPath(organizationId, id)}>{label}</Link>
            : label}
          removalUnavailable={(id) => protectedIds.has(id)
            ? text("The provider manages membership of this group.") : undefined}
        />
      </fieldset>
      <SettingsActions dirty={dirty} busy={busy} disabled={!changed || selecting}
        onSave={save} saveLabel={text("Save")} savingLabel={text("Saving...")} cancelLabel={text("Cancel")}
        onCancel={() => {
          form.cancel();
          picker.reset();
          setError(null);
        }} />
    </div>
  );
}

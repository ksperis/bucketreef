/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useCallback, useState } from "react";
import {
  listOrganizationMemberGroups, organizationPath, setOrganizationMemberActive, updateOrganizationMember,
  type DelegatedMemberUpdate, type DelegatedOrganization, type OrganizationMember,
} from "../../api/organizations";
import { changeUserInvitation, type InvitationAction } from "../../api/userInvitations";
import { SettingsPersistentEditActions } from "../../components/settings/SettingsControls";
import SettingsForm from "../../components/settings/SettingsForm";
import SettingsNavigationGuard from "../../components/settings/SettingsNavigationGuard";
import UiButton, { UiButtonLink } from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import UiInput from "../../components/ui/UiInput";
import WorkflowPage, { WorkflowSection } from "../../components/WorkflowPage";
import WorkflowTabs from "../../components/WorkflowTabs";
import { useConfirmActionDialog } from "../../components/useConfirmActionDialog";
import { uiMutedTextClass } from "../../components/ui/styles";
import { organizationGroupEditorPath } from "../../navigation/workspacePages";
import { extractApiErrorCode } from "../../utils/apiError";
import { useAdminI18n } from "../admin/adminI18n";
import { useSharedI18n } from "../shared/sharedI18n";
import UserInvitationPanel from "../shared/UserInvitationPanel";
import { userInvitationError } from "../shared/userInvitationError";
import { useOrganizationWorkspace } from "./OrganizationContext";
import { useOrganizationPageBreadcrumbs } from "./organizationBreadcrumbs";
import OrganizationPrincipalGrants from "./OrganizationPrincipalGrants";
import useOrganizationRead from "./useOrganizationRead";

type MemberTab = "profile" | "security" | "groups" | "access";

type Props = {
  organization: DelegatedOrganization;
  current: OrganizationMember;
  initialTab: MemberTab;
  onBack: () => void;
};

export default function OrganizationMemberEditor({ organization, current, initialTab, onBack }: Props) {
  const { text } = useAdminI18n();
  const { text: sharedText } = useSharedI18n();
  const { busy, perform, refreshDetail } = useOrganizationWorkspace();
  const breadcrumbs = useOrganizationPageBreadcrumbs();
  const { requestConfirmation, confirmationDialog } = useConfirmActionDialog();
  const [tab, setTab] = useState(initialTab);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<{ previous: OrganizationMember; member: OrganizationMember } | null>(null);
  const [draft, setDraft] = useState<{ fullName?: string; email?: string }>({});
  const member = saved?.previous === current ? saved.member : current;
  const name = draft.fullName ?? member.full_name ?? "";
  const canCorrectEmail = member.can_update && member.invitation?.can_resend === true;
  const email = canCorrectEmail ? draft.email ?? member.email : member.email;
  const emailChanged = canCorrectEmail && email.trim().toLowerCase() !== member.email;
  const nameChanged = member.can_update && name.trim() !== (member.full_name ?? "");
  const dirty = nameChanged || emailChanged;
  const discardChanges = {
    title: text("Discard changes?"),
    description: text("Your changes have not been saved."),
    confirmLabel: text("Discard changes"),
    cancelLabel: text("Keep editing"),
  };
  const changeView = (next: () => void) => {
    if (!dirty) {
      next();
      return;
    }
    requestConfirmation({
      ...discardChanges,
      onConfirm: () => {
        setDraft({});
        next();
      },
    });
  };
  const run = (mutation: () => Promise<OrganizationMember>, invitation = false, onSuccess?: () => void) => {
    setError(null);
    return perform(async () => {
      try {
        const updated = await mutation();
        setSaved({ previous: current, member: updated });
        onSuccess?.();
      } catch (cause) {
        if (invitation) {
          if (extractApiErrorCode(cause) === "invitation_already_accepted") refreshDetail();
          const message = userInvitationError(cause, sharedText, false);
          if (message) throw new Error(message);
        }
        throw cause;
      }
    }, setError);
  };
  const submitProfile = () => {
    if (!dirty) return;
    const payload: DelegatedMemberUpdate = {
      ...(nameChanged ? { full_name: name.trim() || null } : {}),
      ...(emailChanged ? { email: email.trim() } : {}),
    };
    void run(() => updateOrganizationMember(organization.id, member.id, payload), emailChanged, () => {
      setDraft({});
      if (emailChanged) setTab("security");
    });
  };
  const changeInvitation = (action: InvitationAction) => run(
    () => changeUserInvitation<OrganizationMember>(`${organizationPath(organization.id)}/users`, member.id, action), true,
  );
  const changeStatus = (active: boolean) => requestConfirmation({
    title: text(active ? "Re-enable member" : "Disable member"),
    description: text(active
      ? "Restore this member’s sign-in and existing workspace access."
      : "Revoke this member’s UI sessions and workspace access."),
    confirmLabel: text(active ? "Re-enable" : "Disable"),
    cancelLabel: text("Cancel"),
    onConfirm: () => run(() => setOrganizationMemberActive(organization.id, member.id, active)),
  });
  return (
    <WorkflowPage title={member.name}
      breadcrumbs={breadcrumbs("members", { label: member.name })}
      backLabel={text("Back")} backDisabled={busy} onBack={() => changeView(onBack)}
      contentClassName="settings-compact settings-form" contentVariant="plain" width="wide">
      <SettingsNavigationGuard dirty={dirty} discardDisabled={busy} {...discardChanges} />
      {error && <UiInlineMessage tone="error" role="alert">{error}</UiInlineMessage>}
      <WorkflowTabs<MemberTab> activeTab={tab} onTabChange={(next) => {
        if (next !== tab) changeView(() => {
          setError(null);
          setTab(next);
        });
      }} ariaLabel={text("Member settings")} tabs={[
        { id: "profile", label: text("Profile"), disabled: busy },
        { id: "security", label: text("Security"), disabled: busy },
        { id: "groups", label: text("Groups"), disabled: busy },
        { id: "access", label: text("Resource access"), disabled: busy },
      ]}>
        {tab === "profile" && (
          <SettingsForm label={text("Profile")} busy={busy} onSubmit={submitProfile} onCancel={() => changeView(onBack)}
            noValidate={false} submitLabel={text("Save")} busyLabel={text("Saving...")}
            actions={<SettingsPersistentEditActions dirty={dirty} busy={busy}
              disabled={!member.can_update || !email.trim()}
              onCancel={() => changeView(dirty ? () => setError(null) : onBack)}
              saveLabel={text(emailChanged ? "Save and resend invitation" : "Save")}
              savingLabel={text("Saving...")} cancelLabel={text("Cancel")} doneLabel={text("Done")} />}>
            <div className="space-y-3">
              <UiInput label={text("Full name")} value={name} maxLength={255} readOnly={!member.can_update}
                onChange={(event) => setDraft({ ...draft, fullName: event.target.value })} />
              <UiInput label={text("Email")} type={canCorrectEmail ? "email" : "text"} value={email}
                readOnly={!canCorrectEmail} required={canCorrectEmail}
                onChange={(event) => setDraft({ ...draft, email: event.target.value })} />
              {canCorrectEmail && <p className={uiMutedTextClass}>
                {text("Changing the email address replaces the invitation link and sends it to the new address.")}
              </p>}
              {!member.can_update && <p className={uiMutedTextClass}>
                {text("The provider manages this member’s profile.")}
              </p>}
            </div>
          </SettingsForm>
        )}
        {tab === "security" && <>
          <WorkflowSection title={text("Account status")}>
            <p>{text(member.is_active ? "Active" : "Inactive")}</p>
            {!member.is_active && !member.can_enable && !member.invitation?.can_revoke && (
              <p className={uiMutedTextClass}>{text("Only the provider can re-enable this member.")}</p>
            )}
            {member.can_disable && <UiButton variant="danger" disabled={busy} onClick={() => changeStatus(false)}>
              {text("Disable")}
            </UiButton>}
            {member.can_enable && <UiButton variant="secondary" disabled={busy} onClick={() => changeStatus(true)}>
              {text("Re-enable")}
            </UiButton>}
          </WorkflowSection>
          {member.invitation && <UserInvitationPanel presentation="compact" invitation={member.invitation}
            busy={busy} onChange={changeInvitation} />}
        </>}
        {tab === "groups" && <MemberGroups organizationId={organization.id} userId={member.id} />}
        {tab === "access" && <OrganizationPrincipalGrants organization={organization} principalKind="user"
          principalId={member.id} allowGrant={member.can_receive_grants} />}
      </WorkflowTabs>
      {confirmationDialog}
    </WorkflowPage>
  );
}

function MemberGroups({ organizationId, userId }: { organizationId: number; userId: number }) {
  const { text } = useAdminI18n();
  const load = useCallback((signal: AbortSignal) => listOrganizationMemberGroups(organizationId, userId, signal),
    [organizationId, userId]);
  const { data: groups, error, retry } = useOrganizationRead(load, text("Could not load groups."));
  if (error) return <UiInlineMessage tone="error" role="alert">{error}{" "}
    <UiButton variant="secondary" onClick={retry}>{text("Retry")}</UiButton>
  </UiInlineMessage>;
  if (!groups) return <p role="status">{text("Loading…")}</p>;
  if (!groups.length) return <p>{text("No groups")}</p>;
  return (
    <ul className="flex flex-wrap gap-2">
      {groups.map((group) => (
        <li key={group.id}>
          <UiButtonLink size="sm" variant="secondary" to={organizationGroupEditorPath(organizationId, group.id)}>
            {group.name}
          </UiButtonLink>
        </li>
      ))}
    </ul>
  );
}

/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { FormEventHandler, ReactNode } from "react";
import type { PageBreadcrumb } from "../../components/PageHeader";
import SettingsForm from "../../components/settings/SettingsForm";
import { SettingsButton, SettingsPersistentEditActions } from "../../components/settings/SettingsControls";
import WorkflowPage, { WorkflowMetadata } from "../../components/WorkflowPage";
import WorkflowTabs from "../../components/WorkflowTabs";
import { adminAssociationPanelClass } from "../admin/AdminAssociationPicker";
import { useGroupsI18n } from "../admin/groupsMessage";

export type UiGroupEditorTab = "general" | "members" | "associations" | "access";

type Props = {
  title: string;
  description?: string;
  breadcrumbs: PageBreadcrumb[];
  organizationName?: string | null;
  backLabel: string;
  onClose: () => void;
  activeTab: UiGroupEditorTab;
  onTabChange: (tab: UiGroupEditorTab) => void;
  busy: boolean;
  editing: boolean;
  dirty: boolean;
  submitDisabled?: boolean;
  onSubmit: FormEventHandler<HTMLFormElement>;
  notice?: ReactNode;
  general: ReactNode;
  members?: ReactNode;
  resourceAccess?: { content: ReactNode; standalone?: boolean };
  platformAccess?: ReactNode;
};

/** Both workspaces supply their own draft, catalogues and save actions to the group editor. */
export default function UiGroupEditor({
  title, description, breadcrumbs, organizationName, backLabel, onClose, activeTab, onTabChange,
  busy, editing, dirty, submitDisabled, onSubmit, notice, general, members, resourceAccess, platformAccess,
}: Props) {
  const { text } = useGroupsI18n();
  const panels = {
    general,
    members,
    associations: resourceAccess?.content,
    access: platformAccess,
  };
  const renderForm = (content: ReactNode) => (
    <SettingsForm label={title} busy={busy} onSubmit={onSubmit} onCancel={onClose}
      submitDisabled={submitDisabled} submitLabel={text("save")} busyLabel={text("saving")}
      actions={editing ? (
        <SettingsPersistentEditActions dirty={dirty} busy={busy} disabled={submitDisabled} onCancel={onClose}
          saveLabel={text("save")} savingLabel={text("saving")} cancelLabel={text("cancel")} doneLabel={text("done")} />
      ) : <>
        <SettingsButton variant="secondary" disabled={busy} onClick={onClose}>{text("cancel")}</SettingsButton>
        <SettingsButton type="submit" disabled={busy || submitDisabled}>{text(busy ? "saving" : "save")}</SettingsButton>
      </>}>
      {content}
    </SettingsForm>
  );
  const panel = panels[activeTab];
  const compactAssociations = activeTab === "members" || activeTab === "associations";
  const tabs = (
    <WorkflowTabs activeTab={activeTab} onTabChange={onTabChange} ariaLabel={text("configurationSections")}
      panelClassName={compactAssociations ? adminAssociationPanelClass : undefined}
      tabs={[
        { id: "general", label: text("general"), disabled: busy },
        { id: "members", label: text("members"), visible: members != null, disabled: busy },
        { id: "associations", label: text("resourceAccess"), visible: resourceAccess != null, disabled: busy },
        { id: "access", label: text("platformAccess"), visible: platformAccess != null, disabled: busy },
      ]}>
      {resourceAccess?.standalone && activeTab !== "associations" ? renderForm(panel) : panel}
    </WorkflowTabs>
  );

  return (
    <WorkflowPage title={title} description={description} breadcrumbs={breadcrumbs}
      backLabel={backLabel} onBack={onClose} backDisabled={busy}
      contentVariant="plain" width="wide" contentClassName="settings-compact settings-form"
      metaContent={organizationName ? <WorkflowMetadata items={[{ label: text("organization"), value: organizationName }]} /> : undefined}>
      {notice}
      {resourceAccess?.standalone ? tabs : renderForm(tabs)}
    </WorkflowPage>
  );
}

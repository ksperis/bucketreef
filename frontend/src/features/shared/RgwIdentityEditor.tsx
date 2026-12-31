/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { Fragment, type ReactNode } from "react";
import type { PageBreadcrumb } from "../../components/PageHeader";
import WorkflowPage, { WorkflowMetadata } from "../../components/WorkflowPage";
import WorkflowTabs from "../../components/WorkflowTabs";
import { useAdminI18n } from "../admin/adminI18n";

export type RgwEditorTab = "general" | "ui_access" | "keys" | "settings" | "manager" | "portal" | "deletion";

type EditorView = {
  activeTab: RgwEditorTab;
  onTabChange: (tab: RgwEditorTab) => void;
  busy?: boolean;
  panels: Partial<Record<RgwEditorTab, ReactNode>> & { general: ReactNode };
  /** Admin saves its editable sections together. Keys and Portal own their forms. */
  renderForm?: (panels: ReactNode) => ReactNode;
  keepMounted?: boolean;
};

type Props = {
  identity: {
    kind: "account" | "s3_user";
    name: string;
    identifier: string | null;
    tenant?: string | null;
    endpointName?: string | null;
    endpointUrl?: string | null;
    organizationName?: string | null;
  };
  description?: string;
  breadcrumbs: PageBreadcrumb[];
  backLabel: string;
  onBack: () => void;
  backDisabled?: boolean;
  notice?: ReactNode;
  view: EditorView;
};

/** Shared editor presentation. Each workspace supplies the sections, draft and save workflow it can support. */
export default function RgwIdentityEditor({
  identity, description, breadcrumbs, backLabel, onBack, backDisabled, notice, view,
}: Props) {
  const { text } = useAdminI18n();
  const account = identity.kind === "account";
  const tabs: { id: RgwEditorTab; label: string; standalone?: boolean }[] = [
    { id: "general", label: text("General") },
    { id: "ui_access", label: text("User access") },
    { id: "keys", label: text("Keys"), standalone: true },
    { id: "settings", label: text("Settings") },
    { id: "manager", label: text("Manager features") },
    { id: "portal", label: text("Portal settings"), standalone: true },
    { id: "deletion", label: text("Delete"), standalone: true },
  ];

  const visibleTabs = tabs.filter(({ id }) => id === "general" || view.panels[id] != null);
  const active = visibleTabs.find(({ id }) => id === view.activeTab) ?? visibleTabs[0];
  const renderPanel = ({ id }: { id: RgwEditorTab }) => {
    if (view.keepMounted) return <div key={id} hidden={id !== active.id}>{view.panels[id]}</div>;
    return id === active.id ? <Fragment key={id}>{view.panels[id]}</Fragment> : null;
  };
  const fields = visibleTabs.filter((tab) => !tab.standalone).map(renderPanel);
  let form: ReactNode = fields;
  if (view.renderForm) {
    if (view.keepMounted) form = <div hidden={active.standalone}>{view.renderForm(fields)}</div>;
    else form = active.standalone ? null : view.renderForm(fields);
  }

  return (
    <WorkflowPage title={text("Edit {name}", { name: identity.name })} description={description}
      breadcrumbs={breadcrumbs} backLabel={backLabel} onBack={onBack} backDisabled={backDisabled}
      contentVariant="plain" width="wide" contentClassName="settings-compact settings-form"
      metaContent={<WorkflowMetadata items={[
        { label: text(account ? "RGW ID" : "UID"), value: identity.identifier },
        { label: text("Ceph tenant"), value: identity.tenant || text("Default") },
        { label: text("Endpoint"), value: identity.endpointName ?? "—", title: identity.endpointUrl ?? undefined },
        ...(identity.organizationName ? [{ label: text("Organization"), value: identity.organizationName }] : []),
      ]} />}>
      {notice}
      <WorkflowTabs activeTab={active.id} onTabChange={view.onTabChange}
        ariaLabel={text(account ? "RGW account configuration sections" : "RGW user configuration sections")}
        panelClassName="mt-3 min-w-0"
        tabs={visibleTabs.map(({ id, label }) => ({ id, label, disabled: view.busy }))}>
        {form}
        {visibleTabs.filter((tab) => tab.standalone).map(renderPanel)}
      </WorkflowTabs>
    </WorkflowPage>
  );
}

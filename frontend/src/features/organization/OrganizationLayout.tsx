/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { ReactNode } from "react";
import { Outlet } from "react-router-dom";
import AccountControlIcon from "../../components/AccountControlIcon";
import ErrorState from "../../components/errors/ErrorState";
import Layout from "../../components/Layout";
import type { SidebarSection } from "../../components/Sidebar";
import type { SidebarLinkIconName } from "../../components/sidebarIcons";
import { TopbarStaticControl } from "../../components/TopbarControlTrigger";
import TopbarDropdownSelect, { type TopbarDropdownOption } from "../../components/TopbarDropdownSelect";
import type { TopbarControlDescriptor, TopbarControlRenderMode } from "../../components/topbarControlsLayout";
import {
  TOPBAR_CONTEXT_SELECTOR_ESTIMATED_LABEL_WIDTH,
  TOPBAR_CONTEXT_SELECTOR_ICON_WIDTH_CLASS,
  TOPBAR_CONTEXT_SELECTOR_WIDTH_CLASS,
} from "../../components/topbarControlWidths";
import { WorkspaceIcon } from "../../components/topbarIcons";
import {
  ORGANIZATION_PAGE_CONTRACTS,
  organizationPagePath,
  type OrganizationPageId,
} from "../../navigation/workspacePages";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import { useAdminI18n } from "../admin/adminI18n";
import {
  OrganizationWorkspaceProvider,
  useOrganizationWorkspace,
} from "./OrganizationContext";

const ORGANIZATION_NAV_PAGES: Array<{ page: OrganizationPageId; iconName?: SidebarLinkIconName; end?: boolean }> = [
  { page: "dashboard", iconName: "home", end: true },
  { page: "allocations", iconName: "stack" },
  { page: "members", iconName: "user" },
  { page: "groups", iconName: "group" },
  { page: "accounts", iconName: "bucket" },
  { page: "users", iconName: "key" },
  { page: "activity", iconName: "audit" },
];

export const buildOrganizationNav = (
  organizationId: number,
  text: (message: string) => string,
): SidebarSection[] => [
  {
    links: ORGANIZATION_NAV_PAGES.map(({ page, iconName, end }) => ({
      to: organizationPagePath(organizationId, page),
      label: text(ORGANIZATION_PAGE_CONTRACTS[page].label),
      ...(iconName ? { iconName } : {}),
      ...(end ? { end } : {}),
    })),
  },
];

function OrganizationTopbarSelector({ mode }: { mode: TopbarControlRenderMode }) {
  const { text } = useAdminI18n();
  const { organizations, organization, status, selectOrganization } = useOrganizationWorkspace();
  const selectedLabel = organization?.name
    ?? (status === "loading" ? text("Loading…") : text("Select organization"));
  const options: TopbarDropdownOption[] = organizations.map((row) => ({
    value: String(row.id),
    label: row.name,
    icon: <AccountControlIcon className="h-4 w-4" />,
  }));

  if (organizations.length > 1) {
    return (
      <TopbarDropdownSelect
        value={organization ? String(organization.id) : ""}
        options={options}
        onChange={(value) => {
          const id = Number(value);
          if (Number.isSafeInteger(id) && id > 0) selectOrganization(id);
        }}
        ariaLabel={text("Select organization")}
        triggerLabel={text("Organization")}
        placeholder={selectedLabel}
        widthClassName={
          mode === "icon"
            ? TOPBAR_CONTEXT_SELECTOR_ICON_WIDTH_CLASS
            : TOPBAR_CONTEXT_SELECTOR_WIDTH_CLASS
        }
        menuMinWidthClassName="min-w-[18rem]"
        icon={<WorkspaceIcon className="h-4 w-4" />}
        disabled={status === "loading"}
        triggerMode={mode}
      />
    );
  }
  return (
    <TopbarStaticControl
      mode={mode}
      label={text("Organization")}
      value={selectedLabel}
      icon={<WorkspaceIcon className="h-4 w-4" />}
      ariaLabel={`${text("Organization")} ${selectedLabel}`}
      title={selectedLabel}
      className={TOPBAR_CONTEXT_SELECTOR_WIDTH_CLASS}
    />
  );
}

function OrganizationWorkspaceShell() {
  const { text } = useAdminI18n();
  const {
    status, organizationId, organizations, organization, listError, detailError, mutationError,
    refreshList, refreshDetail, verificationDialog,
  } = useOrganizationWorkspace();
  const navSections = organizationId !== null ? buildOrganizationNav(organizationId, text) : undefined;
  const topbarControlDescriptors: TopbarControlDescriptor[] = [{
    id: "organization",
    icon: <WorkspaceIcon className="h-4 w-4" />,
    selectedLabel: organization?.name ?? null,
    priority: 10,
    estimatedIconWidth: 40,
    estimatedLabelWidth: TOPBAR_CONTEXT_SELECTOR_ESTIMATED_LABEL_WIDTH,
    keepLabel: organizations.length <= 1,
    renderControl: (mode) => <OrganizationTopbarSelector mode={mode} />,
  }];

  let main: ReactNode;
  if (status === "list-error") {
    main = <UiInlineMessage tone="error">{listError}{" "}
      <UiButton variant="secondary" onClick={refreshList}>{text("Retry")}</UiButton>
    </UiInlineMessage>;
  } else if (status === "empty") {
    main = <UiInlineMessage tone="info">{text("No organization administration access")}</UiInlineMessage>;
  } else if (status === "denied") {
    main = <ErrorState kind="forbidden" title={text("Organization not found")} />;
  } else if (status === "detail-error") {
    main = <UiInlineMessage tone="error">{detailError}{" "}
      <UiButton variant="secondary" onClick={refreshDetail}>{text("Retry")}</UiButton>
    </UiInlineMessage>;
  } else if (status === "loading") {
    main = <p role="status">{text("Loading…")}</p>;
  } else {
    main = <>
      {mutationError && <UiInlineMessage tone="error">{mutationError}</UiInlineMessage>}
      <Outlet />
    </>;
  }

  return (
    <Layout
      navSections={navSections}
      headerTitle={text("Organization")}
      sidebarTitle={text("Organization")}
      hideHeader
      topbarControlDescriptors={topbarControlDescriptors}
    >
      {main}
      {verificationDialog}
    </Layout>
  );
}

export default function OrganizationLayout() {
  return (
    <OrganizationWorkspaceProvider>
      <OrganizationWorkspaceShell />
    </OrganizationWorkspaceProvider>
  );
}
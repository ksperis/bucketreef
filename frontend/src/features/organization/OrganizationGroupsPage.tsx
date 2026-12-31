/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import client from "../../api/client";
import {
  getDelegatedOrganizationGroup, listDelegatedOrganizationGroups, organizationPath,
  type DelegatedOrganization, type OrganizationGroup,
} from "../../api/organizations";
import GroupAvatar from "../../components/GroupAvatar";
import PageHeader from "../../components/PageHeader";
import ToolbarSearchInput from "../../components/ToolbarSearchInput";
import DataTableShell, {
  dataTableDefaultActionProps, type DataTableColumn,
} from "../../components/list/DataTableShell";
import ListPageSection from "../../components/list/ListPageSection";
import { ListActionButton, ListActions } from "../../components/list/ListControls";
import { resolveListTableStatus } from "../../components/list/listTableStatus";
import WorkflowPage from "../../components/WorkflowPage";
import { uiMutedTextClass } from "../../components/ui/styles";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import { useConfirmActionDialog } from "../../components/useConfirmActionDialog";
import usePaginatedOptions, { type PaginatedOptionsQuery } from "../../hooks/usePaginatedOptions";
import { useAdminI18n } from "../admin/adminI18n";
import type { UiGroupEditorTab } from "../shared/UiGroupEditor";
import { useOrganizationPageBreadcrumbs } from "./organizationBreadcrumbs";
import { parseOrganizationIdParam, useOrganizationInventoryRefresh, useOrganizationWorkspace } from "./OrganizationContext";
import OrganizationGroupEditor from "./OrganizationGroupEditor";
import useOrganizationRead from "./useOrganizationRead";

export default function OrganizationGroupsPage() {
  const { organization, organizationId } = useOrganizationWorkspace();
  const [params, setParams] = useSearchParams();
  const groupId = parseOrganizationIdParam(params.get("group") ?? undefined);
  const initialTab = groupId !== null && params.get("tab") === "access" ? "associations" : "general";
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
  initialTab: UiGroupEditorTab;
  closeLink: () => void;
}) {
  const { text } = useAdminI18n();
  const { busy, perform, revision } = useOrganizationWorkspace();
  const { requestConfirmation, confirmationDialog } = useConfirmActionDialog();
  const breadcrumbs = useOrganizationPageBreadcrumbs();
  const [localEditor, setEditor] = useState<{ group?: OrganizationGroup } | null>(null);
  const [leavingLink, setLeavingLink] = useState(false);
  const organizationId = organization.id;
  const loadLinkedGroup = useCallback((signal: AbortSignal) =>
    linkedGroupId === null ? Promise.resolve(null) : getDelegatedOrganizationGroup(organizationId, linkedGroupId, signal),
  [linkedGroupId, organizationId]);
  const linked = useOrganizationRead(loadLinkedGroup, text("Could not load group."));
  const editor = localEditor ?? (linked.data && { group: linked.data });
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
  if (leavingLink) return null;
  if (editor) {
    return (
      <OrganizationGroupEditor key={editor.group?.id ?? "new"} organization={organization}
        group={editor.group} initialTab={initialTab} onClose={close} />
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
          onSelect: () => setEditor({ group }),
        },
        ...(group.membership_editable
          ? [{ id: "delete", label: text("Delete"), onSelect: () => remove(group) }]
          : []),
      ],
      cellClassName: "min-w-[160px]",
      render: (group) => (
        <ListActions>
          <ListActionButton type="button" disabled={busy} {...dataTableDefaultActionProps}
            onClick={() => setEditor({ group })}>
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
        actions={[{ label: text("New group"), disabled: busy, onClick: () => setEditor({}) }]} />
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

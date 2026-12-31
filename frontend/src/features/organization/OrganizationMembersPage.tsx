/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import client, { isApiError } from "../../api/client";
import {
  getDelegatedOrganizationMember, inviteOrganizationMember, listDelegatedOrganizationMembers,
  listOrganizationMemberGrants, organizationPath,
  type DelegatedOrganization, type OrganizationMember, type OrganizationMemberGrant,
} from "../../api/organizations";
import { changeUserInvitation, type InvitationAction } from "../../api/userInvitations";
import type { UiLanguage } from "../../components/language";
import AdminPrincipalIdentity from "../admin/AdminPrincipalIdentity";
import PageHeader from "../../components/PageHeader";
import ToolbarSearchInput from "../../components/ToolbarSearchInput";
import DataTableShell, {
  dataTableDefaultActionProps, type DataTableColumn,
} from "../../components/list/DataTableShell";
import ListPageSection from "../../components/list/ListPageSection";
import { ListActionButton, ListActions } from "../../components/list/ListControls";
import { resolveListTableStatus } from "../../components/list/listTableStatus";
import SettingsForm from "../../components/settings/SettingsForm";
import { SettingsDialog } from "../../components/settings/SettingsControls";
import { uiMutedTextClass } from "../../components/ui/styles";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import UiInput from "../../components/ui/UiInput";
import UiSelect from "../../components/ui/UiSelect";
import WorkflowPage, { WorkflowSection } from "../../components/WorkflowPage";
import { useConfirmActionDialog } from "../../components/useConfirmActionDialog";
import usePaginatedOptions, { type PaginatedOptionsQuery } from "../../hooks/usePaginatedOptions";
import { extractApiError, extractApiErrorCode } from "../../utils/apiError";
import { type AdminTextValues, useAdminI18n } from "../admin/adminI18n";
import { BROWSER_ACCESS_LABELS } from "../shared/browserAccessLabels";
import { useSharedI18n } from "../shared/sharedI18n";
import UserInvitationPanel, { UserInvitationBadge } from "../shared/UserInvitationPanel";
import { userInvitationError } from "../shared/userInvitationError";
import { useOrganizationPageBreadcrumbs } from "./organizationBreadcrumbs";
import { useOrganizationInventoryRefresh, useOrganizationWorkspace } from "./OrganizationContext";

export default function OrganizationMembersPage() {
  const { organization, organizationId } = useOrganizationWorkspace();
  if (!organization || organization.id !== organizationId) return null;
  return <OrganizationMembers key={organization.id} organization={organization} />;
}

/**
 * The selected member survives inventory pagination: the current page wins,
 * otherwise the single-member route keeps the detail view alive, and the
 * context revision refreshes it after every mutation.
 */
function useSelectedMember(
  organizationId: number,
  selectedId: number | null,
  inventoryMember: OrganizationMember | null,
  revision: number,
  onMissing: () => void,
): { member: OrganizationMember | null; error: string | null; retry: () => void } {
  const { text } = useAdminI18n();
  const [fetched, setFetched] = useState<OrganizationMember | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [retryCount, setRetryCount] = useState(0);
  useEffect(() => {
    if (selectedId === null || inventoryMember) {
      setFetched(null);
      setError(null);
      return;
    }
    const abort = new AbortController();
    void getDelegatedOrganizationMember(organizationId, selectedId, abort.signal)
      .then((row) => {
        if (!abort.signal.aborted) {
          setFetched(row);
          setError(null);
        }
      })
      .catch((cause) => {
        if (abort.signal.aborted) return;
        if (isApiError(cause) && cause.response?.status === 404) {
          // The member left the organization while it was selected.
          onMissing();
          return;
        }
        setError(extractApiError(cause, text("Could not load member")));
      });
    return () => abort.abort();
    // retryCount re-runs the load after an explicit retry.
  }, [inventoryMember, onMissing, organizationId, revision, retryCount, selectedId, text]);
  return {
    member: inventoryMember ?? fetched,
    error,
    retry: () => setRetryCount((value) => value + 1),
  };
}

function OrganizationMembers({ organization }: { organization: DelegatedOrganization }) {
  const { text } = useAdminI18n();
  const { locale, text: sharedText } = useSharedI18n();
  const { busy, perform, refreshDetail, revision } = useOrganizationWorkspace();
  const { requestConfirmation, confirmationDialog } = useConfirmActionDialog();
  const breadcrumbs = useOrganizationPageBreadcrumbs();
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [creating, setCreating] = useState(false);
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [sendInvitation, setSendInvitation] = useState(false);
  const [dialogError, setDialogError] = useState<string | null>(null);
  const submitting = useRef(false);
  const organizationId = organization.id;
  const base = organizationPath(organizationId);
  // The listing paginates and searches server side; the context revision only
  // refreshes this inventory after a mutation.
  const loadMembers = useCallback(
    (query: PaginatedOptionsQuery) => listDelegatedOrganizationMembers(organizationId, query),
    [organizationId],
  );
  const inventory = usePaginatedOptions<OrganizationMember>(loadMembers);
  useOrganizationInventoryRefresh(revision, inventory.refresh);
  const selectedMember = useSelectedMember(
    organizationId,
    selectedId,
    inventory.items.find((row) => row.id === selectedId) ?? null,
    revision,
    useCallback(() => setSelectedId(null), []),
  );
  const member = selectedMember.member;
  const disable = (target: OrganizationMember) => requestConfirmation({
    title: text("Disable member"),
    description: text("Revoke this member’s UI sessions and workspace access."),
    confirmLabel: text("Disable"),
    onConfirm: () => perform(() => client.post(`${base}/users/${target.id}/disable`, { confirmed: true })),
  });
  const openCreate = () => {
    setEmail("");
    setFullName("");
    setPassword("");
    setSendInvitation(false);
    setDialogError(null);
    setCreating(true);
  };
  const closeCreate = () => {
    setCreating(false);
    setDialogError(null);
  };
  const performInvitation = async (mutation: () => Promise<void>, creatingInvite: boolean, onError?: (error: string) => void) => {
    if (submitting.current || busy) return;
    submitting.current = true;
    try {
      await perform(async () => {
        try {
          await mutation();
        } catch (cause) {
          if (extractApiErrorCode(cause) === "invitation_already_accepted") refreshDetail();
          const message = userInvitationError(cause, sharedText, creatingInvite);
          if (message) throw new Error(message);
          throw cause;
        }
      }, onError);
    } finally {
      submitting.current = false;
    }
  };
  const submitCreation = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (submitting.current || busy) return;
    const identity = { email: email.trim(), full_name: fullName.trim() || null };
    setDialogError(null);
    if (sendInvitation) {
      void performInvitation(async () => {
        const invited = await inviteOrganizationMember(organizationId, { ...identity, language: locale });
        setSelectedId(invited.id);
        closeCreate();
      }, true, setDialogError);
      return;
    }
    void perform(async () => {
      await client.post(`${base}/users`, { ...identity, password });
      closeCreate();
    }, setDialogError);
  };
  if (selectedId !== null) {
    if (!member) {
      return (
        <div className="space-y-4">
          <PageHeader title={text("Member")} breadcrumbs={breadcrumbs("members")} />
          {selectedMember.error != null
            ? <UiInlineMessage tone="error" role="alert">{selectedMember.error}{" "}
              <UiButton variant="secondary" onClick={selectedMember.retry}>{text("Retry")}</UiButton>
            </UiInlineMessage>
            : <p role="status">{text("Loading…")}</p>}
          <UiButton variant="secondary" onClick={() => setSelectedId(null)}>{text("Back")}</UiButton>
        </div>
      );
    }
    return (
      <WorkflowPage title={member.name}
        breadcrumbs={breadcrumbs("members", { label: member.name })}
        backLabel={text("Back")} backDisabled={busy} onBack={() => setSelectedId(null)}>
        <div className="space-y-4">
          <WorkflowSection title={text("Member")}>
            <p>{text(member.is_active ? "Active" : "Inactive")}</p>
            <p className={uiMutedTextClass}>{member.email}</p>
            {!member.is_active && !member.invitation?.can_revoke && (
              <p className={uiMutedTextClass}>{text("The provider re-enables inactive members.")}</p>
            )}
            {member.can_disable && <UiButton variant="danger" disabled={busy} onClick={() => disable(member)}>
              {text("Disable")}
            </UiButton>}
          </WorkflowSection>
          {member.invitation && (
            <UserInvitationPanel
              key={member.id}
              invitation={member.invitation}
              busy={busy}
              onChange={(action: InvitationAction) => performInvitation(async () => {
                await changeUserInvitation(`${base}/users`, member.id, action);
              }, false)}
            />
          )}
          <WorkflowSection title={text("Received grants")}>
            <MemberGrants organizationId={organizationId} member={member} />
          </WorkflowSection>
        </div>
        {confirmationDialog}
      </WorkflowPage>
    );
  }

  const columns: Array<DataTableColumn<OrganizationMember>> = [
    {
      id: "name",
      label: text("Name"),
      primary: true,
      cellClassName: "min-w-[240px]",
      render: (user) => (
        <AdminPrincipalIdentity principal={{
          kind: "user", email: user.email, fullName: user.full_name, avatar: user.avatar, fallback: user.name,
        }} />
      ),
    },
    {
      id: "email",
      label: text("Email"),
      cellClassName: "min-w-[200px]",
      render: (user) => <span className="break-all">{user.email}</span>,
    },
    {
      id: "status",
      label: text("Status"),
      render: (user) => user.invitation
        ? <UserInvitationBadge invitation={user.invitation} />
        : text(user.is_active ? "Active" : "Inactive"),
    },
    {
      id: "actions",
      label: text("Actions"),
      align: "right",
      mobileRole: "actions",
      mobileActions: (user) => [
        { id: "view", isDefault: true, label: text("View"), onSelect: () => setSelectedId(user.id) },
        ...(user.can_disable
          ? [{ id: "disable", label: text("Disable"), onSelect: () => disable(user) }]
          : []),
      ],
      render: (user) => (
        <ListActions>
          <ListActionButton type="button" disabled={busy} {...dataTableDefaultActionProps}
            onClick={() => setSelectedId(user.id)}>
            {text("View")}
          </ListActionButton>
          {user.can_disable && <ListActionButton type="button" variant="danger" disabled={busy} onClick={() => disable(user)}>
            {text("Disable")}
          </ListActionButton>}
        </ListActions>
      ),
    },
  ];
  const query = inventory.search.trim();
  const tableStatus = resolveListTableStatus({
    loading: inventory.loading, error: inventory.error, rowCount: inventory.items.length,
  });

  return (
    <div className="space-y-4">
      <PageHeader actionPresentation="listing" title={text("Members")} breadcrumbs={breadcrumbs("members")}
        actions={[{ label: text("Create member"), onClick: openCreate }]} />
      <ListPageSection
        variant="page"
        title={text("Members")}
        countLabel={text(inventory.total === 1 ? "{count} entry" : "{count} entries", { count: inventory.total })}
        search={(
          <ToolbarSearchInput value={inventory.search} onChange={inventory.setSearch}
            placeholder={text("Search by name or email")}
            className="w-full sm:w-64 md:w-72" />
        )}
      >
        <DataTableShell
          columns={columns}
          rows={inventory.items}
          rowKey={({ id }) => `member:${id}`}
          status={tableStatus}
          loadingMessage={text("Loading…")}
          errorMessage={text("Unable to load members.")}
          emptyMessage={query ? text("No matches") : text("No members")}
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
      {creating && (
        <SettingsDialog title={text("Create member")} onClose={closeCreate} closeDisabled={busy}>
          <SettingsForm label={text("Create member")} presentation="dialog"
            busy={busy} onSubmit={submitCreation} onCancel={closeCreate}
            submitLabel={sendInvitation ? sharedText("Send invitation") : text("Create member")}
            busyLabel={sendInvitation ? sharedText("Sending invitation…") : text("Creating...")}
            submitDisabled={!email.trim() || (!sendInvitation && !password)}>
            <UiSelect label={sharedText("Account setup")} value={sendInvitation ? "invitation" : "password"} disabled={busy}
              onChange={(event) => {
                setSendInvitation(event.target.value === "invitation");
                setPassword("");
                setDialogError(null);
              }}>
              <option value="password">{text("Password")}</option>
              <option value="invitation">{sharedText("Email invitation")}</option>
            </UiSelect>
            <p className={uiMutedTextClass}>{sendInvitation
              ? sharedText("The recipient chooses their password from a link valid for 48 hours.")
              : text("Create the UI user with a BucketReef password.")}</p>
            {dialogError && <UiInlineMessage tone="error" role="alert">{dialogError}</UiInlineMessage>}
            <UiInput label={text("Email")} type="email" value={email} required disabled={busy}
              onChange={(event) => setEmail(event.target.value)} />
            <UiInput label={text("Full name")} value={fullName} maxLength={255} disabled={busy}
              onChange={(event) => setFullName(event.target.value)} />
            {!sendInvitation && (
              <>
                <UiInput label={text("Password")} type="password" value={password} required disabled={busy}
                  autoComplete="new-password" onChange={(event) => setPassword(event.target.value)} />
                <p className={uiMutedTextClass}>{text("At least 12 characters.")}</p>
              </>
            )}
          </SettingsForm>
        </SettingsDialog>
      )}
      {confirmationDialog}
    </div>
  );
}

function MemberGrants({ organizationId, member }: { organizationId: number; member: OrganizationMember }) {
  const { locale, text } = useAdminI18n();
  const [grants, setGrants] = useState<OrganizationMemberGrant[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const abort = new AbortController();
    void listOrganizationMemberGrants(organizationId, member.id, abort.signal).then((rows) => {
      if (!abort.signal.aborted) {
        setGrants(rows);
        setError(null);
      }
    }).catch((cause) => {
      if (!abort.signal.aborted) setError(extractApiError(cause, text("Could not load workspace grants.")));
    });
    return () => abort.abort();
  }, [organizationId, member.id, retry, text]);
  if (error) return <UiInlineMessage tone="error">{error}{" "}
    <UiButton variant="secondary" onClick={() => {
      setError(null);
      setRetry((value) => value + 1);
    }}>{text("Retry")}</UiButton>
  </UiInlineMessage>;
  if (grants === null) return <p role="status">{text("Loading…")}</p>;
  if (!grants.length) return <p>{text("No workspace grants")}</p>;
  return (
    <ul className="space-y-2">
      {grants.map((grant) => <li
        key={`${grant.resource_kind}:${grant.resource_id}:${grant.granted_via}:${grant.group_id ?? 0}`}
      >
        <strong>{grant.resource_name}</strong>
        {` · ${text(grant.resource_kind === "account" ? "Account" : "RGW user")}`}
        <span className={uiMutedTextClass}>
          {` · ${grantLabels(grant, text, locale).join(" · ")}`}
          {` · ${grant.granted_via === "group"
            ? text("Via {group}", { group: grant.group_name ?? "" })
            : text("Direct")}`}
          {grant.provider_managed && ` · ${text("The provider manages this workspace grant.")}`}
        </span>
      </li>)}
    </ul>
  );
}

function grantLabels(
  grant: OrganizationMemberGrant,
  text: (message: string, values?: AdminTextValues) => string,
  locale: UiLanguage,
): string[] {
  const labels: string[] = [];
  if (grant.manager_role === "account_administrator") labels.push(text("Account administrator"));
  else if (grant.manager_access) labels.push(text("Manager"));
  if (grant.portal_role) labels.push(text(grant.portal_role === "portal_manager" ? "Portal manager" : "Portal user"));
  if (grant.browser_mode) labels.push(BROWSER_ACCESS_LABELS[grant.browser_mode][locale]);
  return labels;
}
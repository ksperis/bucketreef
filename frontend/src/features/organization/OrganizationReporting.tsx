/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useEffect, useState } from "react";
import {
  getOrganizationReport, listOrganizationAudit,
  type DelegatedOrganization, type OrganizationAuditEvent, type OrganizationReport,
} from "../../api/organizations";
import ToolbarSearchInput from "../../components/ToolbarSearchInput";
import DataTableShell, { type DataTableColumn } from "../../components/list/DataTableShell";
import { ListBadge } from "../../components/list/ListControls";
import ListPageSection from "../../components/list/ListPageSection";
import { resolveListTableStatus } from "../../components/list/listTableStatus";
import { uiMutedTextClass } from "../../components/ui/styles";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import UiSelect from "../../components/ui/UiSelect";
import { extractApiError } from "../../utils/apiError";
import { formatBytes } from "../../utils/format";
import { useAdminI18n } from "../admin/adminI18n";

export function useOrganizationReport(id: number, month: string, revision: number) {
  const [report, setReport] = useState<OrganizationReport | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    const abort = new AbortController();
    void getOrganizationReport(id, month, abort.signal).then((result) => {
      if (!abort.signal.aborted) {
        setReport(result);
        setError(null);
      }
    }).catch((failure) => {
      if (!abort.signal.aborted) {
        setReport(null);
        setError(failure);
      }
    });
    return () => abort.abort();
  }, [id, month, revision]);
  return { report, error };
}

/** Recent control-plane audit events for the delegated dashboard. */
export function useOrganizationAuditEvents(id: number, revision: number, limit = 5) {
  const { text } = useAdminI18n();
  const [events, setEvents] = useState<OrganizationAuditEvent[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    if (id <= 0) return;
    const abort = new AbortController();
    void listOrganizationAudit(id, { limit }, abort.signal).then((rows) => {
      if (!abort.signal.aborted) {
        setEvents(rows);
        setError(null);
      }
    }).catch((cause) => {
      if (!abort.signal.aborted) {
        setEvents(null);
        setError(extractApiError(cause, text("Unable to load audit logs")));
      }
    });
    return () => abort.abort();
  }, [id, limit, revision, retry, text]);
  return {
    events,
    error,
    reload: () => setRetry((value) => value + 1),
  };
}

/**
 * Delegated audit journal: the control-plane events scoped to one
 * organization, styled like the provider audit trail table. Raw action
 * identifiers stay raw, ledger transitions keep their previous state, and
 * quota changes keep the honest byte delta.
 */
export default function OrganizationAudit({ organization, revision }: { organization: DelegatedOrganization; revision: number }) {
  const { text, intlLocale } = useAdminI18n();
  const [events, setEvents] = useState<OrganizationAuditEvent[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [allocationId, setAllocationId] = useState(0);
  const [outcome, setOutcome] = useState("");
  const [filter, setFilter] = useState("");
  const [cursor, setCursor] = useState<number>();
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const abort = new AbortController();
    const params = { allocation_id: allocationId || undefined, outcome: outcome || undefined, cursor };
    void listOrganizationAudit(organization.id, params, abort.signal).then((rows) => {
      if (abort.signal.aborted) return;
      setEvents(rows);
      setError(null);
    }).catch((cause) => {
      if (abort.signal.aborted) return;
      // A revision-triggered refetch replaces the whole view: stale rows
      // under an error banner (or the reverse) would contradict each other.
      setEvents(null);
      setError(extractApiError(cause, text("Unable to load audit logs")));
    });
    return () => abort.abort();
  }, [allocationId, cursor, organization.id, outcome, revision, retry, text]);
  const refresh = () => {
    setEvents(null);
    setError(null);
    setRetry((value) => value + 1);
  };
  const date = new Intl.DateTimeFormat(intlLocale, { dateStyle: "medium", timeStyle: "short" });
  const references = (event: OrganizationAuditEvent): string[] => [
    event.allocation_id != null ? `${text("Allocation")} #${event.allocation_id}` : null,
    event.resource_id != null
      ? `${text(event.resource_kind === "account" ? "RGW Account" : "RGW User")} #${event.resource_id}`
      : null,
    event.principal_id != null
      ? `${text(event.principal_kind === "group" ? "UI Group" : "UI User")} #${event.principal_id}`
      : null,
    event.operation_id,
  ].filter((value): value is string => value !== null);
  const query = filter.trim().toLowerCase();
  const visible = (events ?? []).filter((event) => !query || [
    event.action,
    `${text(event.actor_kind)}${event.actor_id !== null ? ` #${event.actor_id}` : ""}`,
    ...references(event),
  ].some((value) => value.toLowerCase().includes(query)));
  const columns: Array<DataTableColumn<OrganizationAuditEvent>> = [
    {
      id: "time",
      label: text("Date"),
      cellClassName: "whitespace-nowrap",
      render: (event) => (
        <span className={`ui-caption ${uiMutedTextClass}`}>{date.format(new Date(event.created_at))}</span>
      ),
    },
    {
      id: "actor",
      label: text("Actor"),
      cellClassName: "min-w-[140px] whitespace-nowrap",
      render: (event) => `${text(event.actor_kind)}${event.actor_id !== null ? ` #${event.actor_id}` : ""}`,
    },
    {
      id: "action",
      label: text("Action"),
      primary: true,
      cellClassName: "min-w-[200px] break-all font-mono text-xs",
      render: (event) => event.action,
    },
    {
      id: "state",
      label: text("Status"),
      cellClassName: "min-w-[160px]",
      render: (event) => (
        <span className="flex flex-col items-start gap-1">
          <ListBadge tone={event.status === "success" ? "success" : event.status === "failure" ? "danger" : "neutral"}>
            {text(event.outcome ?? event.status)}
          </ListBadge>
          {event.previous_state && (
            <span className={`ui-caption ${uiMutedTextClass}`}>{`${text(event.previous_state)} →`}</span>
          )}
        </span>
      ),
    },
    {
      id: "references",
      mobileDetail: true,
      label: text("References"),
      cellClassName: "min-w-[200px] break-words",
      render: (event) => (references(event).length
        ? <span className={uiMutedTextClass}>{references(event).join(" · ")}</span>
        : <span className={uiMutedTextClass}>—</span>),
    },
    {
      id: "change",
      mobileDetail: true,
      label: text("Quota change"),
      cellClassName: "whitespace-nowrap",
      render: (event) => (event.previous_bytes !== null || event.target_bytes !== null
        ? `${formatBytes(event.previous_bytes, intlLocale)} → ${formatBytes(event.target_bytes, intlLocale)}`
        : <span className={uiMutedTextClass}>—</span>),
    },
  ];
  const tableStatus = resolveListTableStatus({
    loading: events === null && error === null,
    error,
    rowCount: visible.length,
  });

  return (
    <ListPageSection
      variant="page"
      title={text("Audit trail")}
      countLabel={text(visible.length === 1 ? "{count} entry" : "{count} entries", { count: visible.length })}
      search={(
        <ToolbarSearchInput value={filter} onChange={setFilter}
          placeholder={text("Search audit events")}
          className="w-full sm:w-64 md:w-72" />
      )}
      filters={(
        <>
          <UiSelect label={text("Allocation")} value={allocationId} onChange={(event) => {
            setAllocationId(Number(event.target.value));
            setCursor(undefined);
            refresh();
          }}>
            <option value={0}>{text("All allocations")}</option>
            {organization.allocations.map((row) => <option key={row.id} value={row.id}>{row.storage_endpoint_name}</option>)}
          </UiSelect>
          <UiSelect label={text("Status")} value={outcome} onChange={(event) => {
            setOutcome(event.target.value);
            setCursor(undefined);
            refresh();
          }}>
            <option value="">{text("All statuses")}</option>
            {["success", "failure", "partial"].map((item) => <option key={item} value={item}>{text(item)}</option>)}
          </UiSelect>
        </>
      )}
    >
      {error != null && <UiInlineMessage tone="error" role="alert">{error}{" "}
        <UiButton variant="secondary" onClick={refresh}>{text("Retry")}</UiButton>
      </UiInlineMessage>}
      <DataTableShell
        columns={columns}
        rows={visible}
        rowKey={({ id }) => `audit:${id}`}
        status={tableStatus}
        loadingMessage={text("Loading…")}
        errorMessage={text("Unable to load audit logs")}
        emptyMessage={query ? text("No matches") : text("No audit events")}
        primaryColumnId="action"
        responsiveCards
        compactMobile
        tableClassName="ui-data-table"
      />
      {events !== null && events.length > 0 && (
        <div className="flex flex-wrap justify-end gap-2">
          {cursor && <UiButton variant="secondary" onClick={() => {
            setCursor(undefined);
            refresh();
          }}>{text("Latest")}</UiButton>}
          {events.length === 25 && <UiButton variant="secondary" onClick={() => {
            setCursor(events[events.length - 1].id);
            refresh();
          }}>{text("Older events")}</UiButton>}
        </div>
      )}
    </ListPageSection>
  );
}
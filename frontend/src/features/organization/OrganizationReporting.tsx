/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useEffect, useState } from "react";
import {
  getOrganizationReport, listOrganizationAudit, listOrganizationEffectiveAccess,
  type DelegatedOrganization, type OrganizationAuditEvent, type OrganizationReport,
} from "../../api/organizations";
import type { AccessAuditRow } from "../../api/accessAudit";
import type { PaginatedResponse } from "../../api/types";
import PaginationControls from "../../components/PaginationControls";
import { SettingsSection } from "../../components/settings/SettingsLayout";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import UiSelect from "../../components/ui/UiSelect";
import { extractApiError } from "../../utils/apiError";
import { formatBytes } from "../../utils/format";
import { useAccessAuditI18n } from "../admin/accessAuditMessage";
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

export default function OrganizationAudit({ organization, revision }: { organization: DelegatedOrganization; revision: number }) {
  const { text } = useAdminI18n();
  const [section, setSection] = useState<"audit" | "access" | null>("audit");
  return (
    <SettingsSection title={text("Audit trail")} presentation="compact">
      <div className="space-y-3">
        <div className="flex flex-wrap gap-2">
          <UiButton variant="secondary" aria-pressed={section === "audit"}
            onClick={() => setSection(section === "audit" ? null : "audit")}>{text("Activity")}</UiButton>
          <UiButton variant="secondary" aria-pressed={section === "access"}
            onClick={() => setSection(section === "access" ? null : "access")}>{text("Effective access audit")}</UiButton>
        </div>
        {section === "audit" && <AuditEvents organization={organization} revision={revision} />}
        {section === "access" && <EffectiveAccess id={organization.id} revision={revision} />}
      </div>
    </SettingsSection>
  );
}

function AuditEvents({ organization, revision }: { organization: DelegatedOrganization; revision: number }) {
  const { text, intlLocale } = useAdminI18n();
  const [events, setEvents] = useState<OrganizationAuditEvent[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [allocationId, setAllocationId] = useState(0);
  const [outcome, setOutcome] = useState("");
  const [cursor, setCursor] = useState<number>();
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const abort = new AbortController();
    const params = { allocation_id: allocationId || undefined, outcome: outcome || undefined, cursor };
    void listOrganizationAudit(organization.id, params, abort.signal).then((rows) => {
      if (!abort.signal.aborted) setEvents(rows);
    }).catch((cause) => {
      if (!abort.signal.aborted) setError(extractApiError(cause, text("Unable to load audit logs")));
    });
    return () => abort.abort();
  }, [allocationId, cursor, organization.id, outcome, revision, retry, text]);
  const refresh = () => {
    setEvents(null);
    setError(null);
    setRetry((value) => value + 1);
  };
  const date = new Intl.DateTimeFormat(intlLocale, { dateStyle: "medium", timeStyle: "short" });
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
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
      </div>
      {error ? <UiInlineMessage tone="error">{error}{" "}
        <UiButton variant="secondary" onClick={refresh}>{text("Retry")}</UiButton>
      </UiInlineMessage> : events === null ? <p role="status">{text("Loading…")}</p> : (
        <>
          {!events.length && <p>{text("No audit events")}</p>}
          <ul className="space-y-2 break-words">
            {events.map((event) => (
              <li key={event.id}>
                {/* Audit action identifiers stay raw like the provider Audit trail page. */}
                <strong>{event.action} · {event.previous_state ? `${text(event.previous_state)} → ` : ""}
                  {text(event.outcome ?? event.status)}</strong>
                <p>{date.format(new Date(event.created_at))} · {text(event.actor_kind)}
                  {event.actor_id !== null ? ` #${event.actor_id}` : ""}</p>
                <p>{[event.allocation_id != null ? `${text("Allocation")} #${event.allocation_id}` : null,
                  event.resource_id != null ? `${text(event.resource_kind === "account" ? "RGW Account" : "RGW User")} #${event.resource_id}` : null,
                  event.principal_id != null ? `${text(event.principal_kind === "group" ? "UI Group" : "UI User")} #${event.principal_id}` : null,
                  event.operation_id].filter(Boolean).join(" · ")}</p>
                {(event.previous_bytes !== null || event.target_bytes !== null) && <p>
                  {formatBytes(event.previous_bytes, intlLocale)} → {formatBytes(event.target_bytes, intlLocale)}
                </p>}
              </li>
            ))}
          </ul>
          <div className="flex flex-wrap gap-2">
            {cursor && <UiButton variant="secondary" onClick={() => {
              setCursor(undefined);
              refresh();
            }}>{text("Latest")}</UiButton>}
            {events.length === 25 && <UiButton variant="secondary" onClick={() => {
              setCursor(events[events.length - 1].id);
              refresh();
            }}>{text("Older events")}</UiButton>}
          </div>
        </>
      )}
    </div>
  );
}

function EffectiveAccess({ id, revision }: { id: number; revision: number }) {
  // Distinct binding names keep the shared Admin i18n scan unambiguous.
  const { text: accessText, rightLabel } = useAccessAuditI18n();
  const { text: common } = useAdminI18n();
  const [page, setPage] = useState(1);
  const [result, setResult] = useState<PaginatedResponse<AccessAuditRow> | null>(null);
  const [error, setError] = useState(false);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const abort = new AbortController();
    void listOrganizationEffectiveAccess(id, page, abort.signal).then((rows) => {
      if (!abort.signal.aborted) setResult(rows);
    }).catch(() => { if (!abort.signal.aborted) setError(true); });
    return () => abort.abort();
  }, [id, page, retry, revision]);
  if (error) return <UiInlineMessage tone="error">{accessText("loadAccessError")}{" "}
    <UiButton variant="secondary" onClick={() => {
      setError(false);
      setRetry((value) => value + 1);
    }}>{common("Retry")}</UiButton>
  </UiInlineMessage>;
  if (result === null) return <p role="status">{accessText("loadingAccess")}</p>;
  return (
    <div className="space-y-3">
      {!result.items.length && <p>{accessText("noGrantedRights")}</p>}
      <ul className="space-y-2">
        {result.items.map((row) => <li key={row.key}>
          <strong>{row.principal.full_name || row.principal.email} · {row.target.name}</strong>
          <ul>
            {row.rights.map((right) => <li key={right.code}>
              {rightLabel(right.code)} · {right.sources.map((source) => source.group_name ?? accessText(
                source.kind === "group" ? "uiGroup" : source.kind === "resource" ? "resource" : "direct",
              )).join(", ")}{right.blocked_reason ? ` · ${accessText("disabledMode")}` : ""}
            </li>)}
          </ul>
        </li>)}
      </ul>
      {result.total > result.page_size && <PaginationControls page={result.page} pageSize={result.page_size}
        total={result.total} onPageChange={(next) => {
          setResult(null);
          setPage(next);
        }} />}
    </div>
  );
}

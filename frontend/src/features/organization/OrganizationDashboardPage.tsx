/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useCallback, useState, type ReactNode } from "react";
import type { OrganizationAuditEvent, OrganizationGroup, OrganizationMember, OrganizationReport } from "../../api/organizations";
import {
  downloadOrganizationReport, listDelegatedOrganizationGroups, listDelegatedOrganizationMembers,
} from "../../api/organizations";
import PageEmptyState from "../../components/PageEmptyState";
import PageHeader from "../../components/PageHeader";
import {
  WorkspaceDashboardAction,
  WorkspaceDashboardActionLink,
  WorkspaceDashboardCard,
  WorkspaceDashboardEmptyState,
  WorkspaceDashboardIconBubble as IconBubble,
  WorkspaceDashboardKpiRow as KpiRow,
  WorkspaceDashboardLinkRow,
  WorkspaceDashboardProgressBar as ProgressBar,
  WorkspaceDashboardRowLink,
  type WorkspaceDashboardMetric,
  type WorkspaceDashboardTone,
} from "../../components/WorkspaceDashboardKit";
import UiBadge from "../../components/ui/UiBadge";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import UiInput from "../../components/ui/UiInput";
import { cx, uiMutedTextClass } from "../../components/ui/styles";
import { formatLocalDateTime } from "../../utils/dateTime";
import { triggerBlobDownload } from "../../utils/download";
import { formatBytes, formatNumber, formatPercentage } from "../../utils/format";
import { extractApiError } from "../../utils/apiError";
import { clampedPercentageOf } from "../../utils/numbers";
import { compareQuotaBytes, sumQuotaBytes } from "../../utils/quotaUnits";
import { organizationPagePath } from "../../navigation/workspacePages";
import { usageStateLabel } from "../admin/OrganizationFields";
import { useAdminI18n } from "../admin/adminI18n";
import {
  BucketCollectionIcon,
  BucketIcon,
  FileIcon,
  GroupIcon,
  HistoryIcon,
  OpenIcon,
  RefreshIcon,
  UserIcon,
} from "../browser/browserIcons";
import usePaginatedOptions, { type PaginatedOptionsQuery } from "../../hooks/usePaginatedOptions";
import { useOrganizationPageBreadcrumbs } from "./organizationBreadcrumbs";
import { useOrganizationInventoryRefresh, useOrganizationWorkspace } from "./OrganizationContext";
import { useOrganizationAuditEvents, useOrganizationReport } from "./OrganizationReporting";
import {
  buildOrganizationAllocationRows,
  buildOrganizationGroupRows,
  buildOrganizationMemberRows,
  buildOrganizationResourceRows,
  formatOrganizationDashboardRelativeTime,
  type OrganizationAllocationRow,
  type OrganizationGroupRow,
  type OrganizationMemberRow,
  type OrganizationResourceRow,
} from "./organizationDashboardModel";

type DashboardText = (message: string, values?: Record<string, string | number>) => string;

type QuickLink = {
  label: string;
  detail: string;
  to: string;
  tone: WorkspaceDashboardTone;
  icon: ReactNode;
};

function auditOutcomeTone(status: OrganizationAuditEvent["status"]) {
  if (status === "success") return "success" as const;
  if (status === "failure") return "danger" as const;
  return "warning" as const;
}

function auditActivityTone(status: OrganizationAuditEvent["status"]): WorkspaceDashboardTone {
  if (status === "success") return "emerald";
  if (status === "failure") return "amber";
  return "violet";
}

/** Audit action identifiers stay raw like the provider Audit trail page. */
function auditEventDetail(event: OrganizationAuditEvent, text: DashboardText): string {
  const actor = `${text(event.actor_kind)}${event.actor_id !== null ? ` #${event.actor_id}` : ""}`;
  const references = [
    event.allocation_id !== null ? `${text("Allocation")} #${event.allocation_id}` : null,
    event.resource_id !== null
      ? `${text(event.resource_kind === "account" ? "RGW Account" : "RGW User")} #${event.resource_id}`
      : null,
    event.principal_id !== null
      ? `${text(event.principal_kind === "group" ? "UI Group" : "UI User")} #${event.principal_id}`
      : null,
    event.operation_id,
  ].filter((part): part is string => part !== null);
  return references.length ? `${actor} · ${references.join(" · ")}` : actor;
}

function AllocationMetric({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <span className={cx("ui-dashboard-note", uiMutedTextClass)}>
      <span>{label}</span>: <span className="ui-dashboard-label">{value}</span>
      {hint != null && (
        <>
          {" · "}
          <span className="ui-dashboard-label">{hint}</span>
        </>
      )}
    </span>
  );
}

function StorageAllocationsCard({ rows, storagePath }: { rows: OrganizationAllocationRow[]; storagePath: string }) {
  const { text, intlLocale } = useAdminI18n();
  return (
    <WorkspaceDashboardCard
      wrapHeading
      title={text("Storage allocations")}
      action={(
        <WorkspaceDashboardActionLink to={storagePath}>
          {text("View all")}
          <OpenIcon className="h-3.5 w-3.5" />
        </WorkspaceDashboardActionLink>
      )}
    >
      <div className="space-y-3">
        {rows.map((row) => (
          <div
            key={row.id}
            data-testid={`organization-allocation-${row.id}`}
            className="space-y-1.5 border-t border-[color:var(--ui-border-soft)] pt-2.5 first:border-t-0 first:pt-0"
          >
            <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-3 gap-y-1">
              <div className="flex min-w-0 items-center gap-2">
                <IconBubble tone="emerald" className="h-6 w-6 rounded-md">
                  <BucketIcon className="h-3.5 w-3.5" />
                </IconBubble>
                <span className="ui-dashboard-label">{row.name}</span>
              </div>
              <AllocationMetric label={text("Capacity")} value={formatBytes(row.capacityBytes, intlLocale)} />
            </div>
            <div className="space-y-1 pl-8">
              <AllocationMetric label={text("Assigned")} value={formatBytes(row.assignedBytes, intlLocale)} />
              <ProgressBar
                value={row.assignedPercent}
                tone="emerald"
                className="h-1.5"
                ariaLabel={`${row.name} — ${text("Assigned")}`}
              />
              <div className="flex flex-wrap gap-x-4 gap-y-0.5">
                <AllocationMetric label={text("Reserved")} value={formatBytes(row.reservedBytes, intlLocale)} />
                <AllocationMetric
                  label={text("Available")}
                  value={row.availableBytes == null ? text("Unavailable") : formatBytes(row.availableBytes, intlLocale)}
                />
                {row.usage != null && (
                  <AllocationMetric
                    label={text("Usage")}
                    value={row.usage.used_bytes != null ? formatBytes(row.usage.used_bytes, intlLocale) : text("Unavailable")}
                    hint={text(usageStateLabel[row.usage.state])}
                  />
                )}
              </div>
              {row.reconciliationRequired && (
                <UiInlineMessage tone="warning">{text("Reconciliation required")}</UiInlineMessage>
              )}
              {compareQuotaBytes(row.reservedBytes, "0") > 0 && (
                <UiInlineMessage tone="warning">
                  {text("Pending operations")}: {formatBytes(row.reservedBytes, intlLocale)}
                </UiInlineMessage>
              )}
            </div>
          </div>
        ))}
      </div>
    </WorkspaceDashboardCard>
  );
}

function OrganizationReportCard({ id, report, month, onMonth }: {
  id: number;
  report: OrganizationReport;
  month: string;
  onMonth: (month: string) => void;
}) {
  const { text, intlLocale } = useAdminI18n();
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);
  const date = new Intl.DateTimeFormat(intlLocale, { dateStyle: "medium", timeStyle: "short" });
  const usage = report.usage;
  const currency = report.currency && new Intl.NumberFormat(intlLocale, { style: "currency", currency: report.currency });
  const rows: Array<{ label: string; value: string }> = [
    { label: text("Usage"), value: usage.used_bytes != null ? formatBytes(usage.used_bytes, intlLocale) : text("Unavailable") },
    { label: text("Resources with usage"), value: `${usage.observed_resources} / ${usage.total_resources}` },
    { label: text("Resources with recent usage"), value: `${usage.fresh_resources} / ${usage.total_resources}` },
    { label: text("Oldest sample"), value: usage.oldest_sample_at ? date.format(new Date(usage.oldest_sample_at)) : "-" },
    ...(report.cost_enabled ? [{
      label: text("Estimated cost"),
      value: currency && report.estimated_cost != null ? currency.format(report.estimated_cost) : text("Unavailable"),
    }] : []),
  ];
  return (
    <WorkspaceDashboardCard wrapHeading title={text("Organization report")}>
      <div className="space-y-3">
        <dl className="grid gap-1.5">
          {rows.map((row) => (
            <div key={row.label} className="flex items-baseline justify-between gap-3">
              <dt className={cx("min-w-0 ui-dashboard-note", uiMutedTextClass)}>{row.label}</dt>
              <dd className="ui-dashboard-label min-w-0 text-right">{row.value}</dd>
            </div>
          ))}
        </dl>
        {report.cost_enabled && report.allocations.some((row) =>
          row.cost_storage_resource_days < row.cost_expected_resource_days ||
          row.cost_traffic_resource_days < row.cost_expected_resource_days
        ) && <UiInlineMessage tone="warning">{text("Cost coverage is incomplete")}</UiInlineMessage>}
        <div className="flex flex-wrap items-end gap-2">
          {report.cost_enabled && (
            <UiInput
              label={text("Cost month")}
              type="month"
              value={month || report.month}
              onChange={(event) => onMonth(event.target.value)}
            />
          )}
          <UiButton
            variant="secondary"
            disabled={downloading}
            onClick={() => {
              setDownloading(true);
              setDownloadError(null);
              void downloadOrganizationReport(id, month).then((data) => triggerBlobDownload("organization-report.csv", data))
                .catch((cause) => setDownloadError(extractApiError(cause, text("Could not export organization report"))))
                .finally(() => setDownloading(false));
            }}
          >
            {text("Export CSV")}
          </UiButton>
        </div>
        {downloadError && <UiInlineMessage tone="error">{downloadError}</UiInlineMessage>}
      </div>
    </WorkspaceDashboardCard>
  );
}

function MembersCard({ rows, membersPath }: {
  rows: OrganizationMemberRow[];
  membersPath: string;
}) {
  const { text } = useAdminI18n();
  return (
    <WorkspaceDashboardCard
      wrapHeading
      title={text("Members")}
      action={<WorkspaceDashboardActionLink to={membersPath}>{text("View all")}</WorkspaceDashboardActionLink>}
    >
      {rows.length === 0 ? (
        <WorkspaceDashboardEmptyState>{text("No members")}</WorkspaceDashboardEmptyState>
      ) : (
        <div className="space-y-1">
          {rows.map((member) => (
            <div key={member.id} className="flex min-w-0 items-center justify-between gap-2 py-1">
              <div className="flex min-w-0 items-center gap-2.5">
                <IconBubble tone="violet" className="h-7 w-7 rounded-md">
                  <UserIcon className="h-4 w-4" />
                </IconBubble>
                <span className="ui-dashboard-label">{member.name}</span>
              </div>
              <UiBadge tone={member.isActive ? "success" : "neutral"} className="ui-dashboard-badge">
                {text(member.isActive ? "Active" : "Inactive")}
              </UiBadge>
            </div>
          ))}
        </div>
      )}
    </WorkspaceDashboardCard>
  );
}

function GroupsCard({ rows, groupsPath }: {
  rows: OrganizationGroupRow[];
  groupsPath: string;
}) {
  const { text } = useAdminI18n();
  return (
    <WorkspaceDashboardCard
      wrapHeading
      title={text("Groups")}
      action={<WorkspaceDashboardActionLink to={groupsPath}>{text("View all")}</WorkspaceDashboardActionLink>}
    >
      {rows.length === 0 ? (
        <WorkspaceDashboardEmptyState>{text("No groups")}</WorkspaceDashboardEmptyState>
      ) : (
        <div className="space-y-1">
          {rows.map((group) => (
            <div key={group.id} className="flex min-w-0 items-center justify-between gap-2 py-1">
              <div className="flex min-w-0 items-center gap-2.5">
                <IconBubble tone="indigo" className="h-7 w-7 rounded-md">
                  <GroupIcon className="h-4 w-4" />
                </IconBubble>
                <span className="ui-dashboard-label">{group.name}</span>
              </div>
              <span className={cx("shrink-0 ui-dashboard-note", uiMutedTextClass)}>
                {text(group.memberCount === 1 ? "{count} member" : "{count} members", { count: group.memberCount })}
              </span>
            </div>
          ))}
        </div>
      )}
    </WorkspaceDashboardCard>
  );
}

function NativeResourcesCard({ rows, accountsPath, usersPath }: {
  rows: OrganizationResourceRow[];
  accountsPath: string;
  usersPath: string;
}) {
  const { text, intlLocale } = useAdminI18n();
  return (
    <WorkspaceDashboardCard wrapHeading title={text("Native resources")}>
      {rows.length === 0 ? (
        <WorkspaceDashboardEmptyState>{text("No resources")}</WorkspaceDashboardEmptyState>
      ) : (
        <div className="space-y-1">
          {rows.map(({ resource, allocationName }) => {
            const isAccount = resource.kind === "account";
            return (
              <WorkspaceDashboardRowLink
                key={`${resource.kind}:${resource.id}`}
                to={isAccount ? accountsPath : usersPath}
                className="flex min-w-0 items-center justify-between gap-2"
              >
                <div className="flex min-w-0 items-center gap-2.5">
                  <IconBubble tone={isAccount ? "blue" : "amber"} className="h-7 w-7 rounded-md">
                    {isAccount ? <FileIcon className="h-4 w-4" /> : <UserIcon className="h-4 w-4" />}
                  </IconBubble>
                  <span className="min-w-0">
                    <span className="block ui-dashboard-label">{resource.name}</span>
                    <span className={cx("block ui-dashboard-note", uiMutedTextClass)}>
                      {text(isAccount ? "RGW Account" : "RGW User")} · {allocationName}
                    </span>
                  </span>
                </div>
                <span className="shrink-0 ui-dashboard-label">{formatBytes(resource.quota_bytes, intlLocale)}</span>
              </WorkspaceDashboardRowLink>
            );
          })}
        </div>
      )}
    </WorkspaceDashboardCard>
  );
}

function RecentActivityCard({ events, error, onRetry, activityPath }: {
  events: OrganizationAuditEvent[] | null;
  error: string | null;
  onRetry: () => void;
  activityPath: string;
}) {
  const { text } = useAdminI18n();
  return (
    <WorkspaceDashboardCard
      wrapHeading
      title={text("Recent activity")}
      action={<WorkspaceDashboardActionLink to={activityPath}>{text("View all")}</WorkspaceDashboardActionLink>}
    >
      {error != null ? (
        <UiInlineMessage tone="error">
          {error}{" "}
          <UiButton variant="secondary" onClick={onRetry}>{text("Retry")}</UiButton>
        </UiInlineMessage>
      ) : events === null ? (
        <WorkspaceDashboardEmptyState>{text("Loading…")}</WorkspaceDashboardEmptyState>
      ) : events.length === 0 ? (
        <WorkspaceDashboardEmptyState>{text("No recent activity")}</WorkspaceDashboardEmptyState>
      ) : (
        <div className="space-y-2">
          {events.map((event) => (
            <div key={event.id} className="ui-dashboard-activity-row">
              <div className="flex min-w-0 items-start gap-2.5">
                <IconBubble tone={auditActivityTone(event.status)} className="h-7 w-7 rounded-md">
                  <HistoryIcon className="h-4 w-4" />
                </IconBubble>
                <div className="min-w-0">
                  <p className="ui-dashboard-label [overflow-wrap:anywhere]">{event.action}</p>
                  <p className={cx("mt-0.5 ui-dashboard-note", uiMutedTextClass)}>{auditEventDetail(event, text)}</p>
                </div>
              </div>
              <div className="flex shrink-0 items-center gap-2">
                <UiBadge tone={auditOutcomeTone(event.status)} className="ui-dashboard-badge">
                  {text(event.outcome ?? event.status)}
                </UiBadge>
                <span className={cx("ui-caption", uiMutedTextClass)}>
                  {formatOrganizationDashboardRelativeTime(event.created_at, text)}
                </span>
              </div>
            </div>
          ))}
        </div>
      )}
    </WorkspaceDashboardCard>
  );
}

function QuickLinksCard({ links }: { links: QuickLink[] }) {
  const { text } = useAdminI18n();
  return (
    <WorkspaceDashboardCard wrapHeading title={text("Quick links")}>
      <div className="grid gap-2">
        {links.map((link) => (
          <WorkspaceDashboardLinkRow key={link.label} to={link.to}>
            <span className="flex min-w-0 items-center gap-2.5">
              <IconBubble tone={link.tone} className="h-7 w-7 rounded-md">
                {link.icon}
              </IconBubble>
              <span className="min-w-0">
                <span className="block ui-dashboard-label">{link.label}</span>
                <span className={cx("block ui-dashboard-note", uiMutedTextClass)}>{link.detail}</span>
              </span>
            </span>
            <OpenIcon className="h-3.5 w-3.5 shrink-0" />
          </WorkspaceDashboardLinkRow>
        ))}
      </div>
    </WorkspaceDashboardCard>
  );
}

/**
 * Workspace home page: KPI overview, per-allocation capacity state with honest
 * usage coverage, reconciliation and pending-operation warnings, the
 * organization report, and shortcuts to the delegated management pages.
 * Mutations stay on the Storage page.
 */
export default function OrganizationDashboardPage() {
  const { text, intlLocale } = useAdminI18n();
  const { organization, revision, refreshDetail } = useOrganizationWorkspace();
  const breadcrumbs = useOrganizationPageBreadcrumbs();
  const [month, setMonth] = useState("");
  const { report, error: reportError } = useOrganizationReport(organization?.id ?? 0, month, revision);
  const { events: auditEvents, error: auditError, reload: reloadAudit } = useOrganizationAuditEvents(organization?.id ?? 0, revision);
  // The detail carries aggregate counts; the preview cards page the two
  // inventories themselves, top five by display name.
  const dashboardOrganizationId = organization?.id ?? 0;
  const loadTopMembers = useCallback(
    (query: PaginatedOptionsQuery) => listDelegatedOrganizationMembers(dashboardOrganizationId, { ...query, sort_by: "name" }),
    [dashboardOrganizationId],
  );
  const topMembers = usePaginatedOptions<OrganizationMember>(loadTopMembers, {
    enabled: organization !== null, initialPageSize: 5,
  });
  useOrganizationInventoryRefresh(revision, topMembers.refresh);
  const loadTopGroups = useCallback(
    (query: PaginatedOptionsQuery) => listDelegatedOrganizationGroups(dashboardOrganizationId, query),
    [dashboardOrganizationId],
  );
  const topGroups = usePaginatedOptions<OrganizationGroup>(loadTopGroups, {
    enabled: organization !== null, initialPageSize: 5,
  });
  useOrganizationInventoryRefresh(revision, topGroups.refresh);
  if (!organization) return null;
  const organizationId = organization.id;
  const allocationRows = buildOrganizationAllocationRows(organization.allocations, report?.allocations);
  const usage = report?.usage ?? null;
  // Allocation totals add up exactly as decimal strings; only the display
  // percentages and byte formatting convert to an approximate number.
  const totalCapacityBytes = sumQuotaBytes(organization.allocations.map((allocation) => allocation.capacity_bytes));
  const totalAssignedBytes = sumQuotaBytes(organization.allocations.map((allocation) => allocation.assigned_bytes));
  const resources = organization.allocations.flatMap((allocation) => allocation.resources);
  const accountCount = resources.filter((resource) => resource.kind === "account").length;
  const s3UserCount = resources.length - accountCount;
  const membershipCount = organization.membership_count;
  const assignedPercent = clampedPercentageOf(Number(totalAssignedBytes), Number(totalCapacityBytes));
  const usedPercent = usage == null || usage.used_bytes == null
    ? null
    : clampedPercentageOf(Number(usage.used_bytes), Number(totalCapacityBytes));

  const metrics: WorkspaceDashboardMetric[] = [
    {
      label: text("Storage used"),
      value: usage == null
        ? (reportError != null ? text("Unavailable") : text("Loading…"))
        : usage.used_bytes != null ? formatBytes(usage.used_bytes, intlLocale) : text("Unavailable"),
      detail: usage == null
        ? ""
        : usage.used_bytes != null && usedPercent != null
          ? `${text(usageStateLabel[usage.state])} · ${formatPercentage(usedPercent)} ${text("of")} ${formatBytes(totalCapacityBytes, intlLocale)}`
          : text(usageStateLabel[usage.state]),
      progress: usedPercent,
      progressLabel: text("Storage usage"),
      tone: "blue",
      icon: <BucketIcon className="h-7 w-7" />,
      to: organizationPagePath(organizationId, "allocations"),
    },
    {
      label: text("Assigned"),
      value: formatBytes(totalAssignedBytes, intlLocale),
      detail: assignedPercent == null ? "" : `${formatPercentage(assignedPercent)} ${text("of")} ${formatBytes(totalCapacityBytes, intlLocale)}`,
      progress: assignedPercent,
      progressLabel: text("Assigned"),
      tone: "indigo",
      icon: <BucketCollectionIcon className="h-7 w-7" />,
      to: organizationPagePath(organizationId, "allocations"),
    },
    {
      label: text("Resources"),
      value: formatNumber(resources.length, intlLocale),
      detail: [
        accountCount === 1
          ? text("{count} RGW account", { count: accountCount })
          : text("{count} RGW accounts", { count: accountCount }),
        s3UserCount === 1
          ? text("{count} RGW user", { count: s3UserCount })
          : text("{count} RGW users", { count: s3UserCount }),
      ].join(" · "),
      tone: "amber",
      icon: <FileIcon className="h-7 w-7" />,
      to: organizationPagePath(organizationId, "accounts"),
    },
    {
      label: text("Members"),
      value: formatNumber(organization.user_count, intlLocale),
      detail: text("{count} active", { count: organization.active_user_count }),
      tone: "violet",
      icon: <UserIcon className="h-7 w-7" />,
      to: organizationPagePath(organizationId, "members"),
    },
    {
      label: text("Groups"),
      value: formatNumber(organization.group_count, intlLocale),
      detail: text(membershipCount === 1 ? "{count} membership" : "{count} memberships", { count: membershipCount }),
      tone: "emerald",
      icon: <GroupIcon className="h-7 w-7" />,
      to: organizationPagePath(organizationId, "groups"),
    },
  ];

  const quickLinks: QuickLink[] = [
    {
      label: text("Allocations"),
      detail: text("See allocation capacity and usage"),
      to: organizationPagePath(organizationId, "allocations"),
      tone: "emerald",
      icon: <BucketCollectionIcon className="h-4 w-4" />,
    },
    {
      label: text("Members"),
      detail: text("See organization members"),
      to: organizationPagePath(organizationId, "members"),
      tone: "violet",
      icon: <UserIcon className="h-4 w-4" />,
    },
    {
      label: text("Groups"),
      detail: text("See organization groups"),
      to: organizationPagePath(organizationId, "groups"),
      tone: "indigo",
      icon: <GroupIcon className="h-4 w-4" />,
    },
    {
      label: text("RGW Accounts"),
      detail: text("List RGW accounts"),
      to: organizationPagePath(organizationId, "accounts"),
      tone: "blue",
      icon: <FileIcon className="h-4 w-4" />,
    },
    {
      label: text("RGW Users"),
      detail: text("List RGW users"),
      to: organizationPagePath(organizationId, "users"),
      tone: "amber",
      icon: <UserIcon className="h-4 w-4" />,
    },
    {
      label: text("Activity"),
      detail: text("Inspect organization activity"),
      to: organizationPagePath(organizationId, "activity"),
      tone: "violet",
      icon: <HistoryIcon className="h-4 w-4" />,
    },
  ];

  const header = (
    <PageHeader
      title={organization.name}
      description={organization.description ?? undefined}
      breadcrumbs={breadcrumbs("dashboard")}
      keepActionsInlineOnMobile
      rightContent={(
        <div className="flex items-center gap-3">
          {report != null && (
            <span className={cx("hidden ui-caption sm:inline", uiMutedTextClass)}>
              {text("Updated")} {formatLocalDateTime(report.generated_at, intlLocale)}
            </span>
          )}
          <WorkspaceDashboardAction
            variant="secondary"
            type="button"
            onClick={refreshDetail}
            aria-label={text("Refresh")}
            title={text("Refresh")}
            className="ui-dashboard-action-icon"
          >
            <RefreshIcon className="h-4 w-4" />
          </WorkspaceDashboardAction>
        </div>
      )}
    />
  );

  const reportErrorBanner = reportError != null && (
    <UiInlineMessage tone="error">
      {text("Could not load organization report")}{" "}
      <UiButton variant="secondary" onClick={refreshDetail}>{text("Retry")}</UiButton>
    </UiInlineMessage>
  );

  if (!organization.allocations.length) {
    return (
      <div className="ui-dashboard-compact" data-testid="organization-dashboard">
        {header}
        {reportErrorBanner}
        <PageEmptyState
          eyebrow={text("Start here")}
          title={text("No storage allocations")}
          description={text("Storage allocations are managed by the platform provider.")}
          primaryAction={{ label: text("Open allocations"), to: organizationPagePath(organizationId, "allocations") }}
        />
        {report != null && <OrganizationReportCard id={organizationId} report={report} month={month} onMonth={setMonth} />}
      </div>
    );
  }

  return (
    <div className="ui-dashboard-compact" data-testid="organization-dashboard">
      {header}
      {reportErrorBanner}
      <KpiRow metrics={metrics} columns={5} />
      <div className="grid ui-dashboard-equal-row gap-3 lg:grid-cols-2 xl:grid-cols-12">
        <div className="ui-dashboard-equal-cell xl:col-span-7">
          <StorageAllocationsCard rows={allocationRows} storagePath={organizationPagePath(organizationId, "allocations")} />
        </div>
        <div className="ui-dashboard-equal-cell xl:col-span-5">
          {report != null ? (
            <OrganizationReportCard id={organizationId} report={report} month={month} onMonth={setMonth} />
          ) : reportError == null ? (
            <WorkspaceDashboardCard wrapHeading title={text("Organization report")}>
              <WorkspaceDashboardEmptyState>{text("Loading…")}</WorkspaceDashboardEmptyState>
            </WorkspaceDashboardCard>
          ) : null}
        </div>
      </div>
      <div className="grid ui-dashboard-equal-row gap-3 lg:grid-cols-2 2xl:grid-cols-3">
        <MembersCard
          rows={buildOrganizationMemberRows(topMembers.items)}
          membersPath={organizationPagePath(organizationId, "members")}
        />
        <GroupsCard
          rows={buildOrganizationGroupRows(topGroups.items)}
          groupsPath={organizationPagePath(organizationId, "groups")}
        />
        <NativeResourcesCard
          rows={buildOrganizationResourceRows(organization)}
          accountsPath={organizationPagePath(organizationId, "accounts")}
          usersPath={organizationPagePath(organizationId, "users")}
        />
      </div>
      <div className="grid ui-dashboard-equal-row gap-3 lg:grid-cols-2">
        <RecentActivityCard
          events={auditEvents}
          error={auditError}
          onRetry={reloadAudit}
          activityPath={organizationPagePath(organizationId, "activity")}
        />
        <QuickLinksCard links={quickLinks} />
      </div>
    </div>
  );
}
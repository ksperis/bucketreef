/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { ReactNode } from "react";
import type { OrganizationUsage, StorageAllocation } from "../../api/organizations";
import InlineSummary from "../../components/InlineSummary";
import { SettingsSection } from "../../components/settings/SettingsLayout";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import { formatBytes } from "../../utils/format";
import { useAdminI18n } from "../admin/adminI18n";
import { usageStateLabel } from "../admin/OrganizationFields";

type Props = {
  allocation: StorageAllocation;
  /** Omit the metric in Admin; pass null when reporting has no reading. */
  usage?: OrganizationUsage | null;
  children?: ReactNode;
};

export default function OrganizationAllocationSummary({ allocation, usage, children }: Props) {
  const { text, intlLocale } = useAdminI18n();
  return (
    <SettingsSection presentation="compact" title={allocation.storage_endpoint_name}>
      <div className="space-y-4">
        <InlineSummary items={[
          { label: text("Capacity"), value: formatBytes(allocation.capacity_bytes, intlLocale) },
          { label: text("Assigned"), value: formatBytes(allocation.assigned_bytes, intlLocale) },
          ...(usage !== undefined ? [{
            label: text("Usage"),
            value: usage?.used_bytes != null ? formatBytes(usage.used_bytes, intlLocale) : text("Unavailable"),
            hint: usage ? text(usageStateLabel[usage.state]) : undefined,
          }] : []),
          { label: text("Reserved"), value: formatBytes(allocation.reserved_bytes, intlLocale) },
          {
            label: text("Available"),
            value: allocation.reconciliation_required ? null : formatBytes(allocation.available_bytes, intlLocale),
          },
        ]} />
        {allocation.reconciliation_required && <UiInlineMessage tone="warning">{text("Reconciliation required")}</UiInlineMessage>}
        {!!allocation.resources.length && <ul className="space-y-2">
          {allocation.resources.map((resource) => (
            <li key={`${resource.kind}:${resource.id}`}>{resource.name} · {formatBytes(resource.quota_bytes, intlLocale)}</li>
          ))}
        </ul>}
        {children}
      </div>
    </SettingsSection>
  );
}

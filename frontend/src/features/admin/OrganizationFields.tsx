/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { PaginatedResponse } from "../../api/types";
import type { OrganizationPrincipal, OrganizationUsage, StorageAllocation } from "../../api/organizations";
import PaginationControls from "../../components/PaginationControls";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import UiInput from "../../components/ui/UiInput";
import UiSelect from "../../components/ui/UiSelect";
import usePaginatedOptions, { type PaginatedOptionsQuery } from "../../hooks/usePaginatedOptions";
import { QUOTA_SIZE_UNITS, compareQuotaBytes, sumQuotaBytes, type QuotaSizeUnit } from "../../utils/quotaUnits";
import { useAdminI18n } from "./adminI18n";

export type OrganizationAction = (mutation: () => Promise<unknown>, onError?: (error: string) => void) => Promise<void>;

/** Honest usage-coverage wording shared by the admin and delegated surfaces. */
export const usageStateLabel: Record<OrganizationUsage["state"], string> = {
  empty: "No resources",
  missing: "No usage samples",
  partial: "Partial coverage",
  stale: "Stale usage",
  fresh: "Recent usage",
};

/** Free bytes remain assignable while the allocation reconciles and holds capacity. */
export function allocationHasQuotaHeadroom(
  allocation: Pick<StorageAllocation, "available_bytes" | "reconciliation_required">,
): boolean {
  return !allocation.reconciliation_required && compareQuotaBytes(allocation.available_bytes, "0") > 0;
}

/**
 * Quota changes stay positive and within the allocation headroom: a decrease
 * is always allowed, an increase only while the allocation still has free
 * bytes (the backend rejects zero quotas). Comparisons stay exact on the
 * decimal byte strings the API carries.
 */
export function canSetAllocationQuota(
  allocation: Pick<StorageAllocation, "available_bytes" | "reconciliation_required">,
  currentQuotaBytes: string,
  nextQuotaBytes: string | null,
): boolean {
  if (nextQuotaBytes === null || compareQuotaBytes(nextQuotaBytes, "0") <= 0) return false;
  const ceiling = allocationHasQuotaHeadroom(allocation)
    ? sumQuotaBytes([currentQuotaBytes, allocation.available_bytes])
    : currentQuotaBytes;
  return compareQuotaBytes(nextQuotaBytes, ceiling) <= 0;
}

export function OrganizationQuotaInput({ label, value, unit, onValue, onUnit }: {
  label: string;
  value: string;
  unit: QuotaSizeUnit;
  onValue: (value: string) => void;
  onUnit: (unit: QuotaSizeUnit) => void;
}) {
  const { text } = useAdminI18n();
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_6rem] items-end gap-2">
      <UiInput label={label} type="number" min="0" step="any" value={value}
        onChange={(event) => onValue(event.target.value)} />
      <UiSelect label={text("Unit")} value={unit} onChange={(event) => onUnit(event.target.value as QuotaSizeUnit)}>
        {QUOTA_SIZE_UNITS.map((size) => <option key={size} value={size}>{size}</option>)}
      </UiSelect>
    </div>
  );
}

export function OrganizationInventoryPicker({ label, load, selected, onSelect }: {
  label: string;
  load: (query: PaginatedOptionsQuery) => Promise<PaginatedResponse<OrganizationPrincipal>>;
  selected: number;
  onSelect: (id: number) => void;
}) {
  const { text } = useAdminI18n();
  const catalog = usePaginatedOptions(load);
  return (
    <div className="space-y-2">
      <UiInput label={text("Search")} value={catalog.search} onChange={(event) => catalog.setSearch(event.target.value)} />
      <UiSelect label={label} value={selected} onChange={(event) => onSelect(Number(event.target.value))}>
        <option value={0}>{catalog.loading ? text("Loading…") : text("Select")}</option>
        {catalog.items.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
      </UiSelect>
      {catalog.error && <UiInlineMessage tone="error">{catalog.error}</UiInlineMessage>}
      {catalog.total > catalog.pageSize && <PaginationControls page={catalog.page} pageSize={catalog.pageSize}
        total={catalog.total} onPageChange={catalog.setPage} disabled={catalog.loading} />}
    </div>
  );
}

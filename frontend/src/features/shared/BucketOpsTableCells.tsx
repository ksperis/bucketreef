/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { ListBadge, ListSelectionCheckbox } from "../../components/list/ListControls";
import { useRef } from "react";
import type { Ref, RefObject } from "react";
import type { CephAdminBucket } from "../../api/cephAdminBuckets";
import AnchoredPortalMenu from "../../components/ui/AnchoredPortalMenu";
import {
  BucketFeatureSummaryChip,
  BucketSummaryTooltip,
  BucketTooltipSpinnerIcon,
  type BucketFeatureTooltipState,
} from "./BucketFeatureSummaryTooltip";
import {
  FEATURE_LABELS,
  type FeatureKey,
} from "./bucketOpsAdvancedFilterModel";
import { buildBucketTagSummaryLines } from "./bucketFeatureSummaries";
import {
  getBucketDisplayName,
  getStorageOpsContextName,
  getTagColors,
} from "./bucketOpsPresentation";
import { useSharedI18n } from "./sharedI18n";

type OwnerTooltipState =
  | { status: "loading" }
  | { status: "ready"; ownerName: string | null }
  | { status: "error"; message: string };

const toAnchorRef = (
  node: HTMLElement | null,
): RefObject<HTMLElement | null> => ({ current: node });

export function getBucketOpsS3TagsTooltipKey(bucket: CephAdminBucket): string {
  return `${bucket.tenant ?? ""}:${bucket.name}:tags`;
}

export function BucketOpsSelectionHeader({
  checked,
  disabled,
  inputRef,
  onChange,
}: {
  checked: boolean;
  disabled: boolean;
  inputRef: Ref<HTMLInputElement>;
  onChange: (checked: boolean) => void;
}) {
  const { text: surfaceText } = useSharedI18n();
  return (
    <ListSelectionCheckbox
      ref={inputRef}
      aria-label={surfaceText("Select all filtered buckets")}
      checked={checked}
      onChange={(event) => onChange(event.target.checked)}
      disabled={disabled}
    />
  );
}

export function BucketOpsSelectionCell({
  bucket,
  isStorageOps,
  onToggle,
  selected,
  useExplicitBucketName,
}: {
  bucket: CephAdminBucket;
  isStorageOps: boolean;
  onToggle: () => void;
  selected: boolean;
  useExplicitBucketName: boolean;
}) {
  const { text: surfaceText } = useSharedI18n();
  const displayName = getBucketDisplayName(bucket, useExplicitBucketName);
  const contextName = isStorageOps ? getStorageOpsContextName(bucket) : "";
  return (
    <ListSelectionCheckbox
      aria-label={surfaceText(
        contextName
          ? "Select bucket {bucket} in {context}"
          : "Select bucket {bucket}",
        {
          bucket: displayName,
          context: contextName,
        },
      )}
      checked={selected}
      onChange={onToggle}
    />
  );
}

export function BucketOpsNameCell({
  bucket,
  onConfigure,
  rowKey,
  useExplicitBucketName,
  viewed = false,
}: {
  bucket: CephAdminBucket;
  onConfigure: () => void;
  rowKey?: string;
  useExplicitBucketName: boolean;
  viewed?: boolean;
}) {
  const { text: surfaceText } = useSharedI18n();
  const displayName = getBucketDisplayName(bucket, useExplicitBucketName);
  return (
    <button
      type="button"
      onClick={onConfigure}
      data-table-default-action="true"
      data-bucket-row-key={rowKey ?? bucket.name}
      aria-current={viewed ? "true" : undefined}
      className="block w-full truncate text-left hover:text-primary-700 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary dark:hover:text-primary-200"
      title={surfaceText("Configure {bucket} with the S3 API", { bucket: displayName })}
    >
      {displayName}
    </button>
  );
}

export function BucketOpsS3TagsCell({
  bucket,
  open,
  onClose,
  onOpen,
}: {
  bucket: CephAdminBucket;
  open: boolean;
  onClose: () => void;
  onOpen: () => void;
}) {
  const { text: surfaceText } = useSharedI18n();
  const safeTags = Array.isArray(bucket.tags)
    ? bucket.tags.filter((tag) => (tag.key ?? "").trim())
    : [];
  if (safeTags.length === 0) {
    return <span className="ui-body text-slate-500 dark:text-slate-400">-</span>;
  }

  const shown = safeTags.slice(0, 3);
  const remaining = safeTags.length - shown.length;
  const tooltipKey = getBucketOpsS3TagsTooltipKey(bucket);
  const tooltip: BucketFeatureTooltipState = {
    status: "ready",
    lines: buildBucketTagSummaryLines(safeTags),
  };

  return (
    <BucketSummaryTooltip
      label={surfaceText("S3 tags")}
      tooltip={tooltip}
      open={open}
      onOpen={onOpen}
      onClose={onClose}
      cacheKey={tooltipKey}
      buttonClassName="inline-flex max-w-full cursor-default text-left"
    >
      <div className="flex flex-wrap gap-1.5">
        {shown.map((tag) => {
          const label = `${tag.key}=${tag.value}`;
          const colors = getTagColors(label);
          return (
            <ListBadge
              key={`${tag.key}:${tag.value}`}
              tone="neutral"
              style={{
                backgroundColor: colors.background,
                color: colors.text,
                borderColor: colors.border,
              }}
            >
              {label}
            </ListBadge>
          );
        })}
        {remaining > 0 && (
          <ListBadge tone="neutral">
            +{remaining}
          </ListBadge>
        )}
      </div>
    </BucketSummaryTooltip>
  );
}

export function BucketOpsOwnerCell({
  bucket,
  onClose,
  onOpen,
  open,
  tooltip,
}: {
  bucket: CephAdminBucket;
  onClose: () => void;
  onOpen: () => void;
  open: boolean;
  tooltip?: OwnerTooltipState;
}) {
  const { text: surfaceText } = useSharedI18n();
  const anchorRef = useRef<HTMLButtonElement | null>(null);
  const owner = (bucket.owner || "").trim();
  if (!owner) return "-";

  return (
    <div
      className="relative inline-flex"
      onMouseEnter={onOpen}
      onMouseLeave={onClose}
    >
      <button
        ref={anchorRef}
        type="button"
        className="inline-flex cursor-help text-left decoration-dotted underline-offset-2 hover:underline focus:underline"
        onFocus={onOpen}
        onBlur={onClose}
        aria-label={surfaceText("Resolve owner name")}
      >
        {owner}
      </button>
      <AnchoredPortalMenu
        open={open}
        anchorRef={toAnchorRef(anchorRef.current)}
        placement="bottom-start"
        offset={4}
        minWidth={288}
        className="pointer-events-none w-72 rounded-lg border border-slate-200 bg-white p-2 shadow-lg dark:border-slate-700 dark:bg-slate-900"
      >
        <div>
          <p className="ui-caption font-semibold text-slate-800 dark:text-slate-100">
            {surfaceText("Owner")}</p>
          <p className="mt-1 ui-caption text-slate-600 dark:text-slate-300">
            {surfaceText("UID: {uid}", { uid: owner })}
          </p>
          {(!tooltip || tooltip.status === "loading") && (
            <div className="mt-1.5 inline-flex items-center gap-1.5 ui-caption text-slate-500 dark:text-slate-300">
              <BucketTooltipSpinnerIcon />
              {surfaceText("Resolving owner name...")}</div>
          )}
          {tooltip?.status === "error" && (
            <p className="mt-1.5 ui-caption text-rose-600 dark:text-rose-300">
              {tooltip.message}
            </p>
          )}
          {tooltip?.status === "ready" && (
            <p className="mt-1.5 ui-caption text-slate-600 dark:text-slate-300">
              {surfaceText("Owner name: {name}", {
                name: tooltip.ownerName ? tooltip.ownerName : surfaceText("Not found"),
              })}
            </p>
          )}
        </div>
      </AnchoredPortalMenu>
    </div>
  );
}

export function BucketOpsFeatureCell({
  bucket,
  cacheKey,
  featureKey,
  onClose,
  onOpen,
  open,
  tooltip,
}: {
  bucket: CephAdminBucket;
  cacheKey: string;
  featureKey: FeatureKey;
  onClose: () => void;
  onOpen: () => void;
  open: boolean;
  tooltip?: BucketFeatureTooltipState;
}) {
  const status = bucket.features?.[featureKey] ?? null;
  if (!status) {
    return <span className="ui-body text-slate-500 dark:text-slate-400">-</span>;
  }

  return (
    <BucketFeatureSummaryChip
      label={FEATURE_LABELS[featureKey]}
      state={status.state}
      tone={status.tone}
      tooltip={tooltip}
      open={open}
      onOpen={onOpen}
      onClose={onClose}
      cacheKey={cacheKey}
    />
  );
}

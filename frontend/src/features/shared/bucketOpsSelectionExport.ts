/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import type {
  CephAdminBucket,
} from "../../api/cephAdminBuckets";
import type { BucketListingParams } from "../../api/bucketListingTransport";
import type { StorageOpsListingCoverage } from "../../api/storageOps";
import type { SelectionExportFormat } from "./bucketBulkOperationsModel";
import {
  buildBucketExportColumns,
  buildBucketSelectionJsonPayload,
  serializeBucketSelectionCsv,
} from "./bucketOpsExportModel";
import { loadBucketOpsFilteredBuckets } from "./bucketOpsFilteredBucketLoader";
import type { BucketOpsFeatureColumn, ColumnId } from "./bucketOpsListState";
import { loadBucketOpsBucketsByNames } from "./bucketOpsNamedBucketLoader";
import {
  decodeCephAdminBucketRef,
  encodeCephAdminBucketRef,
  sanitizeExportFilenamePart,
} from "./bucketOpsPresentation";
import { formatDownloadTimestamp } from "../../utils/download";

type BucketOpsExportPage = {
  items: CephAdminBucket[];
  has_next: boolean;
  total: number;
};

type BucketOpsSelectionExportInput = {
  bucketNames: readonly string[];
  exportPrefix: string;
  exportScopeKey: "endpoint" | "scope";
  exportWithStats: boolean;
  featureColumns: readonly BucketOpsFeatureColumn[];
  filteredQuery: Omit<
    BucketListingParams,
    "include" | "page" | "page_size" | "with_stats"
  >;
  format: SelectionExportFormat;
  fullyResolvedFilteredSelection: boolean;
  include: readonly string[];
  inventoryCoverage: StorageOpsListingCoverage | null;
  isStorageOps: boolean;
  listBuckets: (
    scopeId: number,
    params: BucketListingParams,
  ) => Promise<BucketOpsExportPage>;
  now?: () => Date;
  onProgress?: (completed: number, total: number) => void;
  scopeDisplayName: string;
  scopeId: number | null;
  scopeName: string | null;
  total: number;
  useExplicitBucketName: boolean;
  visibleBuckets: readonly CephAdminBucket[];
  visibleColumns: readonly ColumnId[];
};

export type BucketOpsSelectionExportArtifact = {
  content: string;
  filename: string;
  mimeType: string;
};

async function loadSelectionBuckets({
  bucketNames,
  exportWithStats,
  filteredQuery,
  fullyResolvedFilteredSelection,
  include,
  isStorageOps,
  listBuckets,
  onProgress,
  scopeId,
  total,
  visibleBuckets,
}: Pick<
  BucketOpsSelectionExportInput,
  | "bucketNames"
  | "exportWithStats"
  | "filteredQuery"
  | "fullyResolvedFilteredSelection"
  | "include"
  | "isStorageOps"
  | "listBuckets"
  | "onProgress"
  | "scopeId"
  | "total"
  | "visibleBuckets"
>): Promise<Map<string, CephAdminBucket>> {
  const bucketKey = isStorageOps
    ? (bucket: CephAdminBucket) => bucket.name
    : (bucket: CephAdminBucket) =>
        encodeCephAdminBucketRef(bucket.name, bucket.tenant);
  if (fullyResolvedFilteredSelection) {
    if (scopeId === null || total <= 0) return new Map();
    return loadBucketOpsFilteredBuckets({
      bucketKey,
      initialTotal: total,
      listBuckets,
      onProgress,
      params: {
        ...filteredQuery,
        include: include.length > 0 ? [...include] : undefined,
        with_stats: exportWithStats,
      },
      scopeId,
    });
  }

  const selectedNames = new Set(bucketNames);
  const bucketsByName = new Map<string, CephAdminBucket>();
  visibleBuckets.forEach((bucket) => {
    const key = bucketKey(bucket);
    if (selectedNames.has(key)) bucketsByName.set(key, bucket);
  });
  if (scopeId === null || bucketNames.length === 0) return bucketsByName;

  const loadedBuckets = await loadBucketOpsBucketsByNames({
    bucketKey,
    bucketNames,
    include: [...include],
    listBuckets,
    onProgress: ({ completed, total: progressTotal }) =>
      onProgress?.(completed, progressTotal),
    queryBucketName: isStorageOps
      ? undefined
      : (bucketName) => decodeCephAdminBucketRef(bucketName).bucketName,
    scopeId,
    withStats: exportWithStats,
  });
  loadedBuckets.forEach((bucket, key) => {
    if (selectedNames.has(key)) bucketsByName.set(key, bucket);
  });
  return bucketsByName;
}

export async function prepareBucketOpsSelectionExport(
  input: BucketOpsSelectionExportInput,
): Promise<BucketOpsSelectionExportArtifact> {
  const generatedAt = (input.now ?? (() => new Date()))().toISOString();
  const timestamp = formatDownloadTimestamp(generatedAt);
  const fallbackScopeName =
    input.scopeId === null
      ? input.scopeDisplayName.toLowerCase()
      : `${input.scopeDisplayName.toLowerCase()}-${input.scopeId}`;
  const scopePart = sanitizeExportFilenamePart(
    input.scopeName ?? fallbackScopeName,
  );
  const filenamePrefix = `${input.exportPrefix}-buckets-${scopePart}-${timestamp}`;

  if (input.format === "text") {
    return {
      content: input.bucketNames.join("\n"),
      filename: `${filenamePrefix}.txt`,
      mimeType: "text/plain;charset=utf-8",
    };
  }

  const bucketsByName = await loadSelectionBuckets(input);
  const columns = buildBucketExportColumns({
    columnIds: input.visibleColumns,
    featureColumns: input.featureColumns,
    isStorageOps: input.isStorageOps,
    useExplicitBucketName: input.useExplicitBucketName,
  });

  if (input.format === "csv") {
    return {
      content: serializeBucketSelectionCsv({
        bucketNames: input.bucketNames,
        bucketsByName,
        columns,
      }),
      filename: `${filenamePrefix}.csv`,
      mimeType: "text/csv;charset=utf-8",
    };
  }

  const payload = buildBucketSelectionJsonPayload({
    bucketNames: input.bucketNames,
    bucketsByName,
    columns,
    generatedAt,
    inventoryCoverage: input.inventoryCoverage,
    scope: { id: input.scopeId, name: input.scopeName },
    scopeKey: input.exportScopeKey,
  });
  return {
    content: JSON.stringify(payload, null, 2),
    filename: `${filenamePrefix}.json`,
    mimeType: "application/json",
  };
}

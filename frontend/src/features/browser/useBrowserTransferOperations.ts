/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import type { Dispatch, SetStateAction } from "react";

import type { S3ExecutionContextSelector } from "../../api/accountParams";
import type {
  PresignedUrl,
  PresignRequest,
} from "../../api/browserTransfers";
import type { PresignPartRequest } from "../../api/browserMultipart";
import type { BrowserRequestOptions } from "../../api/browserWorkspace";

import type { BrowserItem, OperationItem, UploadQueueItem } from "./browserTypes";
import type { BrowserTransferReporter } from "./browserPageContract";
import type { BrowserUploadMode } from "./sseBrowserLogic";
import type { BrowserOperationRegistry as OperationRegistry } from "./useBrowserOperationRegistry";
import type { ListAllBrowserObjectsForPrefix } from "./useBrowserRecursiveObjectListing";
import { useBrowserDownloads } from "./useBrowserDownloads";
import { useBrowserQueuedUpload } from "./useBrowserQueuedUpload";
import { useBrowserUploadQueue } from "./useBrowserUploadQueue";

type UseBrowserTransferOperationsOptions = {
  bucketName: string;
  cancelDownloadDetails: OperationRegistry["cancelDownloadDetails"];
  cancelOperationController: OperationRegistry["cancelOperationController"];
  clearOperationController: OperationRegistry["clearOperationController"];
  completeOperation: OperationRegistry["completeOperation"];
  contextId: S3ExecutionContextSelector;
  createOperationController: OperationRegistry["createOperationController"];
  currentPath: string;
  downloadParallelism: number;
  enabled: boolean;
  listAllObjectsForPrefix: ListAllBrowserObjectsForPrefix;
  normalizedPrefix: string;
  onOpenDeletedItemVersions: (item: BrowserItem) => void;
  onRefreshUploadedListing: (prefix: string) => void;
  onStatus: (message: string) => void;
  onWarning: (message: string | null) => void;
  operations: OperationItem[];
  prefix: string;
  presignObject: (
    bucket: string,
    payload: PresignRequest,
  ) => Promise<PresignedUrl>;
  presignPart: (
    bucket: string,
    uploadId: string,
    payload: PresignPartRequest,
  ) => Promise<PresignedUrl>;
  requestOptions?: BrowserRequestOptions;
  setDownloadDetails: OperationRegistry["setDownloadDetails"];
  setUploadQueue: Dispatch<SetStateAction<UploadQueueItem[]>>;
  showOperations: () => void;
  sseActive: boolean;
  sseCustomerKeyBase64: string | null;
  startOperation: OperationRegistry["startOperation"];
  streamingZipThresholdMb: number;
  transferReporter?: BrowserTransferReporter;
  updateOperation: OperationRegistry["updateOperation"];
  uploadMode: BrowserUploadMode;
  uploadParallelism: number;
  useProxyTransfers: boolean;
  versioningEnabled: boolean;
  workspaceNoun: string;
};

/**
 * Transfer operations of the Browser page: queued uploads, the upload queue
 * with drag-and-drop and file pickers, and downloads (single objects,
 * batches, folders, streaming archives, and single versions). Grouping them
 * here keeps the shared operation lifecycle, presigning, SSE-C key, and
 * post-upload listing refresh rule in one place; the upload queue reuses
 * the queued upload starter owned by this hook.
 */
export function useBrowserTransferOperations({
  bucketName,
  cancelDownloadDetails,
  cancelOperationController,
  clearOperationController,
  completeOperation,
  contextId,
  createOperationController,
  currentPath,
  downloadParallelism,
  enabled,
  listAllObjectsForPrefix,
  normalizedPrefix,
  onOpenDeletedItemVersions,
  onRefreshUploadedListing,
  onStatus,
  onWarning,
  operations,
  prefix,
  presignObject,
  presignPart,
  requestOptions,
  setDownloadDetails,
  setUploadQueue,
  showOperations,
  sseActive,
  sseCustomerKeyBase64,
  startOperation,
  streamingZipThresholdMb,
  transferReporter,
  updateOperation,
  uploadMode,
  uploadParallelism,
  useProxyTransfers,
  versioningEnabled,
  workspaceNoun,
}: UseBrowserTransferOperationsOptions) {
  const startQueuedUpload = useBrowserQueuedUpload({
    clearOperationController,
    completeOperation,
    createOperationController,
    onStatus,
    onWarning,
    presignObject,
    presignPart,
    requestOptions,
    sseCustomerKeyBase64,
    startOperation,
    transferReporter,
    updateOperation,
    uploadMode,
  });

  const uploadQueueState = useBrowserUploadQueue({
    contextId,
    bucketName,
    cancelOperationController,
    enabled: enabled && uploadMode !== "unavailable",
    normalizedPrefix,
    onRefreshListing: onRefreshUploadedListing,
    onShowOperations: showOperations,
    onStatus,
    onWarning,
    operations,
    parallelism: uploadParallelism,
    prefix,
    setUploadQueue,
    startUpload: startQueuedUpload,
    workspaceNoun,
  });

  const downloads = useBrowserDownloads({
    contextId,
    bucketName,
    cancelDownloadDetails,
    clearOperationController,
    completeOperation,
    createOperationController,
    currentPath,
    enabled,
    listAllObjectsForPrefix,
    onOpenDeletedItemVersions,
    onStatus,
    onWarning,
    parallelism: downloadParallelism,
    presignDownload: presignObject,
    requestOptions,
    setDownloadDetails,
    showOperations,
    sseActive,
    sseCustomerKeyBase64,
    startOperation,
    streamingZipThresholdMb,
    transferReporter,
    updateOperation,
    useProxyTransfers,
    versioningEnabled,
  });

  return {
    ...downloads,
    ...uploadQueueState,
  };
}
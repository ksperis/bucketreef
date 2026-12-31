/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import type { S3ExecutionContextSelector } from "../../api/accountParams";
import type { BrowserRequestOptions } from "../../api/browserWorkspace";

import type { BrowserItem } from "./browserTypes";
import type { ListAllBrowserObjectsForPrefix } from "./useBrowserRecursiveObjectListing";
import { useBrowserBulkAttributes } from "./useBrowserBulkAttributes";
import { useBrowserBulkRestore } from "./useBrowserBulkRestore";
import type { BrowserConfirmDialogRequest } from "./useBrowserConfirmDialog";
import { useBrowserDeleteItems } from "./useBrowserDeleteItems";
import type { BrowserOperationRegistry as OperationRegistry } from "./useBrowserOperationRegistry";
import { useBrowserVersionActions } from "./useBrowserVersionActions";
import { useBrowserVersionCleanup } from "./useBrowserVersionCleanup";

type UseBrowserObjectMutationsOptions = {
  bucketName: string;
  cancelDeleteDetails: OperationRegistry["cancelDeleteDetails"];
  clearOperationController: OperationRegistry["clearOperationController"];
  completeOperation: OperationRegistry["completeOperation"];
  contextId: S3ExecutionContextSelector;
  createOperationController: OperationRegistry["createOperationController"];
  currentPath: string;
  enabled: boolean;
  isOperationAborted: OperationRegistry["isOperationAborted"];
  listAllObjectsForPrefix: ListAllBrowserObjectsForPrefix;
  normalizedPrefix: string;
  onConfirm: (confirmation: BrowserConfirmDialogRequest) => void;
  onProcessed: (items: BrowserItem[]) => void;
  onStatus: (message: string) => void;
  onWarning: (message: string | null) => void;
  parallelism: number;
  prefix: string;
  refreshCurrentListing: () => Promise<void>;
  refreshListingNow: (prefix: string) => Promise<void>;
  reloadListing: (prefix: string) => Promise<void>;
  requestListingRefresh: (prefix: string) => void;
  requestOptions?: BrowserRequestOptions;
  setDeleteDetails: OperationRegistry["setDeleteDetails"];
  showOperations: () => void;
  startOperation: OperationRegistry["startOperation"];
  updateOperation: OperationRegistry["updateOperation"];
  versioningEnabled: boolean;
};

/**
 * Object mutation operations of the Browser page: bulk attribute updates,
 * item deletion, bulk restore, old-version cleanup, and single-version
 * restore/delete. Grouping them here keeps the shared operation lifecycle,
 * transfer settings, and post-mutation listing refresh rules in one place;
 * bulk restore reuses the batch deletion processor from the delete hook.
 */
export function useBrowserObjectMutations({
  bucketName,
  cancelDeleteDetails,
  clearOperationController,
  completeOperation,
  contextId,
  createOperationController,
  currentPath,
  enabled,
  isOperationAborted,
  listAllObjectsForPrefix,
  normalizedPrefix,
  onConfirm,
  onProcessed,
  onStatus,
  onWarning,
  parallelism,
  prefix,
  refreshCurrentListing,
  refreshListingNow,
  reloadListing,
  requestListingRefresh,
  requestOptions,
  setDeleteDetails,
  showOperations,
  startOperation,
  updateOperation,
  versioningEnabled,
}: UseBrowserObjectMutationsOptions) {
  const bulkAttributesModal = useBrowserBulkAttributes({
    contextId,
    bucketName,
    clearOperationController,
    completeOperation,
    createOperationController,
    currentPath,
    enabled,
    listAllObjectsForPrefix,
    onRefresh: requestListingRefresh,
    onRefreshNow: refreshListingNow,
    onStatus,
    onWarning,
    parallelism,
    prefix,
    requestOptions,
    showOperations,
    startOperation,
    updateOperation,
  });

  const {
    deleteObjectsInBatches,
    remove: handleDeleteItems,
  } = useBrowserDeleteItems({
    contextId,
    bucketName,
    cancelDeleteDetails,
    clearOperationController,
    completeOperation,
    createOperationController,
    currentPath,
    enabled,
    isOperationAborted,
    listAllObjectsForPrefix,
    onConfirm,
    onProcessed,
    onRefresh: reloadListing,
    onRefreshNow: refreshListingNow,
    onStatus,
    onWarning,
    parallelism,
    prefix,
    requestOptions,
    setDeleteDetails,
    showOperations,
    startOperation,
    updateOperation,
  });

  const bulkRestoreModal = useBrowserBulkRestore({
    contextId,
    bucketName,
    clearOperationController,
    completeOperation,
    createOperationController,
    currentPath,
    deleteObjectsInBatches,
    enabled,
    isOperationAborted,
    listAllObjectsForPrefix,
    normalizedPrefix,
    onRefresh: requestListingRefresh,
    onRefreshNow: refreshListingNow,
    onStatus,
    parallelism,
    prefix,
    requestOptions,
    showOperations,
    startOperation,
    updateOperation,
    versioningEnabled,
  });

  const cleanupModal = useBrowserVersionCleanup({
    contextId,
    bucketName,
    clearOperationController,
    completeOperation,
    createOperationController,
    currentPath,
    enabled,
    isOperationAborted,
    normalizedPrefix,
    onRefresh: requestListingRefresh,
    onRefreshNow: refreshListingNow,
    onStatus,
    prefix,
    requestOptions,
    showOperations,
    startOperation,
    versioningEnabled,
  });

  const {
    remove: handleDeleteVersion,
    restore: handleRestoreVersion,
  } = useBrowserVersionActions({
    contextId,
    bucketName,
    clearOperationController,
    completeOperation,
    createOperationController,
    enabled,
    isOperationAborted,
    onConfirm,
    onRefreshListing: refreshCurrentListing,
    // refreshCurrentListing already refreshes the visible prefix versions
    // modal through its refreshVisibleVersions step.
    onRefreshVersions: async () => undefined,
    onStatus,
    onWarning,
    requestOptions,
    startOperation,
    versioningEnabled,
  });

  return {
    bulkAttributesModal,
    bulkRestoreModal,
    cleanupModal,
    handleDeleteItems,
    handleDeleteVersion,
    handleRestoreVersion,
    openBulkAttributesModal: bulkAttributesModal.show,
    openBulkRestoreModal: bulkRestoreModal.show,
    openCleanupModal: cleanupModal.show,
  };
}
/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { useCallback, useMemo } from "react";
import type { BucketOpsApi } from "./bucketOpsApi";
import {
  buildBulkPastePlan,
  isBulkClipboardSameEndpoint,
} from "./bucketBulkPasteModel";
import { buildBulkPreviewExportPayload } from "./bucketBulkPreviewModel";
import {
  buildBucketOpsBulkInput,
  prepareBucketOpsBulkInput,
  resolveBucketOpsBulkActionAvailability,
} from "./bucketOpsBulkInput";
import { useBucketOpsBulkApply } from "./useBucketOpsBulkApply";
import { useBucketOpsBulkDialog } from "./useBucketOpsBulkDialog";
import { useBucketOpsBulkForm } from "./useBucketOpsBulkForm";
import { useBucketOpsBulkPreview } from "./useBucketOpsBulkPreview";
import { useBucketOpsConfigCopy } from "./useBucketOpsConfigCopy";
import { formatDownloadTimestamp, triggerJsonDownload } from "../../utils/download";
import { sanitizeExportFilenamePart } from "./bucketOpsPresentation";

type UseBucketOpsBulkFlowOptions = {
  api: Pick<
    BucketOpsApi,
    | "deleteBucketCors"
    | "deleteBucketLifecycle"
    | "deleteBucketLogging"
    | "deleteBucketNotifications"
    | "deleteBucketPolicy"
    | "getBucketCors"
    | "getBucketLifecycle"
    | "getBucketLogging"
    | "getBucketNotifications"
    | "getBucketPolicy"
    | "getBucketProperties"
    | "getBucketPublicAccessBlock"
    | "listBuckets"
    | "putBucketCors"
    | "putBucketLifecycle"
    | "putBucketLogging"
    | "putBucketNotifications"
    | "putBucketPolicy"
    | "setBucketVersioning"
    | "updateBucketObjectLock"
    | "updateBucketPublicAccessBlock"
    | "updateBucketQuota"
  >;
  bucketNames: string[];
  endpointId: number | null;
  endpointName: string | null;
  exportPrefix: string;
  exportScopeKey: "endpoint" | "scope";
  extractError: (err: unknown) => string;
  isStorageOps: boolean;
  missingScopeHint: string;
  notificationsEnabled: boolean;
  quotaDisabledReason: string | null;
  refreshBuckets: () => void;
  scopeDisplayName: string;
  selection: ReadonlySet<string>;
  storageKey: string;
  usageFeatureEnabled: boolean;
};

/**
 * Owns the bulk configuration update flow shared by both bucket surfaces:
 * the bulk form, the configuration copy serving the clipboard, the paste
 * plan, the preview, the application, the dialog gating and the preview
 * export.
 *
 * Invalidation events are explicit:
 * - an endpoint switch resets the preview and the application results, and
 *   a surface storage-key switch reloads the clipboard;
 * - opening, closing or changing the bulk dialog invalidates the form,
 *   clipboard result, preview and application through the dialog controller;
 * - clearing the selection calls resetBulkFlow, invalidating the form,
 *   clipboard result, preview and application together.
 */
export function useBucketOpsBulkFlow({
  api,
  bucketNames,
  endpointId,
  endpointName,
  exportPrefix,
  exportScopeKey,
  extractError,
  isStorageOps,
  missingScopeHint,
  notificationsEnabled,
  quotaDisabledReason,
  refreshBuckets,
  scopeDisplayName,
  selection,
  storageKey,
  usageFeatureEnabled,
}: UseBucketOpsBulkFlowOptions) {
  const {
    deleteBucketCors,
    deleteBucketLifecycle,
    deleteBucketLogging,
    deleteBucketNotifications,
    deleteBucketPolicy,
    getBucketCors,
    getBucketLifecycle,
    getBucketLogging,
    getBucketNotifications,
    getBucketPolicy,
    getBucketProperties,
    getBucketPublicAccessBlock,
    listBuckets,
    putBucketCors,
    putBucketLifecycle,
    putBucketLogging,
    putBucketNotifications,
    putBucketPolicy,
    setBucketVersioning,
    updateBucketObjectLock,
    updateBucketPublicAccessBlock,
    updateBucketQuota,
  } = api;

  const bulkFormController = useBucketOpsBulkForm();
  const {
    bulkCopyFeatures,
    bulkCorsUpdateOnlyExisting,
    bulkLifecycleUpdateOnlyExisting,
    bulkOperation,
    bulkPasteMapping,
    bulkPolicyUpdateOnlyExisting,
    bulkQuotaSkipConfigured,
    formState: bulkFormState,
    resetBulkForm,
    setBulkOperation,
    setBulkPasteMapping,
  } = bulkFormController;

  const {
    bulkConfigClipboard,
    bulkCopyError,
    bulkCopyLoading,
    bulkCopyProgress,
    bulkCopySummary,
    cancelBulkCopy,
    copyBulkConfigs,
    fetchBucketQuota,
    resetBulkCopy,
  } = useBucketOpsConfigCopy({
    bucketNames,
    extractError,
    features: bulkCopyFeatures,
    getBucketCors,
    getBucketLifecycle,
    getBucketLogging,
    getBucketPolicy,
    getBucketProperties,
    getBucketPublicAccessBlock,
    isStorageOps,
    listBuckets,
    sourceEndpointId: endpointId,
    sourceEndpointName: endpointName,
    storageKey,
    usageFeatureEnabled,
  });

  const bulkClipboardSameEndpoint = isBulkClipboardSameEndpoint(
    bulkConfigClipboard,
    endpointId,
  );
  const bulkPastePlan = useMemo(
    () =>
      buildBulkPastePlan({
        clipboard: bulkConfigClipboard,
        destinationBucketNames: bucketNames,
        mapping: bulkPasteMapping,
        missingScopeHint,
        selectedEndpointId: endpointId,
      }),
    [
      bulkConfigClipboard,
      bulkPasteMapping,
      bucketNames,
      missingScopeHint,
      endpointId,
    ],
  );
  const preparedBulkInput = useMemo(
    () => prepareBucketOpsBulkInput(buildBucketOpsBulkInput(bulkFormState)),
    [bulkFormState],
  );

  const {
    applyBulkUpdate,
    bulkApplyError,
    bulkApplyLoading,
    bulkApplyProgress,
    bulkApplySummary,
    resetBulkApply,
  } = useBucketOpsBulkApply({
    bucketNames,
    clipboard: bulkConfigClipboard,
    corsUpdateOnlyExisting: bulkCorsUpdateOnlyExisting,
    deleteBucketCors,
    deleteBucketLifecycle,
    deleteBucketLogging,
    deleteBucketNotifications,
    deleteBucketPolicy,
    endpointId,
    extractError,
    fetchBucketQuota,
    getBucketCors,
    getBucketLifecycle,
    getBucketLogging,
    getBucketNotifications,
    getBucketPolicy,
    getBucketProperties,
    getBucketPublicAccessBlock,
    isStorageOps,
    lifecycleUpdateOnlyExisting: bulkLifecycleUpdateOnlyExisting,
    operation: bulkOperation,
    pastePlan: bulkPastePlan,
    policyUpdateOnlyExisting: bulkPolicyUpdateOnlyExisting,
    prepared: preparedBulkInput,
    putBucketCors,
    putBucketLifecycle,
    putBucketLogging,
    putBucketNotifications,
    putBucketPolicy,
    quotaDisabledReason,
    quotaSkipConfigured: bulkQuotaSkipConfigured,
    refreshBuckets,
    setBucketVersioning,
    updateBucketObjectLock,
    updateBucketPublicAccessBlock,
    updateBucketQuota,
  });

  const {
    bulkPreview,
    bulkPreviewError,
    bulkPreviewLoading,
    bulkPreviewProgress,
    bulkPreviewReady,
    resetBulkPreview,
    runBulkPreview,
  } = useBucketOpsBulkPreview({
    bucketNames,
    clipboard: bulkConfigClipboard,
    corsUpdateOnlyExisting: bulkCorsUpdateOnlyExisting,
    endpointId,
    extractError,
    fetchBucketQuota,
    getBucketCors,
    getBucketLifecycle,
    getBucketLogging,
    getBucketNotifications,
    getBucketPolicy,
    getBucketProperties,
    getBucketPublicAccessBlock,
    isStorageOps,
    lifecycleUpdateOnlyExisting: bulkLifecycleUpdateOnlyExisting,
    onPreviewStart: resetBulkApply,
    operation: bulkOperation,
    pastePlan: bulkPastePlan,
    policyUpdateOnlyExisting: bulkPolicyUpdateOnlyExisting,
    prepared: preparedBulkInput,
    quotaDisabledReason,
    quotaSkipConfigured: bulkQuotaSkipConfigured,
  });

  const {
    closeDialog: closeBulkUpdateModal,
    open: showBulkUpdateModal,
    openDialog: openBulkUpdateModal,
  } = useBucketOpsBulkDialog({
    cancelCopy: cancelBulkCopy,
    clipboard: bulkConfigClipboard,
    clipboardSameEndpoint: bulkClipboardSameEndpoint,
    destinationBucketNames: bucketNames,
    formState: bulkFormState,
    notificationsEnabled,
    operation: bulkOperation,
    quotaDisabledReason,
    resetApply: resetBulkApply,
    resetCopy: resetBulkCopy,
    resetForm: resetBulkForm,
    resetPreview: resetBulkPreview,
    selection,
    setOperation: setBulkOperation,
    setPasteMapping: setBulkPasteMapping,
    usageEnabled: usageFeatureEnabled,
  });

  const {
    applyDisabled: bulkApplyDisabled,
    hasSelectedCopyFeatures,
    previewDisabled: bulkPreviewDisabled,
  } = resolveBucketOpsBulkActionAvailability({
    applyLoading: bulkApplyLoading,
    formState: bulkFormState,
    pasteError: bulkPastePlan.error,
    previewLoading: bulkPreviewLoading,
    previewReady: bulkPreviewReady,
    quotaDisabledReason,
  });

  // Clearing the selection invalidates the whole bulk flow: form state,
  // clipboard result, preview and application results go together.
  const resetBulkFlow = useCallback(() => {
    resetBulkForm();
    resetBulkCopy();
    resetBulkPreview();
    resetBulkApply();
  }, [resetBulkApply, resetBulkCopy, resetBulkForm, resetBulkPreview]);

  const exportBulkPreviewChanges = useCallback(() => {
    if (bulkPreview.length === 0) return;
    const exportedAt = new Date().toISOString();
    const timestamp = formatDownloadTimestamp(exportedAt);
    const endpointPart = sanitizeExportFilenamePart(
      endpointName ??
        (endpointId ? `${scopeDisplayName.toLowerCase()}-${endpointId}` : scopeDisplayName.toLowerCase())
    );
    const operationPart = sanitizeExportFilenamePart(bulkOperation || "operation");

    const payload = buildBulkPreviewExportPayload({
      generatedAt: exportedAt,
      items: bulkPreview,
      operation: bulkOperation,
      scopeKey: exportScopeKey,
      scope: {
        id: endpointId ?? null,
        name: endpointName,
      },
    });

    triggerJsonDownload(
      `${exportPrefix}-bulk-preview-${endpointPart}-${operationPart}-${timestamp}.json`,
      payload,
    );
  }, [
    bulkOperation,
    bulkPreview,
    endpointId,
    endpointName,
    exportPrefix,
    exportScopeKey,
    scopeDisplayName,
  ]);

  return {
    bulkFormController,
    bulkOperation,
    bulkConfigClipboard,
    bulkClipboardSameEndpoint,
    bulkCopyError,
    bulkCopyLoading,
    bulkCopyProgress,
    bulkCopySummary,
    copyBulkConfigs,
    bulkPastePlan,
    applyBulkUpdate,
    bulkApplyError,
    bulkApplyLoading,
    bulkApplyProgress,
    bulkApplySummary,
    bulkPreview,
    bulkPreviewError,
    bulkPreviewLoading,
    bulkPreviewProgress,
    bulkPreviewReady,
    runBulkPreview,
    closeBulkUpdateModal,
    showBulkUpdateModal,
    openBulkUpdateModal,
    bulkApplyDisabled,
    bulkPreviewDisabled,
    hasSelectedCopyFeatures,
    exportBulkPreviewChanges,
    resetBulkFlow,
  };
}
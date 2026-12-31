/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import type { S3ExecutionContextSelector } from "../../api/accountParams";
import type { BrowserRequestOptions } from "../../api/browserWorkspace";
import type { BucketCorsStatus } from "../../api/browserContracts";

import { useBrowserBucketInteractions } from "./useBrowserBucketInteractions";
import { useBrowserCreateBucket } from "./useBrowserCreateBucket";
import { useBrowserPathRuntime } from "./useBrowserPathRuntime";

type UseBrowserNavigationOptions = {
  bucketConfigurationEnabled: boolean;
  bucketManagementEnabled: boolean;
  bucketName: string;
  closeBucketMenu: () => void;
  contextId: S3ExecutionContextSelector;
  contextKey: string | null;
  contextSwitchInFlight: boolean;
  hasExecutionContext: boolean;
  localPrefixes: string[];
  lockedBucketName?: string;
  normalizedPath: string;
  openBucketConfigurationTarget: (bucketName: string) => void;
  prefix: string;
  refreshBucketList: (options?: {
    preferredBucket?: string | null;
    forceRefresh?: boolean;
  }) => Promise<void>;
  requestOptions?: BrowserRequestOptions;
  requestTransition: (transition: () => void) => boolean;
  selectionReady: boolean;
  selectBucket: (bucketName: string) => void;
  setBucketFilter: (value: string) => void;
  setCorsError: (message: string | null) => void;
  setCorsStatus: (status: BucketCorsStatus) => void;
  setPrefix: (prefix: string) => void;
  setStatusMessage: (message: string) => void;
  uiOrigin?: string | null;
};

/**
 * Navigation domain of the Browser page: prefix path editing and history,
 * bucket menu interactions, and bucket creation. The follow-up that applies
 * after a successful bucket creation (reload the catalogue with the new
 * bucket preferred) lives here so the refresh rule stays with the hook that
 * owns the action instead of the page assembly point.
 */
export function useBrowserNavigation({
  bucketConfigurationEnabled,
  bucketManagementEnabled,
  bucketName,
  closeBucketMenu,
  contextId,
  contextKey,
  contextSwitchInFlight,
  hasExecutionContext,
  localPrefixes,
  lockedBucketName,
  normalizedPath,
  openBucketConfigurationTarget,
  prefix,
  refreshBucketList,
  requestOptions,
  requestTransition,
  selectionReady,
  selectBucket,
  setBucketFilter,
  setCorsError,
  setCorsStatus,
  setPrefix,
  setStatusMessage,
  uiOrigin,
}: UseBrowserNavigationOptions) {
  const pathRuntime = useBrowserPathRuntime({
    contextId,
    bucketName,
    prefix,
    localPrefixes,
    enabled: hasExecutionContext,
    requestOptions,
    requestTransition,
    setPrefix,
    selectionReady,
    contextSwitchInFlight,
    normalizedPath,
    contextKey,
    lockedBucketName,
  });

  const createBucketModal = useBrowserCreateBucket({
    contextIdForApi: contextId,
    currentBucketName: bucketName,
    enabled: bucketManagementEnabled,
    hasContext: hasExecutionContext,
    requestOptions,
    uiOrigin,
    onCreated: async (createdBucketName) => {
      await refreshBucketList({ preferredBucket: createdBucketName });
    },
    setCorsError,
    setCorsStatus,
    setStatusMessage,
  });

  const interactions = useBrowserBucketInteractions({
    bucketConfigurationEnabled,
    bucketManagementEnabled,
    closeBucketMenu,
    openBucketConfigurationTarget,
    openCreateBucketForm: createBucketModal.open,
    requestDetailsDrawerTransition: requestTransition,
    selectBucket,
    setBucketFilter,
  });

  return {
    ...pathRuntime,
    createBucketModal,
    ...interactions,
  };
}
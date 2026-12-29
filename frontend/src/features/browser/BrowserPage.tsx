/*
 * Copyright (c) 2025 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type MouseEvent as ReactMouseEvent,
} from "react";
import {
  useSearchParams,
} from "react-router-dom";
import { useMediaQuery } from "../../hooks/useMediaQuery";
import BrowserObjectExplorer from "./BrowserObjectExplorer";
import BrowserObjectSearchHeader from "./BrowserObjectSearchHeader";
import BrowserFoldersPanel from "./BrowserFoldersPanel";
import BrowserToolbar from "./BrowserToolbar";
import BrowserNoticesPanel from "./BrowserNoticesPanel";
import BrowserObjectsIssueDescription from "./BrowserObjectsIssueDescription";
import { useBrowserBulkAttributes } from "./useBrowserBulkAttributes";
import { useBrowserBulkRestore } from "./useBrowserBulkRestore";
import { useBrowserBucketPanelViewport } from "./useBrowserBucketPanelViewport";
import { useBrowserBucketCatalog } from "./useBrowserBucketCatalog";
import { useBrowserBucketInteractions } from "./useBrowserBucketInteractions";
import { useBrowserBucketMenu } from "./useBrowserBucketMenu";
import { useBrowserClipboard } from "./useBrowserClipboard";
import { useBrowserConfirmDialog } from "./useBrowserConfirmDialog";
import { useBrowserContextMenu } from "./useBrowserContextMenu";
import { useBrowserCopyActions } from "./useBrowserCopyActions";
import { useBrowserCopyDialog } from "./useBrowserCopyDialog";
import { useBrowserCreateBucket } from "./useBrowserCreateBucket";
import { useBrowserCreateFolder } from "./useBrowserCreateFolder";
import { useBrowserDeleteItems } from "./useBrowserDeleteItems";
import { useBrowserDownloads } from "./useBrowserDownloads";
import { useBrowserFolderTree } from "./useBrowserFolderTree";
import { useBrowserLazyColumns } from "./useBrowserLazyColumns";
import { useBrowserKeyboardShortcuts } from "./useBrowserKeyboardShortcuts";
import { useBrowserListingRefresh } from "./useBrowserListingRefresh";
import { useBrowserListingVisibility } from "./useBrowserListingVisibility";
import { useBrowserLeaveGuard } from "./useBrowserLeaveGuard";
import { useBrowserMultipartUploads } from "./useBrowserMultipartUploads";
import { useBrowserNotices } from "./useBrowserNotices";
import { useBrowserFavoritesRuntime } from "./useBrowserFavoritesRuntime";
import { useBrowserDetailsDrawerState } from "./useBrowserDetailsDrawerState";
import { useBrowserObjectListing } from "./useBrowserObjectListing";
import { useBrowserObjectPresentation } from "./useBrowserObjectPresentation";
import { useBrowserOperationOverview } from "./useBrowserOperationOverview";
import { useBrowserOperationRegistry } from "./useBrowserOperationRegistry";
import { useBrowserPanelLayout } from "./useBrowserPanelLayout";
import { useBrowserPathRuntime } from "./useBrowserPathRuntime";
import { useBrowserPrefixVersions } from "./useBrowserPrefixVersions";
import { useBrowserQueuedUpload } from "./useBrowserQueuedUpload";
import { useBrowserRuntimeData } from "./useBrowserRuntimeData";
import { useBrowserRecursiveObjectListing } from "./useBrowserRecursiveObjectListing";
import { useBrowserSearch } from "./useBrowserSearch";
import { useBrowserSelection } from "./useBrowserSelection";
import { useBrowserObjectNavigation } from "./useBrowserObjectNavigation";
import { useBrowserTransferRuntime } from "./useBrowserTransferRuntime";
import { useBrowserUploadQueue } from "./useBrowserUploadQueue";
import { useBrowserVersionCleanup } from "./useBrowserVersionCleanup";
import { useBrowserVersionActions } from "./useBrowserVersionActions";
import { useBrowserWorkspaceAccountAction } from "./useBrowserWorkspaceAccountAction";
import { useBrowserWorkspaceSidebarBody } from "./useBrowserWorkspaceSidebarBody";
import { createBrowserActionExecution } from "./browserActionExecution";
import { useBrowserActionStates } from "./useBrowserActionStates";
import BrowserContextMenu from "./BrowserContextMenu";
import BrowserObjectDetailsSurface from "./BrowserObjectDetailsSurface";
import BrowserOperationsSurface from "./BrowserOperationsSurface";
import BrowserMobileSelectionActions from "./BrowserMobileSelectionActions";
import BrowserPageDialogs from "./BrowserPageDialogs";
import {
  DEFAULT_FOLDERS_PANEL_WIDTH_PX,
} from "./browserRootUiState";
import type { BrowserPageProps } from "./browserPageContract";
import { getSelectionInfo, normalizePrefix } from "./browserUtils";
import {
  COLUMN_DEFINITIONS,
  SELECTION_COLUMN_WIDTH_PX,
  type BrowserColumnId,
} from "./browserObjectTableModel";
import {
  buildBrowserBucketPresentation,
} from "./browserBucketModel";
import type {
  BrowserItem,
  UploadQueueItem,
} from "./browserTypes";
import { useBrowserI18n } from "./browserI18n";
import { useBrowserListPresentation } from "./useBrowserListPresentation";
import { useBrowserPageRuntimeContext } from "./useBrowserPageRuntimeContext";

const MOBILE_OBJECT_LIST_MEDIA_QUERY = "(max-width: 767px)";

const DEFAULT_STREAMING_ZIP_THRESHOLD_MB = 200;

const browserShellClasses =
  "flex min-h-0 flex-1 flex-col overflow-hidden";
export default function BrowserPage({
  contextIdForApi: contextIdOverride,
  executionContextKind: executionContextKindOverride,
  hasContext: hasContextOverride,
  workspaceSurface: workspaceSurfaceOverride,
  functionalProfile: functionalProfileOverride,
  density: densityOverride,
  capabilityFacts: capabilityFactsOverride,
  lockedBucketName,
  lockedBucketLabel,
  storageEndpointCapabilities,
  allowFoldersPanel = true,
  showPanelToggles = true,
  defaultShowFolders = false,
  onSelectedBucketNameChange,
  onLoadedFilesChange,
  onOpenObjectDetails,
  deletedObjectsOptions,
  refreshToken,
  transferReporter,
}: BrowserPageProps = {}) {
  const { text, intlLocale } = useBrowserI18n();
  const {
    normalizedPath,
    isPortalBrowserSurface,
    isMainBrowserPath,
    isEmbeddedBrowserPath,
    usePortalWorkspaceLabels,
    workspaceNoun,
    selectorWorkspaceNoun,
    selectorWorkspaceNounPlural,
    selectorWorkspaceNounTitle,
    workspaceObjectNounPlural,
    resolvedLockedBucketName,
    showWorkspaceSidebar,
    selectedContext,
    selectedStorageEndpointCapabilities,
    browserContexts,
    storedUser,
    workspaceSurface,
    contextIdForApi,
    hasExecutionContext,
    browserRequestOptions,
    browserRootContextId,
    browserContextKey,
    initialStoredRootUiState,
    resolvedFunctionalProfile,
    resolvedCapabilityFacts,
    isPortalProfile,
    executionContextKind,
    isStorageSpaceContext,
    portalAccountIdForApi,
    isCephAdminContext,
  } = useBrowserPageRuntimeContext({
    contextIdForApi: contextIdOverride,
    executionContextKind: executionContextKindOverride,
    hasContext: hasContextOverride,
    workspaceSurface: workspaceSurfaceOverride,
    functionalProfile: functionalProfileOverride,
    capabilityFacts: capabilityFactsOverride,
    lockedBucketName,
  });
  const canOpenExternalObjectDetails = Boolean(onOpenObjectDetails);
  const {
    close: closeBucketMenu,
    filterInputRef: bucketMenuFilterRef,
    open: showBucketMenu,
    rootRef: bucketMenuRef,
    toggle: toggleBucketMenu,
  } = useBrowserBucketMenu();
  const {
    settings: browserSettings,
    usageError: usageSummaryError,
    usageLoading: usageSummaryLoading,
    usageSummary,
  } = useBrowserRuntimeData({
    contextId: contextIdForApi,
    enabled: hasExecutionContext,
    requestOptions: browserRequestOptions,
    showUsage: showWorkspaceSidebar,
  });
  const [searchParams] = useSearchParams();
  const requestedBucket = useMemo(
    () => searchParams.get("bucket")?.trim() ?? "",
    [searchParams],
  );
  const requestedPrefix = useMemo(
    () => normalizePrefix(searchParams.get("prefix") ?? ""),
    [searchParams],
  );
  const {
    contextSwitchInFlight,
    bucketError,
    bucketFilter,
    bucketMenuItems,
    bucketMenuLoadingMore,
    bucketMenuTotal,
    bucketName,
    bucketTotalCount,
    canLoadMore: canLoadMoreBucketResults,
    loadMore: handleBucketMenuLoadMore,
    loadingBuckets,
    prefix,
    refreshBucketList,
    selectionReady,
    selectBucket,
    setBucketFilter,
    setBucketName,
    setPrefix,
  } = useBrowserBucketCatalog({
    contextId: contextIdForApi,
    contextKey: browserContextKey,
    browserRootContextId,
    enabled: hasExecutionContext,
    isCephAdminContext,
    isMainBrowserPath,
    lockedBucketName: resolvedLockedBucketName,
    onSelectedBucketNameChange,
    requestOptions: browserRequestOptions,
    requestedBucket,
    requestedPrefix,
    searchActive: showBucketMenu || showWorkspaceSidebar,
    usePortalWorkspaceLabels,
  });
  const {
    buttonActionLabel: bucketButtonActionLabel,
    buttonLabel: bucketButtonLabel,
    currentBucket: currentBucketPanelItem,
    detailsByName: bucketDetailsByName,
    displayNameByName: bucketDisplayNameByName,
    selectorNeedsAttention: bucketSelectorNeedsAttention,
    sidebarRows: workspaceSidebarRows,
  } = useMemo(
    () =>
      buildBrowserBucketPresentation({
        activeBucketName: bucketName,
        bucketItems: bucketMenuItems,
        bucketTotalCount,
        hasExecutionContext,
        loadingBuckets,
        lockedBucketLabel,
        lockedBucketName: resolvedLockedBucketName,
        selectorWorkspaceNoun,
        selectorWorkspaceNounPlural,
        text,
        usePortalWorkspaceLabels,
      }),
    [
      bucketMenuItems,
      bucketName,
      bucketTotalCount,
      hasExecutionContext,
      loadingBuckets,
      lockedBucketLabel,
      resolvedLockedBucketName,
      selectorWorkspaceNoun,
      selectorWorkspaceNounPlural,
      text,
      usePortalWorkspaceLabels,
    ],
  );
  const {
    adjustFoldersPanelWidth,
    canUseFoldersPanel,
    foldersPanelResizeActive,
    isFoldersPanelVisible,
    layoutContainerRef,
    layoutTemplateColumns,
    resolvedFoldersWidth,
    resetFoldersPanelWidth,
    showFolders,
    startFoldersPanelResize,
    toggleFoldersPanel,
  } = useBrowserPanelLayout({
    allowFoldersPanel,
    initialFoldersPanelWidthPx:
      initialStoredRootUiState?.foldersPanelWidthPx ??
      DEFAULT_FOLDERS_PANEL_WIDTH_PX,
    initialShowFolders: isMainBrowserPath
      ? (initialStoredRootUiState?.showFolders ?? defaultShowFolders)
      : defaultShowFolders,
    persistLayout: isMainBrowserPath,
  });
  const {
    activeColumnResize,
    backendSortBy,
    canConfigureColumns: canConfigureRootBrowserColumns,
    canConfigureDensity: canConfigureRootBrowserDensity,
    compactMode,
    effectiveVisibleColumns,
    headerPaddingClasses: headerPadding,
    iconBoxClasses,
    nameGapClasses,
    primaryItemButtonHeightClasses,
    resetColumnWidth,
    resetVisibleColumns: handleResetVisibleColumns,
    rowCellClasses,
    rowHeightClasses,
    setCompactMode,
    sortDirection,
    sortId,
    sortKey,
    startColumnResize,
    tableLayout,
    toggleSort: handleSortToggle,
    toggleVisibleColumn: handleToggleVisibleColumn,
    visibleColumnSet,
  } = useBrowserObjectPresentation({
    canOpenExternalObjectDetails,
    capabilityFacts: resolvedCapabilityFacts,
    densityOverride,
    functionalProfile: resolvedFunctionalProfile,
    initialStoredDensity: initialStoredRootUiState?.density,
    isMainBrowserPath,
    isPortalProfile,
  });
  const isMobileViewport = useMediaQuery(MOBILE_OBJECT_LIST_MEDIA_QUERY);
  const {
    setStatusMessage,
    setWarningMessage,
    statusMessage,
    warningMessage,
  } = useBrowserNotices({
    scopeKey: JSON.stringify([contextIdForApi, bucketName, prefix]),
  });
  const copyDialogModal = useBrowserCopyDialog({ onStatus: setStatusMessage });
  const openCopyDialog = copyDialogModal.open;
  const openSseCustomerKeyCopyDialog = copyDialogModal.openSseCustomerKey;
  const {
    activeSearchStatusChips,
    changeSearchScope,
    clearSearchFilters,
    closeSearchOptionsMenu,
    filter,
    hasActiveSearchFilters,
    hasAdvancedSearchOptionsActive,
    hasSearchQuery,
    isSearchingInWholeBucket,
    searchCaseSensitive,
    searchControlRef,
    searchExactMatch,
    searchOptionsButtonRef,
    searchOptionsMenuRef,
    searchRecursive,
    searchScope,
    setFilter,
    setSearchCaseSensitive,
    setSearchExactMatch,
    setSearchRecursive,
    setStorageFilter,
    setTypeFilter,
    showSearchOptionsMenu,
    storageFilter,
    toggleSearchOptionsMenu,
    typeFilter,
  } = useBrowserSearch({
    isPortalProfile,
    scopeKey: JSON.stringify([bucketName, prefix]),
  });
  const {
    hideDeletedObjects,
    showDeletedObjects,
    showFolderItems,
    toggleDeletedObjects,
    toggleFolderItems,
  } = useBrowserListingVisibility({
    deletedObjectsOptions,
  });
  const {
    canLoadMore: canLoadMoreObjectResults,
    deletedObjects,
    deletedObjectsIsTruncated,
    deletedPrefixes,
    isVersioningEnabled,
    versioningResolved,
    loadMore: handleLoadMoreObjectResults,
    loadObjects,
    objects,
    objectsIsTruncated,
    objectsIssue,
    objectsLoading,
    objectsLoadingMore,
    prefixes,
    setShowObjectsIssueTechnicalDetails,
    showObjectsIssueTechnicalDetails,
  } = useBrowserObjectListing({
    contextId: contextIdForApi,
    contextSwitchInFlight,
    bucketName,
    caseSensitive: searchCaseSensitive,
    enabled: hasExecutionContext,
    exactMatch: searchExactMatch,
    filter,
    onWarning: setWarningMessage,
    prefix,
    recursive: searchRecursive,
    requestOptions: browserRequestOptions,
    searchScope,
    showDeletedObjects,
    sortBy: backendSortBy,
    sortDirection,
    sortId,
    storageFilter,
    typeFilter,
  });
  const currentBucketUnavailable = objectsIssue?.kind === "access_denied";
  const confirmDialogModal = useBrowserConfirmDialog();
  const openConfirmDialog = confirmDialogModal.open;
  const requestDiscardDrawerChanges = useCallback(
    (onConfirm: () => void) => {
      openConfirmDialog({
        title: text("Discard changes?"),
        message:
          text("You have unapplied changes in the open details drawer. Continuing will discard them."),
        confirmLabel: text("Discard changes"),
        tone: "danger",
        onConfirm,
      });
    },
    [openConfirmDialog, text],
  );
  const {
    bucketName: configBucketName,
    closeBucket: closeBucketConfigurationDrawer,
    closeObject: closeObjectDetailsDrawer,
    hasUnsavedChanges: hasUnsavedDrawerChanges,
    objectTarget: objectDetailsTarget,
    openBucket: openBucketConfigurationTarget,
    openObject: openObjectDetailsTarget,
    requestTransition: requestDetailsDrawerTransition,
    setBucketDirty: setBucketConfigurationDirty,
    setObjectDirty: setObjectDetailsDirty,
  } = useBrowserDetailsDrawerState({
    onRequestDiscardChanges: requestDiscardDrawerChanges,
    scopeKey: JSON.stringify([contextIdForApi, bucketName, prefix]),
    versioningEnabled: isStorageSpaceContext || isVersioningEnabled,
  });
  const [uploadQueue, setUploadQueue] = useState<UploadQueueItem[]>([]);
  const {
    cancelCopyDetails,
    cancelDeleteDetails,
    cancelDownloadDetails,
    cancelOperation,
    cancelOperationController,
    clearOperationController,
    completeOperation,
    copyDetails,
    createOperationController,
    deleteDetails,
    downloadDetails,
    isOperationAborted,
    operations,
    recordCompletedActivity: recordRegisteredActivity,
    setCopyDetails,
    setDeleteDetails,
    setDownloadDetails,
    setOperations,
    startOperation: startRegisteredOperation,
    updateOperation,
  } = useBrowserOperationRegistry();
  const operationOverview = useBrowserOperationOverview({
    operations,
    setOperations,
    uploadQueue,
    downloadDetails,
    setDownloadDetails,
    deleteDetails,
    setDeleteDetails,
    copyDetails,
    setCopyDetails,
    startOperation: startRegisteredOperation,
    recordCompletedActivity: recordRegisteredActivity,
    setStatusMessage,
  });
  const {
    hasOperationsPanelContent,
    hasPendingOperations,
    openOperationsDetailsModal,
    operationsPanelTotalCount,
    recordCompletedActivity,
    showOperationsBar,
    showOperationsDetailsModal,
    startOperation,
  } = operationOverview;
  const objectsListViewportRef = useRef<HTMLDivElement | null>(null);
  const effectiveCaps =
    storageEndpointCapabilities === undefined
      ? selectedStorageEndpointCapabilities
      : storageEndpointCapabilities;
  const bucketManagementEnabled =
    normalizedPath.endsWith("/browser") &&
    !isEmbeddedBrowserPath &&
    resolvedFunctionalProfile === "advanced";
  const bucketConfigurationEnabled =
    resolvedFunctionalProfile === "advanced";
  const {
    accessBadge,
    activateSseCustomerKey,
    canGenerateSseCustomerKey,
    clearSseCustomerKey,
    closeSseCustomerModal,
    corsActionPopoverRef,
    corsActionTriggerRef,
    corsFixing,
    corsInformation,
    downloadParallelism,
    generateSseCustomerKey,
    getSseCustomerKeyForScope,
    handleEnsureCors,
    hasCorsAction,
    openSseCustomerModal,
    otherOperationsParallelism,
    presignObjectRequest,
    presignPartRequest,
    proxyAllowed,
    setCorsFixError,
    setCorsStatus,
    showCorsActionPopover,
    showSseControls,
    showSseCustomerModal,
    sseActive,
    sseCustomerDraftDirty,
    sseCustomerKeyBase64,
    sseCustomerKeyError,
    sseCustomerKeyInput,
    sseCustomerKeyNotice,
    sseCustomerKeyVisible,
    toggleCorsActionPopover,
    toggleSseCustomerKeyVisibility,
    uiOrigin,
    updateSseCustomerKeyInput,
    uploadMode,
    uploadParallelism,
    useProxyTransfers,
    warnings,
  } = useBrowserTransferRuntime({
    browserSettings,
    bucketName,
    contextIdForApi,
    contextSwitchInFlight,
    executionContextKind,
    functionalProfile: resolvedFunctionalProfile,
    hasExecutionContext,
    onManualSseKeyCopyRequired: openSseCustomerKeyCopyDialog,
    requestOptions: browserRequestOptions,
    setStatusMessage,
    storageEndpointCapabilities: effectiveCaps,
    warningMessage,
  });
  const {
    items,
    listItems,
    normalizedPrefix,
    searchableStorageClasses,
  } = useBrowserListPresentation({
    deletedObjects,
    deletedPrefixes,
    objects,
    prefix,
    prefixes,
    searchScope,
    setStorageFilter,
    showFolderItems,
    storageFilter,
  });
  const { copyPath: handleCopyPath, copyUrl: handleCopyUrl } =
    useBrowserCopyActions({
      bucketName,
      enabled: hasExecutionContext,
      onFallback: openCopyDialog,
      onStatus: setStatusMessage,
      onWarning: setWarningMessage,
      presignObject: presignObjectRequest,
      sseActive,
    });
  useEffect(() => {
    if (!versioningResolved || isVersioningEnabled) return;
    hideDeletedObjects();
  }, [hideDeletedObjects, isVersioningEnabled, versioningResolved]);

  const {
    loadTreeChildren,
    toggleTreeNode: handleToggleTreeNode,
    treeRootNode,
  } = useBrowserFolderTree({
    contextId: contextIdForApi,
    contextSwitchInFlight,
    bucketName,
    currentBucketUnavailable,
    enabled: hasExecutionContext && isFoldersPanelVisible,
    onWarning: setWarningMessage,
    prefix,
    requestOptions: browserRequestOptions,
  });
  const {
    allSelected,
    handleItemCheckboxClick,
    handleListBackgroundClick,
    handleListKeyDown: handleSelectionKeyDown,
    prepareItemActionsMenu,
    prepareItemContextMenu,
    removeItemsFromSelection,
    selectAllItems,
    selectableListItems,
    selectedCount,
    selectedIds,
    selectedItems,
    selectedSet,
    toggleAllSelection,
  } = useBrowserSelection({
    items,
    listItems,
    scopeKey: JSON.stringify([contextIdForApi, bucketName, prefix]),
  });
  const {
    closeContextMenu,
    contextMenu,
    contextMenuRef,
    handleHeaderContextMenu,
    handleItemActionsButtonClick,
    handleItemContextMenu,
    handlePathContextMenu,
  } = useBrowserContextMenu({
    headerConfigurationEnabled: isMainBrowserPath,
    prepareItemActionsMenu,
    prepareItemContextMenu,
  });

  const {
    breadcrumbs,
    canGoUp,
    currentPath,
    editor: {
      activeSuggestionIndex: pathSuggestionIndex,
      applySuggestion: applyPathSuggestion,
      commit: commitPathDraft,
      editing: isEditingPath,
      handleKeyDown: handlePathKeyDown,
      inputRef: pathInputRef,
      setActiveSuggestionIndex: setPathSuggestionIndex,
      setValue: setPathDraft,
      startEditing: startEditingPath,
      suggestions: pathSuggestions,
      suggestionsLoading: pathSuggestionsLoading,
      value: pathDraft,
    },
    goUp: handleGoUp,
    selectPrefix: handleSelectPrefix,
  } = useBrowserPathRuntime({
    contextId: contextIdForApi,
    bucketName,
    prefix,
    localPrefixes: prefixes,
    enabled: hasExecutionContext,
    requestOptions: browserRequestOptions,
    requestTransition: requestDetailsDrawerTransition,
    setPrefix,
    selectionReady,
    contextSwitchInFlight,
    normalizedPath,
    contextKey: browserContextKey,
    lockedBucketName: resolvedLockedBucketName,
  });
  const {
    createPublicLinkForItem,
    openItemDetails,
    openItemPrimaryAction,
    openObjectDetails,
    openPropertiesForItem,
    previewItem: handlePreviewItem,
    previewNavigation,
  } = useBrowserObjectNavigation({
    bucketName,
    functionalProfile: resolvedFunctionalProfile,
    isStorageSpaceContext,
    listItems,
    objectDetailsTarget,
    objectsListViewportRef,
    onLoadedFilesChange,
    onOpenFolder: handleSelectPrefix,
    onOpenObjectDetails,
    openObjectDetailsTarget,
    requestDetailsDrawerTransition,
    setWarningMessage,
    versioningEnabled: isVersioningEnabled,
  });

  const lazyColumnCache = useBrowserLazyColumns({
    contextId: contextIdForApi,
    bucketName,
    enabled: hasExecutionContext,
    items: listItems,
    metadataColumnsVisible: tableLayout.lazyMetadataColumnsVisible,
    prefix,
    requestOptions: browserRequestOptions,
    sseCustomerKeyBase64,
    tagsColumnVisible: tableLayout.lazyTagsColumnsVisible,
    viewportRef: objectsListViewportRef,
  });
  const {
    loadMoreSentinelRef: bucketPanelLoadMoreSentinelRef,
    panelViewportRef: bucketPanelViewportRef,
  } = useBrowserBucketPanelViewport({
    activeBucketName: bucketName,
    canLoadMore: canLoadMoreBucketResults,
    enabled: showWorkspaceSidebar,
    onLoadMore: handleBucketMenuLoadMore,
  });
  const workspaceAccountAction = useBrowserWorkspaceAccountAction({
    selectedContext,
    contextIdForApi,
    isPortalBrowserSurface,
  });

  const prefixVersionsModal = useBrowserPrefixVersions({
    contextId: contextIdForApi,
    bucketName,
    contextEnabled: hasExecutionContext,
    onWarning: setWarningMessage,
    prefix: normalizedPrefix,
    requestOptions: browserRequestOptions,
    versioningEnabled: isVersioningEnabled,
  });
  const openPrefixVersions = prefixVersionsModal.open;
  const refreshPrefixVersionsIfVisible = prefixVersionsModal.refreshIfVisible;
  const selectionInfo = getSelectionInfo(selectedItems);
  const selectionFiles = selectionInfo.files;
  const selectionPrimary = selectionInfo.primary;

  const {
    refreshAfterUpload: refreshUploadedListing,
    refreshCurrentListing,
    refreshNow: refreshObjectsNow,
    reload: reloadObjects,
    requestRefresh: requestObjectsRefresh,
  } = useBrowserListingRefresh({
    bucketName,
    contextKey: browserContextKey,
    enabled: hasExecutionContext,
    loadObjects,
    loadTreeChildren,
    prefix,
    refreshVisibleVersions: refreshPrefixVersionsIfVisible,
    refreshToken,
  });

  const listAllObjectsForPrefix = useBrowserRecursiveObjectListing({
    contextId: contextIdForApi,
    bucketName,
    enabled: hasExecutionContext,
    requestOptions: browserRequestOptions,
  });



  const {
    canPaste: canPasteInFunctionalProfile,
    clipboard,
    copy: handleCopyItems,
    cut: handleCutItems,
    paste: handlePasteItems,
  } = useBrowserClipboard({
    contextId: contextIdForApi,
    bucketName,
    cancelCopyDetails,
    clearOperationController,
    completeOperation,
    createOperationController,
    enabled: hasExecutionContext,
    functionalProfile: resolvedFunctionalProfile,
    getSseCustomerKeyForScope,
    listAllObjectsForPrefix,
    normalizedPrefix,
    onRefreshNow: refreshObjectsNow,
    onStatus: setStatusMessage,
    onWarning: setWarningMessage,
    parallelism: otherOperationsParallelism,
    proxyAllowed,
    requestOptions: browserRequestOptions,
    setCopyDetails,
    showOperations: showOperationsBar,
    startOperation,
    uiOrigin,
    updateOperation,
  });

  const copyUrlDisabledReason = "Copy URL is disabled in SSE-C mode.";
  const {
    pathActionStates,
    selectionActionStates,
    resolveItemActionStates,
    resolveSelectionActionStates,
    toolbar: {
      canUploadFiles: toolbarCanUploadFiles,
      canUploadFolder: toolbarCanUploadFolder,
      canCreateFolder: toolbarCanCreateFolder,
      canDownload: toolbarCanDownload,
      canOpen: toolbarCanOpen,
      canCopy: toolbarCanCopy,
      canDelete: toolbarCanDelete,
      pathActions: toolbarPathActions,
      selectionActions: toolbarSelectionActions,
      selectionFullActions: toolbarSelectionFullActions,
      hasSelectionActions: hasToolbarSelectionActions,
      hasColumnsSection: hasToolbarColumnsSection,
    },
  } = useBrowserActionStates({
    bucketName,
    hasExecutionContext,
    versioningEnabled: isVersioningEnabled,
    canPaste: canPasteInFunctionalProfile,
    clipboardMode: clipboard?.mode ?? null,
    currentPath,
    showFolderItems,
    showDeletedObjects,
    restorePrefixAvailable: Boolean(deletedObjectsOptions?.onRestorePrefix),
    refreshPending: objectsLoading,
    functionalProfile: resolvedFunctionalProfile,
    capabilityFacts: resolvedCapabilityFacts,
    bucketConfigurationAvailable: bucketConfigurationEnabled,
    bucketConfigurationReadOnly: isPortalBrowserSurface,
    selectionItems: selectedItems,
    copyUrlDisabled: sseActive,
    copyUrlDisabledReason,
    publicLinkAvailable:
      isPortalProfile &&
      resolvedCapabilityFacts.canCreatePublicLinks &&
      canOpenExternalObjectDetails,
    restoreObjectAvailable: Boolean(deletedObjectsOptions?.onRestoreObject),
    uploadAvailable: uploadMode !== "unavailable",
    uploadDisabledReason:
      "Uploads are unavailable with the current Browser transfer settings.",
  });
  const restoreDeletedItem = (item: BrowserItem) => {
    if (!item.isDeleted || !deletedObjectsOptions?.onRestoreObject) return;
    deletedObjectsOptions.onRestoreObject({
      bucketName,
      key: item.key,
      name: item.name || item.key,
      deletedAt:
        item.modifiedAt != null ? new Date(item.modifiedAt).toISOString() : null,
      deleteMarkerVersionId: item.deleteMarkerVersionId,
    });
  };

  const handleItemNameClick = (
    event: ReactMouseEvent<HTMLElement>,
    item: BrowserItem,
  ) => {
    if (event.detail > 1) return;
    openItemPrimaryAction(item);
  };

  const handleListKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    handleSelectionKeyDown(event, openItemPrimaryAction);
  };

  const createBucketModal = useBrowserCreateBucket({
    contextIdForApi,
    currentBucketName: bucketName,
    enabled: bucketManagementEnabled,
    hasContext: hasExecutionContext,
    requestOptions: browserRequestOptions,
    uiOrigin,
    onCreated: async (createdBucketName) => {
      await refreshBucketList({ preferredBucket: createdBucketName });
    },
    setCorsError: setCorsFixError,
    setCorsStatus,
    setStatusMessage,
  });
  const openCreateBucketForm = createBucketModal.open;
  const {
    openBucketConfiguration: openBucketConfigurationDrawer,
    openCreateBucket: openCreateBucketDialog,
    selectBucketFromMenu: handleBucketChange,
  } = useBrowserBucketInteractions({
    bucketConfigurationEnabled,
    bucketManagementEnabled,
    closeBucketMenu,
    openBucketConfigurationTarget,
    openCreateBucketForm,
    requestDetailsDrawerTransition,
    selectBucket,
    setBucketFilter,
  });

  const {
    accountUser,
    apply: applyBrowserFavorite,
    busy: browserFavoritesBusy,
    canToggleCurrent: canToggleCurrentFavorite,
    contextLabels: favoriteContextLabels,
    current: currentFavorite,
    error: browserFavoritesError,
    favorites: browserFavoriteItems,
    isCurrentFavorite,
    removeLocation: removeBrowserFavoriteLocation,
    toggleCurrent: toggleCurrentFavorite,
    unavailable: unavailableBrowserFavorites,
  } = useBrowserFavoritesRuntime({
    storedUser,
    contexts: browserContexts,
    bucketName,
    bucketLabel: isStorageSpaceContext
      ? bucketDisplayNameByName.get(bucketName)
      : undefined,
    prefix: normalizedPrefix,
    isMainBrowserPath,
    contextId: contextIdForApi,
    lockedBucket: resolvedLockedBucketName,
    requestTransition: requestDetailsDrawerTransition,
    setBucketName,
    setPrefix,
    onStatus: setStatusMessage,
    onWarning: setWarningMessage,
  });

  useBrowserWorkspaceSidebarBody({
    enabled: showWorkspaceSidebar,
    favorites: {
      accountUser,
      bucketDetailsByName: isStorageSpaceContext ? bucketDetailsByName : undefined,
      bucketLabels: isStorageSpaceContext ? bucketDisplayNameByName : undefined,
      busy: browserFavoritesBusy,
      contextLabels: favoriteContextLabels,
      current: currentFavorite,
      error: browserFavoritesError,
      favorites: browserFavoriteItems,
      onApply: applyBrowserFavorite,
      onRemove: removeBrowserFavoriteLocation,
      unavailable: unavailableBrowserFavorites,
    },
    sidebar: {
      isPortalContext: isPortalBrowserSurface,
      rows: workspaceSidebarRows,
      activeBucketName: bucketName,
      bucketFilter,
      loadingBuckets,
      bucketRefreshEnabled:
        hasExecutionContext && selectionReady && !contextSwitchInFlight,
      bucketError,
      bucketManagementEnabled,
      canLoadMore: canLoadMoreBucketResults,
      bucketMenuLoadingMore,
      bucketMenuTotal,
      bucketTotalCount,
      usageSummary,
      usageLoading: usageSummaryLoading,
      usageError: usageSummaryError,
      onBucketFilterChange: setBucketFilter,
      onRetryBuckets: () => void refreshBucketList({ forceRefresh: true }),
      onCreateBucket: openCreateBucketDialog,
      onSelectBucket: handleBucketChange,
      onLoadMore: handleBucketMenuLoadMore,
      workspaceAccountAction,
    },
    panelViewportRef: bucketPanelViewportRef,
    loadMoreSentinelRef: bucketPanelLoadMoreSentinelRef,
  });

  const handleRefresh = () => {
    if (!hasExecutionContext) return;
    if (!bucketName) {
      void refreshBucketList();
      return;
    }
    void refreshCurrentListing();
  };

  const handleBrowserFolderCreated = async ({
    name,
    prefix: createdFolderPrefix,
  }: {
    name: string;
    prefix: string;
  }) => {
    recordCompletedActivity("Created", `${bucketName}/${createdFolderPrefix}`);
    setStatusMessage(text("Folder {name} created", { name }));
    await loadObjects({ prefixOverride: prefix });
    loadTreeChildren(prefix);
  };
  const createFolderModal = useBrowserCreateFolder({
    contextIdForApi,
    bucketName,
    hasContext: hasExecutionContext,
    parentPrefix: normalizedPrefix,
    requestOptions: browserRequestOptions,
    onCreated: handleBrowserFolderCreated,
  });
  const handleNewFolder = createFolderModal.open;

  const openObjectVersionsModal = (item: BrowserItem) => {
    openObjectDetails(item, "versions");
  };

  const startQueuedUpload = useBrowserQueuedUpload({
    clearOperationController,
    completeOperation,
    createOperationController,
    onStatus: setStatusMessage,
    onWarning: setWarningMessage,
    presignObject: presignObjectRequest,
    presignPart: presignPartRequest,
    requestOptions: browserRequestOptions,
    sseCustomerKeyBase64,
    startOperation,
    transferReporter,
    updateOperation,
    uploadMode,
  });

  const {
    cancelUploadGroup,
    dragging,
    fileInputRef,
    folderInputRef,
    handleDragEnter,
    handleDragLeave,
    handleDragOver,
    handleDrop,
    handleFileInputChange,
    handleFolderInputChange,
    removeQueuedUpload,
  } = useBrowserUploadQueue({
    contextId: contextIdForApi,
    bucketName,
    cancelOperationController,
    enabled: hasExecutionContext && uploadMode !== "unavailable",
    normalizedPrefix,
    onRefreshListing: refreshUploadedListing,
    onShowOperations: showOperationsBar,
    onStatus: setStatusMessage,
    onWarning: setWarningMessage,
    operations,
    parallelism: uploadParallelism,
    prefix,
    setUploadQueue,
    startUpload: startQueuedUpload,
    workspaceNoun,
  });

  const multipartUploadsModal = useBrowserMultipartUploads({
    contextIdForApi,
    bucketName,
    hasContext: hasExecutionContext,
    requestOptions: browserRequestOptions,
    requestConfirmation: openConfirmDialog,
    setStatusMessage,
    setWarningMessage,
  });
  const openMultipartUploadsModal = multipartUploadsModal.open;

  const bulkAttributesModal = useBrowserBulkAttributes({
    contextId: contextIdForApi,
    bucketName,
    clearOperationController,
    completeOperation,
    createOperationController,
    currentPath,
    enabled: hasExecutionContext,
    listAllObjectsForPrefix,
    onRefresh: requestObjectsRefresh,
    onRefreshNow: refreshObjectsNow,
    onStatus: setStatusMessage,
    onWarning: setWarningMessage,
    parallelism: otherOperationsParallelism,
    prefix,
    requestOptions: browserRequestOptions,
    showOperations: showOperationsBar,
    startOperation,
    updateOperation,
  });
  const openBulkAttributesModal = bulkAttributesModal.show;

  const {
    deleteObjectsInBatches,
    remove: handleDeleteItems,
  } = useBrowserDeleteItems({
    contextId: contextIdForApi,
    bucketName,
    cancelDeleteDetails,
    clearOperationController,
    completeOperation,
    createOperationController,
    currentPath,
    enabled: hasExecutionContext,
    isOperationAborted,
    listAllObjectsForPrefix,
    onConfirm: openConfirmDialog,
    onProcessed: removeItemsFromSelection,
    onRefresh: reloadObjects,
    onRefreshNow: refreshObjectsNow,
    onStatus: setStatusMessage,
    onWarning: setWarningMessage,
    parallelism: otherOperationsParallelism,
    prefix,
    requestOptions: browserRequestOptions,
    setDeleteDetails,
    showOperations: showOperationsBar,
    startOperation,
    updateOperation,
  });

  const bulkRestoreModal = useBrowserBulkRestore({
    contextId: contextIdForApi,
    bucketName,
    clearOperationController,
    completeOperation,
    createOperationController,
    currentPath,
    deleteObjectsInBatches,
    enabled: hasExecutionContext,
    isOperationAborted,
    listAllObjectsForPrefix,
    normalizedPrefix,
    onRefresh: requestObjectsRefresh,
    onRefreshNow: refreshObjectsNow,
    onStatus: setStatusMessage,
    parallelism: otherOperationsParallelism,
    prefix,
    requestOptions: browserRequestOptions,
    showOperations: showOperationsBar,
    startOperation,
    updateOperation,
    versioningEnabled: isVersioningEnabled,
  });
  const openBulkRestoreModal = bulkRestoreModal.show;

  const cleanupModal = useBrowserVersionCleanup({
    contextId: contextIdForApi,
    bucketName,
    clearOperationController,
    completeOperation,
    createOperationController,
    currentPath,
    enabled: hasExecutionContext,
    isOperationAborted,
    normalizedPrefix,
    onRefresh: requestObjectsRefresh,
    onRefreshNow: refreshObjectsNow,
    onStatus: setStatusMessage,
    prefix,
    requestOptions: browserRequestOptions,
    showOperations: showOperationsBar,
    startOperation,
    versioningEnabled: isVersioningEnabled,
  });
  const openCleanupModal = cleanupModal.show;

  const {
    archivePreparation,
    cancelArchivePreparation,
    downloadFolder: handleDownloadFolder,
    downloadArchive,
    downloadItems: handleDownloadItems,
    downloadTarget: handleDownloadTarget,
    downloadVersion: handleDownloadVersion,
    savePreparedArchive,
  } = useBrowserDownloads({
    contextId: contextIdForApi,
    bucketName,
    cancelDownloadDetails,
    clearOperationController,
    completeOperation,
    createOperationController,
    currentPath,
    enabled: hasExecutionContext,
    listAllObjectsForPrefix,
    onOpenDeletedItemVersions: (item) => openObjectDetails(item, "versions"),
    onStatus: setStatusMessage,
    onWarning: setWarningMessage,
    parallelism: downloadParallelism,
    presignDownload: presignObjectRequest,
    requestOptions: browserRequestOptions,
    setDownloadDetails,
    showOperations: showOperationsBar,
    sseActive,
    sseCustomerKeyBase64,
    startOperation,
    streamingZipThresholdMb:
      browserSettings?.streaming_zip_threshold_mb ??
      DEFAULT_STREAMING_ZIP_THRESHOLD_MB,
    transferReporter,
    updateOperation,
    useProxyTransfers,
    versioningEnabled: isVersioningEnabled,
  });

  const keyboardShortcutsBlocked =
    Boolean(objectDetailsTarget) ||
    Boolean(archivePreparation) ||
    createFolderModal.showModal ||
    bulkAttributesModal.open ||
    bulkRestoreModal.open ||
    showOperationsDetailsModal ||
    showSseCustomerModal ||
    cleanupModal.open ||
    prefixVersionsModal.visible ||
    multipartUploadsModal.showModal ||
    Boolean(confirmDialogModal.dialog) ||
    Boolean(copyDialogModal.dialog);
  useBrowserKeyboardShortcuts({
    blocked: keyboardShortcutsBlocked,
    canCopyAndCut:
      resolvedFunctionalProfile !== "portal" &&
      resolvedCapabilityFacts.canWriteObjects,
    canPaste: canPasteInFunctionalProfile,
    enabled: hasExecutionContext && Boolean(bucketName),
    hasSelectableItems: selectableListItems.length > 0,
    onCopy: handleCopyItems,
    onCut: handleCutItems,
    onEditPath: startEditingPath,
    onPaste: handlePasteItems,
    onSelectAll: selectAllItems,
    selectedItems,
  });

  const {
    remove: handleDeleteVersion,
    restore: handleRestoreVersion,
  } = useBrowserVersionActions({
    contextId: contextIdForApi,
    bucketName,
    clearOperationController,
    completeOperation,
    createOperationController,
    enabled: hasExecutionContext,
    isOperationAborted,
    onConfirm: openConfirmDialog,
    onRefreshListing: refreshCurrentListing,
    onRefreshVersions: async () => undefined,
    onStatus: setStatusMessage,
    onWarning: setWarningMessage,
    requestOptions: browserRequestOptions,
    startOperation,
    versioningEnabled: isVersioningEnabled,
  });

  const { runItemAction, runPathAction, runSelectionAction } =
    createBrowserActionExecution({
      pathActionStates,
      selectionActionStates,
      resolveItemActionStates,
      pathHandlers: {
        uploadFiles: () => fileInputRef.current?.click(),
        uploadFolder: () => folderInputRef.current?.click(),
        newFolder: handleNewFolder,
        paste: handlePasteItems,
        versions: openPrefixVersions,
        restoreToDate: () => openBulkRestoreModal([]),
        cleanOldVersions: openCleanupModal,
        multipartUploads: openMultipartUploadsModal,
        configureBucket: () => openBucketConfigurationDrawer(bucketName),
        details: () => {
          if (resolvedFunctionalProfile !== "advanced" || !bucketName) return;
          const pathItem: BrowserItem = {
            id: `path:${bucketName}:${normalizedPrefix}`,
            key: normalizedPrefix,
            name: breadcrumbs.at(-1)?.label ?? "Bucket root",
            type: "folder",
            size: "-",
            modified: "-",
            owner: "-",
          };
          requestDetailsDrawerTransition(() => {
            openObjectDetailsTarget(pathItem, "details");
          });
        },
        copyPath: () => handleCopyPath(currentPath),
        refresh: handleRefresh,
        restore: () =>
          deletedObjectsOptions?.onRestorePrefix?.({
            bucketName,
            key: normalizedPrefix,
            name: breadcrumbs.at(-1)?.label ?? normalizedPrefix,
          }),
        toggleShowFolders: toggleFolderItems,
        toggleShowDeleted: toggleDeletedObjects,
      },
      itemHandlers: {
        downloadArchive,
        downloadFolder: handleDownloadFolder,
        downloadItems: handleDownloadItems,
        openDetails: openItemDetails,
        openVersions: openObjectVersionsModal,
        openProperties: openPropertiesForItem,
        openItem: openItemPrimaryAction,
        previewItem: handlePreviewItem,
        downloadTarget: handleDownloadTarget,
        createPublicLink: createPublicLinkForItem,
        restoreDeletedItem,
        copyUrl: handleCopyUrl,
        copyItems: handleCopyItems,
        cutItems: handleCutItems,
        openBulkAttributes: openBulkAttributesModal,
        openBulkRestore: openBulkRestoreModal,
        deleteItems: handleDeleteItems,
      },
      selection: {
        items: selectedItems,
        files: selectionFiles,
        primary: selectionPrimary,
        isSearchingInWholeBucket,
        normalizedPrefix,
      },
      onItemActionRejected: (reason) => {
        setWarningMessage(text(reason));
      },
    });

  useBrowserLeaveGuard({
    hasPendingOperations,
    hasUnsavedChanges: hasUnsavedDrawerChanges,
    archiveInventoryActive: archivePreparation?.phase === "inventorying",
  });
  const showFolderToggle = showPanelToggles && canUseFoldersPanel;
  const isActionBarVisible = selectedCount > 0;
  const showContextToolbarActions = !isActionBarVisible;
  const browserChromeShellClasses = isMobileViewport
    ? "relative z-20 shrink-0 pb-1.5"
    : "relative z-20 shrink-0 pb-2";
  const browserContentShellClasses = isMobileViewport
    ? "relative z-0 flex min-h-0 flex-1 flex-col overflow-hidden"
    : "relative z-0 flex min-h-0 flex-1 flex-col overflow-hidden pb-3";
  const toolbarSelectionSummary = text("{count} selected", { count: selectedCount.toLocaleString(intlLocale) });
  const hasToolbarOperationsAction = hasOperationsPanelContent;
  const hasToolbarStatusSection = Boolean(accessBadge) || hasToolbarOperationsAction;
  const toolbarColumnsSummary = text("{count}/{total} visible", { count: effectiveVisibleColumns.length, total: COLUMN_DEFINITIONS.length });
  const handleToolbarDownload = () => {
    runSelectionAction("download");
  };
  const handleToolbarOpen = () => {
    runSelectionAction("open");
  };

  const renderNameHeaderContent = () => (
    <BrowserObjectSearchHeader
      rootRef={searchControlRef}
      optionsButtonRef={searchOptionsButtonRef}
      optionsMenuRef={searchOptionsMenuRef}
      advancedOptionsEnabled={resolvedFunctionalProfile === "advanced"}
      optionsOpen={showSearchOptionsMenu}
      filter={filter}
      objectNounPlural={workspaceObjectNounPlural}
      nameSortActive={sortKey === "name"}
      sortDirection={sortDirection}
      advancedOptionsActive={hasAdvancedSearchOptionsActive}
      hasSearchQuery={hasSearchQuery}
      searchScope={searchScope}
      recursive={searchRecursive}
      exactMatch={searchExactMatch}
      caseSensitive={searchCaseSensitive}
      typeFilter={typeFilter}
      storageFilter={storageFilter}
      storageClasses={searchableStorageClasses}
      canReset={hasActiveSearchFilters}
      onSortName={() => handleSortToggle("name")}
      onFilterChange={setFilter}
      onToggleOptions={toggleSearchOptionsMenu}
      onScopeChange={changeSearchScope}
      onRecursiveChange={setSearchRecursive}
      onExactMatchChange={setSearchExactMatch}
      onCaseSensitiveChange={setSearchCaseSensitive}
      onTypeFilterChange={setTypeFilter}
      onStorageFilterChange={setStorageFilter}
      onClear={clearSearchFilters}
      onClose={closeSearchOptionsMenu}
    />
  );


  return (
    <div
      className={
        isMobileViewport
          ? "flex h-full min-h-0 flex-1 flex-col gap-2 overflow-hidden"
          : "flex h-full min-h-0 flex-1 flex-col gap-3 overflow-hidden"
      }
    >
      {isEmbeddedBrowserPath ? (
        <h2 className="sr-only">{isPortalBrowserSurface ? text("Portal browser") : text("Browser")}</h2>
      ) : (
        <h1 className="sr-only">{isPortalBrowserSurface ? text("Portal browser") : text("Browser")}</h1>
      )}
      <div className="flex min-h-0 flex-1 gap-3 overflow-hidden">
        <div className={browserShellClasses}>
        <div className={browserChromeShellClasses}>
          <BrowserToolbar
            compactMode={compactMode}
            mobileViewport={isMobileViewport}
            showBucketSelector={
              !(
                isPortalBrowserSurface &&
                isEmbeddedBrowserPath &&
                resolvedLockedBucketName
              )
            }
            bucketSelector={{
              rootRef: bucketMenuRef,
              filterInputRef: bucketMenuFilterRef,
              lockedBucketName: resolvedLockedBucketName,
              hasContext: hasExecutionContext,
              open: showBucketMenu,
              buttonLabel: bucketButtonLabel,
              buttonActionLabel: bucketButtonActionLabel,
              needsAttention: bucketSelectorNeedsAttention,
              workspaceNoun: selectorWorkspaceNoun,
              workspaceNounPlural: selectorWorkspaceNounPlural,
              workspaceNounTitle: selectorWorkspaceNounTitle,
              bucketManagementEnabled,
              filter: bucketFilter,
              loading: loadingBuckets,
              hasError: Boolean(bucketError),
              totalCount: bucketTotalCount,
              total: bucketMenuTotal,
              items: bucketMenuItems,
              activeBucketName: bucketName,
              displayNameByBucket: bucketDisplayNameByName,
              canLoadMore: canLoadMoreBucketResults,
              loadingMore: bucketMenuLoadingMore,
              onToggle: toggleBucketMenu,
              onCreateBucket: openCreateBucketDialog,
              onFilterChange: setBucketFilter,
              onRetry: () => void refreshBucketList(),
              onSelectBucket: handleBucketChange,
              onLoadMore: handleBucketMenuLoadMore,
            }}
            pathNavigator={{
              inputRef: pathInputRef,
              editing: isEditingPath,
              value: pathDraft,
              disabled: !bucketName,
              suggestions: pathSuggestions,
              suggestionsLoading: pathSuggestionsLoading,
              activeSuggestionIndex: pathSuggestionIndex,
              breadcrumbs,
              canGoUp,
              favorite:
                isMainBrowserPath && accountUser
                  ? {
                      active: isCurrentFavorite,
                      busy: browserFavoritesBusy,
                      disabled: !canToggleCurrentFavorite,
                      onToggle: () => {
                        void toggleCurrentFavorite();
                      },
                    }
                  : undefined,
              onStartEditing: startEditingPath,
              onChange: setPathDraft,
              onBlur: commitPathDraft,
              onKeyDown: handlePathKeyDown,
              onHoverSuggestion: setPathSuggestionIndex,
              onSelectSuggestion: (suggestion) =>
                applyPathSuggestion(suggestion, { commit: true }),
              onGoUp: handleGoUp,
              onSelectPrefix: handleSelectPrefix,
            }}
            deletedObjects={{
              showToggle: Boolean(
                !isPortalProfile &&
                  deletedObjectsOptions?.showToggle &&
                  isVersioningEnabled &&
                  bucketName,
              ),
              showDeleted: showDeletedObjects,
              showRestore: Boolean(
                deletedObjectsOptions?.onRestorePrefix &&
                  pathActionStates.restore.visible &&
                  showDeletedObjects &&
                  isVersioningEnabled &&
                  bucketName &&
                  normalizedPrefix,
              ),
              restoreEnabled: pathActionStates.restore.enabled,
            }}
            contextActions={{
              visible: showContextToolbarActions,
              canUploadFiles: toolbarCanUploadFiles,
              canUploadFolder: toolbarCanUploadFolder,
              canCreateFolder: toolbarCanCreateFolder,
              canRefresh: pathActionStates.refresh.enabled,
            }}
            selectionActions={{
              visible: isActionBarVisible,
              mobileViewport: isMobileViewport,
              summary: toolbarSelectionSummary,
              canOpen: toolbarCanOpen,
              canCopy: toolbarCanCopy,
              canDownload: toolbarCanDownload,
              canDelete: toolbarCanDelete,
            }}
            menuResetKey={JSON.stringify([
              bucketName,
              prefix,
              Array.from(selectedIds),
            ])}
            moreMenu={{
              view: canConfigureRootBrowserDensity
                ? {
                    compactMode,
                    onSetCompactMode: setCompactMode,
                  }
                : undefined,
              status: {
                visible: hasToolbarStatusSection,
                accessBadge,
                operationsCount: hasToolbarOperationsAction
                  ? operationsPanelTotalCount
                  : undefined,
                onOpenOperations: openOperationsDetailsModal,
              },
              layout: {
                folders: showFolderToggle
                  ? { checked: showFolders, onToggle: toggleFoldersPanel }
                  : undefined,
              },
              columns: hasToolbarColumnsSection
                ? {
                    summary: toolbarColumnsSummary,
                    columns: COLUMN_DEFINITIONS,
                    visibleColumnIds: visibleColumnSet,
                    onToggleColumn: handleToggleVisibleColumn,
                    onReset: handleResetVisibleColumns,
                  }
                : undefined,
              pathActions: toolbarPathActions,
              selectionActions: hasToolbarSelectionActions
                ? toolbarSelectionActions
                : [],
              selectionOverflow: isActionBarVisible,
              sse: showSseControls
                ? {
                    enabled: true,
                    active: sseActive,
                    onOpen: openSseCustomerModal,
                  }
                : undefined,
            }}
            fileInputRef={fileInputRef}
            folderInputRef={folderInputRef}
            onFileInputChange={handleFileInputChange}
            onFolderInputChange={handleFolderInputChange}
            onRunPathAction={runPathAction}
            onRunSelectionAction={runSelectionAction}
          />
        </div>

        <BrowserNoticesPanel
          bucketError={bucketError}
          statusMessage={statusMessage}
          corsInformation={corsInformation}
          warnings={warnings}
          mobileViewport={isMobileViewport}
          compactTransferStatus={accessBadge?.label ?? null}
          hasCorsAction={hasCorsAction}
          corsActionTriggerRef={corsActionTriggerRef}
          corsActionPopoverRef={corsActionPopoverRef}
          showCorsActionPopover={showCorsActionPopover}
          toggleCorsActionPopover={toggleCorsActionPopover}
          uiOrigin={uiOrigin}
          corsFixing={corsFixing}
          onEnsureCors={handleEnsureCors}
        />

        <div className={browserContentShellClasses}>
          <div
            ref={layoutContainerRef}
            data-testid="browser-layout"
            className="relative grid min-h-0 flex-1 grid-rows-1 gap-3"
            style={{ gridTemplateColumns: layoutTemplateColumns }}
          >
            {isFoldersPanelVisible && (
              <BrowserFoldersPanel
                currentBucket={currentBucketPanelItem}
                activePrefix={normalizedPrefix}
                currentBucketUnavailable={currentBucketUnavailable}
                treeRootNode={treeRootNode}
                workspaceNoun={workspaceNoun}
                onClose={toggleFoldersPanel}
                onRefresh={handleRefresh}
                onSelectPrefix={handleSelectPrefix}
                onToggleTreeNode={handleToggleTreeNode}
                resize={{
                  active: foldersPanelResizeActive,
                  widthPx: resolvedFoldersWidth,
                  onAdjustWidth: adjustFoldersPanelWidth,
                  onPointerDown: startFoldersPanelResize,
                  onResetWidth: resetFoldersPanelWidth,
                }}
              />
            )}
            <div className="flex min-h-0 h-full min-w-0 flex-1 flex-col gap-3">
              <BrowserObjectExplorer
                viewportRef={objectsListViewportRef}
                dragging={dragging}
                mobile={isMobileViewport}
                bucketName={bucketName}
                normalizedPrefix={normalizedPrefix}
                workspaceNoun={workspaceNoun}
                workspaceObjectNounPlural={workspaceObjectNounPlural}
                items={listItems}
                selectedIds={selectedSet}
                viewedItemId={objectDetailsTarget?.item.id}
                viewedItemPosition={previewNavigation?.position}
                loading={objectsLoading}
                loadingMore={objectsLoadingMore}
                canLoadMore={canLoadMoreObjectResults}
                objectsIsTruncated={objectsIsTruncated}
                deletedObjectsIsTruncated={deletedObjectsIsTruncated}
                showDeletedObjects={showDeletedObjects}
                showParentFolder={Boolean(
                  canGoUp &&
                    bucketName &&
                    showFolderItems &&
                    !isSearchingInWholeBucket,
                )}
                hasActiveSearchFilters={hasActiveSearchFilters}
                searchStatusChips={activeSearchStatusChips}
                issue={
                  objectsIssue
                    ? {
                        title: objectsIssue.title,
                        description: (
                          <BrowserObjectsIssueDescription
                            description={objectsIssue.description}
                            technicalDetail={objectsIssue.technicalDetail}
                            expanded={showObjectsIssueTechnicalDetails}
                            onExpandedChange={setShowObjectsIssueTechnicalDetails}
                          />
                        ),
                      }
                    : null
                }
                lazyColumnCache={lazyColumnCache}
                isPortalProfile={isPortalProfile}
                table={{
                  scaffold: {
                    minWidthPx: tableLayout.minWidthPx,
                    selectionColumnWidthPx: SELECTION_COLUMN_WIDTH_PX,
                    nameColumnWidthPx: tableLayout.nameColumnWidthPx,
                    actionsColumnWidthPx: tableLayout.actionsColumnWidthPx,
                    columns: tableLayout.visibleColumnDefinitions,
                    columnWidthsPx: tableLayout.columnWidthsPx,
                    headerPaddingClasses: headerPadding,
                    allSelected,
                    selectionDisabled: selectableListItems.length === 0,
                    nameHeader: renderNameHeaderContent(),
                    sortKey,
                    sortDirection,
                    activeResizeColumnId:
                      activeColumnResize?.columnId ?? null,
                    onToggleAll: toggleAllSelection,
                    onSort: handleSortToggle,
                    onStartResize: startColumnResize,
                    onResetColumnWidth: resetColumnWidth,
                    onHeaderContextMenu: handleHeaderContextMenu,
                  },
                  row: {
                    compactMode,
                    rowHeightClasses,
                    rowCellClasses,
                    iconBoxClasses,
                    nameGapClasses,
                    primaryItemButtonHeightClasses,
                  },
                }}
                resolveItemActions={resolveItemActionStates}
                onDragEnter={handleDragEnter}
                onDragOver={handleDragOver}
                onDragLeave={handleDragLeave}
                onDrop={handleDrop}
                onPathContextMenu={handlePathContextMenu}
                onListBackgroundClick={handleListBackgroundClick}
                onListKeyDown={handleListKeyDown}
                onGoUp={handleGoUp}
                onItemContextMenu={handleItemContextMenu}
                onToggleSelection={(item, extendRange) =>
                  handleItemCheckboxClick(item.id, extendRange)
                }
                onItemNameClick={handleItemNameClick}
                onRunItemAction={runItemAction}
                onOpenActions={handleItemActionsButtonClick}
                onLoadMore={handleLoadMoreObjectResults}
              />
            </div>

          </div>
        </div>
      </div>
      </div>
      {isMobileViewport && selectedCount > 0 && (
        <BrowserMobileSelectionActions
          actions={toolbarSelectionFullActions}
          canDownload={toolbarCanDownload}
          canOpen={toolbarCanOpen}
          onDownload={handleToolbarDownload}
          onOpen={handleToolbarOpen}
          onRunAction={runSelectionAction}
          summary={toolbarSelectionSummary}
        />
      )}
      <BrowserContextMenu
        contextMenu={contextMenu}
        contextMenuRef={contextMenuRef}
        pathActionStates={pathActionStates}
        onClose={closeContextMenu}
        onResolveItemActions={resolveItemActionStates}
        onResolveSelectionActions={resolveSelectionActionStates}
        onRunPathAction={runPathAction}
        onRunItemAction={runItemAction}
        onRunSelectionAction={runSelectionAction}
        canConfigureDensity={canConfigureRootBrowserDensity}
        canConfigureColumns={canConfigureRootBrowserColumns}
        compactMode={compactMode}
        onSetCompactMode={setCompactMode}
        columnOptions={COLUMN_DEFINITIONS.map((column) => ({
          id: column.id,
          label: column.label,
        }))}
        visibleColumns={visibleColumnSet}
        onToggleVisibleColumn={(columnId) => {
          handleToggleVisibleColumn(columnId as BrowserColumnId);
        }}
        onResetVisibleColumns={() => {
          handleResetVisibleColumns();
        }}
      />
      <BrowserObjectDetailsSurface
        target={objectDetailsTarget}
        navigation={previewNavigation}
        bucketName={bucketName}
        onClose={closeObjectDetailsDrawer}
        isStorageSpaceContext={isStorageSpaceContext}
        advancedProfile={resolvedFunctionalProfile === "advanced"}
        storageSpace={{
          portalAccountId: portalAccountIdForApi,
          bucket: currentBucketPanelItem,
          canModifyObjects:
            resolvedCapabilityFacts.canDeleteObjects &&
            resolvedCapabilityFacts.canRestoreObjects,
          onMessage: setStatusMessage,
          onRefreshObjects: refreshCurrentListing,
        }}
        object={{
          contextId: contextIdForApi,
          versioningEnabled: isVersioningEnabled,
          sseCustomerKeyBase64,
          useProxyTransfers,
          sseActive,
          copyUrlDisabled: sseActive,
          copyUrlDisabledReason,
          canDelete: resolvedCapabilityFacts.canDeleteObjects,
          presignObjectRequest,
          onDownload: handleDownloadTarget,
          onCopyUrl: handleCopyUrl,
          onDelete: (item) => handleDeleteItems([item]),
          onRefreshBrowserObjects: refreshCurrentListing,
          onDownloadVersion: handleDownloadVersion,
          onRestoreVersion: handleRestoreVersion,
          onDeleteVersion: handleDeleteVersion,
          profile:
            resolvedFunctionalProfile === "advanced" ? "advanced" : "standard",
          onDirtyChange: setObjectDetailsDirty,
          requestOptions: browserRequestOptions,
        }}
        path={{
          contextId: contextIdForApi,
          listAllObjectsForPrefix,
          requestOptions: browserRequestOptions,
          versioningEnabled: isVersioningEnabled,
          onCopyPath: (path) => void handleCopyPath(path),
        }}
      />
      <BrowserPageDialogs
        archivePreparation={archivePreparation}
        bucketConfiguration={{
          bucketName: configBucketName,
          contextId: contextIdForApi,
          enabled: bucketConfigurationEnabled,
          endpointCapabilities: effectiveCaps,
          workspaceSurface,
          onClose: closeBucketConfigurationDrawer,
          onDirtyChange: setBucketConfigurationDirty,
        }}
        bucketName={bucketName}
        bulkAttributes={bulkAttributesModal}
        bulkRestore={bulkRestoreModal}
        cleanup={cleanupModal}
        confirmDialog={confirmDialogModal}
        copyDialog={copyDialogModal}
        createBucket={createBucketModal}
        createFolder={createFolderModal}
        currentPath={currentPath}
        hasExecutionContext={hasExecutionContext}
        isVersioningEnabled={isVersioningEnabled}
        multipartUploads={multipartUploadsModal}
        normalizedPrefix={normalizedPrefix}
        onCancelArchivePreparation={cancelArchivePreparation}
        onDownloadVersion={handleDownloadVersion}
        onDeleteVersion={handleDeleteVersion}
        onRestoreVersion={handleRestoreVersion}
        onSavePreparedArchive={savePreparedArchive}
        prefixVersions={prefixVersionsModal}
        showSseCustomerModal={showSseCustomerModal}
        sseCustomerKey={{
          value: sseCustomerKeyInput,
          visible: sseCustomerKeyVisible,
          error: sseCustomerKeyError,
          notice: sseCustomerKeyNotice,
          active: sseActive,
          canGenerate: canGenerateSseCustomerKey,
          dirty: sseCustomerDraftDirty,
          onValueChange: updateSseCustomerKeyInput,
          onToggleVisibility: toggleSseCustomerKeyVisibility,
          onGenerate: generateSseCustomerKey,
          onClear: clearSseCustomerKey,
          onActivate: activateSseCustomerKey,
          onClose: closeSseCustomerModal,
        }}
      />
      <BrowserOperationsSurface
        overview={operationOverview}
        cancelOperation={cancelOperation}
        cancelUploadGroup={cancelUploadGroup}
        cancelUploadOperation={cancelOperationController}
        removeQueuedUpload={removeQueuedUpload}
      />
    </div>
  );
}

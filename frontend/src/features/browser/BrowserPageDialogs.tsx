/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import type { ComponentProps } from "react";
import type { S3ExecutionContextSelector } from "../../api/accountParams";
import type { BrowserWorkspaceSurface } from "../../api/browserWorkspace";
import BrowserArchivePreparationDialog from "./BrowserArchivePreparationDialog";
import BrowserBulkAttributesModal from "./BrowserBulkAttributesModal";
import BrowserBulkRestoreModal from "./BrowserBulkRestoreModal";
import BrowserCleanupModal from "./BrowserCleanupModal";
import {
  BrowserConfirmModal,
  BrowserCopyValueModal,
} from "./BrowserDialogModals";
import {
  BrowserBucketConfigurationDrawer,
  BrowserCreateBucketModal,
  BrowserCreateFolderModal,
  BrowserSseCustomerKeyModal,
} from "./BrowserBucketDialogModals";
import BrowserMultipartUploadsModal from "./BrowserMultipartUploadsModal";
import BrowserPrefixVersionsModal from "./BrowserPrefixVersionsModal";
import type { BrowserArchivePreparation } from "./useBrowserArchiveDownload";
import type { useBrowserBulkAttributes } from "./useBrowserBulkAttributes";
import type { useBrowserBulkRestore } from "./useBrowserBulkRestore";
import type { useBrowserConfirmDialog } from "./useBrowserConfirmDialog";
import type { useBrowserCopyDialog } from "./useBrowserCopyDialog";
import type { useBrowserCreateBucket } from "./useBrowserCreateBucket";
import type { useBrowserCreateFolder } from "./useBrowserCreateFolder";
import type { useBrowserDownloads } from "./useBrowserDownloads";
import type { useBrowserMultipartUploads } from "./useBrowserMultipartUploads";
import type { useBrowserPrefixVersions } from "./useBrowserPrefixVersions";
import type { useBrowserVersionActions } from "./useBrowserVersionActions";
import type { useBrowserVersionCleanup } from "./useBrowserVersionCleanup";

type BrowserPageDialogsProps = {
  archivePreparation: BrowserArchivePreparation | null;
  bucketConfiguration: {
    bucketName: string | null;
    contextId: S3ExecutionContextSelector;
    enabled: boolean;
    endpointCapabilities: Record<string, boolean> | null | undefined;
    workspaceSurface: BrowserWorkspaceSurface;
    onClose: () => void;
    onDirtyChange: (dirty: boolean) => void;
  };
  bucketName: string;
  bulkAttributes: ReturnType<typeof useBrowserBulkAttributes>;
  bulkRestore: ReturnType<typeof useBrowserBulkRestore>;
  cleanup: ReturnType<typeof useBrowserVersionCleanup>;
  confirmDialog: ReturnType<typeof useBrowserConfirmDialog>;
  copyDialog: ReturnType<typeof useBrowserCopyDialog>;
  createBucket: ReturnType<typeof useBrowserCreateBucket>;
  createFolder: ReturnType<typeof useBrowserCreateFolder>;
  currentPath: string;
  hasExecutionContext: boolean;
  isVersioningEnabled: boolean;
  multipartUploads: ReturnType<typeof useBrowserMultipartUploads>;
  normalizedPrefix: string;
  onCancelArchivePreparation: ReturnType<
    typeof useBrowserDownloads
  >["cancelArchivePreparation"];
  onDownloadVersion: ReturnType<typeof useBrowserDownloads>["downloadVersion"];
  onDeleteVersion: ReturnType<typeof useBrowserVersionActions>["remove"];
  onRestoreVersion: ReturnType<typeof useBrowserVersionActions>["restore"];
  onSavePreparedArchive: ReturnType<
    typeof useBrowserDownloads
  >["savePreparedArchive"];
  prefixVersions: ReturnType<typeof useBrowserPrefixVersions>;
  showSseCustomerModal: boolean;
  sseCustomerKey: ComponentProps<typeof BrowserSseCustomerKeyModal>;
};

export default function BrowserPageDialogs({
  archivePreparation,
  bucketConfiguration,
  bucketName,
  bulkAttributes,
  bulkRestore,
  cleanup,
  confirmDialog,
  copyDialog,
  createBucket,
  createFolder,
  currentPath,
  hasExecutionContext,
  isVersioningEnabled,
  multipartUploads,
  normalizedPrefix,
  onCancelArchivePreparation,
  onDownloadVersion,
  onDeleteVersion,
  onRestoreVersion,
  onSavePreparedArchive,
  prefixVersions,
  showSseCustomerModal,
  sseCustomerKey,
}: BrowserPageDialogsProps) {
  return (
    <>
      {bucketConfiguration.bucketName && bucketConfiguration.enabled && (
        <BrowserBucketConfigurationDrawer
          contextId={bucketConfiguration.contextId}
          bucketName={bucketConfiguration.bucketName}
          includeStaticWebsite={
            bucketConfiguration.endpointCapabilities?.static_website ?? true
          }
          includeUsage={
            bucketConfiguration.endpointCapabilities
              ? bucketConfiguration.endpointCapabilities.metrics !== false
              : true
          }
          workspaceSurface={bucketConfiguration.workspaceSurface}
          onClose={bucketConfiguration.onClose}
          onDirtyChange={bucketConfiguration.onDirtyChange}
        />
      )}
      {createBucket.showModal && (
        <BrowserCreateBucketModal
          name={createBucket.name}
          versioning={createBucket.versioning}
          loading={createBucket.loading}
          error={createBucket.error}
          isNameValid={createBucket.isNameValid}
          invalidNameMessage={createBucket.invalidNameMessage}
          hasExecutionContext={hasExecutionContext}
          onNameChange={createBucket.updateName}
          onVersioningChange={createBucket.setVersioning}
          onSubmit={createBucket.submit}
          onClose={createBucket.close}
        />
      )}
      {showSseCustomerModal && <BrowserSseCustomerKeyModal {...sseCustomerKey} />}
      {multipartUploads.showModal && bucketName && hasExecutionContext && (
        <BrowserMultipartUploadsModal
          bucketName={bucketName}
          uploads={multipartUploads.uploads}
          loading={multipartUploads.loading}
          loadingMore={multipartUploads.loadingMore}
          error={multipartUploads.error}
          canLoadMore={multipartUploads.canLoadMore}
          abortingUploadIds={multipartUploads.abortingUploadIds}
          onRefresh={multipartUploads.refresh}
          onLoadMore={multipartUploads.loadMore}
          onAbort={multipartUploads.requestAbort}
          onClose={multipartUploads.close}
        />
      )}
      {prefixVersions.visible && isVersioningEnabled && (
        <BrowserPrefixVersionsModal
          bucketName={bucketName}
          normalizedPrefix={normalizedPrefix}
          prefixVersionsLoading={prefixVersions.loading}
          prefixVersionsError={prefixVersions.error}
          prefixVersionRows={prefixVersions.rows}
          canLoadMore={prefixVersions.canLoadMore}
          onClose={prefixVersions.close}
          onRefresh={prefixVersions.refresh}
          onLoadMore={prefixVersions.loadMore}
          onDownloadVersion={onDownloadVersion}
          onRestoreVersion={onRestoreVersion}
          onDeleteVersion={onDeleteVersion}
        />
      )}
      {bulkAttributes.open && (
        <BrowserBulkAttributesModal
          draft={bulkAttributes.draft}
          error={bulkAttributes.error}
          fileCount={bulkAttributes.fileCount}
          folderCount={bulkAttributes.folderCount}
          loading={bulkAttributes.loading}
          onApply={bulkAttributes.apply}
          onClose={bulkAttributes.close}
          setDraft={bulkAttributes.setDraft}
          summary={bulkAttributes.summary}
        />
      )}
      {bulkRestore.open && (
        <BrowserBulkRestoreModal
          draft={bulkRestore.draft}
          error={bulkRestore.error}
          fileCount={bulkRestore.fileCount}
          folderCount={bulkRestore.folderCount}
          loading={bulkRestore.loading}
          onApply={bulkRestore.apply}
          onClose={bulkRestore.close}
          preview={bulkRestore.preview}
          setDraft={bulkRestore.setDraft}
          summary={bulkRestore.summary}
          targetPath={bulkRestore.targetPath}
        />
      )}
      {cleanup.open && (
        <BrowserCleanupModal
          currentPath={currentPath}
          draft={cleanup.draft}
          error={cleanup.error}
          loading={cleanup.loading}
          onApply={cleanup.apply}
          onClose={cleanup.close}
          setDraft={cleanup.setDraft}
          summary={cleanup.summary}
        />
      )}
      {createFolder.showModal && (
        <BrowserCreateFolderModal
          name={createFolder.name}
          loading={createFolder.loading}
          error={createFolder.error}
          currentPath={currentPath}
          bucketName={bucketName}
          hasExecutionContext={hasExecutionContext}
          onNameChange={createFolder.setName}
          onSubmit={createFolder.submit}
          onClose={createFolder.close}
        />
      )}
      {archivePreparation && (
        <BrowserArchivePreparationDialog
          preparation={archivePreparation}
          onCancel={onCancelArchivePreparation}
          onConfirm={() => {
            void onSavePreparedArchive();
          }}
        />
      )}
      {confirmDialog.dialog && (
        <BrowserConfirmModal
          title={confirmDialog.dialog.title}
          message={confirmDialog.dialog.message}
          confirmLabel={confirmDialog.dialog.confirmLabel}
          tone={confirmDialog.dialog.tone}
          loading={confirmDialog.loading}
          onCancel={confirmDialog.close}
          onConfirm={() => void confirmDialog.submit()}
        />
      )}
      {copyDialog.dialog && (
        <BrowserCopyValueModal
          title={copyDialog.dialog.title}
          label={copyDialog.dialog.label}
          value={copyDialog.dialog.value}
          onCopySuccess={copyDialog.notifyCopySuccess}
          onClose={copyDialog.close}
        />
      )}
    </>
  );
}
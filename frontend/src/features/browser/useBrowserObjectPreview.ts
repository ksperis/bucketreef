/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { useCallback } from "react";
import type { BrowserRequestOptions } from "../../api/browserWorkspace";
import type { S3ExecutionContextSelector } from "../../api/accountParams";
import { fetchObjectMetadata } from "../../api/browserObjects";
import {
  proxyDownloadBounded,
  type PresignedUrl,
  type PresignRequest,
} from "../../api/browserTransfers";
import { readBlobBounded } from "../../api/boundedBlobRead";
import type { ObjectPreviewLoadResult } from "../shared/ObjectPreview";
import { buildInlinePreviewDisposition } from "./browserObjectDetailsModel";
import { browserTransferScope, createBrowserDirectFetch } from "./browserDirectTransfer";

type UseBrowserObjectPreviewOptions = {
  contextId: S3ExecutionContextSelector;
  bucketName: string;
  metadataContentType?: string | null;
  metadataLoaded: boolean;
  objectKey: string;
  objectName: string;
  presignObjectRequest: (
    targetBucket: string,
    payload: PresignRequest,
  ) => Promise<PresignedUrl>;
  requestOptions?: BrowserRequestOptions;
  sseCustomerKeyBase64?: string | null;
  useProxyTransfers: boolean;
};

export function useBrowserObjectPreview({
  contextId,
  bucketName,
  metadataContentType,
  metadataLoaded,
  objectKey,
  objectName,
  presignObjectRequest,
  requestOptions,
  sseCustomerKeyBase64,
  useProxyTransfers,
}: UseBrowserObjectPreviewOptions) {
  const loadBlob = useCallback(
    async (signal: AbortSignal, maxBytes: number): Promise<ObjectPreviewLoadResult> => {
      const previewRequest: PresignRequest = {
        key: objectKey,
        operation: "get_object",
        expires_in: 900,
        response_content_disposition: buildInlinePreviewDisposition(objectName),
      };
      const blob = useProxyTransfers
        ? await proxyDownloadBounded(
            contextId,
            bucketName,
            objectKey,
            maxBytes,
            signal,
            sseCustomerKeyBase64,
            requestOptions,
          )
        : await (async () => {
            const presign = await presignObjectRequest(
              bucketName,
              previewRequest,
            );
            // The direct path talks to native S3 storage, so ask for the
            // preview prefix with Range; readers that ignore Range still get
            // a bounded stream read below.
            const response = await createBrowserDirectFetch(browserTransferScope(contextId, requestOptions))(presign.url, {
              headers: { ...(presign.headers ?? {}), Range: `bytes=0-${maxBytes}` },
              signal,
            });
            if (!response.ok) {
              await response.body?.cancel();
              throw new Error("Preview download failed.");
            }
            return readBlobBounded(response, maxBytes);
          })();
      return { blob, contentType: blob.type || null };
    },
    [
      contextId,
      bucketName,
      objectKey,
      objectName,
      presignObjectRequest,
      requestOptions,
      sseCustomerKeyBase64,
      useProxyTransfers,
    ],
  );

  const resolveContentType = useCallback(
    async (signal: AbortSignal) => {
      if (metadataLoaded) return metadataContentType ?? null;
      try {
        const metadata = await fetchObjectMetadata(
          contextId,
          bucketName,
          objectKey,
          null,
          sseCustomerKeyBase64,
          signal,
          requestOptions,
        );
        return metadata.content_type ?? null;
      } catch (error) {
        if (signal.aborted) throw error;
        return null;
      }
    },
    [
      contextId,
      bucketName,
      metadataContentType,
      metadataLoaded,
      objectKey,
      requestOptions,
      sseCustomerKeyBase64,
    ],
  );

  return { loadBlob, resolveContentType };
}

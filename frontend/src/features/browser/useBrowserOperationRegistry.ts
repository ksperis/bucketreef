/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { isCancelledError } from "../../utils/apiError";
import { createRuntimeId } from "../../utils/runtimeId";

import { COMPLETED_OPERATIONS_LIMIT } from "./browserConstants";
import { cancelPendingOperationDetails } from "./browserOperationDetailState";
import {
  completeOperationById,
  patchOperationById,
  prependCompletedActivity,
} from "./browserOperationState";
import type {
  CopyDetailItem,
  DeleteDetailItem,
  DownloadDetailItem,
  OperationCompletionStatus,
  OperationItem,
} from "./browserTypes";

type RunningOperationKind = Exclude<
  NonNullable<OperationItem["kind"]>,
  "activity"
>;

type StartOperationOptions = {
  kind?: RunningOperationKind;
  groupId?: string;
  groupLabel?: string;
  groupKind?: OperationItem["groupKind"];
  itemLabel?: string;
  cancelable?: boolean;
  sizeBytes?: number;
};

export type BrowserStartOperation = (
  status: NonNullable<OperationItem["status"]>,
  label: string,
  path: string,
  options?: StartOperationOptions,
  progress?: number,
) => string;

export type BrowserRecordCompletedActivity = (
  label: string,
  path: string,
) => void;

function operationWasAborted(
  error: unknown,
  controller?: AbortController | null,
): boolean {
  return isCancelledError(error) || Boolean(controller?.signal.aborted);
}

export function useBrowserOperationRegistry() {
  const [operations, setOperations] = useState<OperationItem[]>([]);
  const [downloadDetails, setDownloadDetails] = useState<
    Record<string, DownloadDetailItem[]>
  >({});
  const [deleteDetails, setDeleteDetails] = useState<
    Record<string, DeleteDetailItem[]>
  >({});
  const [copyDetails, setCopyDetails] = useState<
    Record<string, CopyDetailItem[]>
  >({});
  const operationControllersRef = useRef(new Map<string, AbortController>());

  useEffect(
    () => () => {
      operationControllersRef.current.forEach((controller) => {
        controller.abort();
      });
      operationControllersRef.current.clear();
    },
    [],
  );

  const startOperation = useCallback<BrowserStartOperation>(
    (
      status: NonNullable<OperationItem["status"]>,
      label: string,
      path: string,
      options?: StartOperationOptions,
      progress = status === "uploading" || status === "downloading" ? 0 : 20,
    ) => {
      const operationId = createRuntimeId();
      setOperations((previous) => [
        {
          id: operationId,
          status,
          label,
          path,
          progress,
          sizeBytes: options?.sizeBytes,
          kind: options?.kind ?? "other",
          groupId: options?.groupId,
          groupLabel: options?.groupLabel,
          groupKind: options?.groupKind,
          itemLabel: options?.itemLabel,
          cancelable: options?.cancelable ?? false,
        },
        ...previous,
      ]);
      return operationId;
    },
    [],
  );

  const recordCompletedActivity = useCallback<BrowserRecordCompletedActivity>(
    (label: string, path: string) => {
      const completedAt = new Date().toLocaleTimeString();
      setOperations((previous) =>
        prependCompletedActivity(
          previous,
          {
            id: createRuntimeId(),
            label,
            path,
            progress: 100,
            kind: "activity",
            cancelable: false,
            completedAt,
            completionStatus: "done",
          },
          COMPLETED_OPERATIONS_LIMIT,
        ),
      );
    },
    [],
  );

  const updateOperation = useCallback(
    (
      operationId: string | null | undefined,
      patch: Partial<Omit<OperationItem, "id">>,
    ) => {
      setOperations((previous) =>
        patchOperationById(previous, operationId, patch),
      );
    },
    [],
  );

  const completeOperation = useCallback(
    (
      operationId: string,
      status: OperationCompletionStatus = "done",
      errorMessage?: string,
    ) => {
      const completedAt = new Date().toLocaleTimeString();
      setOperations((previous) =>
        completeOperationById(
          previous,
          operationId,
          status,
          completedAt,
          errorMessage,
        ),
      );
    },
    [],
  );

  const createOperationController = useCallback((operationId: string) => {
    operationControllersRef.current.get(operationId)?.abort();
    const controller = new AbortController();
    operationControllersRef.current.set(operationId, controller);
    return controller;
  }, []);

  const clearOperationController = useCallback((operationId: string) => {
    operationControllersRef.current.delete(operationId);
  }, []);

  const cancelOperationController = useCallback((operationId: string) => {
    operationControllersRef.current.get(operationId)?.abort();
  }, []);

  const cancelDownloadDetails = useCallback((operationId: string) => {
    setDownloadDetails((previous) =>
      cancelPendingOperationDetails(
        previous,
        operationId,
        "downloading",
        "cancelled",
      ),
    );
  }, []);

  const cancelCopyDetails = useCallback((operationId: string) => {
    setCopyDetails((previous) =>
      cancelPendingOperationDetails(
        previous,
        operationId,
        "copying",
        "cancelled",
      ),
    );
  }, []);

  const cancelDeleteDetails = useCallback((operationId: string) => {
    setDeleteDetails((previous) =>
      cancelPendingOperationDetails(
        previous,
        operationId,
        "deleting",
        "cancelled",
      ),
    );
  }, []);

  const cancelOperation = useCallback(
    (operationId: string) => {
      cancelOperationController(operationId);
      cancelDownloadDetails(operationId);
      cancelCopyDetails(operationId);
      cancelDeleteDetails(operationId);
    },
    [
      cancelCopyDetails,
      cancelDeleteDetails,
      cancelDownloadDetails,
      cancelOperationController,
    ],
  );

  return {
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
    isOperationAborted: operationWasAborted,
    operations,
    recordCompletedActivity,
    setCopyDetails,
    setDeleteDetails,
    setDownloadDetails,
    setOperations,
    startOperation,
    updateOperation,
  };
}

export type BrowserOperationRegistry = ReturnType<typeof useBrowserOperationRegistry>;

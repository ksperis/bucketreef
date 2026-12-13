/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";

import {
  listExecutionContexts,
  type ExecutionContext,
} from "../api/executionContexts";
import {
  readClientStorage,
  removeClientStorage,
  writeClientStorage,
} from "../utils/clientStorage";
import { EXECUTION_CONTEXTS_REFRESH_EVENT } from "../utils/executionContextRefresh";
import { resolveUrlScopedSelection } from "../utils/urlScopedSelection";
import { readStoredUser } from "../utils/workspaces";

const EXECUTION_CONTEXT_URL_PARAM = "ctx";

type UseExecutionContextCatalogOptions = {
  scope: "manager" | "browser";
  storageKey: Parameters<typeof readClientStorage>[0];
  accessDeniedMessage: string;
};

type SessionInfo = {
  isSession: boolean;
  accountName: string | null;
};

function readSessionInfo(): SessionInfo {
  const user = readStoredUser();
  if (!user) {
    return { isSession: false, accountName: null };
  }
  return {
    isSession: user.authType === "s3_session",
    accountName: user.accountName ?? user.accountId ?? null,
  };
}

function canonicalContextId(contexts: ExecutionContext[], id: string | null): string | null {
  if (!id || contexts.some((context) => context.id === id)) return id;
  return contexts.find((context) => context.previous_context_ids?.includes(id))?.id ?? id;
}

export function useExecutionContextCatalog({
  scope,
  storageKey,
  accessDeniedMessage,
}: UseExecutionContextCatalogOptions) {
  const sessionInfo = useMemo(readSessionInfo, []);
  const requiresSelection = !sessionInfo.isSession;
  const [contexts, setContexts] = useState<ExecutionContext[]>([]);
  const [contextsLoaded, setContextsLoaded] = useState(false);
  const [loadFailed, setLoadFailed] = useState(false);
  const [refreshToken, setRefreshToken] = useState(0);
  const [selectedContextId, setSelectedContextIdState] = useState<string | null>(null);
  const [accessError, setAccessError] = useState<string | null>(null);
  const [searchParams, setSearchParams] = useSearchParams();
  const urlContext = searchParams.get(EXECUTION_CONTEXT_URL_PARAM);
  const requestedContextId = canonicalContextId(contexts, urlContext);
  const contextUnavailable = scope === "browser" && requiresSelection && contextsLoaded && !loadFailed
    && Boolean(requestedContextId) && !contexts.some((context) => context.id === requestedContextId);

  useEffect(() => {
    const handleRefresh = () => setRefreshToken((value) => value + 1);
    window.addEventListener(EXECUTION_CONTEXTS_REFRESH_EVENT, handleRefresh);
    return () => window.removeEventListener(EXECUTION_CONTEXTS_REFRESH_EVENT, handleRefresh);
  }, []);

  const loadContexts = useCallback(async (
    signal?: AbortSignal,
    preferredContextId?: string,
  ): Promise<ExecutionContext[]> => {
    setAccessError(null);
    setLoadFailed(false);
    if (!requiresSelection) {
      setContexts([]);
      setContextsLoaded(true);
      return [];
    }
    try {
      const data = await listExecutionContexts(scope, { signal });
      if (signal?.aborted) return [];
      const next = Array.isArray(data) ? data : [];
      if (preferredContextId && next.some((context) => context.id === preferredContextId)) {
        setSelectedContextIdState(preferredContextId);
      }
      setContexts(next);
      return next;
    } catch (error) {
      if (signal?.aborted) return [];
      setContexts([]);
      setLoadFailed(true);
      setAccessError(accessDeniedMessage);
      throw error;
    } finally {
      if (!signal?.aborted) setContextsLoaded(true);
    }
  }, [accessDeniedMessage, requiresSelection, scope]);

  useEffect(() => {
    const controller = new AbortController();
    void loadContexts(controller.signal).catch(() => undefined);
    return () => controller.abort();
  }, [loadContexts, refreshToken]);

  const refreshContexts = useCallback(
    (preferredContextId?: string) => loadContexts(undefined, preferredContextId),
    [loadContexts],
  );

  useEffect(() => {
    const clearSelection = () => {
      setSelectedContextIdState(null);
      removeClientStorage(storageKey);
      if (!searchParams.has(EXECUTION_CONTEXT_URL_PARAM)) return;
      const nextParams = new URLSearchParams(searchParams);
      nextParams.delete(EXECUTION_CONTEXT_URL_PARAM);
      setSearchParams(nextParams, { replace: true });
    };

    if (!requiresSelection) {
      clearSelection();
      return;
    }
    if (!contextsLoaded || loadFailed || contextUnavailable) return;

    const availableIds = contexts.map((context) => context.id);
    const storedContext = readClientStorage(storageKey);
    const nextId = resolveUrlScopedSelection({
      availableIds,
      urlValue: requestedContextId,
      currentValue: selectedContextId,
      fallbackValues: [canonicalContextId(contexts, storedContext)],
    });

    if (!nextId) {
      clearSelection();
      return;
    }

    if (nextId !== selectedContextId) {
      setSelectedContextIdState(nextId);
    }
    writeClientStorage(storageKey, nextId);
    if (urlContext !== nextId) {
      const nextParams = new URLSearchParams(searchParams);
      nextParams.set(EXECUTION_CONTEXT_URL_PARAM, nextId);
      setSearchParams(nextParams, { replace: true });
    }
  }, [
    contexts,
    contextsLoaded,
    contextUnavailable,
    loadFailed,
    requestedContextId,
    requiresSelection,
    searchParams,
    selectedContextId,
    setSearchParams,
    storageKey,
    urlContext,
  ]);

  const selectedContext = useMemo(
    () => contextUnavailable ? null : contexts.find((context) => context.id === selectedContextId) ?? null,
    [contexts, contextUnavailable, selectedContextId],
  );

  return {
    contexts,
    contextsLoaded,
    selectedContextId: contextUnavailable ? null : selectedContextId,
    selectedContext,
    contextUnavailable,
    refreshContexts,
    requiresSelection,
    accessError,
    sessionAccountName: sessionInfo.accountName,
  };
}

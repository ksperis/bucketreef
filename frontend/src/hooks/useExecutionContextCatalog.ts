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
    if (!contextsLoaded || loadFailed) return;

    const availableIds = contexts.map((context) => context.id);
    const urlContext = searchParams.get(EXECUTION_CONTEXT_URL_PARAM);
    const storedContext = readClientStorage(storageKey);
    const canonicalContext = (id: string | null) =>
      id && !availableIds.includes(id)
        ? contexts.find((context) => context.previous_context_ids?.includes(id))?.id ?? id
        : id;
    const nextId = resolveUrlScopedSelection({
      availableIds,
      urlValue: canonicalContext(urlContext),
      currentValue: selectedContextId,
      fallbackValues: [canonicalContext(storedContext)],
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
    loadFailed,
    requiresSelection,
    searchParams,
    selectedContextId,
    setSearchParams,
    storageKey,
  ]);

  const selectedContext = useMemo(
    () => contexts.find((context) => context.id === selectedContextId) ?? null,
    [contexts, selectedContextId],
  );

  return {
    contexts,
    contextsLoaded,
    selectedContextId,
    selectedContext,
    refreshContexts,
    requiresSelection,
    accessError,
    sessionAccountName: sessionInfo.accountName,
  };
}

/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useState, useSyncExternalStore } from "react";
import { fetchCurrentSession, type AuthenticationResponse, type CurrentSessionResponse } from "../api/auth";
import { clearSessionClientStorage, removeClientStorage, CLIENT_STORAGE_KEYS } from "../utils/clientStorage";
import type { SessionUser } from "../utils/workspaces";
import { readStoredUser, setSessionUserCache, subscribeSessionUser } from "../utils/workspaces";
import { isApiError } from "../api/client";
import {
  isSessionEndedStorageEvent,
  SESSION_ENDED_EVENT,
} from "./sessionEvents";

type SessionContextValue = {
  loading: boolean;
  authenticated: boolean;
  user: SessionUser | null;
  session: CurrentSessionResponse | null;
  bootstrapError: unknown;
  refresh: () => Promise<CurrentSessionResponse | null>;
  acceptAuthentication: (response: AuthenticationResponse, authType: SessionUser["authType"]) => void;
  clear: () => void;
};

const SessionContext = createContext<SessionContextValue | null>(null);

export function shouldBootstrapSession(pathname: string): boolean {
  return pathname !== "/setup/first-admin" &&
    !/^\/accept-invitation\/?$/.test(pathname) &&
    !/^\/oidc\/[^/]+\/callback\/?$/.test(pathname) &&
    !/^\/identity\/link\/[^/]+\/?$/.test(pathname);
}

function sessionUserFromResponse(response: CurrentSessionResponse): SessionUser | null {
  if (response.user) return { ...response.user, authType: response.auth_session.auth_type as SessionUser["authType"] };
  if (!response.session) return null;
  return {
    email: response.session.account_id ? `${response.session.account_id}@s3-session` : "s3-session",
    role: "ui_user",
    authType: "s3_session",
    actorType: response.session.actor_type,
    accountId: response.session.account_id ?? null,
    accountName: response.session.account_name ?? null,
    capabilities: response.session.capabilities,
  };
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const [loading, setLoading] = useState(true);
  const [session, setSession] = useState<CurrentSessionResponse | null>(null);
  const cachedUser = useSyncExternalStore(subscribeSessionUser, readStoredUser);
  const user = session ? cachedUser : null;
  const [bootstrapError, setBootstrapError] = useState<unknown>(null);

  const clear = useCallback(() => {
    clearSessionClientStorage();
    setSessionUserCache(null);
    setSession(null);
    setBootstrapError(null);
  }, []);

  const refresh = useCallback(async () => {
    setLoading(true);
    setBootstrapError(null);
    try {
      const current = await fetchCurrentSession();
      const nextUser = sessionUserFromResponse(current);
      setSession(current);
      setSessionUserCache(nextUser);
      return current;
    } catch (error) {
      if (isApiError(error) && [401, 403, 419].includes(error.response?.status ?? 0)) clear();
      else setBootstrapError(error);
      return null;
    } finally {
      setLoading(false);
    }
  }, [clear]);

  const acceptAuthentication = useCallback((response: AuthenticationResponse, authType: SessionUser["authType"]) => {
    if (response.status !== "authenticated") return;
    let nextUser: SessionUser | null = null;
    if (response.user) nextUser = { ...response.user, authType };
    else if (response.session) {
      nextUser = {
        email: response.session.account_id ? `${response.session.account_id}@s3-session` : "s3-session",
        role: "ui_user",
        authType: "s3_session",
        actorType: response.session.actor_type,
        accountId: response.session.account_id ?? null,
        accountName: response.session.account_name ?? null,
        capabilities: response.session.capabilities,
      };
    }
    setSessionUserCache(nextUser);
    removeClientStorage(CLIENT_STORAGE_KEYS.s3SessionEndpoint);
    setLoading(false);
    void refresh();
  }, [refresh]);

  useEffect(() => {
    if (typeof window === "undefined" || shouldBootstrapSession(window.location.pathname)) {
      void refresh();
    } else {
      // The OIDC callback must exchange its single-use code before any failed
      // session restoration can redirect the browser back to /login.
      setLoading(false);
    }
    const ended = () => clear();
    const storageEnded = (event: StorageEvent) => {
      if (isSessionEndedStorageEvent(event)) clear();
    };
    window.addEventListener(SESSION_ENDED_EVENT, ended);
    window.addEventListener("storage", storageEnded);
    return () => {
      window.removeEventListener(SESSION_ENDED_EVENT, ended);
      window.removeEventListener("storage", storageEnded);
    };
  }, [clear, refresh]);

  const value = useMemo(() => ({
    loading,
    authenticated: Boolean(session && user),
    user,
    session,
    bootstrapError,
    refresh,
    acceptAuthentication,
    clear,
  }), [acceptAuthentication, bootstrapError, clear, loading, refresh, session, user]);

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionContextValue {
  const context = useContext(SessionContext);
  const cachedUser = useSyncExternalStore(subscribeSessionUser, readStoredUser);
  if (context) return context;
  const user = cachedUser;
  return {
    loading: false,
    authenticated: Boolean(user),
    user,
    session: null,
    bootstrapError: null,
    refresh: async () => null,
    acceptAuthentication: (response, authType) => {
      if (response.user) setSessionUserCache({ ...response.user, authType });
    },
    clear: clearSessionClientStorage,
  };
}

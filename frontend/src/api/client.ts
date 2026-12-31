/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { CLIENT_STORAGE_KEYS, clearSessionClientStorage, readClientStorage } from "../utils/clientStorage";
import { deferRecoveryAuthRedirect } from "../auth/recoveryCodeHandoff";
import { broadcastSessionEnded } from "../auth/sessionEvents";
import { readStoredUser, setSessionUserCache } from "../utils/workspaces";
import { coordinateAuthRefresh } from "./authRefreshCoordinator";
import { getExecutionDestinationForContext } from "./executionDestinationState";

const API_BASE_URL = import.meta.env.VITE_API_URL || "/api";
type ApiRequestProfile = "interactive" | "long_running";

export const API_REQUEST_TIMEOUT_MS = 0;
export const INTERACTIVE_REQUEST_TIMEOUT_MS = 15_000;
export const AUTH_REFRESH_TIMEOUT_MS = 8_000;
export const LONG_RUNNING_REQUEST_TIMEOUT_MS = 0;

type ApiRequestConfig = {
  params?: Record<string, unknown> | URLSearchParams;
  headers?: Record<string, string> | Headers;
  timeout?: number;
  signal?: AbortSignal;
  responseType?: "json" | "text" | "blob" | "arraybuffer" | "response";
  data?: unknown;
};

type ApiResponse<T> = {
  data: T;
  status: number;
  headers: Record<string, string>;
};

export class ApiError<T = Record<string, unknown>> extends Error {
  readonly isApiError = true;
  readonly response?: { status: number; statusText?: string; data: T; headers: Record<string, string> };
  readonly code?: string;

  constructor(message: string, options: { response?: ApiError<T>["response"]; code?: string; cause?: unknown } = {}) {
    super(message, { cause: options.cause });
    this.name = "ApiError";
    this.response = options.response;
    this.code = options.code;
  }
}

export function isApiError(error: unknown): error is ApiError {
  return error instanceof ApiError || Boolean(error && typeof error === "object" && "isApiError" in error);
}

export function buildApiUrl(path: string, params?: Record<string, unknown> | URLSearchParams): string {
  const base = API_BASE_URL.replace(/\/+$/, "");
  const normalizedPath = path.replace(/^\/+/, "");
  const origin = typeof window === "undefined" ? "http://localhost" : window.location.origin;
  const url = new URL(`${base}/${normalizedPath}`, origin);
  if (params instanceof URLSearchParams) {
    params.forEach((value, key) => url.searchParams.append(key, value));
    return url.toString();
  }
  Object.entries(params ?? {}).forEach(([key, value]) => {
    if (value === undefined || value === null || value === "") return;
    if (Array.isArray(value)) {
      value.forEach((entry) => url.searchParams.append(key, String(entry)));
    } else {
      url.searchParams.set(key, String(value));
    }
  });
  return url.toString();
}

export function buildApiRequestUrl(path: string, params?: Record<string, unknown> | URLSearchParams): string {
  return buildApiUrl(path, withWorkspaceExecutionDestination(params));
}

function withWorkspaceExecutionDestination(
  params?: Record<string, unknown> | URLSearchParams,
): Record<string, unknown> | URLSearchParams | undefined {
  if (
    typeof window === "undefined"
    || !(
      window.location.pathname.startsWith("/manager")
      || window.location.pathname.startsWith("/browser")
    )
    || params == null
  ) {
    return params;
  }
  const contextId = params instanceof URLSearchParams
    ? params.get("context_id")
    : params.context_id == null
      ? null
      : String(params.context_id);
  if (!contextId) return params;
  const endpointId = getExecutionDestinationForContext(contextId);
  if (endpointId == null) return params;

  if (params instanceof URLSearchParams) {
    if (params.has("execution_endpoint_id")) return params;
    const next = new URLSearchParams(params);
    next.set("execution_endpoint_id", String(endpointId));
    return next;
  }
  if (params.execution_endpoint_id != null) return params;
  return { ...params, execution_endpoint_id: endpointId };
}

function readCookie(name: string): string | null {
  if (typeof document === "undefined") return null;
  const prefix = `${encodeURIComponent(name)}=`;
  const match = document.cookie.split(";").map((value) => value.trim()).find((value) => value.startsWith(prefix));
  return match ? decodeURIComponent(match.slice(prefix.length)) : null;
}

export function buildApiFetchHeaders(additionalHeaders?: Record<string, string>): Record<string, string> {
  const headers: Record<string, string> = { ...additionalHeaders };
  const parsed = readStoredUser();
  if (parsed?.authType === "s3_session") {
    const endpoint = readClientStorage(CLIENT_STORAGE_KEYS.s3SessionEndpoint);
    if (endpoint) headers["X-S3-Endpoint"] = endpoint;
  }
  return headers;
}

export function timeoutForRequestProfile(profile: ApiRequestProfile): number {
  return profile === "interactive" ? INTERACTIVE_REQUEST_TIMEOUT_MS : LONG_RUNNING_REQUEST_TIMEOUT_MS;
}

let pendingAuthRedirect: string | null = null;

function handleAuthRedirect() {
  if (typeof window === "undefined") return;
  const hadSession = Boolean(readStoredUser());
  clearSessionClientStorage();
  setSessionUserCache(null);
  broadcastSessionEnded();
  if (deferRecoveryAuthRedirect()) return;
  if (!pendingAuthRedirect && !["/login", "/session-expired"].includes(window.location.pathname)) {
    // Concurrent rejected requests must not overwrite the first expired-session
    // destination after its in-memory identity has already been cleared.
    pendingAuthRedirect = hadSession ? "/session-expired" : "/login";
    window.location.replace(pendingAuthRedirect);
  }
}

function isAuthEndpoint(url: string): boolean {
  return url.includes("/auth/login") || url.includes("/auth/bootstrap/") ||
    url.includes("/auth/invitations/accept") || url.includes("/auth/password-reset/") ||
    url.includes("/auth/ldap/") || url.includes("/auth/oidc/") ||
    url.includes("/auth/webauthn/") || url.includes("/auth/recovery/") || url.includes("/auth/refresh") ||
    url.includes("/auth/logout");
}

function combineSignal(signal: AbortSignal | undefined, timeout: number): { signal?: AbortSignal; cleanup: () => void } {
  if (!signal && timeout <= 0) return { cleanup: () => undefined };
  const controller = new AbortController();
  let timer: number | null = null;
  const release = () => {
    signal?.removeEventListener("abort", onCallerAbort);
    if (timer !== null) {
      window.clearTimeout(timer);
      timer = null;
    }
  };
  const onCallerAbort = () => {
    controller.abort(signal?.reason);
    release();
  };
  if (signal?.aborted) {
    // An already-effective cancellation must propagate immediately with its
    // reason; the abort event will never fire again on a settled signal.
    controller.abort(signal.reason);
  } else {
    signal?.addEventListener("abort", onCallerAbort, { once: true });
  }
  if (timeout > 0 && !controller.signal.aborted) {
    timer = window.setTimeout(() => controller.abort("timeout"), timeout);
  }
  return { signal: controller.signal, cleanup: release };
}

export function buildApiRequestHeaders(method: string, configured?: HeadersInit): Headers {
  const headers = new Headers(buildApiFetchHeaders());
  new Headers(configured).forEach((value, key) => headers.set(key, value));
  // This client is exclusively for browser cookie sessions. API Bearers are
  // intentionally usable only by external API clients.
  headers.delete("Authorization");
  if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
    const csrf = readCookie("csrf_token");
    if (csrf) headers.set("X-CSRF-Token", csrf);
  }
  return headers;
}

function requestBody(data: unknown, headers: Headers): BodyInit | undefined {
  if (data === undefined || data === null) return undefined;
  if (data instanceof FormData || data instanceof URLSearchParams || data instanceof Blob || data instanceof ArrayBuffer || typeof data === "string") {
    return data as BodyInit;
  }
  headers.set("Content-Type", "application/json");
  return JSON.stringify(data);
}

async function parseResponse(response: Response, responseType?: ApiRequestConfig["responseType"]): Promise<unknown> {
  if (response.status === 204) return undefined;
  if (responseType === "response") return response;
  if (responseType === "blob") return response.blob();
  if (responseType === "arraybuffer") return response.arrayBuffer();
  if (responseType === "text") return response.text();
  const text = await response.text();
  if (!text) return undefined;
  if ((response.headers.get("content-type") ?? "").includes("json")) {
    try { return JSON.parse(text); } catch { return text; }
  }
  return text;
}

async function refreshCookies(): Promise<void> {
  await coordinateAuthRefresh(async () => {
    const timeout = combineSignal(undefined, AUTH_REFRESH_TIMEOUT_MS);
    try {
      const response = await fetch(buildApiUrl("/auth/refresh"), {
        method: "POST",
        credentials: "include",
        signal: timeout.signal,
      });
      if (!response.ok) throw new ApiError("Unable to refresh session", { response: { status: response.status, data: await parseResponse(response), headers: Object.fromEntries(response.headers.entries()) } });
    } catch (error) {
      if (isApiError(error)) throw error;
      throw new ApiError(timeout.signal?.aborted ? "Session refresh timeout" : "Failed to fetch", {
        code: timeout.signal?.aborted ? "ETIMEDOUT" : undefined, cause: error,
      });
    } finally {
      timeout.cleanup();
    }
  });
}

async function fetchWithAuthRefresh(
  url: string,
  init: RequestInit,
  retryAuth = true,
): Promise<Response> {
  const method = (init.method ?? "GET").toUpperCase();
  const response = await fetch(url, {
    ...init,
    method,
    headers: buildApiRequestHeaders(method, init.headers),
    credentials: "include",
  });

  if ((response.status === 401 || response.status === 419) && !isAuthEndpoint(url) && retryAuth) {
    try {
      await refreshCookies();
      return fetchWithAuthRefresh(url, init, false);
    } catch (error) {
      // A temporarily unreachable refresh endpoint is not an expired session.
      if (isApiError(error) && [401, 403, 419].includes(error.response?.status ?? 0)) handleAuthRedirect();
      throw error;
    }
  }
  if ((response.status === 401 || response.status === 419) && !isAuthEndpoint(url) && !retryAuth) {
    handleAuthRedirect();
  }
  return response;
}

export function fetchApiResponse(url: string, init: RequestInit = {}): Promise<Response> {
  return fetchWithAuthRefresh(url, init);
}

async function request<T>(method: string, path: string, data?: unknown, config: ApiRequestConfig = {}): Promise<ApiResponse<T>> {
  const url = buildApiRequestUrl(path, config.params);
  const headers = buildApiRequestHeaders(method, config.headers);
  const combined = combineSignal(config.signal, config.timeout ?? API_REQUEST_TIMEOUT_MS);
  try {
    let response: Response;
    try {
      if (combined.signal?.aborted) {
        // Honor an already-effective cancellation before dispatching any request.
        throw combined.signal.reason;
      }
      response = await fetchApiResponse(url, {
        method,
        headers,
        body: requestBody(data ?? config.data, headers),
        signal: combined.signal,
      });
    } catch (error) {
      if (isApiError(error)) throw error;
      const timeout = combined.signal?.aborted && !config.signal?.aborted;
      throw new ApiError(timeout ? "Request timeout" : "Failed to fetch", {
        code: timeout ? "ETIMEDOUT" : undefined,
        cause: error,
      });
    }
    const responseHeaders = Object.fromEntries(response.headers.entries());
    if (!response.ok) {
      // Error bodies are decoded as JSON or text independently of the requested
      // success format, so a JSON detail returned for a Blob download stays usable.
      const errorData = await parseResponse(response);
      throw new ApiError(`Request failed with status ${response.status}`, {
        response: { status: response.status, data: errorData, headers: responseHeaders },
      });
    }
    const parsed = await parseResponse(response, config.responseType);
    return { data: parsed as T, status: response.status, headers: responseHeaders };
  } finally {
    combined.cleanup();
  }
}

const client = {
  defaults: { baseURL: API_BASE_URL, timeout: API_REQUEST_TIMEOUT_MS },
  get: <T>(path: string, config?: ApiRequestConfig) => request<T>("GET", path, undefined, config),
  post: <T>(path: string, data?: unknown, config?: ApiRequestConfig) => request<T>("POST", path, data, config),
  put: <T>(path: string, data?: unknown, config?: ApiRequestConfig) => request<T>("PUT", path, data, config),
  patch: <T>(path: string, data?: unknown, config?: ApiRequestConfig) => request<T>("PATCH", path, data, config),
  delete: <T>(path: string, config?: ApiRequestConfig) => request<T>("DELETE", path, undefined, config),
};

export default client;

import { fetchApiResponse } from "./client";
import { sanitizeErrorMessage } from "../utils/apiError";
import { buildSseError, consumeJsonSseStream } from "./sseStream";

export type SseStreamOptions<TProgress> = {
  signal?: AbortSignal;
  onProgress?: (event: TProgress) => void;
};

type SseResultStreamParams<TProgress> = {
  url: string;
  options?: SseStreamOptions<TProgress>;
  streamFailedLabel: string;
  missingResultMessage: string;
  requestInit?: RequestInit;
};

type OpenSseStreamParams = {
  url: string;
  signal?: AbortSignal;
  streamFailedLabel: string;
  requestInit?: RequestInit;
};

export function buildJsonPostRequestInit(payload: unknown): RequestInit {
  return {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  };
}

function buildHeaders(extraHeaders?: HeadersInit): Headers {
  const headers = new Headers(extraHeaders);
  headers.set("Accept", "text/event-stream");
  return headers;
}

export async function openSseStream({
  url,
  signal,
  streamFailedLabel,
  requestInit,
}: OpenSseStreamParams): Promise<ReadableStream<Uint8Array>> {
  const method = requestInit?.method?.toUpperCase() ?? "GET";
  const response = await fetchApiResponse(url, {
    ...requestInit,
    method,
    headers: buildHeaders(requestInit?.headers),
    signal,
  });

  if (!response.ok) {
    const text = await response.text();
    throw new Error(sanitizeErrorMessage(text || `${streamFailedLabel} with status ${response.status}`, streamFailedLabel));
  }

  const contentType = response.headers.get("content-type") || "";
  if (!contentType.includes("text/event-stream")) {
    throw new Error("Unexpected stream response format");
  }
  if (!response.body) {
    throw new Error("Streaming response body is unavailable");
  }

  return response.body;
}

export async function streamApiResultWithSse<TProgress, TResult>({
  url,
  options,
  streamFailedLabel,
  missingResultMessage,
  requestInit,
}: SseResultStreamParams<TProgress>): Promise<TResult> {
  const body = await openSseStream({
    url,
    signal: options?.signal,
    streamFailedLabel,
    requestInit,
  });

  let resultPayload: TResult | null = null;

  await consumeJsonSseStream(body, ({ event, payload }) => {
    if (event === "progress") {
      options?.onProgress?.(payload as unknown as TProgress);
    } else if (event === "result") {
      resultPayload = payload as unknown as TResult;
    } else if (event === "error") {
      throw buildSseError(payload, streamFailedLabel);
    }
  });

  if (!resultPayload) {
    throw new Error(missingResultMessage);
  }
  return resultPayload;
}

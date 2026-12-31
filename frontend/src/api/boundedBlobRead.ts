/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */

/**
 * Reads at most `maxBytes + 1` bytes from a response body and cancels the
 * remainder of the stream. The extra byte keeps the cap boundary exact:
 * receiving `maxBytes + 1` bytes proves the payload is larger than
 * `maxBytes`, while a stream that ends earlier means the whole payload fit
 * inside the budget. The retained blob never exceeds `maxBytes + 1` bytes
 * even when a single chunk overshoots the limit, and the connection is
 * released as soon as the budget is spent or the read fails.
 */
export async function readBlobBounded(
  response: Response,
  maxBytes: number,
): Promise<Blob> {
  const contentType = response.headers.get("content-type") ?? "";
  const body = response.body;
  if (!body) {
    return response.blob();
  }
  const limit = maxBytes + 1;
  const reader = body.getReader();
  const chunks: Uint8Array[] = [];
  let bytesRead = 0;
  let reachedLimit = false;
  try {
    while (!reachedLimit) {
      const { done, value } = await reader.read();
      if (done) break;
      if (!value || value.byteLength === 0) continue;
      const remaining = limit - bytesRead;
      const chunk =
        value.byteLength > remaining ? value.slice(0, remaining) : value;
      chunks.push(chunk);
      bytesRead += chunk.byteLength;
      reachedLimit = bytesRead >= limit;
    }
  } finally {
    // Release the connection once the budget is spent, the payload ends, or
    // the read fails; cancelling an already closed stream is a no-op.
    await reader.cancel().catch(() => undefined);
  }
  // Stream chunks may carry the ArrayBufferLike generic; BlobPart wants the
  // narrower ArrayBuffer-backed view, so cast like the folder download does.
  return new Blob(chunks as BlobPart[], { type: contentType });
}
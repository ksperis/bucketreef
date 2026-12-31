import { describe, expect, it } from "vitest";
import { readBlobBounded } from "./boundedBlobRead";

const encoder = new TextEncoder();

const responseFromChunks = (
  chunks: string[],
  options: { contentType?: string } = {},
): Response => {
  const { contentType = "text/plain" } = options;
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      chunks.forEach((chunk) => controller.enqueue(encoder.encode(chunk)));
      controller.close();
    },
  });
  return new Response(stream, {
    headers: contentType ? { "content-type": contentType } : {},
  });
};

describe("readBlobBounded", () => {
  it("returns the whole payload when it fits inside the budget", async () => {
    const blob = await readBlobBounded(responseFromChunks(["id,value\n", "1,reef"]), 64);

    expect(await blob.text()).toBe("id,value\n1,reef");
    expect(blob.type).toBe("text/plain");
  });

  it("caps the blob at budget plus one byte and cancels the stream", async () => {
    let cancelled = false;
    // A pull-based stream that never ends, like a proxy streaming a huge object.
    const stream = new ReadableStream<Uint8Array>({
      pull(controller) {
        controller.enqueue(encoder.encode("0123456789"));
      },
      cancel() {
        cancelled = true;
      },
    });
    const response = new Response(stream, {
      headers: { "content-type": "text/plain" },
    });

    const blob = await readBlobBounded(response, 10);

    expect(blob.size).toBe(11);
    expect(cancelled).toBe(true);
  });

  it("keeps the boundary exact when the payload equals the cap", async () => {
    const exactCap = await readBlobBounded(responseFromChunks(["0123456789A"]), 10);
    expect(exactCap.size).toBe(11);

    const oneUnder = await readBlobBounded(responseFromChunks(["0123456789"]), 10);
    expect(oneUnder.size).toBe(10);
  });

  it("splits an overshooting chunk instead of retaining it whole", async () => {
    const blob = await readBlobBounded(
      responseFromChunks(["A".repeat(5000)]),
      100,
    );

    expect(blob.size).toBe(101);
  });

  it("preserves the content type of an empty body", async () => {
    const blob = await readBlobBounded(
      new Response(null, { headers: { "content-type": "text/csv" } }),
      32,
    );

    expect(blob.size).toBe(0);
    expect(blob.type).toBe("text/csv");
  });
});
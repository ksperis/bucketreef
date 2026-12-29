/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ triggerBlobDownload: vi.fn() }));

vi.mock("../../utils/download", () => ({ triggerBlobDownload: mocks.triggerBlobDownload }));

// jsdom's Blob lacks arrayBuffer(), which the zip.js BlobReader requires.
if (typeof Blob.prototype.arrayBuffer !== "function") {
  Object.defineProperty(Blob.prototype, "arrayBuffer", {
    value(this: Blob) {
      return new Promise<ArrayBuffer>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result as ArrayBuffer);
        reader.onerror = () => reject(reader.error);
        reader.readAsArrayBuffer(this);
      });
    },
    writable: true,
    configurable: true,
  });
}

import { BlobReader, TextWriter, ZipReader } from "@zip.js/zip.js";
import { downloadBrowserFolderArchive } from "./browserFolderDownload";

describe("browser folder download memory archive", () => {
  beforeEach(() => {
    mocks.triggerBlobDownload.mockReset();
  });

  it("writes a readable stored zip through the real zip writer", async () => {
    const result = await downloadBrowserFolderArchive({
      controller: new AbortController(),
      downloadBlob: async key => new Blob([key === "reports/a.txt" ? "alpha" : "beta"]),
      downloadStream: async () => new ReadableStream<Uint8Array>(),
      folderLabel: "reports",
      onDetailChange: () => undefined,
      onPhaseChange: () => undefined,
      onProgress: () => undefined,
      output: { kind: "memory" },
      parallelism: 2,
      memoryLimitBytes: 1024,
      targets: [
        { detailId: "a", key: "reports/a.txt", relativeKey: "a.txt", sizeBytes: 5 },
        { detailId: "b", key: "reports/b.txt", relativeKey: "b.txt", sizeBytes: 4 },
      ],
      totalBytes: 9,
    });

    expect(result).toEqual({ cancelled: false, failedKeys: [] });
    expect(mocks.triggerBlobDownload).toHaveBeenCalledOnce();
    const [name, blob] = mocks.triggerBlobDownload.mock.calls[0] as [string, Blob];
    expect(name).toBe("reports.zip");
    expect(blob.type).toBe("application/zip");

    const reader = new ZipReader(new BlobReader(blob));
    const entries = (await reader.getEntries()).filter(entry => !entry.directory);
    expect(entries.map(entry => entry.filename).sort()).toEqual([
      "reports/a.txt",
      "reports/b.txt",
    ]);
    expect(entries.every(entry => entry.compressionMethod === 0)).toBe(true);
    expect(
      await entries.find(entry => entry.filename === "reports/b.txt")!.getData(new TextWriter()),
    ).toBe("beta");
    await reader.close();
  });
});
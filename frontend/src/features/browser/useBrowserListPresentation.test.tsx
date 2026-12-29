/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { BrowserObject } from "../../api/browserContracts";
import {
  useBrowserListPresentation,
  type UseBrowserListPresentationOptions,
} from "./useBrowserListPresentation";

function objectFixture(
  overrides: Partial<BrowserObject> & { key: string },
): BrowserObject {
  return { size: 1, ...overrides };
}

function createOptions(
  overrides: Partial<UseBrowserListPresentationOptions> = {},
): UseBrowserListPresentationOptions {
  return {
    deletedObjects: [],
    deletedPrefixes: [],
    objects: [],
    prefix: "photos/",
    prefixes: [],
    searchScope: "prefix",
    setStorageFilter: vi.fn(),
    showFolderItems: true,
    storageFilter: "all",
    ...overrides,
  };
}

describe("useBrowserListPresentation", () => {
  it("normalizes the active prefix for downstream consumers", () => {
    const { result } = renderHook(() =>
      useBrowserListPresentation(createOptions({ prefix: "photos/sub" })),
    );

    expect(result.current.normalizedPrefix).toBe("photos/sub/");
  });

  it("builds table items from prefixes, objects, and deleted entries", () => {
    const { result } = renderHook(() =>
      useBrowserListPresentation(
        createOptions({
          deletedObjects: [
            objectFixture({ key: "photos/deleted.txt", is_delete_marker: true }),
          ],
          deletedPrefixes: ["photos/old/"],
          objects: [
            objectFixture({ key: "photos/a.txt", storage_class: "STANDARD" }),
          ],
          prefixes: ["photos/sub/"],
        }),
      ),
    );

    const types = result.current.items.map((item) => item.type);
    expect(types).toContain("folder");
    expect(types).toContain("file");
    expect(result.current.items.some((item) => item.key === "photos/a.txt")).toBe(
      true,
    );
    expect(result.current.items.some((item) => item.key === "photos/old/")).toBe(
      true,
    );
  });

  it("hides folders from the visible list when folder items are toggled off", () => {
    const options = createOptions({
      objects: [objectFixture({ key: "photos/a.txt" })],
      prefixes: ["photos/sub/"],
      showFolderItems: false,
    });
    const { result } = renderHook(() => useBrowserListPresentation(options));

    expect(result.current.items.some((item) => item.type === "folder")).toBe(
      true,
    );
    expect(
      result.current.listItems.every((item) => item.type !== "folder"),
    ).toBe(true);
  });

  it("exposes the storage classes present in the built items", () => {
    const { result } = renderHook(() =>
      useBrowserListPresentation(
        createOptions({
          objects: [
            objectFixture({ key: "photos/a.txt", storage_class: "GLACIER" }),
            objectFixture({ key: "photos/b.txt", storage_class: "STANDARD" }),
          ],
        }),
      ),
    );

    expect(result.current.searchableStorageClasses).toEqual(
      expect.arrayContaining(["GLACIER", "STANDARD"]),
    );
  });

  it("resets a storage filter that is no longer present in the listing", () => {
    const setStorageFilter = vi.fn();
    const { rerender } = renderHook(
      ({ storageFilter }: { storageFilter: string }) =>
        useBrowserListPresentation(
          createOptions({
            objects: [
              objectFixture({ key: "photos/a.txt", storage_class: "STANDARD" }),
            ],
            setStorageFilter,
            storageFilter,
          }),
        ),
      { initialProps: { storageFilter: "MYSTERY_CLASS" } },
    );

    expect(setStorageFilter).toHaveBeenCalledWith("all");

    rerender({ storageFilter: "STANDARD" });
    expect(setStorageFilter).toHaveBeenCalledTimes(1);
  });
});
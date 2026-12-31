import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { BucketMigrationListItem } from "../../../api/managerMigrations";
import { useManagerMigrationsList } from "./hooks";

const mocks = vi.hoisted(() => ({
  listMigrations: vi.fn(),
}));

vi.mock("../../../api/managerMigrations", () => ({
  listManagerMigrations: (...args: unknown[]) => mocks.listMigrations(...args),
  getManagerMigration: vi.fn(),
  streamManagerMigration: vi.fn(),
}));

function buildMigration(id: number): BucketMigrationListItem {
  return {
    id,
    source_context_id: "ctx-1",
    target_context_id: "ctx-2",
    status: "completed",
    precheck_checked_at: null,
    preparation_status: "unverified",
    preparation_completed_items: 2,
    maintenance_status: "idle",
    total_items: 2,
    completed_items: 2,
    failed_items: 0,
    canceled_items: 0,
    awaiting_items: 0,
    updated_at: "2026-03-05T10:00:01",
  };
}

describe("useManagerMigrationsList", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("reports one confirmed failure when the initial load fails", async () => {
    mocks.listMigrations.mockRejectedValueOnce(new Error("Service unavailable"));

    const { result } = renderHook(() => useManagerMigrationsList("ctx-1"));

    await waitFor(() => expect(result.current.migrationsLoading).toBe(false));
    expect(result.current.migrations).toEqual([]);
    expect(result.current.migrationsError).toBeTruthy();
  });

  it("keeps the loaded list when a manual refresh fails", async () => {
    mocks.listMigrations.mockResolvedValueOnce([buildMigration(11), buildMigration(12)]);

    const { result } = renderHook(() => useManagerMigrationsList("ctx-1"));
    await waitFor(() => expect(result.current.migrations).toHaveLength(2));

    mocks.listMigrations.mockRejectedValueOnce(new Error("Service unavailable"));
    await act(async () => {
      await result.current.refresh();
    });

    expect(result.current.migrations).toHaveLength(2);
    expect(result.current.migrationsError).toBeTruthy();
  });

  it("starts a clean consultation per context and drops a late response", async () => {
    let resolveFirst: (value: BucketMigrationListItem[]) => void = () => undefined;
    mocks.listMigrations.mockImplementationOnce(
      () =>
        new Promise<BucketMigrationListItem[]>((resolve) => {
          resolveFirst = resolve;
        }),
    );

    const { result, rerender } = renderHook(
      ({ contextId }: { contextId: string }) => useManagerMigrationsList(contextId),
      { initialProps: { contextId: "ctx-1" } },
    );
    await waitFor(() => expect(mocks.listMigrations).toHaveBeenCalledTimes(1));

    let resolveSecond: (value: BucketMigrationListItem[]) => void = () => undefined;
    mocks.listMigrations.mockImplementationOnce(
      () =>
        new Promise<BucketMigrationListItem[]>((resolve) => {
          resolveSecond = resolve;
        }),
    );
    rerender({ contextId: "ctx-2" });

    // The new context starts from a clean consultation: the previous
    // context's rows never remain visible as if they belonged to this one.
    expect(result.current.migrations).toEqual([]);
    expect(result.current.migrationsLoading).toBe(true);

    await act(async () => {
      resolveFirst([buildMigration(11)]);
    });
    // The late ctx-1 response must not land on the ctx-2 list.
    expect(result.current.migrations).toEqual([]);

    await act(async () => {
      resolveSecond([buildMigration(21)]);
    });
    await waitFor(() => expect(result.current.migrations).toHaveLength(1));
    expect(result.current.migrations[0].id).toBe(21);
    expect(mocks.listMigrations).toHaveBeenLastCalledWith(100, "ctx-2");
  });
});
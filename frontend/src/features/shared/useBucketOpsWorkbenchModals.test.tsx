/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { CephAdminBucket } from "../../api/cephAdminBuckets";
import {
  useBucketOpsWorkbenchModals,
  type BucketOpsWorkbenchAdminOpsAction,
} from "./useBucketOpsWorkbenchModals";

const bucket = (value: Record<string, unknown>) => value as CephAdminBucket;

const deleteBucketAction: BucketOpsWorkbenchAdminOpsAction = {
  kind: "delete-bucket",
  bucket: bucket({ name: "alpha" }),
};

describe("useBucketOpsWorkbenchModals", () => {
  it("starts with every modal closed", () => {
    const { result } = renderHook(() => useBucketOpsWorkbenchModals());

    expect(result.current.adminOpsAction).toBeNull();
    expect(result.current.showCompareModal).toBe(false);
    expect(result.current.showIntegrityModal).toBe(false);
    expect(result.current.showPurgeModal).toBe(false);
    expect(result.current.showUsageStatsModal).toBe(false);
    expect(result.current.showConfigBackupModal).toBe(false);
    expect(result.current.adminRunModalsOpen).toBe(false);
  });

  it("opens and closes the admin ops action", () => {
    const { result } = renderHook(() => useBucketOpsWorkbenchModals());

    act(() => result.current.openAdminOpsAction(deleteBucketAction));
    expect(result.current.adminOpsAction).toBe(deleteBucketAction);

    act(() => result.current.closeAdminOpsAction());
    expect(result.current.adminOpsAction).toBeNull();
  });

  it("opens and closes each run modal independently", () => {
    const { result } = renderHook(() => useBucketOpsWorkbenchModals());

    act(() => result.current.openCompareModal());
    expect(result.current.showCompareModal).toBe(true);
    act(() => result.current.closeCompareModal());
    expect(result.current.showCompareModal).toBe(false);

    act(() => result.current.openIntegrityModal());
    expect(result.current.showIntegrityModal).toBe(true);
    act(() => result.current.closeIntegrityModal());
    expect(result.current.showIntegrityModal).toBe(false);

    act(() => result.current.openPurgeModal());
    expect(result.current.showPurgeModal).toBe(true);
    act(() => result.current.closePurgeModal());
    expect(result.current.showPurgeModal).toBe(false);

    act(() => result.current.openUsageStatsModal());
    expect(result.current.showUsageStatsModal).toBe(true);
    act(() => result.current.closeUsageStatsModal());
    expect(result.current.showUsageStatsModal).toBe(false);
  });

  it("opens and closes the config backup modal", () => {
    const { result } = renderHook(() => useBucketOpsWorkbenchModals());

    act(() => result.current.openConfigBackupModal());
    expect(result.current.showConfigBackupModal).toBe(true);
    act(() => result.current.closeConfigBackupModal());
    expect(result.current.showConfigBackupModal).toBe(false);
  });

  it("reports admin run modals for the page dim state", () => {
    const { result } = renderHook(() => useBucketOpsWorkbenchModals());

    act(() => result.current.openIntegrityModal());
    expect(result.current.adminRunModalsOpen).toBe(true);

    act(() => result.current.openPurgeModal());
    expect(result.current.adminRunModalsOpen).toBe(true);

    act(() => {
      result.current.closeIntegrityModal();
      result.current.closePurgeModal();
    });
    expect(result.current.adminRunModalsOpen).toBe(false);

    act(() => result.current.openConfigBackupModal());
    expect(result.current.adminRunModalsOpen).toBe(false);
  });
});
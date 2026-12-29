/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { useCallback, useState } from "react";
import type { CephAdminBucket } from "../../api/cephAdminBuckets";
import type { CephAdminAdminOpsAction } from "../cephAdmin/CephAdminAdminOpsModal";

export type BucketOpsWorkbenchAdminOpsAction = Extract<
  CephAdminAdminOpsAction,
  { bucket: CephAdminBucket }
>;

export function useBucketOpsWorkbenchModals() {
  const [adminOpsAction, setAdminOpsAction] =
    useState<BucketOpsWorkbenchAdminOpsAction | null>(null);
  const [showCompareModal, setShowCompareModal] = useState(false);
  const [showIntegrityModal, setShowIntegrityModal] = useState(false);
  const [showPurgeModal, setShowPurgeModal] = useState(false);
  const [showUsageStatsModal, setShowUsageStatsModal] = useState(false);
  const [showConfigBackupModal, setShowConfigBackupModal] = useState(false);

  const closeAdminOpsAction = useCallback(() => setAdminOpsAction(null), []);
  const openAdminOpsAction = useCallback(
    (action: BucketOpsWorkbenchAdminOpsAction) => setAdminOpsAction(action),
    [],
  );
  const closeCompareModal = useCallback(() => setShowCompareModal(false), []);
  const openCompareModal = useCallback(() => setShowCompareModal(true), []);
  const closeIntegrityModal = useCallback(
    () => setShowIntegrityModal(false),
    [],
  );
  const openIntegrityModal = useCallback(() => setShowIntegrityModal(true), []);
  const closePurgeModal = useCallback(() => setShowPurgeModal(false), []);
  const openPurgeModal = useCallback(() => setShowPurgeModal(true), []);
  const closeUsageStatsModal = useCallback(
    () => setShowUsageStatsModal(false),
    [],
  );
  const openUsageStatsModal = useCallback(() => setShowUsageStatsModal(true), []);
  const closeConfigBackupModal = useCallback(
    () => setShowConfigBackupModal(false),
    [],
  );
  const openConfigBackupModal = useCallback(
    () => setShowConfigBackupModal(true),
    [],
  );

  const adminRunModalsOpen =
    showCompareModal ||
    showIntegrityModal ||
    showPurgeModal ||
    showUsageStatsModal;

  return {
    adminOpsAction,
    adminRunModalsOpen,
    closeAdminOpsAction,
    closeCompareModal,
    closeConfigBackupModal,
    closeIntegrityModal,
    closePurgeModal,
    closeUsageStatsModal,
    openAdminOpsAction,
    openCompareModal,
    openConfigBackupModal,
    openIntegrityModal,
    openPurgeModal,
    openUsageStatsModal,
    showCompareModal,
    showConfigBackupModal,
    showIntegrityModal,
    showPurgeModal,
    showUsageStatsModal,
  };
}
/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { useEffect, useMemo, useRef, useState } from "react";

import {
  streamCephAdminBucketIndexChecks,
  type BucketIndexCheckProgress,
  type BucketIndexCheckResult,
} from "../../api/bucketIndexCheck";
import type { RgwBucketReference } from "../../api/bucketOperation";
import PageBanner from "../../components/PageBanner";
import WorkflowPage from "../../components/WorkflowPage";
import SettingsNavigationGuard from "../../components/settings/SettingsNavigationGuard";
import UiButton from "../../components/ui/UiButton";
import UiInput from "../../components/ui/UiInput";
import UiProgressBar from "../../components/ui/UiProgressBar";
import { cx, uiMutedTextClass, uiTitleTextClass } from "../../components/ui/styles";
import { extractApiError, isCancelledError } from "../../utils/apiError";
import { formatNumber } from "../../utils/format";
import { roundedClampedPercentageOf } from "../../utils/numbers";
import { BucketOperationStopBar } from "../shared/bucketOperationRunUi";
import { cephAdminPageBreadcrumbs } from "./cephAdminBreadcrumbs";
import { useCephAdminI18n } from "./cephAdminI18n";

type Props = {
  endpointId: number;
  endpointName?: string | null;
  targets: RgwBucketReference[];
  onClose: () => void;
};

export default function CephAdminBucketIndexCheckPage({ endpointId, endpointName, targets, onClose }: Props) {
  const { text: surfaceText } = useCephAdminI18n();
  const [parallelism, setParallelism] = useState(4);
  const [progress, setProgress] = useState<BucketIndexCheckProgress | null>(null);
  const [result, setResult] = useState<BucketIndexCheckResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const abortRef = useRef<AbortController | null>(null);

  const progressPercent = useMemo(() => {
    if (!progress) return 0;
    return roundedClampedPercentageOf(progress.completed_buckets, progress.total_buckets) ?? 0;
  }, [progress]);

  // The mounted page owns its stream: an unmount without an explicit stop
  // still releases the running request.
  useEffect(() => () => abortRef.current?.abort(), []);

  const runChecks = async () => {
    if (running || targets.length === 0 || targets.length > 200) return;
    setError(null);
    setMessage(null);
    setResult(null);
    setProgress(null);
    const controller = new AbortController();
    abortRef.current = controller;
    setRunning(true);
    try {
      const nextResult = await streamCephAdminBucketIndexChecks(
        endpointId,
        { targets, parallelism: Math.max(1, Math.min(16, Math.trunc(parallelism || 4))) },
        { signal: controller.signal, onProgress: setProgress }
      );
      setResult(nextResult);
      setMessage(
        nextResult.status === "completed"
          ? surfaceText("All bucket index checks completed.")
          : surfaceText(
              nextResult.failed_buckets === 1
                ? "{count} bucket index check failed."
                : "{count} bucket index checks failed.",
              { count: formatNumber(nextResult.failed_buckets) },
            )
      );
    } catch (runError) {
      if (isCancelledError(runError)) {
        setMessage(surfaceText("Bucket index checks stopped."));
      } else {
        setError(extractApiError(runError, surfaceText("Bucket index checks failed.")));
      }
    } finally {
      abortRef.current = null;
      setRunning(false);
    }
  };

  const stopChecks = () => {
    abortRef.current?.abort();
  };

  const closePage = () => {
    abortRef.current?.abort();
    onClose();
  };

  return (
    <>
      <WorkflowPage
        title={surfaceText("Check bucket indexes")}
        description={surfaceText("Run read-only RGW Admin Ops diagnostics across the selected buckets and review each result.")}
        breadcrumbs={cephAdminPageBreadcrumbs("buckets", { label: surfaceText("Index checks") })}
        onBack={closePage}
        backLabel={surfaceText("Back to bucket selection")}
        backDisabled={running}
        contentClassName="min-w-0"
      >
        <div className="space-y-4">
          <PageBanner tone="warning">
            {surfaceText("This bulk action is read-only. Index repairs remain available only from the unitary RGW Admin Ops action.")}</PageBanner>
          {error && <PageBanner tone="error">{error}</PageBanner>}
          {message && <PageBanner tone={result?.status === "completed" ? "success" : "warning"}>{message}</PageBanner>}

          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[color:var(--ui-border-soft)] pb-3">
            <div>
              <p className={cx("ui-body font-semibold", uiTitleTextClass)}>
                {surfaceText(targets.length === 1 ? "{count} bucket" : "{count} buckets", { count: targets.length })}
              </p>
              <p className={cx("ui-caption", uiMutedTextClass)}>{endpointName || `Endpoint ${endpointId}`} {surfaceText("· RGW Admin Ops")}</p>
            </div>
            <div className="ui-wrap-row">
              <UiInput
                label={surfaceText("Parallelism")}
                type="number"
                min={1}
                max={16}
                value={parallelism}
                disabled={running}
                onChange={(event) => setParallelism(Number(event.target.value))}
                fieldClassName="w-24"
                size="compact"
              />
              {!running && (
                <UiButton size="sm" onClick={() => void runChecks()} disabled={targets.length === 0 || targets.length > 200}>
                  {surfaceText("Run index checks")}</UiButton>
              )}
            </div>
          </div>

          {progress && (
            <div className="space-y-2 border-b border-[color:var(--ui-border-soft)] pb-4">
              <div className="flex items-center justify-between gap-2 ui-caption font-semibold">
                <span>{progress.message || surfaceText("Checking bucket indexes")}</span>
                <span>{progressPercent}%</span>
              </div>
              <UiProgressBar value={progressPercent} label={surfaceText("Bucket index check progress")} />
            </div>
          )}

          <div className="overflow-x-auto rounded-md border border-[color:var(--ui-border-soft)]">
            <table className="ui-data-table ui-data-table-fixed min-w-full">
              <thead>
                <tr>
                  <th className="text-left">{surfaceText("Bucket")}</th>
                  <th className="text-left">{surfaceText("Tenant")}</th>
                  <th className="text-left">{surfaceText("Status")}</th>
                  <th className="text-left">{surfaceText("Result")}</th>
                </tr>
              </thead>
              <tbody>
                {(result?.buckets ?? targets.map((target) => ({ ...target, status: "pending" as const, message: surfaceText("Not run yet") }))).map((item) => (
                  <tr key={`${item.tenant ?? ""}:${item.name}`}>
                    <td className="font-mono">{item.name}</td>
                    <td>{item.tenant || "—"}</td>
                    <td>
                      <span className={item.status === "completed" ? "text-emerald-700 dark:text-emerald-300" : item.status === "failed" ? "text-rose-700 dark:text-rose-300" : uiMutedTextClass}>
                        {item.status === "completed" ? surfaceText("Completed") : item.status === "failed" ? surfaceText("Failed") : surfaceText("Pending")}
                      </span>
                    </td>
                    <td className="max-w-xl whitespace-normal">{item.message}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {running && (
            <BucketOperationStopBar stopLabel={surfaceText("Stop")} onStop={stopChecks} />
          )}
        </div>
      </WorkflowPage>
      <SettingsNavigationGuard
        dirty={running}
        discardDisabled={running}
        title={surfaceText("Operation in progress")}
        description={surfaceText("Wait for the operation to finish, or stop it before leaving this page.")}
        confirmLabel={surfaceText("Leave page")}
        cancelLabel={surfaceText("Stay here")}
        closeLabel={surfaceText("Close")}
      />
    </>
  );
}

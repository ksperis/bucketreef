/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useEffect, useState } from "react";
import type { CephAdminEntityMetrics } from "../../api/cephAdminMetrics";
import { extractApiError } from "../../utils/apiError";

type LoadMetrics = () => Promise<CephAdminEntityMetrics>;

export function useCephAdminDrawerMetrics(load: LoadMetrics, enabled: boolean, attempt = 0) {
  const [result, setResult] = useState<{
    load: LoadMetrics;
    attempt: number;
    metrics: CephAdminEntityMetrics | null;
    error: string | null;
  } | null>(null);

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    load().then(
      (metrics) => {
        if (!cancelled) setResult({ load, attempt, metrics, error: null });
      },
      (error: unknown) => {
        if (!cancelled) setResult({ load, attempt, metrics: null, error: extractApiError(error, "Unexpected error") });
      },
    );
    return () => { cancelled = true; };
  }, [attempt, enabled, load]);

  const current = enabled && result?.load === load && result.attempt === attempt ? result : null;
  return { metrics: current?.metrics ?? null, error: current?.error ?? null, loading: enabled && !current };
}

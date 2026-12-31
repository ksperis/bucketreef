/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useEffect, useState } from "react";
import { extractApiError } from "../../utils/apiError";

export default function useOrganizationRead<T>(
  load: (signal: AbortSignal) => Promise<T>, fallback: string, revision = 0,
) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const request = new AbortController();
    setData(null);
    setError(null);
    void load(request.signal).then((value) => {
      if (!request.signal.aborted) setData(value);
    }).catch((cause) => {
      if (!request.signal.aborted) setError(extractApiError(cause, fallback));
    });
    return () => request.abort();
  }, [load, fallback, attempt, revision]);
  return { data, error, retry: () => setAttempt((value) => value + 1) };
}

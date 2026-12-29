/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useRef } from "react";
import client from "../../api/client";
import type { AllocationOperation } from "../../api/organizations";

export function allocationOperationPending(operation: AllocationOperation): boolean {
  return operation.state !== "confirmed" && operation.state !== "failed";
}

export default function useAllocationRequests() {
  const requestIds = useRef(new Map<string, string>());

  async function submit(method: "post" | "put", path: string, payload: Record<string, unknown>) {
    const signature = JSON.stringify([method, path, payload]);
    const requestId = requestIds.current.get(signature) ?? crypto.randomUUID();
    requestIds.current.set(signature, requestId);
    // Keep the ID after a lost response. Only a terminal receipt can close it.
    const { data } = await client[method]<AllocationOperation>(path, { ...payload, request_id: requestId });
    if (!allocationOperationPending(data) && requestIds.current.get(signature) === requestId) {
      requestIds.current.delete(signature);
    }
    return data;
  }

  async function refresh(allocationPath: string, operationId: string) {
    const { data } = await client.get<AllocationOperation>(`${allocationPath}/operations/${operationId}`);
    if (!allocationOperationPending(data)) {
      for (const [signature, requestId] of requestIds.current) {
        if (requestId === operationId) requestIds.current.delete(signature);
      }
    }
    return data;
  }

  return { submit, refresh };
}

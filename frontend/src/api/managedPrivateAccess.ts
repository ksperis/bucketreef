/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import client from "./client";
export async function retryManagedPrivateAccessCleanup(connectionId: number): Promise<void> {
  await client.post(`/manager/private-access/${connectionId}/retry-cleanup`);
}

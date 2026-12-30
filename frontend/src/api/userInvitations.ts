/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import client from "./client";
import type { UiLanguage } from "../components/language";

export type UserInvitation = {
  state: "pending" | "expired" | "needs_resend" | "accepted" | "revoked" | "closed";
  delivery: "sending" | "sent" | "failed" | "uncertain";
  issued_at: string;
  expires_at: string;
  accepted_at: string | null;
  revoked_at: string | null;
  can_resend: boolean;
  can_revoke: boolean;
};

export type InviteUserIdentity = { email: string; full_name?: string | null; language: UiLanguage };
export type InvitationAction = "resend" | "revoke";

export async function changeUserInvitation<T>(usersPath: string, userId: number, action: InvitationAction): Promise<T> {
  const { data } = await client.post<T>(
    `${usersPath}/${userId}/invitation/${action}`, action === "revoke" ? { confirmed: true } : undefined,
  );
  return data;
}

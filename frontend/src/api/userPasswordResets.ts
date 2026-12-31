/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import client from "./client";

export type PasswordResetState = "pending" | "expired" | "needs_resend" | "consumed" | "revoked";
export type PasswordResetDelivery = "sending" | "sent" | "failed" | "uncertain";

/** Single-use password reset link state, mirroring the backend PasswordResetDetails. */
export type PasswordResetDetails = {
  state: PasswordResetState;
  delivery: PasswordResetDelivery;
  issued_at: string;
  expires_at: string;
  consumed_at: string | null;
  revoked_at: string | null;
  can_resend: boolean;
  can_revoke: boolean;
};

/** Admin-requested reset link for a managed user (204 on success). */
export async function requestAdminUserPasswordReset(userId: number): Promise<void> {
  await client.post(`/admin/users/${userId}/password-reset`);
}

export async function revokeAdminUserPasswordReset(userId: number): Promise<void> {
  await client.post(`/admin/users/${userId}/password-reset/revoke`, { confirmed: true });
}

/** Public "Forgot your password?" request. The backend answers identically for
 * every outcome (eligible, unknown address, disabled setting, unusable relay);
 * the generic confirmation shown to the user is localized client-side. */
export async function requestPublicPasswordReset(email: string): Promise<void> {
  await client.post("/auth/password-reset/request", { email });
}

/** Consume a single-use reset link and set the new password (204 on success;
 * 404 password_reset_unavailable, 400 password_reset_password_policy, 429). */
export async function acceptPasswordReset(token: string, password: string): Promise<void> {
  await client.post("/auth/password-reset/accept", { token, password });
}
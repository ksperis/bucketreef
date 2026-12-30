/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { isApiError } from "../../api/client";
import { extractApiErrorCode } from "../../utils/apiError";
import type { SharedText } from "./sharedI18n";

export function userInvitationError(error: unknown, text: SharedText, creating: boolean): string | null {
  const code = extractApiErrorCode(error);
  if (code === "invitation_configuration") {
    return text("Email invitations require a configured SMTP relay and a trusted invitation origin.");
  }
  if (code === "invitation_invalid_request") return text("Check the invitation form and try again.");
  if (code === "invitation_already_accepted") {
    return text("This invitation has already been accepted. Disable the account from its record to remove access.");
  }
  if (isApiError(error) && error.response?.status === 409) {
    return text(creating ? "This email address is unavailable." : "This invitation has changed. Refresh the user and try again.");
  }
  return null;
}

/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { PasswordResetDetails } from "../../api/userPasswordResets";
import { useConfirmActionDialog } from "../../components/useConfirmActionDialog";
import { SettingsItem, SettingsSection } from "../../components/settings/SettingsLayout";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import { intlLocale } from "../../i18n";
import { formatLocalDateTime } from "../../utils/dateTime";
import { useSharedI18n } from "./sharedI18n";

const stateLabels = {
  pending: "Reset link pending",
  expired: "Reset link expired",
  needs_resend: "New reset link needed",
  consumed: "Reset link used",
  revoked: "Reset link revoked",
} as const;

const deliveryLabels = {
  sending: "Sending reset email. Refresh the user to check the result.",
  sent: "Reset email accepted by the relay.",
  failed: "The reset email could not be sent.",
  uncertain: "Reset email delivery is unconfirmed.",
} as const;

export default function PasswordResetPanel({
  passwordReset, hasLocalPassword, smtpConfigured, busy, onRequest, onRevoke,
}: {
  passwordReset?: PasswordResetDetails | null;
  hasLocalPassword: boolean;
  smtpConfigured: boolean;
  busy: boolean;
  onRequest: () => Promise<void> | void;
  onRevoke: () => Promise<void> | void;
}) {
  const { locale, text } = useSharedI18n();
  const { requestConfirmation, confirmationDialog } = useConfirmActionDialog();
  // A reset link only exists for an account that owns a local password; a
  // federated-only account resets its password at the identity provider.
  if (!hasLocalPassword) {
    return (
      <SettingsSection presentation="compact" title={text("Password reset")}>
        <p className="settings-description">{text("This account has no local password. It signs in through an identity provider; reset the password there.")}</p>
      </SettingsSection>
    );
  }
  const canResend = passwordReset?.can_resend === true;
  const canRevoke = passwordReset?.can_revoke === true;
  // With no link yet the only action is the initial send; once a link exists a
  // resend replaces it and a revoke is offered while it is still usable.
  const showSend = !passwordReset || canResend;
  const closedDate = passwordReset?.state === "consumed" ? passwordReset.consumed_at
    : passwordReset?.state === "revoked" ? passwordReset.revoked_at
    : null;
  const deliveryTone = passwordReset?.delivery === "sent" ? "success"
    : passwordReset?.delivery === "sending" ? "info" : "warning";
  const sendDisabled = busy || !smtpConfigured;
  const hasActions = showSend || canRevoke;
  const actions = hasActions ? (
    <div className="ui-wrap-row">
      {showSend && (
        <UiButton variant={passwordReset ? "secondary" : "primary"} disabled={sendDisabled} onClick={() => void onRequest()}>
          {text(passwordReset ? "Resend reset link" : "Send reset link")}
        </UiButton>
      )}
      {canRevoke && (
        <UiButton variant="danger" disabled={busy || !smtpConfigured} onClick={() => requestConfirmation({
          title: text("Revoke reset link"),
          description: text("The reset link will stop working. The current password and sessions remain valid."),
          confirmLabel: text("Revoke reset link"),
          cancelLabel: text("Cancel"),
          onConfirm: () => void onRevoke(),
        })}>
          {text("Revoke reset link")}
        </UiButton>
      )}
    </div>
  ) : null;
  return (
    <SettingsSection
      presentation="compact"
      title={text("Password reset")}
      description={text("Send a single-use link so the person can choose a new password. The link is valid for 30 minutes and replaces any previous link.")}
    >
      {passwordReset ? (
        <SettingsItem
          compact
          title={text(stateLabels[passwordReset.state])}
          description={
            <>
              {passwordReset.state === "pending" && (
                <span className="block">
                  {text("Link expires: {date}", { date: formatLocalDateTime(passwordReset.expires_at, intlLocale(locale)) })}
                </span>
              )}
              {closedDate && (
                <span className="block">
                  {text(passwordReset.state === "consumed" ? "Used on {date}" : "Revoked on {date}", {
                    date: formatLocalDateTime(closedDate, intlLocale(locale)),
                  })}
                </span>
              )}
              {canResend && (
                <UiInlineMessage tone={deliveryTone} role="status">{text(deliveryLabels[passwordReset.delivery])}</UiInlineMessage>
              )}
            </>
          }
          action={actions}
        />
      ) : (
        <SettingsItem compact title={text("No reset link sent yet.")} action={actions} />
      )}
      {!smtpConfigured && (
        <UiInlineMessage tone="warning" role="status">
          {text("SMTP relay is not configured. Sending is disabled until an administrator configures it in General settings.")}
        </UiInlineMessage>
      )}
      {confirmationDialog}
    </SettingsSection>
  );
}
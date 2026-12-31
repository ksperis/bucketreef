/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { InvitationAction, UserInvitation } from "../../api/userInvitations";
import { useConfirmActionDialog } from "../../components/useConfirmActionDialog";
import { SettingsItem, SettingsSection } from "../../components/settings/SettingsLayout";
import UiBadge from "../../components/ui/UiBadge";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import { intlLocale } from "../../i18n";
import { formatLocalDateTime } from "../../utils/dateTime";
import { useSharedI18n } from "./sharedI18n";

const stateLabels: Record<UserInvitation["state"], string> = {
  pending: "Invitation pending",
  expired: "Invitation expired",
  needs_resend: "New invitation link needed",
  accepted: "Invitation accepted",
  revoked: "Invitation revoked",
  closed: "Invitation closed",
};

// Federated (ldap/oidc) welcome rows track the delivery of a welcome message
// only: they never carry a token, so they never reach "accepted" or "expired".
const welcomeStateLabels: Partial<Record<UserInvitation["state"], string>> = {
  pending: "Welcome email pending",
  needs_resend: "Welcome email needs to be sent",
  revoked: "Welcome email revoked",
  closed: "Welcome email closed",
};

const deliveryLabels = {
  sending: "Sending invitation email. Refresh the user to check the result.",
  sent: "Invitation email accepted by the relay.",
  failed: "Account created. The invitation email could not be sent.",
  uncertain: "Account created. Invitation email delivery is unconfirmed.",
} as const;

const welcomeDeliveryLabels = {
  sending: "Sending welcome email. Refresh the user to check the result.",
  sent: "Welcome email accepted by the relay.",
  failed: "The welcome email could not be sent.",
  uncertain: "Welcome email delivery is unconfirmed.",
} as const;

function isWelcome(invitation?: UserInvitation | null): boolean {
  return invitation != null && invitation.identity_source !== "local";
}

function invitationStateLabel(invitation: UserInvitation): string {
  if (isWelcome(invitation)) {
    return welcomeStateLabels[invitation.state] ?? stateLabels[invitation.state];
  }
  return stateLabels[invitation.state];
}

export function UserInvitationBadge({ invitation }: { invitation: UserInvitation }) {
  const { text } = useSharedI18n();
  const tone = invitation.state === "accepted" ? "success"
    : invitation.state === "pending" ? "primary"
    : invitation.can_revoke ? "warning" : "neutral";
  return <UiBadge tone={tone}>{text(invitationStateLabel(invitation))}</UiBadge>;
}

export default function UserInvitationPanel({
  invitation, busy, onChange,
}: {
  invitation?: UserInvitation | null;
  busy: boolean;
  onChange: (action: InvitationAction) => Promise<void>;
}) {
  const { locale, text } = useSharedI18n();
  const { requestConfirmation, confirmationDialog } = useConfirmActionDialog();
  const welcome = isWelcome(invitation);
  const actionable = invitation?.state === "pending" || invitation?.state === "expired" || invitation?.state === "needs_resend";
  const deliveryTone = invitation?.delivery === "sent" ? "success"
    : invitation?.delivery === "sending" ? "info" : "warning";
  const closedDate = invitation?.state === "accepted" ? invitation.accepted_at
    : invitation?.state === "revoked" ? invitation.revoked_at
    : null;
  const deliveryMessage = invitation
    ? (welcome ? welcomeDeliveryLabels[invitation.delivery] : deliveryLabels[invitation.delivery])
    : deliveryLabels.sending;
  const actions = invitation?.can_revoke ? (
    <div className="ui-wrap-row">
      <UiButton variant="secondary" disabled={busy || !invitation.can_resend} onClick={() => void onChange("resend")}>
        {text(welcome ? "Resend welcome email" : "Resend invitation")}
      </UiButton>
      <UiButton variant="danger" disabled={busy} onClick={() => requestConfirmation({
        title: text(welcome ? "Revoke welcome email" : "Revoke invitation"),
        description: text(welcome
          ? "The welcome email tracking will stop for this account."
          : "This link will stop working and the account will remain inactive."),
        confirmLabel: text(welcome ? "Revoke welcome email" : "Revoke invitation"),
        cancelLabel: text("Cancel"),
        onConfirm: () => onChange("revoke"),
      })}>
        {text(welcome ? "Revoke welcome email" : "Revoke invitation")}
      </UiButton>
    </div>
  ) : null;
  return (
    <SettingsSection presentation="compact" title={text(welcome ? "Welcome email" : "Email invitation")}>
      {invitation ? (
        <SettingsItem
          compact
          title={text(invitationStateLabel(invitation))}
          description={
            <>
              {closedDate && (
                <span className="block">
                  {text(invitation.state === "accepted" ? "Accepted on {date}" : "Revoked on {date}", {
                    date: formatLocalDateTime(closedDate, intlLocale(locale)),
                  })}
                </span>
              )}
              {/* Welcome rows carry no security expiry; only local activation links do. */}
              {actionable && !welcome && (
                <span className="block">
                  {text("Link expiry: {date}", { date: formatLocalDateTime(invitation.expires_at, intlLocale(locale)) })}
                </span>
              )}
              {actionable && (
                <UiInlineMessage tone={deliveryTone} role="status">{text(deliveryMessage)}</UiInlineMessage>
              )}
            </>
          }
          action={actions}
        />
      ) : <p className="settings-description">{text(welcome ? "No welcome email for this account." : "No email invitation for this account.")}</p>}
      {confirmationDialog}
    </SettingsSection>
  );
}
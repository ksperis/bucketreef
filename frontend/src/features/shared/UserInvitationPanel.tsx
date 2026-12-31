/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { InvitationAction, UserInvitation } from "../../api/userInvitations";
import { useConfirmActionDialog } from "../../components/useConfirmActionDialog";
import { SettingsItem, SettingsSection } from "../../components/settings/SettingsLayout";
import UiBadge from "../../components/ui/UiBadge";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import { uiMutedTextClass } from "../../components/ui/styles";
import { WorkflowSection } from "../../components/WorkflowPage";
import { intlLocale } from "../../i18n";
import { formatLocalDateTime } from "../../utils/dateTime";
import { useSharedI18n } from "./sharedI18n";

const stateLabels = {
  pending: "Invitation pending",
  expired: "Invitation expired",
  needs_resend: "New invitation link needed",
  accepted: "Invitation accepted",
  revoked: "Invitation revoked",
  closed: "Invitation closed",
} as const;

const deliveryLabels = {
  sending: "Sending invitation email. Refresh the user to check the result.",
  sent: "Invitation email accepted by the relay.",
  failed: "Account created. The invitation email could not be sent.",
  uncertain: "Account created. Invitation email delivery is unconfirmed.",
} as const;

export function UserInvitationBadge({ invitation }: { invitation: UserInvitation }) {
  const { text } = useSharedI18n();
  const tone = invitation.state === "accepted" ? "success"
    : invitation.state === "pending" ? "primary"
    : invitation.can_revoke ? "warning" : "neutral";
  return <UiBadge tone={tone}>{text(stateLabels[invitation.state])}</UiBadge>;
}

export default function UserInvitationPanel({
  invitation, busy, onChange, presentation = "workflow",
}: {
  invitation: UserInvitation;
  busy: boolean;
  onChange: (action: InvitationAction) => Promise<void>;
  presentation?: "workflow" | "compact";
}) {
  const { locale, text } = useSharedI18n();
  const { requestConfirmation, confirmationDialog } = useConfirmActionDialog();
  const actionable = invitation.state === "pending" || invitation.state === "expired" || invitation.state === "needs_resend";
  const deliveryTone = invitation.delivery === "sent" ? "success"
    : invitation.delivery === "sending" ? "info" : "warning";
  const closedDate = invitation.state === "accepted" ? invitation.accepted_at
    : invitation.state === "revoked" ? invitation.revoked_at
    : null;
  const actions = invitation.can_revoke ? (
    <div className="ui-wrap-row">
      <UiButton variant="secondary" disabled={busy || !invitation.can_resend} onClick={() => void onChange("resend")}>
        {text("Resend invitation")}
      </UiButton>
      <UiButton variant="danger" disabled={busy} onClick={() => requestConfirmation({
        title: text("Revoke invitation"),
        description: text("This link will stop working and the account will remain inactive."),
        confirmLabel: text("Revoke invitation"),
        cancelLabel: text("Cancel"),
        onConfirm: () => onChange("revoke"),
      })}>
        {text("Revoke invitation")}
      </UiButton>
    </div>
  ) : null;
  if (presentation === "compact") {
    return (
      <SettingsSection presentation="compact" title={text("Email invitation")}>
        <SettingsItem
          compact
          title={text(stateLabels[invitation.state])}
          description={
            <>
              {closedDate && (
                <span className="block">
                  {text(invitation.state === "accepted" ? "Accepted on {date}" : "Revoked on {date}", {
                    date: formatLocalDateTime(closedDate, intlLocale(locale)),
                  })}
                </span>
              )}
              {actionable && (
                <span className="block">
                  {text("Link expiry: {date}", { date: formatLocalDateTime(invitation.expires_at, intlLocale(locale)) })}
                </span>
              )}
              {actionable && (
                <UiInlineMessage tone={deliveryTone} role="status">{text(deliveryLabels[invitation.delivery])}</UiInlineMessage>
              )}
            </>
          }
          action={actions}
        />
        {confirmationDialog}
      </SettingsSection>
    );
  }
  return (
    <WorkflowSection title={text("Email invitation")}>
      <div className="space-y-2">
        <UserInvitationBadge invitation={invitation} />
        {closedDate && (
          <p className={uiMutedTextClass}>
            {text(invitation.state === "accepted" ? "Accepted on {date}" : "Revoked on {date}", {
              date: formatLocalDateTime(closedDate, intlLocale(locale)),
            })}
          </p>
        )}
        {actionable && (
          <>
            <p className={uiMutedTextClass}>
              {text("Link expiry: {date}", { date: formatLocalDateTime(invitation.expires_at, intlLocale(locale)) })}
            </p>
            <UiInlineMessage tone={deliveryTone} role="status">{text(deliveryLabels[invitation.delivery])}</UiInlineMessage>
          </>
        )}
        {actions}
      </div>
      {confirmationDialog}
    </WorkflowSection>
  );
}

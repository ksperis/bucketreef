# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from datetime import datetime
import logging
import smtplib
from typing import Optional

from app.core.config import get_settings
from app.models.app_settings import QuotaNotificationSettings
from app.services import smtp_mailer
from app.services.email_templates import badge_color_for, render_notice_email_html
from app.services.quota_subject import SubjectContext
from app.utils.normalize import normalize_optional_email
from app.utils.time import utcnow


logger = logging.getLogger(__name__)


class QuotaAlertEmailService:
    """Configure and deliver quota alert and SMTP test messages."""

    def __init__(self) -> None:
        self.smtp_password = (
            get_settings().smtp_password or ""
        ).strip() or None

    def build_mailer(
        self,
        notification_settings: QuotaNotificationSettings,
    ) -> tuple[Optional[smtp_mailer.SMTPMailer], Optional[str]]:
        return smtp_mailer.build_configured_mailer(notification_settings, self.smtp_password)

    def send_test_email(
        self,
        *,
        notification_settings: QuotaNotificationSettings,
        recipient_email: Optional[str],
    ) -> dict[str, str]:
        recipient = normalize_optional_email(recipient_email)
        if not recipient:
            raise ValueError(
                "Current user email is required to send a test email."
            )

        mailer, reason = self.build_mailer(notification_settings)
        if mailer is None:
            raise ValueError(
                reason or "SMTP not configured."
            )

        checked_at = utcnow()
        subject = "[BucketReef TEST] SMTP configuration"
        body = (
            "This is a test email for the BucketReef SMTP "
            "configuration.\n"
            "It verifies email delivery for UI account invitations "
            "and quota notifications.\n"
            "\n"
            f"SMTP host: {notification_settings.smtp_host or 'n/a'}\n"
            f"SMTP port: {notification_settings.smtp_port}\n"
            f"STARTTLS: "
            f"{'enabled' if notification_settings.smtp_starttls else 'disabled'}\n"
            f"Sent at (UTC): {checked_at.isoformat()}\n"
        )
        html_body = render_notice_email_html(
            title="BucketReef SMTP test",
            badge=("Test", badge_color_for("test")),
            intro=(
                "This test message verifies SMTP delivery for UI account "
                "invitations and quota notifications."
            ),
            details=[
                ("SMTP host", notification_settings.smtp_host or "n/a"),
                ("SMTP port", str(notification_settings.smtp_port)),
                ("STARTTLS", "enabled" if notification_settings.smtp_starttls else "disabled"),
                ("Sent at (UTC)", checked_at.isoformat()),
            ],
        )
        try:
            mailer.send(
                recipients=[recipient],
                subject=subject,
                body=body,
                html_body=html_body,
            )
        except (OSError, smtplib.SMTPException) as exc:
            raise ValueError(f"Unable to send test email: {exc}") from exc

        return {
            "recipient": recipient,
        }

    @staticmethod
    def send_alert_email(
        *,
        mailer: Optional[smtp_mailer.SMTPMailer],
        recipients: list[str],
        subject: SubjectContext,
        alert_level: str,
        ratio_pct: Optional[float],
        threshold_percent: int,
        used_bytes: int,
        used_objects: int,
        quota_size_bytes: Optional[int],
        quota_objects: Optional[int],
        checked_at: datetime,
    ) -> bool:
        if mailer is None:
            return False
        ratio_display = (
            f"{ratio_pct:.3f}" if ratio_pct is not None else "n/a"
        )
        email_subject = (
            f"[Quota {alert_level.upper()}] "
            f"{subject.subject_type}:{subject.subject_name}"
        )
        body = (
            f"Quota alert level: {alert_level}\n"
            f"Subject type: {subject.subject_type}\n"
            f"Subject: {subject.subject_name}\n"
            f"Identifier: {subject.subject_identifier}\n"
            f"Endpoint: {subject.endpoint_name}\n"
            f"Threshold percent: {threshold_percent}\n"
            f"Usage ratio (%): {ratio_display}\n"
            f"Used bytes: {used_bytes}\n"
            f"Quota bytes: "
            f"{quota_size_bytes if quota_size_bytes is not None else 'unlimited'}\n"
            f"Used objects: {used_objects}\n"
            f"Quota objects: "
            f"{quota_objects if quota_objects is not None else 'unlimited'}\n"
            f"Checked at (UTC): {checked_at.isoformat()}\n"
        )
        html_body = render_notice_email_html(
            title="Quota alert",
            badge=(alert_level.upper(), badge_color_for(alert_level)),
            details=[
                ("Subject type", subject.subject_type),
                ("Subject", subject.subject_name),
                ("Identifier", subject.subject_identifier),
                ("Endpoint", subject.endpoint_name),
                ("Threshold percent", str(threshold_percent)),
                ("Usage ratio (%)", ratio_display),
                ("Used bytes", str(used_bytes)),
                ("Quota bytes", "unlimited" if quota_size_bytes is None else str(quota_size_bytes)),
                ("Used objects", str(used_objects)),
                ("Quota objects", "unlimited" if quota_objects is None else str(quota_objects)),
                ("Checked at (UTC)", checked_at.isoformat()),
            ],
        )
        try:
            mailer.send(
                recipients=recipients,
                subject=email_subject,
                body=body,
                html_body=html_body,
            )
            return True
        except (OSError, smtplib.SMTPException) as exc:  # pragma: no cover - network side effect
            logger.warning(
                "Unable to send quota alert email for %s:%s to %s "
                "recipients: %s",
                subject.subject_type,
                subject.subject_id,
                len(recipients),
                exc,
            )
            return False

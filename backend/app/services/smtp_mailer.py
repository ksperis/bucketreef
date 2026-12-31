# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

from email.message import EmailMessage
from email.utils import formatdate, make_msgid
import smtplib
import ssl
from typing import Optional

from app.models.app_settings import QuotaNotificationSettings


class SMTPMailer:
    """Send standards-compliant messages through SMTP.

    Every message carries a plain-text body; passing ``html_body`` upgrades
    the message to a multipart/alternative rendering with the plain-text part
    first, so clients without HTML support still receive readable content.
    """

    def __init__(
        self,
        *,
        host: str,
        port: int,
        username: Optional[str],
        password: Optional[str],
        from_email: str,
        from_name: Optional[str],
        starttls: bool,
        timeout_seconds: int,
        verify_tls: bool = False,
    ) -> None:
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.from_email = from_email
        self.from_name = from_name
        self.starttls = starttls
        self.timeout_seconds = timeout_seconds
        self.verify_tls = verify_tls

    def send(
        self,
        *,
        recipients: list[str],
        subject: str,
        body: str,
        html_body: Optional[str] = None,
    ) -> None:
        if not recipients:
            return
        message = EmailMessage()
        message["To"] = ", ".join(recipients)
        message["From"] = (
            f"{self.from_name} <{self.from_email}>"
            if self.from_name
            else self.from_email
        )
        message["Subject"] = subject
        message["Message-ID"] = make_msgid(
            domain=self._message_id_domain()
        )
        message["Date"] = formatdate(localtime=True)
        message.set_content(body)
        if html_body is not None:
            message.add_alternative(html_body, subtype="html")

        accepted = False
        try:
            with smtplib.SMTP(self.host, self.port, timeout=self.timeout_seconds) as smtp:
                smtp.ehlo()
                if self.starttls:
                    if self.verify_tls:
                        smtp.starttls(context=ssl.create_default_context())
                    else:
                        smtp.starttls()
                    smtp.ehlo()
                if self.username or self.password:
                    smtp.login(self.username or "", self.password or "")
                smtp.send_message(message)
                accepted = True
        except OSError:
            if not accepted:
                raise
            # A failed QUIT does not undo the relay's acceptance of DATA.

    def _message_id_domain(self) -> str:
        sender = (self.from_email or "").strip()
        if "@" not in sender:
            return "localhost"
        domain = sender.rsplit("@", 1)[1].strip()
        return domain or "localhost"


def build_configured_mailer(
    settings: QuotaNotificationSettings, password: str | None,
    *, verify_tls: bool = False,
) -> tuple[SMTPMailer | None, str | None]:
    if not settings.smtp_host or not settings.smtp_from_email:
        return None, "SMTP not configured: smtp_host and smtp_from_email are required."
    if password and not settings.smtp_username:
        return None, "SMTP configuration invalid: SMTP_PASSWORD is set but smtp_username is empty."

    return SMTPMailer(
        host=settings.smtp_host,
        port=settings.smtp_port,
        username=settings.smtp_username,
        password=password,
        from_email=settings.smtp_from_email,
        from_name=settings.smtp_from_name,
        starttls=settings.smtp_starttls,
        timeout_seconds=settings.smtp_timeout_seconds,
        verify_tls=verify_tls,
    ), None

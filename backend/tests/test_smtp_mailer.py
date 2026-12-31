# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

import smtplib
import ssl

from app.services import smtp_mailer
from app.services.smtp_mailer import SMTPMailer


def test_smtp_mailer_adds_message_id_and_date_headers(monkeypatch):
    captured: dict[str, object] = {}

    class _FakeSMTP:
        def __init__(self, host: str, port: int, timeout: int):
            captured["host"] = host
            captured["port"] = port
            captured["timeout"] = timeout

        def __enter__(self):
            return self

        def __exit__(self, _exc_type, exc, _tb):
            return False

        def ehlo(self):
            return None

        def starttls(self):
            return None

        def login(self, username: str, password: str):
            captured["username"] = username
            captured["password"] = password
            return None

        def send_message(self, message):
            captured["message"] = message
            return None

    monkeypatch.setattr(smtp_mailer.smtplib, "SMTP", _FakeSMTP)

    mailer = SMTPMailer(
        host="smtp.example.test",
        port=587,
        username="smtp-user",
        password="smtp-password",
        from_email="alerts@example.test",
        from_name="Quota Alerts",
        starttls=True,
        timeout_seconds=15,
    )
    mailer.send(
        recipients=["recipient@example.test"],
        subject="SMTP header test",
        body="hello",
    )

    message = captured.get("message")
    assert message is not None
    assert message["Message-ID"] is not None
    assert str(message["Message-ID"]).endswith("@example.test>")
    assert message["Date"] is not None
    assert message.get_content_type() == "text/plain"


def test_smtp_mailer_sends_multipart_alternative_with_html_body(monkeypatch):
    captured: dict[str, object] = {}

    class _FakeSMTP:
        def __init__(self, host: str, port: int, timeout: int):
            pass

        def __enter__(self):
            return self

        def __exit__(self, _exc_type, exc, _tb):
            return False

        def ehlo(self):
            return None

        def starttls(self):
            return None

        def login(self, username: str, password: str):
            return None

        def send_message(self, message):
            captured["message"] = message
            return None

    monkeypatch.setattr(smtp_mailer.smtplib, "SMTP", _FakeSMTP)

    mailer = SMTPMailer(
        host="smtp.example.test",
        port=587,
        username=None,
        password=None,
        from_email="alerts@example.test",
        from_name=None,
        starttls=False,
        timeout_seconds=15,
    )
    mailer.send(
        recipients=["recipient@example.test"],
        subject="Branded message",
        body="plain fallback",
        html_body="<p>branded rendering</p>",
    )

    message = captured.get("message")
    assert message is not None
    assert message.get_content_type() == "multipart/alternative"
    parts = list(message.iter_parts())
    assert [part.get_content_type() for part in parts] == ["text/plain", "text/html"]
    assert parts[0].get_content().strip() == "plain fallback"
    assert parts[1].get_content().strip() == "<p>branded rendering</p>"


def test_smtp_mailer_can_verify_starttls_and_retains_acceptance_after_quit_failure(monkeypatch):
    class _Relay:
        def __init__(self, _host, _port, *, timeout):
            assert timeout == 5

        def __enter__(self):
            return self

        def __exit__(self, exc_type, _exc, _traceback):
            if exc_type is None:
                raise smtplib.SMTPResponseException(421, b"Relay closed after accepting DATA")

        def ehlo(self):
            pass

        def starttls(self, *, context):
            assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED

        def send_message(self, _message):
            pass

    monkeypatch.setattr(smtp_mailer.smtplib, "SMTP", _Relay)
    mailer = SMTPMailer(
        host="smtp.example.com", port=587, username=None, password=None,
        from_email="bucketreef@example.com", from_name=None, starttls=True, timeout_seconds=5, verify_tls=True,
    )
    mailer.send(recipients=["recipient@example.com"], subject="Invitation", body="Test message")

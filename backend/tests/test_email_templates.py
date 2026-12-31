# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0

"""Branded HTML email rendering qualification.

Every transactional email must carry a plain-text part unchanged plus an HTML
rendering that mirrors the application style: table-based markup, inline
styles, the product wordmark, and a localized call to action. These tests pin
the rendered contracts (structure, localization, escaping) without needing a
database or an SMTP relay.
"""

from datetime import UTC, datetime

import pytest

from app.services.email_templates import badge_color_for, render_notice_email_html
from app.services.quota_alert_email_service import QuotaAlertEmailService
from app.services.quota_subject import SubjectContext
from app.services.user_invitation_email import (
    send_invitation_email,
    send_oidc_signin_instructions,
    send_password_reset_email,
    send_welcome_email,
)

LANGUAGES = ("en", "fr", "de", "zh")

_INVITATION_BUTTONS = {
    "en": "Choose your password",
    "fr": "Choisir mon mot de passe",
    "de": "Passwort w\u00e4hlen",
    "zh": "\u8bbe\u7f6e\u5bc6\u7801",
}
_INVITATION_VALIDITY = {
    "en": "48 hours",
    "fr": "48 heures",
    "de": "48 Stunden",
    "zh": "48 \u5c0f\u65f6",
}
_RESET_BUTTONS = {
    "en": "Reset my password",
    "fr": "R\u00e9initialiser mon mot de passe",
    "de": "Passwort zur\u00fccksetzen",
    "zh": "\u91cd\u7f6e\u5bc6\u7801",
}
_RESET_VALIDITY = {
    "en": "30 minutes",
    "fr": "30 minutes",
    "de": "30 Minuten",
    "zh": "30 \u5206\u949f",
}
_SIGN_IN_BUTTONS = {
    "en": "Open BucketReef",
    "fr": "Ouvrir BucketReef",
    "de": "BucketReef \u00f6ffnen",
    "zh": "\u6253\u5f00 BucketReef",
}


class _CapturingMailer:
    """Duck-typed SMTPMailer stand-in recording every send."""

    def __init__(self) -> None:
        self.sent: list[tuple[list[str], str, str, str | None]] = []

    def send(self, *, recipients, subject, body, html_body=None) -> None:
        self.sent.append((recipients, subject, body, html_body))


def _assert_shell(html: str, *, language: str, preheader: str) -> None:
    assert html.startswith("<!DOCTYPE html>")
    assert f'<html lang="{language}">' in html
    assert '<meta charset="utf-8">' in html
    assert "<title>" + preheader + "</title>" in html
    # The wordmark header band and the footer product line are always present.
    assert html.count(">BucketReef</span>") == 1
    assert "S3-compatible object storage management" in html
    # Email-client compatibility: no layout tables may use modern CSS.
    assert "display: flex" not in html and "display:flex" not in html
    assert "display: grid" not in html and "display:grid" not in html


@pytest.mark.parametrize("language", LANGUAGES)
def test_invitation_html_carries_localized_button_and_single_use_link(language):
    mailer = _CapturingMailer()
    delivery = send_invitation_email(
        mailer, recipient="person@example.com", origin="https://reef.example.com",
        token="tok123", language=language, organization_name="Acme Corp",
    )
    assert delivery == "sent"
    recipients, subject, body, html = mailer.sent[0]
    assert recipients == ["person@example.com"]
    assert "/accept-invitation#token=tok123" in body
    assert html is not None
    _assert_shell(html, language=language, preheader=subject)
    assert subject in html
    assert _INVITATION_BUTTONS[language] in html
    assert _INVITATION_VALIDITY[language] in html
    assert 'class="eb-button"' in html
    assert 'href="https://reef.example.com/accept-invitation#token=tok123"' in html
    assert "Acme Corp" in html


@pytest.mark.parametrize("language", LANGUAGES)
def test_reset_html_carries_localized_button_and_short_validity(language):
    mailer = _CapturingMailer()
    delivery = send_password_reset_email(
        mailer, recipient="person@example.com", origin="https://reef.example.com",
        token="rst456", language=language,
    )
    assert delivery == "sent"
    _recipients, subject, body, html = mailer.sent[0]
    assert "/reset-password#token=rst456" in body
    assert html is not None
    _assert_shell(html, language=language, preheader=subject)
    assert _RESET_BUTTONS[language] in html
    assert _RESET_VALIDITY[language] in html
    assert 'href="https://reef.example.com/reset-password#token=rst456"' in html


@pytest.mark.parametrize("language", LANGUAGES)
def test_welcome_and_oidc_html_offer_the_sign_in_action_without_a_token(language):
    welcome = _CapturingMailer()
    assert send_welcome_email(
        welcome, recipient="person@example.com", origin="https://reef.example.com",
        provider_name="Corp Directory", language=language, organization_name="Acme Corp",
    ) == "sent"
    _recipients, subject, body, html = welcome.sent[0]
    assert "token" not in body and "token" not in html
    assert html is not None
    _assert_shell(html, language=language, preheader=subject)
    assert _SIGN_IN_BUTTONS[language] in html
    assert 'href="https://reef.example.com"' in html
    assert "Acme Corp" in html

    oidc = _CapturingMailer()
    assert send_oidc_signin_instructions(
        oidc, recipient="person@example.com", origin="https://reef.example.com",
        provider_name="Corp Directory", language=language,
    ) == "sent"
    _recipients, subject, body, html = oidc.sent[0]
    assert "token" not in body and "token" not in html
    assert html is not None
    _assert_shell(html, language=language, preheader=subject)
    assert _SIGN_IN_BUTTONS[language] in html
    assert "Corp Directory" in html


def test_html_escapes_untrusted_values():
    mailer = _CapturingMailer()
    send_invitation_email(
        mailer, recipient="person@example.com", origin="https://reef.example.com",
        token="tok123", language="en", organization_name="<script>alert(1)</script>",
    )
    _recipients, _subject, body, html = mailer.sent[0]
    # The plain text keeps the raw name; the HTML escapes it.
    assert "<script>alert(1)</script>" in body
    assert "<script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_notice_html_renders_badge_and_escaped_details():
    html = render_notice_email_html(
        title="Quota alert",
        badge=("THRESHOLD", badge_color_for("threshold")),
        details=[("Subject", "<b>RGW user & co</b>"), ("Usage ratio (%)", "91.250")],
    )
    _assert_shell(html, language="en", preheader="Quota alert")
    assert "THRESHOLD" in html
    assert badge_color_for("threshold") in html
    assert badge_color_for("full") != badge_color_for("threshold")
    assert badge_color_for("normal") == badge_color_for("unknown-level")
    assert "&lt;b&gt;RGW user &amp; co&lt;/b&gt;" in html
    assert "<b>" not in html
    assert "91.250" in html


def test_quota_alert_service_sends_multipart_html_with_level_badge():
    mailer = _CapturingMailer()
    checked_at = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
    subject = SubjectContext(
        subject_type="account", subject_id=1, endpoint_id=2, endpoint_name="primary",
        subject_name="ops-account", subject_identifier="ops", usage_uid=None,
        quota_account_id=None, quota_user_uid=None, contact_email=None,
    )
    sent = QuotaAlertEmailService.send_alert_email(
        mailer=mailer, recipients=["ops@example.com"], subject=subject,
        alert_level="threshold", ratio_pct=91.25, threshold_percent=90,
        used_bytes=1024, used_objects=3, quota_size_bytes=None, quota_objects=10,
        checked_at=checked_at,
    )
    assert sent is True
    _recipients, email_subject, body, html = mailer.sent[0]
    assert email_subject == "[Quota THRESHOLD] account:ops-account"
    assert "Quota alert level: threshold" in body
    assert html is not None
    _assert_shell(html, language="en", preheader="Quota alert")
    assert "THRESHOLD" in html and badge_color_for("threshold") in html
    assert "ops-account" in html
    assert "unlimited" in html


def test_smtp_test_email_html_describes_the_relay(monkeypatch):
    from app.models.app_settings import QuotaNotificationSettings

    service = QuotaAlertEmailService()
    fake = _CapturingMailer()
    settings = QuotaNotificationSettings(
        smtp_host="smtp.example.test", smtp_port=587, smtp_username="user",
        smtp_from_email="alerts@example.test", smtp_from_name="BucketReef",
        smtp_starttls=True,
    )
    monkeypatch.setattr(
        QuotaAlertEmailService, "build_mailer",
        lambda self, _settings: (fake, None),
    )
    result = service.send_test_email(notification_settings=settings, recipient_email="ops@example.test")
    assert result == {"recipient": "ops@example.test"}
    _recipients, subject, body, html = fake.sent[0]
    assert subject == "[BucketReef TEST] SMTP configuration"
    assert "UI account invitations" in body
    assert html is not None
    _assert_shell(html, language="en", preheader="BucketReef SMTP test")
    assert "smtp.example.test" in html
    assert "enabled" in html
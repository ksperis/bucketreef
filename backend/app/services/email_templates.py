# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
"""Branded HTML rendering for the BucketReef transactional emails.

The layout mirrors the application authentication surfaces: a dark slate
header band carrying the product wordmark over a primary accent bar, a white
rounded content card on a light page background, and a primary-blue call to
action. The markup stays email-client compatible: table-based layout, inline
styles, a 600 px column, and no remote assets. Callers always send a
plain-text part alongside the HTML rendering.
"""

from __future__ import annotations

from html import escape
from typing import Optional

PRODUCT_NAME = "BucketReef"
PRODUCT_TAGLINE = "S3-compatible object storage management"

# Application palette, mirroring the frontend Tailwind tokens
# (--ui-primary-*-rgb and the slate scale used by the auth surfaces).
_PRIMARY = "#0569f8"
_PRIMARY_HOVER = "#0458d0"
_PAGE_BACKGROUND = "#f1f5f9"
_CARD_BACKGROUND = "#ffffff"
_CARD_TINT = "#f8fafc"
_HEADER_BACKGROUND = "#020617"
_TITLE_COLOR = "#0f172a"
_BODY_COLOR = "#334155"
_MUTED_COLOR = "#64748b"
_BORDER_COLOR = "#e2e8f0"
_FONT_STACK = "'Inter', system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif"

_BADGE_COLORS = {
    "threshold": "#d97706",
    "full": "#dc2626",
}
_BADGE_DEFAULT_COLOR = _PRIMARY

_ACTION_BUTTON_LABELS = {
    "invitation": {
        "en": "Choose your password",
        "fr": "Choisir mon mot de passe",
        "de": "Passwort w\u00e4hlen",
        "zh": "\u8bbe\u7f6e\u5bc6\u7801",
    },
    "reset": {
        "en": "Reset my password",
        "fr": "R\u00e9initialiser mon mot de passe",
        "de": "Passwort zur\u00fccksetzen",
        "zh": "\u91cd\u7f6e\u5bc6\u7801",
    },
    "sign_in": {
        "en": f"Open {PRODUCT_NAME}",
        "fr": f"Ouvrir {PRODUCT_NAME}",
        "de": f"{PRODUCT_NAME} \u00f6ffnen",
        "zh": f"\u6253\u5f00 {PRODUCT_NAME}",
    },
}

# The account email kinds and the button they present.
_BUTTON_BY_KIND = {
    "invitation": "invitation",
    "reset": "reset",
    "welcome": "sign_in",
    "oidc_instructions": "sign_in",
}

_VALIDITY_NOTES = {
    "invitation": {
        "en": "This single-use link is valid for 48 hours.",
        "fr": "Ce lien \u00e0 usage unique est valable 48 heures.",
        "de": "Dieser einmalige Link ist 48 Stunden g\u00fcltig.",
        "zh": "\u6b64\u4e00\u6b21\u6027\u94fe\u63a5\u7684\u6709\u6548\u671f\u4e3a 48 \u5c0f\u65f6\u3002",
    },
    "reset": {
        "en": "This single-use link is valid for 30 minutes.",
        "fr": "Ce lien \u00e0 usage unique est valable 30 minutes.",
        "de": "Dieser einmalige Link ist 30 Minuten g\u00fcltig.",
        "zh": "\u6b64\u4e00\u6b21\u6027\u94fe\u63a5\u7684\u6709\u6548\u671f\u4e3a 30 \u5206\u949f\u3002",
    },
}

_FALLBACK_LABELS = {
    "en": "Or copy this link into your browser:",
    "fr": "Ou copiez ce lien dans votre navigateur :",
    "de": "Oder kopieren Sie diesen Link in Ihren Browser:",
    "zh": "\u6216\u5c06\u6b64\u94fe\u63a5\u590d\u5236\u5230\u6d4f\u89c8\u5668\u4e2d\uff1a",
}

_FOOTER_NOTES = {
    "en": "This automated message does not require a reply.",
    "fr": "Ce message automatique ne n\u00e9cessite aucune r\u00e9ponse.",
    "de": "Diese automatische Nachricht erfordert keine Antwort.",
    "zh": "\u6b64\u81ea\u52a8\u6d88\u606f\u65e0\u9700\u56de\u590d\u3002",
}

_DOCUMENT_STYLE = (
    "body { margin: 0; padding: 0; color-scheme: light; supported-color-schemes: light; }"
    " table { border-collapse: collapse; }"
    f" a.eb-button:hover {{ background-color: {_PRIMARY_HOVER} !important; }}"
)


def _language(language: str) -> str:
    return language if language in _FALLBACK_LABELS else "en"


def _button(*, label: str, url: str) -> str:
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" align="center"'
        ' style="margin: 0 auto;">\n'
        '<tr><td bgcolor="' + _PRIMARY + '" style="border-radius: 10px; background-color: '
        + _PRIMARY + ';">\n'
        '<a class="eb-button" href="' + escape(url, quote=True) + '" style="display: inline-block;'
        " padding: 13px 26px; font-family: " + _FONT_STACK + "; font-size: 15px; font-weight: 600;"
        ' line-height: 1; color: #ffffff; text-decoration: none; border-radius: 10px;">'
        + escape(label) + "</a>\n"
        "</td></tr>\n"
        "</table>\n"
    )


def _document(*, language: str, preheader: str, inner_rows: str, footer_note: str) -> str:
    lang = escape(_language(language), quote=True)
    return (
        "<!DOCTYPE html>\n"
        f'<html lang="{lang}">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="color-scheme" content="light">\n'
        "<title>" + escape(preheader) + "</title>\n"
        "<style>" + _DOCUMENT_STYLE + "</style>\n"
        "</head>\n"
        '<body style="margin: 0; padding: 0; background-color: ' + _PAGE_BACKGROUND + "; font-family: "
        + _FONT_STACK + '; -webkit-text-size-adjust: 100%;">\n'
        '<div style="display: none; max-height: 0; overflow: hidden; opacity: 0;">'
        + escape(preheader) + "</div>\n"
        '<table role="presentation" class="eb-page" width="100%" cellpadding="0" cellspacing="0"'
        ' border="0" style="background-color: ' + _PAGE_BACKGROUND + ';">\n'
        '<tr><td align="center" style="padding: 32px 16px;">\n'
        '<table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0"'
        ' style="width: 600px; max-width: 100%;">\n'
        + inner_rows
        + '<tr><td style="padding: 20px 24px 4px; text-align: center;">\n'
        '<p style="margin: 0; font-size: 12px; color: ' + _MUTED_COLOR + '; line-height: 1.6;">'
        + escape(f"{PRODUCT_NAME} \u00b7 {PRODUCT_TAGLINE}") + "<br>" + escape(footer_note) + "</p>\n"
        "</td></tr>\n"
        "</table>\n"
        "</td></tr>\n"
        "</table>\n"
        "</body>\n"
        "</html>\n"
    )


def _header_band() -> str:
    return (
        '<tr><td style="background-color: ' + _HEADER_BACKGROUND + "; border-radius: 16px 16px 0 0;"
        " border-bottom: 4px solid " + _PRIMARY + '; padding: 22px 28px; text-align: center;">\n'
        '<span style="font-family: ' + _FONT_STACK + '; font-size: 17px; font-weight: 700;'
        ' letter-spacing: 0.02em; color: #ffffff;">' + escape(PRODUCT_NAME) + "</span>\n"
        "</td></tr>\n"
    )


def _card_open() -> str:
    return (
        '<tr><td style="background-color: ' + _CARD_BACKGROUND + "; border: 1px solid "
        + _BORDER_COLOR + "; border-top: 0; border-radius: 0 0 16px 16px; padding: 30px 28px 32px;\">\n"
    )


def render_account_email_html(
    *,
    kind: str,
    subject: str,
    intro: str,
    organization: Optional[str],
    organization_label: str,
    action_url: str,
    language: str,
) -> str:
    """Render one of the four localized account emails (invitation, reset,
    federated welcome, OIDC sign-in instructions). ``kind`` selects the
    button label and, for the single-use link emails, the validity note."""
    lang = _language(language)
    button_label = _ACTION_BUTTON_LABELS[_BUTTON_BY_KIND[kind]][lang]
    rows = [_header_band(), _card_open()]
    rows.append(
        '<p style="margin: 0 0 14px; font-size: 21px; font-weight: 700; color: ' + _TITLE_COLOR +
        '; line-height: 1.3;">' + escape(subject) + "</p>\n"
    )
    rows.append(
        '<p style="margin: 0 0 18px; font-size: 15px; color: ' + _BODY_COLOR +
        '; line-height: 1.6;">' + escape(intro) + "</p>\n"
    )
    if organization:
        rows.append(
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"'
            ' style="margin: 0 0 18px;">\n<tr><td style="background-color: ' + _CARD_TINT + ";"
            " border: 1px solid " + _BORDER_COLOR + '; border-radius: 10px; padding: 11px 14px;'
            ' font-size: 14px; color: ' + _BODY_COLOR + '; line-height: 1.5;">'
            + escape(organization_label.format(organization=organization)) + "</td></tr>\n</table>\n"
        )
    rows.append(_button(label=button_label, url=action_url))
    validity = _VALIDITY_NOTES.get(kind, {}).get(lang)
    if validity:
        rows.append(
            '<p style="margin: 14px 0 0; font-size: 13px; color: ' + _MUTED_COLOR +
            '; line-height: 1.5; text-align: center;">' + escape(validity) + "</p>\n"
        )
    rows.append(
        '<p style="margin: 20px 0 0; font-size: 13px; color: ' + _MUTED_COLOR +
        '; line-height: 1.6;">' + escape(_FALLBACK_LABELS[lang]) + "<br>"
        + '<a href="' + escape(action_url, quote=True) + '" style="color: ' + _PRIMARY +
        '; text-decoration: underline; word-break: break-all;">' + escape(action_url) + "</a></p>\n"
    )
    rows.append("</td></tr>\n")
    return _document(
        language=lang, preheader=subject, inner_rows="".join(rows),
        footer_note=_FOOTER_NOTES[lang],
    )


def render_notice_email_html(
    *,
    title: str,
    badge: Optional[tuple[str, str]],
    details: list[tuple[str, str]],
    intro: Optional[str] = None,
) -> str:
    """Render an operational notice (quota alert, SMTP test): a level badge
    and a key/value detail table. All values are escaped by the renderer."""
    rows = [_header_band(), _card_open()]
    rows.append(
        '<p style="margin: 0 0 14px; font-size: 21px; font-weight: 700; color: ' + _TITLE_COLOR +
        '; line-height: 1.3;">' + escape(title) + "</p>\n"
    )
    if badge:
        label, color = badge
        rows.append(
            '<p style="margin: 0 0 16px;">'
            '<span style="display: inline-block; padding: 5px 12px; border-radius: 999px;'
            " background-color: " + color + "; color: #ffffff; font-size: 12px; font-weight: 700;"
            ' letter-spacing: 0.05em; text-transform: uppercase;">' + escape(label) + "</span></p>\n"
        )
    if intro:
        rows.append(
            '<p style="margin: 0 0 18px; font-size: 15px; color: ' + _BODY_COLOR +
            '; line-height: 1.6;">' + escape(intro) + "</p>\n"
        )
    rows.append('<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">\n')
    last_index = len(details) - 1
    for index, (label, value) in enumerate(details):
        # The final row keeps no divider so the table does not dangle above
        # the card padding.
        divider = "; border-bottom: 1px solid " + _BORDER_COLOR if index != last_index else ""
        rows.append(
            "<tr>"
            '<td style="padding: 9px 0' + divider +
            '; font-size: 13px; color: ' + _MUTED_COLOR +
            '; line-height: 1.5; vertical-align: top;">' + escape(label) + "</td>"
            '<td style="padding: 9px 0' + divider +
            '; font-size: 13px; font-weight: 600; color: ' + _TITLE_COLOR +
            '; line-height: 1.5; vertical-align: top; text-align: right; word-break: break-word;">'
            + escape(value) + "</td>"
            "</tr>\n"
        )
    rows.append("</table>\n")
    rows.append("</td></tr>\n")
    return _document(
        language="en", preheader=title, inner_rows="".join(rows),
        footer_note=_FOOTER_NOTES["en"],
    )


def badge_color_for(alert_level: str) -> str:
    return _BADGE_COLORS.get(alert_level, _BADGE_DEFAULT_COLOR)
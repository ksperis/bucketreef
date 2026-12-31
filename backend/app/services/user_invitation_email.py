# Copyright (c) 2026 Laurent Barbe
# Licensed under the Apache License, Version 2.0
import smtplib
import ssl
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.domain_enums import is_admin_ui_role
from app.models.user_invitation import InvitationDelivery
from app.services.app_settings_service import load_app_settings_for_db
from app.services.email_templates import render_account_email_html
from app.services.smtp_mailer import SMTPMailer, build_configured_mailer
from app.utils.normalize import normalize_whitespace

if TYPE_CHECKING:
    from app.models.app_settings import AppSettings


class InvitationConfigurationError(ValueError):
    pass


_EMAIL_TEXT = {
    "en": (
        "Your BucketReef invitation",
        "You have been invited to create a BucketReef account.",
        "Organization: {organization}",
        "Choose your password using this single-use link, valid for 48 hours:",
    ),
    "fr": (
        "Votre invitation BucketReef",
        "Vous avez été invité à créer un compte BucketReef.",
        "Organisation : {organization}",
        "Choisissez votre mot de passe avec ce lien à usage unique, valable 48 heures :",
    ),
    "de": (
        "Ihre BucketReef-Einladung",
        "Sie wurden eingeladen, ein BucketReef-Konto zu erstellen.",
        "Organisation: {organization}",
        "Wählen Sie Ihr Passwort über diesen einmaligen Link. Er ist 48 Stunden gültig:",
    ),
    "zh": (
        "您的 BucketReef 邀请",
        "您已受邀创建 BucketReef 账户。",
        "组织：{organization}",
        "请使用以下一次性链接设置密码。链接有效期为 48 小时：",
    ),
}
_EMAIL_ADDRESS = TypeAdapter(EmailStr)


def invitation_language(locale: str) -> str:
    language = locale.strip().lower().replace("_", "-").split("-")[0]
    return language if language in _EMAIL_TEXT else "en"


def invitation_origin(role: str) -> str:
    settings = get_settings()
    configured = settings.public_origin
    if not is_admin_ui_role(role) and settings.ui_invitation_origin:
        configured = settings.ui_invitation_origin
    origin = configured.strip().rstrip("/")
    try:
        parsed = urlsplit(origin)
        valid = (
            parsed.scheme in {"http", "https"} and parsed.hostname and parsed.username is None
            and parsed.password is None and not parsed.path and not parsed.query and not parsed.fragment
            and (parsed.port is None or parsed.port > 0)
            and not any(character.isspace() or character in "\\?#" for character in origin)
        )
    except ValueError:
        valid = False
    if not valid or origin not in settings.effective_public_origins():
        raise InvitationConfigurationError("The invitation origin must be a configured trusted public origin.")
    if settings.app_env == "production" and parsed.scheme != "https":
        raise InvitationConfigurationError("The invitation origin must use HTTPS in production.")
    return origin


def _resolve_invitation_mailer(
    config, password: str | None,
) -> tuple[SMTPMailer | None, str | None]:
    """Build the shared relay mailer, returning the first configuration error.

    Shared by :func:`invitation_mailer` (which raises it) and
    :func:`smtp_relay_is_configured` (which only reports it) so the surfaced
    status always matches what an actual send would require.
    """
    mailer, error = build_configured_mailer(config, password, verify_tls=True)
    if mailer is None:
        return None, error
    if mailer.username and not password:
        return None, "SMTP_PASSWORD is required when SMTP authentication is configured."
    try:
        mailer.from_email = _EMAIL_ADDRESS.validate_python(mailer.from_email)
    except ValidationError:
        return None, "A valid SMTP sender address is required."
    if mailer.from_name and ("\n" in mailer.from_name or "\r" in mailer.from_name):
        return None, "The SMTP sender name must be a single line."
    return mailer, None


def invitation_mailer(db: Session) -> SMTPMailer:
    config = load_app_settings_for_db(db).quota_notifications
    password = (get_settings().smtp_password or "").strip() or None
    mailer, error = _resolve_invitation_mailer(config, password)
    if mailer is None:
        raise InvitationConfigurationError(error)
    return mailer


def smtp_relay_is_configured(settings: "AppSettings") -> bool:
    """Whether the shared relay can send UI account emails (invitations and
    password resets). Never raises: the Admin and Organisation surfaces use it
    to disable send actions and explain a missing relay before any write."""
    password = (get_settings().smtp_password or "").strip() or None
    _mailer, error = _resolve_invitation_mailer(settings.quota_notifications, password)
    return error is None


def send_invitation_email(
    mailer: SMTPMailer, *, recipient: str, origin: str, token: str,
    language: str, organization_name: str | None,
) -> InvitationDelivery:
    subject, intro, organization_label, instruction = _EMAIL_TEXT[language]
    paragraphs = [intro]
    if organization_name:
        paragraphs.append(organization_label.format(organization=normalize_whitespace(organization_name)))
    link = f"{origin}/accept-invitation#token={token}"
    paragraphs.append(f"{instruction}\n{link}")
    return _send_account_message(
        mailer, subject=subject, body="\n\n".join(paragraphs), recipient=recipient,
        html_body=render_account_email_html(
            kind="invitation", subject=subject, intro=intro,
            organization=normalize_whitespace(organization_name) if organization_name else None,
            organization_label=organization_label, action_url=link, language=language,
        ),
    )


_RESET_EMAIL_TEXT = {
    "en": (
        "Your BucketReef password reset",
        "An administrator requested a password reset for your BucketReef account.",
        "Choose your new password using this single-use link, valid for 30 minutes:",
    ),
    "fr": (
        "Votre réinitialisation de mot de passe BucketReef",
        "Un administrateur a demandé la réinitialisation de votre mot de passe BucketReef.",
        "Choisissez votre nouveau mot de passe avec ce lien à usage unique, valable 30 minutes :",
    ),
    "de": (
        "Ihre BucketReef-Passwort-Zurücksetzung",
        "Ein Administrator hat die Zurücksetzung Ihres BucketReef-Passworts angefordert.",
        "Wählen Sie über diesen einmaligen Link, 30 Minuten gültig, ein neues Passwort:",
    ),
    "zh": (
        "您的 BucketReef 密码重置",
        "管理员请求重置您的 BucketReef 账户密码。",
        "请使用此一次性链接设置新密码，有效期 30 分钟：",
    ),
}


def send_password_reset_email(
    mailer: SMTPMailer, *, recipient: str, origin: str, token: str, language: str,
) -> InvitationDelivery:
    subject, intro, instruction = _RESET_EMAIL_TEXT[language]
    link = f"{origin}/reset-password#token={token}"
    body = "\n\n".join([intro, f"{instruction}\n{link}"])
    return _send_account_message(
        mailer, subject=subject, body=body, recipient=recipient,
        html_body=render_account_email_html(
            kind="reset", subject=subject, intro=intro, organization=None,
            organization_label="", action_url=link, language=language,
        ),
    )


_WELCOME_EMAIL_TEXT = {
    "en": (
        "Welcome to BucketReef",
        "An administrator created your BucketReef account.",
        "Organization: {organization}",
        "Sign in with {provider} using this address, at:",
    ),
    "fr": (
        "Bienvenue sur BucketReef",
        "Un administrateur a créé votre compte BucketReef.",
        "Organisation : {organization}",
        "Connectez-vous avec {provider} depuis cette adresse, à :",
    ),
    "de": (
        "Willkommen bei BucketReef",
        "Ein Administrator hat Ihr BucketReef-Konto erstellt.",
        "Organisation: {organization}",
        "Melden Sie sich mit {provider} über diese Adresse an:",
    ),
    "zh": (
        "欢迎使用 BucketReef",
        "管理员已为您创建 BucketReef 账户。",
        "组织：{organization}",
        "请使用 {provider} 以此地址登录：",
    ),
}


def send_welcome_email(
    mailer: SMTPMailer, *, recipient: str, origin: str, provider_name: str,
    language: str, organization_name: str | None,
) -> InvitationDelivery:
    subject, intro, organization_label, instruction = _WELCOME_EMAIL_TEXT[language]
    paragraphs = [intro]
    if organization_name:
        paragraphs.append(organization_label.format(organization=normalize_whitespace(organization_name)))
    paragraphs.append(
        f"{instruction.format(provider=normalize_whitespace(provider_name))}\n{origin}"
    )
    return _send_account_message(
        mailer, subject=subject, body="\n\n".join(paragraphs), recipient=recipient,
        html_body=render_account_email_html(
            kind="welcome", subject=subject, intro=intro,
            organization=normalize_whitespace(organization_name) if organization_name else None,
            organization_label=organization_label, action_url=origin, language=language,
        ),
    )


_OIDC_INSTRUCTIONS_TEXT = {
    "en": (
        "Sign in to BucketReef",
        "Use the {provider} sign-in option to access BucketReef with this email address.",
        "Your first sign-in completes the account setup. Open:",
    ),
    "fr": (
        "Connexion à BucketReef",
        "Utilisez l'option de connexion {provider} pour accéder à BucketReef avec cette adresse e-mail.",
        "Votre première connexion termine la configuration du compte. Ouvrez :",
    ),
    "de": (
        "Anmeldung bei BucketReef",
        "Verwenden Sie die {provider}-Anmeldung, um auf BucketReef mit dieser E-Mail-Adresse zuzugreifen.",
        "Die erste Anmeldung schließt die Kontoeinrichtung ab. Öffnen Sie:",
    ),
    "zh": (
        "登录 BucketReef",
        "请使用 {provider} 登录选项，以此电子邮件地址访问 BucketReef。",
        "首次登录将完成账户设置。打开：",
    ),
}


def send_oidc_signin_instructions(
    mailer: SMTPMailer, *, recipient: str, origin: str, provider_name: str, language: str,
) -> InvitationDelivery:
    subject, intro, instruction = _OIDC_INSTRUCTIONS_TEXT[language]
    provider = normalize_whitespace(provider_name)
    body = "\n\n".join([intro.format(provider=provider), f"{instruction}\n{origin}"])
    return _send_account_message(
        mailer, subject=subject, body=body, recipient=recipient,
        html_body=render_account_email_html(
            kind="oidc_instructions", subject=subject,
            intro=intro.format(provider=provider), organization=None,
            organization_label="", action_url=origin, language=language,
        ),
    )


def _send_account_message(
    mailer: SMTPMailer, *, subject: str, body: str, recipient: str, html_body: str,
) -> InvitationDelivery:
    try:
        mailer.send(recipients=[recipient], subject=subject, body=body, html_body=html_body)
    except (
        smtplib.SMTPResponseException, smtplib.SMTPRecipientsRefused, smtplib.SMTPNotSupportedError,
        ConnectionRefusedError, ssl.SSLCertVerificationError, ValueError,
    ):
        return "failed"
    except OSError:
        return "uncertain"
    return "sent"

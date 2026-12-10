"""E-mail adapters behind the EmailSender port. Provider-neutral: SMTP covers any relay or hosted service.

- SmtpEmailSender: STARTTLS or implicit TLS with the system trust store and host-name checks;
- FileEmailSender: development only; writes each message as a private .eml file instead of sending it;
- MemoryEmailSender: tests;
- UnavailableEmailSender: e-mail is off; every send fails, so nothing claims a delivery that did not happen.
"""

import os
import secrets
import smtplib
import ssl
import time
from collections.abc import Callable
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
from typing import Any

from app.application.ports.email_sender import EmailDeliveryError, EmailSender, OutgoingEmail
from app.config.email_settings import EMAIL_ADDRESS, EmailSettings


def build_message(message: OutgoingEmail, from_address: str) -> EmailMessage:
    if not EMAIL_ADDRESS.fullmatch(message.to):
        raise EmailDeliveryError("invalid_recipient")
    if any(ch in message.subject for ch in "\r\n"):
        raise EmailDeliveryError("invalid_subject")
    email = EmailMessage()
    email["From"] = from_address
    email["To"] = message.to
    email["Subject"] = message.subject
    email["Date"] = formatdate(usegmt=True)
    email["Message-ID"] = make_msgid(domain=from_address.rsplit("@", 1)[1])
    email["Auto-Submitted"] = "auto-generated"
    email.set_content(message.text)
    return email


class SmtpEmailSender:
    provider = "smtp"

    def __init__(
        self,
        settings: EmailSettings,
        *,
        smtp_factory: Callable[..., Any] = smtplib.SMTP,
        smtp_ssl_factory: Callable[..., Any] = smtplib.SMTP_SSL,
    ) -> None:
        self._settings = settings
        self._smtp = smtp_factory
        self._smtp_ssl = smtp_ssl_factory

    def send(self, message: OutgoingEmail) -> None:
        settings = self._settings
        email = build_message(message, settings.from_address)
        context = ssl.create_default_context()
        try:
            if settings.smtp_security == "tls":
                client = self._smtp_ssl(
                    settings.smtp_host, settings.smtp_port,
                    timeout=settings.smtp_timeout_seconds, context=context,
                )
            else:
                client = self._smtp(settings.smtp_host, settings.smtp_port, timeout=settings.smtp_timeout_seconds)
            with client:
                if settings.smtp_security == "starttls":
                    client.starttls(context=context)
                if settings.smtp_username:
                    client.login(settings.smtp_username, settings.smtp_password)
                refused = client.send_message(email)
        except smtplib.SMTPAuthenticationError as error:
            raise EmailDeliveryError("smtp_authentication_failed") from error
        except smtplib.SMTPRecipientsRefused as error:
            raise EmailDeliveryError("smtp_recipient_refused") from error
        except smtplib.SMTPNotSupportedError as error:
            raise EmailDeliveryError("smtp_tls_not_supported") from error
        except (smtplib.SMTPException, OSError) as error:
            raise EmailDeliveryError("smtp_unavailable") from error
        if refused:
            raise EmailDeliveryError("smtp_recipient_refused")

    def __repr__(self) -> str:
        return f"SmtpEmailSender(host={self._settings.smtp_host!r}, security={self._settings.smtp_security!r})"


class FileEmailSender:
    """Development only: the message lands in a private directory, never in a log or an API response."""

    provider = "file"

    def __init__(self, settings: EmailSettings) -> None:
        self._directory = Path(settings.file_directory)
        self._from = settings.from_address

    def send(self, message: OutgoingEmail) -> None:
        email = build_message(message, self._from)
        try:
            self._directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            path = self._directory / f"{int(time.time() * 1000)}-{secrets.token_hex(6)}.eml"
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(email.as_bytes())
        except OSError as error:
            raise EmailDeliveryError("file_write_failed") from error


class MemoryEmailSender:
    provider = "memory"

    def __init__(self, *, fail_with: str | None = None) -> None:
        self.sent: list[OutgoingEmail] = []
        self.fail_with = fail_with

    def send(self, message: OutgoingEmail) -> None:
        if self.fail_with:
            raise EmailDeliveryError(self.fail_with)
        build_message(message, "noreply@example.test")
        self.sent.append(message)


class UnavailableEmailSender:
    provider = "none"

    def send(self, message: OutgoingEmail) -> None:
        raise EmailDeliveryError("email_not_configured")


def build_email_sender(settings: EmailSettings) -> EmailSender:
    if not settings.deliverable:
        return UnavailableEmailSender()
    if settings.provider == "file":
        return FileEmailSender(settings)
    return SmtpEmailSender(settings)

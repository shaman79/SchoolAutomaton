"""Email through the SMTP server set in admin → Settings → Mail (or the server's .env).

The standard library's smtplib runs in a worker thread, so a slow mail server never blocks the event
loop. Only STARTTLS or implicit TLS (``runtime_settings.SMTP_SECURITY``), with the certificate
checked: the login never crosses the network in the clear.

Every email is a page laid out for phones and computers (``data/mail_layout.html``) with the same
words as plain text for mail apps that show no HTML.
"""

from __future__ import annotations

import asyncio
import logging
import smtplib
import ssl
from email.message import EmailMessage
from html import escape
from pathlib import Path
from string import Template
from typing import Literal

from ..core.config import settings

logger = logging.getLogger("schoolautomaton.mail")

SMTP_TIMEOUT_S = 20.0

_LAYOUT = Template(
    (Path(__file__).resolve().parent.parent / "data" / "mail_layout.html").read_text(encoding="utf-8")
)

MailFailure = Literal["connect", "timeout", "tls", "auth", "rejected", "failed"]


class MailNotConfigured(Exception):
    """No mail server or sender address is set."""


class MailError(Exception):
    """The mail server could not be reached or refused the mail; the details are in the server log."""

    def __init__(self, reason: MailFailure):
        super().__init__(reason)
        self.reason: MailFailure = reason


async def send_mail(to: str, subject: str, *, heading: str, paragraphs: list[str], footer: str) -> None:
    """Send an email to one validated address. Every value is plain text: it is escaped here, so a
    title from a model can't add markup. ``footer`` says why the recipient gets this email."""
    if not settings.smtp_host or not settings.smtp_from:
        raise MailNotConfigured
    site = settings.public_url
    message = EmailMessage()
    message["From"] = settings.smtp_from
    message["To"] = to
    message["Subject"] = subject
    message.set_content("\n\n".join([heading, *paragraphs, "-- ", footer, *([site] if site else [])]) + "\n")
    brand = escape(settings.app_name)
    if site:
        brand = f'<a href="{escape(site)}" style="color:#4f46e5;text-decoration:none;">{brand}</a>'
    html = _LAYOUT.substitute(
        subject=escape(subject),
        preview=escape(paragraphs[0]),  # the line mail apps show under the subject in the inbox
        brand=brand,
        heading=escape(heading),
        paragraphs="\n".join(f'<p style="margin:16px 0 0;">{escape(text)}</p>' for text in paragraphs),
        footer=escape(footer),
    )
    message.add_alternative(html, subtype="html")
    # Read once: an admin may change a setting while the thread runs.
    host, port, security = settings.smtp_host, settings.smtp_port, settings.smtp_security
    username, password = settings.smtp_username, settings.smtp_password

    def deliver() -> None:
        context = ssl.create_default_context()
        if security == "ssl":
            smtp = smtplib.SMTP_SSL(host, port, timeout=SMTP_TIMEOUT_S, context=context)
        else:
            smtp = smtplib.SMTP(host, port, timeout=SMTP_TIMEOUT_S)
        with smtp:
            if security != "ssl":  # STARTTLS: no path sends anything in the clear
                smtp.starttls(context=context)
            if username:
                smtp.login(username, password)
            smtp.send_message(message)

    try:
        await asyncio.to_thread(deliver)
    except OSError as exc:  # smtplib's, ssl's and socket errors all derive from OSError
        reason: MailFailure
        if isinstance(exc, smtplib.SMTPAuthenticationError):
            reason = "auth"
        elif isinstance(exc, smtplib.SMTPRecipientsRefused | smtplib.SMTPSenderRefused | smtplib.SMTPDataError):
            reason = "rejected"
        elif isinstance(exc, ssl.SSLError):
            reason = "tls"
        elif isinstance(exc, TimeoutError):
            reason = "timeout"
        elif isinstance(exc, smtplib.SMTPConnectError | smtplib.SMTPServerDisconnected) or not isinstance(
            exc, smtplib.SMTPException
        ):
            reason = "connect"
        else:
            reason = "failed"
        # The server's reply and the socket error; smtplib never puts the password in either.
        logger.warning("Sending mail via %s:%s failed (%s): %s: %s", host, port, reason, type(exc).__name__, exc)
        raise MailError(reason) from exc

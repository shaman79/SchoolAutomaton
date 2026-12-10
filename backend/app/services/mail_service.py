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
from dataclasses import dataclass, field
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
# Outlook doesn't pass a font on into a table inside the card: every text cell names it.
_FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"

MailFailure = Literal["connect", "timeout", "tls", "auth", "rejected", "failed"]


class MailNotConfigured(Exception):
    """No mail server or sender address is set."""


class MailError(Exception):
    """The mail server could not be reached or refused the mail; the details are in the server log."""

    def __init__(self, reason: MailFailure):
        super().__init__(reason)
        self.reason: MailFailure = reason


@dataclass(frozen=True)
class MailTable:
    """Rows of (what, value) under a small heading: a week's numbers, the tasks finished today."""

    title: str
    rows: list[tuple[str, str]]


@dataclass(frozen=True)
class Mail:
    """One email's words. Every value is plain text, escaped when laid out, so a title from a model
    can't add markup. ``footer`` says why the recipient gets it; ``footer_link`` (label, url) is where
    to stop such emails; ``button`` (label, url) is the one thing to do."""

    subject: str
    heading: str
    paragraphs: list[str]
    footer: str
    tables: list[MailTable] = field(default_factory=list)
    button: tuple[str, str] | None = None
    footer_link: tuple[str, str] | None = None
    language: str = "en"


def _html(mail: Mail, site: str) -> str:
    body = [f'<p style="margin:16px 0 0;">{escape(text)}</p>' for text in mail.paragraphs]
    cell = f"border-top:1px solid #e2e5eb;font-family:{_FONT};font-size:15px;line-height:1.4;"
    for table in mail.tables:
        body.append(
            f'<h2 style="margin:28px 0 8px;font-size:17px;line-height:1.4;font-weight:700;color:#1d2433;">'
            f"{escape(table.title)}</h2>"
        )
        body.append(
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
            'style="border-collapse:collapse;">'
        )
        body.extend(
            f'<tr><td style="padding:10px 12px 10px 0;{cell}color:#525a6b;">{escape(what)}</td>'
            f'<td align="right" style="padding:10px 0;{cell}font-weight:700;color:#1d2433;">{escape(value)}</td></tr>'
            for what, value in table.rows
        )
        body.append("</table>")
    if mail.button:
        label, url = mail.button
        body.append(
            '<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:28px 0 0;">'
            '<tr><td style="border-radius:12px;background-color:#4f46e5;">'
            f'<a href="{escape(url)}" style="display:inline-block;padding:14px 24px;font-family:{_FONT};'
            "font-size:16px;font-weight:700;line-height:1.2;color:#ffffff;text-decoration:none;"
            f'border-radius:12px;">{escape(label)}</a></td></tr></table>'
        )
    footer = escape(mail.footer)
    if mail.footer_link:
        label, url = mail.footer_link
        footer += f'<br><a href="{escape(url)}" style="color:#4338ca;">{escape(label)}</a>'
    brand = escape(settings.app_name)
    if site:
        brand = f'<a href="{escape(site)}" style="color:#4f46e5;text-decoration:none;">{brand}</a>'
    return _LAYOUT.substitute(
        language=escape(mail.language),
        subject=escape(mail.subject),
        # The line mail apps show under the subject in the inbox.
        preview=escape(mail.paragraphs[0] if mail.paragraphs else mail.heading),
        brand=brand,
        heading=escape(mail.heading),
        body="\n".join(body),
        footer=footer,
    )


def _text(mail: Mail, site: str) -> str:
    blocks = [mail.heading, *mail.paragraphs]
    blocks.extend(
        "\n".join([table.title, *(f"- {what}: {value}" for what, value in table.rows)]) for table in mail.tables
    )
    if mail.button:
        blocks.append(f"{mail.button[0]}: {mail.button[1]}")
    footer = [mail.footer]
    if mail.footer_link:
        footer.append(f"{mail.footer_link[0]}: {mail.footer_link[1]}")
    if site:
        footer.append(site)
    return "\n\n".join([*blocks, "-- \n" + "\n".join(footer)]) + "\n"


async def send_mail(to: str, mail: Mail) -> None:
    """Send ``mail`` to one validated address: a page for phones and computers, and the same words as
    plain text."""
    if not settings.smtp_host or not settings.smtp_from:
        raise MailNotConfigured
    site = settings.public_url
    message = EmailMessage()
    message["From"] = settings.smtp_from
    message["To"] = to
    message["Subject"] = mail.subject
    message.set_content(_text(mail, site))
    message.add_alternative(_html(mail, site), subtype="html")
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

"""Email through the SMTP server set in admin → Settings → Mail (or the server's .env).

The standard library's smtplib runs in a worker thread, so a slow mail server never blocks the event
loop. Only STARTTLS or implicit TLS (``runtime_settings.SMTP_SECURITY``), with the certificate
checked: the login never crosses the network in the clear.
"""

from __future__ import annotations

import asyncio
import logging
import smtplib
import ssl
from email.message import EmailMessage
from typing import Literal

from ..core.config import settings

logger = logging.getLogger("schoolautomaton.mail")

SMTP_TIMEOUT_S = 20.0

MailFailure = Literal["connect", "timeout", "tls", "auth", "rejected", "failed"]


class MailNotConfigured(Exception):
    """No mail server or sender address is set."""


class MailError(Exception):
    """The mail server could not be reached or refused the mail; the details are in the server log."""

    def __init__(self, reason: MailFailure):
        super().__init__(reason)
        self.reason: MailFailure = reason


async def send_mail(to: str, subject: str, text: str) -> None:
    """Send a plain-text email to one validated address."""
    if not settings.smtp_host or not settings.smtp_from:
        raise MailNotConfigured
    message = EmailMessage()
    message["From"] = settings.smtp_from
    message["To"] = to
    message["Subject"] = subject
    message.set_content(text)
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

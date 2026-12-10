"""Emails to whoever runs the app, at the alert address in admin → Settings → Mail (``alert_email``).

* :func:`crisis` — a learner's own request was answered with the support screen (help lines): at
  most one email an hour. What they typed is never in it, only where to read it (admin → Audit).
* :func:`budget_used_up` — the day's AI budget is spent: once a UTC day.
* :func:`generation_failed` — a lesson or test couldn't be made because the AI turned down the key or
  something broke (not when it was only busy): the first, then at most one every 6 hours per cause.

They go out in the background: a learner never waits for the mail server. When each kind was last
sent is kept in memory only, so a restart may send one again. Without a mail server nothing is sent;
the server log and the admin pages still show all of it.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from ..core.config import settings
from ..db.base import utcnow
from .mail_service import Mail, MailError, MailNotConfigured, send_mail

logger = logging.getLogger("schoolautomaton.alerts")

CRISIS_EVERY = timedelta(hours=1)
GENERATION_EVERY = timedelta(hours=6)

_last_sent: dict[str, datetime] = {}
# Strong references: a bare create_task may be collected before it has sent anything.
_sending: set[asyncio.Task[None]] = set()


def _alert(key: str, every: timedelta, mail: Mail) -> None:
    to = settings.alert_email
    if not (to and settings.smtp_host and settings.smtp_from):
        return
    now = utcnow()
    last = _last_sent.get(key)
    if last is not None and now - last < every:
        return
    _last_sent[key] = now
    task = asyncio.get_running_loop().create_task(_deliver(to, key, mail))
    _sending.add(task)
    task.add_done_callback(_sending.discard)


async def _deliver(to: str, key: str, mail: Mail) -> None:
    try:
        await send_mail(to, mail)
    except (MailNotConfigured, MailError):
        _last_sent.pop(key, None)  # the next one tries again; send_mail logged what the server said
        logger.warning("Could not send the %s alert", key)


def _mail(subject: str, heading: str, paragraphs: list[str]) -> Mail:
    site = settings.public_url
    return Mail(
        subject=f"{settings.app_name}: {subject}",
        heading=heading,
        paragraphs=paragraphs,
        button=("Open admin", f"{site}/admin") if site else None,
        footer=f"You get this because this address is set for alerts in {settings.app_name} admin → Settings → Mail.",
    )


def crisis() -> None:
    now = utcnow()
    _alert(
        "crisis",
        CRISIS_EVERY,
        _mail(
            "a request went to the support screen",
            "A request went to the support screen",
            [
                f"On {now:%Y-%m-%d} at {now:%H:%M} UTC a learner's request was answered with the support "
                "screen (help lines) instead of a lesson.",
                "What they typed is not in this email. Admin → Audit shows the request.",
                "Further such requests within the next hour are only in the audit.",
            ],
        ),
    )


def budget_used_up() -> None:
    today = utcnow().date()
    _alert(
        f"budget {today}",
        timedelta(days=1),
        _mail(
            "today's AI budget is used up",
            "Today's AI budget is used up",
            [
                f"The AI calls today have used the daily budget of ${settings.daily_budget_usd:.2f}.",
                "No new lessons or tests can be made until midnight UTC. Admin → Settings can raise the budget.",
            ],
        ),
    )


def generation_failed(code: str) -> None:
    """``code`` from the requests route: ``unavailable`` (the key is missing or turned down) or
    ``failed`` (anything else that isn't the AI being busy or the budget)."""
    if code == "unavailable":
        subject = heading = "Lessons and tests can't be made"
        what = (
            "The AI service turned down the API key, or no key is set. Until that is fixed, no lesson or "
            "test can be made."
        )
    else:
        subject = heading = "A lesson or test could not be made"
        what = "Making a lesson or test failed. The server log has the details."
    _alert(
        f"generation {code}",
        GENERATION_EVERY,
        _mail(subject.lower(), heading, [what, "More failures like this in the next 6 hours are only in the server log."]),
    )

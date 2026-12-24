"""Emails to parents about a learner they follow (SPEC §4 #18).

A parent adds an address on their own device (``/parent/mail``, parent code). Nothing goes there until
the link in the confirmation email is opened. Then, in the parent's language:

* **weekly overview** (on unless turned off): Sundays from 18:00 in the parent's time zone — the
  week's learning time, lessons, tests, tasks and progress (``build_summary``, 7 days);
* **evening note** (when turned on): from 18:00, only on days with news — tasks finished (a test's
  score), new tasks from Bakaláři, tasks that couldn't be prepared, homework due tomorrow not done;
* **Bakaláři needs signing in again**: at once, when the school stops accepting the sign-in.

An email names the child only by class (the name a parent gives stays on their device) and ends with
a link that deletes the address. A new parent code or "stop sharing" deletes every address
(family_service). The links carry an HMAC of the row made with APP_SECRET, so nothing secret is
stored. Mail goes out outside any database transaction: a slow mail server never holds SQLite's
write lock.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
from datetime import date, datetime, timedelta
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import settings
from ..db.base import utcnow
from ..db.session import SessionLocal
from ..models import ParentMail, Profile
from ..schemas.family import AssignmentOut, MailLinkIn, ParentMailChange, ParentMailIn, ParentMailOut
from . import family_service, profile_service, summary_service
from .mail_service import Mail, MailError, MailNotConfigured, MailTable, send_mail

logger = logging.getLogger("schoolautomaton.parent_mail")

SEND_HOUR = 18  # the parent's local time: the weekly overview on Sundays, the evening note every day
MAX_ADDRESSES = 5  # per learner
CONFIRM_AGAIN_AFTER = timedelta(minutes=10)
MAX_ROWS = 10  # per table in an evening note
_TICK_S = 600
_FIRST_DELAY_S = 60


class TooManyAddresses(Exception):
    pass


class AlreadyAdded(Exception):
    pass


class ConfirmSentRecently(Exception):
    pass


# ----------------------------------------------------------------------------------------- words

_WORDS: dict[str, dict[str, str]] = {
    "en": {
        "and": " and ",
        "what_weekly": "a weekly overview on Sundays",
        "what_evening": "a short note on evenings when something happened",
        "what_bakalari": "a message when the school's system (Bakaláři, Edookit) needs you to sign in again",
        "confirm_subject": "{app}: confirm your email address",
        "confirm_heading": "Confirm your email address",
        "confirm_asked": "Someone (probably you) asked {app} to send emails about a child they follow{cls} to "
        "this address: {what}.",
        "confirm_ignore": "They start once you confirm. If it wasn't you, ignore this email: nothing more will come.",
        "confirm_button": "Confirm",
        "confirm_footer": "You get this because this address was typed into {app}.",
        "stop": "Stop all {app} emails to this address",
        "weekly_subject": "{app}: the week in review{cls}",
        "weekly_heading": "The week in review",
        "weekly_what": "What your child{cls} did from {since} to {until}.",
        "learning": "Learning",
        "time": "Time learning",
        "days": "Days with learning",
        "days_value": "{n} of 7",
        "lessons": "Lessons",
        "tests": "Tests finished",
        "answers": "Answers right",
        "of": "{n} of {total}",
        "tasks": "Tasks",
        "given": "Given this week",
        "given_done": "Done of those",
        "open": "Still open",
        "overdue": "Past their due day",
        "progress": "Progress",
        "level": "Level",
        "xp": "XP this week",
        "streak": "Days in a row",
        "mastered": "Topics mastered",
        "weekly_button": "Open the overview",
        "weekly_footer": "You get this because you asked {app} for a weekly overview.",
        "evening_subject": "{app}: today's news{cls}",
        "evening_heading": "Today's news",
        "evening_what": "News about your child{cls} since yesterday evening.",
        "done": "Finished",
        "score": "{n} of {total} right",
        "read": "read to the end",
        "marked": "marked finished at part {n} of {total}",
        "new": "New from school",
        "homework_due": "homework, due {day}",
        "homework": "homework",
        "exam": "school test on {day}",
        "mark": "practice after a mark",
        "due": "Due tomorrow, not done yet",
        "ready": "not started",
        "started": "started",
        "preparing": "being prepared",
        "failed": "couldn't be prepared",
        "failed_title": "Couldn't be prepared",
        "retry": "try again in the app",
        "open_app": "Open {app}",
        "evening_footer": "You get this because you asked {app} for an evening note. It comes only on days "
        "with news.",
        "bakalari_subject": "{app}: Bakaláři needs you to sign in again",
        "bakalari_heading": "Bakaláři needs you to sign in again",
        "bakalari_why": "The school's Bakaláři no longer accepts the sign-in {app} used for your child{cls}. Until "
        "you sign in again, new homework and marks don't become tasks.",
        "bakalari_how": "Open {app} on your phone, choose the child, and sign in again on the Bakaláři card.",
        "bakalari_footer": "You get this because you asked {app} for emails about a child you follow.",
        "edookit_subject": "{app}: Edookit needs you to sign in again",
        "edookit_heading": "Edookit needs you to sign in again",
        "edookit_why": "The Edookit sign-in {app} used for your child{cls} has ended; that happens about once "
        "a month. Until you sign in again, new homework, tests and marks don't become tasks.",
        "edookit_how": "Open {app} on your phone, choose the child, and sign in again on the Edookit card.",
        "edookit_footer": "You get this because you asked {app} for emails about a child you follow.",
    },
    "cs": {
        "and": " a ",
        "what_weekly": "týdenní přehled v neděli",
        "what_evening": "krátké shrnutí večer ve dnech, kdy se něco stalo",
        "what_bakalari": "zprávu, když bude potřeba se znovu přihlásit do Bakalářů nebo Edookitu",
        "confirm_subject": "{app}: potvrďte svůj e-mail",
        "confirm_heading": "Potvrďte svůj e-mail",
        "confirm_asked": "Někdo (nejspíš vy) požádal {app}, aby na tuto adresu posílal e-maily o dítěti, které "
        "sleduje{cls}: {what}.",
        "confirm_ignore": "Začnou chodit, až adresu potvrdíte. Pokud jste to nebyli vy, e-mail ignorujte: nic "
        "dalšího nepřijde.",
        "confirm_button": "Potvrdit",
        "confirm_footer": "Tento e-mail přišel, protože tuto adresu někdo zadal v aplikaci {app}.",
        "stop": "Zrušit všechny e-maily z aplikace {app} na tuto adresu",
        "weekly_subject": "{app}: přehled týdne{cls}",
        "weekly_heading": "Přehled týdne",
        "weekly_what": "Co dělalo vaše dítě{cls} od {since} do {until}",  # a Czech date ends with its own period
        "learning": "Učení",
        "time": "Čas učení",
        "days": "Dny s učením",
        "days_value": "{n} ze 7",
        "lessons": "Lekce",
        "tests": "Dokončené testy",
        "answers": "Správné odpovědi",
        "of": "{n} z {total}",
        "tasks": "Úkoly",
        "given": "Zadané tento týden",
        "given_done": "Z nich hotové",
        "open": "Ještě otevřené",
        "overdue": "Po termínu",
        "progress": "Pokrok",
        "level": "Úroveň",
        "xp": "XP za týden",
        "streak": "Dny v řadě",
        "mastered": "Zvládnutá témata",
        "weekly_button": "Otevřít přehled",
        "weekly_footer": "Tento e-mail přišel, protože jste si v aplikaci {app} zapnuli týdenní přehled.",
        "evening_subject": "{app}: dnešní novinky{cls}",
        "evening_heading": "Dnešní novinky",
        "evening_what": "Co je nového u vašeho dítěte{cls} od včerejšího večera.",
        "done": "Hotovo",
        "score": "{n} z {total} správně",
        "read": "přečteno celé",
        "marked": "označeno jako hotové u části {n} z {total}",
        "new": "Nové ze školy",
        "homework_due": "domácí úkol, do {day}",
        "homework": "domácí úkol",
        "exam": "písemka nebo zkoušení, {day}",
        "mark": "procvičení po známce",
        "due": "Na zítra, ještě není hotové",
        "ready": "ještě nezačato",
        "started": "rozpracováno",
        "preparing": "připravuje se",
        "failed": "nepodařilo se připravit",
        "failed_title": "Nepodařilo se připravit",
        "retry": "zkuste to znovu v aplikaci",
        "open_app": "Otevřít {app}",
        "evening_footer": "Tento e-mail přišel, protože jste si v aplikaci {app} zapnuli večerní shrnutí. Chodí "
        "jen ve dny, kdy je něco nového.",
        "bakalari_subject": "{app}: přihlaste se znovu do Bakalářů",
        "bakalari_heading": "Přihlaste se znovu do Bakalářů",
        "bakalari_why": "Školní Bakaláři už nepřijímají přihlášení, které {app} používal pro vaše dítě{cls}. Dokud "
        "se znovu nepřihlásíte, nové domácí úkoly a známky se nestanou úkoly.",
        "bakalari_how": "Otevřete {app} v telefonu, vyberte dítě a na kartě Bakaláři se přihlaste znovu.",
        "bakalari_footer": "Tento e-mail přišel, protože jste si v aplikaci {app} zapnuli e-maily o dítěti, které "
        "sledujete.",
        "edookit_subject": "{app}: přihlaste se znovu do Edookitu",
        "edookit_heading": "Přihlaste se znovu do Edookitu",
        "edookit_why": "Přihlášení do Edookitu, které {app} používal pro vaše dítě{cls}, skončilo; stává se to "
        "zhruba jednou za měsíc. Dokud se znovu nepřihlásíte, nové domácí úkoly, písemky a známky se nestanou úkoly.",
        "edookit_how": "Otevřete {app} v telefonu, vyberte dítě a na kartě Edookit se přihlaste znovu.",
        "edookit_footer": "Tento e-mail přišel, protože jste si v aplikaci {app} zapnuli e-maily o dítěti, které "
        "sledujete.",
    },
}
_WEEKDAYS = {"en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"), "cs": ("po", "út", "st", "čt", "pá", "so", "ne")}
_MONTHS_EN = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _school_year_label(year: int, education_locale: str | None) -> str:
    """The class as the parent's screen names it, in the child's own school system — the same as
    ``schoolYearLabel`` in frontend/src/lib/grades.ts (change both together)."""
    if education_locale == "cs-CZ":
        if year <= 0:
            return "Předškolák"
        return f"{year}. třída" if year <= 9 else f"{year - 9}. ročník SŠ"
    if education_locale == "en-GB":
        return "Reception / Year 1" if year <= 0 else f"Year {min(year + 1, 13)}"
    if year <= 0:
        return "Kindergarten"
    return f"Grade {year}" if year <= 12 else "College (year 1)"


class _Words:
    """One language's words, with the app's name and the child's class (" (4. třída)") filled in."""

    def __init__(self, language: str, school_year: int | None, education_locale: str | None):
        self.language = language
        self._words = _WORDS[language]
        self.cls = "" if school_year is None else f" ({_school_year_label(school_year, education_locale)})"

    def __call__(self, key: str, **values) -> str:
        return self._words[key].format(app=settings.app_name, cls=self.cls, **values)

    def day(self, d: date) -> str:
        weekday = _WEEKDAYS[self.language][d.weekday()]
        if self.language == "cs":
            return f"{weekday} {d.day}. {d.month}."
        return f"{weekday} {d.day} {_MONTHS_EN[d.month - 1]}"


def _duration(seconds: int) -> str:
    hours, minutes = divmod(round(seconds / 60), 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


# ----------------------------------------------------------------------------------------- links


def _token(row: ParentMail) -> str:
    key = f"parent-mail::{settings.app_secret}".encode()
    return hmac.new(key, f"{row.id} {row.address}".encode(), hashlib.sha256).hexdigest()


def _link(row: ParentMail, action: str) -> str:
    """The page that confirms the address or stops the emails; the id and token ride in the fragment,
    so they reach neither a server log nor a referrer."""
    return f"{settings.public_url}/mail/{action}#{urlencode({'m': row.id, 't': _token(row)})}"


async def _by_link(db: AsyncSession, link: MailLinkIn) -> ParentMail | None:
    row = await db.get(ParentMail, link.id)
    if row is None or not hmac.compare_digest(_token(row), link.token):
        return None
    return row


# ------------------------------------------------------------------------- the parent's device


def _out(row: ParentMail) -> ParentMailOut:
    return ParentMailOut(
        id=row.id, address=row.address, confirmed=row.confirmed_at is not None, weekly=row.weekly, evening=row.evening
    )


async def list_mails(db: AsyncSession, child: Profile) -> list[ParentMailOut]:
    rows = await db.scalars(select(ParentMail).where(ParentMail.profile_id == child.id).order_by(ParentMail.id))
    return [_out(row) for row in rows]


async def add(db: AsyncSession, child: Profile, body: ParentMailIn) -> ParentMailOut:
    """Add the address (or ask again for one not confirmed yet) and mail it the confirmation link.
    The row is committed before the mail goes out, and taken back if sending fails."""
    if not (settings.smtp_host and settings.smtp_from and settings.public_url):  # the link needs the site's address
        raise MailNotConfigured
    row = await db.scalar(
        select(ParentMail).where(ParentMail.profile_id == child.id, ParentMail.address == body.address)
    )
    now = utcnow()
    previous_send: datetime | None = None
    if row is not None:
        if row.confirmed_at is not None:
            raise AlreadyAdded
        previous_send = family_service._aware(row.confirm_sent_at)
        if now - previous_send < CONFIRM_AGAIN_AFTER:
            raise ConfirmSentRecently
    else:
        count = await db.scalar(
            select(func.count()).select_from(ParentMail).where(ParentMail.profile_id == child.id)
        )
        if count >= MAX_ADDRESSES:
            raise TooManyAddresses
        row = ParentMail(profile_id=child.id, address=body.address)
        db.add(row)
    row.language, row.time_zone = body.language, body.time_zone
    row.weekly, row.evening = body.weekly, body.evening
    row.confirm_sent_at = now
    child_settings = await profile_service._get_settings(db, child)
    words = _Words(row.language, child_settings.school_year, child_settings.education_locale)
    await db.commit()

    what = [words(key) for key, wanted in (("what_weekly", row.weekly), ("what_evening", row.evening)) if wanted]
    what.append(words("what_bakalari"))
    mail = Mail(
        subject=words("confirm_subject"),
        heading=words("confirm_heading"),
        paragraphs=[
            words("confirm_asked", what=", ".join(what[:-1]) + words("and") + what[-1]),
            words("confirm_ignore"),
        ],
        button=(words("confirm_button"), _link(row, "confirm")),
        footer=words("confirm_footer"),
        language=row.language,
    )
    try:
        await send_mail(row.address, mail)
    except (MailNotConfigured, MailError):
        if previous_send is None:
            await db.delete(row)
        else:
            row.confirm_sent_at = previous_send
        await db.commit()
        raise
    return _out(row)


async def change(db: AsyncSession, child: Profile, mail_id: int, body: ParentMailChange) -> ParentMailOut | None:
    row = await db.get(ParentMail, mail_id)
    if row is None or row.profile_id != child.id:
        return None
    if not body.evening:
        row.evening_told = None  # turned on again later: the notes start from what is there then
    row.weekly, row.evening = body.weekly, body.evening
    return _out(row)


async def remove(db: AsyncSession, child: Profile, mail_id: int) -> bool:
    row = await db.get(ParentMail, mail_id)
    if row is None or row.profile_id != child.id:
        return False
    await db.delete(row)
    return True


# -------------------------------------------------------------------------- the links in emails


async def confirm(db: AsyncSession, link: MailLinkIn) -> bool:
    row = await _by_link(db, link)
    if row is None:
        return False
    if row.confirmed_at is None:
        row.confirmed_at = utcnow()
    return True


async def stop(db: AsyncSession, link: MailLinkIn) -> bool:
    """Delete the address. An address already gone counts as stopped; a wrong token doesn't."""
    row = await db.get(ParentMail, link.id)
    if row is None:
        return True
    if not hmac.compare_digest(_token(row), link.token):
        return False
    await db.delete(row)
    return True


# ------------------------------------------------------------------------------- what is sent


async def _send(address: str, mail: Mail, what: str) -> bool:
    try:
        await send_mail(address, mail)
    except (MailNotConfigured, MailError):  # send_mail logged what the mail server said
        logger.warning("Could not send a parent's %s email", what)
        return False
    return True


def _parent_mail(row: ParentMail, words: _Words, key: str, **parts) -> Mail:
    """The weekly / evening / "sign in again" email: the button opens the parent's page, the footer stops them."""
    return Mail(
        subject=words(f"{key}_subject"),
        heading=words(f"{key}_heading"),
        footer=words(f"{key}_footer"),
        footer_link=(words("stop"), _link(row, "stop")),
        language=row.language,
        **parts,
    )


async def _weekly(db: AsyncSession, row: ParentMail, child: Profile, words: _Words) -> Mail:
    summary = await summary_service.build_summary(db, child, 7)
    learning = [
        (words("time"), _duration(summary.study_seconds)),
        (words("days"), words("days_value", n=summary.active_days)),
        (words("lessons"), str(summary.lessons)),
        (words("tests"), str(summary.quizzes_completed)),
    ]
    if summary.answers:
        learning.append((words("answers"), words("of", n=summary.correct, total=summary.answers)))
    tables = [MailTable(words("learning"), learning)]
    tasks = summary.tasks
    if tasks.given or tasks.open:
        rows = [
            (words("given"), str(tasks.given)),
            (words("given_done"), str(tasks.done)),
            (words("open"), str(tasks.open)),
        ]
        if tasks.overdue:
            rows.append((words("overdue"), str(len(tasks.overdue))))
        tables.append(MailTable(words("tasks"), rows))
    tables.append(
        MailTable(
            words("progress"),
            [
                (words("level"), str(summary.progress.level)),
                (words("xp"), str(summary.xp_gained)),
                (words("streak"), str(summary.progress.streak.current)),
                (words("mastered"), str(summary.topics_mastered)),
            ],
        )
    )
    return _parent_mail(
        row,
        words,
        "weekly",
        paragraphs=[words("weekly_what", since=words.day(summary.since), until=words.day(utcnow().date()))],
        tables=tables,
        button=(words("weekly_button"), f"{settings.public_url}/parent"),
    )


def _told(tasks: list[AssignmentOut]) -> list[str]:
    """What an evening note tells about these tasks once."""
    told: list[str] = []
    for task in tasks:
        if task.status == "done":
            told.append(f"done {task.id}")
        if task.status == "failed":
            told.append(f"failed {task.id}")
        if task.origin is not None:
            told.append(f"new {task.id}")
    return told


def _evening(row: ParentMail, tasks: list[AssignmentOut], today: date, words: _Words) -> Mail | None:
    """The evening note, or None when there is nothing new (and on the first look, which only notes
    what is there)."""
    if row.evening_told is None:
        return None
    told = set(row.evening_told)
    tomorrow = today + timedelta(days=1)
    due = [t for t in tasks if t.due_on == tomorrow and t.status != "done"]
    due_ids = {t.id for t in due}
    done = [t for t in tasks if t.status == "done" and f"done {t.id}" not in told]
    failed = [t for t in tasks if t.status == "failed" and f"failed {t.id}" not in told and t.id not in due_ids]
    new = [
        t
        for t in tasks
        if t.origin is not None
        and f"new {t.id}" not in told
        and t.status not in ("done", "failed")
        and t.id not in due_ids
    ]
    if not (due or done or failed or new):
        return None

    def finished(task: AssignmentOut) -> str:
        if task.result is not None:
            return words("score", n=task.result.correct, total=task.result.total)
        progress = task.progress
        if progress is not None and progress.position < progress.total:
            return words("marked", n=progress.position, total=progress.total)
        return words("read")

    def where_from(task: AssignmentOut) -> str:
        if task.origin == "mark":
            return words("mark")
        if task.origin == "exam" and task.due_on:
            return words("exam", day=words.day(task.due_on))
        return words("homework_due", day=words.day(task.due_on)) if task.due_on else words("homework")

    tables = [
        MailTable(title, [(task.title, value(task)) for task in chosen[:MAX_ROWS]])
        for title, chosen, value in (
            (words("due"), due, lambda task: words(task.status)),
            (words("done"), done, finished),
            (words("new"), new, where_from),
            (words("failed_title"), failed, lambda task: words("retry")),
        )
        if chosen
    ]
    return _parent_mail(
        row,
        words,
        "evening",
        paragraphs=[words("evening_what")],
        tables=tables,
        button=(words("open_app"), f"{settings.public_url}/parent"),
    )


async def _send_due_to(mail_id: int, now: datetime) -> None:
    async with SessionLocal() as db:
        row = await db.get(ParentMail, mail_id)
        child = await db.get(Profile, row.profile_id) if row is not None else None
        if row is None or child is None:
            return
        local = now.astimezone(ZoneInfo(row.time_zone))
        today = local.date()
        weekly_due = row.weekly and local.weekday() == 6 and row.weekly_sent_on != today
        evening_due = row.evening and row.evening_checked_on != today
        if local.hour < SEND_HOUR or not (weekly_due or evening_due):
            return
        child_settings = await profile_service._get_settings(db, child)
        words = _Words(row.language, child_settings.school_year, child_settings.education_locale)
        weekly = await _weekly(db, row, child, words) if weekly_due else None
        evening, told = None, row.evening_told
        if evening_due:
            tasks = await family_service.list_assignments(db, child, open_only=False, now=now)
            evening, told = _evening(row, tasks, today, words), _told(tasks)
        address = row.address

    weekly_sent = weekly is not None and await _send(address, weekly, "weekly")
    evening_done = evening_due and (evening is None or await _send(address, evening, "evening"))
    if not (weekly_sent or evening_done):
        return
    async with SessionLocal() as db:
        row = await db.get(ParentMail, mail_id)
        if row is None:  # stopped meanwhile
            return
        if weekly_sent:
            row.weekly_sent_on = today
        if evening_done:
            row.evening_checked_on = today
            row.evening_told = told
        await db.commit()


async def send_due(now: datetime | None = None) -> None:
    """Send what is due now to every confirmed address: the weekly overview, the evening note."""
    now = now or utcnow()
    async with SessionLocal() as db:
        ids = list(
            await db.scalars(
                select(ParentMail.id).where(
                    ParentMail.confirmed_at.is_not(None), ParentMail.weekly | ParentMail.evening
                )
            )
        )
    for mail_id in ids:
        try:
            await _send_due_to(mail_id, now)
        except Exception:  # noqa: BLE001 — one address's trouble mustn't stop the others
            logger.exception("Parent email %s failed", mail_id)


async def run_periodic() -> None:
    """Started with the app: looks every 10 minutes for what is due."""
    await asyncio.sleep(_FIRST_DELAY_S)
    while True:
        try:
            await send_due()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — keep the loop alive
            logger.exception("Parent emails round failed")
        await asyncio.sleep(_TICK_S)


async def bakalari_login_needed(profile_id: int, system: str = "bakalari") -> None:
    """The school's system (bakalari | edookit) stopped accepting the learner's sign-in: tell every
    confirmed address."""
    async with SessionLocal() as db:
        child = await db.get(Profile, profile_id)
        if child is None:
            return
        child_settings = await profile_service._get_settings(db, child)
        rows = list(
            await db.scalars(
                select(ParentMail).where(ParentMail.profile_id == profile_id, ParentMail.confirmed_at.is_not(None))
            )
        )
    for row in rows:
        words = _Words(row.language, child_settings.school_year, child_settings.education_locale)
        mail = _parent_mail(
            row,
            words,
            system,
            paragraphs=[words(f"{system}_why"), words(f"{system}_how")],
            button=(words("open_app"), f"{settings.public_url}/parent"),
        )
        await _send(row.address, mail, "Edookit" if system == "edookit" else "Bakaláři")

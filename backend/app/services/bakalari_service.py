"""The school's system — Bakaláři (SPEC §4 #17) or Edookit (#19) — connected by a parent: every few
hours the learner's new homework becomes a lesson task (a test task when it announces a test, or is an
exam), and a weak mark becomes a practice-test task — the same tasks a parent gives by hand
(family_service), waiting on the learner's home screen. The two differ only in how they are read
(``_read_bakalari`` / ``_read_edookit``).

The teacher's text is untrusted exactly like a parent's: it goes through ``sanitize_request`` with
the learner's own class and curriculum, and only the validated intent is kept (never the text). A
text that names no topic ("PS str. 42") isn't sent at all; an item the sanitizer won't go ahead with,
or isn't sure about, is skipped and remembered, so it isn't sent again. Nothing is prepared while the day's AI budget is used up or the
learner already has a full list of open tasks; such items are simply looked at again next time.

Whatever was read but isn't a task the parent sees on the card, with why, and can prepare by hand
(``waiting_view``; ``POST /parent/assignments`` with ``bakalari_item``). The texts shown there come
from the last read, kept in this process's memory only — after a restart the next read brings them
back.

The username and password are used once, to sign in; only what continues that sign-in is kept
(encrypted: a refresh token, or Plus4U's cookies), and each sync swaps it for the new one it gets.
When the school stops accepting it, the connection waits for the parent to sign in again
(``login_needed``; their confirmed addresses get an email saying so, services/parent_mail_service.py).

Nothing here holds a database connection while the school's server or a model is answering."""

from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta, timezone
from urllib.parse import urlsplit

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import settings
from ..core.security import decrypt_secret, encrypt_secret, salted_hash, sha256_hex
from ..core.tasks import task_registry
from ..db.base import utcnow
from ..db.session import SessionLocal
from ..integrations import bakalari, edookit
from ..integrations.school import (
    Homework,
    Mark,
    SchoolAuthFailed,
    SchoolError,
    SchoolPartOff,
    SchoolUnavailable,
    is_weak,
)
from ..models import BakalariItem, BakalariLink, Profile
from ..schemas.bakalari import BakalariStatusOut, BakalariWaitingOut
from ..schemas.enums import Mode
from ..schemas.intent import ProceedDecision
from . import family_service, parent_mail_service, profile_service
from .cost_guard import ai_budget_exceeded

logger = logging.getLogger("schoolautomaton.bakalari")

# Homework is asked for in this window around today (the API returns what was set OR is due in it);
# only what is still due today or later is prepared.
HOMEWORK_BACK = timedelta(days=7)
HOMEWORK_AHEAD = timedelta(days=21)
# A weak mark from the last two weeks gets a practice test; older ones are history.
MARK_WINDOW = timedelta(days=14)
# New tasks one sync may prepare — a first sync after a holiday must not flood the home screen.
MAX_NEW_PER_SYNC = 4
# With this many open tasks nothing more is added by itself; a parent still can (up to
# family_service.MAX_OPEN_ASSIGNMENTS).
AUTO_OPEN_LIMIT = 8
# How sure the classifier must be before something is prepared without anyone having looked at it. (A
# learner's own prompt proceeds from 0.5 — they see what they get.) Clear assignments score 0.8 and up;
# "Nezapomeňte kružítko a pravítko" 0.6, "zkoušení z minulé látky" 0.7.
AUTO_MIN_CONFIDENCE = 0.75
# The status card's counts cover this long.
STATUS_WINDOW = timedelta(days=30)
# The background sync: first look a while after start-up, then check for due learners this often.
_FIRST_DELAY_S = 120.0
_TICK_S = 300.0

# One fingerprint for every background sync: the per-learner limits still apply (the learner's own
# generation allowance), and all syncs together share one per-network ceiling.
_SYNC_CTX_IP = "bakalari-sync"


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def school_today(now: datetime | None = None) -> date:
    """Today where the schools are (Bakaláři and Edookit run in Czech and Slovak schools)."""
    now = now or utcnow()
    try:
        from zoneinfo import ZoneInfo  # noqa: PLC0415

        return now.astimezone(ZoneInfo("Europe/Prague")).date()
    except Exception:  # noqa: BLE001 — no tz database in the image: CET is close enough for a date
        return now.astimezone(timezone(timedelta(hours=1))).date()


# --------------------------------------------------------------------------- what gets prepared
@dataclass(frozen=True)
class Candidate:
    kind: str  # homework | exam | mark
    external_hash: str
    subject: str
    occurred_on: date | None  # homework: due day; exam: its day; mark: the day it was given
    mode: Mode
    body: str  # the teacher's text (untrusted) — empty: nothing to go on
    prompt: str  # what the sanitizer reads: the body with its subject (``_prompt``)
    done: bool = False  # homework ticked off at the school: never prepared by itself
    class_year: int | None = None  # the year of the class it was given to, when known
    other_class: bool = False  # not (surely) this learner's class: never prepared by itself

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.external_hash}"

    @property
    def due_on(self) -> date | None:
        return self.occurred_on if self.kind != "mark" else None


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


# Homework that announces a test is prepared as a practice test instead of a lesson.
_ANNOUNCES_TEST = re.compile(
    r"\b(test\w*|pisemk\w*|pisemn\w* prac\w*|proverk\w*|diktat\w*|zkouseni|opakovani na)\b"
)


# Words that say where to look or what to do, not what it is about: "PS str. 42", "Písemka - kap. 3",
# "dopsat zápis", "naučit se slovíčka, Unit 3" (without diacritics). The classifier takes such a text
# for a topic often enough ("Přírodověda – pracovní sešit, strana 42") to make a lesson about nothing,
# so a text with no other word in it isn't prepared by itself; the parent sees it and can add the topic.
_SAYS_NO_TOPIC = re.compile(
    r"(?:"
    # where
    r"str|stran\w*|ucebnic\w*|sesit\w*|pracovni\w*|list|listu|listy|cvic|cviceni\w*|kap|kapitol\w*|"
    r"lekc\w+|odst|odstav\w*|priloh\w*|soubor\w*|odkaz\w*|tabul\w*|teams|classroom|"
    r"units?|lessons?|pages?|exercises?|workbook|book|ubung\w*|seite|"
    # what kind of work
    r"test\w*|pisemk\w*|pisemn\w*|prace|praci|proverk\w*|zkous\w*|diktat\w*|\w*minutovk\w*|ctvrtletn\w*|"
    r"pololetn\w*|opakov\w*|zopak\w*|procvic\w*|ukol\w*|domaci\w*|zapis\w*|poznamk\w*|slovick\w*|slovicek|"
    r"vocabulary|words?|priklad\w*|uloh\w*|ucivo|uciva|latk\w*|tema|temat\w*|probran\w*|zadan\w*|aktivit\w*|"
    # what to do
    r"dopsat|dopis\w*|dopln\w*|dodel\w*|dokonc\w*|napsat|napis\w*|vypracov\w*|vypln\w*|oprav\w*|nauc\w*|"
    r"ucit|ucte|uceni|umet|umim\w*|priprav\w*|precist|prectet\w*|cist|cteni|vypoci\w*|spocit\w*|vyres\w*|"
    r"udelat|udelej\w*|odevzd\w*|"
    # when, and filler
    r"pondeli|utery|streda|stredu|stredy|ctvrtek|patek|sobot[auy]|nedel[ei]|zitra|dnes|pristi|tyden|tydne|hodin\w*|"
    r"leden|ledna|unor|unora|brezen|brezna|duben|dubna|kveten|kvetna|cerven|cervna|zari|rijen|rijna|prosinec|"
    r"prosince|bude|budeme|budu|piseme|pise|psat|podle|vse|vsechn\w*|cel[aeyou]|celou|prosim|viz|nebo|pro|vas|vam"
    r")"
)


def names_a_topic(text: str, subject: str = "") -> bool:
    """Does the teacher's text say what it is about? Page numbers, the kind of work and the subject's
    own name don't ("Písemka z fyziky, kap. 3"); any other word might."""
    own = [w[: max(4, len(w) - 2)] for w in re.findall(r"[a-z]{4,}", _fold(subject))]
    for word in re.findall(r"[a-z]+", _fold(text)):
        if len(word) < 3 or _SAYS_NO_TOPIC.fullmatch(word):
            continue
        if any(word.startswith(stem) for stem in own):
            continue
        return True
    return False


def _prompt(subject: str, text: str) -> str:
    """What the sanitizer reads. A neutral note on purpose: worded as "I want to learn …", the
    classifier takes "Přinést 50 Kč na divadlo" for a learning request too."""
    return f"Zápis učitele v předmětu {subject or 'neuvedeno'}: {text}"


def item_hash(kind: str, external_id: str) -> str:
    return sha256_hex(f"bakalari:{kind}:{external_id}")


def homework_candidates(homeworks: list[Homework], today: date) -> list[Candidate]:
    """Homework due today or later and exams from tomorrow on, soonest first (what is ticked off is
    marked ``done``)."""
    out: list[Candidate] = []
    for hw in homeworks:
        exam = hw.kind == "exam"
        if hw.due_on is None or hw.due_on < today or (exam and hw.due_on == today):
            continue
        is_test = exam or bool(_ANNOUNCES_TEST.search(_fold(hw.content)))
        out.append(
            Candidate(
                kind=hw.kind,
                external_hash=item_hash(hw.kind, hw.id),
                subject=hw.subject,
                occurred_on=hw.due_on,
                mode=Mode.TEST if is_test else Mode.STUDY,
                body=hw.content,
                prompt=_prompt(hw.subject, hw.content),
                done=hw.done,
                class_year=hw.class_year,
            )
        )
    out.sort(key=lambda c: c.occurred_on or today)
    return out


def mark_candidates(marks: list[Mark], today: date) -> list[Candidate]:
    """Weak marks from the last two weeks, newest first. The mark itself is never sent anywhere —
    only the topic the teacher wrote."""
    out: list[Candidate] = []
    for mark in marks:
        if not is_weak(mark) or mark.marked_on is None:
            continue
        if mark.marked_on < today - MARK_WINDOW or mark.marked_on > today + timedelta(days=1):
            continue
        topic = " – ".join(part for part in (mark.caption, mark.theme) if part)
        out.append(
            Candidate(
                kind="mark",
                external_hash=item_hash("mark", mark.id),
                subject=mark.subject,
                occurred_on=mark.marked_on,
                mode=Mode.TEST,
                body=topic,
                prompt=_prompt(mark.subject, topic),
                class_year=mark.class_year,
            )
        )
    out.sort(key=lambda c: c.occurred_on or today, reverse=True)
    return out


# A secondary school counts its classes from its own first year: "1.A" is the 6th school year (an
# eight-year grammar school), the 8th (a six-year one) or the 10th.
_CLASS_YEAR_OFFSETS = (5, 7, 9)
# Up to the 9th school year a lower class is more likely a younger sibling's at the same primary school.
_FIRST_SECONDARY_YEAR = 10


def _own_class_year(years: set[int], school_year: int | None) -> int | None:
    """Which of the class years in a read is the learner's; None when that can't be told."""
    if school_year is None:
        return next(iter(years)) if len(years) == 1 else None
    if school_year in years:
        return school_year
    if school_year < _FIRST_SECONDARY_YEAR:
        return None
    fits = [year for year in years if school_year - year in _CLASS_YEAR_OFFSETS]
    return fits[0] if len(fits) == 1 else None


def mark_other_classes(
    candidates: list[Candidate], years: set[int], school_year: int | None
) -> list[Candidate]:
    """A parent's Edookit account shows the homework of all their children together, with nothing but
    the class to tell them apart. So a learner is only given by itself what is for their own class;
    the rest — everything, when no class can be read — waits for the parent. ``years``: every class year
    in the read, also of old items. An item without a class is the learner's only when theirs is the
    single class in sight. (Not for Bakaláři: an account there is one pupil's.)"""
    own = _own_class_year(years, school_year)
    return [
        replace(c, other_class=c.class_year != own if c.class_year else own is None or len(years) > 1)
        for c in candidates
    ]


# --------------------------------------------------------------------------- connection lifecycle
async def get_link(db: AsyncSession, profile: Profile) -> BakalariLink | None:
    return await db.scalar(select(BakalariLink).where(BakalariLink.profile_id == profile.id))


async def connect(
    db: AsyncSession,
    profile: Profile,
    *,
    school_url: str,
    username: str,
    password: str,
    system: str = "bakalari",
) -> BakalariLink:
    """Sign in to the school's system and keep the sign-in (replacing an earlier connection).
    Raises ``SchoolBadAddress`` / ``SchoolAuthFailed`` / ``SchoolUnavailable``."""
    if system == "edookit":
        url = edookit.normalize_school(school_url)
    else:
        url = bakalari.normalize_school_url(school_url)
    # Hand the pooled connection back while the school's server answers.
    await db.commit()
    if system == "edookit":
        async with edookit.EdookitClient(url) as ek:
            token = await ek.login(username, password)
    else:
        async with bakalari.BakalariClient(url) as bk:
            token = (await bk.login(username, password)).refresh_token
    link = await get_link(db, profile)
    if link is None:
        link = BakalariLink(profile_id=profile.id)
        db.add(link)
    link.system = system
    link.school_url = url
    link.token_encrypted = encrypt_secret(token)
    link.status = "ok"
    link.last_error = None
    link.created_at = utcnow()
    link.last_sync_at = None
    link.last_ok_at = None
    await db.flush()
    _last_read.pop(profile.id, None)  # may be another pupil's
    return link


async def disconnect(db: AsyncSession, profile: Profile) -> None:
    """Forget the sign-in. Tasks already prepared stay; what was looked at stays remembered (opaque
    hashes only), so connecting again doesn't prepare the same homework twice."""
    _last_read.pop(profile.id, None)
    link = await get_link(db, profile)
    if link is not None:
        await db.delete(link)
        await db.flush()


async def status_view(db: AsyncSession, profile: Profile) -> BakalariStatusOut:
    link = await get_link(db, profile)
    if link is None:
        return BakalariStatusOut(connected=False)
    prepared = await db.scalar(
        select(func.count())
        .select_from(BakalariItem)
        .where(
            BakalariItem.profile_id == profile.id,
            BakalariItem.outcome == "task",
            BakalariItem.created_at >= utcnow() - STATUS_WINDOW,
        )
    )
    state = "ok"
    if link.status == "login_needed":
        state = "login_needed"
    elif link.last_error:
        state = "unreachable"
    return BakalariStatusOut(
        connected=True,
        system=link.system,
        school=urlsplit(link.school_url).hostname,
        school_url=link.school_url,
        state=state,
        syncing=is_syncing(profile.id),
        last_ok_at=_aware(link.last_ok_at),
        prepared=prepared or 0,
        waiting=await waiting_view(db, profile),
    )


# --------------------------------------------------------------------------- what isn't a task (yet)
# Reasons an item was skipped that a word more could have helped ("empty" is no longer recorded: what
# names no topic is simply looked at again, in case the teacher adds one).
_VAGUE = ("clarify", "unsure", "empty")
# What the last read of each learner brought. In memory only: the teacher's texts are shown to the
# parent from here and never written down.
_last_read: dict[int, list[Candidate]] = {}


async def waiting_view(
    db: AsyncSession, profile: Profile, today: date | None = None
) -> list[BakalariWaitingOut] | None:
    """What the last read brought that isn't a task, and why. None: nothing was read yet."""
    read = _last_read.get(profile.id)
    if read is None:
        return None
    today = today or school_today()
    looked_at = {
        f"{kind}:{external_hash}": (outcome, reason)
        for kind, external_hash, outcome, reason in (
            await db.execute(
                select(
                    BakalariItem.kind,
                    BakalariItem.external_hash,
                    BakalariItem.outcome,
                    BakalariItem.reason,
                ).where(BakalariItem.profile_id == profile.id)
            )
        ).all()
    }
    not_yet: str | None = None  # why what wasn't looked at yet waits: the same for all of it
    out: list[BakalariWaitingOut] = []
    for cand in read:
        if cand.due_on is not None and cand.due_on < today:
            continue
        outcome, reason = looked_at.get(cand.key, (None, None))
        if outcome == "task":
            continue
        if cand.done:
            hold = "done"
        elif cand.other_class:
            hold = "other_class"
        elif outcome == "skipped":
            hold = "vague" if reason in _VAGUE else "unsuitable"
        elif not names_a_topic(cand.body, cand.subject):
            hold = "vague"
        else:
            not_yet = not_yet or await _why_not_yet(db, profile)
            hold = not_yet
        out.append(
            BakalariWaitingOut(
                key=cand.key,
                kind=cand.kind,
                subject=cand.subject,
                text=cand.body,
                mode=cand.mode,
                due_on=cand.due_on,
                hold=hold,
            )
        )
    return out


async def _why_not_yet(db: AsyncSession, profile: Profile) -> str:
    if await ai_budget_exceeded(db):
        return "budget"
    if len(await family_service.list_assignments(db, profile, open_only=True)) >= AUTO_OPEN_LIMIT:
        return "full"
    return "next"


def find_candidate(profile_id: int, key: str) -> Candidate | None:
    """The item behind a ``BakalariWaitingOut.key`` — None when the server restarted since."""
    return next((c for c in _last_read.get(profile_id, []) if c.key == key), None)


async def is_prepared(db: AsyncSession, profile: Profile, key: str) -> bool:
    kind, _, external_hash = key.partition(":")
    return bool(
        await db.scalar(
            select(BakalariItem.id).where(
                BakalariItem.profile_id == profile.id,
                BakalariItem.kind == kind,
                BakalariItem.external_hash == external_hash,
                BakalariItem.outcome == "task",
            )
        )
    )


async def mark_prepared(db: AsyncSession, profile: Profile, key: str, request_id: str) -> bool:
    """The parent prepared this item by hand. False when it is already a task (a sync or the other
    parent was quicker); the caller then rolls back."""
    kind, _, external_hash = key.partition(":")
    updated = await db.execute(
        update(BakalariItem)
        .where(
            BakalariItem.profile_id == profile.id,
            BakalariItem.kind == kind,
            BakalariItem.external_hash == external_hash,
            BakalariItem.outcome != "task",
        )
        .values(outcome="task", reason=None, request_id=request_id, created_at=utcnow())
    )
    if updated.rowcount:
        return True
    cand = find_candidate(profile.id, key)
    db.add(
        BakalariItem(
            profile_id=profile.id,
            kind=kind,
            external_hash=external_hash,
            subject=cand.subject[:80] if cand else "",
            occurred_on=cand.occurred_on if cand else None,
            outcome="task",
            request_id=request_id,
            created_at=utcnow(),
        )
    )
    try:
        await db.flush()
    except IntegrityError:
        return False
    return True


# --------------------------------------------------------------------------- running a sync
# Learners being synced right now. Claimed synchronously (``claim``), so two quick "Sync now" taps —
# or a tap during the background round — run it once.
_running: set[int] = set()


def is_syncing(profile_id: int) -> bool:
    return profile_id in _running


def claim(profile_id: int) -> bool:
    """Reserve a sync of this learner; False when one is already running. The caller then runs
    ``run_claimed`` (e.g. as a FastAPI background task, after the response)."""
    if profile_id in _running:
        return False
    _running.add(profile_id)
    return True


async def sync_now(profile_id: int) -> None:
    """Sync this learner and wait for it, including generating what it prepared (the background
    round; tests). Does nothing when a sync of theirs is already running."""
    if claim(profile_id):
        await run_claimed(profile_id)


async def run_claimed(profile_id: int) -> None:
    generations: list[BackgroundTasks] = []
    try:
        with task_registry.working(f"bakalari:{profile_id}"):
            generations = await _sync(profile_id)
    except Exception:  # noqa: BLE001 — a background job: log it, the next round tries again
        logger.exception("School sync failed for learner %s", profile_id)
    finally:
        _running.discard(profile_id)
    # One at a time: a sync that prepared four tasks shouldn't run four generations at once.
    for background in generations:
        try:
            await background()
        except Exception:  # noqa: BLE001 — _safe_generate already marks and reports failures
            logger.exception("A Bakaláři task's generation failed for learner %s", profile_id)


async def _link_by_id(db: AsyncSession, profile_id: int) -> BakalariLink | None:
    return await db.scalar(select(BakalariLink).where(BakalariLink.profile_id == profile_id))


async def _update_link(profile_id: int, expected_token: str, **values) -> str | None:
    """Write to the learner's connection — only if it is still the one this sync started with (the
    parent may have disconnected or signed in again meanwhile). Returns the stored token cipher."""
    async with SessionLocal() as db:
        link = await _link_by_id(db, profile_id)
        if link is None or link.token_encrypted != expected_token:
            return None
        for key, value in values.items():
            setattr(link, key, value)
        await db.commit()
        return link.token_encrypted


class _Replaced(Exception):
    """The parent disconnected, or signed in anew, while this sync ran: it stops."""


# Stores the sign-in a refresh handed out, at once: the previous one may be used up.
_Keep = Callable[[str], Awaitable[None]]


async def _read_parts(
    *parts: Callable[[], Awaitable[list]],
) -> tuple[list[list], list[SchoolUnavailable]]:
    """Read each part: (what each brought, what went wrong). One module may be switched off at a school
    (it reads as empty), but none answering is trouble."""
    results: list[list] = []
    failures: list[SchoolUnavailable] = []
    for part in parts:
        try:
            results.append(await part())
        except SchoolUnavailable as exc:
            logger.warning("A part of the school's system couldn't be read: %s", exc)
            failures.append(exc)
            results.append([])
    if len(failures) == len(parts):
        raise failures[0]
    return results, failures


# (homework and exams, marks, whether all there is could be read)
_Read = tuple[list[Homework], list[Mark], bool]


async def _read_bakalari(url: str, token: str, keep: _Keep, today: date) -> _Read:
    async with bakalari.BakalariClient(url) as bk:
        tokens = await bk.refresh(token)
        await keep(tokens.refresh_token)
        access = tokens.access_token
        # Whether a module is switched off or just not answering can't be told here.
        (homeworks, marks), _ = await _read_parts(
            lambda: bk.homeworks(access, today - HOMEWORK_BACK, today + HOMEWORK_AHEAD),
            lambda: bk.marks(access),
        )
    return homeworks, marks, True


async def _read_edookit(url: str, token: str, keep: _Keep, today: date) -> _Read:
    async with edookit.EdookitClient(url) as ek:
        await ek.refresh(token, keep)
        (homeworks, exams, marks), failures = await _read_parts(
            lambda: ek.homeworks(today), lambda: ek.exams(today), lambda: ek.marks(today)
        )
    # Edookit lists everything ahead; what is far off can wait (Bakaláři is asked for the same window).
    until = today + HOMEWORK_AHEAD
    ahead = [h for h in homeworks + exams if h.due_on is None or h.due_on <= until]
    # A page that changed must not pass for "no homework": the parent is told (what could be read counts).
    return ahead, marks, all(isinstance(failure, SchoolPartOff) for failure in failures)


async def _sync(profile_id: int) -> list[BackgroundTasks]:
    now = utcnow()
    today = school_today(now)
    async with SessionLocal() as db:
        link = await _link_by_id(db, profile_id)
        child = await db.get(Profile, profile_id)
        if link is None or child is None or link.status != "ok":
            return []
        school_year = (await profile_service._get_settings(db, child)).school_year
        cipher, url, system = link.token_encrypted, link.school_url, link.system
        token = decrypt_secret(cipher)
        if not token:  # APP_SECRET changed: the stored sign-in can't be read any more
            link.status = "login_needed"
            await db.commit()
            await parent_mail_service.bakalari_login_needed(profile_id, system)
            return []

    async def keep(new_token: str) -> None:
        nonlocal cipher
        stored = await _update_link(profile_id, cipher, token_encrypted=encrypt_secret(new_token))
        if stored is None:
            raise _Replaced
        cipher = stored

    read = _read_edookit if system == "edookit" else _read_bakalari
    try:
        homeworks, marks, complete = await read(url, token, keep, today)
    except _Replaced:
        return []
    except SchoolAuthFailed:
        logger.warning("%s no longer accepts the sign-in for learner %s", system, profile_id)
        if await _update_link(profile_id, cipher, status="login_needed", last_sync_at=now) is not None:
            await parent_mail_service.bakalari_login_needed(profile_id, system)
        return []
    except SchoolError as exc:
        logger.warning("%s sync for learner %s didn't get through: %s", system, profile_id, exc)
        await _update_link(profile_id, cipher, last_error="unreachable", last_sync_at=now)
        return []

    candidates = homework_candidates(homeworks, today) + mark_candidates(marks, today)
    if system == "edookit":
        years = {y for y in [*(h.class_year for h in homeworks), *(m.class_year for m in marks)] if y}
        candidates = mark_other_classes(candidates, years, school_year)
    _last_read[profile_id] = candidates
    generations = await _prepare_new(profile_id, candidates)
    if complete:
        still = await _update_link(profile_id, cipher, last_error=None, last_sync_at=now, last_ok_at=now)
    else:
        still = await _update_link(profile_id, cipher, last_error="unreachable", last_sync_at=now)
    if still is None:  # disconnected (or connected anew) meanwhile
        _last_read.pop(profile_id, None)
    return generations


async def _prepare_new(profile_id: int, candidates: list[Candidate]) -> list[BackgroundTasks]:
    async with SessionLocal() as db:
        child = await db.get(Profile, profile_id)
        if child is None:
            return []
        seen = set(
            await db.scalars(
                select(BakalariItem.external_hash).where(BakalariItem.profile_id == profile_id)
            )
        )
        child_settings = await profile_service._get_settings(db, child)
        locale, school_year = child_settings.education_locale, child_settings.school_year
        await db.commit()

    generations: list[BackgroundTasks] = []
    for cand in candidates:
        if cand.done or cand.other_class or cand.external_hash in seen:
            continue
        if not names_a_topic(cand.body, cand.subject):
            continue
        if len(generations) >= MAX_NEW_PER_SYNC:
            break
        try:
            result = await _prepare(profile_id, cand, locale, school_year)
        except Exception:  # noqa: BLE001 — end this round; the next one (hours later) tries again
            logger.exception("Preparing a Bakaláři item failed for learner %s", profile_id)
            break
        if result == "deferred":
            break  # the budget / the task list / the limits: nothing more this round
        if isinstance(result, BackgroundTasks):
            generations.append(result)
    return generations


def _item(
    profile_id: int,
    cand: Candidate,
    outcome: str,
    *,
    reason: str | None = None,
    request_id: str | None = None,
) -> BakalariItem:
    return BakalariItem(
        profile_id=profile_id,
        kind=cand.kind,
        external_hash=cand.external_hash,
        subject=cand.subject[:80],
        occurred_on=cand.occurred_on,
        outcome=outcome,
        reason=reason,
        request_id=request_id,
        created_at=utcnow(),
    )


async def _prepare(
    profile_id: int, cand: Candidate, locale: str | None, school_year: int | None
) -> BackgroundTasks | str:
    """Sanitize one item and, on a go-ahead, make it a task and claim its generation. Returns the
    generation to run, "skipped", or "deferred" (try again next round)."""
    # Late imports: these live with the request routes, which import services themselves.
    from ..api.deps import RequestContext  # noqa: PLC0415
    from ..api.v1.routes.requests import request_row, start_generation  # noqa: PLC0415
    from ..sanitization import sanitize_request  # noqa: PLC0415

    async with SessionLocal() as db:
        child = await db.get(Profile, profile_id)
        if child is None:
            return "deferred"
        open_tasks = await family_service.list_assignments(db, child, open_only=True)
        if len(open_tasks) >= AUTO_OPEN_LIMIT:
            return "deferred"
        if await ai_budget_exceeded(db):
            return "deferred"
        ctx = RequestContext(
            ip_hash=salted_hash(_SYNC_CTX_IP), user_agent="bakalari-sync", profile_id=profile_id
        )
        request_id = str(uuid.uuid4())
        await db.commit()  # no connection held while the classifier reads
        try:
            decision = await sanitize_request(
                db,
                cand.prompt[: settings.max_prompt_chars],
                ctx,
                request_id,
                client_locale=locale,
                client_school_year=school_year,
            )
        except HTTPException as exc:  # 429 (limits) / 503 (classifier unavailable)
            await db.rollback()
            logger.warning("Bakaláři item for learner %s deferred: %s", profile_id, exc.detail)
            return "deferred"

        if not isinstance(decision, ProceedDecision):
            db.add(_item(profile_id, cand, "skipped", reason=decision.type.value))
            await db.commit()  # with the sanitizer's audit row
            return "skipped"

        if decision.intent.classifier_confidence < AUTO_MIN_CONFIDENCE:
            db.add(_item(profile_id, cand, "skipped", reason="unsure"))
            await db.commit()
            return "skipped"

        # The kind of task is decided here (homework → lesson, test or weak mark → test).
        intent = decision.intent.model_copy(update={"mode": cand.mode})
        decision = decision.model_copy(update={"mode": cand.mode, "intent": intent})
        db.add(request_row(request_id, profile_id, decision))
        await family_service.add_assignment(
            db,
            child,
            request_id=request_id,
            mode=cand.mode.value,
            intent=intent,
            origin=cand.kind,
            due_on=cand.due_on,
        )
        db.add(_item(profile_id, cand, "task", request_id=request_id))
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            return "skipped"
        background = BackgroundTasks()
        try:
            await start_generation(request_id, background, profile=None, db=db)
        except HTTPException as exc:
            # E.g. the budget ran out just now: the task stays, shown as not prepared; the
            # learner's Start (or the parent's Try again) retries.
            logger.warning("Bakaláři task %s could not start generating: %s", request_id, exc.detail)
            await db.rollback()
            return "deferred"
        return background


# --------------------------------------------------------------------------- the background round
async def _due_learners(every: timedelta) -> list[int]:
    cutoff = utcnow() - every
    async with SessionLocal() as db:
        rows = await db.scalars(
            select(BakalariLink.profile_id)
            .where(
                BakalariLink.status == "ok",
                (BakalariLink.last_sync_at.is_(None)) | (BakalariLink.last_sync_at <= cutoff),
            )
            .order_by(BakalariLink.last_sync_at.is_not(None), BakalariLink.last_sync_at)
        )
        return list(rows)


async def run_periodic() -> None:
    """Started with the app: sync every connected learner each ``SA_BAKALARI_SYNC_MINUTES`` (one at
    a time). 0 turns it off."""
    minutes = settings.bakalari_sync_minutes
    if minutes <= 0:
        return
    every = timedelta(minutes=minutes)
    await asyncio.sleep(_FIRST_DELAY_S)
    while True:
        try:
            for profile_id in await _due_learners(every):
                await sync_now(profile_id)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — keep the loop alive
            logger.exception("Bakaláři background round failed")
        await asyncio.sleep(_TICK_S)

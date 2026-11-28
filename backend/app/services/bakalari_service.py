"""The school's Bakaláři, connected by a parent (SPEC §4 #17): every few hours the learner's new
homework becomes a lesson task (a test task when it announces a test), and a weak mark becomes a
practice-test task — the same tasks a parent gives by hand (family_service), waiting on the
learner's home screen.

The teacher's text is untrusted exactly like a parent's: it goes through ``sanitize_request`` with
the learner's own class and curriculum, and only the validated intent is kept (never the text). An
item the sanitizer won't go ahead with (too vague — "PS str. 42" — or not suitable) is skipped and
remembered, so it isn't sent again. Nothing is prepared while the day's AI budget is used up or the
learner already has a full list of open tasks; such items are simply looked at again next time.

The username and password are used once, to sign in; only the refresh token is kept (encrypted),
and each sync swaps it for the new one the school hands out. When the school stops accepting it,
the connection waits for the parent to sign in again (``login_needed``).

Nothing here holds a database connection while the school's server or a model is answering."""

from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from urllib.parse import urlsplit

from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import settings
from ..core.security import decrypt_secret, encrypt_secret, salted_hash, sha256_hex
from ..core.tasks import task_registry
from ..db.base import utcnow
from ..db.session import SessionLocal
from ..integrations import bakalari
from ..models import BakalariItem, BakalariLink, Profile
from ..schemas.bakalari import BakalariStatusOut
from ..schemas.enums import Mode
from ..schemas.intent import ProceedDecision
from . import family_service, profile_service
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
# Open tasks left free for the parent's own (family_service.MAX_OPEN_ASSIGNMENTS in all).
ROOM_FOR_PARENT = 2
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
    """Today where the schools are (Bakaláři runs in Czech and Slovak schools)."""
    now = now or utcnow()
    try:
        from zoneinfo import ZoneInfo  # noqa: PLC0415

        return now.astimezone(ZoneInfo("Europe/Prague")).date()
    except Exception:  # noqa: BLE001 — no tz database in the image: CET is close enough for a date
        return now.astimezone(timezone(timedelta(hours=1))).date()


# --------------------------------------------------------------------------- what gets prepared
@dataclass(frozen=True)
class Candidate:
    kind: str  # homework | mark
    external_hash: str
    subject: str
    occurred_on: date | None  # homework: due day; mark: the day it was given
    mode: Mode
    body: str  # the teacher's text (untrusted) — empty: nothing to go on
    prompt: str  # what the sanitizer reads: the body, framed as a learning request

    @property
    def due_on(self) -> date | None:
        return self.occurred_on if self.kind == "homework" else None


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


# Homework that announces a test is prepared as a practice test instead of a lesson.
_ANNOUNCES_TEST = re.compile(
    r"\b(test\w*|pisemk\w*|pisemn\w* prac\w*|proverk\w*|diktat\w*|zkouseni|opakovani na)\b"
)


def item_hash(kind: str, external_id: str) -> str:
    return sha256_hex(f"bakalari:{kind}:{external_id}")


def homework_candidates(homeworks: list[bakalari.Homework], today: date) -> list[Candidate]:
    """Homework still to do and due today or later, soonest first."""
    out: list[Candidate] = []
    for hw in homeworks:
        if hw.done or hw.due_on is None or hw.due_on < today:
            continue
        subject = hw.subject or "neuvedeno"
        is_test = bool(_ANNOUNCES_TEST.search(_fold(hw.content)))
        prompt = (
            f"Chci se připravit na test z předmětu {subject}. Zadání od učitele: {hw.content}"
            if is_test
            else f"Chci se naučit látku k domácímu úkolu z předmětu {subject}. Zadání od učitele: "
            f"{hw.content}"
        )
        out.append(
            Candidate(
                kind="homework",
                external_hash=item_hash("homework", hw.id),
                subject=hw.subject,
                occurred_on=hw.due_on,
                mode=Mode.TEST if is_test else Mode.STUDY,
                body=hw.content,
                prompt=prompt,
            )
        )
    out.sort(key=lambda c: c.occurred_on or today)
    return out


def mark_candidates(marks: list[bakalari.Mark], today: date) -> list[Candidate]:
    """Weak marks from the last two weeks, newest first. The mark itself is never sent anywhere —
    only the topic the teacher wrote."""
    out: list[Candidate] = []
    for mark in marks:
        if not bakalari.is_weak(mark) or mark.marked_on is None:
            continue
        if mark.marked_on < today - MARK_WINDOW or mark.marked_on > today + timedelta(days=1):
            continue
        topic = " – ".join(part for part in (mark.caption, mark.theme) if part)
        subject = mark.subject or "neuvedeno"
        out.append(
            Candidate(
                kind="mark",
                external_hash=item_hash("mark", mark.id),
                subject=mark.subject,
                occurred_on=mark.marked_on,
                mode=Mode.TEST,
                body=topic,
                prompt=f"Chci si procvičit látku z předmětu {subject}: {topic}",
            )
        )
    out.sort(key=lambda c: c.occurred_on or today, reverse=True)
    return out


# --------------------------------------------------------------------------- connection lifecycle
async def get_link(db: AsyncSession, profile: Profile) -> BakalariLink | None:
    return await db.scalar(select(BakalariLink).where(BakalariLink.profile_id == profile.id))


async def connect(
    db: AsyncSession, profile: Profile, *, school_url: str, username: str, password: str
) -> BakalariLink:
    """Sign in to the school's Bakaláři and keep the sign-in (replacing an earlier connection).
    Raises ``BakalariBadAddress`` / ``BakalariAuthFailed`` / ``BakalariUnavailable``."""
    url = bakalari.normalize_school_url(school_url)
    # Hand the pooled connection back while the school's server answers.
    await db.commit()
    async with bakalari.BakalariClient(url) as bk:
        tokens = await bk.login(username, password)
    link = await get_link(db, profile)
    if link is None:
        link = BakalariLink(profile_id=profile.id)
        db.add(link)
    link.school_url = url
    link.token_encrypted = encrypt_secret(tokens.refresh_token)
    link.status = "ok"
    link.last_error = None
    link.created_at = utcnow()
    link.last_sync_at = None
    link.last_ok_at = None
    await db.flush()
    return link


async def disconnect(db: AsyncSession, profile: Profile) -> None:
    """Forget the sign-in. Tasks already prepared stay; what was looked at stays remembered (opaque
    hashes only), so connecting again doesn't prepare the same homework twice."""
    link = await get_link(db, profile)
    if link is not None:
        await db.delete(link)
        await db.flush()


async def status_view(db: AsyncSession, profile: Profile) -> BakalariStatusOut:
    link = await get_link(db, profile)
    if link is None:
        return BakalariStatusOut(connected=False)
    since = utcnow() - STATUS_WINDOW
    counts = dict(
        (
            await db.execute(
                select(BakalariItem.outcome, func.count())
                .where(BakalariItem.profile_id == profile.id, BakalariItem.created_at >= since)
                .group_by(BakalariItem.outcome)
            )
        ).all()
    )
    state = "ok"
    if link.status == "login_needed":
        state = "login_needed"
    elif link.last_error:
        state = "unreachable"
    return BakalariStatusOut(
        connected=True,
        school=urlsplit(link.school_url).hostname,
        school_url=link.school_url,
        state=state,
        syncing=is_syncing(profile.id),
        last_ok_at=_aware(link.last_ok_at),
        prepared=counts.get("task", 0),
        skipped=counts.get("skipped", 0),
    )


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
        logger.exception("Bakaláři sync failed for learner %s", profile_id)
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


async def _sync(profile_id: int) -> list[BackgroundTasks]:
    now = utcnow()
    today = school_today(now)
    async with SessionLocal() as db:
        link = await _link_by_id(db, profile_id)
        if link is None or link.status != "ok":
            return []
        cipher, url = link.token_encrypted, link.school_url
        token = decrypt_secret(cipher)
        if not token:  # APP_SECRET changed: the stored sign-in can't be read any more
            link.status = "login_needed"
            await db.commit()
            return []

    homeworks: list[bakalari.Homework] = []
    marks: list[bakalari.Mark] = []
    try:
        async with bakalari.BakalariClient(url) as bk:
            tokens = await bk.refresh(token)
            # At once: the old refresh token is used up.
            cipher = await _update_link(
                profile_id, cipher, token_encrypted=encrypt_secret(tokens.refresh_token)
            )
            if cipher is None:
                return []
            failures: list[bakalari.BakalariError] = []
            try:
                homeworks = await bk.homeworks(
                    tokens.access_token, today - HOMEWORK_BACK, today + HOMEWORK_AHEAD
                )
            except bakalari.BakalariUnavailable as exc:
                failures.append(exc)
            try:
                marks = await bk.marks(tokens.access_token)
            except bakalari.BakalariUnavailable as exc:
                failures.append(exc)
            if len(failures) == 2:  # one module may be switched off at a school; both is trouble
                raise failures[0]
    except bakalari.BakalariAuthFailed:
        logger.warning("Bakaláři no longer accepts the sign-in for learner %s", profile_id)
        await _update_link(profile_id, cipher, status="login_needed", last_sync_at=now)
        return []
    except bakalari.BakalariError as exc:
        logger.warning("Bakaláři sync for learner %s didn't get through: %s", profile_id, exc)
        await _update_link(profile_id, cipher, last_error="unreachable", last_sync_at=now)
        return []

    candidates = homework_candidates(homeworks, today) + mark_candidates(marks, today)
    generations = await _prepare_new(profile_id, candidates)
    await _update_link(profile_id, cipher, last_error=None, last_sync_at=now, last_ok_at=now)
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
        if cand.external_hash in seen:
            continue
        if len(generations) >= MAX_NEW_PER_SYNC:
            break
        if not cand.body.strip():
            await _remember(profile_id, cand, "skipped", reason="empty")
            continue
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


async def _remember(
    profile_id: int, cand: Candidate, outcome: str, *, reason: str | None = None
) -> None:
    async with SessionLocal() as db:
        db.add(_item(profile_id, cand, outcome, reason=reason))
        try:
            await db.commit()
        except IntegrityError:  # already remembered (shouldn't happen: one sync per learner)
            await db.rollback()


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
        if len(open_tasks) >= family_service.MAX_OPEN_ASSIGNMENTS - ROOM_FOR_PARENT:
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

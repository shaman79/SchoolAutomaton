"""Lesson delivery for the LessonReader, incl. on-demand (lazy) section generation."""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ....core.tasks import task_registry
from ....llm.lesson_generator import generate_one_section, schedule_section_visuals
from ....models import LearningRequest, Lesson, LessonSection, Profile
from ....sanitization.ratelimit import rate_limit_dependency
from ....schemas.content import LessonPublic, LessonSectionPublic
from ....schemas.intent import StructuredIntent
from ....schemas.progress import LessonProgressIn, LessonProgressOut
from ....services import progress_service
from ....services.content_access import may_open_lesson
from ...deps import get_db, get_optional_profile, get_profile, get_session_key
from ..serializers import lesson_public, lesson_section_public

router = APIRouter(prefix="/lessons", tags=["lessons"])
logger = logging.getLogger("schoolautomaton.generation")

# Per-lesson in-process locks so two concurrent "generate section" calls don't double-spend tokens.
_section_locks: dict[int, asyncio.Lock] = {}


async def _openable_lesson(
    db: AsyncSession, lesson_id: int, profile: Profile | None, key: str | None
) -> Lesson:
    """The lesson, if this caller may open it (services.content_access); else the same 404 as for
    an id that doesn't exist, so ids can't be probed."""
    lesson = await db.get(Lesson, lesson_id)
    if lesson is None or not await may_open_lesson(db, lesson_id, profile, key):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lesson not found")
    return lesson


@router.get("/{lesson_id}", response_model=LessonPublic)
async def get_lesson(
    lesson_id: int,
    profile: Profile | None = Depends(get_optional_profile),
    key: str | None = Depends(get_session_key),
    db: AsyncSession = Depends(get_db),
):
    lesson = await _openable_lesson(db, lesson_id, profile, key)
    return await lesson_public(db, lesson)


@router.put("/{lesson_id}/progress", response_model=LessonProgressOut)
async def save_progress(
    lesson_id: int,
    body: LessonProgressIn,
    profile: Profile = Depends(get_profile),
    key: str | None = Depends(get_session_key),
    db: AsyncSession = Depends(get_db),
):
    """Report the learner's reveal boundary (and that they are active in the lesson now); returns
    the merged state: where they are + their already-graded answers. The reader calls this on open —
    with 0, which never moves the boundary back — to restore, and again each time the learner reveals
    the next part. A saved position opens the lesson for this profile later, so saving one needs
    the same right as opening it."""
    lesson = await _openable_lesson(db, lesson_id, profile, key)
    return await progress_service.save_lesson_progress(db, profile, lesson, body.revealed_up_to)


@router.put("/{lesson_id}/finished", status_code=status.HTTP_204_NO_CONTENT)
async def finish_lesson(
    lesson_id: int,
    profile: Profile = Depends(get_profile),
    key: str | None = Depends(get_session_key),
    db: AsyncSession = Depends(get_db),
):
    """The learner marks the lesson finished, however far they read (services.progress_service).
    There is no such call for a test: a test task is done when the test is, or a parent takes it
    back."""
    lesson = await _openable_lesson(db, lesson_id, profile, key)
    await progress_service.finish_lesson(db, profile, lesson)


@router.get("/{lesson_id}/sections/{ordinal}", response_model=LessonSectionPublic)
async def get_section(
    lesson_id: int,
    ordinal: int,
    profile: Profile | None = Depends(get_optional_profile),
    key: str | None = Depends(get_session_key),
    db: AsyncSession = Depends(get_db),
):
    """Fetch one section (incl. current visual statuses). The reader polls this while a delivered
    section still has pending image placeholders, swapping them in as they finish generating."""
    await _openable_lesson(db, lesson_id, profile, key)
    section = await db.scalar(
        select(LessonSection).where(
            LessonSection.lesson_id == lesson_id, LessonSection.ordinal == ordinal
        )
    )
    if section is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Section not found")
    return await lesson_section_public(db, section)


@router.post(
    "/{lesson_id}/sections/{ordinal}/generate",
    response_model=LessonSectionPublic,
    # Rate-limited: on-demand section fill drives paid Opus generation, so an anonymous caller must
    # not be able to spam it across arbitrary lesson ids (cost-amplification).
    dependencies=[Depends(rate_limit_dependency)],
)
async def generate_section(
    lesson_id: int,
    ordinal: int,
    profile: Profile | None = Depends(get_optional_profile),
    key: str | None = Depends(get_session_key),
    db: AsyncSession = Depends(get_db),
):
    """Generate (or return, if already built) the lesson section at ``ordinal``.

    Progressive generation: the lesson is delivered with only its first section filled; the reader
    calls this as the learner advances. Idempotent — a ready section is returned as-is."""
    lesson = await _openable_lesson(db, lesson_id, profile, key)
    section = await db.scalar(
        select(LessonSection).where(
            LessonSection.lesson_id == lesson_id, LessonSection.ordinal == ordinal
        )
    )
    if section is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Section not found")
    if section.gen_status == "ready" and section.body_markdown is not None:
        return await lesson_section_public(db, section)

    lock = _section_locks.setdefault(lesson_id, asyncio.Lock())
    async with lock:
        await db.refresh(section)
        if section.gen_status == "ready" and section.body_markdown is not None:
            return await lesson_section_public(db, section)

        request = await db.scalar(
            select(LearningRequest).where(LearningRequest.request_id == lesson.request_id)
        )
        if request is None or not request.structured_intent_json:
            raise HTTPException(status.HTTP_409_CONFLICT, "Lesson is missing its generation context.")
        intent = StructuredIntent.model_validate(request.structured_intent_json)

        try:
            # No daily-budget check here on purpose: the budget gates NEW lessons, and a child who
            # has started one gets to finish it. Counted as in-flight work so a deploy waits for it.
            with task_registry.working(f"section:{lesson_id}:{ordinal}"):
                await generate_one_section(db, lesson, intent, ordinal)
                await db.commit()
            # The section text + items are ready now; realize its (pending) visuals in the background
            # so they fill in as placeholders without blocking this response.
            schedule_section_visuals(section.id)
        except Exception:  # noqa: BLE001 — surface a clean error; mark the section errored
            logger.exception("On-demand section generation failed (lesson=%s ordinal=%s)",
                             lesson_id, ordinal)
            try:
                await db.rollback()
                errored = await db.scalar(
                    select(LessonSection).where(
                        LessonSection.lesson_id == lesson_id, LessonSection.ordinal == ordinal
                    )
                )
                if errored is not None:
                    errored.gen_status = "error"
                    await db.commit()
            except Exception:  # noqa: BLE001 — best-effort; the 503 below must still be returned
                logger.exception("Failed to mark section errored (lesson=%s ordinal=%s)",
                                 lesson_id, ordinal)
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "Couldn't prepare the next part just now. Please try again in a moment.",
            ) from None

    await db.refresh(section)
    return await lesson_section_public(db, section)

"""Parent overview (GET /profiles/me/summary): what the learner did in the period — time spent per
day (month), each lesson / test / review round worked on, tasks, level, streak and badges — and a
verbal judgement per practised topic ("zvládá s jistotou / většinou / potřebuje procvičit") instead
of raw percentages. Read-only; mastery comes from the FSRS-derived ``skill_mastery`` rows (SPEC §4 #5)."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.constants import MASTERY_MASTERED_THRESHOLD
from ..db.base import utcnow
from ..models import (
    Answer,
    Assignment,
    Concept,
    Item,
    ItemFsrsCard,
    LearningRequest,
    Lesson,
    LessonProgress,
    Misconception,
    Profile,
    Quiz,
    QuizAttempt,
    QuizQuestion,
    SkillMastery,
    StudyTime,
    XpEvent,
)
from ..schemas.family import AssignmentResult
from ..schemas.profile import ActivityEntry, ParentSummary, TimeBucket, TopicProgress
from . import family_service, profile_service, progress_service

# The periods a parent can choose. A year is shown per calendar month, the shorter ones per day.
SUMMARY_PERIODS = (7, 30, 365)
YEAR = 365
_MAX_ACTIVITY = 200

# Below this many answers a perfect week counts as solid only if FSRS mastery agrees.
_MIN_ANSWERS_FOR_ACCURACY = 3
_CONFIDENT_ACCURACY = 0.85
_MOSTLY_ACCURACY = 0.6
_MAX_TOPICS = 12
_MAX_MISCONCEPTIONS = 5
_STATUS_ORDER = {"practice": 0, "mostly": 1, "confident": 2}


def topic_status(answers: int, correct: int, mastery: float | None) -> str:
    """Verbal band for one topic. The week's accuracy leads: right after a review FSRS retrievability is
    ~1 whatever the answer was, so mastery alone would flatter a topic just answered wrongly. Mastery
    only lets a short but flawless run count as solid."""
    accuracy = correct / answers if answers else 0.0
    if accuracy >= _CONFIDENT_ACCURACY and (
        answers >= _MIN_ANSWERS_FOR_ACCURACY or (mastery or 0.0) >= MASTERY_MASTERED_THRESHOLD
    ):
        return "confident"
    if accuracy >= _MOSTLY_ACCURACY:
        return "mostly"
    return "practice"


def _add_months(first_of_month: date, months: int) -> date:
    index = first_of_month.year * 12 + first_of_month.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def period_buckets(days: int, today: date) -> list[date]:
    """The first day of every bucket of the period, oldest first: its days, or for a year the last
    12 calendar months (this one included). The first is where the period starts."""
    if days == YEAR:
        first = _add_months(today.replace(day=1), -11)
        return [_add_months(first, i) for i in range(12)]
    return [today - timedelta(days=days - 1 - i) for i in range(days)]


def _aware(dt: datetime | None) -> datetime | None:
    """SQLite hands datetimes back without a zone; they are stored in UTC."""
    return dt.replace(tzinfo=UTC) if dt is not None and dt.tzinfo is None else dt


async def build_summary(db: AsyncSession, profile: Profile, days: int = 7) -> ParentSummary:
    now = utcnow()
    starts = period_buckets(days, now.date())
    since = datetime.combine(starts[0], time.min, tzinfo=UTC)

    answers = (
        await db.execute(
            select(
                Answer.created_at,
                Answer.is_correct,
                Item.concept_id,
                Answer.detected_misconception_id,
                Answer.attempt_id,
            )
            .join(Item, Item.id == Answer.item_id)
            .where(Answer.profile_id == profile.id, Answer.created_at >= since)
        )
    ).all()

    # The learner's own requests; a task a parent gave counts once the learner opens it (below) —
    # the parent made it, so its creation is no activity of the child's.
    own = family_service.own_request_filter(profile)
    lessons = (
        await db.execute(
            select(func.count(LearningRequest.id)).where(
                LearningRequest.profile_id == profile.id,
                LearningRequest.decision_type == "proceed",
                LearningRequest.status == "ready",
                LearningRequest.created_at >= since,
                own,
            )
        )
    ).scalar_one()
    tasks_opened, task_days = await family_service.assigned_engagement(db, profile, since)
    quizzes_completed = (
        await db.execute(
            select(func.count(QuizAttempt.id)).where(
                QuizAttempt.profile_id == profile.id,
                QuizAttempt.completed_at.is_not(None),
                QuizAttempt.completed_at >= since,
            )
        )
    ).scalar_one()
    due_reviews = (
        await db.execute(
            select(func.count(ItemFsrsCard.id)).where(
                ItemFsrsCard.profile_id == profile.id,
                ItemFsrsCard.due.is_not(None),
                ItemFsrsCard.due <= now,
            )
        )
    ).scalar_one()

    per_concept: dict[int, list[int]] = {}
    misconception_ids: list[int] = []
    active: set = set()
    for created_at, is_correct, concept_id, misc_id, _ in answers:
        active.add(created_at.date())
        tally = per_concept.setdefault(concept_id, [0, 0])
        tally[0] += 1
        tally[1] += 1 if is_correct else 0
        if misc_id is not None and misc_id not in misconception_ids:
            misconception_ids.append(misc_id)
    # Lessons read without answering still count as an active day.
    for (created_at,) in (
        await db.execute(
            select(LearningRequest.created_at).where(
                LearningRequest.profile_id == profile.id,
                LearningRequest.decision_type == "proceed",
                LearningRequest.created_at >= since,
                own,
            )
        )
    ).all():
        active.add(created_at.date())
    active |= task_days

    study = (
        await db.execute(
            select(StudyTime.day, StudyTime.kind, StudyTime.request_id, StudyTime.seconds).where(
                StudyTime.profile_id == profile.id, StudyTime.day >= starts[0]
            )
        )
    ).all()
    study_days = {day for day, _, _, seconds in study if seconds > 0}
    active |= study_days
    by_bucket = {start: TimeBucket(start=start) for start in starts}
    for day, kind, _, seconds in study:
        bucket = by_bucket[day.replace(day=1) if days == YEAR else day]
        field = f"{kind}_seconds"
        setattr(bucket, field, getattr(bucket, field) + seconds)

    topics: list[TopicProgress] = []
    if per_concept:
        rows = (
            await db.execute(
                select(Concept, SkillMastery.mastery)
                .outerjoin(
                    SkillMastery,
                    (SkillMastery.concept_id == Concept.id) & (SkillMastery.profile_id == profile.id),
                )
                .where(Concept.id.in_(per_concept))
            )
        ).all()
        for concept, mastery in rows:
            n, ok = per_concept[concept.id]
            topics.append(
                TopicProgress(
                    concept_id=concept.id,
                    title=concept.name,
                    subject=concept.subject,
                    answers=n,
                    correct=ok,
                    status=topic_status(n, ok, mastery),
                )
            )
        # What needs attention first; within a band, the most practised topics first.
        topics.sort(key=lambda t: (_STATUS_ORDER[t.status], -t.answers, t.title))

    misconceptions: list[str] = []
    if misconception_ids:
        by_id = {
            m.id: m.description
            for m in (
                await db.execute(select(Misconception).where(Misconception.id.in_(misconception_ids)))
            ).scalars()
        }
        for mid in misconception_ids:
            desc = by_id.get(mid)
            if desc and desc not in misconceptions:
                misconceptions.append(desc)

    xp_gained = await db.scalar(
        select(func.coalesce(func.sum(XpEvent.amount), 0)).where(
            XpEvent.profile_id == profile.id, XpEvent.created_at >= since
        )
    )
    topics_mastered = await db.scalar(
        select(func.count(SkillMastery.id)).where(
            SkillMastery.profile_id == profile.id, SkillMastery.mastery >= MASTERY_MASTERED_THRESHOLD
        )
    )

    return ParentSummary(
        days=days,
        since=starts[0],
        active_days=len(active),
        lessons=int(lessons or 0) + tasks_opened,
        quizzes_completed=int(quizzes_completed or 0),
        answers=len(answers),
        correct=sum(1 for a in answers if a[1]),
        due_reviews=int(due_reviews or 0),
        topics=topics[:_MAX_TOPICS],
        misconceptions=misconceptions[:_MAX_MISCONCEPTIONS],
        study_seconds=sum(seconds for _, _, _, seconds in study),
        study_days=len(study_days),
        bucket="month" if days == YEAR else "day",
        time=list(by_bucket.values()),
        activity=await _activity(db, profile, since, study, answers),
        tasks=await family_service.task_stats(db, profile, since, now),
        xp_gained=int(xp_gained or 0),
        topics_mastered=int(topics_mastered or 0),
        progress=await profile_service.build_snapshot(db, profile, now=now),
    )


async def _activity(
    db: AsyncSession, profile: Profile, since: datetime, study: list, answers: list
) -> list[ActivityEntry]:
    """Each lesson / test / review round worked on, per day: from the time counted, a test's
    answers and finishes, and a lesson's opening and last reading (time was not counted before
    this overview showed it, so older work is listed without it)."""
    # (day, kind, lesson or quiz id — None for review rounds) -> entry
    entries: dict[tuple[date, str, int | None], ActivityEntry] = {}

    def entry(day: date, kind: str, content_id: int | None) -> ActivityEntry:
        key = (day, kind, content_id)
        if key not in entries:
            entries[key] = ActivityEntry(day=day, kind=kind)
        return entries[key]

    request_ids = {request_id for _, kind, request_id, _ in study if kind != "review"}
    content_of: dict[str, tuple[int | None, int | None]] = {}
    if request_ids:
        content_of = {
            request_id: (lesson_id, quiz_id)
            for request_id, lesson_id, quiz_id in (
                await db.execute(
                    select(LearningRequest.request_id, LearningRequest.lesson_id, LearningRequest.quiz_id)
                    .where(LearningRequest.request_id.in_(request_ids))
                )
            ).all()
        }
    for day, kind, request_id, seconds in study:
        if kind == "review":
            content_id = None
        else:
            lesson_id, quiz_id = content_of.get(request_id, (None, None))
            content_id = lesson_id if kind == "lesson" else quiz_id
            if content_id is None:
                continue
        e = entry(day, kind, content_id)
        e.seconds = (e.seconds or 0) + seconds

    # Tests: answers per day, and finishes with their result.
    attempt_ids = {attempt_id for *_, attempt_id in answers if attempt_id is not None}
    attempts = {
        a.id: a
        for a in (
            await db.execute(
                select(QuizAttempt).where(
                    QuizAttempt.profile_id == profile.id,
                    or_(QuizAttempt.id.in_(attempt_ids), QuizAttempt.completed_at >= since),
                )
            )
        ).scalars()
    }
    for created_at, is_correct, _, _, attempt_id in answers:
        attempt = attempts.get(attempt_id) if attempt_id is not None else None
        if attempt is None:
            continue
        e = entry(created_at.date(), "quiz", attempt.quiz_id)
        e.answers += 1
        e.correct += 1 if is_correct else 0
    finished = [a for a in attempts.values() if _aware(a.completed_at) and _aware(a.completed_at) >= since]
    if finished:
        correct_by_attempt = dict(
            (
                await db.execute(
                    select(Answer.attempt_id, func.count())
                    .where(Answer.attempt_id.in_([a.id for a in finished]), Answer.is_correct.is_(True))
                    .group_by(Answer.attempt_id)
                )
            ).all()
        )
        totals = dict(
            (
                await db.execute(
                    select(QuizQuestion.quiz_id, func.count())
                    .where(QuizQuestion.quiz_id.in_({a.quiz_id for a in finished}))
                    .group_by(QuizQuestion.quiz_id)
                )
            ).all()
        )
        for a in sorted(finished, key=lambda a: a.id):  # the latest finish of a day wins
            total = totals.get(a.quiz_id, 0)
            entry(_aware(a.completed_at).date(), "quiz", a.quiz_id).result = AssignmentResult(
                correct=min(correct_by_attempt.get(a.id, 0), total), total=total
            )

    # Lessons: the day one was opened and the day it was last read.
    for lesson_id, opened, active in (
        await db.execute(
            select(LessonProgress.lesson_id, LessonProgress.created_at, LessonProgress.last_active_at)
            .where(
                LessonProgress.profile_id == profile.id,
                or_(LessonProgress.created_at >= since, LessonProgress.last_active_at >= since),
            )
        )
    ).all():
        for moment in {_aware(opened), _aware(active)}:
            if moment is not None and moment >= since:
                entry(moment.date(), "lesson", lesson_id)

    lesson_ids = {cid for (_, kind, cid) in entries if kind == "lesson"}
    quiz_ids = {cid for (_, kind, cid) in entries if kind == "quiz"}
    lessons = {
        lesson.id: lesson
        for lesson in (await db.execute(select(Lesson).where(Lesson.id.in_(lesson_ids)))).scalars()
    }
    quizzes = {
        quiz.id: quiz for quiz in (await db.execute(select(Quiz).where(Quiz.id.in_(quiz_ids)))).scalars()
    }
    lesson_progress = await progress_service.lesson_progress_map(db, profile, lesson_ids)
    quiz_progress = await progress_service.quiz_progress_map(db, profile, quiz_ids)
    # Given as a task: by a parent, or prepared from the school's system.
    task_of: dict[tuple[str, int], str] = {}
    for origin, lesson_id, quiz_id in (
        await db.execute(
            select(Assignment.origin, LearningRequest.lesson_id, LearningRequest.quiz_id)
            .join(LearningRequest, LearningRequest.request_id == Assignment.request_id)
            .where(Assignment.profile_id == profile.id)
        )
    ).all():
        who = origin if origin in ("homework", "exam", "mark") else "parent"
        if lesson_id is not None:
            task_of[("lesson", lesson_id)] = who
        if quiz_id is not None:
            task_of[("quiz", quiz_id)] = who

    for (_, kind, content_id), e in entries.items():
        if kind == "lesson" and content_id in lessons:
            e.title, e.subject = lessons[content_id].topic, lessons[content_id].subject
            e.progress = lesson_progress.get(content_id)
        elif kind == "quiz" and content_id in quizzes:
            e.title, e.subject = quizzes[content_id].title, quizzes[content_id].subject
            e.progress = quiz_progress.get(content_id)
        if content_id is not None:
            e.task = task_of.get((kind, content_id))
    out = sorted(entries.values(), key=lambda e: (-e.day.toordinal(), -(e.seconds or 0), e.title or ""))
    return out[:_MAX_ACTIVITY]

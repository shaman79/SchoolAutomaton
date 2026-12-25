"""Profile + settings I/O schemas. Resume code is shown ONCE on create (SPEC §4 #1)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .common import AppModel, StrictModel
from .enums import SCHOOL_YEAR_MAX, SCHOOL_YEAR_MIN, AgeBand, DailyGoal, normalize_school_year
from .family import AssignmentOut, AssignmentResult
from .gamification import GamificationSnapshot
from .progress import SessionProgress

# Size caps on learner-chosen settings (they are stored, echoed back and fed to every view; an
# unbounded string or number here broke other endpoints). Column sizes: models/profile.py.
_SHORT = 20  # theme / font names
_LOCALE = 12  # BCP-47 tags we use: 'en', 'cs-CZ', 'en-GB'


class CreateProfileIn(StrictModel):
    locale: str = Field(default="en", max_length=_LOCALE)
    # BCP-47 region setting (en-US/en-GB/cs-CZ)
    education_locale: str | None = Field(default=None, max_length=_LOCALE)
    school_year: int | None = None  # the learner's class (exact school year); None = not set
    age_band: AgeBand = AgeBand.UNKNOWN
    display_name: str | None = Field(default=None, max_length=40)

    @field_validator("school_year", mode="before")
    @classmethod
    def _norm_school_year(cls, v: object) -> int | None:
        return normalize_school_year(v)


class ResumeIn(StrictModel):
    resume_code: str = Field(max_length=64)


class ProfileSettingsPublic(AppModel):
    theme: str = "default"
    font: str = "lexend"
    font_scale: float = 1.0
    reduced_motion: bool = False
    sound: bool = True
    locale: str = "en"
    education_locale: str | None = None  # BCP-47 (en-US/en-GB/cs-CZ); drives generated content
    school_year: int | None = None  # the learner's class (exact school year); None = not set
    daily_goal: DailyGoal = DailyGoal.REGULAR
    interleave_strength: float = 0.30
    rest_days_per_week: int = 0
    desired_retention: float = 0.90


class ProfileSettingsUpdate(StrictModel):
    theme: str | None = Field(default=None, max_length=_SHORT)
    font: str | None = Field(default=None, max_length=_SHORT)
    font_scale: float | None = Field(default=None, ge=0.5, le=3.0)
    reduced_motion: bool | None = None
    sound: bool | None = None
    locale: str | None = Field(default=None, max_length=_LOCALE)
    education_locale: str | None = Field(default=None, max_length=_LOCALE)
    # Explicit null clears the class setting (unlike the other fields, where null means "unchanged").
    school_year: int | None = None
    daily_goal: DailyGoal | None = None
    interleave_strength: float | None = Field(default=None, ge=0.0, le=1.0)
    rest_days_per_week: int | None = Field(default=None, ge=0, le=7)
    desired_retention: float | None = Field(default=None, ge=0.80, le=0.97)
    display_name: str | None = Field(default=None, max_length=40)

    @field_validator("school_year", mode="before")
    @classmethod
    def _strict_school_year(cls, v: object) -> int | None:
        # Unlike the lenient request/classifier paths, a bad value here must be a 422 — coercing it
        # to None would silently CLEAR the learner's stored class.
        if v is None:
            return None
        year = normalize_school_year(v)
        if year is None:
            raise ValueError(
                f"school_year must be a whole number {SCHOOL_YEAR_MIN}-{SCHOOL_YEAR_MAX} or null"
            )
        return year


class ProfilePublic(AppModel):
    id: int
    display_name: str | None = None
    total_xp: int = 0
    level: int = 1
    age_band: AgeBand = AgeBand.UNKNOWN
    primary_language: str = "en"
    created_at: datetime | None = None


class ProfileEnvelope(AppModel):
    profile: ProfilePublic
    settings: ProfileSettingsPublic
    gamification: GamificationSnapshot


class ProfileCreateOut(AppModel):
    """Create response — the ONLY time the raw resume_code is returned."""

    resume_code: str
    profile: ProfilePublic
    settings: ProfileSettingsPublic


class LearningSessionSummary(AppModel):
    """One past (or in-progress) learning session for the 'My lessons' history list."""

    request_id: str
    mode: str  # study|test
    status: str  # queued|generating|ready|error
    lesson_id: int | None = None
    quiz_id: int | None = None
    title: str | None = None  # lesson topic or quiz title
    subject: str | None = None
    created_at: datetime | None = None
    attempted: bool = False  # quiz only: a finished, graded attempt exists (so "Review" has content)
    progress: SessionProgress | None = None  # None = this learner hasn't opened it yet
    assigned: bool = False  # a task a parent gave (history only)


class TopicProgress(AppModel):
    """One concept the learner practised in the window, judged in words rather than a percentage."""

    concept_id: int
    title: str
    subject: str
    answers: int
    correct: int
    # confident = solid (mastered, or reliably right); mostly = on the way; practice = worth another go.
    status: str  # confident|mostly|practice


StudyKind = Literal["lesson", "quiz", "review"]

# A device sends what it counted at least every minute or so; more at once is not a real increment.
MAX_STUDY_SECONDS_PER_CALL = 120


class StudyTimeIn(StrictModel):
    """Seconds just spent actively in a lesson or test (its request id) or in a review round."""

    kind: StudyKind
    request_id: str | None = Field(default=None, min_length=1, max_length=36)
    seconds: int = Field(ge=1, le=MAX_STUDY_SECONDS_PER_CALL)

    @model_validator(mode="after")
    def _request_matches_kind(self) -> StudyTimeIn:
        if (self.kind == "review") != (self.request_id is None):
            raise ValueError("a lesson or test needs its request_id; a review round has none")
        return self


class TimeBucket(AppModel):
    """Time spent in one day (or month, in the year view) — ``start`` is its first day."""

    start: date
    lesson_seconds: int = 0
    quiz_seconds: int = 0
    review_seconds: int = 0


class ActivityEntry(AppModel):
    """One lesson / test / review round on one day — the overview's drill-down."""

    day: date
    kind: StudyKind
    title: str | None = None  # None for a review round
    subject: str | None = None
    seconds: int | None = None  # None: worked on, but no time was counted (before time was kept)
    answers: int = 0  # a test's answers that day
    correct: int = 0
    result: AssignmentResult | None = None  # a test finished that day
    progress: SessionProgress | None = None  # where the learner is in it now
    task: Literal["parent", "homework", "exam", "mark"] | None = None  # given as a task, and by whom


class TaskStats(AppModel):
    """Tasks (§4 #15) for the overview. ``given``/``done``: given in the period, and how many of
    those are done; ``open``: not done now; ``overdue``: homework open and past its due day."""

    given: int = 0
    done: int = 0
    open: int = 0
    overdue: list[AssignmentOut] = Field(default_factory=list)


class ParentSummary(AppModel):
    """A calm, parent-facing overview of the last ``days`` days (GET /profiles/me/summary). The
    window is whole UTC days from ``since`` to today; ``days`` = 365 is the last 12 calendar months
    (this one included), shown per month."""

    days: int
    since: date
    active_days: int
    lessons: int
    quizzes_completed: int
    answers: int
    correct: int
    due_reviews: int
    topics: list[TopicProgress] = Field(default_factory=list)
    misconceptions: list[str] = Field(default_factory=list)  # wrong ideas met this week (deduped)
    study_seconds: int = 0
    study_days: int = 0  # days with time counted (time was not kept before this overview showed it)
    bucket: Literal["day", "month"] = "day"
    time: list[TimeBucket] = Field(default_factory=list)  # every day (month) of the window, oldest first
    activity: list[ActivityEntry] = Field(default_factory=list)  # newest day first
    tasks: TaskStats = Field(default_factory=TaskStats)
    xp_gained: int = 0
    topics_mastered: int = 0  # all time
    progress: GamificationSnapshot  # level, streak and badges as they are now

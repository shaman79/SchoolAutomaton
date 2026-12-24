"""Parent code + tasks (assignments) I/O schemas — see models/family.py."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import EmailStr, Field, field_validator

from .common import AppModel, StrictModel
from .enums import Mode
from .intent import Decision
from .progress import SessionProgress


class ParentCodeOut(AppModel):
    """The learner's parent code, for their own device to show (and share) again."""

    code: str
    created_at: datetime | None = None
    last_used_at: datetime | None = None  # when a parent last opened the overview with it


class ParentChildOut(AppModel):
    """What a parent's device needs to know about the learner it follows (no identity — the name
    the parent gives the child stays on the parent's device)."""

    school_year: int | None = None
    education_locale: str | None = None


# A task's state, as the learner and the parent see it:
#   preparing — being generated; ready — waiting, not opened yet; started — opened, not finished;
#   done — read to the end / test finished; failed — couldn't be prepared (starting it retries).
AssignmentStatus = Literal["preparing", "ready", "started", "done", "failed"]


class AssignmentResult(AppModel):
    """A finished test's result: correct answers out of the questions."""

    correct: int
    total: int


class AssignmentOut(AppModel):
    id: int
    request_id: str
    mode: str  # study|test
    title: str
    subject: str | None = None
    created_at: datetime | None = None
    status: AssignmentStatus
    # A study task's lesson once it is prepared: the learner can mark it finished (PUT
    # /lessons/{id}/finished). A test has none — it is done by finishing it.
    lesson_id: int | None = None
    progress: SessionProgress | None = None  # the learner's position once opened
    result: AssignmentResult | None = None  # test, once finished
    # Prepared from the school's system (Bakaláři / Edookit); None = the parent gave it.
    origin: Literal["homework", "exam", "mark"] | None = None
    due_on: date | None = None  # homework: the day it is due; exam: its day


class AssignIn(StrictModel):
    """A parent gives a task: what to learn (free text — sanitized like a learner's prompt) and
    whether it should be a lesson or a test."""

    prompt: str = Field(min_length=1)
    mode: Mode
    # The school assignment this prepares (its ``key`` from GET /parent/bakalari): the task then carries
    # where it came from, and the item counts as done. The text is still the parent's, sanitized.
    bakalari_item: str | None = Field(default=None, pattern=r"^(homework|exam|mark):[0-9a-f]{64}$")


class AssignOut(AppModel):
    """The sanitizer's decision on the parent's text; ``assignment`` is set when it went ahead."""

    decision: Decision
    assignment: AssignmentOut | None = None


class ParentMailIn(StrictModel):
    """A parent asks for emails about the learner they follow (POST /parent/mail): a confirmation
    link goes to the address first. ``language`` and ``time_zone`` come from the parent's device."""

    address: EmailStr
    language: Literal["cs", "en"]
    time_zone: str = Field(min_length=1, max_length=64)
    weekly: bool = True
    evening: bool = False

    @field_validator("time_zone")
    @classmethod
    def _known_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("unknown time zone") from exc
        return value


class ParentMailChange(StrictModel):
    weekly: bool
    evening: bool


class ParentMailOut(AppModel):
    id: int
    address: str
    confirmed: bool  # false: the confirmation link hasn't been opened yet, nothing else is sent
    weekly: bool
    evening: bool


class MailLinkIn(StrictModel):
    """The id and token from a link in an email (confirm / stop the emails)."""

    id: int
    token: str = Field(min_length=1, max_length=100)

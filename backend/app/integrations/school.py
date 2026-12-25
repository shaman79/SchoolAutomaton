"""What the school systems a parent can connect have in common (``bakalari``, ``edookit``): what is
read from them, how a teacher's text is cleaned, which marks are weak, and what can go wrong.

Everything read is untrusted: it reaches a model only through the sanitizer (SPEC §3)."""

from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Any

# A school's whole homework/marks answer is a few hundred kB at most; anything far larger is not it.
MAX_RESPONSE_BYTES = 3_000_000


class SchoolError(Exception):
    """Base class: something about talking to the school's system didn't work."""


class SchoolBadAddress(SchoolError):
    """Not a usable school address (not https, not a public host, malformed)."""


class SchoolAuthFailed(SchoolError):
    """Wrong username/password — or the stored sign-in is no longer accepted (sign in again)."""


class SchoolExtraStep(SchoolAuthFailed):
    """The sign-in wants more than a name and a password (a second factor, a CAPTCHA)."""


class SchoolUnavailable(SchoolError):
    """The school's server can't be reached, or answered something unexpected. Trying later may work."""


class SchoolPartOff(SchoolUnavailable):
    """The school doesn't use this part of its system (no such page, or not for this account)."""


@dataclass(frozen=True)
class Homework:
    id: str
    subject: str
    content: str  # cleaned teacher text (untrusted)
    set_on: date | None
    due_on: date | None
    done: bool  # done / finished / closed — nothing left to prepare for
    kind: str = "homework"  # homework | exam (a test the school announced; ``due_on`` is its day)
    class_year: int | None = None  # the year of the class it was given to, when the system says


@dataclass(frozen=True)
class Mark:
    id: str
    subject: str
    caption: str  # the topic the teacher wrote (untrusted), e.g. "Zlomky – sčítání"
    theme: str
    type_note: str  # e.g. "písemná práce"
    text: str  # e.g. "3-", "82" (points)
    marked_on: date | None
    is_points: bool
    max_points: float | None
    class_year: int | None = None  # as in ``Homework``


# --------------------------------------------------------------------------- the teacher's text
_TAG = re.compile(r"<[^>]{0,500}>")
_URL = re.compile(r"(?i)\b(?:https?://|www\.)\S+")
_SPACE = re.compile(r"[ \t\r\f\v]+")
_BLANK_LINES = re.compile(r"\n\s*\n+")


def clean_text(value: Any, limit: int = 1500) -> str:
    """Teacher-written text as plain text: entities decoded, tags and links dropped (a link says
    nothing about the topic), whitespace tidied, control characters removed, length capped."""
    if not isinstance(value, str):
        return ""
    text = html.unescape(value)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</li>", "\n", text)
    text = _TAG.sub(" ", text)
    text = _URL.sub(" ", text)
    text = "".join(
        ch for ch in text if ch == "\n" or unicodedata.category(ch)[0] != "C"
    )
    text = "\n".join(_SPACE.sub(" ", line).strip() for line in text.split("\n"))
    text = _BLANK_LINES.sub("\n", text).strip()
    return text[:limit].strip()


def number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        m = re.search(r"-?\d+(?:[.,]\d+)?", value)
        if m:
            return float(m.group(0).replace(",", "."))
    return None


def is_weak(mark: Mark) -> bool:
    """A mark worth practising after: 3 or worse on the 1–5 scale (with or without +/−), or under
    75 % of the points (roughly where a 3 begins). Anything else — N, A, X, ?, a percentage, a mark
    that can't be read — is not."""
    if mark.is_points:
        got = number(mark.text)
        if got is None or not mark.max_points:
            return False
        return got / mark.max_points < 0.75
    m = re.fullmatch(r"\s*([1-5])\s*[-+]?\s*", mark.text)
    return bool(m) and int(m.group(1)) >= 3

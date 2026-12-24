"""The school's system (Bakaláři or Edookit), connected from a parent's device — see models/bakalari.py."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import Field, SecretStr

from .common import AppModel, StrictModel
from .enums import Mode

SchoolSystem = Literal["bakalari", "edookit"]


class BakalariConnectIn(StrictModel):
    """Sign in once. The password is used for that one sign-in and never stored."""

    system: SchoolSystem = "bakalari"
    school_url: str = Field(min_length=3, max_length=300)
    username: str = Field(min_length=1, max_length=120)
    password: SecretStr = Field(min_length=1, max_length=200)


# ok — syncing normally; login_needed — the school no longer accepts the sign-in (sign in again);
# unreachable — the last sync couldn't reach the school (it tries again by itself).
BakalariState = Literal["ok", "login_needed", "unreachable"]


# Why an item isn't a task (yet):
#   next — the next read prepares it by itself; full — the learner has many open tasks, so nothing is
#   added by itself; budget — the day's AI budget is used up; vague — too little to go on, so it isn't
#   prepared by itself; unsuitable — it doesn't look like something to learn; done — ticked off in
#   the school's system; other_class — not surely for the learner's class (an Edookit account of a parent
#   shows all their children's homework together). All but "budget" can be prepared by hand.
BakalariHold = Literal["next", "full", "budget", "vague", "unsuitable", "done", "other_class"]


class BakalariWaitingOut(AppModel):
    """Homework or an exam still ahead, or a recent weak mark, that isn't a task — for the parent to see
    and prepare by hand. Its text comes from the last read, kept in memory only (never stored)."""

    key: str  # opaque; handed back when the parent prepares it (AssignIn.bakalari_item)
    kind: Literal["homework", "exam", "mark"]
    subject: str  # the school's subject name
    text: str  # what the teacher wrote (plain text)
    mode: Mode  # the kind of task it would become
    due_on: date | None = None  # homework: the day it is due; exam: its day
    hold: BakalariHold


class BakalariStatusOut(AppModel):
    connected: bool
    system: SchoolSystem | None = None
    school: str | None = None  # the host, e.g. "bakalari.zs-example.cz" or "zs-example.edookit.net"
    school_url: str | None = None  # its full address (to sign in again)
    state: BakalariState | None = None
    syncing: bool = False
    last_ok_at: datetime | None = None  # when homework and marks were last read
    prepared: int = 0  # tasks prepared from it in the last 30 days
    # What was read but isn't a task, soonest due first. None: not known — nothing was read since
    # the server started (read it now to find out).
    waiting: list[BakalariWaitingOut] | None = None


class BakalariSchoolOut(AppModel):
    name: str
    town: str
    url: str

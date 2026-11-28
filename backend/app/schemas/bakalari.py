"""The school's Bakaláři, connected from a parent's device — see models/bakalari.py."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, SecretStr

from .common import AppModel, StrictModel


class BakalariConnectIn(StrictModel):
    """Sign in once. The password is used for that one sign-in and never stored."""

    school_url: str = Field(min_length=3, max_length=300)
    username: str = Field(min_length=1, max_length=120)
    password: SecretStr = Field(min_length=1, max_length=200)


# ok — syncing normally; login_needed — the school no longer accepts the sign-in (sign in again);
# unreachable — the last sync couldn't reach the school (it tries again by itself).
BakalariState = Literal["ok", "login_needed", "unreachable"]


class BakalariStatusOut(AppModel):
    connected: bool
    school: str | None = None  # the school's Bakaláři host, e.g. "bakalari.zs-example.cz"
    school_url: str | None = None  # its full address (to sign in again)
    state: BakalariState | None = None
    syncing: bool = False
    last_ok_at: datetime | None = None  # when homework and marks were last read
    # The last 30 days: tasks prepared from Bakaláři, and items left out because there was too
    # little to go on ("PS str. 42") or they weren't suitable.
    prepared: int = 0
    skipped: int = 0


class BakalariSchoolOut(AppModel):
    name: str
    town: str
    url: str

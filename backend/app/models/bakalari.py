"""A learner's school system — Bakaláři, or Edookit (``system``) — connected by a parent: new homework
becomes a lesson task, a weak mark a practice-test task (services/bakalari_service.py). Named after
the first one supported.

Kept: the school's address and an encrypted sign-in (a refresh token, or Plus4U's cookies) — never the
username or password, the pupil's name, or the text of any homework or mark. What was already looked at
is remembered by an opaque hash of the item's id there, so nothing is prepared twice."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..db.base import Base, utcnow


class BakalariLink(Base):
    __tablename__ = "bakalari_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # One per learner: connecting again replaces it.
    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id"), unique=True, index=True)
    system: Mapped[str] = mapped_column(String(12), default="bakalari")  # bakalari | edookit
    school_url: Mapped[str] = mapped_column(String(320))
    # Fernet copy of the latest sign-in to continue from (each refresh hands out a new one).
    token_encrypted: Mapped[str] = mapped_column(Text)
    # ok | login_needed (the school no longer accepts the sign-in: the parent signs in again)
    status: Mapped[str] = mapped_column(String(16), default="ok")
    # Why the last sync didn't get through (unreachable), cleared by the next one that does.
    last_error: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_ok_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BakalariItem(Base):
    """A homework or mark that was looked at: made into a task, or skipped (too vague to prepare, or
    not suitable). Deferred items (the day's budget, the open-task limit) and those that name no topic
    aren't recorded — the next sync looks at them again."""

    __tablename__ = "bakalari_items"
    __table_args__ = (UniqueConstraint("profile_id", "kind", "external_hash"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id"), index=True)
    kind: Mapped[str] = mapped_column(String(8))  # homework | exam | mark
    external_hash: Mapped[str] = mapped_column(String(64))  # sha256 of the item's id
    subject: Mapped[str] = mapped_column(String(80), default="")  # the school's subject name
    occurred_on: Mapped[date | None] = mapped_column(Date, nullable=True)  # due day / marked day
    outcome: Mapped[str] = mapped_column(String(8))  # task | skipped
    reason: Mapped[str | None] = mapped_column(String(16), nullable=True)  # why skipped
    request_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

"""A parent following a learner from their own device: the view-only parent code, and the tasks a
parent gives (lessons/tests that wait on the learner's home screen).

The parent code is a separate credential from the learner's resume code. It opens the learner's
overview and lets the parent give tasks — it can't be used to learn as the child, answer, or change
their settings. Like the resume code it is looked up by sha256 hash; a Fernet copy lets the
learner's OWN device (resume code) show it again, e.g. for a second parent."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import JSON, Boolean, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..db.base import Base, utcnow


class ParentLink(Base):
    __tablename__ = "parent_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # One code per learner: "make a new code" replaces it (the old one stops working at once).
    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id"), unique=True, index=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    code_encrypted: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # When a parent last opened the overview with it (shown to the learner; coarse, see services).
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Assignment(Base):
    """A lesson/test a parent gave the learner. The content is an ordinary learning request owned by
    the learner (sanitized + generated exactly like their own prompt); this row marks it as a task.
    Its state (preparing / ready / started / done) is read from the request and the learner's own
    progress rows, never stored twice."""

    __tablename__ = "assignments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id"), index=True)
    request_id: Mapped[str] = mapped_column(String(36), unique=True, index=True)
    mode: Mapped[str] = mapped_column(String(8))  # study|test
    # The classifier's sanitized topic (never the parent's raw text) — shown until the content's own
    # title exists.
    title: Mapped[str] = mapped_column(String(160), default="")
    subject: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    # The parent took it back: gone from the learner's home screen and the parent's list.
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Where it came from when not typed by the parent: "homework" / "exam" / "mark" from the school's
    # system (models/bakalari.py). None = the parent gave it.
    origin: Mapped[str | None] = mapped_column(String(12), nullable=True)
    # Homework: the day it is due; an exam: its day (shown with the task).
    due_on: Mapped[date | None] = mapped_column(Date, nullable=True)


class ParentMail(Base):
    """An email address a parent gave for a learner they follow (services/parent_mail_service.py):
    a weekly overview, an evening note, a message when the school's system needs signing in again. Nothing is
    sent before the address is confirmed by the link mailed to it. It belongs to the learner's parent
    code: a new code or "stop sharing" deletes it. No name of the child is kept — emails say the class."""

    __tablename__ = "parent_mails"
    __table_args__ = (UniqueConstraint("profile_id", "address"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id"), index=True)
    address: Mapped[str] = mapped_column(String(254))
    language: Mapped[str] = mapped_column(String(5))  # cs|en: the parent's screen when they added it
    time_zone: Mapped[str] = mapped_column(String(64))  # IANA, from the parent's device: when 18:00 is
    weekly: Mapped[bool] = mapped_column(Boolean, default=True)
    evening: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    confirm_sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The parent's local day the last weekly overview went out / the evening news was last looked at.
    weekly_sent_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    evening_checked_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    # What an evening note already told ("done 12", "new 15", "failed 9"); None until the first look,
    # which only notes what is there (no note about tasks from before the parent asked for it).
    evening_told: Mapped[list | None] = mapped_column(JSON, nullable=True)

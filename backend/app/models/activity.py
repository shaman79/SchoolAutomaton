"""Time a learner actively spent learning, for the parent overview (SPEC §4 #15)."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..db.base import Base, utcnow


class StudyTime(Base):
    """Seconds spent per UTC day in one lesson / test, or in review rounds. The learner's device
    counts while the screen is visible and in use and sends small increments
    (``POST /profiles/me/study-time``); they are summed here, never stored one by one."""

    __tablename__ = "study_time"
    __table_args__ = (UniqueConstraint("profile_id", "day", "kind", "request_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("profiles.id"), index=True)
    day: Mapped[date] = mapped_column(Date)
    kind: Mapped[str] = mapped_column(String(8))  # lesson | quiz | review
    # The lesson's / test's request id; "" for review rounds (a NULL would defeat the unique key).
    request_id: Mapped[str] = mapped_column(String(36), default="")
    seconds: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

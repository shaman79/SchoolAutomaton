"""Time spent learning (POST /profiles/me/study-time) and the parent overview built on it: time per day
(per month in the year view), each lesson / test worked on per day, tasks past their due day."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import update

from app.db.base import utcnow
from app.db.session import SessionLocal
from app.models import Answer, Assignment, QuizAttempt, StudyTime

from .test_progress_resume import _new_profile, _seed_lesson, _seed_quiz

API = "/api/v1"


async def _record(client, headers, **body):
    return await client.post(f"{API}/profiles/me/study-time", headers=headers, json=body)


async def _summary(client, headers, days=7):
    r = await client.get(f"{API}/profiles/me/summary?days={days}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


async def _take_quiz(client, headers, request_id, quiz_id, answers):
    session = {**headers, "X-Learning-Session": request_id}
    attempt = (await client.post(f"{API}/quizzes/{quiz_id}/attempts", headers=session, json={})).json()
    for item_id, value in answers:
        r = await client.post(f"{API}/answers", headers=session, json={
            "item_id": item_id, "attempt_id": attempt["attempt_id"], "submitted_value": value,
        })
        assert r.status_code == 200, r.text
    r = await client.post(f"{API}/attempts/{attempt['attempt_id']}/complete", headers=session)
    assert r.status_code == 200, r.text
    return attempt["attempt_id"]


@pytest.mark.asyncio
async def test_time_counts_only_for_what_the_learner_opened(client):
    headers, pid = await _new_profile(client)
    lesson_id, _ = await _seed_lesson("time-lesson", pid)
    quiz_id, _ = await _seed_quiz("time-quiz", pid)
    # Not opened yet: no time can be put on it.
    assert (await _record(client, headers, kind="lesson", request_id="time-lesson", seconds=30)).status_code == 404
    assert (await _record(client, headers, kind="quiz", request_id="time-quiz", seconds=30)).status_code == 404

    await client.put(f"{API}/lessons/{lesson_id}/progress",
                     headers={**headers, "X-Learning-Session": "time-lesson"}, json={"revealed_up_to": 0})
    await client.post(f"{API}/quizzes/{quiz_id}/attempts",
                      headers={**headers, "X-Learning-Session": "time-quiz"}, json={})
    for _ in range(2):
        assert (await _record(client, headers, kind="lesson", request_id="time-lesson", seconds=60)).status_code == 204
    assert (await _record(client, headers, kind="quiz", request_id="time-quiz", seconds=45)).status_code == 204
    assert (await _record(client, headers, kind="review", seconds=30)).status_code == 204
    # The kind must be what the request is; another learner can't put time on this one's lesson.
    assert (await _record(client, headers, kind="quiz", request_id="time-lesson", seconds=30)).status_code == 404
    other, _ = await _new_profile(client)
    assert (await _record(client, other, kind="lesson", request_id="time-lesson", seconds=30)).status_code == 404

    s = await _summary(client, headers)
    assert s["study_seconds"] == 195 and s["study_days"] == 1 and s["active_days"] == 1
    today = s["time"][-1]
    assert today["start"] == utcnow().date().isoformat()
    assert (today["lesson_seconds"], today["quiz_seconds"], today["review_seconds"]) == (120, 45, 30)
    assert {(e["kind"], e["title"]): e["seconds"] for e in s["activity"]} == {
        ("lesson", "Lesson time-lesson"): 120,
        ("quiz", "Quiz time-quiz"): 45,
        ("review", None): 30,
    }
    assert (await _summary(client, other))["study_seconds"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {"kind": "review", "seconds": 0},
        {"kind": "review", "seconds": 121},
        {"kind": "review", "request_id": "time-lesson", "seconds": 10},
        {"kind": "lesson", "seconds": 10},
        {"kind": "video", "seconds": 10},
    ],
)
async def test_study_time_rejects_what_no_device_sends(client, body):
    headers, _ = await _new_profile(client)
    assert (await client.post(f"{API}/profiles/me/study-time", headers=headers, json=body)).status_code == 422
    assert (await client.post(f"{API}/profiles/me/study-time", json={"kind": "review", "seconds": 5})).status_code == 401


@pytest.mark.asyncio
async def test_a_day_never_holds_more_than_a_day(client):
    headers, pid = await _new_profile(client)
    async with SessionLocal() as db:
        db.add(StudyTime(profile_id=pid, day=utcnow().date(), kind="review", request_id="", seconds=86_390))
        await db.commit()
    assert (await _record(client, headers, kind="review", seconds=60)).status_code == 204
    assert (await _summary(client, headers))["study_seconds"] == 86_400


@pytest.mark.asyncio
async def test_the_overview_per_day_and_per_month(client):
    headers, pid = await _new_profile(client)
    quiz_id, (i1, i2, i3) = await _seed_quiz("old-quiz", pid)
    attempt_id = await _take_quiz(client, headers, "old-quiz", quiz_id, [(i1, "a"), (i2, "b"), (i3, "a")])
    # Taken 40 days ago.
    back = timedelta(days=40)
    async with SessionLocal() as db:
        attempt = await db.get(QuizAttempt, attempt_id)
        attempt.started_at -= back
        attempt.completed_at -= back
        await db.execute(update(Answer).where(Answer.attempt_id == attempt_id).values(created_at=utcnow() - back))
        await db.commit()
    today = utcnow().date()

    week = await _summary(client, headers, 7)
    assert week["bucket"] == "day" and week["since"] == (today - timedelta(days=6)).isoformat()
    assert [b["start"] for b in week["time"]] == [(today - timedelta(days=6 - i)).isoformat() for i in range(7)]
    assert week["activity"] == [] and week["answers"] == 0

    year = await _summary(client, headers, 365)
    assert year["bucket"] == "month" and len(year["time"]) == 12
    assert year["time"][-1]["start"] == today.replace(day=1).isoformat()
    assert year["since"] == year["time"][0]["start"] and year["since"].endswith("-01")
    [entry] = year["activity"]
    assert entry["day"] == (today - back).isoformat() and entry["kind"] == "quiz"
    assert (entry["answers"], entry["correct"]) == (3, 2)
    assert entry["result"] == {"correct": 2, "total": 3}
    assert entry["seconds"] is None  # taken before any time was counted
    assert entry["progress"]["completed"] is True and entry["task"] is None
    assert year["xp_gained"] > 0 and year["progress"]["total_xp"] == year["xp_gained"]

    assert (await client.get(f"{API}/profiles/me/summary?days=14", headers=headers)).status_code == 422


@pytest.mark.asyncio
async def test_tasks_past_their_due_day(client):
    headers, pid = await _new_profile(client)
    yesterday = utcnow().date() - timedelta(days=1)
    late_id, _ = await _seed_quiz("late", pid)
    done_id, (d1, d2, d3) = await _seed_quiz("done-late", pid)
    await _seed_quiz("no-due", pid)
    async with SessionLocal() as db:
        db.add_all([
            Assignment(profile_id=pid, request_id="late", mode="test", title="Late", origin="homework",
                       due_on=yesterday),
            Assignment(profile_id=pid, request_id="done-late", mode="test", title="Done", origin="homework",
                       due_on=yesterday),
            Assignment(profile_id=pid, request_id="no-due", mode="test", title="Whenever"),
            Assignment(profile_id=pid, request_id="later", mode="test", title="Due tomorrow", origin="homework",
                       due_on=utcnow().date() + timedelta(days=2)),
            # Over, not late: there is nothing left to hand in.
            Assignment(profile_id=pid, request_id="exam-over", mode="test", title="School test", origin="exam",
                       due_on=yesterday),
        ])
        await db.commit()
    await _take_quiz(client, headers, "done-late", done_id, [(d1, "a"), (d2, "a"), (d3, "a")])

    tasks = (await _summary(client, headers))["tasks"]
    assert (tasks["given"], tasks["done"], tasks["open"]) == (5, 1, 4)
    assert [(a["title"], a["due_on"]) for a in tasks["overdue"]] == [("Quiz late", yesterday.isoformat())]

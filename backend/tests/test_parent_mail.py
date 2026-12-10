"""Emails to parents about a learner they follow (services/parent_mail_service.py): an address gets
nothing before its confirmation link is opened; then a weekly overview on Sunday evening and, when
asked for, an evening note on days with news — at 18:00 in the parent's own time zone, each once.
Every email can stop them all; a new parent code or "stop sharing" stops them too."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import update

from app.core.config import settings
from app.db.session import SessionLocal
from app.models import Assignment, LearningRequest
from app.services import parent_mail_service
from app.services.mail_service import MailError

from .test_parent_access import (  # noqa: F401 — sanitizer, generations: fixtures
    _attach_lesson,
    _attach_quiz,
    _give,
    _parent,
    _parent_code,
    generations,
    sanitizer,
)
from .test_progress_resume import _new_profile

API = "/api/v1"
ADDRESS = "rodic@example.cz"
PRAGUE = "Europe/Prague"


@pytest.fixture
def outbox(monkeypatch) -> list:
    """Mail is set up; collects (to, Mail) instead of sending."""
    sent: list = []

    async def fake_send(to, mail):
        sent.append((to, mail))

    monkeypatch.setattr(parent_mail_service, "send_mail", fake_send)
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.cz")
    monkeypatch.setattr(settings, "smtp_from", "app@example.cz")
    monkeypatch.setattr(settings, "public_url", "https://edumaton.example")
    return sent


def _at(day: date, hour: int, minute: int = 30, zone: str = PRAGUE) -> datetime:
    """That local time, as the UTC time the sending round runs at."""
    return datetime.combine(day, time(hour, minute), tzinfo=ZoneInfo(zone)).astimezone(UTC)


def _next_sunday() -> date:
    today = datetime.now(UTC).date()
    return today + timedelta(days=(6 - today.weekday()) % 7)


def _link(url: str) -> dict:
    """The id and token a link in an email carries in its fragment, as the page posts them."""
    fields = parse_qs(urlsplit(url).fragment)
    return {"id": int(fields["m"][0]), "token": fields["t"][0]}


async def _follow(client, **choices) -> tuple[dict, str, dict]:
    """A learner, a parent following them, and the parent's address added (not confirmed)."""
    child, _ = await _new_profile(client)
    code = await _parent_code(client, child)
    r = await client.post(f"{API}/parent/mail", headers=_parent(code),
                          json={"address": ADDRESS, "language": "cs", "time_zone": PRAGUE, **choices})
    assert r.status_code == 200, r.text
    return child, code, r.json()


async def _confirmed(client, outbox, **choices) -> tuple[dict, str]:
    child, code, _ = await _follow(client, **choices)
    (_, mail), = outbox
    assert (await client.post(f"{API}/mail/confirm", json=_link(mail.button[1]))).status_code == 204
    outbox.clear()
    return child, code


@pytest.mark.asyncio
async def test_nothing_is_sent_before_the_link_in_the_confirmation_is_opened(client, outbox):
    _, code, added = await _follow(client, evening=True)
    assert added == {"id": added["id"], "address": ADDRESS, "confirmed": False, "weekly": True, "evening": True}
    ((to, mail),) = outbox
    assert to == ADDRESS and mail.language == "cs" and mail.heading == "Potvrďte svůj e-mail"
    assert mail.button[1].startswith("https://edumaton.example/mail/confirm#")
    outbox.clear()

    sunday = _next_sunday()
    await parent_mail_service.send_due(_at(sunday, 18))
    assert outbox == []

    link = _link(mail.button[1])
    wrong = {**link, "token": "0" * 64}
    assert (await client.post(f"{API}/mail/confirm", json=wrong)).status_code == 404
    assert (await client.post(f"{API}/mail/confirm", json=link)).status_code == 204
    assert (await client.get(f"{API}/parent/mail", headers=_parent(code))).json()[0]["confirmed"] is True
    await parent_mail_service.send_due(_at(sunday, 18))
    assert [mail.heading for _, mail in outbox] == ["Přehled týdne"]


@pytest.mark.asyncio
async def test_the_weekly_overview_comes_once_on_sunday_evening_in_the_parents_time_zone(client, outbox):
    child, code = await _confirmed(client, outbox)
    r = await client.patch(f"{API}/profiles/me/settings", headers=child,
                           json={"school_year": 4, "education_locale": "cs-CZ"})
    assert r.status_code == 200, r.text
    async with SessionLocal() as db:  # the parent's phone is in New York
        await db.execute(update(parent_mail_service.ParentMail).values(time_zone="America/New_York"))
        await db.commit()
    sunday = _next_sunday()
    await parent_mail_service.send_due(_at(sunday, 21, zone=PRAGUE))  # 15:30 in New York
    await parent_mail_service.send_due(_at(sunday - timedelta(days=1), 18, zone="America/New_York"))  # Saturday
    assert outbox == []

    await parent_mail_service.send_due(_at(sunday, 18, zone="America/New_York"))
    await parent_mail_service.send_due(_at(sunday, 22, zone="America/New_York"))
    ((to, mail),) = outbox
    assert to == ADDRESS and mail.subject == "EduMaton: přehled týdne (4. třída)"  # the class, never a name
    assert [table.title for table in mail.tables] == ["Učení", "Pokrok"]
    assert mail.tables[0].rows[0] == ("Čas učení", "0 min")
    assert mail.button == ("Otevřít přehled", "https://edumaton.example/parent")
    assert mail.footer_link[1].startswith("https://edumaton.example/mail/stop#")


@pytest.mark.asyncio
@pytest.mark.usefixtures("sanitizer", "generations")
async def test_the_evening_note_tells_each_news_once_and_stays_quiet_without_any(client, outbox):
    child, code = await _confirmed(client, outbox, weekly=False, evening=True)
    day1 = datetime.now(UTC).date()
    day2 = day1 + timedelta(days=1)
    # From before the note was asked for: never in one.
    old_rid = (await _give(client, code, prompt="sčítání", mode="test")).json()["decision"]["request_id"]
    async with SessionLocal() as db:
        await db.execute(update(Assignment).where(Assignment.request_id == old_rid).values(origin="mark"))
        await db.commit()
    await parent_mail_service.send_due(_at(day1, 18))  # the first look only notes what is there
    assert outbox == []

    # A test finished (1 of 2 right).
    test_rid = (await _give(client, code, prompt="násobilka 7", mode="test")).json()["decision"]["request_id"]
    quiz_id, items = await _attach_quiz(test_rid)
    attempt = (await client.post(f"{API}/quizzes/{quiz_id}/attempts", headers=child, json={})).json()
    for item_id, value in zip(items, ("a", "b"), strict=True):
        await client.post(f"{API}/answers", headers=child,
                          json={"item_id": item_id, "attempt_id": attempt["attempt_id"], "submitted_value": value})
    await client.post(f"{API}/attempts/{attempt['attempt_id']}/complete", headers=child, json={})
    # From Bakaláři: homework due the day after the note, and practice after a mark.
    homework_rid = (await _give(client, code, prompt="zlomky", mode="study")).json()["decision"]["request_id"]
    await _attach_lesson(homework_rid)
    mark_rid = (await _give(client, code, prompt="vyjmenovaná slova", mode="test")).json()["decision"]["request_id"]
    await _attach_quiz(mark_rid)
    # One the parent gave that couldn't be prepared.
    failed_rid = (await _give(client, code, prompt="slovní druhy", mode="study")).json()["decision"]["request_id"]
    async with SessionLocal() as db:
        await db.execute(update(Assignment).where(Assignment.request_id == homework_rid)
                         .values(origin="homework", due_on=day2 + timedelta(days=1)))
        await db.execute(update(Assignment).where(Assignment.request_id == mark_rid).values(origin="mark"))
        await db.execute(update(LearningRequest).where(LearningRequest.request_id == failed_rid)
                         .values(status="error"))
        await db.commit()

    await parent_mail_service.send_due(_at(day2, 17))  # not yet 18:00
    assert outbox == []
    await parent_mail_service.send_due(_at(day2, 18))
    ((to, mail),) = outbox
    assert to == ADDRESS and mail.heading == "Dnešní novinky"
    assert {table.title: table.rows for table in mail.tables} == {
        "Zítra odevzdat, ještě není hotové": [("Násobilka 7", "ještě nezačato")],
        "Hotovo": [("Násobilka 7 – test", "1 z 2 správně")],
        "Nové ze školy": [("Násobilka 7 – test", "procvičení po známce")],
        "Nepodařilo se připravit": [("Násobilka 7", "zkuste to znovu v aplikaci")],
    }

    outbox.clear()
    await parent_mail_service.send_due(_at(day2, 21))  # once a day
    await parent_mail_service.send_due(_at(day2 + timedelta(days=1), 18))  # nothing new since
    assert outbox == []


@pytest.mark.asyncio
async def test_the_link_in_an_email_stops_them_all(client, outbox):
    _, code = await _confirmed(client, outbox)
    await parent_mail_service.send_due(_at(_next_sunday(), 18))
    ((_, mail),) = outbox
    link = _link(mail.footer_link[1])
    assert (await client.post(f"{API}/mail/stop", json={**link, "token": "0" * 64})).status_code == 404
    assert (await client.post(f"{API}/mail/stop", json=link)).status_code == 204
    assert (await client.post(f"{API}/mail/stop", json=link)).status_code == 204  # already stopped
    assert (await client.get(f"{API}/parent/mail", headers=_parent(code))).json() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["new code", "stop sharing"])
async def test_a_new_parent_code_or_stopped_sharing_ends_the_emails(client, outbox, ending):
    child, code = await _confirmed(client, outbox)
    if ending == "new code":
        new_code = await _parent_code(client, child)
        assert (await client.get(f"{API}/parent/mail", headers=_parent(new_code))).json() == []
    else:
        assert (await client.delete(f"{API}/profiles/me/parent-code", headers=child)).status_code == 204
    await parent_mail_service.send_due(_at(_next_sunday(), 18))
    assert outbox == []


@pytest.mark.asyncio
async def test_adding_an_address_says_what_stands_in_the_way(client, outbox, monkeypatch):
    _, code, added = await _follow(client)
    body = {"address": ADDRESS, "language": "en", "time_zone": PRAGUE}
    r = await client.post(f"{API}/parent/mail", headers=_parent(code), json=body)
    assert (r.status_code, r.json()["detail"]) == (429, "wait")  # a link went there minutes ago
    r = await client.post(f"{API}/parent/mail", headers=_parent(code), json={**body, "time_zone": "Mars/Base"})
    assert r.status_code == 422
    for n in range(parent_mail_service.MAX_ADDRESSES - 1):
        r = await client.post(f"{API}/parent/mail", headers=_parent(code), json={**body, "address": f"p{n}@example.cz"})
        assert r.status_code == 200, r.text
    r = await client.post(f"{API}/parent/mail", headers=_parent(code), json={**body, "address": "more@example.cz"})
    assert (r.status_code, r.json()["detail"]) == (409, "too_many")

    # A link that couldn't be sent leaves no address behind.
    await client.delete(f"{API}/parent/mail/{added['id']}", headers=_parent(code))

    async def failing_send(to, mail):
        raise MailError("connect")

    monkeypatch.setattr(parent_mail_service, "send_mail", failing_send)
    r = await client.post(f"{API}/parent/mail", headers=_parent(code), json=body)
    assert (r.status_code, r.json()["detail"]) == (502, "mail_failed")
    assert ADDRESS not in [m["address"] for m in (await client.get(f"{API}/parent/mail", headers=_parent(code))).json()]

    monkeypatch.setattr(settings, "smtp_host", "")
    r = await client.post(f"{API}/parent/mail", headers=_parent(code), json=body)
    assert (r.status_code, r.json()["detail"]) == (409, "mail_off")


@pytest.mark.asyncio
async def test_another_learners_parent_cannot_change_an_address(client, outbox):
    _, code, added = await _follow(client)
    other_child, _ = await _new_profile(client)
    other = await _parent_code(client, other_child)
    change = {"weekly": False, "evening": True}
    assert (await client.put(f"{API}/parent/mail/{added['id']}", headers=_parent(other), json=change)).status_code == 404
    assert (await client.delete(f"{API}/parent/mail/{added['id']}", headers=_parent(other))).status_code == 404
    r = await client.put(f"{API}/parent/mail/{added['id']}", headers=_parent(code), json=change)
    assert r.json()["weekly"] is False and r.json()["evening"] is True

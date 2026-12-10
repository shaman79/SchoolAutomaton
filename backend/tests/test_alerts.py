"""Emails to whoever runs the app (services/alert_service.py): a learner's request answered with the
support screen, the day's AI budget used up, lessons failing — each at most so often, never with what
the learner typed."""

from __future__ import annotations

import asyncio

import anthropic
import httpx
import pytest
from fastapi import HTTPException

import app.llm.client as llm_client
from app.api.v1.routes import requests as req_routes
from app.core.config import settings
from app.db.session import SessionLocal
from app.models import GenerationUsage, LearningRequest
from app.schemas.enums import SafetyFlag
from app.schemas.intent import StructuredIntent
from app.services import alert_service, cost_guard

ALERTS_TO = "ops@example.cz"


@pytest.fixture
def outbox(monkeypatch) -> list:
    """Mail is set up; collects (to, Mail) instead of sending."""
    sent: list = []

    async def fake_send(to, mail):
        sent.append((to, mail))

    monkeypatch.setattr(alert_service, "send_mail", fake_send)
    monkeypatch.setattr(alert_service, "_last_sent", {})
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.cz")
    monkeypatch.setattr(settings, "smtp_from", "app@example.cz")
    monkeypatch.setattr(settings, "alert_email", ALERTS_TO)
    return sent


async def _delivered() -> None:
    await asyncio.gather(*alert_service._sending)


@pytest.mark.asyncio
async def test_a_request_sent_to_the_support_screen_tells_the_admin_without_its_words(client, monkeypatch, outbox):
    monkeypatch.setattr(settings, "anthropic_api_key", "test-key")

    async def fake_classify(*, system_blocks, user, output_model):
        return (
            StructuredIntent(subject="science", topic="feelings", grade_band="G3-5", language="en",
                             classifier_confidence=0.95, safety_flags=[SafetyFlag.SELF_HARM]),
            None,
        )

    monkeypatch.setattr(llm_client, "classify", fake_classify, raising=False)
    prompt = "nobody would miss me"
    for _ in range(2):
        r = await client.post("/api/v1/requests", json={"prompt": prompt})
        assert r.status_code == 200 and r.json()["type"] == "crisis", r.text
    await _delivered()
    ((to, mail),) = outbox  # the second within the hour is only in the audit
    assert to == ALERTS_TO
    assert mail.heading == "A request went to the support screen"
    assert prompt not in repr(mail)


@pytest.mark.asyncio
async def test_the_used_up_budget_is_told_once_a_day(client, monkeypatch, outbox):
    monkeypatch.setattr(settings, "daily_budget_usd", 0.25)
    async with SessionLocal() as db:
        await cost_guard.ensure_ai_budget(db)
        db.add(GenerationUsage(provider="anthropic", model="claude-opus-5-5", est_cost_usd=0.30))
        await db.commit()
        for _ in range(3):
            with pytest.raises(HTTPException):
                await cost_guard.ensure_ai_budget(db)
    await _delivered()
    ((to, mail),) = outbox
    assert to == ALERTS_TO and mail.heading == "Today's AI budget is used up"


def _api_error(cls, status: int):
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls("boom", response=httpx.Response(status, request=req), body=None)


@pytest.mark.asyncio
async def test_failing_lessons_tell_the_admin_but_a_busy_ai_does_not(client, monkeypatch, outbox):
    async def failing_generation(request_id: str) -> None:
        raise failures.pop(0)

    monkeypatch.setattr(req_routes, "run_generation", failing_generation)
    failures: list[BaseException] = [
        anthropic.APITimeoutError(request=httpx.Request("POST", "https://x")),  # busy: passes by itself
        _api_error(anthropic.AuthenticationError, 401),
        _api_error(anthropic.AuthenticationError, 401),  # the same cause again within 6 hours
        ValueError("anything else"),
    ]
    async with SessionLocal() as db:
        db.add(LearningRequest(request_id="r1", decision_type="proceed", mode="study", structured_intent_json={},
                               status="generating", prompt_version="t", model_id="m"))
        await db.commit()
    for _ in range(len(failures)):
        await req_routes._safe_generate("r1")
    await _delivered()
    assert [mail.heading for _, mail in outbox] == [
        "Lessons and tests can't be made",
        "A lesson or test could not be made",
    ]


@pytest.mark.asyncio
async def test_without_a_mail_server_nothing_is_sent(client, monkeypatch, outbox):
    monkeypatch.setattr(settings, "smtp_host", "")
    alert_service.crisis()
    await _delivered()
    assert outbox == []

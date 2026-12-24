"""The school's Bakaláři, connected by a parent (SPEC §4 #17): the client against a fake school
server (no network), and the sync that turns new homework and weak marks into tasks."""

from __future__ import annotations

from datetime import date, timedelta
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import select, text

import app.sanitization as sanitization_pkg
from app.api.v1.routes import parent as parent_routes
from app.api.v1.routes import requests as req_routes
from app.core.security import decrypt_secret
from app.db.base import utcnow
from app.db.session import SessionLocal
from app.integrations import bakalari
from app.integrations.school import is_weak
from app.models import Assignment, BakalariItem, BakalariLink, LearningRequest, ParentMail, Profile
from app.schemas.enums import GradeBand, Mode, Subject
from app.schemas.intent import ClarifyDecision, ProceedDecision, RefuseDecision, StructuredIntent
from app.services import bakalari_service, family_service, parent_mail_service

from .test_parent_access import _parent, _parent_code
from .test_progress_resume import _new_profile

API = "/api/v1"
SCHOOL = "https://bakalari.zs-example.cz"
PASSWORD = "Tajne-Heslo-123"
MARKER = "XYZZY-ZADANI"  # in a homework's text: must never be stored


def _iso(d: date) -> str:
    return f"{d.isoformat()}T00:00:00+01:00"


class FakeSchool:
    """A school's Bakaláři as the community docs describe it: OAuth-style sign-in with rotating
    refresh tokens, homework and marks."""

    def __init__(self) -> None:
        self.refresh_n = 0
        self.valid_refresh: str | None = None
        self.access: str | None = None
        self.homeworks: list[dict] = []
        self.marks: list[dict] = []
        self.down = False
        self.requests: list[httpx.Request] = []

    def _tokens(self) -> httpx.Response:
        self.refresh_n += 1
        self.valid_refresh = f"R{self.refresh_n}"
        self.access = f"A{self.refresh_n}"
        return httpx.Response(
            200,
            json={
                "access_token": self.access,
                "refresh_token": self.valid_refresh,
                "token_type": "Bearer",
                "expires_in": 3599,
            },
        )

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            raise httpx.ConnectError("down", request=request)
        if request.url.path == "/api/login" and request.method == "POST":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            if form.get("client_id") != "ANDR":
                return httpx.Response(400, json={"error": "invalid_client"})
            if form.get("grant_type") == "password":
                if form.get("username") == "jana" and form.get("password") == PASSWORD:
                    return self._tokens()
                return httpx.Response(
                    400, json={"error": "invalid_grant", "error_description": "Špatný login nebo heslo"}
                )
            if form.get("grant_type") == "refresh_token":
                if self.valid_refresh and form.get("refresh_token") == self.valid_refresh:
                    return self._tokens()
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(400, json={"error": "unsupported_grant_type"})
        if request.headers.get("Authorization") != f"Bearer {self.access}":
            return httpx.Response(401, json={"Message": "Authorization has been denied for this request."})
        if request.url.path == "/api/3/homeworks":
            return httpx.Response(200, json={"Homeworks": self.homeworks})
        if request.url.path == "/api/3/marks":
            return httpx.Response(200, json={"Subjects": self.marks})
        return httpx.Response(404)


@pytest.fixture
def school(monkeypatch):
    fake = FakeSchool()
    monkeypatch.setattr(bakalari, "_transport", httpx.MockTransport(fake.handler))

    async def public(host: str, port: int) -> list[str]:
        return ["93.184.216.34"]

    monkeypatch.setattr(bakalari, "_resolve", public)
    return fake


class _Sanitizer:
    """Proceeds with a topic made from the subject; clarifies on "Nejasné" unless a brief text is
    accepted; isn't sure about "Kružítko"; refuses "Přinést" (nothing to learn)."""

    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def __call__(self, db, prompt, ctx, request_id, *, client_locale=None, client_school_year=None,
                       accept_vague=False):
        self.prompts.append(prompt)
        if "Přinést" in prompt:
            return RefuseDecision(request_id=request_id, reason="Jen učení", redirect_suggestions=[])
        if "Nejasné" in prompt and not accept_vague:
            return ClarifyDecision(request_id=request_id, question="Co přesně?", suggestions=["a"])
        intent = StructuredIntent(
            subject=Subject.MATH, topic=f"Téma {len(self.prompts)}", mode=Mode.STUDY,
            grade_band=GradeBand.G3_5, language="cs", education_locale=client_locale,
            classifier_confidence=0.6 if "Kružítko" in prompt else 0.9,
        )
        return ProceedDecision(request_id=request_id, mode=Mode.STUDY, intent=intent)


@pytest.fixture
def sanitizer(monkeypatch):
    fake = _Sanitizer()
    monkeypatch.setattr(sanitization_pkg, "sanitize_request", fake)
    monkeypatch.setattr(parent_routes, "sanitize_request", fake)
    return fake


@pytest.fixture(autouse=True)
def nothing_read_yet():
    bakalari_service._last_read.clear()
    yield
    bakalari_service._last_read.clear()


@pytest.fixture
def generations(monkeypatch):
    calls: list[str] = []

    async def fake_run(request_id: str) -> None:
        calls.append(request_id)

    monkeypatch.setattr(req_routes, "run_generation", fake_run)
    return calls


async def _connected(client, school) -> tuple[str, int]:
    """A learner, a parent following them, and their school's Bakaláři connected (first sync
    waited for)."""
    child, pid = await _new_profile(client)
    code = await _parent_code(client, child)
    r = await client.post(
        f"{API}/parent/bakalari",
        headers=_parent(code),
        json={"school_url": f"{SCHOOL}/login", "username": "jana", "password": PASSWORD},
    )
    assert r.status_code == 200, r.text
    await _settle()
    return code, pid


async def _settle() -> None:
    """A sync an endpoint starts runs after its response; in-process, it is over once the call
    returns (and none may be left running)."""
    assert not bakalari_service._running


def _homework(id_: str, content: str, due: date, *, subject: str = "Matematika", done: bool = False):
    return {
        "ID": id_, "DateStart": _iso(due - timedelta(days=2)), "DateEnd": _iso(due),
        "Content": content, "Done": done, "Closed": False, "Finished": False, "Electronic": False,
        "Subject": {"Id": "1", "Abbrev": "M", "Name": subject},
        "Teacher": {"Id": "T1", "Abbrev": "No", "Name": "Novák Jan"},
        "Attachments": [],
    }


def _marks(subject: str, *marks: dict) -> dict:
    return {"Subject": {"Id": "2", "Abbrev": subject[:3], "Name": subject}, "Marks": list(marks),
            "AverageText": "2,50"}


def _mark(id_: str, text_: str, on: date, caption: str, **extra):
    return {"Id": id_, "MarkText": text_, "MarkDate": _iso(on), "EditDate": _iso(on),
            "Caption": caption, "Theme": "", "TypeNote": "písemná práce", "Weight": 5,
            "IsPoints": False, "IsNew": True, **extra}


async def _all_text() -> str:
    """Every text value in the database, for "is it stored anywhere?" checks."""
    out: list[str] = []
    async with SessionLocal() as db:
        tables = (await db.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))).scalars()
        for table in list(tables):
            for row in (await db.execute(text(f'SELECT * FROM "{table}"'))).all():
                out.extend(str(v) for v in row if v is not None)
    return "\n".join(out)


# --------------------------------------------------------------------------- the client
@pytest.mark.parametrize(
    ("typed", "base"),
    [
        ("bakalari.zs-example.cz", "https://bakalari.zs-example.cz"),
        ("https://zs-example.cz/bakaweb/login", "https://zs-example.cz/bakaweb"),
        ("https://skola.example.cz:444/next/prehled.aspx?s=1", "https://skola.example.cz:444"),
        ("http://skola.example.cz/", "https://skola.example.cz"),
        ("HTTPS://Skola.Example.CZ/Bakalari/Login.aspx", "https://skola.example.cz/Bakalari"),
    ],
)
def test_the_school_address_is_its_bakalari_base(typed, base):
    assert bakalari.normalize_school_url(typed) == base


@pytest.mark.parametrize(
    "typed",
    ["", "intranet", "https://localhost/", "https://127.0.0.1/", "https://[::1]/", "ftp://skola.cz",
     "https://user:pw@skola.cz", "https://skola .cz", "https://192.168.1.10:444/login"],
)
def test_addresses_that_are_not_a_public_school_are_refused(typed):
    with pytest.raises(bakalari.BakalariBadAddress):
        bakalari.normalize_school_url(typed)


async def test_a_host_that_resolves_into_a_private_network_is_never_called(school, monkeypatch):
    async def private(host: str, port: int) -> list[str]:
        return ["10.1.2.3"]

    monkeypatch.setattr(bakalari, "_resolve", private)
    with pytest.raises(bakalari.BakalariBadAddress):
        async with bakalari.BakalariClient(SCHOOL) as bk:
            await bk.login("jana", PASSWORD)
    assert school.requests == []


async def test_a_redirect_is_not_followed(monkeypatch, school):
    monkeypatch.setattr(
        bakalari, "_transport",
        httpx.MockTransport(lambda r: httpx.Response(302, headers={"Location": "http://10.0.0.1/"})),
    )
    with pytest.raises(bakalari.BakalariUnavailable):
        async with bakalari.BakalariClient(SCHOOL) as bk:
            await bk.login("jana", PASSWORD)


async def test_sign_in_and_refresh(school):
    async with bakalari.BakalariClient(SCHOOL) as bk:
        first = await bk.login("jana", PASSWORD)
        second = await bk.refresh(first.refresh_token)
        with pytest.raises(bakalari.BakalariAuthFailed):  # a used-up refresh token
            await bk.refresh(first.refresh_token)
        with pytest.raises(bakalari.BakalariAuthFailed):
            await bk.login("jana", "wrong")
    assert second.refresh_token != first.refresh_token


def test_homework_and_marks_are_read_leniently():
    hw = bakalari.parse_homeworks(
        {"Homeworks": [
            {"ID": "XLBJULQIGG", "DateStart": "2026-11-10T00:00:00+01:00",
             "DateEnd": "2026-11-11T00:00:00+01:00",
             "Content": "Text úkolu\nve dvou řádcích s odkazem https://example.com/x <b>tučně</b> &amp; dost",
             "Done": False, "Finished": True, "Subject": {"Name": "Český jazyk"}},
            {"ID": "B", "Content": None},  # dates and subject missing: still read
            {"Content": "no id: left out"},
        ]}
    )
    assert [h.id for h in hw] == ["XLBJULQIGG", "B"]
    assert hw[0].due_on == date(2026, 11, 11) and hw[0].done  # Finished counts as done
    assert hw[0].subject == "Český jazyk"
    assert hw[0].content == "Text úkolu\nve dvou řádcích s odkazem tučně & dost"
    assert hw[1].content == "" and hw[1].due_on is None

    marks = bakalari.parse_marks({"Subjects": [_marks("Matematika", _mark("m1", "3-", date(2026, 11, 20), "Zlomky"))]})
    assert marks[0].subject == "Matematika" and marks[0].caption == "Zlomky"
    assert marks[0].marked_on == date(2026, 11, 20)

    with pytest.raises(bakalari.BakalariUnavailable):
        bakalari.parse_homeworks({"Message": "something else"})


@pytest.mark.parametrize(
    ("mark", "weak"),
    [("3", True), ("3-", True), ("4+", True), ("5", True), ("2-", False), ("1", False),
     ("N", False), ("A", False), ("?", False), ("", False)],
)
def test_which_marks_are_weak(mark, weak):
    m = bakalari.Mark(id="x", subject="M", caption="c", theme="", type_note="", text=mark,
                      marked_on=None, is_points=False, max_points=None)
    assert is_weak(m) is weak


@pytest.mark.parametrize(("got", "of", "weak"), [("41", 50, False), ("30", 50, True), ("x", 50, False)])
def test_points_are_weak_under_three_quarters(got, of, weak):
    m = bakalari.Mark(id="x", subject="M", caption="c", theme="", type_note="", text=got,
                      marked_on=None, is_points=True, max_points=of)
    assert is_weak(m) is weak


async def test_finding_a_school_by_town(monkeypatch):
    def directory(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/municipality"):
            return httpx.Response(200, json=[{"name": "Plzeň", "schoolCount": 2},
                                             {"name": "Beroun", "schoolCount": 1}])
        if path.endswith("/municipality/Plzeň"):
            return httpx.Response(200, json={"name": "Plzeň", "schools": [
                {"id": "1", "name": "ZŠ Plzeň, Example 1", "schoolUrl": "https://zs1.example.cz/bakaweb/login"},
                {"id": "2", "name": "Bad", "schoolUrl": "http://10.0.0.1/"},
            ]})
        return httpx.Response(404)

    monkeypatch.setattr(bakalari, "_transport", httpx.MockTransport(directory))
    monkeypatch.setattr(bakalari, "_towns_cache", None)
    schools = await bakalari.find_schools("plzen")
    assert [(s.name, s.town, s.url) for s in schools] == [
        ("ZŠ Plzeň, Example 1", "Plzeň", "https://zs1.example.cz/bakaweb")
    ]


# --------------------------------------------------------------------------- connecting
async def test_connecting_keeps_only_the_refresh_token(client, school, sanitizer, generations):
    code, pid = await _connected(client, school)
    r = await client.get(f"{API}/parent/bakalari", headers=_parent(code))
    body = r.json()
    assert body["connected"] and body["system"] == "bakalari"
    assert body["state"] == "ok" and body["school"] == "bakalari.zs-example.cz"
    async with SessionLocal() as db:
        link = await db.scalar(select(BakalariLink).where(BakalariLink.profile_id == pid))
        assert link.school_url == SCHOOL
        # The first sync already swapped the sign-in's refresh token for the next one.
        assert decrypt_secret(link.token_encrypted) == school.valid_refresh
    stored = await _all_text()
    assert PASSWORD not in stored and "jana" not in stored


async def test_a_wrong_password_is_not_a_revoked_parent_code(client, school):
    child, _ = await _new_profile(client)
    code = await _parent_code(client, child)
    r = await client.post(f"{API}/parent/bakalari", headers=_parent(code),
                          json={"school_url": SCHOOL, "username": "jana", "password": "nope"})
    assert r.status_code == 400 and r.json()["detail"] == "bakalari_login_failed"
    r = await client.post(f"{API}/parent/bakalari", headers=_parent(code),
                          json={"school_url": "https://127.0.0.1", "username": "jana", "password": "x"})
    assert r.status_code == 400 and r.json()["detail"] == "bakalari_bad_address"
    school.down = True
    r = await client.post(f"{API}/parent/bakalari", headers=_parent(code),
                          json={"school_url": SCHOOL, "username": "jana", "password": PASSWORD})
    assert r.status_code == 502 and r.json()["detail"] == "bakalari_unreachable"


async def test_sign_in_attempts_are_limited(client, school):
    child, _ = await _new_profile(client)
    code = await _parent_code(client, child)
    statuses = []
    for _ in range(8):
        r = await client.post(f"{API}/parent/bakalari", headers=_parent(code),
                              json={"school_url": SCHOOL, "username": "jana", "password": "guess"})
        statuses.append(r.status_code)
    assert statuses[:6] == [400] * 6 and statuses[6:] == [429, 429]


async def test_only_a_parent_code_opens_it(client, school):
    child, _ = await _new_profile(client)
    assert (await client.get(f"{API}/parent/bakalari", headers=child)).status_code == 401
    assert (await client.get(f"{API}/parent/bakalari")).status_code == 401


# --------------------------------------------------------------------------- syncing
async def test_new_homework_and_weak_marks_become_tasks(client, school, sanitizer, generations):
    today = bakalari_service.school_today()
    school.homeworks = [
        _homework("h-due", f"Procvičit sčítání zlomků, učebnice str. 45 {MARKER}", today + timedelta(days=1)),
        _homework("h-test", "Ve čtvrtek píšeme písemku z násobilky", today + timedelta(days=3)),
        _homework("h-vague", "Nejasné zadání", today + timedelta(days=2)),
        _homework("h-unsure", "Kružítko a pravítko", today + timedelta(days=2)),
        _homework("h-pages", "PS str. 42", today + timedelta(days=2)),
        _homework("h-done", "Hotové", today + timedelta(days=1), done=True),
        _homework("h-past", "Prošlé", today - timedelta(days=1)),
        _homework("h-empty", "  ", today + timedelta(days=1)),
    ]
    school.marks = [
        _marks("Český jazyk",
               _mark("m-weak", "4", today - timedelta(days=2), "Vyjmenovaná slova po B"),
               _mark("m-good", "1", today - timedelta(days=1), "Diktát"),
               _mark("m-old", "5", today - timedelta(days=40), "Staré")),
    ]
    code, pid = await _connected(client, school)

    tasks = (await client.get(f"{API}/parent/assignments", headers=_parent(code))).json()
    by_origin = sorted((t["origin"], t["mode"], t["due_on"]) for t in tasks)
    assert by_origin == [
        ("homework", "study", (today + timedelta(days=1)).isoformat()),
        ("homework", "test", (today + timedelta(days=3)).isoformat()),
        ("mark", "test", None),
    ]
    assert len(generations) == 3  # each was prepared
    # The sanitizer read the teacher's words (as a neutral note) — never the mark itself.
    # What names no topic isn't sent at all.
    assert len(sanitizer.prompts) == 5  # 3 tasks + the vague one + the unsure one
    assert not any("PS str. 42" in p for p in sanitizer.prompts)
    assert any("Vyjmenovaná slova po B" in p and "Český jazyk" in p for p in sanitizer.prompts)
    assert not any(" 4" in p.split(":")[-1] for p in sanitizer.prompts if "Vyjmenovaná" in p)

    async with SessionLocal() as db:
        items = (await db.scalars(select(BakalariItem).where(BakalariItem.profile_id == pid))).all()
    assert sorted((i.kind, i.outcome, i.reason) for i in items) == [
        ("homework", "skipped", "clarify"),
        ("homework", "skipped", "unsure"),
        ("homework", "task", None),
        ("homework", "task", None),
        ("mark", "task", None),
    ]
    status_ = (await client.get(f"{API}/parent/bakalari", headers=_parent(code))).json()
    assert status_["prepared"] == 3 and status_["last_ok_at"]

    # The learner's own home screen shows them too, with where they came from.
    # Nothing of the teacher's text is stored; Bakaláři ids only as hashes.
    stored = await _all_text()
    assert MARKER not in stored and "h-due" not in stored and "m-weak" not in stored

    # The next sync prepares nothing twice.
    before = len(sanitizer.prompts)
    await bakalari_service.sync_now(pid)
    assert len(sanitizer.prompts) == before
    assert len((await client.get(f"{API}/parent/assignments", headers=_parent(code))).json()) == 3


async def test_a_sync_never_floods_the_task_list(client, school, sanitizer, generations):
    today = bakalari_service.school_today()
    school.homeworks = [
        _homework(f"h{i}", f"Vyjmenovaná slova {i}", today + timedelta(days=1 + i)) for i in range(12)
    ]
    code, pid = await _connected(client, school)
    counts = [len((await client.get(f"{API}/parent/assignments", headers=_parent(code))).json())]
    for _ in range(3):
        await bakalari_service.sync_now(pid)
        counts.append(len((await client.get(f"{API}/parent/assignments", headers=_parent(code))).json()))
    # Four per sync, and two places always left for the parent's own tasks (10 open at most).
    assert counts == [4, 8, 8, 8]
    async with SessionLocal() as db:
        due = [a.due_on for a in (await db.scalars(select(Assignment).order_by(Assignment.id))).all()]
    assert due == sorted(due)  # soonest due first


async def test_nothing_is_prepared_while_the_budget_is_used_up(client, school, sanitizer, generations, monkeypatch):
    today = bakalari_service.school_today()
    school.homeworks = [_homework("h1", "Slovní druhy", today + timedelta(days=2))]

    async def spent(db):
        return True

    monkeypatch.setattr(bakalari_service, "ai_budget_exceeded", spent)
    code, pid = await _connected(client, school)
    assert sanitizer.prompts == []
    async with SessionLocal() as db:
        assert (await db.scalars(select(BakalariItem))).all() == []  # not remembered: tried again

    async def fine(db):
        return False

    monkeypatch.setattr(bakalari_service, "ai_budget_exceeded", fine)
    await bakalari_service.sync_now(pid)
    assert len((await client.get(f"{API}/parent/assignments", headers=_parent(code))).json()) == 1


async def test_parents_get_one_email_when_the_sign_in_expires(client, school, sanitizer, generations, monkeypatch):
    sent: list = []

    async def fake_send(to, mail):
        sent.append((to, mail))

    monkeypatch.setattr(parent_mail_service, "send_mail", fake_send)
    code, pid = await _connected(client, school)
    async with SessionLocal() as db:
        db.add_all([
            ParentMail(profile_id=pid, address="rodic@example.cz", language="en", time_zone="Europe/Prague",
                       confirmed_at=utcnow()),
            ParentMail(profile_id=pid, address="not-yet@example.cz", language="en", time_zone="Europe/Prague"),
        ])
        await db.commit()
    school.valid_refresh = None
    await bakalari_service.sync_now(pid)
    await bakalari_service.sync_now(pid)  # it waits for the parent now: no second email
    ((to, mail),) = sent
    assert to == "rodic@example.cz" and mail.heading == "Bakaláři needs you to sign in again"


async def test_an_expired_sign_in_waits_for_the_parent(client, school, sanitizer, generations):
    code, pid = await _connected(client, school)
    school.valid_refresh = None  # the school forgot it (a month unused, a password change, …)
    r = await client.post(f"{API}/parent/bakalari/sync", headers=_parent(code))
    assert r.status_code == 200
    await _settle()
    body = (await client.get(f"{API}/parent/bakalari", headers=_parent(code))).json()
    assert body["state"] == "login_needed"
    # It doesn't keep trying by itself …
    calls = len(school.requests)
    await bakalari_service.sync_now(pid)
    assert len(school.requests) == calls
    # … until the parent signs in again.
    r = await client.post(f"{API}/parent/bakalari", headers=_parent(code),
                          json={"school_url": SCHOOL, "username": "jana", "password": PASSWORD})
    await _settle()
    assert r.json()["state"] == "ok"
    assert (await client.get(f"{API}/parent/bakalari", headers=_parent(code))).json()["state"] == "ok"


async def test_an_unreachable_school_is_tried_again_later(client, school, sanitizer, generations):
    code, pid = await _connected(client, school)
    school.down = True
    await bakalari_service.sync_now(pid)
    body = (await client.get(f"{API}/parent/bakalari", headers=_parent(code))).json()
    assert body["state"] == "unreachable"
    assert await bakalari_service._due_learners(timedelta(minutes=180)) == []  # not before its time
    assert await bakalari_service._due_learners(timedelta(seconds=0)) == [pid]
    school.down = False
    await bakalari_service.sync_now(pid)
    assert (await client.get(f"{API}/parent/bakalari", headers=_parent(code))).json()["state"] == "ok"


async def test_disconnecting_forgets_the_sign_in(client, school, sanitizer, generations):
    today = bakalari_service.school_today()
    school.homeworks = [_homework("h1", "Slovní druhy", today + timedelta(days=2))]
    code, pid = await _connected(client, school)
    r = await client.delete(f"{API}/parent/bakalari", headers=_parent(code))
    assert r.status_code == 204
    assert (await client.get(f"{API}/parent/bakalari", headers=_parent(code))).json() == {
        "connected": False, "system": None, "school": None, "school_url": None, "state": None, "syncing": False, "last_ok_at": None,
        "prepared": 0, "waiting": None,
    }
    assert (await client.post(f"{API}/parent/bakalari/sync", headers=_parent(code))).status_code == 404
    # The task already prepared stays; connecting again doesn't prepare it twice.
    await client.post(f"{API}/parent/bakalari", headers=_parent(code),
                      json={"school_url": SCHOOL, "username": "jana", "password": PASSWORD})
    await _settle()
    assert len((await client.get(f"{API}/parent/assignments", headers=_parent(code))).json()) == 1
    async with SessionLocal() as db:
        assert len((await db.scalars(select(LearningRequest))).all()) == 1


# --------------------------------------------------------------------------- read, but not a task
async def _status(client, code) -> dict:
    return (await client.get(f"{API}/parent/bakalari", headers=_parent(code))).json()


async def _prepare(client, code, item: dict, *, prompt: str | None = None, mode: str | None = None):
    return await client.post(
        f"{API}/parent/assignments", headers=_parent(code),
        json={"prompt": prompt or f"{item['subject']}: {item['text']}", "mode": mode or item["mode"],
              "bakalari_item": item["key"]},
    )


async def test_the_parent_sees_what_is_not_a_task_and_why(client, school, sanitizer, generations):
    today = bakalari_service.school_today()
    school.homeworks = [
        _homework("h-ok", "Sčítání zlomků", today + timedelta(days=1)),
        _homework("h-brief", "Písemka, PS str. 42", today + timedelta(days=3), subject="Fyzika"),
        _homework("h-vague", "Nejasné zadání", today + timedelta(days=3), subject="Dějepis"),
        _homework("h-unsure", "Kružítko a pravítko", today + timedelta(days=3)),
        _homework("h-money", "Přinést 50 Kč", today + timedelta(days=2), subject="Třídnická hodina"),
        _homework("h-done", "Slovní druhy", today + timedelta(days=4), done=True),
        _homework("h-past", "Prošlé", today - timedelta(days=1)),
        _homework("h-empty", "", today + timedelta(days=5), subject="Hudební výchova"),
    ]
    school.marks = [_marks("Český jazyk", _mark("m-vague", "4", today, "PS str. 7"))]
    code, pid = await _connected(client, school)

    waiting = (await _status(client, code))["waiting"]
    assert [(w["subject"], w["text"], w["kind"], w["mode"], w["hold"]) for w in waiting] == [
        ("Třídnická hodina", "Přinést 50 Kč", "homework", "study", "unsuitable"),
        ("Fyzika", "Písemka, PS str. 42", "homework", "test", "vague"),
        ("Dějepis", "Nejasné zadání", "homework", "study", "vague"),
        ("Matematika", "Kružítko a pravítko", "homework", "study", "vague"),
        ("Matematika", "Slovní druhy", "homework", "study", "done"),
        ("Hudební výchova", "", "homework", "study", "vague"),
        ("Český jazyk", "PS str. 7", "mark", "test", "vague"),
    ]
    assert waiting[1]["due_on"] == (today + timedelta(days=3)).isoformat()
    # Shown from memory: none of it is in the database, and only the hash of its id leaves the server.
    stored = await _all_text()
    assert "PS str. 42" not in stored and "Nejasné" not in stored and "Slovní druhy" not in stored
    assert all("h-" not in w["key"] for w in waiting)

    # Once its day has passed it is no longer offered.
    async with SessionLocal() as db:
        child = await db.get(Profile, pid)
        later = await bakalari_service.waiting_view(db, child, today + timedelta(days=4))
    assert [w.subject for w in later] == ["Matematika", "Hudební výchova", "Český jazyk"]


async def test_a_brief_assignment_can_be_prepared_by_hand(client, school, sanitizer, generations):
    today = bakalari_service.school_today()
    school.homeworks = [_homework("h1", "Písemka, PS str. 42", today + timedelta(days=3), subject="Fyzika")]
    code, pid = await _connected(client, school)
    item = (await _status(client, code))["waiting"][0]
    assert generations == []

    r = await _prepare(client, code, item)
    assert r.status_code == 200, r.text
    task = r.json()["assignment"]
    assert (task["mode"], task["origin"], task["due_on"]) == ("test", "homework", item["due_on"])
    assert generations == [task["request_id"]]
    after = await _status(client, code)
    assert after["waiting"] == [] and after["prepared"] == 1

    # Neither a read nor a second tap prepares it again.
    asked = len(sanitizer.prompts)
    await bakalari_service.sync_now(pid)
    again = await _prepare(client, code, item)
    assert again.status_code == 409 and again.json()["detail"] == "already_prepared"
    assert len(sanitizer.prompts) == asked
    assert len((await client.get(f"{API}/parent/assignments", headers=_parent(code))).json()) == 1


async def test_a_topic_the_teacher_adds_later_is_noticed(client, school, sanitizer, generations):
    today = bakalari_service.school_today()
    school.homeworks = [_homework("h1", "Písemka", today + timedelta(days=3), subject="Fyzika")]
    code, pid = await _connected(client, school)
    assert [w["hold"] for w in (await _status(client, code))["waiting"]] == ["vague"] and sanitizer.prompts == []
    school.homeworks = [_homework("h1", "Písemka – hustota", today + timedelta(days=3), subject="Fyzika")]
    await bakalari_service.sync_now(pid)
    assert (await _status(client, code))["waiting"] == []
    assert sanitizer.prompts == ["Zápis učitele v předmětu Fyzika: Písemka – hustota"]


@pytest.mark.parametrize(
    ("subject", "text_"),
    [("Přírodověda", "PS str. 42"), ("Matematika", "uč. 45/3 a,b"), ("Fyzika", "Písemka 4. 12."),
     ("Fyzika", "Písemná práce z fyziky, kap. 3"), ("Dějepis", "Dopsat zápis"), ("Český jazyk", "PL dokončit"),
     ("Anglický jazyk", "Slovíčka Unit 3"), ("Anglický jazyk", "WB p. 24 ex. 3"), ("Dějepis", "viz sešit"),
     ("Matematika", "pololetní písemka z matematiky"), ("Český jazyk", "Diktát č. 3"), ("", ""), ("Fyzika", "  \n ")],
)
def test_a_text_that_names_no_topic(subject, text_):
    assert not bakalari_service.names_a_topic(text_, subject)


@pytest.mark.parametrize(
    ("subject", "text_"),
    [("Fyzika", "Písemka – hustota, kap. 3"), ("Dějepis", "Přemyslovci"), ("Matematika", "PS str. 42 – násobení zlomků"),
     ("Anglický jazyk", "Unit 3 – past simple, WB p. 24"), ("Dějepis", "17. listopad 1989"), ("Chemie", "pH, kyseliny a zásady"),
     ("Přírodopis", "Červi a měkkýši – zkoušení"), ("Matematika", "Celá čísla"), ("Fyzika", "Písemka – práce a výkon"),
     ("Zeměpis", "Řeky Evropy – slepá mapa"), ("Matematika", "Středová souměrnost – DÚ str. 18/4")],
)
def test_a_text_that_names_a_topic(subject, text_):
    assert bakalari_service.names_a_topic(text_, subject)


async def test_with_a_full_list_the_parent_can_still_prepare(client, school, sanitizer, generations):
    today = bakalari_service.school_today()
    school.homeworks = [_homework(f"h{i}", f"Vyjmenovaná slova {i}", today + timedelta(days=1 + i)) for i in range(10)]
    code, pid = await _connected(client, school)
    waiting = (await _status(client, code))["waiting"]
    assert [w["hold"] for w in waiting] == ["next"] * 6  # four a read
    await bakalari_service.sync_now(pid)
    waiting = (await _status(client, code))["waiting"]
    assert [w["hold"] for w in waiting] == ["full"] * 2  # eight open: no more by themselves

    for item in waiting:
        assert (await _prepare(client, code, item)).status_code == 200
    assert (await _status(client, code))["waiting"] == []
    assert len((await client.get(f"{API}/parent/assignments", headers=_parent(code))).json()) == 10
    assert family_service.MAX_OPEN_ASSIGNMENTS == 20  # … and there is room left


async def test_the_day_s_budget_holds_for_the_parent_too(client, school, sanitizer, generations, monkeypatch):
    from app.services import cost_guard

    today = bakalari_service.school_today()
    school.homeworks = [_homework("h1", "Slovní druhy", today + timedelta(days=2))]

    async def spent(db, now=None):
        return 1e9

    monkeypatch.setattr(cost_guard, "spent_today_usd", spent)
    code, _pid = await _connected(client, school)
    item = (await _status(client, code))["waiting"][0]
    assert item["hold"] == "budget"
    r = await _prepare(client, code, item)
    assert r.status_code == 503 and r.json()["detail"] == "daily_budget"
    assert sanitizer.prompts == [] and (await _status(client, code))["waiting"] != []


async def test_what_the_parent_edits_is_still_checked(client, school, sanitizer, generations):
    """The text is the parent's: one the sanitizer refuses makes no task, and the item stays offered."""
    today = bakalari_service.school_today()
    school.homeworks = [_homework("h1", "PS str. 42", today + timedelta(days=2))]
    code, _pid = await _connected(client, school)
    item = (await _status(client, code))["waiting"][0]
    r = await _prepare(client, code, item, prompt="Přinést svačinu")
    assert r.json()["decision"]["type"] == "refuse" and r.json()["assignment"] is None
    assert [w["key"] for w in (await _status(client, code))["waiting"]] == [item["key"]]
    r = await client.post(f"{API}/parent/assignments", headers=_parent(code),
                          json={"prompt": "x", "mode": "test", "bakalari_item": "homework:nic"})
    assert r.status_code == 422


async def test_after_a_restart_the_next_read_brings_the_list_back(client, school, sanitizer, generations):
    today = bakalari_service.school_today()
    school.homeworks = [_homework("h1", "PS str. 42", today + timedelta(days=2), subject="Fyzika")]
    code, pid = await _connected(client, school)
    item = (await _status(client, code))["waiting"][0]
    bakalari_service._last_read.clear()  # the server restarted
    assert (await _status(client, code))["waiting"] is None
    await client.post(f"{API}/parent/bakalari/sync", headers=_parent(code))
    assert [w["key"] for w in (await _status(client, code))["waiting"]] == [item["key"]]
    # Restarted between opening the form and sending it: it is still that item.
    bakalari_service._last_read.clear()
    r = await _prepare(client, code, item)
    assert r.status_code == 200 and r.json()["assignment"]["origin"] == "homework"
    await bakalari_service.sync_now(pid)
    assert (await _status(client, code))["waiting"] == []
    # Disconnecting forgets what was read.
    await client.delete(f"{API}/parent/bakalari", headers=_parent(code))
    assert bakalari_service._last_read == {}


async def test_two_parents_preparing_the_same_item_make_one_task(client, school, sanitizer, generations, monkeypatch):
    """Both forms were open before either was sent: the second finds it taken (nothing is written)."""
    today = bakalari_service.school_today()
    school.homeworks = [_homework("h1", "Nejasné zadání", today + timedelta(days=2)),
                        _homework("h2", "Hotové", today + timedelta(days=3), done=True)]
    code, _pid = await _connected(client, school)

    async def not_seen(db, profile, key):
        return False

    items = (await _status(client, code))["waiting"]
    assert [w["hold"] for w in items] == ["vague", "done"]  # one remembered as skipped, one never looked at
    for item in items:
        assert (await _prepare(client, code, item)).status_code == 200
    with monkeypatch.context() as m:
        m.setattr(bakalari_service, "is_prepared", not_seen)
        for item in items:
            r = await _prepare(client, code, item)
            assert r.status_code == 409 and r.json()["detail"] == "already_prepared"
    assert len((await client.get(f"{API}/parent/assignments", headers=_parent(code))).json()) == 2
    async with SessionLocal() as db:
        assert len((await db.scalars(select(LearningRequest))).all()) == 2


async def test_the_learner_sees_where_a_task_came_from(client, school, sanitizer, generations):
    today = bakalari_service.school_today()
    school.homeworks = [_homework("h1", "Slovní druhy", today + timedelta(days=2))]
    child, pid = await _new_profile(client)
    code = await _parent_code(client, child)
    await client.post(f"{API}/parent/bakalari", headers=_parent(code),
                      json={"school_url": SCHOOL, "username": "jana", "password": PASSWORD})
    await _settle()
    mine = (await client.get(f"{API}/profiles/me/assignments", headers=child)).json()
    assert [(a["origin"], a["due_on"]) for a in mine] == [("homework", (today + timedelta(days=2)).isoformat())]


async def test_a_sync_never_holds_the_write_lock_while_a_model_reads(client, school, monkeypatch, tmp_path):
    """On a real (file) database: while the sanitizer reads an item — and when a generation makes its
    first write — nothing of the sync holds SQLite's write lock (SPEC §9)."""
    from sqlalchemy import event, update
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.db import session as session_mod
    from app.db.base import Base
    from app.models import ProfileSettings

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'real.db'}")

    @event.listens_for(engine.sync_engine, "connect")
    def _pragmas(dbapi_conn, _rec):  # noqa: ANN001
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=1000")  # fail fast instead of after 30 s
        cur.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    real = async_sessionmaker(engine, expire_on_commit=False)
    for mod in (session_mod, req_routes, bakalari_service):
        monkeypatch.setattr(mod, "SessionLocal", real)

    inner = _Sanitizer()
    saved: list[str] = []

    async def sanitizing(db, prompt, ctx, request_id, **kw):
        async with real() as other:  # another learner's save, while "the model" reads
            await other.execute(update(ProfileSettings).values(school_year=4))
            await other.commit()
        saved.append(request_id)
        return await inner(db, prompt, ctx, request_id, **kw)

    monkeypatch.setattr(sanitization_pkg, "sanitize_request", sanitizing)
    wrote: list[str] = []

    async def fake_run(request_id: str) -> None:  # the orchestrator's first move: a quick write
        async with real() as db:
            await db.execute(update(LearningRequest).where(LearningRequest.request_id == request_id)
                             .values(status="ready"))
            await db.commit()
        wrote.append(request_id)

    monkeypatch.setattr(req_routes, "run_generation", fake_run)
    today = bakalari_service.school_today()
    school.homeworks = [_homework(f"h{i}", f"Zlomky {i}", today + timedelta(days=1 + i)) for i in range(2)]
    try:
        await _connected(client, school)
        assert len(saved) == 2 and len(wrote) == 2
    finally:
        await engine.dispose()

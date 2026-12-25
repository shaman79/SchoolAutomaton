"""The school's Edookit, connected by a parent (SPEC §4 #19): the client against a fake Edookit and
Plus4U (no network; pages shaped like the portal's), and what differs from Bakaláři in the sync — exams,
and a parent's account that shows several children's homework together."""

from __future__ import annotations

import json
from datetime import date, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy import select

from app.core.security import decrypt_secret
from app.db.base import utcnow
from app.db.session import SessionLocal
from app.integrations import edookit
from app.integrations.school import (
    SchoolAuthFailed,
    SchoolBadAddress,
    SchoolExtraStep,
    SchoolUnavailable,
    is_weak,
)
from app.models import BakalariLink, ParentMail, ProfileSettings
from app.schemas.enums import Mode
from app.services import bakalari_service, parent_mail_service

from .test_bakalari import (  # noqa: F401 — fixtures
    PASSWORD,
    _all_text,
    _prepare,
    _settle,
    _status,
    generations,
    nothing_read_yet,
    sanitizer,
)
from .test_parent_access import _parent, _parent_code
from .test_progress_resume import _new_profile

API = "/api/v1"
SCHOOL = "https://zs-example.edookit.net"
HOST = "zs-example.edookit.net"
PLUS4U = "uuidentity.plus4u.net"
MARKER = "XYZZY-ZADANI"
USER = "jana@example.cz"


# --------------------------------------------------------------------------- pages like the portal's
def _d(day: date) -> str:
    return f"{day.day}.&thinsp;{day.month}."


def _course_p(subject: str, course: str) -> str:
    return f'<p>\n {subject}<span class="link_info">{course}</span>\n</p>' if course else ""


def _row(id_: int, title: str, text: str, when: str, *, subject="Matematika", course="M - 6.A", created="",
         percent: int | None = 0, kind="assignments", extra_c1="") -> str:
    heading = f"{course} ({subject}) - {title}" if kind == "assignments" and course else title
    c3 = "" if percent is None else (
        f'<li class="c3"><h3 class="responsive-label">Postup</h3>{percent}&nbsp;%<label><input type="checkbox">'
        "</label></li>"
    )
    return f"""
    <div class="cssHack-box"><ul class="anyCourse {'' if percent == 100 else 'incomplete'} table_row  "
        onclick="window.location.href = '/{kind}/detail?assignment={id_}'">
      <li class="c1"><h3 class="responsive-label">Termín</h3><p><b>{when}</b></p>{_course_p(subject, course)}{extra_c1}</li>
      <li class="c2"><h3 class="responsive-label">Popis</h3>
        <p><div class="bold"><a class="unread" href="/{kind}/detail?assignment={id_}"> {heading} </a></div></p>
        <p></p><p>{text}</p></li>
      {c3}
      <li class="c4"><h3 class="responsive-label">Vytvořeno</h3><div class="smaller"><p><b>Učitelka A</b></p>
        <p>{created or "Včera, <span>10:00</span>"}</p></div></li>
    </ul></div>"""


_LABELS = '<ul class="unclickable gridLabel table_row"><li class="c1"><h3>Termín</h3></li></ul>'


def homework_page(*rows: str) -> str:
    return f"""<html><body><a href="/user/logout">Odhlásit se</a><section class="content">
      <h2 class="heading">Úkoly na dnešek</h2><div class="boxes1"><p><em>Žádné úkoly</em></p></div>
      <h2 class="heading">Nadcházející úkoly</h2><div class="boxes1">{_LABELS}{''.join(rows)}</div>
      </section></body></html>"""


def exams_page(*rows: str) -> str:
    return f"""<html><body><a href="/user/logout">Odhlásit se</a><section class="content">
      <h2>Nadcházející písemky, zkoušení</h2><div class="boxes1">{_LABELS}{''.join(rows)}</div>
      </section></body></html>"""


def _exam(id_: int, title: str, text: str, day: date, **kw) -> str:
    when = f'{_d(day)}, od <span class="date_time">8:00</span> do <span class="date_time">8:45</span>'
    return _row(id_, title, text, when, kind="exams", percent=None, extra_c1="<p>Malá písemka</p>Písemná práce", **kw)


def _mark(id_: int, mark: str, topic: str, on: date, *, subject="Český jazyk", course="Čj - 6.A") -> str:
    return f"""
    <div class="cssHack-box"><ul class="anyCourse table_row  "
        onclick="window.location.href = '/evaluation/detail?evaluationId={id_}'">
      <li class="c1"><h3 class="responsive-label">Předmět a téma</h3>
        <p><a href="/courses/detail?courseId=5">{subject}</a> <span class="link_info"> {course} </span></p>
        <div class="bold"><a href="/evaluation/detail?evaluationId={id_}"><strong><p>Obecné hodnocení</p>
          <p>{topic}</p></strong></a></div></li>
      <li class="c2"><h3 class="responsive-label">Hodnocení</h3>
        <p><span class="evaluation"><span title="Váha: 1">{mark}</span></span></p></li>
      <li class="c3"><h3 class="responsive-label">Vytvořeno</h3><div class="smaller"><p><b>Učitelka A</b></p>
        <p>St {_d(on)}&thinsp;{on.year}</p></div></li>
    </ul></div>"""


def marks_page(*rows: str) -> str:
    return f"""<html><body><a href="/user/logout">Odhlásit</a><section class="content"><div class="boxes1">
      <h3 class="termHeading">1. pololetí 26/27</h3><div id="shownSelector1">{_LABELS}{''.join(rows)}</div>
      </div></section></body></html>"""


# --------------------------------------------------------------------------- a fake Edookit + Plus4U
class FakeEdookit:
    def __init__(self) -> None:
        self.pages = {"/assignments/": homework_page(), "/exams/": exams_page(), "/evaluation/listing": marks_page()}
        self.remembered = 0  # the "remember me" cookie Plus4U accepts now is p<n>; 0 = none
        self.session: str | None = None  # Edookit's own session, once the start page was visited
        self.silent_error: str | None = None  # what Plus4U answers to prompt=none instead of a code
        self.password_answer: httpx.Response | None = None
        self.knows_account = True
        self.down = False
        self.maintenance = False  # the school's own pages, once Plus4U has let the parent in
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            raise httpx.ConnectError("down", request=request)
        cookies = dict(c.split("=", 1) for c in request.headers.get("Cookie", "").split("; ") if c)
        handle = {PLUS4U: self._plus4u, HOST: self._school}.get(request.url.host)
        return handle(request, cookies) if handle else httpx.Response(404, text="nic")

    def _plus4u(self, request: httpx.Request, cookies: dict) -> httpx.Response:
        assert "PHPSESSID" not in cookies  # the school's session is the school's only
        path, query = request.url.path, request.url.params
        callback = f"{SCHOOL}/user/oidc-login-callback"
        if path.endswith("/oidc/auth"):
            assert query["client_id"] == "c1" and query["redirect_uri"] == callback
            if query.get("prompt") != "none":
                return httpx.Response(302, headers={"Location": f"https://{PLUS4U}/login?state=srv&clientId=c1"})
            if self.silent_error:
                return httpx.Response(302, headers={"Location": f"{callback}?error={self.silent_error}"})
            if cookies.get("uoid.ps") != f"p{self.remembered}":
                return httpx.Response(302, headers={"Location": f"https://{PLUS4U}/login?state=srv"})
            return self._remember(f"{callback}?code=X&state=srv")
        if path.endswith("/authPassword/authenticate"):
            if self.password_answer:
                return self.password_answer
            body = json.loads(request.content)
            assert body["rememberMe"] is True and body["state"] == "srv"
            if (body["username"], body["password"]) != (USER, PASSWORD):
                return httpx.Response(401, json={})
            return self._remember(f"https://{PLUS4U}/continue")
        if path == "/continue":
            return httpx.Response(302, headers={"Location": f"{callback}?code=X&state=srv"})
        return httpx.Response(200, text="přihlášení")

    def _remember(self, to: str) -> httpx.Response:
        self.remembered += 1
        cookie = f"uoid.ps=p{self.remembered}; Path=/; Max-Age=2592000; Secure; HttpOnly; SameSite=None; Partitioned"
        return httpx.Response(302, headers=[("Location", to), ("Set-Cookie", cookie), ("Set-Cookie", "uoid.s=s; Path=/")])

    def _school(self, request: httpx.Request, cookies: dict) -> httpx.Response:
        assert not any(name.startswith("uoid") for name in cookies)  # Plus4U's cookies are Plus4U's only
        path = request.url.path
        if path == "/user/login":
            return httpx.Response(200, text='<script>x = {uu_app_oidc_providers_oidcg02_client_id: "c1"}</script>',
                                  headers={"Set-Cookie": "PHPSESSID=new; Path=/"})
        if self.maintenance:
            return httpx.Response(503, text="údržba")
        if path == "/user/oidc-login-callback":
            assert parse_qs(urlsplit(str(request.url)).query)["code"] == ["X"]
            return httpx.Response(302, headers={"Location": "/overview/updates" if self.knows_account else "/user/login"})
        if path == "/":
            self.session = cookies.get("PHPSESSID")
            return httpx.Response(200, text="nástěnka")
        if path == "/overview/updates":
            return httpx.Response(200, text="nástěnka")
        if self.session is None or cookies.get("PHPSESSID") != self.session:
            return httpx.Response(302, headers={"Location": "/user/login"})
        page = self.pages.get(path)
        return httpx.Response(200, text=page) if page else httpx.Response(404)


@pytest.fixture
def school(monkeypatch):
    fake = FakeEdookit()
    monkeypatch.setattr(edookit, "_transport", httpx.MockTransport(fake.handler))
    return fake


async def _connected(client, school_year: int | None = 6) -> tuple[str, int]:
    child, pid = await _new_profile(client)
    code = await _parent_code(client, child)
    async with SessionLocal() as db:
        settings = await db.scalar(select(ProfileSettings).where(ProfileSettings.profile_id == pid))
        settings.school_year = school_year
        await db.commit()
    r = await _connect(client, code)
    assert r.status_code == 200, r.text
    await _settle()
    return code, pid


async def _connect(client, code, **over):
    body = {"system": "edookit", "school_url": "zs-example", "username": USER, "password": PASSWORD, **over}
    return await client.post(f"{API}/parent/bakalari", headers=_parent(code), json=body)


async def _tasks(client, code) -> list[dict]:
    return (await client.get(f"{API}/parent/assignments", headers=_parent(code))).json()


# --------------------------------------------------------------------------- the client
@pytest.mark.parametrize(
    "typed",
    ["zs-example", "ZS-Example.edookit.net", "https://zs-example.edookit.net/user/login?x=1", " zs-example.edookit.net/ "],
)
def test_the_school_from_whatever_the_parent_typed(typed):
    assert edookit.normalize_school(typed) == SCHOOL


@pytest.mark.parametrize(
    "typed",
    ["", "zs example", "https://edookit.com", "zs-example.cz", "https://zs-example.edookit.net.evil.com/",
     "a.b.edookit.net", "www.edookit.net", "https://u:p@zs-example.edookit.net", "127.0.0.1", "ftp://zs-example"],
)
def test_only_a_school_s_edookit_is_ever_called(typed):
    with pytest.raises(SchoolBadAddress):
        edookit.normalize_school(typed)


async def _refresh(stored: str, client: edookit.EdookitClient | None = None) -> str:
    """Renew the sign-in; what was handed over to store."""
    kept: list[str] = []

    async def keep(renewed: str) -> None:
        kept.append(renewed)

    if client is not None:
        await client.refresh(stored, keep)
    else:
        async with edookit.EdookitClient(SCHOOL) as ek:
            await ek.refresh(stored, keep)
    (renewed,) = kept
    return renewed


async def test_sign_in_then_renewal_without_the_password(school):
    async with edookit.EdookitClient(SCHOOL) as ek:
        stored = await ek.login(USER, PASSWORD)
    assert PASSWORD not in stored and USER not in stored and "PHPSESSID" not in stored
    school.session = None
    school.requests.clear()
    async with edookit.EdookitClient(SCHOOL) as ek:
        renewed = await _refresh(stored, ek)
        assert await ek.homeworks(date(2026, 11, 6)) == []
    assert renewed != stored and not any(r.method == "POST" for r in school.requests)


async def test_what_a_sign_in_can_fail_on(school):
    async def login(password=PASSWORD):
        async with edookit.EdookitClient(SCHOOL) as ek:
            return await ek.login(USER, password)

    with pytest.raises(SchoolAuthFailed):
        await login("spatne")
    school.knows_account = False  # right for Plus4U, but not an account of this school
    with pytest.raises(SchoolAuthFailed):
        await login()
    school.knows_account = True
    for answer in (httpx.Response(200, json={"otpRequired": True}), httpx.Response(403, text="captcha")):
        school.password_answer = answer
        with pytest.raises(SchoolExtraStep):
            await login()
    school.password_answer = httpx.Response(503)
    with pytest.raises(SchoolUnavailable):
        await login()


async def test_the_sign_in_never_leaves_edookit_and_plus4u(school):
    school.password_answer = httpx.Response(302, headers={"Location": "https://evil.example/continue"})
    async with edookit.EdookitClient(SCHOOL) as ek:
        with pytest.raises(SchoolUnavailable):
            await ek.login(USER, PASSWORD)
    assert {r.url.host for r in school.requests} == {HOST, PLUS4U}


async def test_only_plus4u_saying_so_ends_the_sign_in(school):
    async with edookit.EdookitClient(SCHOOL) as ek:
        stored = await ek.login(USER, PASSWORD)

    school.silent_error = "temporarily_unavailable"
    with pytest.raises(SchoolUnavailable):
        await _refresh(stored)
    school.silent_error = "login_required"
    with pytest.raises(SchoolAuthFailed):
        await _refresh(stored)
    school.silent_error, school.remembered = None, 99  # forgotten: Plus4U shows its sign-in page
    with pytest.raises(SchoolAuthFailed):
        await _refresh(stored)
    with pytest.raises(SchoolAuthFailed):
        await _refresh("nesmysl")


# --------------------------------------------------------------------------- the pages
TODAY = date(2026, 12, 20)


def test_homework_is_read():
    first = _row(1, "Domácí úkol", "Zlomky,<br>uč. str. 45 <a href='https://x.cz/a'>odkaz</a><!-- nic -->",
                 "do 5.&thinsp;1., <span>9:30</span>", created="Pá 18.&thinsp;12.&thinsp;2026, <span>15:41</span>")
    page = homework_page(
        first,
        _row(2, "Slovíčka", "Unit 3", "do zítra", percent=100, subject="Anglický jazyk", course="Aj 2 - VI.B"),
        _row(3, "Kaštany", "Přinést", "do 22. 12.", subject="", course=""),
        first,  # an item can stand in two of the page's lists
    )
    one, two, three = edookit.parse_homeworks(page, TODAY, HOST)
    assert (one.id, one.subject, one.content) == (f"{HOST}/1", "Matematika", "Zlomky,\nuč. str. 45 odkaz")
    assert one.due_on == date(2027, 1, 5) and not one.done and one.class_year == 6  # the next January
    assert (two.content, two.due_on, two.done, two.class_year) == ("Slovíčka\nUnit 3", date(2026, 12, 21), True, 6)
    assert (three.subject, three.content, three.class_year) == ("", "Kaštany\nPřinést", None)


def test_exams_and_marks_are_read():
    (exam,) = edookit.parse_exams(exams_page(_exam(7, "Zlomky", "Sčítání", date(2027, 1, 7))), TODAY, HOST)
    assert (exam.kind, exam.content, exam.due_on, exam.done) == ("exam", "Zlomky\nSčítání", date(2027, 1, 7), False)
    weak, verbal = edookit.parse_marks(
        marks_page(_mark(8, "3-", "Vyjmenovaná slova", date(2026, 12, 18)), _mark(9, "Výborně!", "Rytmus", date(2026, 12, 1))),
        TODAY, HOST,
    )
    assert (weak.subject, weak.caption, weak.text, weak.marked_on) == (
        "Český jazyk", "Vyjmenovaná slova", "3-", date(2026, 12, 18))
    assert is_weak(weak) and not is_weak(verbal) and weak.class_year == 6


def test_a_test_entered_long_before_is_this_year_s():
    """The portal leaves out the current year — also for a test entered in the last one."""
    row = _exam(7, "Zlomky", "", date(2027, 5, 10), created="Čt 10.&thinsp;9.&thinsp;2026, <span>10:00</span>")
    (exam,) = edookit.parse_exams(exams_page(row), date(2027, 4, 28), HOST)
    assert (exam.set_on, exam.due_on) == (date(2026, 9, 10), date(2027, 5, 10))


def test_a_changed_page_is_trouble_not_an_empty_list():
    unreadable = homework_page("<ul class='table_row'><li>jinak</li></ul>")
    for parse, page in (
        (edookit.parse_homeworks, "<html><body>Údržba</body></html>"), (edookit.parse_homeworks, unreadable),
        (edookit.parse_exams, "<p>x</p>"), (edookit.parse_marks, "<p>x</p>"), (edookit.parse_marks, ""),
    ):
        with pytest.raises(SchoolUnavailable):
            parse(page, TODAY, HOST)
    assert edookit.parse_homeworks(homework_page(), TODAY, HOST) == []


@pytest.mark.parametrize(
    ("course", "year"),
    [("Aj 2 - I.B", 1), ("M - 6.A", 6), ("M T - 9. C", 9), ("Čj - 6B", 6), ("Hudební výchova", None), ("Aj - 2", None),
     ("Tv - 1. skupina", None), ("Aj - Unit 3", None), ("", None), ("Kroužek - XII.A", None)],
)
def test_the_class_year_in_a_course_s_label(course, year):
    assert edookit.class_year(course) == year


# --------------------------------------------------------------------------- connecting and syncing
async def test_homework_exams_and_weak_marks_become_tasks(client, school, sanitizer, generations):  # noqa: F811
    today = bakalari_service.school_today()
    soon, later = today + timedelta(days=2), today + timedelta(days=5)
    school.pages["/assignments/"] = homework_page(
        _row(1, "Domácí úkol", f"Sčítání zlomků {MARKER}", f"do {_d(soon)}"),
        _row(2, "Domácí úkol", "Slovní druhy", f"do {_d(soon)}", percent=100),
        _row(3, "Projekt", "Vesmír", f"do {_d(today + timedelta(days=60))}"),
    )
    school.pages["/exams/"] = exams_page(_exam(1, "Hustota", "", later, subject="Fyzika", course="F - 6.A"),
                                         _exam(4, "Dnešní", "Látka", today))
    school.pages["/evaluation/listing"] = marks_page(_mark(1, "4", "Vyjmenovaná slova", today), _mark(2, "1", "Diktát", today))
    code, pid = await _connected(client)

    assert sorted((t["origin"], t["mode"], t["due_on"]) for t in await _tasks(client, code)) == [
        ("exam", "test", later.isoformat()), ("homework", "study", soon.isoformat()), ("mark", "test", None)]
    assert len(generations) == 3
    assert "Zápis učitele v předmětu Fyzika: Hustota" in sanitizer.prompts
    status = await _status(client, code)
    assert (status["system"], status["school"], status["state"], status["prepared"]) == ("edookit", HOST, "ok", 3)
    assert [w["hold"] for w in status["waiting"]] == ["done"]  # nothing of today's exam or the far-off project

    async with SessionLocal() as db:
        link = await db.scalar(select(BakalariLink).where(BakalariLink.profile_id == pid))
        assert f"p{school.remembered}" in decrypt_secret(link.token_encrypted)  # the latest one
    stored = await _all_text()
    assert all(secret not in stored for secret in (PASSWORD, USER, MARKER, "uoid.ps"))

    await bakalari_service.sync_now(pid)  # nothing twice
    assert len(await _tasks(client, code)) == 3
    child_view = (await client.get(f"{API}/parent/summary?days=7", headers=_parent(code))).json()
    assert child_view["tasks"]["open"] == 3


async def test_a_sibling_s_homework_waits_for_the_parent(client, school, sanitizer, generations):  # noqa: F811
    """A parent's account shows all their children's homework together: only the learner's own class's is
    prepared by itself."""
    soon = bakalari_service.school_today() + timedelta(days=2)
    when = f"do {_d(soon)}"
    school.pages["/assignments/"] = homework_page(
        _row(1, "Domácí úkol", "Zlomky", when, course="M - 6.A"),
        _row(2, "Domácí úkol", "Sčítání do dvaceti", when, course="M - 1.C"),
        _row(3, "Domácí úkol", "Příroda na podzim", when, subject="", course=""),
    )
    school.pages["/exams/"] = exams_page(_exam(5, "Slabiky", "", soon, subject="Český jazyk", course="Čj - 1.C"))
    code, _ = await _connected(client)
    assert sanitizer.prompts == ["Zápis učitele v předmětu Matematika: Zlomky"]
    waiting = (await _status(client, code))["waiting"]
    assert sorted((w["text"], w["hold"]) for w in waiting) == [
        ("Příroda na podzim", "other_class"), ("Slabiky", "other_class"), ("Sčítání do dvaceti", "other_class")]

    # The parent knows better: any of them can be prepared by hand, an exam too.
    exam = next(w for w in waiting if w["kind"] == "exam")
    r = await _prepare(client, code, exam)
    assert r.status_code == 200, r.text
    assert (r.json()["assignment"]["origin"], r.json()["assignment"]["due_on"]) == ("exam", soon.isoformat())
    assert len((await _status(client, code))["waiting"]) == 2


@pytest.mark.parametrize(
    ("years", "school_year", "own"),
    [({6}, 6, 6), ({6, 1}, 6, 6), ({1}, 10, 1), ({1, 6}, None, None), ({6}, None, 6), ({3}, 6, None),
     ({1, 5}, 10, None), ({2, 9}, 9, 9), ({1}, 6, None), ({4}, 9, None), (set(), 6, None)],
)
def test_which_class_is_the_learner_s(years, school_year, own):
    """A secondary school's 1.A can be the tenth school year; a first grader's class is never taken for a
    sixth grader's. In doubt, none is."""
    assert bakalari_service._own_class_year(years, school_year) == own


async def test_labels_without_a_class_leave_everything_to_the_parent(client, school, sanitizer, generations):  # noqa: F811
    when = f"do {_d(bakalari_service.school_today() + timedelta(days=2))}"
    school.pages["/assignments/"] = homework_page(
        _row(1, "Domácí úkol", "Zlomky", when, course="M - Prima A"),
        _row(2, "Domácí úkol", "Rovnice", when, course="M - Kvarta A"),
    )
    code, _ = await _connected(client)
    assert sanitizer.prompts == []
    assert [w["hold"] for w in (await _status(client, code))["waiting"]] == ["other_class"] * 2


async def test_connecting_says_what_is_wrong(client, school):
    child, _ = await _new_profile(client)
    code = await _parent_code(client, child)
    for over, answer, detail in (
        ({"password": "x"}, 400, "bakalari_login_failed"),
        ({"school_url": "https://evil.example"}, 400, "bakalari_bad_address"),
        ({"system": "jiny"}, 422, None),
    ):
        r = await _connect(client, code, **over)
        assert r.status_code == answer and (detail is None or r.json()["detail"] == detail)
    school.password_answer = httpx.Response(200, json={})
    assert (await _connect(client, code)).json()["detail"] == "bakalari_extra_step"
    school.down = True
    r = await _connect(client, code)
    assert r.status_code == 502 and r.json()["detail"] == "bakalari_unreachable"


async def test_an_outage_is_tried_again_and_an_ended_sign_in_told(client, school, sanitizer, generations, monkeypatch):  # noqa: F811
    sent: list = []

    async def fake_send(to, mail):
        sent.append(mail)

    monkeypatch.setattr(parent_mail_service, "send_mail", fake_send)
    code, pid = await _connected(client)
    async with SessionLocal() as db:
        db.add(ParentMail(profile_id=pid, address="rodic@example.cz", language="cs", time_zone="Europe/Prague",
                          confirmed_at=utcnow()))
        await db.commit()
    school.down = True
    await bakalari_service.sync_now(pid)
    assert (await _status(client, code))["state"] == "unreachable" and sent == []
    school.down = False
    # Plus4U has handed out a new sign-in, then the school's own pages fail: the new one is kept.
    school.maintenance = True
    await bakalari_service.sync_now(pid)
    assert (await _status(client, code))["state"] == "unreachable" and sent == []
    school.maintenance = False
    await bakalari_service.sync_now(pid)
    assert (await _status(client, code))["state"] == "ok"

    # A module the school doesn't use is no trouble. A page that changed is: the parent is told, and
    # what could be read still counts.
    exams = school.pages.pop("/exams/")
    await bakalari_service.sync_now(pid)
    assert (await _status(client, code))["state"] == "ok"
    ok_at = (await _status(client, code))["last_ok_at"]
    school.pages["/exams/"] = "<html>jinak</html>"
    soon = bakalari_service.school_today() + timedelta(days=2)
    school.pages["/assignments/"] = homework_page(_row(1, "Domácí úkol", "Zlomky", f"do {_d(soon)}"))
    await bakalari_service.sync_now(pid)
    status = await _status(client, code)
    assert (status["state"], status["last_ok_at"], status["prepared"]) == ("unreachable", ok_at, 1)
    school.pages["/exams/"] = exams
    await bakalari_service.sync_now(pid)
    assert (await _status(client, code))["state"] == "ok"

    school.remembered = 99
    await bakalari_service.sync_now(pid)
    await bakalari_service.sync_now(pid)
    assert (await _status(client, code))["state"] == "login_needed"
    assert [mail.heading for mail in sent] == ["Přihlaste se znovu do Edookitu"]


def test_the_evening_note_words_an_exam():
    words = parent_mail_service._Words("cs", 6, "cz")
    assert words("exam", day=words.day(date(2026, 12, 22))) == "písemka nebo zkoušení, út 22. 12."


def test_an_exam_is_a_test_from_tomorrow_on():
    page = exams_page(_exam(1, "Zlomky", "", TODAY), _exam(2, "Hustota", "", TODAY + timedelta(days=1)))
    (cand,) = bakalari_service.homework_candidates(edookit.parse_exams(page, TODAY, HOST), TODAY)
    assert (cand.kind, cand.mode, cand.body, cand.due_on) == ("exam", Mode.TEST, "Hustota", TODAY + timedelta(days=1))

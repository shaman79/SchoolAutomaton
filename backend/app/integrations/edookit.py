"""A read-only client for Edookit, a school system used by Czech schools: sign in, keep the sign-in
alive, read homework, announced tests and marks.

Edookit has no API for parents: its REST API works only with access a school's administrator sets up
(edookit.com/sluzby-api). So this signs in the way a browser does — through Plus4U, the identity
service Edookit uses (OpenID Connect) — and reads the pages a parent or pupil sees. That is NOT an
official interface: a change to the pages can break the reading until it is adapted. A page that no
longer looks as expected becomes ``SchoolUnavailable``, never a crash, and never "no homework".

The sign-in flow and the pages' structure are known from pyedookit (github.com/TFoxik/pyedookit, MIT,
© 2026 TFoxik), whose parsers and anonymised captures this follows. Not taken as a dependency: it
would see parents' passwords. What nobody has verified there is lenient here too (rows of tests, marks
that aren't a number).

Untrusted on both ends:
- The parent only names the school; the server calls nothing but https hosts of Edookit and Plus4U,
  on every hop of the sign-in (``_check_hop``).
- What comes back is teacher-written free text. It reaches a model only through the sanitizer.

The password is used for one sign-in and never kept; what the caller stores (encrypted) is Plus4U's
"remember me" cookies. They last about 30 days from the sign-in, then the parent signs in again.
Only list pages are read: opening an item's own page would mark it as read in Edookit."""

from __future__ import annotations

import asyncio
import json
import re
import secrets
from collections.abc import Awaitable, Callable
from datetime import date, timedelta
from http.cookiejar import Cookie
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx
import lxml.html

from .school import (
    MAX_RESPONSE_BYTES,
    Homework,
    Mark,
    SchoolAuthFailed,
    SchoolBadAddress,
    SchoolExtraStep,
    SchoolPartOff,
    SchoolUnavailable,
    clean_text,
)

_USER_AGENT = "SchoolAutomaton/1.0"
_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
_MAX_HOPS = 8
_DOMAIN = "edookit.net"
_ALLOWED_HOSTS = (".edookit.net", ".plus4u.net")
_PLUS4U_HOST = "uuidentity.plus4u.net"
_PLUS4U = f"https://{_PLUS4U_HOST}/uu-oidc-maing02/bb977a99f4cc4c37a2afce3fd599d0a7"

_HOMEWORK_PATH = "/assignments/"
_EXAMS_PATH = "/exams/"
_MARKS_PATH = "/evaluation/listing"

# Each school's sign-in page carries its own Plus4U client id in an inline script.
_CLIENT_ID = re.compile(r"uu_app_oidc_providers_oidcg02_client_id\s*:\s*['\"]([^'\"]{1,200})['\"]")
# OpenID Connect Core 3.1.2.6: the answers to prompt=none that mean "the user has to sign in again".
# Any other error says nothing about the sign-in itself: it is tried again later.
_LOGIN_NEEDED = {"login_required", "interaction_required", "consent_required", "account_selection_required"}

# Tests swap this: a MockTransport instead of the network.
_transport: httpx.AsyncBaseTransport | None = None


# --------------------------------------------------------------------------- the school's address
def normalize_school(raw: str) -> str:
    """``https://<school>.edookit.net`` from whatever the parent typed: the address of any page of
    their school's Edookit, its host, or just the school's name in it. Raises ``SchoolBadAddress``."""
    text = (raw or "").strip().lower()
    if not text or len(text) > 300 or any(c.isspace() for c in text):
        raise SchoolBadAddress("empty or malformed address")
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
        host = parts.hostname or ""
    except ValueError as exc:
        raise SchoolBadAddress("malformed address") from exc
    if parts.scheme not in ("https", "http") or parts.username or parts.password:
        raise SchoolBadAddress("not a school's address")
    school = host.removesuffix(f".{_DOMAIN}")
    # One host-name label: anything else would point somewhere other than a school's Edookit.
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", school) or school == "www":
        raise SchoolBadAddress("not a school's Edookit")
    return f"https://{school}.{_DOMAIN}"


def _check_hop(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https" or not (parts.hostname or "").endswith(_ALLOWED_HOSTS):
        raise SchoolUnavailable(f"Edookit pointed to an unexpected address ({parts.hostname})")


def _query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


# --------------------------------------------------------------------------- the client
class EdookitClient:
    """One conversation with one school's Edookit. Use as ``async with EdookitClient(url) as ek``.
    ``login`` or ``refresh`` first; both hand over what to store for the next ``refresh``."""

    def __init__(self, school: str) -> None:
        self.base = normalize_school(school)
        self.host = urlsplit(self.base).hostname or ""
        self._http: httpx.AsyncClient | None = None

    async def __aenter__(self) -> EdookitClient:
        self._http = httpx.AsyncClient(
            timeout=_TIMEOUT,
            follow_redirects=False,
            headers={"User-Agent": _USER_AGENT, "Accept": "text/html,application/json"},
            transport=_transport,
        )
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    async def _send(self, method: str, url: str, **kwargs: Any) -> tuple[int, str, str | None]:
        """One request: (status, body, absolute redirect target or None)."""
        assert self._http is not None, "use EdookitClient as an async context manager"
        _check_hop(url)
        try:
            async with self._http.stream(method, url, **kwargs) as resp:
                body = bytearray()
                async for chunk in resp.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise SchoolUnavailable("Edookit's answer is far too large")
                location = resp.headers.get("Location")
                target = urljoin(str(resp.url), location) if location else None
                return resp.status_code, bytes(body).decode("utf-8", "replace"), target
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise SchoolUnavailable(f"can't reach Edookit ({type(exc).__name__})") from exc

    async def _follow(self, url: str) -> str:
        """GET with its redirects, each hop checked; the address it ends at."""
        for _ in range(_MAX_HOPS):
            status_code, _body, target = await self._send("GET", url)
            if not 300 <= status_code < 400 or not target:
                if status_code >= 400:
                    raise SchoolUnavailable(f"Edookit's sign-in answered {status_code}")
                return url
            url = target
        raise SchoolUnavailable("too many redirects while signing in to Edookit")

    # ---- signing in
    async def _authorize(self, *, silent: bool) -> tuple[int, str | None, dict[str, str]]:
        """Open the OpenID Connect sign-in for this school: (status, redirect target, parameters)."""
        status_code, page, _ = await self._send("GET", f"{self.base}/user/login")
        found = _CLIENT_ID.search(page)
        if found is None:
            # No such school answers 404 or a page without a sign-in; a running one during
            # maintenance looks the same, so only a first sign-in calls it a bad address.
            if silent or status_code >= 500:
                raise SchoolUnavailable(f"the school's Edookit has no sign-in page now ({status_code})")
            raise SchoolBadAddress("no Edookit sign-in at this address")
        params = {
            "response_type": "code",
            "client_id": found.group(1),
            "redirect_uri": f"{self.base}/user/oidc-login-callback",
            "scope": "openid",
            "state": secrets.token_urlsafe(16),
        }
        if silent:
            params["prompt"] = "none"
        status_code, _, target = await self._send("GET", f"{_PLUS4U}/oidc/auth", params=params)
        return status_code, target, params

    async def _finish(self, callback: str) -> bool:
        """Hand Plus4U's code to the school; False when it doesn't let the account in. The extra visit
        to the start page is what a browser does — without it most pages stay empty."""
        for url in (callback, f"{self.base}/"):
            ended = urlsplit(await self._follow(url))
            if ended.hostname != self.host or ended.path.startswith("/user/login"):
                return False
        return True

    async def login(self, username: str, password: str) -> str:
        """Sign in with a Plus4U name and password. ``SchoolAuthFailed`` — they (or the school) don't
        fit; ``SchoolExtraStep`` — the account wants a second factor or a CAPTCHA."""
        status_code, target, params = await self._authorize(silent=False)
        if not target:
            raise SchoolUnavailable(f"Plus4U's sign-in answered {status_code}")
        # Plus4U continues under its own state; it is in the address of its sign-in page.
        given = _query(target)
        status_code, body, target = await self._send(
            "POST",
            f"{_PLUS4U}/authPassword/authenticate",
            json={
                "clientId": given.get("clientId", params["client_id"]),
                "state": given.get("state", params["state"]),
                "rememberMe": True,
                "realmCode": "uuIdentityPasswordAuthNRealm",
                "username": username,
                "password": password,
            },
        )
        if status_code in (400, 401):
            raise SchoolAuthFailed("Plus4U didn't accept the name or password")
        if status_code == 429 or status_code >= 500:
            raise SchoolUnavailable(f"Plus4U's sign-in answered {status_code}")
        if not target:
            try:
                data = json.loads(body)
            except ValueError:
                data = None
            next_url = data.get("redirectUrl") if isinstance(data, dict) else None
            if not isinstance(next_url, str) or not next_url:
                raise SchoolExtraStep("Plus4U wants another step")
            target = urljoin(_PLUS4U, next_url)
        status_code, _, target = await self._send("GET", target)
        if status_code >= 500:
            raise SchoolUnavailable(f"Plus4U's sign-in answered {status_code}")
        if not target or "code" not in _query(target):
            raise SchoolExtraStep("Plus4U wants another step")
        if not await self._finish(target):
            raise SchoolAuthFailed("the school's Edookit doesn't know this account")
        return self._dump()

    async def refresh(self, stored: str, keep: Callable[[str], Awaitable[None]]) -> None:
        """Sign in again from what ``login`` or the last ``refresh`` handed over, without the password.
        ``keep`` stores the renewed sign-in — before the school is visited: Plus4U may have used up the
        old one, and trouble at the school must not lose the new. ``SchoolAuthFailed`` only when Plus4U
        says a real sign-in is needed; any other trouble is ``SchoolUnavailable`` (tried again later) — an
        outage must not cost the parent a sign-in."""
        self._load(stored)
        status_code, target, _ = await self._authorize(silent=True)
        if not target:
            raise SchoolUnavailable(f"Plus4U's renewal answered {status_code}")
        answer = _query(target)
        # An error Plus4U hands back — or its own sign-in page instead of the way back to the school.
        if answer.get("error") in _LOGIN_NEEDED or urlsplit(target).hostname == _PLUS4U_HOST:
            raise SchoolAuthFailed("the Plus4U sign-in has expired")
        if "code" not in answer or "error" in answer:
            raise SchoolUnavailable(f"Plus4U's renewal failed ({answer.get('error', status_code)})")
        await keep(self._dump())
        if not await self._finish(target):
            raise SchoolUnavailable("the school's Edookit didn't take the renewed sign-in")

    # ---- what is stored: Plus4U's cookies only (Edookit's own session is made anew every time)
    def _dump(self) -> str:
        assert self._http is not None
        return json.dumps(
            [
                [c.name, c.value, c.domain, c.path, c.expires]
                for c in self._http.cookies.jar
                if f".{c.domain.lstrip('.')}".endswith(".plus4u.net")
            ]
        )

    def _load(self, stored: str) -> None:
        assert self._http is not None
        try:
            for name, value, domain, path, expires in json.loads(stored):
                self._http.cookies.jar.set_cookie(
                    Cookie(
                        version=0, name=name, value=value, port=None, port_specified=False,
                        domain=domain, domain_specified=domain.startswith("."),
                        domain_initial_dot=domain.startswith("."), path=path, path_specified=True,
                        secure=True, expires=expires, discard=expires is None, comment=None,
                        comment_url=None, rest={},
                    )
                )  # fmt: skip
        except (ValueError, TypeError, AttributeError) as exc:
            raise SchoolAuthFailed("the stored sign-in can't be read") from exc

    # ---- reading
    async def _page[T](self, path: str, parse: Callable[[str], T]) -> T:
        status_code, page, _ = await self._send("GET", f"{self.base}{path}")
        if status_code in (403, 404):
            raise SchoolPartOff(f"{path} answered {status_code}")
        if status_code != 200:
            raise SchoolUnavailable(f"{path} answered {status_code}")
        if "/user/login" in page and "/user/logout" not in page:
            raise SchoolUnavailable(f"{path} asked to sign in")
        return await asyncio.to_thread(parse, page)

    async def homeworks(self, today: date) -> list[Homework]:
        return await self._page(_HOMEWORK_PATH, lambda page: parse_homeworks(page, today, self.host))

    async def exams(self, today: date) -> list[Homework]:
        return await self._page(_EXAMS_PATH, lambda page: parse_exams(page, today, self.host))

    async def marks(self, today: date) -> list[Mark]:
        return await self._page(_MARKS_PATH, lambda page: parse_marks(page, today, self.host))


# --------------------------------------------------------------------------- reading the pages
def _has(name: str) -> str:
    """XPath: carries this CSS class."""
    return f"contains(concat(' ', normalize-space(@class), ' '), ' {name} ')"


_ROWS = f".//ul[{_has('table_row')} and not({_has('gridLabel')})]"
_COURSE_LINK = "starts-with(@href, '/courses/detail?')"
_ITEM_ID = re.compile(r"(?:assignment|evaluationId)=(\d{1,18})\b")
_PERCENT = re.compile(r"(\d{1,3})\s*%")
# The year is written only when it isn't this one; a near day is a word ("do 10. 11., 9:30", "Včera, 10:00").
_DAY = re.compile(
    r"\b(?P<word>včera|dnes|zítra)\b|\b(?P<day>\d{1,2})\.\s*(?P<month>\d{1,2})\.(?:\s*(?P<year>\d{4}))?",
    re.IGNORECASE,
)
_WORDS = {"včera": -1, "dnes": 0, "zítra": 1}
# The class in a course's label ("Aj 2 - I.B", "M - 6.A"): its year. Not a group ("Aj - 2", "1. skupina").
_CLASS = re.compile(r"\s*(?:(?P<number>\d{1,2})\.?|(?P<roman>[IVX]{1,4})\.)\s?[A-Z]{1,3}\b")
_ROMAN = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8, "IX": 9}


def _tree(page: str) -> Any:
    parser = lxml.html.HTMLParser(encoding="utf-8", remove_comments=True, remove_pis=True)
    try:
        return lxml.html.document_fromstring(page.encode(), parser=parser)
    except (ValueError, lxml.etree.LxmlError) as exc:
        raise SchoolUnavailable("an Edookit page can't be read") from exc


def _text(node: Any) -> str:
    return " ".join(" ".join(node.itertext()).split()) if node is not None else ""


def _first(node: Any, path: str) -> Any:
    found = node.xpath(path)
    return found[0] if found else None


def _day(text: str, today: date, *, after: date | None = None) -> date | None:
    """The first day in the text. Without a year: the first such day on or after ``after`` (homework is
    never due before it was set), else the one closest to today."""
    m = _DAY.search(text)
    if m is None:
        return None
    if m["word"]:
        return today + timedelta(days=_WORDS[m["word"].lower()])
    anchor = after or today
    years = [int(m["year"])] if m["year"] else [anchor.year - 1, anchor.year, anchor.year + 1]
    days = []
    for year in years:
        try:
            days.append(date(year, int(m["month"]), int(m["day"])))
        except ValueError:  # no such day (that year)
            continue
    if after is not None and not m["year"]:
        days = [d for d in days if d >= after]
    return min(days, key=lambda d: abs(d - anchor), default=None)


def class_year(course: str) -> int | None:
    """The year of the class a course belongs to, from its label: "Aj 2 - I.B" → 1."""
    m = _CLASS.match(course.rpartition(" - ")[2])
    if m is None:
        return None
    year = int(m["number"]) if m["number"] else _ROMAN.get(m["roman"], 0)
    return year if 1 <= year <= 9 else None


def _row_id(row: Any) -> str | None:
    link = _first(row, f".//div[{_has('bold')}]//a[@href]")
    for source in (row.get("onclick"), link.get("href") if link is not None else None):
        m = _ITEM_ID.search(source or "")
        if m:
            return m.group(1)
    return None


def _course(row: Any) -> tuple[str, str]:
    """(subject, the course's label) — both empty for an item without a course."""
    for p in row.xpath(f"./li[{_has('c1')}]/p[not(.//b)]"):
        label = _first(p, f".//span[{_has('link_info')}]")
        if label is not None:
            course = _text(label)
            return clean_text(_text(p).removesuffix(course), 80), clean_text(course, 80)
    return "", ""


def _parse_rows[T](page_rows: list[Any], read: Callable[[Any], T | None]) -> list[T]:
    """Read each row; rows that can't be are left out — but when none can, the page has changed."""
    items = [item for row in page_rows if (item := read(row)) is not None]
    if page_rows and not items:
        raise SchoolUnavailable("no row of an Edookit page could be read")
    return items


def _unique(items: list[Homework]) -> list[Homework]:
    """An item can stand in two of a page's lists (today's and recent)."""
    return list({item.id: item for item in items}.values())


def _assignment(row: Any, today: date, host: str, kind: str) -> Homework | None:
    item_id = _row_id(row)
    if item_id is None:
        return None
    subject, course = _course(row)
    created_cell = row.xpath(f"./li[{_has('c4')}]//p")
    set_on = _day(_text(created_cell[-1]), today) if created_cell else None
    when = _text(_first(row, f"./li[{_has('c1')}]/p/b"))

    # The heading ("Aj 2 - I.B (Anglický jazyk) - Slovíčka") without its course and the default title,
    # then everything below it.
    cell = _first(row, f"./li[{_has('c2')}]")
    link = _first(cell, f".//div[{_has('bold')}]//a") if cell is not None else None
    title = _text(link).removeprefix(f"{course} ({subject}) - ")
    parts = [] if title == "Domácí úkol" else [title]
    for child in cell if cell is not None else ():
        holds_title = link is not None and (child is link or link in child.iterdescendants())
        if child.tag == "h3" or holds_title:
            continue
        if isinstance(child.tag, str):
            parts.append(lxml.html.tostring(child, encoding="unicode", with_tail=False))
        parts.append(child.tail or "")

    percent = _PERCENT.search(_text(_first(row, f"./li[{_has('c3')}]")))
    if kind == "exam":
        due_on, done = _day(when, today), False  # may be entered long before it, or after it took place
    else:
        due_on = _day(when, today, after=set_on)
        done = int(percent[1]) >= 100 if percent else "incomplete" not in (row.get("class") or "").split()
    return Homework(
        id=f"{host}/{item_id}",  # Edookit numbers items per school
        subject=subject,
        content=clean_text("\n".join(clean_text(part) for part in parts)),
        set_on=set_on,
        due_on=due_on,
        done=done,
        kind=kind,
        class_year=class_year(course),
    )


def parse_homeworks(page: str, today: date, host: str) -> list[Homework]:
    """The page "Úkoly": today's, upcoming and recent homework."""
    tree = _tree(page)
    if _first(tree, f".//h2[{_has('heading')}]") is None:
        raise SchoolUnavailable("unexpected homework page")
    return _unique(_parse_rows(tree.xpath(_ROWS), lambda row: _assignment(row, today, host, "homework")))


def parse_exams(page: str, today: date, host: str) -> list[Homework]:
    """The page "Písemky, zkoušení": upcoming, today's and recent tests."""
    content = _first(_tree(page), f".//section[{_has('content')}]")
    if content is None or _first(content, f".//div[{_has('boxes1')}]") is None:
        raise SchoolUnavailable("unexpected tests page")
    return _unique(_parse_rows(content.xpath(_ROWS), lambda row: _assignment(row, today, host, "exam")))


def _mark(row: Any, today: date, host: str) -> Mark | None:
    item_id = _row_id(row)
    created_cell = row.xpath(f"./li[{_has('c3')}]//div[{_has('smaller')}]//p")
    marked_on = _day(_text(created_cell[-1]), today) if created_cell else None
    if item_id is None or marked_on is None:
        return None
    # The kind of mark ("Obecné hodnocení"), then the topic the teacher wrote.
    parts = [_text(p) for p in row.xpath(f"./li[{_has('c1')}]//div[{_has('bold')}]//p")]
    subject = _text(_first(row, f"./li[{_has('c1')}]//a[{_COURSE_LINK}]"))
    course = _text(_first(row, f"./li[{_has('c1')}]//span[{_has('link_info')}]"))
    return Mark(
        id=f"{host}/{item_id}",
        subject=clean_text(subject, 80),
        caption=clean_text(parts[1], 300) if len(parts) > 1 else "",
        theme="",
        type_note=clean_text(parts[0], 80) if parts else "",
        text=clean_text(_text(_first(row, f"./li[{_has('c2')}]//span[{_has('evaluation')}]")), 20),
        marked_on=marked_on,
        is_points=False,
        max_points=None,
        class_year=class_year(course),
    )


def parse_marks(page: str, today: date, host: str) -> list[Mark]:
    """The page "Výpis hodnocení": the marks of each term, newest first."""
    tree = _tree(page)
    if _first(tree, f".//h3[{_has('termHeading')}]") is None and _first(tree, ".//*[@id='filterAll']") is None:
        raise SchoolUnavailable("unexpected marks page")
    return _parse_rows(tree.xpath(_ROWS), lambda row: _mark(row, today, host))

"""A read-only client for Bakaláři, the school system most Czech schools use: sign in, keep the
sign-in alive, read homework and marks.

This is the API the Bakaláři OnLine mobile app talks to (API v3), as documented by the community
(github.com/bakalari-api/bakalari-api-v3) — NOT an official interface for other apps. Bakaláři may
change it in any release, so every answer is parsed leniently: anything unexpected becomes
``BakalariUnavailable``, never a crash, and a field that went missing just reads as empty.

Untrusted on both ends:
- The school's address is typed by a parent, so the server only ever calls a public https host —
  never this machine or the local network (``check_public_host``, before every connection; no
  redirects are followed).
- What comes back (homework text, mark captions) is teacher-written free text. It reaches a model
  only through the sanitizer, like a learner's own prompt (SPEC §3).

The username and password are used for one sign-in and never kept; the refresh token that sign-in
returns is what the caller stores (encrypted)."""

from __future__ import annotations

import asyncio
import html
import ipaddress
import json
import re
import socket
import time
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

# The mobile app's client id — the only one the sign-in endpoint is known to accept.
_CLIENT_ID = "ANDR"
_USER_AGENT = "SchoolAutomaton/1.0"
_TIMEOUT = httpx.Timeout(20.0, connect=10.0)
# A school's whole homework/marks answer is a few hundred kB at most; anything far larger is not it.
_MAX_RESPONSE_BYTES = 3_000_000
# Bakaláři's public school directory (the list the mobile app offers when you pick a school).
DIRECTORY_URL = "https://sluzby.bakalari.cz/api/v1/municipality"

# Tests swap these: a MockTransport instead of the network, and a resolver that needs no DNS.
_transport: httpx.AsyncBaseTransport | None = None


class BakalariError(Exception):
    """Base class: something about talking to Bakaláři didn't work."""


class BakalariBadAddress(BakalariError):
    """Not a usable school address (not https, not a public host, malformed)."""


class BakalariAuthFailed(BakalariError):
    """Wrong username/password — or the stored sign-in is no longer accepted (sign in again)."""


class BakalariUnavailable(BakalariError):
    """The school's server can't be reached, or answered something unexpected. Trying later may work."""


@dataclass(frozen=True)
class Tokens:
    access_token: str
    refresh_token: str


@dataclass(frozen=True)
class Homework:
    id: str
    subject: str
    content: str  # cleaned teacher text (untrusted)
    set_on: date | None
    due_on: date | None
    done: bool  # done / finished / closed — nothing left to prepare for


@dataclass(frozen=True)
class Mark:
    id: str
    subject: str
    caption: str  # the topic the teacher wrote (untrusted), e.g. "Zlomky – sčítání"
    theme: str
    type_note: str  # e.g. "písemná práce"
    text: str  # e.g. "3-", "82" (points)
    marked_on: date | None
    is_points: bool
    max_points: float | None


@dataclass(frozen=True)
class School:
    name: str
    town: str
    url: str


# --------------------------------------------------------------------------- the school's address
# Path segments where the address of the Bakaláři app ends and one of its pages begins
# ("https://skola.cz/bakaweb/login" → "https://skola.cz/bakaweb").
_PAGE_SEGMENTS = {"login", "next", "dashboard", "api", "uvod", "prehled", "timetable", "komens"}


def normalize_school_url(raw: str) -> str:
    """The base address of a school's Bakaláři from whatever the parent pasted (its login page, the
    address bar of any page in it, or just the host). https only — http is upgraded, since the mobile
    app needs https too. Raises ``BakalariBadAddress``."""
    text = (raw or "").strip()
    if not text or len(text) > 300 or any(c.isspace() for c in text):
        raise BakalariBadAddress("empty or malformed address")
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError as exc:
        raise BakalariBadAddress("malformed address") from exc
    if parts.scheme.lower() not in ("https", "http"):
        raise BakalariBadAddress("not a web address")
    if parts.username or parts.password:
        raise BakalariBadAddress("address carries credentials")
    host = (parts.hostname or "").rstrip(".").lower()
    _check_host_name(host)
    kept: list[str] = []
    for segment in parts.path.split("/"):
        if not segment:
            continue
        low = segment.lower()
        if "." in low or low in _PAGE_SEGMENTS:
            break  # a page ("login.aspx", "next", …) — the app lives above it
        kept.append(segment)
    netloc = host if port in (None, 443) else f"{host}:{port}"
    path = "/" + "/".join(kept) if kept else ""
    return f"https://{netloc}{path}"


def _check_host_name(host: str) -> None:
    if not host or "." not in host or host == "localhost" or host.endswith(".localhost"):
        raise BakalariBadAddress("not a public host name")
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        pass
    else:
        raise BakalariBadAddress("an IP address, not a school's host name")
    try:
        ascii_host = host.encode("idna").decode("ascii")  # an IDN host → its xn-- form
    except UnicodeError as exc:
        raise BakalariBadAddress("not a host name") from exc
    if not re.fullmatch(r"[a-z0-9.-]+", ascii_host):
        raise BakalariBadAddress("not a host name")


async def _resolve(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


async def check_public_host(url: str) -> None:
    """Every address the host resolves to must be a public one — never this machine, the local
    network, or a cloud metadata address. Checked before each connection (a DNS answer can change)."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    try:
        addresses = await _resolve(host, parts.port or 443)
    except OSError as exc:
        raise BakalariUnavailable("the school's address doesn't resolve") from exc
    if not addresses:
        raise BakalariUnavailable("the school's address doesn't resolve")
    for addr in addresses:
        try:
            ip = ipaddress.ip_address(addr.split("%")[0])
        except ValueError as exc:
            raise BakalariBadAddress("unexpected address") from exc
        if not ip.is_global:
            raise BakalariBadAddress("the address points into a private network")


# --------------------------------------------------------------------------- parsing helpers
_TAG = re.compile(r"<[^>]{0,500}>")
_URL = re.compile(r"(?i)\b(?:https?://|www\.)\S+")
_SPACE = re.compile(r"[ \t\r\f\v]+")
_BLANK_LINES = re.compile(r"\n\s*\n+")


def clean_text(value: Any, limit: int = 1500) -> str:
    """Teacher-written text as plain text: entities decoded, tags and links dropped (a link says
    nothing about the topic), whitespace tidied, control characters removed, length capped."""
    if not isinstance(value, str):
        return ""
    text = html.unescape(value)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</li>", "\n", text)
    text = _TAG.sub(" ", text)
    text = _URL.sub(" ", text)
    text = "".join(
        ch for ch in text if ch == "\n" or unicodedata.category(ch)[0] != "C"
    )
    text = "\n".join(_SPACE.sub(" ", line).strip() for line in text.split("\n"))
    text = _BLANK_LINES.sub("\n", text).strip()
    return text[:limit].strip()


def _date(value: Any) -> date | None:
    """The calendar day as the school wrote it ("2026-12-03T00:00:00+01:00" → 2026-12-03)."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    except ValueError:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None


def _name(obj: Any) -> str:
    if isinstance(obj, dict):
        return clean_text(obj.get("Name") or obj.get("Abbrev") or "", 80)
    return ""


def _flag(obj: dict, key: str) -> bool:
    return obj.get(key) is True


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        m = re.search(r"-?\d+(?:[.,]\d+)?", value)
        if m:
            return float(m.group(0).replace(",", "."))
    return None


def parse_homeworks(payload: Any) -> list[Homework]:
    items = payload.get("Homeworks") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise BakalariUnavailable("unexpected homework answer")
    out: list[Homework] = []
    for raw in items:
        if not isinstance(raw, dict) or not raw.get("ID"):
            continue
        out.append(
            Homework(
                id=str(raw["ID"])[:200],
                subject=_name(raw.get("Subject")),
                content=clean_text(raw.get("Content")),
                set_on=_date(raw.get("DateStart")),
                due_on=_date(raw.get("DateEnd")),
                done=_flag(raw, "Done") or _flag(raw, "Finished") or _flag(raw, "Closed"),
            )
        )
    return out


def parse_marks(payload: Any) -> list[Mark]:
    subjects = payload.get("Subjects") if isinstance(payload, dict) else None
    if not isinstance(subjects, list):
        raise BakalariUnavailable("unexpected marks answer")
    out: list[Mark] = []
    for block in subjects:
        if not isinstance(block, dict):
            continue
        subject = _name(block.get("Subject"))
        for raw in block.get("Marks") or []:
            if not isinstance(raw, dict) or not raw.get("Id"):
                continue
            out.append(
                Mark(
                    id=str(raw["Id"])[:200],
                    subject=subject,
                    caption=clean_text(raw.get("Caption"), 300),
                    theme=clean_text(raw.get("Theme"), 300),
                    type_note=clean_text(raw.get("TypeNote"), 80),
                    text=clean_text(raw.get("MarkText"), 20),
                    marked_on=_date(raw.get("MarkDate")) or _date(raw.get("EditDate")),
                    is_points=_flag(raw, "IsPoints"),
                    max_points=_number(raw.get("MaxPoints")),
                )
            )
    return out


def is_weak(mark: Mark) -> bool:
    """A mark worth practising after: 3 or worse on the 1–5 scale (with or without +/−), or under
    75 % of the points (roughly where a 3 begins). Anything else — N, A, X, ?, a percentage, a mark
    that can't be read — is not."""
    if mark.is_points:
        got = _number(mark.text)
        if got is None or not mark.max_points:
            return False
        return got / mark.max_points < 0.75
    m = re.fullmatch(r"\s*([1-5])\s*[-+]?\s*", mark.text)
    return bool(m) and int(m.group(1)) >= 3


# --------------------------------------------------------------------------- the client
class BakalariClient:
    """One conversation with one school's Bakaláři. Use as ``async with BakalariClient(url) as bk``."""

    def __init__(self, school_url: str) -> None:
        self.base = normalize_school_url(school_url)
        self._http: httpx.AsyncClient | None = None

    async def __aenter__(self) -> BakalariClient:
        self._http = httpx.AsyncClient(
            base_url=self.base,
            timeout=_TIMEOUT,
            follow_redirects=False,
            headers={"User-Agent": _USER_AGENT, "Accept": "application/json"},
            transport=_transport,
        )
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    async def _send(self, method: str, path: str, **kwargs: Any) -> tuple[int, Any]:
        """(status, parsed JSON or None). Network trouble, a redirect, or an oversized/non-JSON body
        is ``BakalariUnavailable``."""
        assert self._http is not None, "use BakalariClient as an async context manager"
        await check_public_host(self.base)
        try:
            async with self._http.stream(method, path, **kwargs) as resp:
                if 300 <= resp.status_code < 400:
                    raise BakalariUnavailable(f"the school's server redirected ({resp.status_code})")
                body = bytearray()
                async for chunk in resp.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > _MAX_RESPONSE_BYTES:
                        raise BakalariUnavailable("the school's answer is far too large")
                status_code = resp.status_code
        except httpx.HTTPError as exc:
            raise BakalariUnavailable(f"can't reach the school's server ({type(exc).__name__})") from exc
        try:
            data = json.loads(bytes(body)) if body else None
        except ValueError:
            data = None
        return status_code, data

    async def _token(self, form: dict[str, str]) -> Tokens:
        status_code, data = await self._send(
            "POST",
            "/api/login",
            data=form,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        if status_code in (400, 401) and isinstance(data, dict) and data.get("error") in (
            "invalid_grant",
            "invalid_client",
            "unauthorized_client",
        ):
            raise BakalariAuthFailed(str(data.get("error")))
        if status_code != 200 or not isinstance(data, dict):
            raise BakalariUnavailable(f"sign-in answered {status_code}")
        access, refresh = data.get("access_token"), data.get("refresh_token")
        if not isinstance(access, str) or not isinstance(refresh, str) or not access or not refresh:
            raise BakalariUnavailable("sign-in answer without tokens")
        return Tokens(access_token=access, refresh_token=refresh)

    async def login(self, username: str, password: str) -> Tokens:
        return await self._token(
            {
                "client_id": _CLIENT_ID,
                "grant_type": "password",
                "username": username,
                "password": password,
            }
        )

    async def refresh(self, refresh_token: str) -> Tokens:
        """A fresh pair. The old refresh token is used up: store the new one right away."""
        return await self._token(
            {"client_id": _CLIENT_ID, "grant_type": "refresh_token", "refresh_token": refresh_token}
        )

    async def _get(self, access_token: str, path: str, params: dict | None = None) -> Any:
        status_code, data = await self._send(
            "GET", path, params=params, headers={"Authorization": f"Bearer {access_token}"}
        )
        if status_code != 200:
            raise BakalariUnavailable(f"{path} answered {status_code}")
        return data

    async def homeworks(self, access_token: str, since: date, until: date) -> list[Homework]:
        """Homework set or due between the two days."""
        return parse_homeworks(
            await self._get(
                access_token,
                "/api/3/homeworks",
                {"from": since.isoformat(), "to": until.isoformat()},
            )
        )

    async def marks(self, access_token: str) -> list[Mark]:
        return parse_marks(await self._get(access_token, "/api/3/marks"))


# --------------------------------------------------------------------------- finding a school
def _fold(value: str) -> str:
    """For matching a typed town name: no diacritics, no case ("Plzen" finds "Plzeň")."""
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold().strip()


async def _directory_get(url: str) -> Any:
    try:
        async with httpx.AsyncClient(
            timeout=_TIMEOUT,
            follow_redirects=False,
            headers={"User-Agent": _USER_AGENT, "Accept": "application/json"},
            transport=_transport,
        ) as http:
            resp = await http.get(url)
    except httpx.HTTPError as exc:
        raise BakalariUnavailable("the school directory can't be reached") from exc
    if resp.status_code == 404:
        return None
    if resp.status_code != 200 or len(resp.content) > _MAX_RESPONSE_BYTES:
        raise BakalariUnavailable(f"the school directory answered {resp.status_code}")
    try:
        return resp.json()
    except ValueError as exc:
        raise BakalariUnavailable("unexpected directory answer") from exc


# The directory's list of towns, kept for a while (it changes rarely; a search shouldn't refetch it).
_TOWNS_TTL_S = 6 * 3600.0
_towns_cache: tuple[float, list[str]] | None = None


async def _town_names() -> list[str]:
    global _towns_cache
    now = time.monotonic()
    if _towns_cache is not None and now - _towns_cache[0] < _TOWNS_TTL_S:
        return _towns_cache[1]
    towns = await _directory_get(DIRECTORY_URL)
    if not isinstance(towns, list):
        raise BakalariUnavailable("unexpected directory answer")
    names = [t["name"] for t in towns if isinstance(t, dict) and isinstance(t.get("name"), str)]
    _towns_cache = (now, names)
    return names


async def find_schools(query: str, *, max_towns: int = 3, max_schools: int = 40) -> list[School]:
    """Schools in the towns whose name matches what the parent typed (from the start of the name
    first), from Bakaláři's public directory. Each school's address goes through
    ``normalize_school_url`` like a typed one (an entry that fails it is left out)."""
    wanted = _fold(query)
    if len(wanted) < 2:
        return []
    names = await _town_names()
    starts = [n for n in names if _fold(n).startswith(wanted)]
    within = [n for n in names if wanted in _fold(n) and n not in starts]
    picked = (sorted(starts, key=len) + sorted(within, key=len))[:max_towns]
    schools: list[School] = []
    for town in picked:
        # The directory can't look up a name with a dot in it; the part before the dot works.
        key = town.split(".")[0]
        data = await _directory_get(f"{DIRECTORY_URL}/{quote(key, safe='')}")
        entries = data.get("schools") if isinstance(data, dict) else None
        for entry in entries or []:
            if not isinstance(entry, dict):
                continue
            name = clean_text(entry.get("name"), 200)
            try:
                url = normalize_school_url(str(entry.get("schoolUrl") or ""))
            except BakalariBadAddress:
                continue
            if name:
                schools.append(School(name=name, town=clean_text(town, 80), url=url))
            if len(schools) >= max_schools:
                return schools
    return schools

"""The parent's device connects the learner's school system, Bakaláři or Edookit (``X-Parent-Code``):
sign in once, then new homework and weak marks become tasks by themselves (services/bakalari_service.py).

The username and password pass through for one sign-in and are never stored or logged. Errors carry
machine codes the client turns into words; none of them is a 401, which the parent's device reads
as "this parent code stopped working"."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from ....integrations import bakalari
from ....integrations.school import (
    SchoolAuthFailed,
    SchoolBadAddress,
    SchoolExtraStep,
    SchoolUnavailable,
)
from ....sanitization import ratelimit
from ....sanitization.ratelimit import Limit
from ....schemas.bakalari import BakalariConnectIn, BakalariSchoolOut, BakalariStatusOut
from ....services import bakalari_service
from ...deps import ParentAccess, client_ip_hash, get_db, get_parent_access

router = APIRouter(prefix="/parent/bakalari", tags=["parent"])

BAD_ADDRESS = "bakalari_bad_address"
LOGIN_FAILED = "bakalari_login_failed"
EXTRA_STEP = "bakalari_extra_step"  # a second factor or a CAPTCHA (Edookit's Plus4U)
UNREACHABLE = "bakalari_unreachable"
NOT_CONNECTED = "bakalari_not_connected"

# Sign-in attempts per learner (and per network): enough for typos, too few to guess a password
# through this server.
_CONNECT_PER_HOUR = 6
_SYNC_PER_HOUR = 12
_SEARCH_PER_HOUR = 60


@router.get("", response_model=BakalariStatusOut)
async def get_status(
    access: ParentAccess = Depends(get_parent_access), db: AsyncSession = Depends(get_db)
):
    return await bakalari_service.status_view(db, access.child)


@router.post("", response_model=BakalariStatusOut)
async def connect(
    body: BakalariConnectIn,
    request: Request,
    background: BackgroundTasks,
    access: ParentAccess = Depends(get_parent_access),
    db: AsyncSession = Depends(get_db),
):
    """Sign in to the school's system (replacing an earlier connection) and read it right away."""
    child = access.child
    ip = client_ip_hash(request)
    ratelimit.aux_limiter.hit(
        [
            Limit(f"bak-connect:p:{child.id}", _CONNECT_PER_HOUR, 3600.0),
            Limit(f"bak-connect:ip:{ip}", _CONNECT_PER_HOUR * 3, 3600.0),
        ]
    )
    try:
        await bakalari_service.connect(
            db,
            child,
            system=body.system,
            school_url=body.school_url,
            username=body.username.strip(),
            password=body.password.get_secret_value(),
        )
    except SchoolBadAddress as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, BAD_ADDRESS) from exc
    except SchoolExtraStep as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, EXTRA_STEP) from exc
    except SchoolAuthFailed as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, LOGIN_FAILED) from exc
    except SchoolUnavailable as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, UNREACHABLE) from exc
    await db.commit()
    return await _start(background, db, child)


@router.post("/sync", response_model=BakalariStatusOut)
async def sync(
    background: BackgroundTasks,
    access: ParentAccess = Depends(get_parent_access),
    db: AsyncSession = Depends(get_db),
):
    """Read homework and marks now (otherwise it happens every few hours by itself)."""
    child = access.child
    link = await bakalari_service.get_link(db, child)
    if link is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_CONNECTED)
    if link.status != "ok" or bakalari_service.is_syncing(child.id):
        return await bakalari_service.status_view(db, child)
    ratelimit.aux_limiter.hit([Limit(f"bak-sync:p:{child.id}", _SYNC_PER_HOUR, 3600.0)])
    return await _start(background, db, child)


async def _start(background: BackgroundTasks, db: AsyncSession, child) -> BakalariStatusOut:
    """Claim a sync, answer with the status (showing it running), and run it after the response.
    The sync opens its own sessions; this request's is committed first, so it holds no connection
    while the sync — and the generations it starts — run."""
    if bakalari_service.claim(child.id):
        background.add_task(bakalari_service.run_claimed, child.id)
    out = await bakalari_service.status_view(db, child)
    await db.commit()
    return out


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def disconnect(
    access: ParentAccess = Depends(get_parent_access), db: AsyncSession = Depends(get_db)
):
    """Forget the sign-in. Tasks already prepared stay on the learner's list."""
    await bakalari_service.disconnect(db, access.child)


@router.get("/schools", response_model=list[BakalariSchoolOut])
async def find_schools(
    request: Request,
    town: str = Query(min_length=2, max_length=60),
    access: ParentAccess = Depends(get_parent_access),
):
    """Schools in the towns matching what was typed, from Bakaláři's public directory."""
    ratelimit.aux_limiter.hit(
        [Limit(f"bak-schools:ip:{client_ip_hash(request)}", _SEARCH_PER_HOUR, 3600.0)]
    )
    try:
        schools = await bakalari.find_schools(town)
    except bakalari.BakalariError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, UNREACHABLE) from exc
    return [BakalariSchoolOut(name=s.name, town=s.town, url=s.url) for s in schools]

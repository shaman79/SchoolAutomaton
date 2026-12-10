"""The parent's own device: follow one learner with their parent code (``X-Parent-Code``) — their
overview, and tasks (lessons/tests) to give them.

A parent code opens only what is here. It can't be used to learn as the child, answer, or change
their settings (those all take the learner's resume code). A task's text is untrusted exactly like
a learner's prompt: it goes through the same sanitizer, and only the validated intent is kept."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from ....core.config import settings
from ....models import Profile
from ....sanitization import ratelimit, sanitize_request
from ....schemas.family import (
    AssignIn,
    AssignmentOut,
    AssignOut,
    ParentChildOut,
    ParentMailChange,
    ParentMailIn,
    ParentMailOut,
)
from ....schemas.intent import ProceedDecision
from ....schemas.profile import ParentSummary
from ....services import (
    bakalari_service,
    family_service,
    parent_mail_service,
    profile_service,
    summary_service,
)
from ....services.cost_guard import ensure_ai_budget
from ....services.mail_service import MailError, MailNotConfigured
from ...deps import (
    ParentAccess,
    RequestContext,
    SummaryDays,
    client_ip_hash,
    get_db,
    get_parent_access,
)
from .requests import request_row, start_generation

router = APIRouter(prefix="/parent", tags=["parent"])
logger = logging.getLogger("schoolautomaton.parent")

TOO_MANY_TASKS = "too_many_tasks"
ALREADY_PREPARED = "already_prepared"


def _child_context(request: Request, child: Profile) -> RequestContext:
    """A parent's request draws on the LEARNER's generation allowance (and this network's ceiling),
    like the learner's own prompt would."""
    return RequestContext(
        ip_hash=client_ip_hash(request),
        user_agent=request.headers.get("user-agent", "")[:200],
        profile_id=child.id,
    )


@router.get("/child", response_model=ParentChildOut)
async def get_child(
    access: ParentAccess = Depends(get_parent_access), db: AsyncSession = Depends(get_db)
):
    """Checks the code (adding a child on the parent's device) and opens the overview."""
    await family_service.touch(db, access.link)
    child_settings = await profile_service._get_settings(db, access.child)
    return ParentChildOut(
        school_year=child_settings.school_year, education_locale=child_settings.education_locale
    )


@router.get("/summary", response_model=ParentSummary)
async def get_summary(
    days: SummaryDays = 7,
    access: ParentAccess = Depends(get_parent_access),
    db: AsyncSession = Depends(get_db),
):
    """The same overview the learner's own device shows for parents."""
    return await summary_service.build_summary(db, access.child, days)


@router.get("/assignments", response_model=list[AssignmentOut])
async def list_assignments(
    access: ParentAccess = Depends(get_parent_access), db: AsyncSession = Depends(get_db)
):
    """The tasks given recently, newest first, finished ones included (with a test's result)."""
    return await family_service.list_assignments(db, access.child, open_only=False)


@router.post("/assignments", response_model=AssignOut)
async def give_assignment(
    body: AssignIn,
    request: Request,
    background: BackgroundTasks,
    access: ParentAccess = Depends(get_parent_access),
    db: AsyncSession = Depends(get_db),
):
    """Give the learner a task. The text is sanitized like a learner's prompt, for the learner's own
    class and curriculum; on a go-ahead the content is generated right away, so it is ready when the
    learner opens it. Any other decision (clarify / refuse / crisis) is returned as it is.

    With ``bakalari_item`` it prepares that school assignment by hand: even one with too little to go
    on (the parent saw that, and may have added to it), and even when nothing is added by itself any
    more because the learner has many open tasks."""
    prompt = body.prompt.strip()
    if not prompt:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Empty prompt")
    if len(prompt) > settings.max_prompt_chars:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            f"Prompt exceeds {settings.max_prompt_chars} characters",
        )
    child = access.child
    if len(await family_service.list_assignments(db, child, open_only=True)) >= (
        family_service.MAX_OPEN_ASSIGNMENTS
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, TOO_MANY_TASKS)
    item = body.bakalari_item
    if item and await bakalari_service.is_prepared(db, child, item):
        raise HTTPException(status.HTTP_409_CONFLICT, ALREADY_PREPARED)
    # Before the classifier runs: no paid call (and no task) when nothing can be generated today.
    await ensure_ai_budget(db)
    child_settings = await profile_service._get_settings(db, child)
    ctx = _child_context(request, child)
    request_id = str(uuid.uuid4())
    # Hand the pooled connection back while the classifier reads the text (as POST /requests does).
    await db.commit()
    decision = await sanitize_request(
        db,
        prompt,
        ctx,
        request_id,
        client_locale=child_settings.education_locale,
        client_school_year=child_settings.school_year,
        accept_vague=item is not None,
    )
    row = None
    if isinstance(decision, ProceedDecision):
        # The parent chose lesson or test; that wins over what the wording suggested.
        intent = decision.intent.model_copy(update={"mode": body.mode})
        decision = decision.model_copy(update={"mode": body.mode, "intent": intent})
        if item and not await bakalari_service.mark_prepared(db, child, item, request_id):
            await db.rollback()
            raise HTTPException(status.HTTP_409_CONFLICT, ALREADY_PREPARED)
    db.add(request_row(request_id, child.id, decision))
    if isinstance(decision, ProceedDecision):
        cand = bakalari_service.find_candidate(child.id, item) if item else None
        row = await family_service.add_assignment(
            db,
            child,
            request_id=request_id,
            mode=body.mode.value,
            intent=decision.intent,
            origin=item.partition(":")[0] if item else None,
            due_on=cand.due_on if cand else None,
        )
    await db.flush()
    if row is None:
        return AssignOut(decision=decision)
    # Committed before generation starts (SPEC §9: never hold the write lock across a model call).
    await db.commit()
    try:
        await start_generation(request_id, background, profile=None, db=db)
    except HTTPException as exc:
        # E.g. the budget ran out just now. The task stays; it shows as not prepared, and starting
        # it (the learner's Start, or the parent's Try again) retries.
        logger.warning("Task %s could not start generating: %s", request_id, exc.detail)
    return AssignOut(decision=decision, assignment=await family_service.assignment_view(db, child, row))


@router.post("/assignments/{assignment_id}/retry", response_model=AssignmentOut)
async def retry_assignment(
    assignment_id: int,
    request: Request,
    background: BackgroundTasks,
    access: ParentAccess = Depends(get_parent_access),
    db: AsyncSession = Depends(get_db),
):
    """Try preparing a task again that couldn't be prepared. Starting is idempotent (at most one
    generation runs), so a double tap — or the learner pressing Start meanwhile — is harmless."""
    row = await family_service.get_assignment(db, access.child, assignment_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown task")
    ratelimit.check(_child_context(request, access.child))
    await start_generation(row.request_id, background, profile=None, db=db)
    return await family_service.assignment_view(db, access.child, row)


@router.delete("/assignments/{assignment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_assignment(
    assignment_id: int,
    access: ParentAccess = Depends(get_parent_access),
    db: AsyncSession = Depends(get_db),
):
    """Take a task back: it leaves the learner's home screen (and, unopened, their history)."""
    if not await family_service.remove_assignment(db, access.child, assignment_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown task")


@router.get("/mail", response_model=list[ParentMailOut])
async def list_mails(access: ParentAccess = Depends(get_parent_access), db: AsyncSession = Depends(get_db)):
    """The addresses that get emails about this learner (every parent following them sees all)."""
    return await parent_mail_service.list_mails(db, access.child)


@router.post("/mail", response_model=ParentMailOut)
async def add_mail(
    body: ParentMailIn, access: ParentAccess = Depends(get_parent_access), db: AsyncSession = Depends(get_db)
):
    """Mails the address a confirmation link; nothing else goes there until it is opened. Asking
    again for an address not confirmed yet sends a new link. 409 ``mail_off`` (no mail server or no
    public address of the site), ``already_added``, ``too_many``; 429 ``wait`` (a link went there in
    the last 10 minutes); 502 ``mail_failed``."""
    try:
        return await parent_mail_service.add(db, access.child, body)
    except MailNotConfigured as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "mail_off") from exc
    except parent_mail_service.AlreadyAdded as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "already_added") from exc
    except parent_mail_service.TooManyAddresses as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "too_many") from exc
    except parent_mail_service.ConfirmSentRecently as exc:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "wait") from exc
    except MailError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "mail_failed") from exc


@router.put("/mail/{mail_id}", response_model=ParentMailOut)
async def change_mail(
    mail_id: int,
    body: ParentMailChange,
    access: ParentAccess = Depends(get_parent_access),
    db: AsyncSession = Depends(get_db),
):
    """Which emails the address gets: the weekly overview, the evening note."""
    out = await parent_mail_service.change(db, access.child, mail_id, body)
    if out is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown address")
    return out


@router.delete("/mail/{mail_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_mail(
    mail_id: int, access: ParentAccess = Depends(get_parent_access), db: AsyncSession = Depends(get_db)
):
    if not await parent_mail_service.remove(db, access.child, mail_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown address")

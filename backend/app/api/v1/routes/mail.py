"""The links in parents' emails (services/parent_mail_service.py): confirm the address, or stop the
emails. The page a link opens posts the id and token from its fragment here; no parent code is
needed — the token is an HMAC only the server can make."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from ....schemas.family import MailLinkIn
from ....services import parent_mail_service
from ...deps import get_db

router = APIRouter(prefix="/mail", tags=["mail"])


@router.post("/confirm", status_code=status.HTTP_204_NO_CONTENT)
async def confirm(body: MailLinkIn, db: AsyncSession = Depends(get_db)):
    """404 when the link is wrong or the address was removed meanwhile."""
    if not await parent_mail_service.confirm(db, body):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown link")


@router.post("/stop", status_code=status.HTTP_204_NO_CONTENT)
async def stop(body: MailLinkIn, db: AsyncSession = Depends(get_db)):
    """Deletes the address. 404 when the token is wrong (an address already gone counts as stopped)."""
    if not await parent_mail_service.stop(db, body):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown link")

import secrets
import uuid

from fastapi import APIRouter, Depends, HTTPException, Path, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, require_role
from app.core.rate_limit import invite_rate_limiter
from app.db import get_db
from app.db.crud import create_invite
from app.db.models import Invite, Session, User

router = APIRouter()


class InviteCreate(BaseModel):
    expires_in_minutes: int | None = None


class InviteResponse(BaseModel):
    invite_id: str
    token: str
    expires_at: str


class InviteRevokeResponse(BaseModel):
    id: str
    revoked: bool


class InvitePublicResponse(BaseModel):
    host_display_name: str
    purpose: str


@router.post("/sessions/{session_id}/invites", response_model=InviteResponse)
async def create_session_invite(
    session: Session = Depends(require_role("host")),
    db: AsyncSession = Depends(get_db),
    payload: InviteCreate | None = None,
) -> InviteResponse:
    # Rate-limit invite creation per host
    if not invite_rate_limiter.is_allowed(f"invite:{session.host_id}"):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many invite attempts. Try again later.",
        )
    token = secrets.token_hex(32)
    expires_in = payload.expires_in_minutes if payload is not None else None
    invite = await create_invite(db, session.id, token, expires_in_minutes=expires_in)
    await db.commit()
    await db.refresh(invite)
    return InviteResponse(
        invite_id=str(invite.id),
        token=token,
        expires_at=invite.expires_at.isoformat(),
    )


@router.post("/invites/{invite_id}/revoke", response_model=InviteRevokeResponse)
async def revoke_invite(
    invite_id: str = Path(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> InviteRevokeResponse:
    try:
        invite_uuid = uuid.UUID(invite_id)
    except (ValueError, TypeError):
        raise HTTPException(status_code=404, detail="Invite not found")
    invite = await db.get(Invite, invite_uuid)
    if invite is None:
        raise HTTPException(status_code=404, detail="Invite not found")
    session = await db.get(Session, invite.session_id)
    if session is None or session.host_id != current_user.id:
        raise HTTPException(status_code=403, detail="Host access required")
    invite.revoked = True
    await db.commit()
    return InviteRevokeResponse(id=str(invite.id), revoked=True)


@router.get("/invites/{token}/public", response_model=InvitePublicResponse)
async def get_invite_public(
    token: str,
    db: AsyncSession = Depends(get_db),
) -> InvitePublicResponse:
    """Public link preview for an invite.

    Returns only information safe for link previews (host display name,
    generic purpose). Never leaks any location or route data.
    """
    from app.db.crud import get_invite_by_token

    invite = await get_invite_by_token(db, token)
    if invite is None:
        raise HTTPException(status_code=404, detail="Invite not found")
    session = await db.get(Session, invite.session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return InvitePublicResponse(
        host_display_name=str(session.host_id),
        purpose="wants to guide your route",
    )

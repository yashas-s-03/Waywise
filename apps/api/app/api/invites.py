import secrets

from fastapi import APIRouter, Depends, HTTPException, Path, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, get_host_session
from app.core.rate_limit import invite_rate_limiter
from app.db import get_db
from app.db.crud import create_invite
from app.db.models import Invite, Session, User

router = APIRouter()


class InviteCreate(BaseModel):
    expires_in_minutes: int | None = None


@router.post("/sessions/{session_id}/invites")
async def create_session_invite(
    session: Session = Depends(get_host_session),
    db: AsyncSession = Depends(get_db),
    payload: InviteCreate | None = None,
) -> dict:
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
    return {"invite_id": str(invite.id), "token": token, "expires_at": invite.expires_at.isoformat()}


@router.post("/invites/{invite_id}/revoke")
async def revoke_invite(
    invite_id: str = Path(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    invite = await db.get(Invite, invite_id)
    if invite is None:
        raise HTTPException(status_code=404, detail="Invite not found")
    session = await db.get(Session, invite.session_id)
    if session is None or session.host_id != current_user.id:
        raise HTTPException(status_code=403, detail="Host access required")
    invite.revoked = True
    await db.commit()
    return {"id": str(invite.id), "revoked": True}

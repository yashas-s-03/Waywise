import secrets
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Path, Request, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import get_current_user, require_role
from app.core.rate_limit import (
    client_ip_from_request,
    invite_preview_rate_limiter,
    invite_rate_limiter,
)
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
    session_id: str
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


def _invite_not_found() -> HTTPException:
    """Single 404 response for unknown, expired, revoked or orphaned invites.

    Using one status and detail for every invalid case prevents the public
    preview endpoint from revealing why a token cannot be used.
    """
    return HTTPException(status_code=404, detail="Invite not found")


@router.get("/invites/{token}/public", response_model=InvitePublicResponse)
async def get_invite_public(
    token: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> InvitePublicResponse:
    """Public link preview for an invite.

    Returns only information safe for link previews (session id, host display
    name, generic purpose). Never leaks any location or route data.
    """
    from app.db.crud import get_invite_by_token

    peer_ip = request.client.host if request.client else None
    client_ip = client_ip_from_request(
        peer_ip, request.headers, settings.trusted_proxies
    )
    if not invite_preview_rate_limiter.is_allowed(f"invite_preview:{client_ip}"):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many invite preview attempts. Try again later.",
        )

    invite = await get_invite_by_token(db, token)
    if (
        invite is None
        or invite.revoked
        or invite.expires_at < datetime.now(UTC)
    ):
        raise _invite_not_found()
    session = await db.get(Session, invite.session_id)
    if session is None:
        raise _invite_not_found()
    return InvitePublicResponse(
        session_id=str(session.id),
        host_display_name=str(session.host_id),
        purpose="wants to guide your route",
    )

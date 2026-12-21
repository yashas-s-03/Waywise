import uuid

from fastapi import APIRouter, Depends, HTTPException, Path, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, get_member_session, require_role
from app.core.rate_limit import join_rate_limiter
from app.db import crud, get_db
from app.db.models import Session, User

router = APIRouter()


class JoinRequest(BaseModel):
    invite_token: str


class SessionResponse(BaseModel):
    id: str
    host_id: str
    guest_id: str | None
    status: str
    version: int


def session_to_response(session: Session) -> SessionResponse:
    return SessionResponse(
        id=str(session.id),
        host_id=str(session.host_id),
        guest_id=str(session.guest_id) if session.guest_id else None,
        status=session.status,
        version=session.version,
    )


@router.post("/sessions", response_model=SessionResponse)
async def create_session(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SessionResponse:
    session = await crud.create_session(db, current_user.id)
    await crud.audit(db, current_user.id, "session.create", {"session_id": str(session.id)})
    await db.commit()
    await db.refresh(session)
    return session_to_response(session)


@router.get("/sessions/{session_id}", response_model=SessionResponse)
async def get_session(session: Session = Depends(get_member_session)) -> SessionResponse:
    return session_to_response(session)


@router.post("/sessions/{session_id}/join", response_model=SessionResponse)
async def join_session(
    join: JoinRequest,
    session_id: str = Path(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SessionResponse:
    # Rate-limit join attempts per user
    if not join_rate_limiter.is_allowed(f"join:{current_user.id}"):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many join attempts. Try again later.",
        )

    session = await crud.get_session_by_id(db, uuid.UUID(session_id))
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    invite = await crud.get_invite_by_token(db, join.invite_token)
    if (
        invite is not None
        and invite.session_id == session.id
        and not invite.revoked
        and invite.claimed
        and invite.claimed_by == current_user.id
        and session.guest_id == current_user.id
    ):
        # Idempotent retry by the guest who already claimed this invite:
        # return the same session body without claiming or auditing again.
        return session_to_response(session)
    try:
        await crud.claim_invite(db, join.invite_token, session.id, current_user.id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    session.guest_id = current_user.id
    session.status = "active"
    await crud.audit(db, current_user.id, "session.join", {"session_id": str(session.id)})
    await db.commit()
    await db.refresh(session)
    return session_to_response(session)


@router.post("/sessions/{session_id}/revoke", response_model=SessionResponse)
async def revoke_session(
    session: Session = Depends(require_role("host")),
    db: AsyncSession = Depends(get_db),
) -> SessionResponse:
    session.status = "revoked"
    await crud.audit(db, session.host_id, "session.revoke", {"session_id": str(session.id)})
    await db.commit()
    return session_to_response(session)


@router.post("/sessions/{session_id}/end", response_model=SessionResponse)
async def end_session(
    session: Session = Depends(require_role("host")),
    db: AsyncSession = Depends(get_db),
) -> SessionResponse:
    session.status = "ended"
    await crud.audit(db, session.host_id, "session.end", {"session_id": str(session.id)})
    await db.commit()
    return session_to_response(session)

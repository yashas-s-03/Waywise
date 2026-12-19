from fastapi import APIRouter, Depends, HTTPException, Path, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user, get_host_session, get_member_session
from app.core.rate_limit import join_rate_limiter
from app.db import crud, get_db
from app.db.models import Session, User

router = APIRouter()


class JoinRequest(BaseModel):
    invite_token: str


def session_to_dict(session: Session) -> dict:
    return {
        "id": str(session.id),
        "host_id": str(session.host_id),
        "guest_id": str(session.guest_id) if session.guest_id else None,
        "status": session.status,
        "version": session.version,
    }


@router.post("/sessions")
async def create_session_route(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    session = await crud.create_session(db, current_user.id)
    await db.commit()
    await db.refresh(session)
    await crud.audit(db, current_user.id, "session.create", {"session_id": str(session.id)})
    return session_to_dict(session)


@router.get("/sessions/{session_id}")
async def get_session(session: Session = Depends(get_member_session)) -> dict:
    return session_to_dict(session)


@router.post("/sessions/{session_id}/join")
async def join_session(
    join: JoinRequest,
    session_id: str = Path(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    # Rate-limit join attempts per user
    if not join_rate_limiter.is_allowed(f"join:{current_user.id}"):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many join attempts. Try again later.",
        )

    session = await crud.get_session_by_id(db, session_id)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    try:
        await crud.claim_invite(db, join.invite_token, session.id, current_user.id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    session.guest_id = current_user.id
    session.status = "active"
    await db.commit()
    await db.refresh(session)
    await crud.audit(db, current_user.id, "session.join", {"session_id": session_id})
    return session_to_dict(session)


@router.post("/sessions/{session_id}/revoke")
async def revoke_session(
    session: Session = Depends(get_host_session),
    db: AsyncSession = Depends(get_db),
) -> dict:
    session.status = "revoked"
    await db.commit()
    return session_to_dict(session)


@router.post("/sessions/{session_id}/end")
async def end_session(
    session: Session = Depends(get_host_session),
    db: AsyncSession = Depends(get_db),
) -> dict:
    session.status = "ended"
    await db.commit()
    return session_to_dict(session)

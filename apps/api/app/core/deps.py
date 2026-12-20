import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import Depends, HTTPException, Path, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_token
from app.db import get_db
from app.db.models import Session, User

bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )
    user_id = decode_token(credentials.credentials)
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unknown user",
        )
    return user


async def get_session_or_404(
    db: Annotated[AsyncSession, Depends(get_db)],
    session_id: str,
) -> Session:
    try:
        sid = uuid.UUID(session_id)
    except (ValueError, TypeError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    session = await db.get(Session, sid)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    if session.expires_at is not None and session.expires_at < datetime.now(UTC):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    return session


async def get_member_session(
    session_id: str = Path(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Session:
    session = await get_session_or_404(db, session_id)
    if session.status != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Session is not active",
        )
    if session.host_id != current_user.id and session.guest_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not a member of this session",
        )
    return session


async def get_host_session(
    session_id: str = Path(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Session:
    session = await get_session_or_404(db, session_id)
    if session.status != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Session is not active",
        )
    if session.host_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Host access required",
        )
    return session


def require_role(role: Literal["host", "guest"]) -> Callable:
    """Factory that returns a dependency enforcing the given role on a session.

    The role is captured in the closure, so it cannot be tampered with via
    query parameters. Use as::

        @router.post("/sessions/{session_id}/revoke")
        async def revoke(
            session: Session = Depends(require_role("host")),
            ...
        ):
    """

    async def _dependency(
        session_id: str = Path(...),
        current_user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> Session:
        session = await get_session_or_404(db, session_id)
        if session.status != "active":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Session is not active",
            )
        if role == "host":
            if session.host_id != current_user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Host access required",
                )
        elif role == "guest" and session.guest_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Guest access required",
            )
        return session

    return _dependency


def require_route_control_role(
    role: Literal["host", "guest", "member"],
) -> Callable:
    """Role dependency for Phase 3a endpoints with typed errors.

    Membership is checked before session state so outsiders always get 403;
    members of an ended/revoked session get typed 409 ``session_ended``.
    """

    async def _dependency(
        session_id: str = Path(...),
        current_user: User = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> Session:
        try:
            sid = uuid.UUID(session_id)
        except (ValueError, TypeError):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "session_not_found", "message": "Session not found"},
            )
        session = await db.get(Session, sid)
        if session is None or (
            session.expires_at is not None
            and session.expires_at < datetime.now(UTC)
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "session_not_found", "message": "Session not found"},
            )
        is_host = session.host_id == current_user.id
        is_guest = session.guest_id is not None and session.guest_id == current_user.id
        if not (is_host or is_guest):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "forbidden", "message": "Not a member of this session"},
            )
        if session.status != "active":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "session_ended", "message": "Session is no longer active"},
            )
        if role == "host" and not is_host:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "forbidden", "message": "Host access required"},
            )
        if role == "guest" and not is_guest:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "forbidden", "message": "Guest access required"},
            )
        return session

    return _dependency

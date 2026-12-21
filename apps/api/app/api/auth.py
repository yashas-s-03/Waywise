import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import TokenRefreshError, create_token, decode_refresh_token
from app.db import crud, get_db
from app.db.models import User

router = APIRouter()
bearer_scheme = HTTPBearer(auto_error=False)


class AnonymousAuthResponse(BaseModel):
    token: str
    user_id: str


def _refresh_error(code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={"code": code, "message": message},
        headers={"WWW-Authenticate": "Bearer"},
    )


@router.post("/auth/anonymous", response_model=AnonymousAuthResponse)
async def anonymous_auth(db: AsyncSession = Depends(get_db)) -> AnonymousAuthResponse:
    user = await crud.create_user(db)
    await db.commit()
    await db.refresh(user)
    token = create_token(str(user.id))
    return AnonymousAuthResponse(token=token, user_id=str(user.id))


@router.post("/auth/refresh", response_model=AnonymousAuthResponse)
async def refresh_auth(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer_scheme)
    ],
    db: AsyncSession = Depends(get_db),
) -> AnonymousAuthResponse:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _refresh_error("missing_token", "Missing bearer token")
    try:
        sub, auth_time = decode_refresh_token(credentials.credentials)
    except TokenRefreshError as exc:
        raise _refresh_error(exc.code, exc.message) from exc

    try:
        user_uuid = uuid.UUID(sub)
    except (ValueError, TypeError):
        raise _refresh_error("invalid_token", "Token is invalid")
    user = await db.get(User, user_uuid)
    if user is None:
        raise _refresh_error("unknown_user", "Unknown user")

    token = create_token(str(user.id), auth_time=auth_time)
    return AnonymousAuthResponse(token=token, user_id=str(user.id))

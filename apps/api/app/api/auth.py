from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_token
from app.db import crud, get_db

router = APIRouter()


class AnonymousAuthResponse(BaseModel):
    token: str
    user_id: str


@router.post("/auth/anonymous", response_model=AnonymousAuthResponse)
async def anonymous_auth(db: AsyncSession = Depends(get_db)) -> AnonymousAuthResponse:
    user = await crud.create_user(db)
    await db.commit()
    await db.refresh(user)
    token = create_token(str(user.id))
    return AnonymousAuthResponse(token=token, user_id=str(user.id))

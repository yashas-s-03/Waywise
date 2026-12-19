from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_token
from app.db import get_db
from app.db.crud import create_user

router = APIRouter()


@router.post("/auth/anonymous")
async def anonymous_auth(db: AsyncSession = Depends(get_db)) -> dict:
    user = await create_user(db)
    await db.commit()
    await db.refresh(user)
    token = create_token(str(user.id))
    return {"token": token, "user_id": str(user.id)}

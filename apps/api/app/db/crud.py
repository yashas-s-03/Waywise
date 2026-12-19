import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.models import AuditEvent, Invite, Session, User


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def get_user_by_id(db: AsyncSession, user_id: uuid.UUID) -> User | None:
    return await db.get(User, user_id)


async def get_session_by_id(db: AsyncSession, session_id: uuid.UUID) -> Session | None:
    return await db.get(Session, session_id)


async def create_user(db: AsyncSession) -> User:
    user = User()
    db.add(user)
    await db.flush()
    return user


async def create_session(db: AsyncSession, host_id: uuid.UUID) -> Session:
    session = Session(host_id=host_id, status="active", version=1)
    db.add(session)
    await db.flush()
    return session


async def get_invite_by_token(db: AsyncSession, token: str) -> Invite | None:
    result = await db.execute(select(Invite).where(Invite.token_hash == hash_token(token)))
    return result.scalar_one_or_none()


async def claim_invite(
    db: AsyncSession,
    token: str,
    session_id: uuid.UUID,
    claimant_id: uuid.UUID,
) -> Invite:
    """Claim an invite for a specific session, binding the claimant identity.

    Validates that the invite belongs to the given session, is not revoked,
    not already claimed, not expired, and that the session has no existing guest.
    """
    invite = await get_invite_by_token(db, token)
    if invite is None:
        raise LookupError("Invite not found")
    if invite.session_id != session_id:
        raise LookupError("Invite does not belong to this session")
    if invite.revoked:
        raise LookupError("Invite revoked")
    if invite.claimed:
        raise LookupError("Invite already claimed")
    if invite.expires_at < datetime.now(UTC):
        raise LookupError("Invite expired")

    session = await db.get(Session, session_id)
    if session is None:
        raise LookupError("Session not found")
    if session.guest_id is not None:
        raise LookupError("Session already has a guest")

    invite.claimed = True
    invite.claimed_by = claimant_id
    await db.flush()
    return invite


async def audit(db: AsyncSession, actor_id: uuid.UUID | None, action: str, details: dict | None = None) -> None:
    event = AuditEvent(
        actor_id=actor_id,
        action=action,
        details=json.dumps(details or {}),
    )
    db.add(event)
    await db.flush()


async def create_invite(
    db: AsyncSession,
    session_id: uuid.UUID,
    token: str,
    expires_in_minutes: int | None = None,
) -> Invite:
    minutes = settings.invite_expire_minutes if expires_in_minutes is None else expires_in_minutes
    expires_at = datetime.now(UTC) + timedelta(minutes=minutes)
    invite = Invite(token_hash=hash_token(token), session_id=session_id, expires_at=expires_at)
    db.add(invite)
    await db.flush()
    return invite

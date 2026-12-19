"""Database seeding and auth helpers shared by the sync test suite."""

import uuid
from datetime import UTC, datetime, timedelta

from app.core.security import create_token
from app.db.crud import hash_token


def seed_user(pg, user_id: str | None = None) -> str:
    """Insert a user row and return its UUID as a string."""
    uid = uuid.UUID(user_id) if user_id else uuid.uuid4()
    pg.execute("INSERT INTO users (id, created_at) VALUES (%s, now())", (uid,))
    return str(uid)


def make_user(pg) -> dict[str, str]:
    """Insert a user and return id, token and ready-to-use auth headers."""
    user_id = seed_user(pg)
    token = create_token(user_id)
    return {
        "id": user_id,
        "token": token,
        "headers": {"Authorization": f"Bearer {token}"},
    }


def seed_session(
    pg,
    host_id: str,
    guest_id: str | None = None,
    status: str = "active",
) -> str:
    """Insert a session row and return its UUID as a string."""
    session_id = uuid.uuid4()
    pg.execute(
        "INSERT INTO sessions "
        "(id, host_id, guest_id, status, version, created_at, updated_at) "
        "VALUES (%s, %s, %s, %s, 1, now(), now())",
        (
            session_id,
            uuid.UUID(host_id),
            uuid.UUID(guest_id) if guest_id else None,
            status,
        ),
    )
    return str(session_id)


def seed_invite(
    pg,
    session_id: str,
    *,
    revoked: bool = False,
    expired: bool = False,
) -> tuple[str, str]:
    """Insert an invite and return ``(invite_id, raw_token)``.

    Only the SHA-256 hash is stored, mirroring the application code.
    """
    invite_id = uuid.uuid4()
    token = uuid.uuid4().hex + uuid.uuid4().hex
    expires_at = datetime.now(UTC) + (
        timedelta(minutes=-5) if expired else timedelta(hours=1)
    )
    pg.execute(
        "INSERT INTO invites "
        "(id, token_hash, session_id, expires_at, revoked, claimed, claimed_by, created_at) "
        "VALUES (%s, %s, %s, %s, %s, false, null, now())",
        (
            invite_id,
            hash_token(token),
            uuid.UUID(session_id),
            expires_at,
            revoked,
        ),
    )
    return str(invite_id), token

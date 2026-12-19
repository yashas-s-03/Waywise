from datetime import UTC, datetime, timedelta

import jwt as pyjwt
from fastapi import HTTPException, status

from app.core.config import settings

# Known insecure default secrets that must be rejected
_INSECURE_DEFAULTS = {
    "dev-only-insecure-secret",
    "secret",
    "changeme",
    "your-secret-key",
    "default",
    "development",
}


def _validate_jwt_secret(secret: str) -> None:
    """Validate the JWT signing secret at startup.

    Rejects empty, known-default, or short (< 32 bytes) secrets.
    """
    if not secret or not secret.strip():
        raise ValueError("JWT_SECRET must not be empty")
    if secret in _INSECURE_DEFAULTS:
        raise ValueError(f"JWT_SECRET '{secret}' is a known insecure default")
    if len(secret.encode("utf-8")) < 32:
        raise ValueError(
            f"JWT_SECRET must be at least 32 bytes long (currently {len(secret.encode('utf-8'))})"
        )


# Validate eagerly at import time so the app refuses to start with a bad secret.
_validate_jwt_secret(settings.jwt_secret)


def create_token(user_id: str) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": user_id,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.jwt_expire_minutes)).timestamp()),
    }
    return pyjwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def decode_token(token: str) -> str:
    try:
        payload = pyjwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    except pyjwt.InvalidTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token",
        )
    return payload["sub"]

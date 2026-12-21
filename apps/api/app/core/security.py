import time
from datetime import UTC, datetime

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


class TokenRefreshError(Exception):
    """Typed refresh-token rejection with a stable machine-readable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def create_token(user_id: str, *, auth_time: int | None = None) -> str:
    now = int(datetime.now(UTC).timestamp())
    payload = {
        "sub": user_id,
        "iat": now,
        "exp": now + settings.jwt_expire_minutes * 60,
        "auth_time": now if auth_time is None else auth_time,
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


def decode_refresh_token(token: str) -> tuple[str, int]:
    """Validate a refresh token and return ``(sub, auth_time)``.

    The signature is verified first (with PyJWT's expiry validation disabled);
    no claim is trusted or inspected until verification succeeds. Manual checks
    then apply the refresh grace window and the absolute auth_time cap.
    """
    try:
        payload = pyjwt.decode(
            token,
            settings.jwt_secret,
            algorithms=["HS256"],
            options={
                "verify_exp": False,
                "verify_iat": False,
                "verify_nbf": False,
            },
        )
    except pyjwt.InvalidSignatureError:
        raise TokenRefreshError("invalid_signature", "Token signature is invalid")
    except pyjwt.InvalidTokenError:
        raise TokenRefreshError("invalid_token", "Token is invalid")

    auth_time = payload.get("auth_time")
    if isinstance(auth_time, bool) or not isinstance(auth_time, int):
        raise TokenRefreshError(
            "missing_auth_time",
            "Token is missing auth_time; authenticate again",
        )

    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub:
        raise TokenRefreshError("invalid_token", "Token is invalid")

    now = int(time.time())
    if auth_time > now + 60:
        raise TokenRefreshError("invalid_token", "Token auth_time is invalid")

    exp = payload.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)):
        raise TokenRefreshError("invalid_token", "Token is invalid")
    if now > exp + settings.jwt_refresh_grace_minutes * 60:
        raise TokenRefreshError("token_expired", "Token expired beyond the refresh window")

    if now - auth_time > settings.jwt_auth_max_minutes * 60:
        raise TokenRefreshError(
            "auth_max_exceeded", "Authentication exceeded the maximum refresh lifetime"
        )

    return sub, auth_time

import json
from typing import Annotated, Any

from pydantic import BeforeValidator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


def _parse_str_list(v: Any) -> Any:
    """Parse a comma-separated or JSON list from an environment variable.

    pydantic-settings normally JSON-decodes complex types. ``NoDecode`` on the
    fields below disables that so operators can write ``a,b`` instead of
    ``["a","b"]``.
    """
    if not isinstance(v, str):
        return v
    text = v.strip()
    if not text:
        return []
    if text.startswith("["):
        return json.loads(text)
    return [item.strip() for item in text.split(",") if item.strip()]


class Settings(BaseSettings):
    # ``env`` selects runtime behaviour. ``test`` makes the database engine use
    # NullPool so each connection is created in the event loop that uses it.
    env: str = "development"
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/waywise"
    # No default on purpose: the app refuses to start without a real secret.
    jwt_secret: str = ""
    jwt_expire_minutes: int = 30
    invite_expire_minutes: int = 1440
    cors_origins: Annotated[list[str], NoDecode, BeforeValidator(_parse_str_list)] = [
        "http://localhost:3000"
    ]
    # Only proxies listed here may set X-Forwarded-For. Leave empty when the
    # app is directly exposed; the TCP peer address is then always used.
    trusted_proxies: Annotated[list[str], NoDecode, BeforeValidator(_parse_str_list)] = []

    model_config = SettingsConfigDict(env_prefix="", case_sensitive=False)


settings = Settings()

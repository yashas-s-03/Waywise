from typing import Annotated, Any

from pydantic import BeforeValidator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _parse_cors_origins(v: Any) -> list[str]:
    if isinstance(v, str):
        return [x.strip() for x in v.split(",") if x.strip()]
    return v


class Settings(BaseSettings):
    database_url: str = "postgresql+asyncpg://waywise_test:waywise_test@localhost:5433/waywise_test"
    jwt_secret: str = "waywise-test-secret-key-that-is-exactly-thirty-two-bytes!!"
    jwt_expire_minutes: int = 30
    invite_expire_minutes: int = 1440
    cors_origins: Annotated[list[str], BeforeValidator(_parse_cors_origins)] = [
        "http://localhost:3000"
    ]
    trusted_proxies: list[str] = []

    model_config = SettingsConfigDict(env_prefix="", case_sensitive=False)


settings = Settings()

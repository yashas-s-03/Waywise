from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/waywise"
    jwt_secret: str = "dev-only-insecure-secret"
    jwt_expire_minutes: int = 30
    invite_expire_minutes: int = 1440
    cors_origins: list[str] = ["*"]

    model_config = SettingsConfigDict(env_prefix="", case_sensitive=False)


settings = Settings()

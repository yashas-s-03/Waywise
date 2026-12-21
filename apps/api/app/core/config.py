import json
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import AliasChoices, BeforeValidator, Field, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_API_ROOT = Path(__file__).resolve().parents[2]
_TEST_FIXTURE_GRAPH = _API_ROOT / "tests" / "fixtures" / "fixture_graph.npz"
_DEFAULT_GRAPH_PATH = _API_ROOT / "data" / "graph.npz"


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
    # Refresh grace for tokens that have already expired, and absolute cap
    # measured from the original authentication time (auth_time claim).
    jwt_refresh_grace_minutes: int = Field(default=1440, ge=0)
    jwt_auth_max_minutes: int = Field(default=1440, ge=1)
    # Anonymous POST /auth/anonymous attempts per minute per client IP.
    # Raise on shared Wi-Fi/NAT where many users share one public IP, and
    # ensure TRUSTED_PROXIES is correct behind a reverse proxy so the real
    # client address is used.
    auth_anon_rate_limit_per_min: int = Field(default=20, ge=1)
    invite_expire_minutes: int = 1440
    cors_origins: Annotated[list[str], NoDecode, BeforeValidator(_parse_str_list)] = [
        "http://localhost:3000"
    ]
    # Only proxies listed here may set X-Forwarded-For. Leave empty when the
    # app is directly exposed; the TCP peer address is then always used.
    trusted_proxies: Annotated[list[str], NoDecode, BeforeValidator(_parse_str_list)] = []

    # Prebuilt road graph loaded once at app startup. When unset, tests use
    # the checked-in fixture and other environments expect data/graph.npz.
    graph_path: str = ""
    # "process" follows ADR 0004 (process pool with the graph loaded once per
    # worker). Tests and constrained local runs can use the in-process thread
    # backend explicitly.
    route_execution: Literal["process", "thread"] = "process"
    # Canonical environment variable is ROUTE_WORKERS; ROUTE_POOL_WORKERS is
    # accepted as a legacy alias. The field retains its historical name.
    route_pool_workers: int = Field(
        default=2,
        ge=1,
        le=32,
        validation_alias=AliasChoices("ROUTE_WORKERS", "ROUTE_POOL_WORKERS"),
    )
    route_max_concurrency: int = Field(default=2, ge=1, le=32)
    route_deadline_s: float = Field(default=2.0, gt=0.0)
    route_max_via_points: int = Field(default=8, ge=0, le=100)
    route_max_blocked_edges: int = Field(default=50, ge=0, le=1000)
    # Phase 3a remote route control limits.
    closure_max_active: int = Field(default=20, ge=0, le=200)
    proposal_ttl_s: int = Field(default=300, ge=1)
    proposal_list_limit: int = Field(default=20, ge=1, le=100)

    model_config = SettingsConfigDict(
        env_prefix="", case_sensitive=False, populate_by_name=True
    )

    @property
    def route_workers(self) -> int:
        return self.route_pool_workers

    @model_validator(mode="after")
    def _default_graph_path(self) -> Settings:
        if not self.graph_path:
            default_path = (
                _TEST_FIXTURE_GRAPH if self.env == "test" else _DEFAULT_GRAPH_PATH
            )
            self.graph_path = str(default_path)
        return self


settings = Settings()

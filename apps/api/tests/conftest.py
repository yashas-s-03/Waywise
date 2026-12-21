"""Shared fixtures for the sync API test suite.

Environment variables are set *before* importing any app module, so
pydantic-settings and the database engine are built for tests from the
start. ``ENV=test`` makes the engine use NullPool, which is required because
Starlette's TestClient runs the ASGI app in a portal event loop: no asyncpg
connection may be cached in a different loop.

Every test is a plain sync function using ``with TestClient(app) as client``.
All fixtures are synchronous; no async test plugin or dependency overrides
are used.
"""

import os
from pathlib import Path

# Must happen before the first ``app.*`` import.
os.environ["ENV"] = "test"
os.environ.setdefault(
    "GRAPH_PATH",
    str(Path(__file__).parent / "fixtures" / "fixture_graph.npz"),
)
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://waywise_test:waywise_test@localhost:5433/waywise_test",
)
# Tests truncate every table; refuse to run against a non-test database.
_database_name = os.environ["DATABASE_URL"].rsplit("/", 1)[-1]
if not _database_name.endswith("_test"):
    raise RuntimeError(
        f"Refusing to run tests against non-test database {_database_name!r}"
    )
os.environ["JWT_SECRET"] = (
    "waywise-test-secret-key-that-is-exactly-thirty-two-bytes!!"
)
# TestClient's TCP peer is "testclient"; trusting it lets rate-limit tests
# exercise the X-Forwarded-For path without weakening production defaults.
os.environ["TRUSTED_PROXIES"] = "testclient"

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from app.core.rate_limit import (
    auth_rate_limiter,
    closure_rate_limiter,
    invite_preview_rate_limiter,
    invite_rate_limiter,
    join_rate_limiter,
    proposal_action_rate_limiter,
    proposal_rate_limiter,
    route_preview_rate_limiter,
    snap_rate_limiter,
)
from app.db.models import Base
from app.main import app
from tests.helpers import make_user

TEST_DATABASE_URL = os.environ["DATABASE_URL"]
# psycopg (sync) wants a plain postgresql:// DSN.
PSYCOPG_DSN = TEST_DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")
# SQLAlchemy's sync engine needs the psycopg dialect.
SQLALCHEMY_SYNC_URL = TEST_DATABASE_URL.replace("+asyncpg", "+psycopg")

TABLES = ("audit_events", "invites", "closures", "proposals", "sessions", "users")


def reset_rate_limiters() -> None:
    auth_rate_limiter.reset()
    invite_rate_limiter.reset()
    invite_preview_rate_limiter.reset()
    join_rate_limiter.reset()
    route_preview_rate_limiter.reset()
    snap_rate_limiter.reset()
    closure_rate_limiter.reset()
    proposal_rate_limiter.reset()
    proposal_action_rate_limiter.reset()


@pytest.fixture(scope="session", autouse=True)
def _schema():
    """Create the schema once for the whole session."""
    engine = create_engine(SQLALCHEMY_SYNC_URL, poolclass=NullPool)
    # CASCADE removes any stale pre-Phase-3a schema (including tables added by
    # older test runs) before recreating the current metadata from scratch.
    with engine.begin() as connection:
        connection.execute(
            text(
                "DROP TABLE IF EXISTS audit_events, invites, closures, proposals, "
                "sessions, users CASCADE"
            )
        )
    Base.metadata.create_all(engine)
    engine.dispose()
    yield


@pytest.fixture
def pg():
    """Sync psycopg connection for seeding and assertions."""
    conn = psycopg.connect(PSYCOPG_DSN, autocommit=True, row_factory=dict_row)
    yield conn
    conn.close()


@pytest.fixture(autouse=True)
def _clean_state(pg):
    """Truncate every table and reset every rate limiter before each test."""
    reset_rate_limiters()
    pg.execute(f"TRUNCATE TABLE {', '.join(TABLES)} RESTART IDENTITY CASCADE")
    yield
    reset_rate_limiters()


@pytest.fixture
def client():
    """Plain sync TestClient; the portal loop lives for the whole test."""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def host(pg):
    return make_user(pg)


@pytest.fixture
def guest(pg):
    return make_user(pg)


@pytest.fixture
def outsider(pg):
    return make_user(pg)


@pytest.fixture
def revoked_guest(pg):
    return make_user(pg)

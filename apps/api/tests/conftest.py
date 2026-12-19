"""Pytest configuration and fixtures for API tests.

Uses a real PostgreSQL database (localhost:5433, database `waywise_test`)
for fast, isolated tests. Overrides the FastAPI ``get_db`` dependency to use
the test database.

The async engine is created *inside* each async fixture (within the running
event loop), never at module import time. This avoids asyncpg "another
operation is in progress" errors that arise when an engine created in one
event loop is used from another.
"""

import os

# Set required environment variables before importing app modules,
# so pydantic-settings picks them up instead of insecure defaults.
os.environ["DATABASE_URL"] = "postgresql+asyncpg://waywise_test:waywise_test@localhost:5433/waywise_test"
os.environ[
    "JWT_SECRET"
] = "waywise-test-secret-key-that-is-exactly-thirty-two-bytes!!"
os.environ["JWT_EXPIRE_MINUTES"] = "30"
os.environ["INVITE_EXPIRE_MINUTES"] = "1440"

import anyio
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.deps import get_db
from app.db.models import Base
from app.main import app
from app.core.rate_limit import auth_rate_limiter, invite_rate_limiter, join_rate_limiter

TEST_DATABASE_URL = os.environ["DATABASE_URL"]


async def _init_test_db(engine):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def _drop_test_db(engine):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.fixture(scope="session", autouse=True)
async def setup_test_db():
    """Create all tables before tests, drop after."""
    engine = create_async_engine(TEST_DATABASE_URL, echo=False, poolclass=NullPool)
    await _init_test_db(engine)
    yield
    await _drop_test_db(engine)


@pytest.fixture(autouse=True)
def reset_rate_limiters():
    """Reset all in-memory rate-limit counters before each test so tests
    are independent of call order."""
    auth_rate_limiter.reset()
    invite_rate_limiter.reset()
    join_rate_limiter.reset()
    yield
    auth_rate_limiter.reset()
    invite_rate_limiter.reset()
    join_rate_limiter.reset()


@pytest.fixture
async def engine():
    """Per-test async engine, created within the running event loop."""
    eng = create_async_engine(TEST_DATABASE_URL, echo=False, poolclass=NullPool)
    yield eng
    await eng.dispose()


@pytest.fixture
async def db_session(engine) -> AsyncSession:
    """Provide a test database session bound to the per-test engine."""
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session


@pytest.fixture
async def client(engine) -> AsyncClient:
    """Provide an HTTPX async test client bound to the per-test engine."""

    async def _get_db() -> AsyncSession:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            yield session

    app.dependency_overrides[get_db] = _get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
    app.dependency_overrides.clear()


@pytest.fixture
async def anon_user(client: AsyncClient) -> dict:
    resp = await client.post("/auth/anonymous")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    return {"token": data["token"], "user_id": data["user_id"], "headers": {"Authorization": f"Bearer {data['token']}"}}


@pytest.fixture
async def host_client(client: AsyncClient) -> dict:
    resp = await client.post("/auth/anonymous")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    return {"token": data["token"], "user_id": data["user_id"], "headers": {"Authorization": f"Bearer {data['token']}"}}


@pytest.fixture
async def guest_client(client: AsyncClient) -> dict:
    resp = await client.post("/auth/anonymous")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    return {"token": data["token"], "user_id": data["user_id"], "headers": {"Authorization": f"Bearer {data['token']}"}}


@pytest.fixture
async def outsider_client(client: AsyncClient) -> dict:
    resp = await client.post("/auth/anonymous")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    return {"token": data["token"], "user_id": data["user_id"], "headers": {"Authorization": f"Bearer {data['token']}"}}


@pytest.fixture
async def created_session(client: AsyncClient, host_client: dict) -> dict:
    resp = await client.post("/sessions", headers=host_client["headers"])
    assert resp.status_code == 200, resp.text
    return resp.json()


@pytest.fixture
async def end_session_fixture(client: AsyncClient, host_client: dict) -> dict:
    """Create a separate session for testing the 'end' endpoint."""
    resp = await client.post("/sessions", headers=host_client["headers"])
    assert resp.status_code == 200, resp.text
    return resp.json()


@pytest.fixture
async def guest_joined_session(
    client: AsyncClient, host_client: dict, created_session: dict
) -> dict:
    resp = await client.post("/auth/anonymous")
    assert resp.status_code == 200, resp.text
    guest_data = resp.json()
    guest_headers = {"Authorization": f"Bearer {guest_data['token']}"}

    session_id = created_session["id"]
    resp = await client.post(
        f"/sessions/{session_id}/invites",
        headers=host_client["headers"],
    )
    assert resp.status_code == 200, resp.text
    invite_token = resp.json()["token"]

    resp = await client.post(
        f"/sessions/{session_id}/join",
        json={"invite_token": invite_token},
        headers=guest_headers,
    )
    assert resp.status_code == 200, resp.text

    return {
        "token": guest_data["token"],
        "user_id": guest_data["user_id"],
        "headers": guest_headers,
        "session_id": session_id,
    }


@pytest.fixture
async def revoked_session(
    client: AsyncClient, host_client: dict, guest_client: dict
) -> dict:
    resp = await client.post("/sessions", headers=host_client["headers"])
    assert resp.status_code == 200, resp.text
    session_data = resp.json()
    session_id = session_data["id"]

    resp = await client.post(
        f"/sessions/{session_id}/invites",
        headers=host_client["headers"],
    )
    assert resp.status_code == 200, resp.text
    invite_token = resp.json()["token"]

    resp = await client.post(
        f"/sessions/{session_id}/join",
        json={"invite_token": invite_token},
        headers=guest_client["headers"],
    )
    assert resp.status_code == 200, resp.text

    resp = await client.post(
        f"/sessions/{session_id}/revoke",
        headers=host_client["headers"],
    )
    assert resp.status_code == 200, resp.text

    return {
        "token": guest_client["token"],
        "user_id": guest_client["user_id"],
        "headers": guest_client["headers"],
        "session_id": session_id,
    }


@pytest.fixture
async def invite_for_session(
    client: AsyncClient, host_client: dict, created_session: dict
) -> dict:
    session_id = created_session["id"]
    resp = await client.post(
        f"/sessions/{session_id}/invites",
        headers=host_client["headers"],
    )
    assert resp.status_code == 200, resp.text
    return resp.json()

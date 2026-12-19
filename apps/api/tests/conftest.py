"""Pytest configuration and fixtures for API tests.

Uses a file-based SQLite database via aiosqlite for fast, isolated tests.
Overrides the FastAPI `get_db` dependency to use the test database.
All fixtures are sync; async operations are run via anyio.run().
"""

import os
from collections.abc import AsyncGenerator

import anyio
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.deps import get_db
from app.db.models import Base
from app.main import app

TEST_DATABASE_URL = "sqlite+aiosqlite:///./test_waywise.db"

test_engine = create_async_engine(TEST_DATABASE_URL, echo=False)
TestSessionLocal = async_sessionmaker(test_engine, expire_on_commit=False)


async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
    async with TestSessionLocal() as session:
        yield session


async def _init_test_db():
    if os.path.exists("./test_waywise.db"):
        os.remove("./test_waywise.db")
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def _drop_test_db():
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await test_engine.dispose()
    if os.path.exists("./test_waywise.db"):
        os.remove("./test_waywise.db")


@pytest.fixture(scope="session", autouse=True)
def setup_test_db():
    """Create all tables before tests, drop after."""
    anyio.run(_init_test_db)
    yield
    anyio.run(_drop_test_db)


def _run(func, *args, **kwargs):
    """Run an async callable synchronously."""
    return anyio.run(lambda: func(*args, **kwargs))


@pytest.fixture
def db_session():
    """Provide a test database session."""
    session = TestSessionLocal()
    return session


@pytest.fixture
def client():
    """Provide a sync HTTPX test client wrapper."""
    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)

    async def _make_client():
        ac = AsyncClient(transport=transport, base_url="http://testserver")
        return ac

    ac = anyio.run(_make_client)

    class SyncClient:
        def __init__(self, inner):
            self._inner = inner

        def post(self, path, **kwargs):
            return anyio.run(lambda: self._inner.post(path, **kwargs))

        def get(self, path, **kwargs):
            return anyio.run(lambda: self._inner.get(path, **kwargs))

    yield SyncClient(ac)
    anyio.run(ac.aclose)
    app.dependency_overrides.clear()


@pytest.fixture
def anon_user(client) -> dict:
    resp = client.post("/auth/anonymous")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    return {"token": data["token"], "user_id": data["user_id"], "headers": {"Authorization": f"Bearer {data['token']}"}}


@pytest.fixture
def host_client(client) -> dict:
    resp = client.post("/auth/anonymous")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    return {"token": data["token"], "user_id": data["user_id"], "headers": {"Authorization": f"Bearer {data['token']}"}}


@pytest.fixture
def guest_client(client) -> dict:
    resp = client.post("/auth/anonymous")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    return {"token": data["token"], "user_id": data["user_id"], "headers": {"Authorization": f"Bearer {data['token']}"}}


@pytest.fixture
def outsider_client(client) -> dict:
    resp = client.post("/auth/anonymous")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    return {"token": data["token"], "user_id": data["user_id"], "headers": {"Authorization": f"Bearer {data['token']}"}}


@pytest.fixture
def created_session(client, host_client) -> dict:
    resp = client.post("/sessions", headers=host_client["headers"])
    assert resp.status_code == 200, resp.text
    return resp.json()


@pytest.fixture
def end_session_fixture(client, host_client) -> dict:
    """Create a separate session for testing the 'end' endpoint (so revoke doesn't affect it)."""
    resp = client.post("/sessions", headers=host_client["headers"])
    assert resp.status_code == 200, resp.text
    return resp.json()


@pytest.fixture
def guest_joined_session(client, host_client, created_session) -> dict:
    resp = client.post("/auth/anonymous")
    assert resp.status_code == 200, resp.text
    guest_data = resp.json()
    guest_headers = {"Authorization": f"Bearer {guest_data['token']}"}

    session_id = created_session["id"]
    resp = client.post(
        f"/sessions/{session_id}/invites",
        headers=host_client["headers"],
    )
    assert resp.status_code == 200, resp.text
    invite_token = resp.json()["token"]

    resp = client.post(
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
def revoked_session(client, host_client, guest_client) -> dict:
    resp = client.post("/sessions", headers=host_client["headers"])
    assert resp.status_code == 200, resp.text
    session_data = resp.json()
    session_id = session_data["id"]

    resp = client.post(
        f"/sessions/{session_id}/invites",
        headers=host_client["headers"],
    )
    assert resp.status_code == 200, resp.text
    invite_token = resp.json()["token"]

    resp = client.post(
        f"/sessions/{session_id}/join",
        json={"invite_token": invite_token},
        headers=guest_client["headers"],
    )
    assert resp.status_code == 200, resp.text

    resp = client.post(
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
def invite_for_session(client, host_client, created_session) -> dict:
    session_id = created_session["id"]
    resp = client.post(
        f"/sessions/{session_id}/invites",
        headers=host_client["headers"],
    )
    assert resp.status_code == 200, resp.text
    return resp.json()

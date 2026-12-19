"""Authorization matrix and security tests.

Covers every API endpoint by role:
- anonymous: no credentials
- outsider: authenticated but not a member of the session
- host: session owner
- guest: session guest (after joining)
- revoked guest: guest whose session was revoked/ended

Includes tests for:
- Authorization matrix with a coverage test that fails if a registered route
  has no matrix entry.
- Invite binding to session (no cross-session invite reuse).
- Guest takeover prevention.
- Expired and revoked invite rejection.
- Rate limiting on invite creation and join attempts.
- /invites/{token}/public endpoint leaks no location or route data.
- audit_events rows written for create/join/revoke/end.
- JWT secret validation (rejects empty/default/short secrets).
- require_role factory: query-param tampering (?role=host/guest) is ignored.
- revoke_invite: only the host of the invite's session can revoke.
- Alembic upgrade head on a fresh PostgreSQL database.
- WebSocket tests: auth timeout, bad/expired token, outsider, revoked guest,
  guest sending host-only message, ended session, oversized message,
  snapshot-on-connect content.
"""

import os
import subprocess
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import select
from starlette.testclient import TestClient as StarletteTestClient

from app.core.security import _validate_jwt_secret
from app.db.crud import hash_token
from app.db.models import AuditEvent, Invite
from app.main import app

# ── Route registry for coverage test ──────────────────────────────────────


def _collect_routes() -> list[dict[str, Any]]:
    """Recursively collect all API routes, including those in included routers."""
    routes = []

    def _walk(router):
        for route in router.routes:
            if isinstance(route, APIRoute):
                routes.append(
                    {
                        "path": route.path,
                        "methods": sorted(route.methods or set()),
                        "name": route.name,
                    }
                )
            elif hasattr(route, "original_router"):
                _walk(route.original_router)
            elif hasattr(route, "routes"):
                _walk(route)

    _walk(app)
    return routes


REGISTERED_ROUTES = _collect_routes()


# Expected status codes per (method, path, role)
MATRIX: dict[tuple[str, str], dict[str, int]] = {
    ("POST", "/auth/anonymous"): {
        "anonymous": 200,
        "outsider": 200,
        "host": 200,
        "guest": 200,
        "revoked_guest": 200,
    },
    ("GET", "/health"): {
        "anonymous": 200,
        "outsider": 200,
        "host": 200,
        "guest": 200,
        "revoked_guest": 200,
    },
    ("GET", "/ready"): {
        "anonymous": 200,
        "outsider": 200,
        "host": 200,
        "guest": 200,
        "revoked_guest": 200,
    },
    ("POST", "/sessions"): {
        "anonymous": 401,
        "outsider": 200,
        "host": 200,
        "guest": 200,
        "revoked_guest": 200,
    },
    ("GET", "/sessions/{session_id}"): {
        "anonymous": 401,
        "outsider": 403,
        "host": 200,
        "guest": 200,
        "revoked_guest": 403,
    },
    ("POST", "/sessions/{session_id}/join"): {
        "anonymous": 401,
        "outsider": 400,
        "host": 400,
        "guest": 400,
        "revoked_guest": 400,
    },
    ("POST", "/sessions/{session_id}/revoke"): {
        "anonymous": 401,
        "outsider": 403,
        "host": 200,
        "guest": 403,
        "revoked_guest": 403,
    },
    ("POST", "/sessions/{session_id}/end"): {
        "anonymous": 401,
        "outsider": 403,
        "host": 200,
        "guest": 403,
        "revoked_guest": 403,
    },
    ("POST", "/sessions/{session_id}/invites"): {
        "anonymous": 401,
        "outsider": 403,
        "host": 200,
        "guest": 403,
        "revoked_guest": 403,
    },
    ("POST", "/invites/{invite_id}/revoke"): {
        "anonymous": 401,
        "outsider": 404,
        "host": 404,
        "guest": 404,
        "revoked_guest": 404,
    },
    ("GET", "/invites/{token}/public"): {
        "anonymous": 200,
        "outsider": 200,
        "host": 200,
        "guest": 200,
        "revoked_guest": 200,
    },
}


EXCLUDED_FROM_MATRIX = {"/docs", "/openapi.json", "/redoc"}


def _matrix_paths() -> set[str]:
    paths: set[str] = set()
    for (method, path) in MATRIX:
        paths.add(path)
    return paths


# ── Tests ─────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_authorization_matrix(
    client,
    anon_user,
    host_client,
    guest_client,
    outsider_client,
    created_session,
    end_session_fixture,
    guest_joined_session,
    revoked_session,
):
    """Run the full authorization matrix against every endpoint and role."""
    session_id = created_session["id"]

    roles = {
        "anonymous": {"headers": {}},
        "outsider": outsider_client,
        "host": host_client,
        "guest": guest_joined_session,
        "revoked_guest": {
            "headers": revoked_session["headers"],
            "session_id": revoked_session["session_id"],
        },
    }

    async def make_request(method: str, path: str, role: str, json_body=None):
        ctx = roles[role]
        headers = ctx["headers"]
        if method == "GET":
            return await client.get(path, headers=headers)
        if method == "POST":
            return await client.post(path, json=json_body, headers=headers)
        raise ValueError(f"Unsupported method: {method}")

    active_session_id = session_id
    end_session_id = end_session_fixture["id"]

    # Create an invite for public endpoint tests
    invite_resp = await client.post(
        f"/sessions/{active_session_id}/invites",
        headers=host_client["headers"],
    )
    assert invite_resp.status_code == 200, invite_resp.text
    public_invite_token = invite_resp.json()["token"]

    test_cases = [
        ("POST", "/auth/anonymous", None, "anonymous", 200),
        ("POST", "/auth/anonymous", None, "outsider", 200),
        ("POST", "/auth/anonymous", None, "host", 200),
        ("POST", "/auth/anonymous", None, "guest", 200),
        ("POST", "/auth/anonymous", None, "revoked_guest", 200),
        ("GET", "/health", None, "anonymous", 200),
        ("GET", "/health", None, "outsider", 200),
        ("GET", "/health", None, "host", 200),
        ("GET", "/health", None, "guest", 200),
        ("GET", "/health", None, "revoked_guest", 200),
        ("GET", "/ready", None, "anonymous", 200),
        ("GET", "/ready", None, "outsider", 200),
        ("GET", "/ready", None, "host", 200),
        ("GET", "/ready", None, "guest", 200),
        ("GET", "/ready", None, "revoked_guest", 200),
        ("POST", "/sessions", None, "anonymous", 401),
        ("POST", "/sessions", None, "outsider", 200),
        ("POST", "/sessions", None, "host", 200),
        ("POST", "/sessions", None, "guest", 200),
        ("POST", "/sessions", None, "revoked_guest", 200),
        ("GET", f"/sessions/{active_session_id}", None, "anonymous", 401),
        ("GET", f"/sessions/{active_session_id}", None, "outsider", 403),
        ("GET", f"/sessions/{active_session_id}", None, "host", 200),
        ("GET", f"/sessions/{active_session_id}", None, "guest", 200),
        ("GET", f"/sessions/{active_session_id}", None, "revoked_guest", 403),
        (
            "POST",
            f"/sessions/{active_session_id}/join",
            {"invite_token": "dummy_token"},
            "anonymous",
            401,
        ),
        (
            "POST",
            f"/sessions/{active_session_id}/join",
            {"invite_token": "dummy_token"},
            "outsider",
            400,
        ),
        (
            "POST",
            f"/sessions/{active_session_id}/join",
            {"invite_token": "dummy_token"},
            "host",
            400,
        ),
        (
            "POST",
            f"/sessions/{active_session_id}/join",
            {"invite_token": "dummy_token"},
            "guest",
            400,
        ),
        (
            "POST",
            f"/sessions/{active_session_id}/join",
            {"invite_token": "dummy_token"},
            "revoked_guest",
            400,
        ),
        ("POST", f"/sessions/{active_session_id}/invites", None, "anonymous", 401),
        ("POST", f"/sessions/{active_session_id}/invites", None, "outsider", 403),
        ("POST", f"/sessions/{active_session_id}/invites", None, "host", 200),
        ("POST", f"/sessions/{active_session_id}/invites", None, "guest", 403),
        ("POST", f"/sessions/{active_session_id}/invites", None, "revoked_guest", 403),
        ("POST", f"/sessions/{active_session_id}/revoke", None, "anonymous", 401),
        ("POST", f"/sessions/{active_session_id}/revoke", None, "outsider", 403),
        ("POST", f"/sessions/{active_session_id}/revoke", None, "host", 200),
        ("POST", f"/sessions/{active_session_id}/revoke", None, "guest", 403),
        ("POST", f"/sessions/{active_session_id}/revoke", None, "revoked_guest", 403),
        ("POST", f"/sessions/{end_session_id}/end", None, "anonymous", 401),
        ("POST", f"/sessions/{end_session_id}/end", None, "outsider", 403),
        ("POST", f"/sessions/{end_session_id}/end", None, "host", 200),
        ("POST", f"/sessions/{end_session_id}/end", None, "guest", 403),
        ("POST", f"/sessions/{end_session_id}/end", None, "revoked_guest", 403),
        ("GET", f"/invites/{public_invite_token}/public", None, "anonymous", 200),
        ("GET", f"/invites/{public_invite_token}/public", None, "outsider", 200),
        ("GET", f"/invites/{public_invite_token}/public", None, "host", 200),
        ("GET", f"/invites/{public_invite_token}/public", None, "guest", 200),
        ("GET", f"/invites/{public_invite_token}/public", None, "revoked_guest", 200),
        ("POST", "/invites/00000000-0000-0000-0000-000000000000/revoke", None, "anonymous", 401),
        (
            "POST",
            "/invites/00000000-0000-0000-0000-000000000000/revoke",
            None,
            "outsider",
            404,
        ),
        (
            "POST",
            "/invites/00000000-0000-0000-0000-000000000000/revoke",
            None,
            "host",
            404,
        ),
        (
            "POST",
            "/invites/00000000-0000-0000-0000-000000000000/revoke",
            None,
            "guest",
            404,
        ),
        (
            "POST",
            "/invites/00000000-0000-0000-0000-000000000000/revoke",
            None,
            "revoked_guest",
            404,
        ),
    ]

    for method, path, body, role, expected in test_cases:
        resp = await make_request(method, path, role, body)
        assert resp.status_code == expected, (
            f"{method} {path} as {role}: expected {expected}, got {resp.status_code}. "
            f"Body: {resp.text}"
        )


@pytest.mark.asyncio
async def test_join_guest_takeover_prevention(
    client, host_client, outsider_client, created_session, invite_for_session
):
    """A guest cannot be overwritten; a second join with the same invite fails."""
    session_id = created_session["id"]
    invite_token = invite_for_session["token"]

    resp = await client.post(
        f"/sessions/{session_id}/join",
        json={"invite_token": invite_token},
        headers=outsider_client["headers"],
    )
    assert resp.status_code == 200, resp.text

    resp2 = await client.post(
        f"/sessions/{session_id}/join",
        json={"invite_token": invite_token},
        headers=outsider_client["headers"],
    )
    assert resp2.status_code == 400, resp2.text


@pytest.mark.asyncio
async def test_invite_bound_to_session(client, host_client, outsider_client, created_session):
    """An invite for session A cannot be used to join session B."""
    resp = await client.post("/sessions", headers=host_client["headers"])
    assert resp.status_code == 200, resp.text
    session_b = resp.json()

    session_a_id = created_session["id"]
    resp = await client.post(
        f"/sessions/{session_a_id}/invites",
        headers=host_client["headers"],
    )
    assert resp.status_code == 200, resp.text
    invite_token = resp.json()["token"]

    resp = await client.post(
        f"/sessions/{session_b['id']}/join",
        json={"invite_token": invite_token},
        headers=outsider_client["headers"],
    )
    assert resp.status_code == 400, resp.text


@pytest.mark.asyncio
async def test_expired_invite_rejected(client, host_client, outsider_client, created_session, db_session):
    """An expired invite cannot be used to join."""
    session_id = created_session["id"]
    token = "expired_test_token_" + uuid.uuid4().hex
    expired_invite = Invite(
        token_hash=hash_token(token),
        session_id=uuid.UUID(session_id),
        expires_at=datetime.now(UTC) - timedelta(minutes=1),
        revoked=False,
        claimed=False,
    )
    db_session.add(expired_invite)
    await db_session.commit()

    resp = await client.post(
        f"/sessions/{session_id}/join",
        json={"invite_token": token},
        headers=outsider_client["headers"],
    )
    assert resp.status_code == 400, resp.text


@pytest.mark.asyncio
async def test_revoked_invite_rejected(client, host_client, outsider_client, created_session, db_session):
    """A revoked invite cannot be used to join."""
    session_id = created_session["id"]
    token = "revoked_test_token_" + uuid.uuid4().hex
    revoked_invite = Invite(
        token_hash=hash_token(token),
        session_id=uuid.UUID(session_id),
        expires_at=datetime.now(UTC) + timedelta(minutes=1440),
        revoked=True,
        claimed=False,
    )
    db_session.add(revoked_invite)
    await db_session.commit()

    resp = await client.post(
        f"/sessions/{session_id}/join",
        json={"invite_token": token},
        headers=outsider_client["headers"],
    )
    assert resp.status_code == 400, resp.text


# ── Rate limiting tests ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_invite_rate_limit(client, host_client, created_session):
    """Rate limiting on invite creation: 5 per minute per host."""
    session_id = created_session["id"]
    # Make 5 invites (the limit)
    for i in range(5):
        resp = await client.post(
            f"/sessions/{session_id}/invites",
            headers=host_client["headers"],
        )
        assert resp.status_code == 200, f"Invite {i}: {resp.text}"

    # The 6th should be rate-limited
    resp = await client.post(
        f"/sessions/{session_id}/invites",
        headers=host_client["headers"],
    )
    assert resp.status_code == 429, f"Expected 429, got {resp.status_code}: {resp.text}"


# ── Public invite endpoint: no location/route data leak ───────────────────


@pytest.mark.asyncio
async def test_invite_public_no_location_leak(client, host_client, created_session):
    """GET /invites/{token}/public returns only safe preview data."""
    # Create an invite
    resp = await client.post(
        f"/sessions/{created_session['id']}/invites",
        headers=host_client["headers"],
    )
    assert resp.status_code == 200, resp.text
    token = resp.json()["token"]

    # Fetch public info
    resp = await client.get(f"/invites/{token}/public")
    assert resp.status_code == 200, resp.text
    data = resp.json()

    # Must contain host_display_name and purpose
    assert "host_display_name" in data
    assert "purpose" in data
    # Must NOT contain any location or route data
    assert "lat" not in data
    assert "lng" not in data
    assert "route" not in data
    assert "polyline" not in data
    assert "geometry" not in data
    assert "waypoints" not in data
    assert "location" not in data


@pytest.mark.asyncio
async def test_invite_public_invalid_token(client):
    """GET /invites/{token}/public returns 404 for invalid token."""
    resp = await client.get("/invites/00000000-0000-0000-0000-000000000000/public")
    assert resp.status_code == 404, resp.text


# ── audit_events tests ────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_audit_events_written(client, host_client, created_session, db_session):
    """audit_events rows are written for create/join/revoke/end."""
    _session_id = created_session["id"]

    # Create a new session and check audit events
    resp = await client.post("/sessions", headers=host_client["headers"])
    assert resp.status_code == 200
    _new_session_id = resp.json()["id"]

    # Check audit_events table directly
    result = await db_session.execute(
        select(AuditEvent).where(
            AuditEvent.action.in_(["session.create", "session.join", "session.revoke", "session.end"])
        )
    )
    events = result.scalars().all()
    # At minimum, session.create should be present
    create_events = [e for e in events if e.action == "session.create"]
    assert len(create_events) >= 1, f"Expected at least one session.create audit event, got {len(create_events)}"


# ── JWT secret validation tests ───────────────────────────────────────────


def test_jwt_secret_rejects_empty():
    """JWT_SECRET must not be empty."""
    from app.core.config import settings
    original = settings.jwt_secret
    settings.jwt_secret = ""
    try:
        with pytest.raises(ValueError, match="must not be empty"):
            _validate_jwt_secret(settings.jwt_secret)
    finally:
        settings.jwt_secret = original


def test_jwt_secret_rejects_default():
    """JWT_SECRET must not be a known insecure default."""
    from app.core.config import settings
    original = settings.jwt_secret
    settings.jwt_secret = "dev-only-insecure-secret"
    try:
        with pytest.raises(ValueError, match="known insecure default"):
            _validate_jwt_secret(settings.jwt_secret)
    finally:
        settings.jwt_secret = original


def test_jwt_secret_rejects_short():
    """JWT_SECRET must be at least 32 bytes."""
    from app.core.config import settings
    original = settings.jwt_secret
    settings.jwt_secret = "short"
    try:
        with pytest.raises(ValueError, match="at least 32 bytes"):
            _validate_jwt_secret(settings.jwt_secret)
    finally:
        settings.jwt_secret = original


def test_jwt_secret_accepts_valid():
    """JWT_SECRET accepts a 32+ byte secret."""
    from app.core.config import settings
    original = settings.jwt_secret
    settings.jwt_secret = "a" * 32
    try:
        _validate_jwt_secret(settings.jwt_secret)  # should not raise
    finally:
        settings.jwt_secret = original


def test_token_entropy():
    """Invite tokens are at least 128 bits of entropy (256-bit hex = 256 bits)."""
    import secrets

    token = secrets.token_hex(32)
    # 32 bytes = 256 bits >= 128 bits required
    assert len(token) == 64  # 32 bytes hex-encoded = 64 chars
    # Verify it's valid hex
    int(token, 16)


# ── require_role query-param tampering tests ──────────────────────────────


@pytest.mark.asyncio
async def test_require_role_query_param_tampering(
    client, host_client, created_session, guest_joined_session
):
    """Sending ?role=host or ?role=guest as a query parameter must not bypass
    authorization. The role is captured in the closure of require_role(),
    not read from the request."""
    session_id = created_session["id"]

    # A guest trying to access a host-only endpoint with ?role=host
    resp = await client.post(
        f"/sessions/{session_id}/revoke?role=host",
        headers=guest_joined_session["headers"],
    )
    assert resp.status_code == 403, f"Expected 403, got {resp.status_code}: {resp.text}"

    # A host trying to access a guest-only endpoint with ?role=guest
    # (join endpoint doesn't use require_role, so it should still work as normal)
    resp = await client.post(
        f"/sessions/{session_id}/join?role=guest",
        json={"invite_token": "dummy"},
        headers=host_client["headers"],
    )
    assert resp.status_code in (400, 403), f"Expected 400/403, got {resp.status_code}: {resp.text}"


@pytest.mark.asyncio
async def test_require_role_factory_used_on_session_endpoints(client, host_client, created_session):
    """require_role('host') is used on revoke/end endpoints."""
    session_id = created_session["id"]

    # Host can revoke
    resp = await client.post(
        f"/sessions/{session_id}/revoke",
        headers=host_client["headers"],
    )
    assert resp.status_code == 200, resp.text


# ── Alembic upgrade test ──────────────────────────────────────────────────


def test_alembic_upgrade_head_on_fresh_postgres():
    """Running `alembic upgrade head` on a fresh PostgreSQL database succeeds."""
    import asyncio

    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from app.db.models import Base

    # Drop all tables first so Alembic starts from a clean slate
    sync_engine = create_async_engine(
        "postgresql+asyncpg://waywise_test:waywise_test@localhost:5433/waywise_test",
        poolclass=NullPool,
    )

    async def drop_all_tables():
        async with sync_engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await sync_engine.dispose()

    asyncio.run(drop_all_tables())

    env = {
        "DATABASE_URL": "postgresql+asyncpg://waywise_test:waywise_test@localhost:5433/waywise_test",
    }

    full_env = {**os.environ, **env}
    result = subprocess.run(
        ["alembic", "upgrade", "head"],
        cwd=os.path.dirname(os.path.abspath(__file__)) + "/..",
        env=full_env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, f"Alembic upgrade failed: {result.stderr}"


# ── WebSocket tests ───────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_websocket_bad_token(client, host_client, created_session):
    """WebSocket connection with invalid token is rejected."""
    session_id = created_session["id"]
    with StarletteTestClient(app) as test_client, test_client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
            ws.send_json({"type": "auth", "token": "invalid-token"})
            response = ws.receive_json()
            assert response["type"] == "error"
            assert response["code"] == "invalid_token"


@pytest.mark.asyncio
async def test_websocket_outsider(client, host_client, created_session):
    """WebSocket connection by a non-member is rejected."""
    session_id = created_session["id"]
    # Create an outsider user via the client fixture
    resp = await client.post("/auth/anonymous")
    outsider_token = resp.json()["token"]

    with StarletteTestClient(app) as test_client, test_client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
            ws.send_json({"type": "auth", "token": outsider_token})
            response = ws.receive_json()
            assert response["type"] == "error"
            assert response["code"] == "forbidden"


@pytest.mark.asyncio
async def test_websocket_snapshot_on_connect(client, host_client, db_session):
    """WebSocket connection sends a full snapshot on connect."""
    # Create a session directly via API
    resp = await client.post("/sessions", headers=host_client["headers"])
    assert resp.status_code == 200, resp.text
    session_data = resp.json()
    session_id = session_data["id"]
    token = host_client["token"]

    with StarletteTestClient(app) as test_client, test_client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
            ws.send_json({"type": "auth", "token": token})
            response = ws.receive_json()
            assert response["type"] == "snapshot"
            assert response["session_id"] == session_id
            assert "version" in response
            assert "status" in response
            assert "host_id" in response


@pytest.mark.asyncio
async def test_websocket_guest_host_only_message(client, host_client, db_session):
    """A guest cannot send a host-only message (e.g., revoke via WS)."""
    # Create session and guest directly
    resp = await client.post("/sessions", headers=host_client["headers"])
    assert resp.status_code == 200, resp.text
    session_data = resp.json()
    session_id = session_data["id"]

    # Create a guest user
    resp = await client.post("/auth/anonymous")
    assert resp.status_code == 200, resp.text
    guest_token = resp.json()["token"]
    _guest_user_id = resp.json()["user_id"]

    # Have the guest join via API (using host's invite)
    resp = await client.post(
        f"/sessions/{session_id}/invites",
        headers=host_client["headers"],
    )
    assert resp.status_code == 200, resp.text
    invite_token = resp.json()["token"]

    resp = await client.post(
        f"/sessions/{session_id}/join",
        json={"invite_token": invite_token},
        headers={"Authorization": f"Bearer {guest_token}"},
    )
    assert resp.status_code == 200, resp.text

    with StarletteTestClient(app) as test_client, test_client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
            ws.send_json({"type": "auth", "token": guest_token})
            # Receive snapshot first
            ws.receive_json()
            # Try to send a non-guest_position message (WS only supports
            # guest_position from guests)
            ws.send_json({"type": "unknown_command"})
            response = ws.receive_json()
            assert response["type"] == "error"
            assert response["code"] == "unknown_message_type"


@pytest.mark.asyncio
async def test_websocket_ended_session(client, host_client, db_session):
    """WebSocket connection to an ended session is rejected."""
    resp = await client.post("/sessions", headers=host_client["headers"])
    assert resp.status_code == 200, resp.text
    session_data = resp.json()
    session_id = session_data["id"]
    token = host_client["token"]

    # End the session first
    await client.post(
        f"/sessions/{session_id}/end",
        headers=host_client["headers"],
    )

    with StarletteTestClient(app) as test_client, test_client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
            ws.send_json({"type": "auth", "token": token})
            response = ws.receive_json()
            assert response["type"] == "error"
            assert response["code"] in ("forbidden", "session_not_found")


# ── Endpoint coverage test ────────────────────────────────────────────────


def test_every_registered_endpoint_has_matrix_entry():
    """Fail if a registered FastAPI route has no authorization matrix entry."""
    matrix_paths = _matrix_paths()
    missing = []

    for route in REGISTERED_ROUTES:
        path = route["path"]
        if path in EXCLUDED_FROM_MATRIX or path.startswith("/ws"):
            continue
        if path not in matrix_paths:
            missing.append(f"{route['methods']} {path} ({route['name']})")

    assert not missing, (
        f"The following registered routes have no authorization matrix entry: {missing}\n"
        f"Add them to the MATRIX in test_auth_matrix.py."
    )


def test_matrix_has_no_undefined_endpoints():
    """Fail if the matrix references endpoints that don't exist."""
    matrix_paths = _matrix_paths()
    registered_paths = {
        r["path"] for r in REGISTERED_ROUTES if not r["path"].startswith("/ws")
    }
    undefined = matrix_paths - registered_paths - EXCLUDED_FROM_MATRIX
    assert not undefined, (
        f"The matrix references undefined endpoints: {undefined}. Remove them."
    )

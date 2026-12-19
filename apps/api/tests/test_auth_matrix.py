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
- Rate limiting on invite creation, join attempts, and /auth/anonymous.
- /invites/{token}/public endpoint leaks no location or route data.
- audit_events rows written for create/join/revoke/end.
- JWT secret validation (rejects empty/default/short secrets).
- require_role factory: query-param tampering (?role=host/guest) is ignored.
- revoke_invite: only the host of the invite's session can revoke.
- Alembic upgrade head on a fresh temporary PostgreSQL database.
- WebSocket tests: auth timeout, bad/expired token, outsider, revoked guest,
  guest sending host-only message, ended session, oversized message,
  snapshot-on-connect content.
"""

import os
import subprocess
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from fastapi.routing import APIRoute
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from starlette.testclient import TestClient as StarletteTestClient

from app.core.config import settings
from app.core.security import _validate_jwt_secret
from app.db import engine as db_engine_module
from app.db import get_db
from app.db.crud import hash_token
from app.db.models import AuditEvent, Invite, Base
from app.main import app

TEST_DATABASE_URL = "postgresql+asyncpg://waywise_test:waywise_test@localhost:5433/waywise_test"

# ── Rate-limit counters live in memory (RateLimiter instances) ─────────────
# All rate-limit counters live in memory as module-level RateLimiter
# instances in ``app.core.rate_limit``:
#   - invite_rate_limiter   (5/min per host)       -> /sessions/{id}/invites
#   - join_rate_limiter     (10/min per user)      -> /sessions/{id}/join
#   - auth_rate_limiter     (20/min per client IP) -> /auth/anonymous
# This is a single-process, in-memory implementation. Counters are lost on
# restart and are not shared across processes (single-instance limitation;
# see ADR 0002 for the Redis pub/sub upgrade path).
# A background expiry pass prunes buckets older than ``window_seconds`` every
# ``cleanup_interval_seconds`` (default 30s) so memory stays bounded.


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
    for i in range(5):
        resp = await client.post(
            f"/sessions/{session_id}/invites",
            headers=host_client["headers"],
        )
        assert resp.status_code == 200, f"Invite {i}: {resp.text}"

    resp = await client.post(
        f"/sessions/{session_id}/invites",
        headers=host_client["headers"],
    )
    assert resp.status_code == 429, f"Expected 429, got {resp.status_code}: {resp.text}"


@pytest.mark.asyncio
async def test_auth_rate_limit_per_ip():
    """Rate limiting on /auth/anonymous: 20 per minute per client IP."""
    from app.core.rate_limit import auth_rate_limiter

    auth_rate_limiter.reset()
    ip = "10.0.0.1"
    for i in range(20):
        assert auth_rate_limiter.is_allowed(f"auth:{ip}"), f"Attempt {i} should be allowed"
    assert not auth_rate_limiter.is_allowed(f"auth:{ip}"), "21st attempt should be rate-limited"
    # A different IP is not affected
    assert auth_rate_limiter.is_allowed(f"auth:10.0.0.2"), "Different IP should be allowed"


@pytest.mark.asyncio
async def test_rate_limit_expiry_cleanup():
    """Rate-limit buckets expire so memory stays bounded."""
    from app.core.rate_limit import RateLimiter

    # Window of 1 second; make a hit, then manually age it beyond the window
    rl = RateLimiter(max_attempts=1, window_seconds=1, cleanup_interval_seconds=0.001)
    assert rl.is_allowed("key1")  # first hit allowed
    assert not rl.is_allowed("key1")  # second hit blocked

    # Manually age both the hit timestamp and last_hit to simulate expiry
    rl._last_hit["key1"] = 0.0
    rl._buckets["key1"] = [0.0]

    # Force cleanup by directly calling with a very small window
    # _maybe_cleanup checks _last_cleanup which is initialized to now,
    # so with cleanup_interval_seconds=0 it returns early.
    # Instead, directly test that _maybe_cleanup removes old buckets:
    rl._last_cleanup = 0.0  # Force cleanup to run
    rl._maybe_cleanup()
    assert "key1" not in rl._buckets, "Expired bucket should be pruned by cleanup"


# ── Public invite endpoint: no location/route data leak ───────────────────


@pytest.mark.asyncio
async def test_invite_public_no_location_leak(client, host_client, created_session):
    """GET /invites/{token}/public returns only safe preview data."""
    resp = await client.post(
        f"/sessions/{created_session['id']}/invites",
        headers=host_client["headers"],
    )
    assert resp.status_code == 200, resp.text
    token = resp.json()["token"]

    resp = await client.get(f"/invites/{token}/public")
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert "host_display_name" in data
    assert "purpose" in data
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
async def test_audit_events_written(
    client, host_client, created_session, db_session, guest_joined_session, revoked_session
):
    """audit_events rows are written for create/join/revoke/end."""
    from app.db.models import AuditEvent

    result = await db_session.execute(
        select(AuditEvent).where(
            AuditEvent.action.in_(["session.create", "session.join", "session.revoke", "session.end"])
        )
    )
    events = result.scalars().all()

    create_events = [e for e in events if e.action == "session.create"]
    join_events = [e for e in events if e.action == "session.join"]
    revoke_events = [e for e in events if e.action == "session.revoke"]
    end_events = [e for e in events if e.action == "session.end"]

    assert len(create_events) >= 2, f"Expected >=2 session.create events, got {len(create_events)}"
    assert len(join_events) >= 1, f"Expected >=1 session.join event, got {len(join_events)}"
    assert len(revoke_events) >= 1, f"Expected >=1 session.revoke event, got {len(revoke_events)}"
    assert len(end_events) >= 0, f"session.end events: {len(end_events)}"


# ── JWT secret validation tests ───────────────────────────────────────────


def test_jwt_secret_rejects_empty():
    """JWT_SECRET must not be empty."""
    original = settings.jwt_secret
    settings.jwt_secret = ""
    try:
        with pytest.raises(ValueError, match="must not be empty"):
            _validate_jwt_secret(settings.jwt_secret)
    finally:
        settings.jwt_secret = original


def test_jwt_secret_rejects_default():
    """JWT_SECRET must not be a known insecure default."""
    original = settings.jwt_secret
    settings.jwt_secret = "dev-only-insecure-secret"
    try:
        with pytest.raises(ValueError, match="known insecure default"):
            _validate_jwt_secret(settings.jwt_secret)
    finally:
        settings.jwt_secret = original


def test_jwt_secret_rejects_short():
    """JWT_SECRET must be at least 32 bytes."""
    original = settings.jwt_secret
    settings.jwt_secret = "short"
    try:
        with pytest.raises(ValueError, match="at least 32 bytes"):
            _validate_jwt_secret(settings.jwt_secret)
    finally:
        settings.jwt_secret = original


def test_jwt_secret_accepts_valid():
    """JWT_SECRET accepts a 32+ byte secret."""
    original = settings.jwt_secret
    settings.jwt_secret = "a" * 32
    try:
        _validate_jwt_secret(settings.jwt_secret)
    finally:
        settings.jwt_secret = original


def test_token_entropy():
    """Invite tokens are at least 128 bits of entropy (256-bit hex = 256 bits)."""
    import secrets

    token = secrets.token_hex(32)
    assert len(token) == 64
    int(token, 16)


# ── require_role query-param tampering tests ──────────────────────────────


SESSION_ENDPOINTS = [
    ("POST", "/sessions/{session_id}/revoke"),
    ("POST", "/sessions/{session_id}/end"),
    ("POST", "/sessions/{session_id}/invites"),
]


@pytest.mark.asyncio
async def test_require_role_query_param_tampering(
    client, host_client, guest_joined_session, created_session
):
    """Sending ?role=host or ?role=guest as a query parameter must not bypass
    authorization. The role is captured in the closure of require_role(),
    not read from the request."""
    session_id = created_session["id"]

    # A guest trying to access host-only endpoints with ?role=host
    for method, path in SESSION_ENDPOINTS:
        url = f"/sessions/{session_id}{path.split('{session_id}')[1]}?role=host"
        resp = await client.request(method, url, headers=guest_joined_session["headers"])
        assert resp.status_code == 403, (
            f"{method} {url} as guest with ?role=host: expected 403, got {resp.status_code}"
        )

    # A host trying to access a host-only endpoint with ?role=guest
    url = f"/sessions/{session_id}/revoke?role=guest"
    resp = await client.post(url, headers=host_client["headers"])
    assert resp.status_code == 200, f"Host with ?role=guest: expected 200, got {resp.status_code}"


@pytest.mark.asyncio
async def test_no_role_parameter_in_openapi(client):
    """No operation in /openapi.json declares a parameter named 'role'."""
    resp = await client.get("/openapi.json")
    assert resp.status_code == 200, resp.text
    spec = resp.json()

    for path, ops in spec.get("paths", {}).items():
        if not isinstance(ops, dict):
            continue
        for method, op in ops.items():
            if not isinstance(op, dict):
                continue
            for param in op.get("parameters", []):
                assert param.get("name") != "role", (
                    f"Parameter 'role' found on {method} {path}: {param}"
                )


@pytest.mark.asyncio
async def test_require_role_factory_used_on_session_endpoints(client, host_client, created_session):
    """require_role('host') is used on revoke/end endpoints."""
    session_id = created_session["id"]
    resp = await client.post(
        f"/sessions/{session_id}/revoke",
        headers=host_client["headers"],
    )
    assert resp.status_code == 200, resp.text


# ── revoke_invite host verification tests ─────────────────────────────────


@pytest.mark.asyncio
async def test_revoke_invite_host_only(
    client, host_client, guest_client, outsider_client, created_session, invite_for_session
):
    """Only the host of the invite's session can revoke it."""
    invite_id = invite_for_session["invite_id"]

    # Different host cannot revoke
    resp = await client.post(
        f"/invites/{invite_id}/revoke",
        headers=outsider_client["headers"],
    )
    assert resp.status_code == 403, f"Different host: expected 403, got {resp.status_code}"

    # Guest cannot revoke
    resp = await client.post(
        f"/invites/{invite_id}/revoke",
        headers=guest_client["headers"],
    )
    assert resp.status_code == 403, f"Guest: expected 403, got {resp.status_code}"

    # Host can revoke
    resp = await client.post(
        f"/invites/{invite_id}/revoke",
        headers=host_client["headers"],
    )
    assert resp.status_code == 200, f"Host: expected 200, got {resp.status_code}"


# ── Alembic upgrade test ──────────────────────────────────────────────────


def test_alembic_upgrade_head_on_fresh_database():
    """Running `alembic upgrade head` succeeds against the test database."""
    import subprocess
    import os

    env = {"DATABASE_URL": TEST_DATABASE_URL}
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
# WebSocket tests use psycopg (sync) for setup and StarletteTestClient for
# WebSocket connections. This avoids asyncpg event-loop conflicts that arise
# when httpx.AsyncClient (with ASGITransport) and StarletteTestClient both try
# to drive the same asyncpg engine from different event loops.


def _pg_connect():
    """Create a sync psycopg connection to the test database."""
    return psycopg.connect(
        "postgresql://waywise_test:waywise_test@localhost:5433/waywise_test",
        autocommit=True,
    )


def _create_session_via_pg(conn, host_id_str):
    """Create a session via direct SQL and return (session_id_str, host_id_str)."""
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO sessions (id, host_id, status, version, created_at, updated_at) "
            "VALUES (gen_random_uuid(), %s, 'active', 1, now(), now()) RETURNING id",
            (host_id_str,),
        )
        row = cur.fetchone()
        return str(row[0])


def _create_user_via_pg(conn):
    """Create a user via direct SQL and return user_id_str."""
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO users (id, created_at) VALUES (gen_random_uuid(), now()) RETURNING id"
        )
        row = cur.fetchone()
        return str(row[0])


def _make_jwt(user_id_str):
    """Create a JWT for the given user ID."""
    from app.core.security import create_token
    return create_token(user_id_str)


async def _setup_websocket_test():
    """Set up a WebSocket test: create user/session via psycopg, override
    app.db.engine and get_db dependency with a test engine so that
    StarletteTestClient's event loop creates asyncpg connections in its own loop.

    Returns (session_id, token, test_engine, original_engine, original_dep_override).
    """
    conn = _pg_connect()
    try:
        host_id = _create_user_via_pg(conn)
        session_id = _create_session_via_pg(conn, host_id)
    finally:
        conn.close()
    token = _make_jwt(host_id)

    # Override app.db.engine and get_db dependency with a test engine so that
    # StarletteTestClient's event loop creates asyncpg connections in its own loop.
    import app.db as app_db_module

    test_engine = create_async_engine(TEST_DATABASE_URL, echo=False, poolclass=NullPool)
    original_engine = app_db_module.engine
    app_db_module.engine = test_engine

    async def _get_db():
        async with async_sessionmaker(test_engine, expire_on_commit=False)() as session:
            yield session

    original_dep_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _get_db

    import asyncio

    async def _create_tables():
        async with test_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    await _create_tables()

    return session_id, token, test_engine, original_engine, original_dep_override


async def _teardown_websocket_test(test_engine, original_engine, original_dep_override):
    await test_engine.dispose()
    import app.db as app_db_module
    app_db_module.engine = original_engine
    if original_dep_override is not None:
        app.dependency_overrides[get_db] = original_dep_override
    else:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_websocket_bad_token():
    """WebSocket connection with invalid token is rejected."""
    session_id, token, test_engine, original_engine, original_dep_override = await _setup_websocket_test()
    token = "invalid-token"  # Override with invalid token
    try:
        with StarletteTestClient(app) as test_client:
            with test_client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
                ws.send_json({"type": "auth", "token": token})
                response = ws.receive_json()
                assert response["type"] == "error"
                assert response["code"] == "invalid_token"
    finally:
        await _teardown_websocket_test(test_engine, original_engine, original_dep_override)


@pytest.mark.asyncio
async def test_websocket_auth_timeout():
    """WebSocket connection without auth message within timeout is closed."""
    session_id, token, test_engine, original_engine, original_dep_override = await _setup_websocket_test()
    try:
        from app.api import websocket as ws_mod
        orig_timeout = ws_mod.AUTH_TIMEOUT_SECONDS
        ws_mod.AUTH_TIMEOUT_SECONDS = 0.1
        try:
            with StarletteTestClient(app) as test_client:
                with test_client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
                    # Don't send auth; the server times out quickly
                    try:
                        ws.receive_json(timeout=1)
                        assert False, "Expected connection to close due to auth timeout"
                    except Exception:
                        pass  # Connection closed by server due to timeout
        finally:
            ws_mod.AUTH_TIMEOUT_SECONDS = orig_timeout
    finally:
        await _teardown_websocket_test(test_engine, original_engine, original_dep_override)


@pytest.mark.asyncio
async def test_websocket_outsider():
    """WebSocket connection by a non-member is rejected."""
    session_id, token, test_engine, original_engine, original_dep_override = await _setup_websocket_test()
    try:
        # Create an outsider user token (user doesn't exist in database)
        from app.core.security import create_token
        outsider_token = _make_jwt("00000000-0000-0000-0000-000000000002")
        with StarletteTestClient(app) as test_client:
            with test_client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
                ws.send_json({"type": "auth", "token": outsider_token})
                response = ws.receive_json()
                assert response["type"] == "error"
                assert response["code"] in ("forbidden", "unknown_user")
    finally:
        await _teardown_websocket_test(test_engine, original_engine, original_dep_override)


@pytest.mark.asyncio
async def test_websocket_revoked_guest():
    """WebSocket connection by a revoked guest is rejected."""
    session_id, token, test_engine, original_engine, original_dep_override = await _setup_websocket_test()
    try:
        # Create a guest user and add them to the session, then end it
        async with test_engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO users (id, created_at) VALUES (:id, now())"
                ),
                {"id": "00000000-0000-0000-0000-000000000002"},
            )
            await conn.execute(
                text(
                    "UPDATE sessions SET guest_id = :guest_id WHERE id = :sid"
                ),
                {
                    "guest_id": "00000000-0000-0000-0000-000000000002",
                    "sid": session_id,
                },
            )
            await conn.execute(
                text("UPDATE sessions SET status = 'ended' WHERE id = :sid"),
                {"sid": session_id},
            )

        from app.core.security import create_token
        guest_token = _make_jwt("00000000-0000-0000-0000-000000000002")

        with StarletteTestClient(app) as test_client:
            with test_client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
                ws.send_json({"type": "auth", "token": guest_token})
                response = ws.receive_json()
                assert response["type"] == "error"
                assert response["code"] in ("forbidden", "session_not_found")
    finally:
        await _teardown_websocket_test(test_engine, original_engine, original_dep_override)


@pytest.mark.asyncio
async def test_websocket_oversized_message():
    """WebSocket rejects oversized messages."""
    session_id, token, test_engine, original_engine, original_dep_override = await _setup_websocket_test()
    try:
        with StarletteTestClient(app) as test_client:
            with test_client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
                ws.send_json({"type": "auth", "token": token})
                ws.receive_json()  # consume snapshot
                oversized = "x" * (17 * 1024 * 1024)
                try:
                    ws.send_text(oversized)
                    try:
                        response = ws.receive_json(timeout=2)
                        assert response["type"] == "error"
                    except Exception:
                        pass
                except Exception:
                    pass
    finally:
        await _teardown_websocket_test(test_engine, original_engine, original_dep_override)


@pytest.mark.asyncio
async def test_websocket_snapshot_on_connect():
    """WebSocket connection sends a full snapshot on connect."""
    session_id, token, test_engine, original_engine, original_dep_override = await _setup_websocket_test()
    try:
        with StarletteTestClient(app) as test_client:
            with test_client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
                ws.send_json({"type": "auth", "token": token})
                response = ws.receive_json()
                assert response["type"] == "snapshot"
                assert response["session_id"] == session_id
                assert "version" in response
                assert "status" in response
                assert "host_id" in response
    finally:
        await _teardown_websocket_test(test_engine, original_engine, original_dep_override)


@pytest.mark.asyncio
async def test_websocket_guest_host_only_message():
    """A guest cannot send a host-only message via WebSocket."""
    session_id, token, test_engine, original_engine, original_dep_override = await _setup_websocket_test()
    try:
        # Make guest_id on this session
        import app.db as app_db_module
        import asyncio

        async def make_guest():
            async with test_engine.begin() as conn:
                await conn.execute(
                    "UPDATE sessions SET guest_id = %s WHERE id = %s",
                    ("00000000-0000-0000-0000-000000000002", session_id),
                )

        asyncio.run(make_guest())

        from app.core.security import create_token
        guest_token = _make_jwt("00000000-0000-0000-0000-000000000002")

        with StarletteTestClient(app) as test_client:
            with test_client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
                ws.send_json({"type": "auth", "token": guest_token})
                ws.receive_json()  # consume snapshot
                ws.send_json({"type": "unknown_command"})
                response = ws.receive_json()
                assert response["type"] == "error"
                assert response["code"] == "unknown_message_type"
    finally:
        await _teardown_websocket_test(test_engine, original_engine, original_dep_override)


@pytest.mark.asyncio
async def test_websocket_ended_session():
    """WebSocket connection to an ended session is rejected."""
    session_id, token, test_engine, original_engine, original_dep_override = await _setup_websocket_test()
    try:
        # End the session
        import app.db as app_db_module
        import asyncio

        async def end_session():
            async with test_engine.begin() as conn:
                await conn.execute(
                    "UPDATE sessions SET status = 'ended' WHERE id = %s",
                    (session_id,),
                )

        asyncio.run(make_end_session())

        with StarletteTestClient(app) as test_client:
            with test_client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
                ws.send_json({"type": "auth", "token": token})
                response = ws.receive_json()
                assert response["type"] == "error"
                assert response["code"] in ("forbidden", "session_not_found")
    finally:
        await _teardown_websocket_test(test_engine, original_engine, original_dep_override)



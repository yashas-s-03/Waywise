"""Authorization matrix tests.

Covers every API endpoint by role:
- anonymous: no credentials
- outsider: authenticated but not a member of the session
- host: session owner
- guest: session guest (after joining)
- revoked guest: guest whose session was revoked/ended

Includes a test that fails when a registered FastAPI route has no matrix entry.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import anyio
from fastapi.routing import APIRoute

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
}


EXCLUDED_FROM_MATRIX = {"/docs", "/openapi.json", "/redoc"}


def _matrix_paths() -> set[str]:
    paths: set[str] = set()
    for (method, path) in MATRIX:
        paths.add(path)
    return paths


# ── Tests ─────────────────────────────────────────────────────────────────


def test_authorization_matrix(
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

    def make_request(method: str, path: str, role: str, json_body=None):
        ctx = roles[role]
        headers = ctx["headers"]
        if method == "GET":
            return client.get(path, headers=headers)
        if method == "POST":
            return client.post(path, json=json_body, headers=headers)
        raise ValueError(f"Unsupported method: {method}")

    active_session_id = session_id
    end_session_id = end_session_fixture["id"]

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
        ("POST", f"/sessions/{active_session_id}/join", {"invite_token": "dummy_token"}, "anonymous", 401),
        ("POST", f"/sessions/{active_session_id}/join", {"invite_token": "dummy_token"}, "outsider", 400),
        ("POST", f"/sessions/{active_session_id}/join", {"invite_token": "dummy_token"}, "host", 400),
        ("POST", f"/sessions/{active_session_id}/join", {"invite_token": "dummy_token"}, "guest", 400),
        ("POST", f"/sessions/{active_session_id}/join", {"invite_token": "dummy_token"}, "revoked_guest", 400),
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
        ("POST", "/invites/00000000-0000-0000-0000-000000000000/revoke", None, "anonymous", 401),
        ("POST", "/invites/00000000-0000-0000-0000-000000000000/revoke", None, "outsider", 404),
        ("POST", "/invites/00000000-0000-0000-0000-000000000000/revoke", None, "host", 404),
        ("POST", "/invites/00000000-0000-0000-0000-000000000000/revoke", None, "guest", 404),
        ("POST", "/invites/00000000-0000-0000-0000-000000000000/revoke", None, "revoked_guest", 404),
    ]

    for method, path, body, role, expected in test_cases:
        resp = make_request(method, path, role, body)
        assert resp.status_code == expected, (
            f"{method} {path} as {role}: expected {expected}, got {resp.status_code}. "
            f"Body: {resp.text}"
        )


def test_join_guest_takeover_prevention(
    client, host_client, outsider_client, created_session, invite_for_session
):
    """A guest cannot be overwritten; a second join with the same invite fails."""
    session_id = created_session["id"]
    invite_token = invite_for_session["token"]

    resp = client.post(
        f"/sessions/{session_id}/join",
        json={"invite_token": invite_token},
        headers=outsider_client["headers"],
    )
    assert resp.status_code == 200, resp.text

    resp2 = client.post(
        f"/sessions/{session_id}/join",
        json={"invite_token": invite_token},
        headers=outsider_client["headers"],
    )
    assert resp2.status_code == 400, resp2.text


def test_invite_bound_to_session(client, host_client, outsider_client, created_session):
    """An invite for session A cannot be used to join session B."""
    resp = client.post("/sessions", headers=host_client["headers"])
    assert resp.status_code == 200, resp.text
    session_b = resp.json()

    session_a_id = created_session["id"]
    resp = client.post(
        f"/sessions/{session_a_id}/invites",
        headers=host_client["headers"],
    )
    assert resp.status_code == 200, resp.text
    invite_token = resp.json()["token"]

    resp = client.post(
        f"/sessions/{session_b['id']}/join",
        json={"invite_token": invite_token},
        headers=outsider_client["headers"],
    )
    assert resp.status_code == 400, resp.text


def test_expired_invite_rejected(client, host_client, outsider_client, created_session, db_session):
    """An expired invite cannot be used to join."""
    from app.db.crud import hash_token
    from app.db.models import Invite

    session_id = created_session["id"]
    token = "expired_test_token_" + uuid.uuid4().hex
    expired_invite = Invite(
        token_hash=hash_token(token),
        session_id=session_id,
        expires_at=datetime.now(UTC) - timedelta(minutes=1),
        revoked=False,
        claimed=False,
    )
    db_session.add(expired_invite)
    anyio_run(db_session.commit)

    resp = client.post(
        f"/sessions/{session_id}/join",
        json={"invite_token": token},
        headers=outsider_client["headers"],
    )
    assert resp.status_code == 400, resp.text


def test_revoked_invite_rejected(client, host_client, outsider_client, created_session, db_session):
    """A revoked invite cannot be used to join."""
    from app.db.crud import hash_token
    from app.db.models import Invite

    session_id = created_session["id"]
    token = "revoked_test_token_" + uuid.uuid4().hex
    revoked_invite = Invite(
        token_hash=hash_token(token),
        session_id=session_id,
        expires_at=datetime.now(UTC) + timedelta(minutes=1440),
        revoked=True,
        claimed=False,
    )
    db_session.add(revoked_invite)
    anyio_run(db_session.commit)

    resp = client.post(
        f"/sessions/{session_id}/join",
        json={"invite_token": token},
        headers=outsider_client["headers"],
    )
    assert resp.status_code == 400, resp.text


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


# ── Helper for running async session.commit() in sync tests ──────────────


def anyio_run(coro_func):
    """Run an async no-arg function synchronously."""
    return anyio.run(coro_func)

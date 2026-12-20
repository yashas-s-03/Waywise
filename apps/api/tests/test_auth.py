"""Authentication, authorization matrix, JWT and OpenAPI contract tests."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt as pyjwt
import pytest
from fastapi.routing import APIRoute

from app.core.config import settings
from app.core.security import _validate_jwt_secret, create_token
from app.main import app
from tests.helpers import seed_invite, seed_session

ALL_ROLES = ("anonymous", "outsider", "host", "guest", "revoked_guest")

# Expected status code for every (method, path, role). This is the single
# source of truth for the authorization matrix; the coverage tests below fail
# if the application gains or loses an endpoint without updating it.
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
    ("GET", "/graph/info"): {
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
    ("POST", "/sessions/{session_id}/route/preview"): {
        "anonymous": 401,
        "outsider": 403,
        "host": 200,
        "guest": 403,
        "revoked_guest": 403,
    },
    ("POST", "/sessions/{session_id}/snap"): {
        "anonymous": 401,
        "outsider": 403,
        "host": 200,
        "guest": 403,
        "revoked_guest": 403,
    },
}

# Framework-generated documentation routes are not part of the API matrix.
EXCLUDED_PATHS = {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}

MUTATING_SESSION_SUFFIXES = ("/revoke", "/end", "/invites")


def _iter_api_routes(routes):
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        # FastAPI >= 0.168 wraps included routers in ``_IncludedRouter``.
        original_router = getattr(route, "original_router", None)
        if original_router is not None:
            yield from _iter_api_routes(original_router.routes)


def _registered_http_endpoints() -> set[tuple[str, str]]:
    endpoints: set[tuple[str, str]] = set()
    for route in _iter_api_routes(app.routes):
        if route.path in EXCLUDED_PATHS:
            continue
        for method in route.methods or ():
            if method not in {"HEAD", "OPTIONS"}:
                endpoints.add((method, route.path))
    return endpoints


def test_every_registered_endpoint_has_matrix_entry() -> None:
    missing = _registered_http_endpoints() - set(MATRIX)
    assert not missing, f"Registered endpoints missing from MATRIX: {sorted(missing)}"


def test_matrix_has_no_undefined_endpoints() -> None:
    undefined = set(MATRIX) - _registered_http_endpoints()
    assert not undefined, f"MATRIX contains endpoints that do not exist: {sorted(undefined)}"


def test_authorization_matrix(
    client, pg, host, guest, outsider, revoked_guest
) -> None:
    """Exercise every endpoint as anonymous, outsider, host, guest and revoked guest."""
    member_session = seed_session(pg, host["id"], guest["id"])
    # This user is the guest of a *different*, revoked session. On the member
    # session above they are an outsider, which is what the role models.
    seed_session(pg, host["id"], revoked_guest["id"], status="revoked")
    _, public_token = seed_invite(pg, member_session)
    missing_invite = "00000000-0000-0000-0000-000000000000"

    role_headers: dict[str, dict[str, str] | None] = {
        "anonymous": None,
        "outsider": outsider["headers"],
        "host": host["headers"],
        "guest": guest["headers"],
        "revoked_guest": revoked_guest["headers"],
    }

    for (method, path_template), expectations in MATRIX.items():
        for role, expected in expectations.items():
            url = path_template
            if "{session_id}" in url:
                if url.endswith(MUTATING_SESSION_SUFFIXES):
                    # A fresh active session per request so the host's 200 does
                    # not change the state observed by later roles.
                    session_id = seed_session(pg, host["id"])
                else:
                    session_id = member_session
                url = url.replace("{session_id}", session_id)
            if "{invite_id}" in url:
                url = url.replace("{invite_id}", missing_invite)
            if "{token}" in url:
                url = url.replace("{token}", public_token)

            body: dict[str, Any] | None = None
            if url.endswith("/join"):
                body = {"invite_token": "not-a-real-invite"}
            elif url.endswith("/route/preview"):
                body = {
                    "origin": {"lat": 12.9, "lon": 77.59},
                    "destination": {"lat": 12.9, "lon": 77.592},
                }
            elif url.endswith("/snap"):
                body = {"lat": 12.9, "lon": 77.59}

            headers = role_headers[role]
            if method == "GET":
                response = client.get(url, headers=headers)
            else:
                response = client.post(url, headers=headers, json=body)

            assert response.status_code == expected, (
                f"{method} {url} as {role}: expected {expected}, got "
                f"{response.status_code}: {response.text}"
            )


def _all_openapi_parameters(spec: dict[str, Any]):
    for path_item in spec.get("paths", {}).values():
        for parameter in path_item.get("parameters", []):
            yield parameter
        for operation in path_item.values():
            if isinstance(operation, dict):
                for parameter in operation.get("parameters", []):
                    yield parameter


def test_openapi_has_no_parameter_named_role(client) -> None:
    """No operation declares a parameter named "role" (role is closure-bound)."""
    response = client.get("/openapi.json")
    assert response.status_code == 200, response.text
    offenders = [
        parameter
        for parameter in _all_openapi_parameters(response.json())
        if parameter.get("name") == "role"
    ]
    assert offenders == [], f"OpenAPI declares role parameters: {offenders}"


def test_anonymous_auth_creates_user_and_token_works(client, pg) -> None:
    response = client.post("/auth/anonymous")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["token"]
    assert data["user_id"]

    row = pg.execute(
        "SELECT id FROM users WHERE id = %s", (uuid.UUID(data["user_id"]),)
    ).fetchone()
    assert row is not None

    response = client.post(
        "/sessions", headers={"Authorization": f"Bearer {data['token']}"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["host_id"] == data["user_id"]


@pytest.mark.parametrize(
    ("secret", "message"),
    [
        ("", "must not be empty"),
        ("   ", "must not be empty"),
        ("dev-only-insecure-secret", "known insecure default"),
        ("short", "at least 32 bytes"),
    ],
)
def test_jwt_secret_validation_rejects(secret: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _validate_jwt_secret(secret)


def test_jwt_secret_validation_accepts_32_bytes() -> None:
    _validate_jwt_secret("a" * 32)


def test_token_contains_subject_and_expiry() -> None:
    user_id = str(uuid.uuid4())
    token = create_token(user_id)
    payload = pyjwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    assert payload["sub"] == user_id
    assert payload["exp"] > payload["iat"]


def test_expired_token_rejected(client) -> None:
    now = datetime.now(UTC)
    token = pyjwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "iat": int((now - timedelta(hours=2)).timestamp()),
            "exp": int((now - timedelta(hours=1)).timestamp()),
        },
        settings.jwt_secret,
        algorithm="HS256",
    )
    response = client.get(
        f"/sessions/{uuid.uuid4()}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 401, response.text


def test_token_signed_with_wrong_secret_rejected(client) -> None:
    token = pyjwt.encode(
        {"sub": str(uuid.uuid4()), "exp": 9999999999},
        "a-different-secret-that-is-32-bytes-long!!",
        algorithm="HS256",
    )
    response = client.get(
        f"/sessions/{uuid.uuid4()}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 401, response.text


def test_token_for_unknown_user_rejected(client) -> None:
    token = create_token(str(uuid.uuid4()))
    response = client.get(
        f"/sessions/{uuid.uuid4()}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 401, response.text
    assert response.json()["detail"] == "Unknown user"

"""Authentication, authorization matrix, JWT and OpenAPI contract tests."""

import time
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
from tests.routing_helpers import fixture_node_coords, load_fixture_graph

ALL_ROLES = ("anonymous", "outsider", "host", "guest", "revoked_guest")
_FIXTURE_EDGE_ID = load_fixture_graph().edge_id(0)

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
    ("POST", "/auth/refresh"): {
        "anonymous": 401,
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
    ("POST", "/sessions/{session_id}/closures"): {
        "anonymous": 401,
        "outsider": 403,
        "host": 200,
        "guest": 403,
        "revoked_guest": 403,
    },
    ("DELETE", "/sessions/{session_id}/closures/{closure_id}"): {
        "anonymous": 401,
        "outsider": 403,
        "host": 404,
        "guest": 403,
        "revoked_guest": 403,
    },
    ("GET", "/sessions/{session_id}/closures"): {
        "anonymous": 401,
        "outsider": 403,
        "host": 200,
        "guest": 200,
        "revoked_guest": 403,
    },
    ("POST", "/sessions/{session_id}/proposals"): {
        "anonymous": 401,
        "outsider": 403,
        "host": 200,
        "guest": 403,
        "revoked_guest": 403,
    },
    ("GET", "/sessions/{session_id}/proposals"): {
        "anonymous": 401,
        "outsider": 403,
        "host": 200,
        "guest": 200,
        "revoked_guest": 403,
    },
    ("GET", "/sessions/{session_id}/proposals/current"): {
        "anonymous": 401,
        "outsider": 403,
        "host": 200,
        "guest": 200,
        "revoked_guest": 403,
    },
    ("POST", "/sessions/{session_id}/proposals/{proposal_id}/accept"): {
        "anonymous": 401,
        "outsider": 403,
        "host": 403,
        "guest": 404,
        "revoked_guest": 403,
    },
    ("POST", "/sessions/{session_id}/proposals/{proposal_id}/decline"): {
        "anonymous": 401,
        "outsider": 403,
        "host": 403,
        "guest": 404,
        "revoked_guest": 403,
    },
    ("POST", "/sessions/{session_id}/proposals/{proposal_id}/withdraw"): {
        "anonymous": 401,
        "outsider": 403,
        "host": 404,
        "guest": 403,
        "revoked_guest": 403,
    },
    ("PUT", "/sessions/{session_id}/settings/auto-accept"): {
        "anonymous": 401,
        "outsider": 403,
        "host": 403,
        "guest": 200,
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


def test_authorization_matrix_ended_and_revoked_sessions(
    client, pg, host, guest, outsider, revoked_guest
) -> None:
    """Every route-control endpoint rejects ended/revoked sessions with 409."""
    missing = "00000000-0000-0000-0000-000000000000"
    requests: list[tuple[str, str, dict[str, Any] | None]] = [
        (
            "POST",
            "/sessions/{session_id}/closures",
            {"edge_id": _FIXTURE_EDGE_ID, "label": "matrix closure"},
        ),
        ("DELETE", f"/sessions/{{session_id}}/closures/{missing}", None),
        ("GET", "/sessions/{session_id}/closures", None),
        ("POST", "/sessions/{session_id}/proposals", {"origin": {}, "destination": {}}),
        ("GET", "/sessions/{session_id}/proposals", None),
        ("GET", "/sessions/{session_id}/proposals/current", None),
        ("POST", f"/sessions/{{session_id}}/proposals/{missing}/accept", None),
        ("POST", f"/sessions/{{session_id}}/proposals/{missing}/decline", None),
        ("POST", f"/sessions/{{session_id}}/proposals/{missing}/withdraw", None),
        (
            "PUT",
            "/sessions/{session_id}/settings/auto-accept",
            {"auto_accept_host_proposals": True},
        ),
    ]
    roles = {
        "anonymous": (None, 401),
        "outsider": (outsider["headers"], 403),
        "host": (host["headers"], 409),
        "guest": (guest["headers"], 409),
        "revoked_guest": (revoked_guest["headers"], 403),
    }
    for status_value in ("ended", "revoked"):
        session_id = seed_session(
            pg, host["id"], guest["id"], status=status_value
        )
        seed_session(pg, host["id"], revoked_guest["id"], status="revoked")
        for method, template, body in requests:
            url = template.replace("{session_id}", session_id)
            for role, (headers, expected) in roles.items():
                kwargs: dict[str, Any] = {"headers": headers}
                if body is not None:
                    kwargs["json"] = body
                response = client.request(method, url, **kwargs)
                assert response.status_code == expected, (
                    f"{method} {url} as {role} on {status_value} session: expected "
                    f"{expected}, got {response.status_code}: {response.text}"
                )
                if expected == 409:
                    assert response.json()["detail"]["code"] == "session_ended"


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
            if "{closure_id}" in url:
                url = url.replace("{closure_id}", missing_invite)
            if "{proposal_id}" in url:
                url = url.replace("{proposal_id}", missing_invite)

            body: dict[str, Any] | None = None
            if url.endswith("/join"):
                body = {"invite_token": "not-a-real-invite"}
            elif url.endswith("/route/preview") or (
                method == "POST" and url.endswith("/proposals")
            ):
                origin = fixture_node_coords(0, 0)
                destination = fixture_node_coords(0, 2)
                body = {
                    "origin": {"lat": origin[0], "lon": origin[1]},
                    "destination": {"lat": destination[0], "lon": destination[1]},
                    "use_closures": True,
                }
            elif url.endswith("/snap"):
                body = {"lat": 12.9, "lon": 77.59}
            elif method == "POST" and url.endswith("/closures"):
                body = {"edge_id": _FIXTURE_EDGE_ID, "label": "matrix closure"}
            elif url.endswith("/settings/auto-accept"):
                body = {"auto_accept_host_proposals": True}

            headers = role_headers[role]
            if method == "GET":
                response = client.get(url, headers=headers)
            elif method == "DELETE":
                response = client.delete(url, headers=headers)
            elif method == "PUT":
                response = client.put(url, headers=headers, json=body)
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


def _sign_token(payload: dict[str, Any], secret: str | None = None) -> str:
    return pyjwt.encode(
        payload,
        secret or settings.jwt_secret,
        algorithm="HS256",
    )


def _refresh_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_refresh_keeps_user_id_and_host_role(client, pg, host, guest) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    response = client.post("/auth/refresh", headers=host["headers"])
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["user_id"] == host["id"]

    payload = pyjwt.decode(data["token"], settings.jwt_secret, algorithms=["HS256"])
    assert payload["sub"] == host["id"]
    assert payload["exp"] - payload["iat"] == settings.jwt_expire_minutes * 60
    assert payload["auth_time"] <= payload["iat"]

    refreshed = _refresh_headers(data["token"])
    response = client.post(f"/sessions/{session_id}/invites", headers=refreshed)
    assert response.status_code == 200, response.text
    response = client.get(f"/sessions/{session_id}", headers=refreshed)
    assert response.status_code == 200, response.text
    assert response.json()["host_id"] == host["id"]


def test_refresh_keeps_guest_role(client, pg, host, guest) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    response = client.post("/auth/refresh", headers=guest["headers"])
    assert response.status_code == 200, response.text
    assert response.json()["user_id"] == guest["id"]

    response = client.put(
        f"/sessions/{session_id}/settings/auto-accept",
        headers=_refresh_headers(response.json()["token"]),
        json={"auto_accept_host_proposals": True},
    )
    assert response.status_code == 200, response.text
    assert response.json()["auto_accept_host_proposals"] is True


def test_refresh_accepts_recently_expired_token_within_grace(client, pg) -> None:
    user_id = str(uuid.uuid4())
    pg.execute(
        "INSERT INTO users (id, created_at) VALUES (%s, now())",
        (uuid.UUID(user_id),),
    )
    now = int(time.time())
    token = _sign_token(
        {
            "sub": user_id,
            "iat": now - 120,
            "exp": now - 60,
            "auth_time": now - 120,
        }
    )
    response = client.post("/auth/refresh", headers=_refresh_headers(token))
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["user_id"] == user_id
    payload = pyjwt.decode(data["token"], settings.jwt_secret, algorithms=["HS256"])
    assert payload["auth_time"] == now - 120


def test_refresh_rejects_bad_signature_without_reading_claims(client) -> None:
    now = int(time.time())
    # No auth_time claim: signature verification must fail first.
    token = _sign_token(
        {"sub": str(uuid.uuid4()), "iat": now, "exp": now + 300},
        secret="a-different-secret-that-is-at-least-32-bytes!",
    )
    response = client.post("/auth/refresh", headers=_refresh_headers(token))
    assert response.status_code == 401, response.text
    assert response.json()["detail"] == {
        "code": "invalid_signature",
        "message": "Token signature is invalid",
    }


def test_refresh_rejects_unknown_user(client) -> None:
    now = int(time.time())
    token = _sign_token(
        {
            "sub": str(uuid.uuid4()),
            "iat": now,
            "exp": now + 300,
            "auth_time": now,
        }
    )
    response = client.post("/auth/refresh", headers=_refresh_headers(token))
    assert response.status_code == 401, response.text
    assert response.json()["detail"]["code"] == "unknown_user"


def test_refresh_rejects_missing_auth_time(client) -> None:
    now = int(time.time())
    token = _sign_token(
        {"sub": str(uuid.uuid4()), "iat": now, "exp": now + 300}
    )
    response = client.post("/auth/refresh", headers=_refresh_headers(token))
    assert response.status_code == 401, response.text
    assert response.json()["detail"] == {
        "code": "missing_auth_time",
        "message": "Token is missing auth_time; authenticate again",
    }


def test_refresh_rejects_expired_beyond_grace(client) -> None:
    now = int(time.time())
    user_id = str(uuid.uuid4())
    token = _sign_token(
        {
            "sub": user_id,
            "iat": now,
            "exp": now - settings.jwt_refresh_grace_minutes * 60 - 60,
            "auth_time": now,
        }
    )
    response = client.post("/auth/refresh", headers=_refresh_headers(token))
    assert response.status_code == 401, response.text
    assert response.json()["detail"]["code"] == "token_expired"


def test_refresh_rejects_auth_time_beyond_absolute_cap(client) -> None:
    now = int(time.time())
    user_id = str(uuid.uuid4())
    token = _sign_token(
        {
            "sub": user_id,
            "iat": now,
            "exp": now + 300,
            "auth_time": now - settings.jwt_auth_max_minutes * 60 - 60,
        }
    )
    response = client.post("/auth/refresh", headers=_refresh_headers(token))
    assert response.status_code == 401, response.text
    assert response.json()["detail"]["code"] == "auth_max_exceeded"


def test_refresh_rejects_missing_or_malformed_token(client) -> None:
    response = client.post("/auth/refresh")
    assert response.status_code == 401, response.text
    assert response.json()["detail"]["code"] == "missing_token"

    response = client.post("/auth/refresh", headers=_refresh_headers("not-a-jwt"))
    assert response.status_code == 401, response.text
    assert response.json()["detail"]["code"] == "invalid_token"


def test_refresh_preserves_original_auth_time_until_absolute_cap(
    client, pg, monkeypatch
) -> None:
    now = int(time.time())
    user_id = str(uuid.uuid4())
    pg.execute(
        "INSERT INTO users (id, created_at) VALUES (%s, now())",
        (uuid.UUID(user_id),),
    )
    original_auth_time = now - 100 * 60
    token = _sign_token(
        {
            "sub": user_id,
            "iat": now - 120,
            "exp": now + 300,
            "auth_time": original_auth_time,
        }
    )
    response = client.post("/auth/refresh", headers=_refresh_headers(token))
    assert response.status_code == 200, response.text
    refreshed = response.json()["token"]
    payload = pyjwt.decode(refreshed, settings.jwt_secret, algorithms=["HS256"])
    assert payload["auth_time"] == original_auth_time

    # Lower the cap below the original authentication age. A refresh that
    # reset auth_time to "now" would still succeed here; preserving it must fail.
    monkeypatch.setattr(settings, "jwt_auth_max_minutes", 60)
    response = client.post("/auth/refresh", headers=_refresh_headers(refreshed))
    assert response.status_code == 401, response.text
    assert response.json()["detail"]["code"] == "auth_max_exceeded"

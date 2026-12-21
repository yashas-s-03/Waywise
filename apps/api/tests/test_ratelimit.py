"""Rate-limit tests.

All counters live in memory as module-level ``RateLimiter`` instances in
``app.core.rate_limit`` (``auth_rate_limiter``, ``invite_rate_limiter``,
``join_rate_limiter``, ``route_preview_rate_limiter``,
``snap_rate_limiter``). This is single-process only: counters are lost on
restart and are not shared between workers. The Redis-backed upgrade path is
documented in ADR 0002. Memory is bounded by sliding-window pruning plus a
periodic cleanup pass.
"""

import time
import uuid

import jwt as pyjwt

from app.core.config import Settings, settings
from app.core.rate_limit import (
    RateLimiter,
    client_ip_from_request,
    route_preview_rate_limiter,
    snap_rate_limiter,
)
from tests.helpers import seed_invite, seed_session
from tests.routing_helpers import fixture_node_coords


def test_auth_rate_limit_per_client_ip(client) -> None:
    """21st POST /auth/anonymous from one IP is rejected; another IP is unaffected."""
    headers = {"X-Forwarded-For": "203.0.113.10"}
    for attempt in range(20):
        response = client.post("/auth/anonymous", headers=headers)
        assert response.status_code == 200, f"attempt {attempt}: {response.text}"

    response = client.post("/auth/anonymous", headers=headers)
    assert response.status_code == 429, response.text
    assert "Too many" in response.json()["detail"]

    response = client.post(
        "/auth/anonymous", headers={"X-Forwarded-For": "203.0.113.11"}
    )
    assert response.status_code == 200, response.text


def test_auth_anon_rate_limit_setting(client, monkeypatch) -> None:
    """AUTH_ANON_RATE_LIMIT_PER_MIN controls the anonymous-auth limit."""
    monkeypatch.delenv("AUTH_ANON_RATE_LIMIT_PER_MIN", raising=False)
    assert Settings(env="test", graph_path="").auth_anon_rate_limit_per_min == 20

    monkeypatch.setenv("AUTH_ANON_RATE_LIMIT_PER_MIN", "7")
    assert Settings(env="test", graph_path="").auth_anon_rate_limit_per_min == 7

    monkeypatch.setattr(settings, "auth_anon_rate_limit_per_min", 2)
    headers = {"X-Forwarded-For": "203.0.113.12"}
    for attempt in range(2):
        response = client.post("/auth/anonymous", headers=headers)
        assert response.status_code == 200, f"attempt {attempt}: {response.text}"

    response = client.post("/auth/anonymous", headers=headers)
    assert response.status_code == 429, response.text
    assert "Too many" in response.json()["detail"]


def test_public_invite_rate_limit_per_client_ip(client, pg, host) -> None:
    """31st public invite preview from one IP is rejected; another IP works."""
    session_id = seed_session(pg, host["id"])
    _, token = seed_invite(pg, session_id)
    headers = {"X-Forwarded-For": "203.0.113.30"}

    for attempt in range(30):
        response = client.get(f"/invites/{token}/public", headers=headers)
        assert response.status_code == 200, f"attempt {attempt}: {response.text}"

    response = client.get(f"/invites/{token}/public", headers=headers)
    assert response.status_code == 429, response.text
    assert "Too many" in response.json()["detail"]

    response = client.get(
        f"/invites/{token}/public",
        headers={"X-Forwarded-For": "203.0.113.31"},
    )
    assert response.status_code == 200, response.text


def test_refresh_rate_limit_per_client_ip(client) -> None:
    """21st POST /auth/refresh from one IP is rejected; another IP is unaffected."""
    now = int(time.time())
    token = pyjwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "iat": now,
            "exp": now + 300,
            "auth_time": now,
        },
        settings.jwt_secret,
        algorithm="HS256",
    )
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Forwarded-For": "203.0.113.20",
    }
    for attempt in range(20):
        response = client.post("/auth/refresh", headers=headers)
        assert response.status_code == 401, f"attempt {attempt}: {response.text}"
        assert response.json()["detail"]["code"] == "unknown_user"

    response = client.post("/auth/refresh", headers=headers)
    assert response.status_code == 429, response.text
    assert "Too many" in response.json()["detail"]

    response = client.post(
        "/auth/refresh",
        headers={
            "Authorization": f"Bearer {token}",
            "X-Forwarded-For": "203.0.113.21",
        },
    )
    assert response.status_code == 401, response.text


def test_forwarded_for_is_ignored_from_untrusted_peer() -> None:
    """A direct client cannot spoof its IP with X-Forwarded-For."""
    resolved = client_ip_from_request(
        "198.51.100.7",
        {"x-forwarded-for": "1.2.3.4"},
        ["10.0.0.1"],
    )
    assert resolved == "198.51.100.7"


def test_forwarded_for_is_honored_from_trusted_proxy_chain() -> None:
    resolved = client_ip_from_request(
        "10.0.0.1",
        {"x-forwarded-for": "1.2.3.4, 10.0.0.2"},
        ["10.0.0.1", "10.0.0.2"],
    )
    assert resolved == "1.2.3.4"


def test_forwarded_for_uses_rightmost_untrusted_hop() -> None:
    """Spoofed left entries cannot hide the real client appended by the proxy."""
    resolved = client_ip_from_request(
        "10.0.0.1",
        {"x-forwarded-for": "198.51.100.99, 203.0.113.7, 10.0.0.2"},
        ["10.0.0.1", "10.0.0.2"],
    )
    assert resolved == "203.0.113.7"


def test_forwarded_for_ignores_leftmost_spoof_when_peer_is_proxy() -> None:
    resolved = client_ip_from_request(
        "10.0.0.1",
        {"x-forwarded-for": "198.51.100.99, 203.0.113.8"},
        ["10.0.0.1"],
    )
    assert resolved == "203.0.113.8"


def test_client_ip_falls_back_to_unknown() -> None:
    assert client_ip_from_request(None, {}, []) == "unknown"


def test_invite_rate_limit(client, pg, host) -> None:
    """5 invite creations per minute per host, then 429."""
    session_id = seed_session(pg, host["id"])
    for attempt in range(5):
        response = client.post(
            f"/sessions/{session_id}/invites", headers=host["headers"]
        )
        assert response.status_code == 200, f"attempt {attempt}: {response.text}"

    response = client.post(
        f"/sessions/{session_id}/invites", headers=host["headers"]
    )
    assert response.status_code == 429, response.text


def test_join_rate_limit(client, pg, host, guest) -> None:
    """10 join attempts per minute per user, then 429."""
    session_id = seed_session(pg, host["id"])
    for attempt in range(10):
        response = client.post(
            f"/sessions/{session_id}/join",
            json={"invite_token": "not-a-real-invite"},
            headers=guest["headers"],
        )
        assert response.status_code == 400, f"attempt {attempt}: {response.text}"

    response = client.post(
        f"/sessions/{session_id}/join",
        json={"invite_token": "not-a-real-invite"},
        headers=guest["headers"],
    )
    assert response.status_code == 429, response.text


def test_route_preview_rate_limit(client, pg, host) -> None:
    """A host gets the configured number of route previews per minute."""
    session_id = seed_session(pg, host["id"])
    origin = fixture_node_coords(0, 0)
    destination = fixture_node_coords(0, 2)
    body = {
        "origin": {"lat": origin[0], "lon": origin[1]},
        "destination": {"lat": destination[0], "lon": destination[1]},
    }
    url = f"/sessions/{session_id}/route/preview"
    for attempt in range(route_preview_rate_limiter.max_attempts):
        response = client.post(url, headers=host["headers"], json=body)
        assert response.status_code == 200, f"attempt {attempt}: {response.text}"

    response = client.post(url, headers=host["headers"], json=body)
    assert response.status_code == 429, response.text

    # The snap limiter is separate from the route-preview limiter.
    point = fixture_node_coords(0, 0)
    response = client.post(
        f"/sessions/{session_id}/snap",
        headers=host["headers"],
        json={"lat": point[0], "lon": point[1]},
    )
    assert response.status_code == 200, response.text


def test_snap_rate_limit(client, pg, host) -> None:
    """A host gets the configured number of snaps per minute."""
    session_id = seed_session(pg, host["id"])
    point = fixture_node_coords(0, 0)
    body = {"lat": point[0], "lon": point[1]}
    url = f"/sessions/{session_id}/snap"
    for attempt in range(snap_rate_limiter.max_attempts):
        response = client.post(url, headers=host["headers"], json=body)
        assert response.status_code == 200, f"attempt {attempt}: {response.text}"

    response = client.post(url, headers=host["headers"], json=body)
    assert response.status_code == 429, response.text


def test_rate_limiter_window_expires() -> None:
    """Old hits leave the sliding window, so the key is allowed again."""
    limiter = RateLimiter(
        max_attempts=2, window_seconds=0.05, cleanup_interval_seconds=0.01
    )
    assert limiter.is_allowed("key")
    assert limiter.is_allowed("key")
    assert not limiter.is_allowed("key")

    time.sleep(0.06)
    assert limiter.is_allowed("key")


def test_rate_limiter_cleanup_removes_idle_buckets() -> None:
    """The periodic pass removes fully-stale buckets so memory stays bounded."""
    limiter = RateLimiter(
        max_attempts=5, window_seconds=1, cleanup_interval_seconds=0.01
    )
    assert limiter.is_allowed("idle")

    # Simulate a bucket that has been idle for longer than the window.
    limiter._last_hit["idle"] = 0.0
    limiter._buckets["idle"] = [0.0]
    limiter._last_cleanup = 0.0
    limiter._maybe_cleanup()

    assert "idle" not in limiter._buckets
    assert "idle" not in limiter._last_hit

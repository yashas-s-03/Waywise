"""WebSocket authentication, authorization and message-handling tests.

These tests are plain sync functions: Starlette's TestClient owns the event
loop, the app engine uses NullPool in ``ENV=test``, and seed data is written
with sync psycopg before connecting. No engine patching or dependency
overrides are used.
"""

import uuid

import pytest
from starlette.websockets import WebSocketDisconnect

from app.api import websocket as ws_module
from app.core.security import create_token
from tests.helpers import seed_session, seed_user


def _authenticate(ws, user_id: str) -> dict:
    ws.send_json({"type": "auth", "token": create_token(user_id)})
    return ws.receive_json()


def _expect_error_then_close(ws, code: str) -> None:
    message = ws.receive_json()
    assert message["type"] == "error"
    assert message["code"] == code, message
    with pytest.raises(WebSocketDisconnect):
        ws.receive_json()


def test_ws_rejects_invalid_token(client, pg) -> None:
    host_id = seed_user(pg)
    session_id = seed_session(pg, host_id)

    with client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
        ws.send_json({"type": "auth", "token": "not-a-jwt"})
        _expect_error_then_close(ws, "invalid_token")


def test_ws_rejects_unknown_user(client, pg) -> None:
    host_id = seed_user(pg)
    session_id = seed_session(pg, host_id)

    with client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
        ws.send_json({"type": "auth", "token": create_token(str(uuid.uuid4()))})
        _expect_error_then_close(ws, "unknown_user")


def test_ws_rejects_outsider(client, pg) -> None:
    host_id = seed_user(pg)
    outsider_id = seed_user(pg)
    session_id = seed_session(pg, host_id)

    with client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
        ws.send_json({"type": "auth", "token": create_token(outsider_id)})
        _expect_error_then_close(ws, "forbidden")


def test_ws_rejects_missing_session(client, pg) -> None:
    host_id = seed_user(pg)

    with client.websocket_connect(f"/ws/sessions/{uuid.uuid4()}") as ws:
        ws.send_json({"type": "auth", "token": create_token(host_id)})
        _expect_error_then_close(ws, "session_not_found")


def test_ws_rejects_revoked_guest(client, pg) -> None:
    """A guest whose session was revoked cannot open a WebSocket."""
    host_id = seed_user(pg)
    guest_id = seed_user(pg)
    session_id = seed_session(pg, host_id, guest_id, status="revoked")

    with client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
        ws.send_json({"type": "auth", "token": create_token(guest_id)})
        _expect_error_then_close(ws, "session_not_found")


def test_ws_rejects_ended_session(client, pg) -> None:
    host_id = seed_user(pg)
    guest_id = seed_user(pg)
    session_id = seed_session(pg, host_id, guest_id, status="ended")

    with client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
        ws.send_json({"type": "auth", "token": create_token(host_id)})
        _expect_error_then_close(ws, "session_not_found")


def test_ws_auth_timeout(client, pg, monkeypatch) -> None:
    host_id = seed_user(pg)
    session_id = seed_session(pg, host_id)
    monkeypatch.setattr(ws_module, "AUTH_TIMEOUT_SECONDS", 0.1)

    with client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
        _expect_error_then_close(ws, "auth_timeout")


def test_ws_sends_snapshot_on_connect(client, pg) -> None:
    host_id = seed_user(pg)
    guest_id = seed_user(pg)
    session_id = seed_session(pg, host_id, guest_id)

    with client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
        snapshot = _authenticate(ws, host_id)

    assert snapshot == {
        "type": "snapshot",
        "session_id": session_id,
        "status": "active",
        "version": 1,
        "host_id": host_id,
        "guest_id": guest_id,
        "closures": [],
        "pending_proposal": None,
        "accepted_proposal": None,
        "settings": {"auto_accept_host_proposals": False},
    }


def test_ws_ping_pong(client, pg) -> None:
    host_id = seed_user(pg)
    session_id = seed_session(pg, host_id)

    with client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
        assert _authenticate(ws, host_id)["type"] == "snapshot"
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}


def test_ws_rejects_invalid_json(client, pg) -> None:
    host_id = seed_user(pg)
    session_id = seed_session(pg, host_id)

    with client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
        assert _authenticate(ws, host_id)["type"] == "snapshot"
        ws.send_text("{not valid json")
        message = ws.receive_json()
        assert message["type"] == "error"
        assert message["code"] == "invalid_json"


def test_ws_rejects_unknown_message_type(client, pg) -> None:
    host_id = seed_user(pg)
    session_id = seed_session(pg, host_id)

    with client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
        assert _authenticate(ws, host_id)["type"] == "snapshot"
        ws.send_json({"type": "nonsense"})
        message = ws.receive_json()
        assert message["type"] == "error"
        assert message["code"] == "unknown_message_type"


def test_ws_rejects_oversized_message(client, pg) -> None:
    host_id = seed_user(pg)
    session_id = seed_session(pg, host_id)

    with client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
        assert _authenticate(ws, host_id)["type"] == "snapshot"
        ws.send_text("x" * (ws_module.MAX_MESSAGE_BYTES + 1))
        message = ws.receive_json()
        assert message["type"] == "error"
        assert message["code"] == "message_too_large"
        with pytest.raises(WebSocketDisconnect) as exc_info:
            ws.receive_json()
        assert exc_info.value.code == 1009


def test_ws_rejects_oversized_auth_message(client, pg) -> None:
    host_id = seed_user(pg)
    session_id = seed_session(pg, host_id)

    with client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
        ws.send_text("x" * (ws_module.MAX_MESSAGE_BYTES + 1))
        message = ws.receive_json()
        assert message["type"] == "error"
        assert message["code"] == "message_too_large"
        with pytest.raises(WebSocketDisconnect) as exc_info:
            ws.receive_json()
        assert exc_info.value.code == 1009


def test_ws_host_cannot_send_guest_position(client, pg) -> None:
    host_id = seed_user(pg)
    guest_id = seed_user(pg)
    session_id = seed_session(pg, host_id, guest_id)

    with client.websocket_connect(f"/ws/sessions/{session_id}") as ws:
        assert _authenticate(ws, host_id)["type"] == "snapshot"
        ws.send_json(
            {"type": "guest_position", "lat": 12.9, "lng": 77.5, "version": 1}
        )
        message = ws.receive_json()
        assert message["type"] == "error"
        assert message["code"] == "forbidden"


def test_ws_guest_position_fanout(client, pg) -> None:
    host_id = seed_user(pg)
    guest_id = seed_user(pg)
    session_id = seed_session(pg, host_id, guest_id)

    with (
        client.websocket_connect(f"/ws/sessions/{session_id}") as host_ws,
        client.websocket_connect(f"/ws/sessions/{session_id}") as guest_ws,
    ):
        assert _authenticate(host_ws, host_id)["type"] == "snapshot"
        assert _authenticate(guest_ws, guest_id)["type"] == "snapshot"

        guest_ws.send_json(
            {"type": "guest_position", "lat": 12.9, "lng": 77.5, "version": 1}
        )

        for ws in (host_ws, guest_ws):
            message = ws.receive_json()
            assert message["type"] == "guest_position"
            assert message["session_id"] == session_id
            assert message["guest_id"] == guest_id
            assert message["lat"] == 12.9
            assert message["lng"] == 77.5

"""WebSocket endpoint for realtime session synchronization.

Per ADR 0002:
- Endpoint: /ws/sessions/{session_id}
- Authenticate with a first message {"type":"auth","token":...} within a short timeout
- Messages are a versioned discriminated union; every state message carries session version
- On connect: send full snapshot; clients reconnect with last_version; server replies with fresh snapshot
- Heartbeats detect dead connections
- ConnectionHub abstraction with in-memory default
- Commands go through REST; WS is for server-to-client fan-out plus guest position
"""

import asyncio
import json
import logging
import time
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Iterable
from dataclasses import dataclass, field
from typing import Any

import jwt as pyjwt
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status
from fastapi.exceptions import HTTPException

from app.core.security import decode_token
from app.db.engine import SessionLocal
from app.db.models import Session as DbSession
from app.db.models import User as DbUser
from app.realtime_schemas import AuthMessage, GuestPositionMessage
from app.route_control import service as route_control_service
from app.route_control.schemas import ServerEventMessage
from app.route_control.service import RouteControlError
from app.routing.errors import RoutingError
from app.routing.execution import RoutingService

logger = logging.getLogger(__name__)

router = APIRouter()


# ── In-memory connection hub (default implementation per ADR 0002) ──
# An optional Redis pub/sub implementation can be swapped behind the same interface.


class ConnectionHub:
    """Manages WebSocket connections per session with publish/subscribe."""

    def __init__(self) -> None:
        self._connections: dict[str, list[WebSocket]] = defaultdict(list)
        self._lock = asyncio.Lock()

    async def connect(self, session_id: str, websocket: WebSocket) -> None:
        async with self._lock:
            self._connections[session_id].append(websocket)

    async def disconnect(self, session_id: str, websocket: WebSocket) -> None:
        async with self._lock:
            conns = self._connections.get(session_id, [])
            if websocket in conns:
                conns.remove(websocket)
            if not conns:
                self._connections.pop(session_id, None)

    async def publish(self, session_id: str, message: dict[str, Any]) -> None:
        async with self._lock:
            conns = list(self._connections.get(session_id, []))
        dead: list[WebSocket] = []
        for ws in conns:
            try:
                await ws.send_json(message)
            except (WebSocketDisconnect, RuntimeError):
                dead.append(ws)
        if dead:
            async with self._lock:
                for ws in dead:
                    conns = self._connections.get(session_id, [])
                    if ws in conns:
                        conns.remove(ws)

    def session_connection_count(self, session_id: str) -> int:
        return len(self._connections.get(session_id, []))


hub = ConnectionHub()


async def publish_events(events: Iterable[ServerEventMessage]) -> None:
    """Fan out committed state events, strictly scoped by session id."""
    for event in events:
        await hub.publish(event.session_id, event.model_dump(mode="json"))


# Realtime message schemas live in app.realtime_schemas so the same models can
# be exported as JSON Schema contracts without importing this API module.


# ── Client state ──────────────────────────────────────────────────────────


@dataclass
class ClientState:
    websocket: WebSocket
    session_id: str
    user_id: uuid.UUID
    authenticated: bool = False
    last_version: int = 0
    last_ping: float = field(default_factory=time.time)


# ── Constants ─────────────────────────────────────────────────────────────

AUTH_TIMEOUT_SECONDS = 10
HEARTBEAT_INTERVAL_SECONDS = 30
HEARTBEAT_TIMEOUT_SECONDS = 60
# Maximum size of a single client frame. Prevents memory exhaustion from
# oversized JSON payloads (notably a huge guest_position or auth token).
MAX_MESSAGE_BYTES = 64 * 1024


async def _run_guarded(name: str, awaitable: Awaitable[None]) -> None:
    """Run a background WebSocket task and log unexpected failures.

    This is the single broad catch in this module: authentication and
    heartbeat tasks must never take down the connection loop with an
    unhandled exception, but the failure still needs to be visible in logs.
    """
    try:
        await awaitable
    except Exception:  # noqa: BLE001  # top-level task safety net; logged below
        logger.exception("%s task failed", name)


# ── WebSocket endpoint ────────────────────────────────────────────────────

@router.websocket("/ws/sessions/{session_id}")
async def websocket_session(websocket: WebSocket, session_id: str) -> None:
    await websocket.accept()

    client: ClientState | None = None
    auth_event = asyncio.Event()

    async def wait_for_auth() -> None:
        nonlocal client
        try:
            raw = await asyncio.wait_for(websocket.receive_text(), timeout=AUTH_TIMEOUT_SECONDS)
            if len(raw.encode("utf-8")) > MAX_MESSAGE_BYTES:
                await websocket.send_json(
                    {
                        "type": "error",
                        "code": "message_too_large",
                        "message": "Message exceeds the maximum allowed size",
                    }
                )
                await websocket.close(code=status.WS_1009_MESSAGE_TOO_BIG)
                auth_event.set()
                return
            data = json.loads(raw)
            msg = AuthMessage(**data)

            try:
                user_id = uuid.UUID(decode_token(msg.token))
            except (ValueError, pyjwt.InvalidTokenError, HTTPException):
                await websocket.send_json(
                    {"type": "error", "code": "invalid_token", "message": "Invalid or expired token"}
                )
                await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
                auth_event.set()
                return

            async with SessionLocal() as db:
                user = await db.get(DbUser, user_id)
                if user is None:
                    await websocket.send_json(
                        {"type": "error", "code": "unknown_user", "message": "Unknown user"}
                    )
                    await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
                    auth_event.set()
                    return

            client = ClientState(
                websocket=websocket,
                session_id=session_id,
                user_id=user_id,
                authenticated=True,
            )
        except TimeoutError:
            await websocket.send_json(
                {"type": "error", "code": "auth_timeout", "message": "Authentication timeout"}
            )
        finally:
            auth_event.set()

    async def heartbeat() -> None:
        while client is not None and client.authenticated:
            await asyncio.sleep(HEARTBEAT_INTERVAL_SECONDS)
            if client is None or not client.authenticated:
                break
            now = time.time()
            if now - client.last_ping > HEARTBEAT_TIMEOUT_SECONDS:
                logger.warning("Heartbeat timeout for session %s", session_id)
                try:
                    await websocket.close(code=status.WS_1001_GOING_AWAY)
                except (WebSocketDisconnect, RuntimeError):
                    pass
                break
            try:
                await websocket.send_json({"type": "ping"})
            except (WebSocketDisconnect, RuntimeError):
                break

    auth_task = asyncio.create_task(_run_guarded("auth", wait_for_auth()))
    heartbeat_task = asyncio.create_task(_run_guarded("heartbeat", heartbeat()))

    await auth_event.wait()
    auth_task.cancel()
    heartbeat_task.cancel()

    if client is None or not client.authenticated:
        try:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        except (WebSocketDisconnect, RuntimeError):
            pass
        return

    # Verify session exists and user is authorized
    async with SessionLocal() as db:
        session = await db.get(DbSession, client.session_id)

    if session is None:
        await websocket.send_json(
            {"type": "error", "code": "session_not_found", "message": "Session not found"}
        )
        try:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        except (WebSocketDisconnect, RuntimeError):
            pass
        return

    # Authorization: only host or guest may connect
    if str(session.host_id) != str(client.user_id) and str(session.guest_id or "") != str(
        client.user_id
    ):
        await websocket.send_json(
            {"type": "error", "code": "forbidden", "message": "Not a member of this session"}
        )
        try:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        except (WebSocketDisconnect, RuntimeError):
            pass
        return

    # Session must be active
    if session.status != "active":
        await websocket.send_json(
            {"type": "error", "code": "session_not_found", "message": "Session not found"}
        )
        try:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        except (WebSocketDisconnect, RuntimeError):
            pass
        return

    routing = getattr(websocket.app.state, "routing_service", None)
    if not isinstance(routing, RoutingService):
        await websocket.send_json(
            {
                "type": "error",
                "code": "routing_unavailable",
                "message": "Routing service is not ready",
            }
        )
        try:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        except (WebSocketDisconnect, RuntimeError):
            pass
        return

    try:
        async with SessionLocal() as snapshot_db:
            snapshot, expired_events = await route_control_service.build_snapshot(
                snapshot_db, routing=routing, session_id=session.id
            )
    except (RouteControlError, RoutingError) as exc:
        await websocket.send_json(
            {"type": "error", "code": exc.code, "message": str(exc)}
        )
        try:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        except (WebSocketDisconnect, RuntimeError):
            pass
        return

    await hub.connect(session_id, websocket)
    try:
        await websocket.send_json(snapshot.model_dump(mode="json"))
        await publish_events(expired_events)

        while True:
            try:
                raw = await websocket.receive_text()
            except WebSocketDisconnect:
                break

            if len(raw.encode("utf-8")) > MAX_MESSAGE_BYTES:
                await websocket.send_json(
                    {
                        "type": "error",
                        "code": "message_too_large",
                        "message": "Message exceeds the maximum allowed size",
                    }
                )
                await websocket.close(code=status.WS_1009_MESSAGE_TOO_BIG)
                break

            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                await websocket.send_json(
                    {"type": "error", "code": "invalid_json", "message": "Invalid JSON message"}
                )
                continue

            msg_type = data.get("type")

            if msg_type == "ping":
                if client:
                    client.last_ping = time.time()
                await websocket.send_json({"type": "pong"})
            elif msg_type == "guest_position":
                if not client or not client.authenticated:
                    await websocket.send_json(
                        {"type": "error", "code": "not_authenticated", "message": "Must authenticate first"}
                    )
                    continue
                if str(session.guest_id) != str(client.user_id):
                    await websocket.send_json(
                        {"type": "error", "code": "forbidden", "message": "Only the guest can send position"}
                    )
                    continue
                pos = GuestPositionMessage(**data)
                await hub.publish(
                    session_id,
                    {
                        "type": "guest_position",
                        "session_id": session_id,
                        "lat": pos.lat,
                        "lng": pos.lng,
                        "version": session.version,
                        "guest_id": str(client.user_id),
                    },
                )
            elif msg_type == "auth":
                await websocket.send_json(
                    {"type": "error", "code": "already_authenticated", "message": "Already authenticated"}
                )
            else:
                await websocket.send_json(
                    {
                        "type": "error",
                        "code": "unknown_message_type",
                        "message": f"Unknown message type: {msg_type}",
                    }
                )
    except WebSocketDisconnect:
        pass
    finally:
        await hub.disconnect(session_id, websocket)

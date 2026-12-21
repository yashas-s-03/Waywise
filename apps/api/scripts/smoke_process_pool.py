"""Manual end-to-end smoke test on the real road graph and process pool.

Run from ``apps/api`` (requires the local test database and the ignored real
graph built under ``data/graph.npz``)::

    .venv/bin/python -m scripts.smoke_process_pool

The script forces the process-pool backend (``ENV=development`` and
``ROUTE_EXECUTION=process``), drives the real HTTP/WebSocket API through
Starlette's TestClient, creates a session/invite, has the guest join, creates
a real route proposal, verifies realtime fan-out to both host and guest, has
the guest accept it, and cleans up the rows it created. It refuses to run
against a database whose name does not end in ``_test``.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

API_ROOT = Path(__file__).resolve().parents[1]
REAL_GRAPH_PATH = API_ROOT / "data" / "graph.npz"

# Must be set before any ``app.*`` import so pydantic-settings builds the
# runtime configuration for a process-pool (non-test) app.
os.environ["ENV"] = "development"
os.environ["ROUTE_EXECUTION"] = "process"
os.environ.setdefault("ROUTE_WORKERS", "2")
os.environ.setdefault("ROUTE_MAX_CONCURRENCY", "2")
os.environ.setdefault("GRAPH_PATH", str(REAL_GRAPH_PATH))
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://waywise_test:waywise_test@localhost:5433/waywise_test",
)
os.environ.setdefault(
    "JWT_SECRET",
    "waywise-local-smoke-secret-key-that-is-thirty-two-bytes!!",
)

ORIGIN = (12.9756, 77.6068)  # MG Road Metro Station
DESTINATION = (12.9780, 77.6408)  # Indiranagar Metro Station


def _sync_dsn() -> str:
    return os.environ["DATABASE_URL"].replace("+asyncpg", "").replace(
        "+psycopg", ""
    )


def _database_name() -> str:
    return os.environ["DATABASE_URL"].rsplit("/", 1)[-1].split("?", 1)[0]


def _ensure_schema() -> None:
    import psycopg

    with psycopg.connect(_sync_dsn(), autocommit=True) as conn:
        exists = conn.execute(
            "SELECT to_regclass('public.sessions'), to_regclass('public.proposals')"
        ).fetchone()
    if exists is not None and all(exists):
        return
    print("Schema missing; running alembic upgrade head...")
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=API_ROOT,
        env=os.environ.copy(),
        check=True,
    )


def _cleanup(
    session_id: str | None,
    user_ids: list[str],
) -> None:
    if session_id is None and not user_ids:
        return
    import psycopg

    with psycopg.connect(_sync_dsn(), autocommit=True) as conn:
        if session_id is not None:
            conn.execute(
                "UPDATE sessions SET active_proposal_id = NULL WHERE id = %s",
                (session_id,),
            )
            conn.execute(
                "DELETE FROM proposals WHERE session_id = %s", (session_id,)
            )
            conn.execute(
                "DELETE FROM closures WHERE session_id = %s", (session_id,)
            )
            conn.execute(
                "DELETE FROM invites WHERE session_id = %s", (session_id,)
            )
            conn.execute("DELETE FROM sessions WHERE id = %s", (session_id,))
        for user_id in user_ids:
            conn.execute(
                "DELETE FROM audit_events WHERE actor_id = %s", (user_id,)
            )
            conn.execute("DELETE FROM users WHERE id = %s", (user_id,))


def _coord(point: tuple[float, float]) -> dict[str, float]:
    return {"lat": point[0], "lon": point[1]}


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _receive_state(ws, expected_type: str, version: int) -> dict:
    message = ws.receive_json()
    assert message["type"] == expected_type, message
    assert message["version"] == version, message
    return message


def main() -> int:
    if not REAL_GRAPH_PATH.is_file():
        print(
            f"error: real graph not found at {REAL_GRAPH_PATH}; build it first",
            file=sys.stderr,
        )
        return 1
    database_name = _database_name()
    if not database_name.endswith("_test"):
        print(
            "error: refusing to run smoke mutations against database "
            f"{database_name!r}; use a database name ending in '_test'",
            file=sys.stderr,
        )
        return 1

    _ensure_schema()

    from fastapi.testclient import TestClient

    from app.main import app
    from app.routing.execution import ProcessPoolBackend

    user_ids: list[str] = []
    session_id: str | None = None
    try:
        with TestClient(app) as client:
            service = client.app.state.routing_service
            backend = service._backend
            assert isinstance(backend, ProcessPoolBackend), type(backend).__name__
            assert client.app.state.graph_sha
            graph_sha = client.app.state.graph_sha
            metadata = client.get("/graph/info")
            assert metadata.status_code == 200, metadata.text
            graph_info = metadata.json()
            print(
                "backend=ProcessPoolBackend "
                f"workers={settings_route_workers()} "
                f"graph_nodes={graph_info['nodes']} "
                f"graph_edges={graph_info['directed_edges']} "
                f"graph_sha={graph_sha}"
            )

            host = client.post("/auth/anonymous")
            assert host.status_code == 200, host.text
            host_data = host.json()
            user_ids.append(host_data["user_id"])
            guest = client.post("/auth/anonymous")
            assert guest.status_code == 200, guest.text
            guest_data = guest.json()
            user_ids.append(guest_data["user_id"])
            host_headers = _auth_headers(host_data["token"])
            guest_headers = _auth_headers(guest_data["token"])

            created = client.post("/sessions", headers=host_headers)
            assert created.status_code == 200, created.text
            session_id = created.json()["id"]
            invite = client.post(
                f"/sessions/{session_id}/invites", headers=host_headers
            )
            assert invite.status_code == 200, invite.text
            joined = client.post(
                f"/sessions/{session_id}/join",
                headers=guest_headers,
                json={"invite_token": invite.json()["token"]},
            )
            assert joined.status_code == 200, joined.text
            assert joined.json()["guest_id"] == guest_data["user_id"]
            print(f"session_id={session_id} host_joined=true guest_joined=true")

            with (
                client.websocket_connect(f"/ws/sessions/{session_id}") as host_ws,
                client.websocket_connect(f"/ws/sessions/{session_id}") as guest_ws,
            ):
                host_ws.send_json(
                    {"type": "auth", "token": host_data["token"]}
                )
                guest_ws.send_json(
                    {"type": "auth", "token": guest_data["token"]}
                )
                host_snapshot = host_ws.receive_json()
                guest_snapshot = guest_ws.receive_json()
                assert host_snapshot["type"] == "snapshot", host_snapshot
                assert guest_snapshot["type"] == "snapshot", guest_snapshot
                assert host_snapshot["version"] == 1
                assert guest_snapshot["version"] == 1
                print("realtime=snapshot host_version=1 guest_version=1")

                proposal_response = client.post(
                    f"/sessions/{session_id}/proposals",
                    headers=host_headers,
                    json={
                        "origin": _coord(ORIGIN),
                        "destination": _coord(DESTINATION),
                        "via_points": [],
                        "blocked_edge_ids": [],
                        "use_closures": True,
                        "note": "real graph smoke",
                    },
                )
                assert proposal_response.status_code == 200, proposal_response.text
                proposal = proposal_response.json()
                assert proposal["status"] == "pending"
                assert proposal["seq"] == 1
                assert proposal["graph_sha"] == graph_sha
                result = proposal["result"]
                assert result["edge_ids"]
                assert result["polyline6"]
                assert result["distance_m"] > 0
                assert result["duration_s"] > 0
                print(
                    f"proposal_id={proposal['id']} status={proposal['status']} "
                    f"route_edges={len(result['edge_ids'])} "
                    f"distance_m={result['distance_m']:.1f} "
                    f"duration_s={result['duration_s']:.1f}"
                )

                for ws in (host_ws, guest_ws):
                    event = _receive_state(ws, "proposal.created", 2)
                    assert event["session_id"] == session_id
                    assert event["proposal"]["id"] == proposal["id"]
                print("realtime=proposal.created version=2 recipients=host,guest")

                accepted_response = client.post(
                    f"/sessions/{session_id}/proposals/{proposal['id']}/accept",
                    headers=guest_headers,
                )
                assert accepted_response.status_code == 200, accepted_response.text
                accepted = accepted_response.json()
                assert accepted["status"] == "accepted"
                assert accepted["decided_by"] == guest_data["user_id"]
                for ws in (host_ws, guest_ws):
                    event = _receive_state(ws, "proposal.updated", 3)
                    assert event["proposal"]["status"] == "accepted"
                print("realtime=proposal.updated status=accepted version=3 recipients=host,guest")
    finally:
        _cleanup(session_id, user_ids)

    print("SMOKE OK")
    return 0


def settings_route_workers() -> int:
    from app.core.config import settings

    return settings.route_workers


if __name__ == "__main__":
    raise SystemExit(main())

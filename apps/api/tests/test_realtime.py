"""Realtime fan-out, session scoping, snapshot, and post-commit event tests."""

from __future__ import annotations

import json
import uuid
from typing import Any

import anyio
import pytest

from app.route_control import service
from tests.helpers import make_user, seed_session
from tests.routing_helpers import (
    fixture_node_coords,
    load_fixture_graph,
)
from tests.test_ws import _authenticate


def _coord(point: tuple[float, float]) -> dict[str, float]:
    return {"lat": point[0], "lon": point[1]}


def _proposal_body(note: str = "take this route") -> dict[str, Any]:
    return {
        "origin": _coord(fixture_node_coords(0, 0)),
        "destination": _coord(fixture_node_coords(0, 2)),
        "via_points": [],
        "blocked_edge_ids": [],
        "use_closures": True,
        "note": note,
    }


async def _receive_or_timeout(ws, timeout: float) -> dict[str, Any]:
    with anyio.move_on_after(timeout) as scope:
        message = await ws._send_rx.receive()
    if scope.cancelled_caught:
        raise TimeoutError("no WebSocket message")
    ws._raise_on_close(message)
    return json.loads(message["text"])


def _assert_no_message(ws, timeout: float = 0.3) -> None:
    with pytest.raises(TimeoutError):
        ws.portal.call(_receive_or_timeout, ws, timeout)


def _create_closure(client, session_id: str, host, edge_id: str) -> dict[str, Any]:
    response = client.post(
        f"/sessions/{session_id}/closures",
        headers=host["headers"],
        json={"edge_id": edge_id, "label": "road closed"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _create_proposal(client, session_id: str, host, note: str = "route") -> dict[str, Any]:
    response = client.post(
        f"/sessions/{session_id}/proposals",
        headers=host["headers"],
        json=_proposal_body(note),
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_members_receive_events_for_committed_state_changes(
    client, pg, host, guest
) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    edge_id = load_fixture_graph().edge_id(0)

    with (
        client.websocket_connect(f"/ws/sessions/{session_id}") as host_ws,
        client.websocket_connect(f"/ws/sessions/{session_id}") as guest_ws,
    ):
        assert _authenticate(host_ws, host["id"])["version"] == 1
        assert _authenticate(guest_ws, guest["id"])["version"] == 1

        closure = _create_closure(client, session_id, host, edge_id)
        assert len(closure["edge_polylines"]) == len(closure["edge_ids"])
        assert all(closure["edge_polylines"])
        for ws in (host_ws, guest_ws):
            event = ws.receive_json()
            assert event["closure"]["edge_polylines"] == closure["edge_polylines"]
            assert event == {
                "type": "closure.created",
                "session_id": session_id,
                "version": 2,
                "closure": closure,
            }

        proposal = _create_proposal(client, session_id, host)
        for ws in (host_ws, guest_ws):
            event = ws.receive_json()
            assert event == {
                "type": "proposal.created",
                "session_id": session_id,
                "version": 3,
                "proposal": proposal,
            }

        accepted = client.post(
            f"/sessions/{session_id}/proposals/{proposal['id']}/accept",
            headers=guest["headers"],
        )
        assert accepted.status_code == 200, accepted.text
        for ws in (host_ws, guest_ws):
            event = ws.receive_json()
            assert event == {
                "type": "proposal.updated",
                "session_id": session_id,
                "version": 4,
                "proposal": accepted.json(),
            }

        settings = client.put(
            f"/sessions/{session_id}/settings/auto-accept",
            headers=guest["headers"],
            json={"auto_accept_host_proposals": True},
        )
        assert settings.status_code == 200, settings.text
        for ws in (host_ws, guest_ws):
            event = ws.receive_json()
            assert event == {
                "type": "settings.updated",
                "session_id": session_id,
                "version": 5,
                "settings": {"auto_accept_host_proposals": True},
            }

        removed = client.delete(
            f"/sessions/{session_id}/closures/{closure['id']}",
            headers=host["headers"],
        )
        assert removed.status_code == 200, removed.text
        for ws in (host_ws, guest_ws):
            event = ws.receive_json()
            assert event == {
                "type": "closure.removed",
                "session_id": session_id,
                "version": 6,
                "closure": removed.json(),
            }


def test_events_are_scoped_to_the_session_and_its_members(
    client, pg, host, guest, outsider
) -> None:
    session_a = seed_session(pg, host["id"], guest["id"])
    other_host = make_user(pg)
    other_guest = make_user(pg)
    session_b = seed_session(pg, other_host["id"], other_guest["id"])
    edge_id = load_fixture_graph().edge_id(0)

    with client.websocket_connect(f"/ws/sessions/{session_b}") as other_ws:
        assert _authenticate(other_ws, other_guest["id"])["type"] == "snapshot"

        # An outsider cannot establish a WebSocket on session A at all.
        with client.websocket_connect(f"/ws/sessions/{session_a}") as outsider_ws:
            outsider_ws.send_json(
                {"type": "auth", "token": outsider["token"]}
            )
            denied = outsider_ws.receive_json()
            assert denied["type"] == "error"
            assert denied["code"] == "forbidden"

        with client.websocket_connect(f"/ws/sessions/{session_a}") as guest_ws:
            assert _authenticate(guest_ws, guest["id"])["type"] == "snapshot"

            closure = _create_closure(client, session_a, host, edge_id)
            event = guest_ws.receive_json()
            assert event["type"] == "closure.created"
            assert event["closure"] == closure
            assert event["session_id"] == session_a

            proposal = _create_proposal(client, session_a, host)
            event = guest_ws.receive_json()
            assert event["type"] == "proposal.created"
            assert event["proposal"] == proposal

            # The member of the other session received nothing.
            _assert_no_message(other_ws)


def test_connect_snapshot_contains_closures_proposals_and_settings(
    client, pg, host, guest
) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    edge_id = load_fixture_graph().edge_id(0)

    closure = _create_closure(client, session_id, host, edge_id)
    enabled = client.put(
        f"/sessions/{session_id}/settings/auto-accept",
        headers=guest["headers"],
        json={"auto_accept_host_proposals": True},
    )
    assert enabled.status_code == 200, enabled.text
    accepted = _create_proposal(client, session_id, host, note="accepted route")
    assert accepted["status"] == "accepted"
    assert accepted["auto_accepted"] is True
    disabled = client.put(
        f"/sessions/{session_id}/settings/auto-accept",
        headers=guest["headers"],
        json={"auto_accept_host_proposals": False},
    )
    assert disabled.status_code == 200, disabled.text
    pending = _create_proposal(client, session_id, host, note="pending route")
    assert pending["status"] == "pending"

    session_row = pg.execute(
        "SELECT version FROM sessions WHERE id = %s", (uuid.UUID(session_id),)
    ).fetchone()
    with client.websocket_connect(f"/ws/sessions/{session_id}") as guest_ws:
        snapshot = _authenticate(guest_ws, guest["id"])

    assert snapshot["closures"][0]["edge_polylines"] == closure["edge_polylines"]
    assert all(snapshot["closures"][0]["edge_polylines"])
    assert snapshot == {
        "type": "snapshot",
        "session_id": session_id,
        "status": "active",
        "version": session_row["version"],
        "host_id": host["id"],
        "guest_id": guest["id"],
        "closures": [closure],
        "pending_proposal": pending,
        "accepted_proposal": accepted,
        "settings": {"auto_accept_host_proposals": False},
    }


def test_snapshot_batches_closure_geometry_and_tolerates_stale_edges(
    client, pg, host, guest, monkeypatch
) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    graph = load_fixture_graph()
    first = _create_closure(client, session_id, host, graph.edge_id(0))
    second = _create_closure(client, session_id, host, graph.edge_id(4))

    missing_edge = "999999:1:2:0"
    stale_edge_ids = [second["edge_ids"][0], missing_edge]
    pg.execute(
        "UPDATE closures SET edge_ids = %s, graph_sha = %s WHERE id = %s",
        (
            json.dumps(stale_edge_ids),
            "0" * 64,
            uuid.UUID(second["id"]),
        ),
    )

    routing = client.app.state.routing_service
    original = routing.edge_polylines
    calls: list[list[str]] = []

    async def spy(edge_ids, *, deadline_s):
        calls.append(list(edge_ids))
        return await original(edge_ids, deadline_s=deadline_s)

    monkeypatch.setattr(routing, "edge_polylines", spy)
    with client.websocket_connect(f"/ws/sessions/{session_id}") as guest_ws:
        snapshot = _authenticate(guest_ws, guest["id"])

    assert len(calls) == 1
    by_id = {item["id"]: item for item in snapshot["closures"]}
    assert by_id[first["id"]]["edge_polylines"] == first["edge_polylines"]
    assert by_id[second["id"]]["edge_polylines"] == []
    expected_ids = list(dict.fromkeys([*first["edge_ids"], *stale_edge_ids]))
    assert calls[0] == expected_ids


def test_superseded_and_expired_changes_emit_proposal_updated(
    client, pg, host, guest
) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    with client.websocket_connect(f"/ws/sessions/{session_id}") as guest_ws:
        snapshot = _authenticate(guest_ws, guest["id"])
        assert snapshot["version"] == 1

        first = _create_proposal(client, session_id, host, note="first")
        assert guest_ws.receive_json() == {
            "type": "proposal.created",
            "session_id": session_id,
            "version": 2,
            "proposal": first,
        }

        second = _create_proposal(client, session_id, host, note="second")
        superseded_event = guest_ws.receive_json()
        assert superseded_event["type"] == "proposal.updated"
        assert superseded_event["version"] == 3
        assert superseded_event["proposal"]["id"] == first["id"]
        assert superseded_event["proposal"]["status"] == "superseded"
        assert superseded_event["proposal"]["decided_at"] is not None
        assert guest_ws.receive_json() == {
            "type": "proposal.created",
            "session_id": session_id,
            "version": 3,
            "proposal": second,
        }

        # Expiry observed on a read commits first, then publishes the update.
        pg.execute(
            "UPDATE proposals SET expires_at = now() - interval '1 second' "
            "WHERE id = %s",
            (uuid.UUID(second["id"]),),
        )
        listed = client.get(
            f"/sessions/{session_id}/proposals", headers=host["headers"]
        )
        assert listed.status_code == 200, listed.text
        assert listed.json()["proposals"][0]["status"] == "expired"
        expired_event = guest_ws.receive_json()
        assert expired_event["type"] == "proposal.updated"
        assert expired_event["version"] == 4
        assert expired_event["proposal"]["id"] == second["id"]
        assert expired_event["proposal"]["status"] == "expired"

        # Expiry observed on accept still publishes the expired event even
        # though the HTTP decision is rejected with 409.
        third = _create_proposal(client, session_id, host, note="third")
        assert guest_ws.receive_json()["type"] == "proposal.created"
        pg.execute(
            "UPDATE proposals SET expires_at = now() - interval '1 second' "
            "WHERE id = %s",
            (uuid.UUID(third["id"]),),
        )
        rejected = client.post(
            f"/sessions/{session_id}/proposals/{third['id']}/accept",
            headers=guest["headers"],
        )
        assert rejected.status_code == 409, rejected.text
        assert rejected.json()["detail"]["code"] == "invalid_transition"
        expired_event = guest_ws.receive_json()
        assert expired_event["type"] == "proposal.updated"
        assert expired_event["proposal"]["id"] == third["id"]
        assert expired_event["proposal"]["status"] == "expired"


def test_failed_transaction_emits_no_event(
    client, pg, host, guest, monkeypatch
) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])

    with client.websocket_connect(f"/ws/sessions/{session_id}") as guest_ws:
        assert _authenticate(guest_ws, guest["id"])["type"] == "snapshot"

        async def fail_audit(*args, **kwargs) -> None:
            raise RuntimeError("forced transaction failure")

        monkeypatch.setattr(service.crud, "audit", fail_audit)
        with pytest.raises(RuntimeError, match="forced transaction failure"):
            client.post(
                f"/sessions/{session_id}/proposals",
                headers=host["headers"],
                json=_proposal_body(),
            )

        assert pg.execute("SELECT count(*) AS n FROM proposals").fetchone()["n"] == 0
        session_row = pg.execute(
            "SELECT version, proposal_seq FROM sessions WHERE id = %s",
            (uuid.UUID(session_id),),
        ).fetchone()
        assert session_row["version"] == 1
        assert session_row["proposal_seq"] == 0
        _assert_no_message(guest_ws)


def test_reconnect_snapshot_has_latest_version_and_events_continue(
    client, pg, host, guest
) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    edge_id = load_fixture_graph().edge_id(0)
    closure = _create_closure(client, session_id, host, edge_id)

    with client.websocket_connect(f"/ws/sessions/{session_id}") as guest_ws:
        snapshot = _authenticate(guest_ws, guest["id"])
        assert snapshot["version"] == 2
        assert snapshot["closures"] == [closure]

        proposal = _create_proposal(client, session_id, host, note="first")
        event = guest_ws.receive_json()
        assert event["type"] == "proposal.created"
        assert event["version"] == 3
        assert event["proposal"]["id"] == proposal["id"]

    accepted = client.post(
        f"/sessions/{session_id}/proposals/{proposal['id']}/accept",
        headers=guest["headers"],
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "accepted"

    with client.websocket_connect(f"/ws/sessions/{session_id}") as guest_ws:
        snapshot = _authenticate(guest_ws, guest["id"])
        assert snapshot["type"] == "snapshot"
        assert snapshot["version"] == 4
        assert snapshot["closures"] == [closure]
        assert snapshot["pending_proposal"] is None
        assert snapshot["accepted_proposal"]["id"] == proposal["id"]
        assert snapshot["accepted_proposal"]["status"] == "accepted"

        second = _create_proposal(client, session_id, host, note="second")
        event = guest_ws.receive_json()
        assert event["type"] == "proposal.created"
        assert event["version"] == 5
        assert event["proposal"]["id"] == second["id"]

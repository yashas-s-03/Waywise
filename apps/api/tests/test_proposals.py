"""Route proposal recomputation, state machine, expiry, concurrency, and settings."""

from __future__ import annotations

import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any

import psycopg
import pytest

from app.core.config import settings
from app.routing.router import route
from tests.helpers import seed_session
from tests.routing_helpers import (
    fixture_node_coords,
    fixture_node_id,
    load_fixture_graph,
)


def _coord(point: tuple[float, float]) -> dict[str, float]:
    return {"lat": point[0], "lon": point[1]}


def _proposal_body(
    origin: tuple[float, float] | None = None,
    destination: tuple[float, float] | None = None,
    *,
    via_points: list[tuple[float, float]] | None = None,
    blocked_edge_ids: list[str] | None = None,
    use_closures: bool = True,
    note: str = "",
) -> dict[str, Any]:
    origin = origin if origin is not None else fixture_node_coords(0, 0)
    destination = destination if destination is not None else fixture_node_coords(0, 2)
    return {
        "origin": _coord(origin),
        "destination": _coord(destination),
        "via_points": [_coord(point) for point in (via_points or [])],
        "blocked_edge_ids": blocked_edge_ids or [],
        "use_closures": use_closures,
        "note": note,
    }


def _create_proposal(
    client,
    session_id: str,
    host,
    body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    response = client.post(
        f"/sessions/{session_id}/proposals",
        headers=host["headers"],
        json=body if body is not None else _proposal_body(),
    )
    assert response.status_code == 200, response.text
    return response.json()


def _closure(
    client,
    session_id: str,
    host,
    edge_id: str,
    *,
    label: str = "closed",
) -> dict[str, Any]:
    response = client.post(
        f"/sessions/{session_id}/closures",
        headers=host["headers"],
        json={"edge_id": edge_id, "label": label},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_create_proposal_recomputes_route_and_stores_snapshot(
    client, pg, host, guest, monkeypatch
) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    monkeypatch.setattr(settings, "proposal_ttl_s", 90)
    origin = fixture_node_coords(0, 0)
    via = fixture_node_coords(1, 1)
    destination = fixture_node_coords(0, 2)
    graph = load_fixture_graph()

    response = client.post(
        f"/sessions/{session_id}/proposals",
        headers=host["headers"],
        json=_proposal_body(
            origin, destination, via_points=[via], note="meet at the corner"
        ),
    )
    assert response.status_code == 200, response.text
    data = response.json()
    expected = route(graph, origin, destination, via_points=[via])

    assert uuid.UUID(data["id"])
    assert data["session_id"] == session_id
    assert data["seq"] == 1
    assert data["created_by"] == host["id"]
    assert data["origin"] == _coord(origin)
    assert data["destination"] == _coord(destination)
    assert data["via_points"] == [_coord(via)]
    assert data["blocked_edge_ids"] == []
    assert data["note"] == "meet at the corner"
    assert data["status"] == "pending"
    assert data["auto_accepted"] is False
    assert data["decided_at"] is None
    assert data["decided_by"] is None
    assert data["graph_sha"] == client.app.state.graph_sha
    created_at = datetime.fromisoformat(data["created_at"])
    expires_at = datetime.fromisoformat(data["expires_at"])
    assert expires_at - created_at == timedelta(seconds=90)

    result = data["result"]
    assert result["polyline6"] == expected.polyline
    assert result["edge_ids"] == list(expected.edge_ids)
    assert result["distance_m"] == pytest.approx(expected.distance_m)
    assert result["duration_s"] == pytest.approx(expected.duration_s)
    assert [entry["kind"] for entry in result["snapped_via"]] == [
        "origin",
        "via",
        "destination",
    ]
    assert [entry["via_index"] for entry in result["snapped_via"]] == [None, 0, None]
    for entry in result["snapped_via"]:
        assert entry["edge_id"]
        assert isinstance(entry["node_id"], int)
        assert entry["edge_distance_m"] >= 0
        assert entry["node_distance_m"] >= 0

    row = pg.execute(
        "SELECT * FROM proposals WHERE id = %s", (uuid.UUID(data["id"]),)
    ).fetchone()
    assert row is not None
    assert row["seq"] == 1
    assert str(row["session_id"]) == session_id
    assert str(row["created_by"]) == host["id"]
    assert row["origin"] == _coord(origin)
    assert row["destination"] == _coord(destination)
    assert row["via_points"] == [_coord(via)]
    assert row["blocked_edge_ids"] == []
    assert row["result"] == result
    assert row["note"] == "meet at the corner"
    assert row["status"] == "pending"
    assert row["auto_accepted"] is False
    assert row["decided_at"] is None
    assert row["decided_by"] is None
    assert row["graph_sha"] == client.app.state.graph_sha

    session_row = pg.execute(
        "SELECT version, proposal_seq FROM sessions WHERE id = %s",
        (uuid.UUID(session_id),),
    ).fetchone()
    assert session_row["version"] == 2
    assert session_row["proposal_seq"] == 1


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("result", {"polyline6": "smuggled", "edge_ids": ["fake"]}),
        ("polyline", "smuggled"),
        ("edge_ids", ["fake"]),
        ("status", "accepted"),
        ("created_by", "someone-else"),
        ("graph_sha", "0" * 64),
        ("auto_accepted", True),
        ("decided_at", "2026-01-01T00:00:00Z"),
    ],
)
def test_proposal_create_rejects_client_supplied_result_fields(
    client, pg, host, field, value
) -> None:
    session_id = seed_session(pg, host["id"])
    body = _proposal_body()
    body[field] = value
    response = client.post(
        f"/sessions/{session_id}/proposals", headers=host["headers"], json=body
    )
    assert response.status_code == 422, response.text
    count = pg.execute("SELECT count(*) AS n FROM proposals").fetchone()["n"]
    assert count == 0


def test_proposal_request_validation(client, pg, host) -> None:
    session_id = seed_session(pg, host["id"])
    url = f"/sessions/{session_id}/proposals"
    invalid_bodies: list[dict[str, Any]] = [
        {},
        {"origin": {"lat": 91.0, "lon": 77.59}, "destination": _coord(fixture_node_coords(0, 0))},
        {
            "origin": _coord(fixture_node_coords(0, 0)),
            "destination": {"lat": "not-a-number", "lon": 77.59},
        },
        _proposal_body(
            via_points=[
                fixture_node_coords(0, 1)
                for _ in range(settings.route_max_via_points + 1)
            ]
        ),
        _proposal_body(
            blocked_edge_ids=[
                "bogus" for _ in range(settings.route_max_blocked_edges + 1)
            ]
        ),
        _proposal_body(note="x" * 281),
    ]
    for body in invalid_bodies:
        response = client.post(url, headers=host["headers"], json=body)
        assert response.status_code == 422, response.text
    count = pg.execute("SELECT count(*) AS n FROM proposals").fetchone()["n"]
    assert count == 0


def test_proposal_routing_errors_leave_no_row(client, pg, host) -> None:
    session_id = seed_session(pg, host["id"])
    url = f"/sessions/{session_id}/proposals"
    graph = load_fixture_graph()

    # Routing timeout.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(settings, "route_deadline_s", 1e-9)
        response = client.post(url, headers=host["headers"], json=_proposal_body())
        assert response.status_code == 504, response.text
        assert response.json()["detail"]["code"] == "route_timeout"

    # Unknown blocked edge id.
    response = client.post(
        url,
        headers=host["headers"],
        json=_proposal_body(blocked_edge_ids=["not-an-edge"]),
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "unknown_edge"

    # Outside bbox / off-road snap.
    response = client.post(
        url,
        headers=host["headers"],
        json=_proposal_body(origin=(12.8, 77.6)),
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "outside_bbox"

    # No route when every edge incident to the origin node is blocked.
    origin_node = fixture_node_id(0, 0)
    incident = [
        graph.edge_id(idx)
        for idx in range(graph.num_edges)
        if origin_node in graph.edge_endpoints(idx)
    ]
    response = client.post(
        url,
        headers=host["headers"],
        json=_proposal_body(blocked_edge_ids=incident),
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "no_route"

    count = pg.execute("SELECT count(*) AS n FROM proposals").fetchone()["n"]
    assert count == 0


def test_proposal_explicit_blocked_edge_and_closure_toggle(client, pg, host) -> None:
    session_id = seed_session(pg, host["id"])
    graph = load_fixture_graph()
    origin = fixture_node_coords(0, 0)
    destination = fixture_node_coords(0, 2)
    baseline = route(graph, origin, destination)
    blocked_id = baseline.edge_ids[0]
    blocked_pair = {blocked_id, *graph.reverse_edge_ids(blocked_id)}

    response = client.post(
        f"/sessions/{session_id}/proposals",
        headers=host["headers"],
        json=_proposal_body(
            origin, destination, blocked_edge_ids=[blocked_id, blocked_id]
        ),
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["blocked_edge_ids"] == [blocked_id]
    expected = route(graph, origin, destination, blocked_edge_ids=[blocked_id])
    assert data["result"]["edge_ids"] == list(expected.edge_ids)
    assert blocked_pair.isdisjoint(data["result"]["edge_ids"])

    closure = _closure(client, session_id, host, graph.edge_id(2))
    assert closure["edge_ids"]

    # Adding active closures to explicit blocks is the default.
    with_closure = _create_proposal(
        client, session_id, host, _proposal_body(origin, destination)
    )
    assert with_closure["blocked_edge_ids"] == closure["edge_ids"]
    assert set(closure["edge_ids"]).isdisjoint(with_closure["result"]["edge_ids"])

    # use_closures=false omits closure edges.
    without_closure = _create_proposal(
        client,
        session_id,
        host,
        _proposal_body(
            origin,
            destination,
            blocked_edge_ids=[blocked_id],
            use_closures=False,
        ),
    )
    assert without_closure["blocked_edge_ids"] == [blocked_id]

    # Total merged blocked ids are capped, not just the explicit request list.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(settings, "route_max_blocked_edges", len(closure["edge_ids"]))
        response = client.post(
            f"/sessions/{session_id}/proposals",
            headers=host["headers"],
            json=_proposal_body(
                origin,
                destination,
                blocked_edge_ids=[blocked_id],
                use_closures=True,
            ),
        )
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["code"] == "validation_error"


def test_active_closures_expanding_past_blocked_edge_cap_return_422(
    client, pg, host, monkeypatch
) -> None:
    session_id = seed_session(pg, host["id"])
    graph = load_fixture_graph()
    first = _closure(client, session_id, host, graph.edge_id(2), label="first")
    second = _closure(client, session_id, host, graph.edge_id(4), label="second")
    active_edges = {*first["edge_ids"], *second["edge_ids"]}
    assert len(active_edges) > 1
    cap = len(active_edges) - 1
    monkeypatch.setattr(settings, "route_max_blocked_edges", cap)

    response = client.post(
        f"/sessions/{session_id}/proposals",
        headers=host["headers"],
        json=_proposal_body(use_closures=True),
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {
        "code": "validation_error",
        "message": f"At most {cap} blocked edges are allowed",
    }
    assert pg.execute("SELECT count(*) AS n FROM proposals").fetchone()["n"] == 0

    # The same request succeeds when active closures are excluded.
    without_closures = client.post(
        f"/sessions/{session_id}/proposals",
        headers=host["headers"],
        json=_proposal_body(use_closures=False),
    )
    assert without_closures.status_code == 200, without_closures.text
    assert without_closures.json()["blocked_edge_ids"] == []


def test_proposal_with_closure_routes_around_closed_edge_both_directions(
    client, pg, host, guest
) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    graph = load_fixture_graph()
    origin = fixture_node_coords(0, 0)
    destination = fixture_node_coords(0, 4)
    baseline = route(graph, origin, destination)
    closed_id = baseline.edge_ids[1]
    reverse_id = graph.reverse_edge_ids(closed_id)[0]
    assert graph.edge_index(closed_id) >= 0
    assert reverse_id in graph.reverse_edge_ids(closed_id)

    closure = _closure(
        client, session_id, host, closed_id, label="closed segment"
    )
    blocked = {closed_id, reverse_id}
    assert set(closure["edge_ids"]) == blocked

    for start, end in ((origin, destination), (destination, origin)):
        response = client.post(
            f"/sessions/{session_id}/proposals",
            headers=host["headers"],
            json=_proposal_body(start, end),
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert set(data["blocked_edge_ids"]) == blocked
        assert blocked.isdisjoint(data["result"]["edge_ids"])
        expected = route(graph, start, end, blocked_edge_ids=closure["edge_ids"])
        assert data["result"]["polyline6"] == expected.polyline
        assert data["result"]["edge_ids"] == list(expected.edge_ids)
        assert data["result"]["distance_m"] == pytest.approx(expected.distance_m)
        assert data["result"]["duration_s"] == pytest.approx(expected.duration_s)


def test_proposal_list_limit_and_current_flow(client, pg, host, guest, monkeypatch) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    monkeypatch.setattr(settings, "proposal_list_limit", 2)
    current_url = f"/sessions/{session_id}/proposals/current"
    list_url = f"/sessions/{session_id}/proposals"

    empty = client.get(current_url, headers=guest["headers"])
    assert empty.status_code == 200, empty.text
    assert empty.json() == {"pending": None, "accepted": None}
    assert client.get(list_url, headers=host["headers"]).json() == {"proposals": []}

    p1 = _create_proposal(client, session_id, host, _proposal_body(note="one"))
    current = client.get(current_url, headers=guest["headers"]).json()
    assert current["pending"]["id"] == p1["id"]
    assert current["accepted"] is None

    accepted = client.post(
        f"/sessions/{session_id}/proposals/{p1['id']}/accept",
        headers=guest["headers"],
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "accepted"
    assert accepted.json()["decided_by"] == guest["id"]
    assert accepted.json()["decided_at"] is not None
    current = client.get(current_url, headers=host["headers"]).json()
    assert current["pending"] is None
    assert current["accepted"]["id"] == p1["id"]
    session_row = pg.execute(
        "SELECT active_proposal_id, version FROM sessions WHERE id = %s",
        (uuid.UUID(session_id),),
    ).fetchone()
    assert str(session_row["active_proposal_id"]) == p1["id"]

    p2 = _create_proposal(client, session_id, host, _proposal_body(note="two"))
    current = client.get(current_url, headers=guest["headers"]).json()
    assert current["pending"]["id"] == p2["id"]
    assert current["accepted"]["id"] == p1["id"]

    declined = client.post(
        f"/sessions/{session_id}/proposals/{p2['id']}/decline",
        headers=guest["headers"],
    )
    assert declined.status_code == 200, declined.text
    assert declined.json()["status"] == "declined"
    current = client.get(current_url, headers=host["headers"]).json()
    assert current["pending"] is None
    assert current["accepted"]["id"] == p1["id"]

    p3 = _create_proposal(client, session_id, host, _proposal_body(note="three"))
    p4 = _create_proposal(client, session_id, host, _proposal_body(note="four"))
    assert [p1["seq"], p2["seq"], p3["seq"], p4["seq"]] == [1, 2, 3, 4]
    listed = client.get(list_url, headers=guest["headers"])
    assert listed.status_code == 200, listed.text
    proposals = listed.json()["proposals"]
    assert [item["id"] for item in proposals] == [p4["id"], p3["id"]]
    assert [item["status"] for item in proposals] == ["pending", "superseded"]
    assert proposals[0]["note"] == "four"
    assert proposals[1]["note"] == "three"


def test_repeat_decision_idempotent_and_opposite_conflict(client, pg, host, guest) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])

    accepted = _create_proposal(client, session_id, host)
    url = f"/sessions/{session_id}/proposals/{accepted['id']}"
    first = client.post(f"{url}/accept", headers=guest["headers"])
    assert first.status_code == 200, first.text
    version_after_accept = pg.execute(
        "SELECT version FROM sessions WHERE id = %s", (uuid.UUID(session_id),)
    ).fetchone()["version"]
    repeat = client.post(f"{url}/accept", headers=guest["headers"])
    assert repeat.status_code == 200, repeat.text
    assert repeat.json() == first.json()
    version_after_repeat = pg.execute(
        "SELECT version FROM sessions WHERE id = %s", (uuid.UUID(session_id),)
    ).fetchone()["version"]
    assert version_after_repeat == version_after_accept

    for action in ("decline", "withdraw"):
        headers = guest["headers"] if action == "decline" else host["headers"]
        response = client.post(f"{url}/{action}", headers=headers)
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["code"] == "invalid_transition"

    declined = _create_proposal(client, session_id, host)
    url = f"/sessions/{session_id}/proposals/{declined['id']}"
    first = client.post(f"{url}/decline", headers=guest["headers"])
    assert first.status_code == 200, first.text
    repeat = client.post(f"{url}/decline", headers=guest["headers"])
    assert repeat.status_code == 200, repeat.text
    assert repeat.json() == first.json()
    for action in ("accept", "withdraw"):
        headers = guest["headers"] if action == "accept" else host["headers"]
        response = client.post(f"{url}/{action}", headers=headers)
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["code"] == "invalid_transition"


def test_withdraw_pending_only_and_terminal_conflicts(client, pg, host, guest) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    p1 = _create_proposal(client, session_id, host)
    url = f"/sessions/{session_id}/proposals/{p1['id']}"
    withdrawn = client.post(f"{url}/withdraw", headers=host["headers"])
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["status"] == "withdrawn"
    assert withdrawn.json()["decided_at"] is not None
    assert withdrawn.json()["decided_by"] == host["id"]

    for action, user in (
        ("withdraw", host),
        ("accept", guest),
        ("decline", guest),
    ):
        response = client.post(f"{url}/{action}", headers=user["headers"])
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["code"] == "invalid_transition"

    # A superseded proposal is terminal too.
    p2 = _create_proposal(client, session_id, host)
    p3 = _create_proposal(client, session_id, host)
    old_url = f"/sessions/{session_id}/proposals/{p2['id']}"
    for action, user in (
        ("accept", guest),
        ("decline", guest),
        ("withdraw", host),
    ):
        response = client.post(f"{old_url}/{action}", headers=user["headers"])
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["code"] == "invalid_transition"
    # The replacement pending proposal remains decidable.
    response = client.post(
        f"/sessions/{session_id}/proposals/{p3['id']}/accept",
        headers=guest["headers"],
    )
    assert response.status_code == 200, response.text


def test_expired_proposal_cannot_be_accepted_and_is_expired_on_transition(
    client, pg, host, guest
) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    p1 = _create_proposal(client, session_id, host)
    pg.execute(
        "UPDATE proposals SET expires_at = now() - interval '1 second' WHERE id = %s",
        (uuid.UUID(p1["id"]),),
    )
    url = f"/sessions/{session_id}/proposals/{p1['id']}"
    response = client.post(f"{url}/accept", headers=guest["headers"])
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "invalid_transition"
    row = pg.execute(
        "SELECT status, decided_at FROM proposals WHERE id = %s",
        (uuid.UUID(p1["id"]),),
    ).fetchone()
    assert row["status"] == "expired"
    assert row["decided_at"] is not None

    current = client.get(
        f"/sessions/{session_id}/proposals/current", headers=host["headers"]
    )
    assert current.json()["pending"] is None
    assert current.json()["accepted"] is None

    # Further transitions on an expired proposal stay conflicts.
    for action, user in (("accept", guest), ("decline", guest), ("withdraw", host)):
        again = client.post(f"{url}/{action}", headers=user["headers"])
        assert again.status_code == 409, again.text
        assert again.json()["detail"]["code"] == "invalid_transition"

    # A new proposal leaves the expired one expired rather than superseded.
    p2 = _create_proposal(client, session_id, host)
    assert p2["seq"] == 2
    rows = pg.execute(
        "SELECT seq, status FROM proposals ORDER BY seq"
    ).fetchall()
    assert [(row["seq"], row["status"]) for row in rows] == [
        (1, "expired"),
        (2, "pending"),
    ]


def test_expiry_evaluated_on_read_list_and_current(client, pg, host, guest) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    first = _create_proposal(client, session_id, host)
    pg.execute(
        "UPDATE proposals SET expires_at = now() - interval '1 second' WHERE id = %s",
        (uuid.UUID(first["id"]),),
    )
    version_before = pg.execute(
        "SELECT version FROM sessions WHERE id = %s", (uuid.UUID(session_id),)
    ).fetchone()["version"]

    listed = client.get(
        f"/sessions/{session_id}/proposals", headers=host["headers"]
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()["proposals"][0]["status"] == "expired"
    row = pg.execute(
        "SELECT status FROM proposals WHERE id = %s", (uuid.UUID(first["id"]),)
    ).fetchone()
    assert row["status"] == "expired"
    version_after = pg.execute(
        "SELECT version FROM sessions WHERE id = %s", (uuid.UUID(session_id),)
    ).fetchone()["version"]
    assert version_after == version_before + 1

    # Read of current resolves expiry without ever returning a stale pending.
    second = _create_proposal(client, session_id, host)
    pg.execute(
        "UPDATE proposals SET expires_at = now() - interval '1 second' WHERE id = %s",
        (uuid.UUID(second["id"]),),
    )
    version_before = pg.execute(
        "SELECT version FROM sessions WHERE id = %s", (uuid.UUID(session_id),)
    ).fetchone()["version"]
    current = client.get(
        f"/sessions/{session_id}/proposals/current", headers=guest["headers"]
    )
    assert current.status_code == 200, current.text
    assert current.json() == {"pending": None, "accepted": None}
    row = pg.execute(
        "SELECT status FROM proposals WHERE id = %s", (uuid.UUID(second["id"]),)
    ).fetchone()
    assert row["status"] == "expired"
    version_after = pg.execute(
        "SELECT version FROM sessions WHERE id = %s", (uuid.UUID(session_id),)
    ).fetchone()["version"]
    assert version_after == version_before + 1


def test_partial_unique_index_enforces_one_pending_per_session(
    client, pg, host, guest
) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    p1 = _create_proposal(client, session_id, host)

    def insert_pending(seq: int) -> None:
        pg.execute(
            "INSERT INTO proposals "
            "(id, session_id, seq, created_by, origin, destination, via_points, "
            "blocked_edge_ids, result, note, status, auto_accepted, created_at, "
            "expires_at, graph_sha) VALUES "
            "(%s, %s, %s, %s, %s, %s, %s, %s, %s, '', 'pending', false, now(), "
            "now() + interval '5 minutes', %s)",
            (
                uuid.uuid4(),
                uuid.UUID(session_id),
                seq,
                uuid.UUID(host["id"]),
                json.dumps({"lat": 12.9, "lon": 77.59}),
                json.dumps({"lat": 12.9, "lon": 77.61}),
                json.dumps([]),
                json.dumps([]),
                json.dumps(p1["result"]),
                p1["graph_sha"],
            ),
        )

    with pytest.raises(psycopg.errors.UniqueViolation):
        insert_pending(p1["seq"] + 50)

    # The same partial unique rule is per session, not global.
    other_session = seed_session(pg, host["id"])
    other = _create_proposal(client, other_session, host)
    assert other["seq"] == 1


def test_accept_requires_matching_graph_sha(client, pg, host, guest) -> None:
    original_sha = client.app.state.graph_sha
    session_id = seed_session(pg, host["id"], guest["id"])
    proposal = _create_proposal(client, session_id, host)
    url = f"/sessions/{session_id}/proposals/{proposal['id']}"
    client.app.state.graph_sha = "0" * 64
    try:
        response = client.post(f"{url}/accept", headers=guest["headers"])
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["code"] == "graph_changed"
        row = pg.execute(
            "SELECT status FROM proposals WHERE id = %s",
            (uuid.UUID(proposal["id"]),),
        ).fetchone()
        assert row["status"] == "pending"
    finally:
        client.app.state.graph_sha = original_sha

    response = client.post(f"{url}/accept", headers=guest["headers"])
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "accepted"

    # Decline is not blocked by a changed graph.
    other_session = seed_session(pg, host["id"], guest["id"])
    other = _create_proposal(client, other_session, host)
    client.app.state.graph_sha = "0" * 64
    try:
        decline = client.post(
            f"/sessions/{other_session}/proposals/{other['id']}/decline",
            headers=guest["headers"],
        )
        assert decline.status_code == 200, decline.text
        assert decline.json()["status"] == "declined"
    finally:
        client.app.state.graph_sha = original_sha


def test_accept_ignores_request_body_and_keeps_server_result(
    client, pg, host, guest
) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    proposal = _create_proposal(client, session_id, host)
    forged = {
        "result": {
            "polyline6": "forged",
            "edge_ids": ["forged"],
            "distance_m": 1.0,
            "duration_s": 1.0,
            "snapped_via": [],
        },
        "status": "declined",
        "auto_accepted": True,
    }
    response = client.post(
        f"/sessions/{session_id}/proposals/{proposal['id']}/accept",
        headers=guest["headers"],
        json=forged,
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["status"] == "accepted"
    assert data["auto_accepted"] is False
    assert data["result"] == proposal["result"]
    row = pg.execute(
        "SELECT result, status FROM proposals WHERE id = %s",
        (uuid.UUID(proposal["id"]),),
    ).fetchone()
    assert row["result"] == proposal["result"]
    assert row["status"] == "accepted"


def test_proposal_missing_ids_and_wrong_roles(client, pg, host, guest) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    proposal = _create_proposal(client, session_id, host)
    pid = proposal["id"]

    for action in ("accept", "decline", "withdraw"):
        missing = client.post(
            f"/sessions/{session_id}/proposals/{uuid.uuid4()}/{action}",
            headers=(host if action == "withdraw" else guest)["headers"],
        )
        assert missing.status_code == 404, missing.text
        assert missing.json()["detail"]["code"] == "proposal_not_found"

        malformed = client.post(
            f"/sessions/{session_id}/proposals/not-a-uuid/{action}",
            headers=(host if action == "withdraw" else guest)["headers"],
        )
        assert malformed.status_code == 404, malformed.text
        assert malformed.json()["detail"]["code"] == "proposal_not_found"

    response = client.post(
        f"/sessions/{session_id}/proposals/{pid}/accept", headers=host["headers"]
    )
    assert response.status_code == 403, response.text
    response = client.post(
        f"/sessions/{session_id}/proposals/{pid}/decline", headers=host["headers"]
    )
    assert response.status_code == 403, response.text
    response = client.post(
        f"/sessions/{session_id}/proposals/{pid}/withdraw", headers=guest["headers"]
    )
    assert response.status_code == 403, response.text


def test_auto_accept_only_guest_can_toggle_and_changes_created_status(
    client, pg, host, guest, outsider
) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    settings_url = f"/sessions/{session_id}/settings/auto-accept"

    for user in (host, outsider):
        response = client.put(
            settings_url,
            headers=user["headers"],
            json={"auto_accept_host_proposals": True},
        )
        assert response.status_code == 403, response.text
    assert client.put(
        settings_url, json={"auto_accept_host_proposals": True}
    ).status_code == 401
    row = pg.execute(
        "SELECT auto_accept_host_proposals FROM sessions WHERE id = %s",
        (uuid.UUID(session_id),),
    ).fetchone()
    assert row["auto_accept_host_proposals"] is False

    enabled = client.put(
        settings_url,
        headers=guest["headers"],
        json={"auto_accept_host_proposals": True},
    )
    assert enabled.status_code == 200, enabled.text
    assert enabled.json() == {"auto_accept_host_proposals": True}
    row = pg.execute(
        "SELECT auto_accept_host_proposals, version FROM sessions WHERE id = %s",
        (uuid.UUID(session_id),),
    ).fetchone()
    assert row["auto_accept_host_proposals"] is True
    version_after_enable = row["version"]

    # Invalid / extra fields are rejected.
    invalid = client.put(
        settings_url,
        headers=guest["headers"],
        json={"auto_accept_host_proposals": "yes", "extra": 1},
    )
    assert invalid.status_code == 422, invalid.text

    proposal = _create_proposal(client, session_id, host)
    assert proposal["status"] == "accepted"
    assert proposal["auto_accepted"] is True
    assert proposal["decided_by"] == guest["id"]
    assert proposal["decided_at"] is not None
    row = pg.execute(
        "SELECT status, auto_accepted, decided_by, decided_at FROM proposals WHERE id = %s",
        (uuid.UUID(proposal["id"]),),
    ).fetchone()
    assert row["status"] == "accepted"
    assert row["auto_accepted"] is True
    assert str(row["decided_by"]) == guest["id"]
    assert row["decided_at"] is not None

    session_row = pg.execute(
        "SELECT active_proposal_id, version FROM sessions WHERE id = %s",
        (uuid.UUID(session_id),),
    ).fetchone()
    assert str(session_row["active_proposal_id"]) == proposal["id"]
    assert session_row["version"] == version_after_enable + 1
    current = client.get(
        f"/sessions/{session_id}/proposals/current", headers=host["headers"]
    ).json()
    assert current["pending"] is None
    assert current["accepted"]["id"] == proposal["id"]

    # Turning it off restores pending proposals while the accepted one stays current.
    disabled = client.put(
        settings_url,
        headers=guest["headers"],
        json={"auto_accept_host_proposals": False},
    )
    assert disabled.status_code == 200, disabled.text
    assert disabled.json() == {"auto_accept_host_proposals": False}
    pending = _create_proposal(client, session_id, host)
    assert pending["status"] == "pending"
    assert pending["auto_accepted"] is False
    assert pending["decided_by"] is None
    current = client.get(
        f"/sessions/{session_id}/proposals/current", headers=guest["headers"]
    ).json()
    assert current["pending"]["id"] == pending["id"]
    assert current["accepted"]["id"] == proposal["id"]


def test_concurrent_create_leaves_exactly_one_pending(client, pg, host, guest) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    workers = 4
    barrier = threading.Barrier(workers)
    url = f"/sessions/{session_id}/proposals"

    def post(index: int):
        barrier.wait(timeout=5)
        return client.post(
            url,
            headers=host["headers"],
            json=_proposal_body(note=f"concurrent {index}"),
        )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        responses = list(pool.map(post, range(workers)))

    assert all(response.status_code == 200 for response in responses), [
        response.text for response in responses
    ]
    seqs = sorted(response.json()["seq"] for response in responses)
    assert seqs == list(range(1, workers + 1))

    rows = pg.execute(
        "SELECT seq, status FROM proposals WHERE session_id = %s ORDER BY seq",
        (uuid.UUID(session_id),),
    ).fetchall()
    assert len(rows) == workers
    assert sum(row["status"] == "pending" for row in rows) == 1
    assert sum(row["status"] == "superseded" for row in rows) == workers - 1
    assert rows[-1]["status"] == "pending"
    session_row = pg.execute(
        "SELECT proposal_seq FROM sessions WHERE id = %s",
        (uuid.UUID(session_id),),
    ).fetchone()
    assert session_row["proposal_seq"] == workers


def test_concurrent_accept_and_decline_leaves_one_winner(
    client, pg, host, guest
) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    active_id: str | None = None
    for iteration in range(6):
        proposal = _create_proposal(
            client, session_id, host, _proposal_body(note=f"race {iteration}")
        )
        pid = proposal["id"]
        barrier = threading.Barrier(2)

        def decide(action: str):
            barrier.wait(timeout=5)
            return action, client.post(
                f"/sessions/{session_id}/proposals/{pid}/{action}",
                headers=guest["headers"],
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(decide, ("accept", "decline")))

        winners = [(action, response) for action, response in results if response.status_code == 200]
        losers = [(action, response) for action, response in results if response.status_code != 200]
        assert len(winners) == 1, [(a, r.status_code, r.text) for a, r in results]
        assert len(losers) == 1, [(a, r.status_code, r.text) for a, r in results]
        winner_action, winner_response = winners[0]
        loser_action, loser_response = losers[0]
        assert winner_action != loser_action
        assert loser_response.status_code == 409, loser_response.text
        assert loser_response.json()["detail"]["code"] == "invalid_transition"

        expected_status = "accepted" if winner_action == "accept" else "declined"
        assert winner_response.json()["status"] == expected_status
        row = pg.execute(
            "SELECT status, decided_by FROM proposals WHERE id = %s",
            (uuid.UUID(pid),),
        ).fetchone()
        assert row["status"] == expected_status
        assert str(row["decided_by"]) == guest["id"]
        session_row = pg.execute(
            "SELECT active_proposal_id FROM sessions WHERE id = %s",
            (uuid.UUID(session_id),),
        ).fetchone()
        if expected_status == "accepted":
            active_id = pid
        assert (
            str(session_row["active_proposal_id"]) if session_row["active_proposal_id"] else None
        ) == active_id

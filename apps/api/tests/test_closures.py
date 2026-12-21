"""Road closure lifecycle, validation, expiry, limits, and typing tests."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.core.config import settings
from app.routing.geo import decode_polyline, encode_polyline
from app.routing.metadata import file_sha256
from tests.helpers import seed_session
from tests.routing_helpers import (
    FIXTURE_PATH,
    fixture_node_coords,
    load_fixture_graph,
)


def _coord(point: tuple[float, float]) -> dict[str, float]:
    return {"lat": point[0], "lon": point[1]}


def _closure_body(
    edge_id: str,
    *,
    label: str = "road closed",
    expires_at: datetime | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"edge_id": edge_id, "label": label}
    if expires_at is not None:
        body["expires_at"] = expires_at.isoformat()
    return body


def _snap_edge(client, session_id: str, host, point: tuple[float, float]) -> dict:
    response = client.post(
        f"/sessions/{session_id}/snap",
        headers=host["headers"],
        json=_coord(point),
    )
    assert response.status_code == 200, response.text
    return response.json()


def _expected_edge_polylines(graph, edge_ids: list[str]) -> list[str]:
    return [
        encode_polyline(
            graph.edge_geometry(graph.edge_index(edge_id)), precision=6
        )
        for edge_id in edge_ids
    ]


def _assert_edge_polylines_match(
    graph, edge_ids: list[str], edge_polylines: list[str]
) -> None:
    assert len(edge_polylines) == len(edge_ids)
    assert edge_polylines == _expected_edge_polylines(graph, edge_ids)
    for edge_id, polyline in zip(edge_ids, edge_polylines, strict=True):
        decoded = decode_polyline(polyline, precision=6)
        geometry = graph.edge_geometry(graph.edge_index(edge_id))
        assert len(decoded) == len(geometry)
        for got, want in zip(decoded, geometry, strict=True):
            assert got[0] == pytest.approx(want[0], abs=1e-6)
            assert got[1] == pytest.approx(want[1], abs=1e-6)


def test_create_closure_expands_snapped_edge_and_records_provenance(
    client, pg, host, guest
) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    snap = _snap_edge(client, session_id, host, fixture_node_coords(0, 1))
    expires_at = datetime.now(UTC) + timedelta(hours=1)

    response = client.post(
        f"/sessions/{session_id}/closures",
        headers=host["headers"],
        json=_closure_body(snap["edge_id"], label="Bridge out", expires_at=expires_at),
    )
    assert response.status_code == 200, response.text
    data = response.json()
    closure_id = uuid.UUID(data["id"])
    assert data["session_id"] == session_id
    assert data["edge_ids"] == [snap["edge_id"], *snap["reverse_edge_ids"]]
    graph = load_fixture_graph()
    _assert_edge_polylines_match(
        graph, data["edge_ids"], data["edge_polylines"]
    )
    assert data["label"] == "Bridge out"
    assert data["created_by"] == host["id"]
    assert data["created_at"]
    assert datetime.fromisoformat(data["expires_at"]) == expires_at
    assert data["removed_at"] is None
    assert data["graph_sha"] == file_sha256(FIXTURE_PATH)

    row = pg.execute(
        "SELECT * FROM closures WHERE id = %s", (closure_id,)
    ).fetchone()
    assert row is not None
    assert str(row["session_id"]) == session_id
    assert row["edge_ids"] == data["edge_ids"]
    assert row["label"] == "Bridge out"
    assert str(row["created_by"]) == host["id"]
    assert row["removed_at"] is None
    assert row["graph_sha"] == file_sha256(FIXTURE_PATH)

    session_row = pg.execute(
        "SELECT version FROM sessions WHERE id = %s", (uuid.UUID(session_id),)
    ).fetchone()
    assert session_row["version"] == 2

    # Both host and guest can list active closures.
    for user in (host, guest):
        listed = client.get(
            f"/sessions/{session_id}/closures", headers=user["headers"]
        )
        assert listed.status_code == 200, listed.text
        assert listed.json()["closures"] == [data]


def test_create_closure_one_way_edge_keeps_single_directed_edge(
    client, pg, host
) -> None:
    session_id = seed_session(pg, host["id"])
    graph = load_fixture_graph()
    one_way = next(
        graph.edge_id(idx)
        for idx in range(graph.num_edges)
        if not graph.reverse_edge_ids(graph.edge_id(idx))
    )

    response = client.post(
        f"/sessions/{session_id}/closures",
        headers=host["headers"],
        json=_closure_body(one_way),
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["edge_ids"] == [one_way]
    _assert_edge_polylines_match(graph, data["edge_ids"], data["edge_polylines"])


@pytest.mark.parametrize(
    "mutator",
    [
        lambda body: body.update({"edge_id": "999999:1:2:0"}),
        lambda body: body.update({"edge_id": ""}),
        lambda body: body.pop("edge_id"),
        lambda body: body.update({"label": "x" * 81}),
        lambda body: body.update({"label": "   "}),
        lambda body: body.update({"expires_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat()}),
        lambda body: body.update({"expires_at": "2030-01-01T00:00:00"}),
        lambda body: body.update({"removed_at": None}),
        lambda body: body.update({"edge_ids": []}),
        lambda body: body.update({"graph_sha": "0" * 64}),
    ],
)
def test_closure_request_validation(client, pg, host, mutator) -> None:
    session_id = seed_session(pg, host["id"])
    graph = load_fixture_graph()
    body = _closure_body(graph.edge_id(0))
    mutator(body)
    response = client.post(
        f"/sessions/{session_id}/closures", headers=host["headers"], json=body
    )
    assert response.status_code == 422, response.text
    count = pg.execute("SELECT count(*) AS n FROM closures").fetchone()["n"]
    assert count == 0


def test_unknown_closure_edge_returns_typed_422(client, pg, host) -> None:
    session_id = seed_session(pg, host["id"])
    response = client.post(
        f"/sessions/{session_id}/closures",
        headers=host["headers"],
        json=_closure_body("not-a-real-edge"),
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "unknown_edge"
    count = pg.execute("SELECT count(*) AS n FROM closures").fetchone()["n"]
    assert count == 0


def test_list_excludes_removed_and_expired_closures(client, pg, host, guest) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    graph = load_fixture_graph()
    active = client.post(
        f"/sessions/{session_id}/closures",
        headers=host["headers"],
        json=_closure_body(graph.edge_id(0), label="active"),
    ).json()
    removed = client.post(
        f"/sessions/{session_id}/closures",
        headers=host["headers"],
        json=_closure_body(graph.edge_id(1), label="removed"),
    ).json()
    expired = client.post(
        f"/sessions/{session_id}/closures",
        headers=host["headers"],
        json=_closure_body(graph.edge_id(2), label="expired"),
    ).json()

    deleted = client.delete(
        f"/sessions/{session_id}/closures/{removed['id']}", headers=host["headers"]
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["removed_at"] is not None
    assert deleted.json()["edge_ids"] == removed["edge_ids"]
    assert deleted.json()["edge_polylines"] == removed["edge_polylines"]

    pg.execute(
        "UPDATE closures SET expires_at = now() - interval '1 second' WHERE id = %s",
        (uuid.UUID(expired["id"]),),
    )

    listed = client.get(f"/sessions/{session_id}/closures", headers=guest["headers"])
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()["closures"]] == [active["id"]]

    # Removed/expired closures are never active again and cannot be deleted twice.
    for closure_id in (removed["id"], expired["id"]):
        response = client.delete(
            f"/sessions/{session_id}/closures/{closure_id}",
            headers=host["headers"],
        )
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["code"] == "invalid_transition"


def test_list_closures_batches_geometry_and_tolerates_stale_edges(
    client, pg, host, monkeypatch
) -> None:
    session_id = seed_session(pg, host["id"])
    graph = load_fixture_graph()
    first = client.post(
        f"/sessions/{session_id}/closures",
        headers=host["headers"],
        json=_closure_body(graph.edge_id(0), label="first"),
    ).json()
    second = client.post(
        f"/sessions/{session_id}/closures",
        headers=host["headers"],
        json=_closure_body(graph.edge_id(1), label="second"),
    ).json()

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

    listed = client.get(f"/sessions/{session_id}/closures", headers=host["headers"])
    assert listed.status_code == 200, listed.text
    by_id = {item["id"]: item for item in listed.json()["closures"]}
    assert by_id[first["id"]]["edge_polylines"] == first["edge_polylines"]
    # One unknown edge invalidates only that closure's geometry, not the list.
    assert by_id[second["id"]]["edge_polylines"] == []

    assert len(calls) == 1
    expected_ids = list(
        dict.fromkeys([*first["edge_ids"], *stale_edge_ids])
    )
    assert calls[0] == expected_ids


def test_closure_geometry_cap_truncates_like_missing_edges(
    client, pg, host, monkeypatch
) -> None:
    import app.routing.execution as execution

    assert execution.MAX_EDGE_GEOMETRY_IDS >= 2 * 200
    session_id = seed_session(pg, host["id"])
    graph = load_fixture_graph()
    two_way = next(
        graph.edge_id(idx)
        for idx in range(graph.num_edges)
        if graph.reverse_edge_ids(graph.edge_id(idx))
    )
    created = client.post(
        f"/sessions/{session_id}/closures",
        headers=host["headers"],
        json=_closure_body(two_way),
    ).json()
    assert len(created["edge_ids"]) == 2
    assert len(created["edge_polylines"]) == 2

    monkeypatch.setattr(execution, "MAX_EDGE_GEOMETRY_IDS", 1)
    listed = client.get(f"/sessions/{session_id}/closures", headers=host["headers"])
    assert listed.status_code == 200, listed.text
    assert listed.json()["closures"][0]["edge_polylines"] == []


def test_delete_closure_unknown_and_malformed_ids(client, pg, host) -> None:
    session_id = seed_session(pg, host["id"])
    graph = load_fixture_graph()
    other_session = seed_session(pg, host["id"])
    created = client.post(
        f"/sessions/{session_id}/closures",
        headers=host["headers"],
        json=_closure_body(graph.edge_id(0)),
    ).json()

    # A closure id is scoped to its session.
    for url in (
        f"/sessions/{session_id}/closures/{uuid.uuid4()}",
        f"/sessions/{session_id}/closures/not-a-uuid",
        f"/sessions/{other_session}/closures/{created['id']}",
    ):
        response = client.delete(url, headers=host["headers"])
        assert response.status_code == 404, response.text
        assert response.json()["detail"]["code"] == "closure_not_found"


def test_active_closure_cap_uses_setting(client, pg, host, monkeypatch) -> None:
    session_id = seed_session(pg, host["id"])
    graph = load_fixture_graph()
    monkeypatch.setattr(settings, "closure_max_active", 1)

    first = client.post(
        f"/sessions/{session_id}/closures",
        headers=host["headers"],
        json=_closure_body(graph.edge_id(0)),
    )
    assert first.status_code == 200, first.text

    second = client.post(
        f"/sessions/{session_id}/closures",
        headers=host["headers"],
        json=_closure_body(graph.edge_id(1)),
    )
    assert second.status_code == 409, second.text
    assert second.json()["detail"]["code"] == "closure_limit_reached"

    # Expired closures do not count toward the active cap.
    pg.execute(
        "UPDATE closures SET expires_at = now() - interval '1 second' WHERE id = %s",
        (uuid.UUID(first.json()["id"]),),
    )
    replacement = client.post(
        f"/sessions/{session_id}/closures",
        headers=host["headers"],
        json=_closure_body(graph.edge_id(2)),
    )
    assert replacement.status_code == 200, replacement.text

    # Removing the active closure frees a slot too.
    removed = client.delete(
        f"/sessions/{session_id}/closures/{replacement.json()['id']}",
        headers=host["headers"],
    )
    assert removed.status_code == 200, removed.text
    again = client.post(
        f"/sessions/{session_id}/closures",
        headers=host["headers"],
        json=_closure_body(graph.edge_id(3)),
    )
    assert again.status_code == 200, again.text


def test_closure_roles_reject_guest_and_outsider(client, pg, host, guest, outsider) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    graph = load_fixture_graph()
    body = _closure_body(graph.edge_id(0))

    for user in (guest, outsider):
        response = client.post(
            f"/sessions/{session_id}/closures", headers=user["headers"], json=body
        )
        assert response.status_code == 403, response.text

    created = client.post(
        f"/sessions/{session_id}/closures", headers=host["headers"], json=body
    ).json()
    for user in (guest, outsider):
        response = client.delete(
            f"/sessions/{session_id}/closures/{created['id']}",
            headers=user["headers"],
        )
        assert response.status_code == 403, response.text

    # Query-string role tampering is ignored.
    response = client.post(
        f"/sessions/{session_id}/closures?role=host",
        headers=guest["headers"],
        json=body,
    )
    assert response.status_code == 403, response.text


def test_ended_and_revoked_sessions_return_typed_409_session_ended(
    client, pg, host, guest
) -> None:
    graph = load_fixture_graph()
    for status_value in ("ended", "revoked"):
        session_id = seed_session(pg, host["id"], guest["id"], status=status_value)
        body = _closure_body(graph.edge_id(0))
        for user in (host, guest):
            response = client.post(
                f"/sessions/{session_id}/closures",
                headers=user["headers"],
                json=body,
            )
            assert response.status_code == 409, response.text
            assert response.json()["detail"]["code"] == "session_ended"
            listed = client.get(
                f"/sessions/{session_id}/closures", headers=user["headers"]
            )
            assert listed.status_code == 409, listed.text
            assert listed.json()["detail"]["code"] == "session_ended"

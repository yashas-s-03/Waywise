"""Host-only route preview and snap API tests."""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings, settings
from app.main import create_app
from app.routing.builder import GraphBuilder
from app.routing.errors import RouteTimeoutError, UnknownEdgeError
from app.routing.execution import (
    InProcessBackend,
    ProcessPoolBackend,
    RoutePreviewOutcome,
    RoutingService,
    RouteTask,
    SnapOutcome,
    SnapTask,
    create_routing_service,
)
from app.routing.geo import decode_polyline, encode_polyline
from app.routing.graph import RoadGraph
from app.routing.router import route
from tests.helpers import seed_session
from tests.routing_helpers import (
    FIXTURE_PATH,
    fixture_node_coords,
    fixture_node_id,
    load_fixture_graph,
)


def _coord(point: tuple[float, float]) -> dict[str, float]:
    return {"lat": point[0], "lon": point[1]}


def _preview_body(
    origin: tuple[float, float] | None = None,
    destination: tuple[float, float] | None = None,
    *,
    via_points: list[tuple[float, float]] | None = None,
    blocked_edge_ids: list[str] | None = None,
    use_closures: bool | None = None,
) -> dict[str, Any]:
    origin = origin if origin is not None else fixture_node_coords(0, 0)
    destination = (
        destination if destination is not None else fixture_node_coords(0, 2)
    )
    body: dict[str, Any] = {
        "origin": _coord(origin),
        "destination": _coord(destination),
        "via_points": [_coord(point) for point in (via_points or [])],
        "blocked_edge_ids": blocked_edge_ids or [],
    }
    if use_closures is not None:
        body["use_closures"] = use_closures
    return body


def _create_closure(client, session_id: str, host, edge_id: str) -> dict[str, Any]:
    response = client.post(
        f"/sessions/{session_id}/closures",
        headers=host["headers"],
        json={"edge_id": edge_id, "label": "closed"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_settings_default_graph_paths() -> None:
    test_settings = Settings(env="test", graph_path="")
    assert test_settings.graph_path == str(FIXTURE_PATH)
    development = Settings(env="development", graph_path="")
    api_root = Path(__file__).resolve().parents[1]
    assert development.graph_path == str(api_root / "data" / "graph.npz")
    assert development.route_workers == 2


def test_route_workers_env_aliases(monkeypatch) -> None:
    monkeypatch.delenv("ROUTE_WORKERS", raising=False)
    monkeypatch.delenv("ROUTE_POOL_WORKERS", raising=False)
    assert Settings(env="test", graph_path="").route_workers == 2
    monkeypatch.setenv("ROUTE_WORKERS", "3")
    assert Settings(env="test", graph_path="").route_workers == 3
    monkeypatch.delenv("ROUTE_WORKERS")
    monkeypatch.setenv("ROUTE_POOL_WORKERS", "4")
    assert Settings(env="test", graph_path="").route_workers == 4


def test_create_routing_service_selects_process_pool_outside_test(
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "env", "development")
    monkeypatch.setattr(settings, "route_execution", "process")
    monkeypatch.setattr(settings, "route_max_concurrency", 1)
    service = create_routing_service()
    assert isinstance(service._backend, ProcessPoolBackend)
    assert service.max_concurrency == 1

    monkeypatch.setattr(settings, "route_execution", "thread")
    service = create_routing_service()
    assert isinstance(service._backend, InProcessBackend)

    monkeypatch.setattr(settings, "env", "test")
    monkeypatch.setattr(settings, "route_execution", "process")
    service = create_routing_service()
    assert isinstance(service._backend, InProcessBackend)


def test_route_preview_returns_geometry_and_snapped_via(client, pg, host) -> None:
    session_id = seed_session(pg, host["id"], None)
    graph = load_fixture_graph()
    origin = fixture_node_coords(0, 0)
    via = fixture_node_coords(1, 1)
    destination = fixture_node_coords(0, 2)

    response = client.post(
        f"/sessions/{session_id}/route/preview",
        headers=host["headers"],
        json=_preview_body(origin, destination, via_points=[via]),
    )
    assert response.status_code == 200, response.text
    data = response.json()

    expected = route(
        graph,
        origin,
        destination,
        via_points=[via],
    )
    assert data["polyline"] == expected.polyline
    assert data["edge_ids"] == list(expected.edge_ids)
    assert data["distance_m"] == pytest.approx(expected.distance_m)
    assert data["duration_s"] == pytest.approx(expected.duration_s)
    points = decode_polyline(data["polyline"], precision=6)
    assert len(points) >= 2
    assert all(isinstance(value, float) for point in points for value in point)

    snapped = data["snapped_via"]
    assert [entry["kind"] for entry in snapped] == ["origin", "via", "destination"]
    assert [entry["via_index"] for entry in snapped] == [None, 0, None]
    for entry, point in zip(snapped, (origin, via, destination), strict=True):
        expected_snap = graph.snap(*point)
        assert entry["edge_id"] == expected_snap.edge_id
        assert entry["node_id"] == expected_snap.node_id
        assert entry["edge_distance_m"] == pytest.approx(
            expected_snap.edge_distance_m
        )
        assert entry["node_distance_m"] == pytest.approx(
            expected_snap.node_distance_m
        )


def test_route_preview_blocked_edge_is_avoided(client, pg, host) -> None:
    session_id = seed_session(pg, host["id"], None)
    graph = load_fixture_graph()
    origin = fixture_node_coords(0, 0)
    destination = fixture_node_coords(0, 2)
    baseline = route(graph, origin, destination)
    blocked_id = baseline.edge_ids[0]
    blocked_pair = {blocked_id, *graph.reverse_edge_ids(blocked_id)}

    response = client.post(
        f"/sessions/{session_id}/route/preview",
        headers=host["headers"],
        json=_preview_body(
            origin, destination, blocked_edge_ids=[blocked_id]
        ),
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["edge_ids"]
    assert data["edge_ids"] != list(baseline.edge_ids)
    assert blocked_pair.isdisjoint(data["edge_ids"])
    assert data["polyline"]
    assert data["distance_m"] > 0
    assert data["duration_s"] > 0


def test_route_preview_matches_proposal_result_with_active_closures(
    client, pg, host
) -> None:
    session_id = seed_session(pg, host["id"], None)
    graph = load_fixture_graph()
    origin = fixture_node_coords(0, 0)
    destination = fixture_node_coords(0, 4)
    baseline = route(graph, origin, destination)
    closed_id = baseline.edge_ids[1]
    closure = _create_closure(client, session_id, host, closed_id)

    # Omit use_closures to exercise the preview default of true.
    body = _preview_body(origin, destination)
    preview_response = client.post(
        f"/sessions/{session_id}/route/preview",
        headers=host["headers"],
        json=body,
    )
    assert preview_response.status_code == 200, preview_response.text
    preview = preview_response.json()

    proposal_response = client.post(
        f"/sessions/{session_id}/proposals",
        headers=host["headers"],
        json=body,
    )
    assert proposal_response.status_code == 200, proposal_response.text
    result = proposal_response.json()["result"]

    assert preview["polyline"] == result["polyline6"]
    assert preview["edge_ids"] == result["edge_ids"]
    assert preview["distance_m"] == result["distance_m"]
    assert preview["duration_s"] == result["duration_s"]
    assert set(closure["edge_ids"]).isdisjoint(preview["edge_ids"])
    expected = route(
        graph, origin, destination, blocked_edge_ids=closure["edge_ids"]
    )
    assert preview["polyline"] == expected.polyline
    assert preview["edge_ids"] == list(expected.edge_ids)


def test_route_preview_use_closures_false_ignores_active_closures(
    client, pg, host
) -> None:
    session_id = seed_session(pg, host["id"], None)
    graph = load_fixture_graph()
    origin = fixture_node_coords(0, 0)
    destination = fixture_node_coords(0, 4)
    baseline = route(graph, origin, destination)
    closed_id = baseline.edge_ids[1]
    closure = _create_closure(client, session_id, host, closed_id)

    body = _preview_body(origin, destination, use_closures=False)
    preview_response = client.post(
        f"/sessions/{session_id}/route/preview",
        headers=host["headers"],
        json=body,
    )
    assert preview_response.status_code == 200, preview_response.text
    preview = preview_response.json()
    assert preview["polyline"] == baseline.polyline
    assert preview["edge_ids"] == list(baseline.edge_ids)
    assert closed_id in preview["edge_ids"]
    assert set(closure["edge_ids"]).intersection(preview["edge_ids"])

    proposal_response = client.post(
        f"/sessions/{session_id}/proposals",
        headers=host["headers"],
        json=body,
    )
    assert proposal_response.status_code == 200, proposal_response.text
    result = proposal_response.json()["result"]
    assert proposal_response.json()["blocked_edge_ids"] == []
    assert preview["polyline"] == result["polyline6"]
    assert preview["edge_ids"] == result["edge_ids"]


def test_route_preview_and_proposal_share_blocked_union_cap_error(
    client, pg, host, monkeypatch
) -> None:
    session_id = seed_session(pg, host["id"], None)
    graph = load_fixture_graph()
    first = _create_closure(client, session_id, host, graph.edge_id(2))
    second = _create_closure(client, session_id, host, graph.edge_id(4))
    active_edges = {*first["edge_ids"], *second["edge_ids"]}
    cap = len(active_edges) - 1
    monkeypatch.setattr(settings, "route_max_blocked_edges", cap)

    body = _preview_body(use_closures=True)
    preview = client.post(
        f"/sessions/{session_id}/route/preview",
        headers=host["headers"],
        json=body,
    )
    proposal = client.post(
        f"/sessions/{session_id}/proposals",
        headers=host["headers"],
        json=body,
    )
    expected_detail = {
        "code": "validation_error",
        "message": f"At most {cap} blocked edges are allowed",
    }
    for response in (preview, proposal):
        assert response.status_code == 422, response.text
        assert response.json()["detail"] == expected_detail

    # Excluding active closures lets both endpoints succeed under the cap.
    allowed_body = _preview_body(use_closures=False)
    assert client.post(
        f"/sessions/{session_id}/route/preview",
        headers=host["headers"],
        json=allowed_body,
    ).status_code == 200
    assert client.post(
        f"/sessions/{session_id}/proposals",
        headers=host["headers"],
        json=allowed_body,
    ).status_code == 200


def test_snap_returns_edge_geometry_and_reverse_ids(client, pg, host) -> None:
    session_id = seed_session(pg, host["id"], None)
    graph = load_fixture_graph()
    point = fixture_node_coords(1, 1)

    response = client.post(
        f"/sessions/{session_id}/snap",
        headers=host["headers"],
        json=_coord(point),
    )
    assert response.status_code == 200, response.text
    data = response.json()

    expected = graph.snap(*point)
    edge_idx = graph.edge_index(expected.edge_id)
    assert data["edge_id"] == expected.edge_id
    assert data["reverse_edge_ids"] == list(graph.reverse_edge_ids(expected.edge_id))
    assert data["node_id"] == expected.node_id
    assert data["edge_distance_m"] == pytest.approx(expected.edge_distance_m)
    assert data["node_distance_m"] == pytest.approx(expected.node_distance_m)

    geometry = graph.edge_geometry(edge_idx)
    decoded = decode_polyline(data["edge_polyline"], precision=6)
    assert len(decoded) == len(geometry)
    for got, want in zip(decoded, geometry, strict=True):
        assert got[0] == pytest.approx(want[0], abs=1e-6)
        assert got[1] == pytest.approx(want[1], abs=1e-6)


def test_route_endpoints_enforce_host_and_active_session(
    client, pg, host, guest, outsider
) -> None:
    session_id = seed_session(pg, host["id"], guest["id"])
    accepted_body = _preview_body()
    snap_body = _coord(fixture_node_coords(0, 0))
    endpoints = (
        (f"/sessions/{session_id}/route/preview", accepted_body),
        (f"/sessions/{session_id}/snap", snap_body),
    )

    for url, body in endpoints:
        response = client.post(url, json=body)
        assert response.status_code == 401, response.text
        response = client.post(url, json=body, headers=guest["headers"])
        assert response.status_code == 403, response.text
        response = client.post(url, json=body, headers=outsider["headers"])
        assert response.status_code == 403, response.text
        response = client.post(
            f"{url}?role=host", json=body, headers=guest["headers"]
        )
        assert response.status_code == 403, response.text
        response = client.post(url, json=body, headers=host["headers"])
        assert response.status_code == 200, response.text

    for status_value in ("ended", "revoked"):
        stale_session_id = seed_session(pg, host["id"], status=status_value)
        response = client.post(
            f"/sessions/{stale_session_id}/route/preview",
            headers=host["headers"],
            json=accepted_body,
        )
        assert response.status_code == 403, response.text
        response = client.post(
            f"/sessions/{stale_session_id}/snap",
            headers=host["headers"],
            json=snap_body,
        )
        assert response.status_code == 403, response.text

    missing_id = "00000000-0000-0000-0000-000000000000"
    response = client.post(
        f"/sessions/{missing_id}/route/preview",
        headers=host["headers"],
        json=accepted_body,
    )
    assert response.status_code == 404, response.text


def test_route_request_validation(client, pg, host, monkeypatch) -> None:
    session_id = seed_session(pg, host["id"], None)
    preview_url = f"/sessions/{session_id}/route/preview"
    snap_url = f"/sessions/{session_id}/snap"

    invalid_bodies: list[dict[str, Any]] = [
        {},
        {
            "origin": {"lat": 91.0, "lon": 77.59},
            "destination": _coord(fixture_node_coords(0, 0)),
        },
        {
            "origin": {"lat": 12.9, "lon": -181.0},
            "destination": _coord(fixture_node_coords(0, 0)),
        },
        {
            "origin": {"lat": "not-a-number", "lon": 77.59},
            "destination": _coord(fixture_node_coords(0, 0)),
        },
        _preview_body(
            via_points=[
                fixture_node_coords(0, 1)
                for _ in range(settings.route_max_via_points + 1)
            ]
        ),
        _preview_body(
            blocked_edge_ids=[
                "bogus" for _ in range(settings.route_max_blocked_edges + 1)
            ]
        ),
    ]
    for body in invalid_bodies:
        response = client.post(preview_url, headers=host["headers"], json=body)
        assert response.status_code == 422, response.text

    for body in ({}, {"lat": 91.0, "lon": 77.59}, {"lat": 12.9, "lon": -181.0}):
        response = client.post(snap_url, headers=host["headers"], json=body)
        assert response.status_code == 422, response.text

    monkeypatch.setattr(settings, "route_max_via_points", 1)
    response = client.post(
        preview_url,
        headers=host["headers"],
        json=_preview_body(
            via_points=[fixture_node_coords(0, 1), fixture_node_coords(1, 1)]
        ),
    )
    assert response.status_code == 422, response.text

    monkeypatch.setattr(settings, "route_max_blocked_edges", 0)
    response = client.post(
        preview_url,
        headers=host["headers"],
        json=_preview_body(blocked_edge_ids=["anything"]),
    )
    assert response.status_code == 422, response.text


def test_route_typed_errors_outside_bbox_and_unknown_edge(
    client, pg, host
) -> None:
    session_id = seed_session(pg, host["id"], None)
    preview_url = f"/sessions/{session_id}/route/preview"
    snap_url = f"/sessions/{session_id}/snap"

    outside = (12.8, 77.6)
    response = client.post(
        snap_url, headers=host["headers"], json=_coord(outside)
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "outside_bbox"

    response = client.post(
        preview_url,
        headers=host["headers"],
        json=_preview_body(origin=outside),
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "outside_bbox"

    response = client.post(
        preview_url,
        headers=host["headers"],
        json=_preview_body(blocked_edge_ids=["not-an-edge-id"]),
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "unknown_edge"

    response = client.post(
        preview_url,
        headers=host["headers"],
        json=_preview_body(blocked_edge_ids=["999999:1:2:0"]),
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "unknown_edge"


def test_route_no_route_returns_409(client, pg, host) -> None:
    session_id = seed_session(pg, host["id"], None)
    graph = load_fixture_graph()
    origin_node = fixture_node_id(0, 0)
    incident = [
        graph.edge_id(idx)
        for idx in range(graph.num_edges)
        if origin_node in graph.edge_endpoints(idx)
    ]
    assert incident

    response = client.post(
        f"/sessions/{session_id}/route/preview",
        headers=host["headers"],
        json=_preview_body(blocked_edge_ids=incident),
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "no_route"


def test_route_off_road_error_with_sparse_graph(
    pg, host, monkeypatch, tmp_path: Path
) -> None:
    builder = GraphBuilder()
    builder.add_node(1, 12.9, 77.59)
    builder.add_node(2, 12.905, 77.595)
    builder.add_bidirectional(
        way_id=900,
        u=1,
        v=2,
        key=0,
        geometry=[(12.9, 77.59), (12.905, 77.595)],
        speed_kph=30.0,
    )
    sparse_path = builder.save(tmp_path / "sparse_graph.npz")
    monkeypatch.setattr(settings, "graph_path", str(sparse_path))

    session_id = seed_session(pg, host["id"], None)
    off_road = (12.9002, 77.5948)
    on_road = (12.9, 77.59)
    with TestClient(create_app()) as local_client:
        response = local_client.post(
            f"/sessions/{session_id}/snap",
            headers=host["headers"],
            json=_coord(off_road),
        )
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["code"] == "off_road"

        response = local_client.post(
            f"/sessions/{session_id}/route/preview",
            headers=host["headers"],
            json=_preview_body(origin=off_road, destination=on_road),
        )
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["code"] == "off_road"


def test_route_deadline_returns_504(client, pg, host, monkeypatch) -> None:
    session_id = seed_session(pg, host["id"], None)
    monkeypatch.setattr(settings, "route_deadline_s", 1e-9)

    response = client.post(
        f"/sessions/{session_id}/route/preview",
        headers=host["headers"],
        json=_preview_body(),
    )
    assert response.status_code == 504, response.text
    assert response.json()["detail"]["code"] == "route_timeout"


def test_health_responds_while_slow_route_runs(
    client, pg, host, monkeypatch
) -> None:
    import app.routing.execution as execution

    session_id = seed_session(pg, host["id"], None)
    original = execution.execute_route_preview
    entered = threading.Event()
    release = threading.Event()

    def slow_route(
        graph: RoadGraph,
        task: RouteTask,
        deadline_s: float,
    ) -> RoutePreviewOutcome:
        entered.set()
        release.wait(timeout=1.0)
        return original(graph, task, deadline_s)

    monkeypatch.setattr(execution, "execute_route_preview", slow_route)
    result: dict[str, Any] = {}

    def run_route() -> None:
        result["response"] = client.post(
            f"/sessions/{session_id}/route/preview",
            headers=host["headers"],
            json=_preview_body(),
        )

    route_thread = threading.Thread(target=run_route)
    route_thread.start()
    assert entered.wait(timeout=5.0), "slow route never started"
    started = time.perf_counter()
    health = client.get("/health")
    elapsed = time.perf_counter() - started
    release.set()
    route_thread.join(timeout=5.0)

    assert not route_thread.is_alive()
    assert health.status_code == 200, health.text
    assert health.json() == {"status": "ok"}
    assert elapsed < 0.5, f"/health blocked for {elapsed:.3f}s"
    response = result["response"]
    assert response.status_code == 200, response.text


def test_route_api_enforces_concurrency_limit(
    pg, host, monkeypatch
) -> None:
    import app.routing.execution as execution

    monkeypatch.setattr(settings, "route_max_concurrency", 1)
    original = execution.execute_route_preview
    lock = threading.Lock()
    state: dict[str, Any] = {
        "active": 0,
        "max_active": 0,
        "calls": 0,
    }
    first_started = threading.Event()
    second_started = threading.Event()
    release_first = threading.Event()

    def controlled_route(
        graph: RoadGraph,
        task: RouteTask,
        deadline_s: float,
    ) -> RoutePreviewOutcome:
        with lock:
            state["active"] += 1
            state["max_active"] = max(state["max_active"], state["active"])
            state["calls"] += 1
            call_number = state["calls"]
        try:
            if call_number == 1:
                first_started.set()
                release_first.wait(timeout=2.0)
            else:
                second_started.set()
            return original(graph, task, deadline_s)
        finally:
            with lock:
                state["active"] -= 1

    monkeypatch.setattr(execution, "execute_route_preview", controlled_route)
    session_id = seed_session(pg, host["id"], None)

    with TestClient(create_app()) as api_client:
        responses: dict[int, Any] = {}
        second_launching = threading.Event()

        def request_route(index: int) -> None:
            if index == 1:
                second_launching.set()
            responses[index] = api_client.post(
                f"/sessions/{session_id}/route/preview",
                headers=host["headers"],
                json=_preview_body(),
            )

        first = threading.Thread(target=request_route, args=(0,))
        second = threading.Thread(target=request_route, args=(1,))
        first.start()
        assert first_started.wait(timeout=5.0), "first route never started"
        second.start()
        assert second_launching.wait(timeout=5.0)

        # Give the second request time to reach the semaphore while the first
        # backend call is still held.
        time.sleep(0.25)
        with lock:
            active_while_first_held = state["active"]
            max_active_while_first_held = state["max_active"]
        entered_second_early = second_started.is_set()
        release_first.set()
        first.join(timeout=5.0)
        second.join(timeout=5.0)

        assert not first.is_alive() and not second.is_alive()
        assert set(responses) == {0, 1}
        assert active_while_first_held == 1
        assert max_active_while_first_held == 1
        assert not entered_second_early, (
            "second route entered the backend while the only slot was held"
        )
        assert state["max_active"] == 1
        for response in responses.values():
            assert response.status_code == 200, response.text


class _BlockingBackend:
    def __init__(self) -> None:
        self.start_called = 0
        self.stop_called = 0
        self.started: asyncio.Event | None = None
        self.release: asyncio.Event | None = None
        self.active = 0
        self.max_active = 0

    async def start(self) -> None:
        self.start_called += 1

    async def stop(self) -> None:
        self.stop_called += 1

    async def route_preview(
        self, task: RouteTask, deadline_s: float
    ) -> RoutePreviewOutcome:
        assert self.release is not None
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        if self.started is not None:
            self.started.set()
        try:
            await self.release.wait()
        finally:
            self.active -= 1
        return RoutePreviewOutcome(
            polyline="",
            edge_ids=(),
            distance_m=0.0,
            duration_s=0.0,
            snapped_via=(),
        )

    async def snap(self, task: SnapTask) -> SnapOutcome:
        raise AssertionError("snap is not used in this test")


def test_routing_service_limits_concurrency_and_queue_deadline() -> None:
    async def scenario() -> None:
        backend = _BlockingBackend()
        backend.started = asyncio.Event()
        backend.release = asyncio.Event()
        service = RoutingService(backend, max_concurrency=2)
        await service.start()
        origin = fixture_node_coords(0, 0)
        destination = fixture_node_coords(0, 2)
        baseline = route(
            load_fixture_graph(), origin, destination
        )

        first = asyncio.create_task(
            service.route_preview(origin, destination, deadline_s=2.0)
        )
        assert backend.started is not None
        await asyncio.wait_for(backend.started.wait(), timeout=2.0)
        backend.started.clear()
        second = asyncio.create_task(
            service.route_preview(origin, destination, deadline_s=2.0)
        )
        await asyncio.wait_for(backend.started.wait(), timeout=2.0)
        assert backend.max_active == 2

        third = asyncio.create_task(
            service.route_preview(origin, destination, deadline_s=0.05)
        )
        with pytest.raises(RouteTimeoutError) as exc_info:
            await third
        assert exc_info.value.code == "route_timeout"

        backend.release.set()
        first_result, second_result = await asyncio.gather(first, second)
        assert first_result.edge_ids == ()
        assert second_result.edge_ids == ()
        assert baseline.edge_ids
        assert backend.max_active == 2
        await service.stop()
        assert backend.start_called == 1
        assert backend.stop_called == 1

    asyncio.run(scenario())


def test_process_pool_backend_routes_snaps_and_times_out() -> None:
    async def scenario() -> None:
        service = RoutingService(
            ProcessPoolBackend(str(FIXTURE_PATH), workers=2),
            max_concurrency=2,
        )
        await service.start()
        try:
            origin = fixture_node_coords(0, 0)
            destination = fixture_node_coords(0, 2)
            outcome = await service.route_preview(
                origin, destination, deadline_s=2.0
            )
            assert outcome.edge_ids
            assert len(outcome.snapped_via) == 2
            assert outcome.polyline
            assert outcome.distance_m > 0

            snapped = await service.snap(*origin, deadline_s=2.0)
            assert snapped.edge_id
            assert snapped.edge_polyline

            with pytest.raises(RouteTimeoutError) as exc_info:
                await service.route_preview(
                    origin, destination, deadline_s=1e-9
                )
            assert exc_info.value.code == "route_timeout"
        finally:
            await service.stop()

    asyncio.run(scenario())


def test_process_pool_backend_expands_edges_and_preserves_unknown_edge_error() -> None:
    graph = load_fixture_graph()
    two_way = next(
        graph.edge_id(idx)
        for idx in range(graph.num_edges)
        if graph.reverse_edge_ids(graph.edge_id(idx))
    )
    one_way = next(
        graph.edge_id(idx)
        for idx in range(graph.num_edges)
        if not graph.reverse_edge_ids(graph.edge_id(idx))
    )
    expected_two_way = (two_way, *graph.reverse_edge_ids(two_way))

    async def scenario() -> None:
        service = RoutingService(
            ProcessPoolBackend(str(FIXTURE_PATH), workers=1),
            max_concurrency=1,
        )
        await service.start()
        try:
            expanded = await service.expand_edges(
                [two_way, two_way], deadline_s=2.0
            )
            assert expanded == expected_two_way
            assert await service.expand_edges(
                [one_way], deadline_s=2.0
            ) == (one_way,)

            with pytest.raises(UnknownEdgeError) as exc_info:
                await service.expand_edges(["999999:1:2:0"], deadline_s=2.0)
            assert exc_info.value.code == "unknown_edge"

            polylines = await service.edge_polylines(
                [two_way, *expected_two_way, one_way, "999999:1:2:0"],
                deadline_s=2.0,
            )
            expected_polylines = {
                edge_id: encode_polyline(
                    graph.edge_geometry(graph.edge_index(edge_id)), precision=6
                )
                for edge_id in (two_way, *expected_two_way, one_way)
            }
            assert polylines == expected_polylines
        finally:
            await service.stop()

    asyncio.run(scenario())


def test_openapi_contains_route_response_models(client) -> None:
    response = client.get("/openapi.json")
    assert response.status_code == 200, response.text
    spec = response.json()
    schemas = spec["components"]["schemas"]
    for name in (
        "RoutePreviewRequest",
        "RoutePreviewResponse",
        "SnappedViaResponse",
        "SnapRequest",
        "SnapResponse",
        "ErrorResponse",
    ):
        assert name in schemas, f"missing OpenAPI schema {name}"
    for path in (
        "/sessions/{session_id}/route/preview",
        "/sessions/{session_id}/snap",
    ):
        post = spec["paths"][path]["post"]
        success_schema = post["responses"]["200"]["content"][
            "application/json"
        ]["schema"]
        assert success_schema.get("$ref", "").startswith(
            "#/components/schemas/"
        )
        assert post["requestBody"]["content"]["application/json"]["schema"][
            "$ref"
        ].startswith("#/components/schemas/")
    assert "422" in spec["paths"]["/sessions/{session_id}/route/preview"]["post"]["responses"]
    assert "409" in spec["paths"]["/sessions/{session_id}/route/preview"]["post"]["responses"]
    assert "504" in spec["paths"]["/sessions/{session_id}/route/preview"]["post"]["responses"]
    assert "422" in spec["paths"]["/sessions/{session_id}/snap"]["post"]["responses"]
    assert "504" in spec["paths"]["/sessions/{session_id}/snap"]["post"]["responses"]

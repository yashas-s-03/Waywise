"""Routing tests: A*, blocking, one-way streets, polylines, and failures."""

from __future__ import annotations

import random

import networkx as nx
import pytest

from app.routing.builder import GraphBuilder
from app.routing.errors import (
    NoRouteError,
    RouteTimeoutError,
    SnapError,
    UnknownEdgeError,
)
from app.routing.geo import (
    decode_polyline,
    encode_polyline,
    haversine_m,
    merge_geometries,
)
from app.routing.graph import RoadGraph
from app.routing.router import RouteResult, route
from tests.routing_helpers import (
    build_networkx_graph,
    build_random_grid,
    expanded_blocked_indices,
    fixture_node_coords,
    fixture_node_id,
    load_fixture_graph,
    node_chain,
)


def _assert_result_consistent(
    graph: RoadGraph,
    start_node_id: int,
    end_node_id: int,
    result: RouteResult,
) -> None:
    """Check path connectivity, direction, and summed cost/distance."""
    current = start_node_id
    total_length = 0.0
    total_time = 0.0
    for edge_id in result.edge_ids:
        edge_idx = graph.edge_index(edge_id)
        u_id, v_id = graph.edge_endpoints(edge_idx)
        assert u_id == current, f"edge {edge_id} starts at {u_id}, expected {current}"
        outgoing_indices = {
            int(idx) for idx in graph.outgoing_edges(graph.node_index(current))
        }
        assert edge_idx in outgoing_indices, (
            f"edge {edge_id} is not outgoing from node {current}"
        )
        assert graph.edge_target(edge_idx) == graph.node_index(v_id)
        way_id, id_u, id_v, key = edge_id.split(":")
        assert int(id_u) == u_id and int(id_v) == v_id
        assert way_id and int(key) >= 0
        total_length += float(graph.edge_length_m[edge_idx])
        total_time += float(graph.edge_travel_time_s[edge_idx])
        current = v_id
    assert current == end_node_id, f"route ended at {current}, expected {end_node_id}"
    assert result.distance_m == pytest.approx(total_length, rel=1e-12, abs=1e-12)
    assert result.duration_s == pytest.approx(total_time, rel=1e-12, abs=1e-12)


GRID_PROPERTY_CASES = (
    (0, 5, 5, 25),
    (1, 8, 8, 25),
    (2, 12, 12, 25),
    (3, 16, 16, 25),
    (4, 20, 20, 25),
    (5, 25, 25, 25),
    (6, 30, 30, 35),
    (7, 30, 30, 35),
    (8, 30, 18, 25),
    (9, 18, 30, 25),
)


def test_astar_matches_networkx_on_random_grids() -> None:
    """Property test: at least 200 random cases on grids up to 30x30."""
    checked = 0
    unreachable = 0
    for seed, rows, cols, case_count in GRID_PROPERTY_CASES:
        graph = build_random_grid(seed, rows=rows, cols=cols)
        base_nx = build_networkx_graph(graph)
        rng = random.Random(seed + 10_000)
        node_ids = [int(node_id) for node_id in graph.node_ids]
        for _ in range(case_count):
            u_id = rng.choice(node_ids)
            v_id = rng.choice(node_ids)
            blocked_ids: list[str] = []
            if u_id != v_id and rng.random() < 0.15:
                # Block every road incident to the origin to force unreachable.
                blocked_ids = [
                    graph.edge_id(idx)
                    for idx in range(graph.num_edges)
                    if u_id in graph.edge_endpoints(idx)
                ]
            elif rng.random() < 0.45:
                for _ in range(rng.randint(1, 4)):
                    edge_idx = rng.randrange(graph.num_edges)
                    blocked_ids.append(graph.edge_id(edge_idx))
            blocked_set = expanded_blocked_indices(graph, blocked_ids)
            nx_graph = (
                build_networkx_graph(graph, blocked_ids) if blocked_ids else base_nx
            )
            origin = graph.node_coords(graph.node_index(u_id))
            destination = graph.node_coords(graph.node_index(v_id))
            # Exact node coordinates must snap back to that node.
            origin_snap = graph.snap(*origin)
            destination_snap = graph.snap(*destination)
            assert origin_snap.node_id == u_id
            assert destination_snap.node_id == v_id

            if nx.has_path(nx_graph, u_id, v_id):
                expected = nx.shortest_path_length(
                    nx_graph, u_id, v_id, weight="weight"
                )
                result = route(
                    graph,
                    origin,
                    destination,
                    blocked_edge_ids=blocked_ids,
                )
                assert result.duration_s == pytest.approx(
                    expected, rel=1e-9, abs=1e-9
                )
                _assert_result_consistent(graph, u_id, v_id, result)
                assert set(result.edge_ids).isdisjoint(
                    {graph.edge_id(idx) for idx in blocked_set}
                )
                checked += 1
            else:
                with pytest.raises(NoRouteError):
                    route(
                        graph,
                        origin,
                        destination,
                        blocked_edge_ids=blocked_ids,
                    )
                unreachable += 1
    assert checked >= 200
    assert unreachable > 0


def test_route_deadline_and_expansion_budget_on_large_graph() -> None:
    """Cooperative limits abort a large 90k-node grid with a typed error."""
    graph = build_random_grid(99, rows=300, cols=300)
    assert graph.num_nodes == 90_000
    origin = graph.node_coords(graph.node_index(1))
    destination = graph.node_coords(graph.node_index(90_000))

    with pytest.raises(RouteTimeoutError) as deadline_exc:
        route(graph, origin, destination, deadline_s=1e-9)
    assert deadline_exc.value.code == "route_timeout"

    with pytest.raises(RouteTimeoutError):
        route(graph, origin, destination, max_expansions=5)

    with pytest.raises(ValueError):
        route(graph, origin, destination, deadline_s=-0.1)
    with pytest.raises(ValueError):
        route(graph, origin, destination, max_expansions=-1)


def test_heuristic_is_admissible() -> None:
    """Heuristic never exceeds true remaining time for any reachable pair."""
    for seed in range(4):
        graph = build_random_grid(seed, rows=4, cols=4)
        max_edge_speed_mps = float(graph.edge_speed_kph.max()) / 3.6
        assert graph.max_speed_mps == pytest.approx(max_edge_speed_mps)
        for edge_idx in range(graph.num_edges):
            u_idx = int(graph.edge_u_idx[edge_idx])
            v_idx = int(graph.edge_v_idx[edge_idx])
            straight_m = haversine_m(
                *graph.node_coords(u_idx), *graph.node_coords(v_idx)
            )
            heuristic = graph.heuristic_seconds(u_idx, v_idx)
            assert heuristic == pytest.approx(
                straight_m / max_edge_speed_mps, rel=1e-12
            )
            assert heuristic <= float(graph.edge_travel_time_s[edge_idx]) + 1e-9

        nx_graph = build_networkx_graph(graph)
        node_ids = [int(node_id) for node_id in graph.node_ids]
        for u_id in node_ids:
            for v_id in node_ids:
                if u_id == v_id:
                    assert graph.heuristic_seconds(
                        graph.node_index(u_id), graph.node_index(v_id)
                    ) == 0.0
                    continue
                if not nx.has_path(nx_graph, u_id, v_id):
                    continue
                true_time = nx.shortest_path_length(
                    nx_graph, u_id, v_id, weight="weight"
                )
                heuristic = graph.heuristic_seconds(
                    graph.node_index(u_id), graph.node_index(v_id)
                )
                assert heuristic <= true_time + 1e-9


def test_blocked_edges_are_never_used() -> None:
    graph = load_fixture_graph()
    origin = fixture_node_coords(0, 0)
    destination = fixture_node_coords(0, 2)
    baseline = route(graph, origin, destination)
    assert len(baseline.edge_ids) == 2

    blocked_id = baseline.edge_ids[0]
    blocked_pair = {blocked_id, *graph.reverse_edge_ids(blocked_id)}
    rerouted = route(graph, origin, destination, blocked_edge_ids=[blocked_id])
    assert rerouted.edge_ids != baseline.edge_ids
    assert blocked_pair.isdisjoint(rerouted.edge_ids)
    assert set(rerouted.edge_ids)  # a real alternative path, never a straight line


def test_blocked_corridor_returns_no_route() -> None:
    builder = GraphBuilder()
    builder.add_node(1, 12.90, 77.59)
    builder.add_node(2, 12.901, 77.59)
    builder.add_node(3, 12.902, 77.59)
    first = builder.add_bidirectional(
        way_id=700,
        u=1,
        v=2,
        key=0,
        geometry=[(12.90, 77.59), (12.901, 77.59)],
        highway="residential",
    )[0]
    builder.add_bidirectional(
        way_id=701,
        u=2,
        v=3,
        key=0,
        geometry=[(12.901, 77.59), (12.902, 77.59)],
        highway="residential",
    )
    graph = builder.build()
    origin = graph.node_coords(graph.node_index(1))
    destination = graph.node_coords(graph.node_index(3))
    assert len(route(graph, origin, destination).edge_ids) == 2
    with pytest.raises(NoRouteError):
        route(graph, origin, destination, blocked_edge_ids=[first])


def test_blocking_road_blocks_reverse_direction() -> None:
    builder = GraphBuilder()
    builder.add_node(1, 12.90, 77.59)
    builder.add_node(2, 12.901, 77.59)
    forward_id, reverse_id = builder.add_bidirectional(
        way_id=850,
        u=1,
        v=2,
        key=0,
        geometry=[(12.90, 77.59), (12.901, 77.59)],
        highway="residential",
    )
    graph = builder.build()
    reverse_route = route(graph, (12.901, 77.59), (12.90, 77.59))
    assert reverse_route.edge_ids == (reverse_id,)

    # Blocking the forward edge must also close the reverse edge of that road.
    with pytest.raises(NoRouteError):
        route(
            graph,
            (12.901, 77.59),
            (12.90, 77.59),
            blocked_edge_ids=[forward_id],
        )


def test_one_way_street_respected() -> None:
    graph = load_fixture_graph()
    one_way_id = f"10101:{fixture_node_id(1, 1)}:{fixture_node_id(1, 2)}:0"
    forward = route(
        graph, fixture_node_coords(1, 1), fixture_node_coords(1, 2)
    )
    assert forward.edge_ids == (one_way_id,)

    backward = route(
        graph, fixture_node_coords(1, 2), fixture_node_coords(1, 1)
    )
    assert one_way_id not in backward.edge_ids
    assert len(backward.edge_ids) > 1
    chain = node_chain(graph, fixture_node_id(1, 2), backward)
    assert chain[-1] == fixture_node_id(1, 1)

    # Tiny single one-way edge: reverse direction is impossible.
    builder = GraphBuilder()
    builder.add_node(10, 12.90, 77.59)
    builder.add_node(11, 12.901, 77.59)
    builder.add_edge(
        way_id=800,
        u=10,
        v=11,
        key=0,
        geometry=[(12.90, 77.59), (12.901, 77.59)],
        highway="residential",
    )
    tiny = builder.build()
    with pytest.raises(NoRouteError):
        route(tiny, (12.901, 77.59), (12.90, 77.59))


def test_polyline_matches_concatenated_geometries_and_roundtrips() -> None:
    graph = load_fixture_graph()
    origin = fixture_node_coords(0, 0)
    destination = fixture_node_coords(7, 7)
    result = route(graph, origin, destination)
    edge_geometries = [
        graph.edge_geometry(graph.edge_index(edge_id))
        for edge_id in result.edge_ids
    ]
    for previous, current in zip(edge_geometries, edge_geometries[1:]):
        assert previous[-1] == current[0]

    expected = merge_geometries(edge_geometries)
    decoded = decode_polyline(result.polyline, precision=6)
    assert len(decoded) == len(expected)
    for (decoded_lat, decoded_lon), (expected_lat, expected_lon) in zip(
        decoded, expected, strict=True
    ):
        assert decoded_lat == pytest.approx(expected_lat, abs=1e-6)
        assert decoded_lon == pytest.approx(expected_lon, abs=1e-6)
    assert encode_polyline(expected, precision=6) == result.polyline
    assert encode_polyline(decoded, precision=6) == result.polyline

    # Curved row-5 edges contribute interior shape points.
    curved = route(
        graph, fixture_node_coords(5, 0), fixture_node_coords(5, 2)
    )
    curved_geometry = merge_geometries(
        graph.edge_geometry(graph.edge_index(edge_id))
        for edge_id in curved.edge_ids
    )
    assert len(curved.edge_ids) == 2
    assert len(curved_geometry) == 5
    curved_decoded = decode_polyline(curved.polyline)
    assert len(curved_decoded) == len(curved_geometry)
    for (decoded_lat, decoded_lon), (expected_lat, expected_lon) in zip(
        curved_decoded, curved_geometry, strict=True
    ):
        assert decoded_lat == pytest.approx(expected_lat, abs=1e-6)
        assert decoded_lon == pytest.approx(expected_lon, abs=1e-6)


def test_polyline_encode_decode_roundtrip_random_and_truncated() -> None:
    rng = random.Random(77)
    points = [(rng.uniform(-80.0, 80.0), rng.uniform(-179.0, 179.0)) for _ in range(50)]
    encoded = encode_polyline(points, precision=6)
    decoded = decode_polyline(encoded, precision=6)
    assert len(decoded) == len(points)
    for (dlat, dlon), (lat, lon) in zip(decoded, points, strict=True):
        assert dlat == pytest.approx(lat, abs=1e-6)
        assert dlon == pytest.approx(lon, abs=1e-6)
    assert encode_polyline(decoded, precision=6) == encoded
    assert encode_polyline([], precision=6) == ""
    assert decode_polyline("") == []
    with pytest.raises(ValueError):
        decode_polyline(encoded[:-1])


def test_via_points_are_visited_in_order() -> None:
    graph = load_fixture_graph()
    origin_id = fixture_node_id(0, 0)
    via1_id = fixture_node_id(0, 4)
    via2_id = fixture_node_id(4, 4)
    destination_id = fixture_node_id(4, 0)
    origin = fixture_node_coords(0, 0)
    via1 = fixture_node_coords(0, 4)
    via2 = fixture_node_coords(4, 4)
    destination = fixture_node_coords(4, 0)
    assert graph.snap(*via1).node_id == via1_id
    assert graph.snap(*via2).node_id == via2_id

    result = route(graph, origin, destination, via_points=[via1, via2])
    chain = node_chain(graph, origin_id, result)
    assert chain[0] == origin_id
    assert chain[-1] == destination_id
    assert chain.index(via1_id) < chain.index(via2_id)

    swapped = route(graph, origin, destination, via_points=[via2, via1])
    swapped_chain = node_chain(graph, origin_id, swapped)
    assert swapped_chain.index(via2_id) < swapped_chain.index(via1_id)
    assert swapped.edge_ids != result.edge_ids


def test_same_snapped_node_returns_empty_route() -> None:
    graph = load_fixture_graph()
    point = fixture_node_coords(0, 0)
    result = route(graph, point, point)
    assert result == RouteResult(
        polyline="", edge_ids=(), distance_m=0.0, duration_s=0.0
    )
    assert decode_polyline(result.polyline) == []


def test_unreachable_and_blocked_in_cases() -> None:
    # Disconnected components.
    builder = GraphBuilder()
    builder.add_node(1, 12.90, 77.59)
    builder.add_node(2, 12.901, 77.59)
    builder.add_node(3, 12.90, 77.60)
    builder.add_node(4, 12.901, 77.60)
    builder.add_bidirectional(
        way_id=900,
        u=1,
        v=2,
        key=0,
        geometry=[(12.90, 77.59), (12.901, 77.59)],
        highway="residential",
    )
    builder.add_bidirectional(
        way_id=901,
        u=3,
        v=4,
        key=0,
        geometry=[(12.90, 77.60), (12.901, 77.60)],
        highway="residential",
    )
    disconnected = builder.build()
    with pytest.raises(NoRouteError):
        route(disconnected, (12.90, 77.59), (12.90, 77.60))

    # Blocked-in: every road incident to the origin is blocked.
    graph = load_fixture_graph()
    origin_id = fixture_node_id(0, 0)
    incident_ids = [
        graph.edge_id(idx)
        for idx in range(graph.num_edges)
        if origin_id in graph.edge_endpoints(idx)
    ]
    assert incident_ids
    destination = fixture_node_coords(7, 7)
    baseline = route(graph, fixture_node_coords(0, 0), destination)
    assert baseline.edge_ids
    with pytest.raises(NoRouteError):
        route(
            graph,
            fixture_node_coords(0, 0),
            destination,
            blocked_edge_ids=incident_ids,
        )

    # Blocked-in destination: every road incident to destination is blocked.
    destination_id = fixture_node_id(7, 7)
    dest_incident = [
        graph.edge_id(idx)
        for idx in range(graph.num_edges)
        if destination_id in graph.edge_endpoints(idx)
    ]
    with pytest.raises(NoRouteError):
        route(
            graph,
            fixture_node_coords(0, 0),
            fixture_node_coords(7, 7),
            blocked_edge_ids=dest_incident,
        )


def test_errors_are_typed_and_never_straight_lines() -> None:
    graph = load_fixture_graph()
    with pytest.raises(UnknownEdgeError):
        route(
            graph,
            fixture_node_coords(0, 0),
            fixture_node_coords(1, 1),
            blocked_edge_ids=["does-not-exist"],
        )
    with pytest.raises(SnapError) as outside:
        route(graph, (5.0, 5.0), fixture_node_coords(1, 1))
    assert outside.value.code == "outside_bbox"
    assert isinstance(outside.value, SnapError)
    # A point inside the bbox but >150 m from any road is off-road.
    far_builder = GraphBuilder()
    far_builder.add_node(1, 12.90, 77.59)
    far_builder.add_node(2, 12.901, 77.59)
    far_builder.add_node(3, 12.91, 77.60)
    far_builder.add_node(4, 12.911, 77.60)
    far_builder.add_bidirectional(
        way_id=910,
        u=1,
        v=2,
        key=0,
        geometry=[(12.90, 77.59), (12.901, 77.59)],
        highway="residential",
    )
    far_builder.add_bidirectional(
        way_id=911,
        u=3,
        v=4,
        key=0,
        geometry=[(12.91, 77.60), (12.911, 77.60)],
        highway="residential",
    )
    far_graph = far_builder.build()
    with pytest.raises(SnapError) as off_road:
        route(far_graph, (12.905, 77.595), (12.90, 77.59))
    assert off_road.value.code == "off_road"

    # Single-corridor graph: blocking the only road is an explicit no-route.
    corridor = GraphBuilder()
    corridor.add_node(1, 12.90, 77.59)
    corridor.add_node(2, 12.901, 77.59)
    sole_id = corridor.add_bidirectional(
        way_id=920,
        u=1,
        v=2,
        key=0,
        geometry=[(12.90, 77.59), (12.901, 77.59)],
        highway="residential",
    )[0]
    corridor_graph = corridor.build()
    with pytest.raises(NoRouteError) as no_route_info:
        route(
            corridor_graph,
            (12.90, 77.59),
            (12.901, 77.59),
            blocked_edge_ids=[sole_id],
        )
    assert no_route_info.value.code == "no_route"
    assert isinstance(no_route_info.value, NoRouteError)

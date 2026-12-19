"""Graph format, snapping, reverse edge ids, and speed table tests."""

from __future__ import annotations

import math
import random

import numpy as np
import pytest

from app.routing.errors import GraphFormatError, SnapError, UnknownEdgeError
from app.routing.geo import EARTH_RADIUS_M, haversine_m
from app.routing.graph import RoadGraph, geometry_length_m
from app.routing.speeds import (
    DEFAULT_SPEED_KPH,
    HIGHWAY_SPEED_KPH,
    parse_maxspeed,
    speed_kph_for,
)
from tests.routing_helpers import (
    fixture_node_coords,
    fixture_node_id,
    load_fixture_graph,
)


def _brute_force_edge_distance(
    graph: RoadGraph, lat: float, lon: float
) -> float:
    cos_lat = max(math.cos(math.radians(lat)), 1e-6)

    def xy(plat: float, plon: float) -> tuple[float, float]:
        return (
            math.radians(plon - lon) * cos_lat * EARTH_RADIUS_M,
            math.radians(plat - lat) * EARTH_RADIUS_M,
        )

    best = float("inf")
    for edge_idx in range(graph.num_edges):
        geom = graph.edge_geometry(edge_idx)
        for i in range(len(geom) - 1):
            ax, ay = xy(*geom[i])
            bx, by = xy(*geom[i + 1])
            dx, dy = bx - ax, by - ay
            length2 = dx * dx + dy * dy
            if length2 == 0:
                dist = math.hypot(ax, ay)
            else:
                t = max(0.0, min(1.0, -(ax * dx + ay * dy) / length2))
                dist = math.hypot(ax + t * dx, ay + t * dy)
            best = min(best, dist)
    return best


def test_fixture_graph_contains_required_features() -> None:
    graph = load_fixture_graph()
    assert graph.num_nodes == 65
    assert graph.num_edges >= 200
    assert graph.num_edges == 227

    # Parallel edges: same endpoints and way, keys 0 and 1, both directions.
    for key in (0, 1):
        forward = f"10000:{fixture_node_id(0, 0)}:{fixture_node_id(0, 1)}:{key}"
        backward = f"10000:{fixture_node_id(0, 1)}:{fixture_node_id(0, 0)}:{key}"
        assert graph.edge_index(forward) >= 0
        assert graph.edge_index(backward) >= 0
        assert graph.reverse_edge_ids(forward) == (backward,)

    # One-way street: row 1, col 1 -> col 2 only.
    one_way = f"10101:{fixture_node_id(1, 1)}:{fixture_node_id(1, 2)}:0"
    assert graph.reverse_edge_ids(one_way) == ()
    reverse_id = f"10101:{fixture_node_id(1, 2)}:{fixture_node_id(1, 1)}:0"
    with pytest.raises(UnknownEdgeError):
        graph.edge_index(reverse_id)

    # Dead-end node (9000) is connected only to grid node (3, 7).
    dead_end = 9000
    hub = fixture_node_id(3, 7)
    incident = [
        (graph.edge_endpoints(idx), idx)
        for idx in range(graph.num_edges)
        if dead_end in graph.edge_endpoints(idx)
    ]
    assert len(incident) == 2
    assert all(
        set(endpoints) == {dead_end, hub} for endpoints, _ in incident
    )
    assert len(graph.outgoing_edges(graph.node_index(dead_end))) == 1

    # Curved edge geometry has an interior point.
    curved_idx = graph.edge_index(
        f"10500:{fixture_node_id(5, 0)}:{fixture_node_id(5, 1)}:0"
    )
    assert len(graph.edge_geometry(curved_idx)) == 3


def test_geometry_endpoints_match_nodes_and_lengths() -> None:
    graph = load_fixture_graph()
    curved_found = False
    for idx in range(graph.num_edges):
        geom = graph.edge_geometry(idx)
        u_id, v_id = graph.edge_endpoints(idx)
        assert geom[0] == graph.node_coords(graph.node_index(u_id))
        assert geom[-1] == graph.node_coords(graph.node_index(v_id))
        expected_length = geometry_length_m(geom)
        assert graph.edge_length_m[idx] == pytest.approx(expected_length, rel=1e-12)
        expected_time = expected_length / (graph.edge_speed_kph[idx] / 3.6)
        assert graph.edge_travel_time_s[idx] == pytest.approx(expected_time, rel=1e-12)
        if len(geom) > 2:
            curved_found = True
            straight = haversine_m(*geom[0], *geom[-1])
            assert expected_length > straight
    assert curved_found


def test_reverse_edge_ids_for_two_way_one_way_and_unknown() -> None:
    graph = load_fixture_graph()
    forward = f"10000:{fixture_node_id(0, 0)}:{fixture_node_id(0, 1)}:0"
    backward = f"10000:{fixture_node_id(0, 1)}:{fixture_node_id(0, 0)}:0"
    assert graph.reverse_edge_ids(forward) == (backward,)
    assert graph.reverse_edge_ids(backward) == (forward,)

    one_way = f"10101:{fixture_node_id(1, 1)}:{fixture_node_id(1, 2)}:0"
    assert graph.reverse_edge_ids(one_way) == ()

    for bad in ("not-an-edge", "1:2:3", "1:2:3:4:5", "abc:def:ghi:jkl"):
        with pytest.raises(UnknownEdgeError):
            graph.reverse_edge_ids(bad)
    with pytest.raises(UnknownEdgeError):
        graph.edge_index(f"99999:{fixture_node_id(0, 0)}:{fixture_node_id(0, 1)}:0")


def test_snap_returns_nearest_edge_then_nearest_node() -> None:
    graph = load_fixture_graph()
    # Slightly east of the vertical segment between (0,0) and (1,0), nearer (0,0).
    result = graph.snap(12.9001, 77.59005)
    expected_edges = {
        f"20000:{fixture_node_id(0, 0)}:{fixture_node_id(1, 0)}:0",
        f"20000:{fixture_node_id(1, 0)}:{fixture_node_id(0, 0)}:0",
    }
    assert result.edge_id in expected_edges
    assert result.node_id == fixture_node_id(0, 0)
    assert 0.0 < result.edge_distance_m < 10.0
    assert result.node_distance_m == pytest.approx(
        haversine_m(12.9001, 77.59005, *fixture_node_coords(0, 0)), rel=1e-9
    )
    assert result.edge_distance_m < result.node_distance_m


def test_snap_snaps_edge_before_endpoint() -> None:
    graph = load_fixture_graph()
    midpoint = (
        (fixture_node_coords(0, 0)[0] + fixture_node_coords(1, 0)[0]) / 2,
        fixture_node_coords(0, 0)[1],
    )
    result = graph.snap(*midpoint)
    assert result.edge_distance_m == pytest.approx(0.0, abs=1e-6)
    assert result.node_id in {
        fixture_node_id(0, 0),
        fixture_node_id(1, 0),
    }
    # The nearest endpoint of the edge is ~half a block (~55 m) away.
    assert result.node_distance_m > 50.0


def test_snap_off_road_and_outside_bbox_errors() -> None:
    graph = load_fixture_graph()
    # Middle of a block is ~55 m from every road.
    with pytest.raises(SnapError) as exc_info:
        graph.snap(12.9005, 77.5905, max_distance_m=5.0)
    assert exc_info.value.code == "off_road"

    with pytest.raises(SnapError) as outside:
        graph.snap(13.5, 77.59)
    assert outside.value.code == "outside_bbox"
    with pytest.raises(SnapError) as outside_lon:
        graph.snap(12.9, 78.5)
    assert outside_lon.value.code == "outside_bbox"
    with pytest.raises(SnapError) as non_finite:
        graph.snap(float("nan"), 77.59)
    assert non_finite.value.code == "invalid_coordinate"
    with pytest.raises(SnapError):
        graph.snap(12.9, 77.59, max_distance_m=0)


def test_snap_matches_brute_force_distance() -> None:
    graph = load_fixture_graph()
    rng = random.Random(123)
    min_lat, min_lon, max_lat, max_lon = graph.bbox
    max_distance_m = 25.0
    successes = 0
    failures = 0
    for _ in range(60):
        lat = rng.uniform(min_lat, max_lat)
        lon = rng.uniform(min_lon, max_lon)
        brute = _brute_force_edge_distance(graph, lat, lon)
        if brute > max_distance_m:
            failures += 1
            with pytest.raises(SnapError) as exc_info:
                graph.snap(lat, lon, max_distance_m=max_distance_m)
            assert exc_info.value.code == "off_road"
        else:
            successes += 1
            result = graph.snap(lat, lon, max_distance_m=max_distance_m)
            assert result.edge_distance_m == pytest.approx(brute, abs=1e-4)
            idx = graph.edge_index(result.edge_id)
            u_id, v_id = graph.edge_endpoints(idx)
            assert result.node_id in {u_id, v_id}
            assert result.node_distance_m == pytest.approx(
                haversine_m(
                    lat, lon, *graph.node_coords(graph.node_index(result.node_id))
                ),
                rel=1e-9,
            )
    assert successes > 0
    assert failures > 0


def test_speed_parsing_and_highway_defaults() -> None:
    assert parse_maxspeed("50") == 50.0
    assert parse_maxspeed(60) == 60.0
    assert parse_maxspeed("30 mph") == pytest.approx(48.28032)
    assert parse_maxspeed("walk") == 5.0
    assert parse_maxspeed("signals") is None
    assert parse_maxspeed(None) is None
    assert parse_maxspeed(["bad", "40"]) == 40.0

    assert speed_kph_for("residential", None) == 30.0
    assert speed_kph_for("primary", None) == 60.0
    assert speed_kph_for("motorway", None) == 100.0
    assert speed_kph_for("unknown-class", None) == DEFAULT_SPEED_KPH
    assert speed_kph_for("residential", "45") == 45.0
    assert speed_kph_for("primary", "25 mph") == pytest.approx(40.2336)
    assert HIGHWAY_SPEED_KPH["living_street"] == 10.0


def test_graph_format_rejects_missing_corrupt_and_future_files(tmp_path) -> None:
    with pytest.raises(GraphFormatError):
        RoadGraph.from_file(tmp_path / "missing.npz")

    corrupt = tmp_path / "corrupt.npz"
    corrupt.write_text("not an npz file")
    with pytest.raises(GraphFormatError):
        RoadGraph.from_file(corrupt)

    fixture = load_fixture_graph()
    arrays = fixture.to_npz_dict()
    arrays["format_version"] = np.array(999, dtype=np.int32)
    future = tmp_path / "future.npz"
    np.savez_compressed(future, **arrays)
    with pytest.raises(GraphFormatError):
        RoadGraph.from_file(future)

    missing_array = fixture.to_npz_dict()
    del missing_array["edge_length_m"]
    incomplete = tmp_path / "incomplete.npz"
    np.savez_compressed(incomplete, **missing_array)
    with pytest.raises(GraphFormatError):
        RoadGraph.from_file(incomplete)

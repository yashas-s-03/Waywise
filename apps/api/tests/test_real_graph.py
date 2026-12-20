"""Sanity checks on the real OpenStreetMap Bangalore graph.

Skipped when ``apps/api/data/graph.npz`` has not been built locally (CI runs
without the optional ``graph`` extra and without the ignored graph data).
These checks only exercise geometric bounds and graph semantics; they do not
claim Google Maps route accuracy.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest

from app.routing.errors import NoRouteError
from app.routing.geo import decode_polyline, haversine_m
from app.routing.graph import DEFAULT_MAX_SNAP_DISTANCE_M, RoadGraph
from app.routing.metadata import OSM_ATTRIBUTION, load_graph_metadata
from app.routing.router import route

API_ROOT = Path(__file__).resolve().parents[1]
REAL_GRAPH_PATH = API_ROOT / "data" / "graph.npz"
REAL_EXTRACT_PATH = API_ROOT / "data" / "graph.graphml"

requires_real_graph = pytest.mark.skipif(
    not REAL_GRAPH_PATH.is_file(),
    reason="real graph data/graph.npz is not built",
)

# Known landmark coordinates (lat, lon) in central Bangalore.
REAL_LANDMARKS: dict[str, tuple[float, float]] = {
    "MG Road Metro Station": (12.9756, 77.6068),
    "Cubbon Park (Queen Victoria Statue side)": (12.9763, 77.5929),
    "Vidhana Soudha": (12.9794, 77.5906),
    "Bangalore City Railway Station": (12.9784, 77.5724),
    "Lalbagh West Gate": (12.9507, 77.5800),
    "Indiranagar Metro Station": (12.9780, 77.6408),
    "Forum Mall Koramangala": (12.9345, 77.6115),
    "Shivajinagar Bus Station": (12.9830, 77.6000),
    "Jayanagar 4th Block": (12.9300, 77.5830),
    "HAL Aerospace Museum": (12.9570, 77.6428),
}

REAL_ROUTE_PAIRS: tuple[tuple[str, str], ...] = (
    ("MG Road Metro Station", "Indiranagar Metro Station"),
    ("MG Road Metro Station", "Shivajinagar Bus Station"),
    ("Bangalore City Railway Station", "Shivajinagar Bus Station"),
    ("Lalbagh West Gate", "Forum Mall Koramangala"),
    ("Jayanagar 4th Block", "Indiranagar Metro Station"),
)

# One-way OSM edge on the real extract (~136.6 m, 50 km/h). Routing from its
# target back toward its source has no reverse of this edge and takes a
# ~974 m detour in the built graph.
REAL_ONE_WAY_EDGE_ID = "157571649:26529606:1446114501:0"


@pytest.fixture(scope="module")
def real_graph() -> RoadGraph:
    return RoadGraph.from_file(REAL_GRAPH_PATH)


@requires_real_graph
def test_real_graph_landmark_snaps_within_150m(real_graph: RoadGraph) -> None:
    assert len(REAL_LANDMARKS) == 10
    for name, (lat, lon) in REAL_LANDMARKS.items():
        snap = real_graph.snap(lat, lon)
        assert 0.0 <= snap.edge_distance_m <= DEFAULT_MAX_SNAP_DISTANCE_M, name
        assert real_graph.edge_index(snap.edge_id) >= 0
        assert real_graph.node_index(snap.node_id) >= 0


def _assert_connected_route(
    graph: RoadGraph,
    result,
    origin: tuple[float, float],
    destination: tuple[float, float],
) -> None:
    source_snap = graph.snap(*origin)
    destination_snap = graph.snap(*destination)
    assert result.edge_ids
    current_node = source_snap.node_id
    geometries = []
    for edge_id in result.edge_ids:
        edge_idx = graph.edge_index(edge_id)
        u, v = graph.edge_endpoints(edge_idx)
        assert u == current_node, f"disconnected route at edge {edge_id}"
        current_node = v
        geometries.append(graph.edge_geometry(edge_idx))
    assert current_node == destination_snap.node_id
    for first, second in zip(geometries, geometries[1:], strict=False):
        assert first[-1] == second[0]

    points = decode_polyline(result.polyline, precision=6)
    assert len(points) >= 2
    source_coords = graph.node_coords(graph.node_index(source_snap.node_id))
    destination_coords = graph.node_coords(
        graph.node_index(destination_snap.node_id)
    )
    assert haversine_m(*points[0], *source_coords) <= 0.2
    assert haversine_m(*points[-1], *destination_coords) <= 0.2


@requires_real_graph
def test_real_graph_landmark_routes_stay_within_geometric_bounds(
    real_graph: RoadGraph,
) -> None:
    for origin_name, destination_name in REAL_ROUTE_PAIRS:
        origin = REAL_LANDMARKS[origin_name]
        destination = REAL_LANDMARKS[destination_name]
        straight_line_m = haversine_m(*origin, *destination)
        result = route(real_graph, origin, destination)
        assert straight_line_m <= result.distance_m <= 3.0 * straight_line_m
        _assert_connected_route(real_graph, result, origin, destination)
        print(
            f"{origin_name} -> {destination_name}: "
            f"route={result.distance_m / 1000.0:.3f} km, "
            f"straight={straight_line_m / 1000.0:.3f} km, "
            f"ratio={result.distance_m / straight_line_m:.3f}"
        )


@requires_real_graph
def test_real_graph_one_way_road_detours_or_refuses_reverse(
    real_graph: RoadGraph,
) -> None:
    edge_idx = real_graph.edge_index(REAL_ONE_WAY_EDGE_ID)
    assert real_graph.reverse_edge_ids(REAL_ONE_WAY_EDGE_ID) == ()
    u, v = real_graph.edge_endpoints(edge_idx)
    assert u != v
    edge_length_m = float(real_graph.edge_length_m[edge_idx])
    u_coords = real_graph.node_coords(real_graph.node_index(u))
    v_coords = real_graph.node_coords(real_graph.node_index(v))

    forward = route(real_graph, u_coords, v_coords)
    assert REAL_ONE_WAY_EDGE_ID in forward.edge_ids
    assert forward.distance_m == pytest.approx(edge_length_m, abs=1e-6)

    try:
        reverse = route(real_graph, v_coords, u_coords)
    except NoRouteError:
        print(f"reverse of {REAL_ONE_WAY_EDGE_ID} refused (no route)")
        return

    assert REAL_ONE_WAY_EDGE_ID not in reverse.edge_ids
    assert reverse.distance_m > 1.5 * edge_length_m
    print(
        f"reverse of {REAL_ONE_WAY_EDGE_ID} detours: "
        f"edge={edge_length_m:.1f} m, reverse route={reverse.distance_m:.1f} m"
    )


def test_real_graph_ids_unique_and_stable_on_extract_rebuild(
    tmp_path: Path,
) -> None:
    if not REAL_GRAPH_PATH.is_file():
        pytest.skip("real graph data/graph.npz is not built")
    if not REAL_EXTRACT_PATH.is_file():
        pytest.skip("real extract data/graph.graphml is not saved")
    if importlib.util.find_spec("osmnx") is None:
        pytest.skip("optional graph extra (osmnx) is not installed")

    from scripts.build_graph import build_graph, sha256_file

    graph = RoadGraph.from_file(REAL_GRAPH_PATH)
    metadata = load_graph_metadata(REAL_GRAPH_PATH)
    assert metadata is not None
    assert metadata.attribution == OSM_ATTRIBUTION
    assert metadata.extract_sha256 == sha256_file(REAL_EXTRACT_PATH)
    assert metadata.extract_path == "data/graph.graphml"
    assert metadata.nodes == graph.num_nodes
    assert metadata.directed_edges == graph.num_edges
    assert len(set(graph.edge_ids)) == graph.num_edges

    rebuilt_result = build_graph(
        output_path=tmp_path / "graph.npz",
        extract_path=REAL_EXTRACT_PATH,
        probe_load=False,
    )
    rebuilt = RoadGraph.from_file(rebuilt_result.graph_path)
    assert rebuilt.edge_ids == graph.edge_ids
    assert rebuilt_result.metadata.extract_sha256 == metadata.extract_sha256
    np.testing.assert_array_equal(rebuilt.edge_way_id, graph.edge_way_id)
    np.testing.assert_array_equal(rebuilt.edge_key, graph.edge_key)
    np.testing.assert_array_equal(rebuilt.edge_u_idx, graph.edge_u_idx)
    np.testing.assert_array_equal(rebuilt.edge_v_idx, graph.edge_v_idx)
    np.testing.assert_allclose(rebuilt.edge_length_m, graph.edge_length_m)
    np.testing.assert_allclose(
        rebuilt.edge_travel_time_s, graph.edge_travel_time_s
    )

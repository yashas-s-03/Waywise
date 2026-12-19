"""Shared helpers for graph and router tests (not used by the API runtime)."""

from __future__ import annotations

import random
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING

import networkx as nx

from app.routing.builder import GraphBuilder
from app.routing.graph import RoadGraph

if TYPE_CHECKING:
    from app.routing.router import RouteResult

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "fixture_graph.npz"

FIXTURE_LAT0 = 12.9000
FIXTURE_LON0 = 77.5900
FIXTURE_STEP = 0.001


def load_fixture_graph() -> RoadGraph:
    return RoadGraph.from_file(FIXTURE_PATH)


def fixture_node_id(row: int, col: int) -> int:
    return 1000 + row * 10 + col


def fixture_node_coords(row: int, col: int) -> tuple[float, float]:
    return (FIXTURE_LAT0 + row * FIXTURE_STEP, FIXTURE_LON0 + col * FIXTURE_STEP)


def grid_node_id(row: int, col: int, cols: int) -> int:
    return row * cols + col + 1


def build_random_grid(
    seed: int,
    *,
    rows: int = 5,
    cols: int = 5,
) -> RoadGraph:
    """Deterministic random directed grid for property tests.

    Edges are mostly two-way with random speeds and occasional one-way streets,
    parallel edges, and curved (interior shape point) geometry.
    """
    rng = random.Random(seed)
    builder = GraphBuilder()
    lat0 = 12.9
    lon0 = 77.6
    step = 0.001
    for row in range(rows):
        for col in range(cols):
            builder.add_node(
                grid_node_id(row, col, cols),
                lat0 + row * step,
                lon0 + col * step,
            )

    def coords(row: int, col: int) -> tuple[float, float]:
        return (lat0 + row * step, lon0 + col * step)

    def geometry(
        u_coords: tuple[float, float],
        v_coords: tuple[float, float],
        curved: bool,
    ) -> list[tuple[float, float]]:
        if not curved:
            return [u_coords, v_coords]
        mid = (
            (u_coords[0] + v_coords[0]) / 2 + rng.uniform(-0.0002, 0.0002),
            (u_coords[1] + v_coords[1]) / 2 + rng.uniform(-0.0002, 0.0002),
        )
        return [u_coords, mid, v_coords]

    way_counter = 500_000
    for row in range(rows):
        for col in range(cols):
            neighbours: list[tuple[int, int]] = []
            if col + 1 < cols:
                neighbours.append((row, col + 1))
            if row + 1 < rows:
                neighbours.append((row + 1, col))
            for nrow, ncol in neighbours:
                way_id = way_counter
                way_counter += 1
                u_id = grid_node_id(row, col, cols)
                v_id = grid_node_id(nrow, ncol, cols)
                u_coords = coords(row, col)
                v_coords = coords(nrow, ncol)
                curved = rng.random() < 0.25
                geom_uv = geometry(u_coords, v_coords, curved)
                geom_vu = list(reversed(geom_uv))
                speed = rng.choice([20.0, 30.0, 40.0, 50.0, 60.0])

                roll = rng.random()
                if roll < 0.15:
                    # One-way street; pick a random direction.
                    if rng.random() < 0.5:
                        builder.add_edge(
                            way_id=way_id,
                            u=u_id,
                            v=v_id,
                            key=0,
                            geometry=geom_uv,
                            speed_kph=speed,
                        )
                        base_geometry = geom_uv
                        base_u, base_v = u_id, v_id
                    else:
                        builder.add_edge(
                            way_id=way_id,
                            u=v_id,
                            v=u_id,
                            key=0,
                            geometry=geom_vu,
                            speed_kph=speed,
                        )
                        base_geometry = geom_vu
                        base_u, base_v = v_id, u_id
                    if rng.random() < 0.2:
                        builder.add_edge(
                            way_id=way_id,
                            u=base_u,
                            v=base_v,
                            key=1,
                            geometry=base_geometry,
                            speed_kph=rng.choice([20.0, 30.0, 40.0]),
                        )
                else:
                    builder.add_bidirectional(
                        way_id=way_id,
                        u=u_id,
                        v=v_id,
                        key=0,
                        geometry=geom_uv,
                        speed_kph=speed,
                    )
                    if rng.random() < 0.15:
                        parallel_speed = rng.choice([20.0, 30.0, 40.0])
                        builder.add_bidirectional(
                            way_id=way_id,
                            u=u_id,
                            v=v_id,
                            key=1,
                            geometry=geom_uv,
                            speed_kph=parallel_speed,
                        )
    return builder.build()


def expanded_blocked_indices(
    graph: RoadGraph, blocked_edge_ids: Iterable[str]
) -> set[int]:
    blocked: set[int] = set()
    for edge_id in blocked_edge_ids:
        blocked.add(graph.edge_index(edge_id))
        for reverse_id in graph.reverse_edge_ids(edge_id):
            blocked.add(graph.edge_index(reverse_id))
    return blocked


def build_networkx_graph(
    graph: RoadGraph, blocked_edge_ids: Iterable[str] = ()
) -> nx.DiGraph:
    """Test-only directed graph with minimum parallel travel time per pair."""
    blocked = expanded_blocked_indices(graph, blocked_edge_ids)
    nx_graph = nx.DiGraph()
    for node_id in graph.node_ids:
        nx_graph.add_node(int(node_id))
    for idx in range(graph.num_edges):
        if idx in blocked:
            continue
        u_id, v_id = graph.edge_endpoints(idx)
        weight = float(graph.edge_travel_time_s[idx])
        existing = nx_graph.get_edge_data(u_id, v_id)
        if existing is None or weight < existing["weight"]:
            nx_graph.add_edge(u_id, v_id, weight=weight)
    return nx_graph


def node_chain(
    graph: RoadGraph, start_node_id: int, result: "RouteResult"
) -> list[int]:
    chain = [start_node_id]
    current = start_node_id
    for edge_id in result.edge_ids:
        idx = graph.edge_index(edge_id)
        u_id, v_id = graph.edge_endpoints(idx)
        assert u_id == current, f"edge {edge_id} starts at {u_id}, expected {current}"
        chain.append(v_id)
        current = v_id
    return chain

"""A* routing over the prebuilt directed road graph.

Uses ``heapq`` and an admissible heuristic: great-circle distance to the goal
divided by the maximum edge speed in the graph. Every edge's travel time is at
least ``length / max_speed``, so the heuristic never overestimates the true
remaining cost.

Blocking a road blocks both directed edges of a two-way segment: every id in
``blocked_edge_ids`` is expanded with :meth:`RoadGraph.reverse_edge_ids`.
Unknown blocked edge ids raise :class:`UnknownEdgeError`. If no path exists
the router raises :class:`NoRouteError`; it never substitutes a straight line.
"""

from __future__ import annotations

import heapq
import math
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from app.routing.errors import NoRouteError, RouteTimeoutError
from app.routing.geo import encode_polyline, merge_geometries
from app.routing.graph import RoadGraph

_DEADLINE_CHECK_INTERVAL_POPS = 1024


@dataclass(frozen=True)
class RouteResult:
    polyline: str
    edge_ids: tuple[str, ...]
    distance_m: float
    duration_s: float


@dataclass
class _SearchBudget:
    deadline_at: float | None
    max_expansions: int | None
    pops: int = 0
    pops_since_time_check: int = 0

    def on_pop(self) -> None:
        self.pops += 1
        if self.max_expansions is not None and self.pops > self.max_expansions:
            raise RouteTimeoutError(
                f"Route search exceeded max_expansions={self.max_expansions}"
            )
        if self.deadline_at is not None:
            self.pops_since_time_check += 1
            # Check once on the first pop so an already-expired deadline never
            # starts searching, then cooperatively every ~1024 pops.
            if self.pops_since_time_check == 1:
                self.pops_since_time_check = 0
                if time.monotonic() >= self.deadline_at:
                    raise RouteTimeoutError("Route search exceeded deadline")
            elif self.pops_since_time_check >= _DEADLINE_CHECK_INTERVAL_POPS:
                self.pops_since_time_check = 0
                if time.monotonic() >= self.deadline_at:
                    raise RouteTimeoutError("Route search exceeded deadline")


def route(
    graph: RoadGraph,
    origin: tuple[float, float],
    destination: tuple[float, float],
    via_points: Sequence[tuple[float, float]] = (),
    blocked_edge_ids: Iterable[str] = (),
    deadline_s: float | None = None,
    max_expansions: int | None = None,
) -> RouteResult:
    """Route from ``origin`` through ``via_points`` in order to ``destination``.

    All coordinates are ``(lat, lon)``. Origin, vias, and destination are each
    snapped with :meth:`RoadGraph.snap`. The returned polyline is the merged
    geometry of the traversed edges encoded at precision 6; no straight-line
    connector to the snapped nodes is added.

    ``deadline_s`` is a cooperative wall-clock budget for the whole route call;
    the A* loop checks it every ~1024 heap pops and raises
    :class:`RouteTimeoutError`. ``max_expansions`` caps the total heap pops and
    raises the same typed error when exceeded.
    """
    if deadline_s is not None and (not math.isfinite(deadline_s) or deadline_s < 0):
        raise ValueError("deadline_s must be finite and non-negative")
    if max_expansions is not None and max_expansions < 0:
        raise ValueError("max_expansions must be non-negative")
    deadline_at = (
        time.monotonic() + deadline_s if deadline_s is not None else None
    )
    budget = _SearchBudget(
        deadline_at=deadline_at,
        max_expansions=max_expansions,
    )

    blocked: set[int] = set()
    for edge_id in blocked_edge_ids:
        blocked.add(graph.edge_index(edge_id))
        for reverse_id in graph.reverse_edge_ids(edge_id):
            blocked.add(graph.edge_index(reverse_id))

    origin_snap = graph.snap(*origin)
    destination_snap = graph.snap(*destination)
    via_snaps = [graph.snap(*point) for point in via_points]

    waypoints = [origin_snap.node_id]
    waypoints.extend(snap.node_id for snap in via_snaps)
    waypoints.append(destination_snap.node_id)

    edge_indices: list[int] = []
    for start_id, end_id in zip(waypoints, waypoints[1:], strict=False):
        start_idx = graph.node_index(start_id)
        end_idx = graph.node_index(end_id)
        if start_idx == end_idx:
            continue
        edge_indices.extend(
            _astar(graph, start_idx, end_idx, blocked, budget)
        )

    geometries = [graph.edge_geometry(idx) for idx in edge_indices]
    merged = merge_geometries(geometries)
    polyline = encode_polyline(merged, precision=6)
    distance_m = sum(graph.edge_length(idx) for idx in edge_indices)
    duration_s = sum(graph.edge_travel_time(idx) for idx in edge_indices)
    return RouteResult(
        polyline=polyline,
        edge_ids=tuple(graph.edge_id(idx) for idx in edge_indices),
        distance_m=distance_m,
        duration_s=duration_s,
    )


def _astar(
    graph: RoadGraph,
    start_node: int,
    goal_node: int,
    blocked: set[int],
    budget: _SearchBudget,
) -> list[int]:
    """Return the ordered edge-index path with minimum travel time."""
    if start_node == goal_node:
        return []

    start_f = graph.heuristic_seconds(start_node, goal_node)
    # Heap entries: (f_score, g_score, tie_breaker, node_index)
    open_heap: list[tuple[float, float, int, int]] = [(start_f, 0.0, 0, start_node)]
    g_scores: dict[int, float] = {start_node: 0.0}
    came_via: dict[int, tuple[int, int]] = {}
    closed: set[int] = set()
    counter = 1

    while open_heap:
        budget.on_pop()
        _, g_current, _, node = heapq.heappop(open_heap)
        if node in closed:
            continue
        if g_current > g_scores.get(node, float("inf")):
            continue
        if node == goal_node:
            return _reconstruct_path(came_via, start_node, goal_node)
        closed.add(node)

        for edge_idx in graph.outgoing_edges(node):
            if edge_idx in blocked:
                continue
            next_node = graph.edge_target(edge_idx)
            if next_node in closed:
                continue
            tentative_g = g_current + graph.edge_travel_time(edge_idx)
            if tentative_g < g_scores.get(next_node, float("inf")):
                g_scores[next_node] = tentative_g
                came_via[next_node] = (node, edge_idx)
                f_score = tentative_g + graph.heuristic_seconds(next_node, goal_node)
                heapq.heappush(open_heap, (f_score, tentative_g, counter, next_node))
                counter += 1

    raise NoRouteError(
        f"No route between node indices {start_node} and {goal_node}"
    )


def _reconstruct_path(
    came_via: dict[int, tuple[int, int]], start_node: int, goal_node: int
) -> list[int]:
    edges: list[int] = []
    node = goal_node
    while node != start_node:
        previous, edge_idx = came_via[node]
        edges.append(edge_idx)
        node = previous
    edges.reverse()
    return edges

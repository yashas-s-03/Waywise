"""Async routing execution, concurrency control, and worker backends.

Route search is CPU-bound Python. Per ADR 0004 production deployments execute
it in a process pool with the prebuilt graph loaded once per worker. Tests use
the in-process backend (with the checked-in fixture) and still run every route
and snap off the event loop via a worker thread so event-loop liveness and
concurrency behaviour can be tested deterministically.
"""

from __future__ import annotations

import asyncio
import math
import multiprocessing
import time
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

from app.routing.errors import RouteTimeoutError, UnknownEdgeError
from app.routing.geo import encode_polyline
from app.routing.graph import RoadGraph, SnapResult
from app.routing.router import route

PointKind = Literal["origin", "via", "destination"]


@dataclass(frozen=True)
class RouteTask:
    origin: tuple[float, float]
    destination: tuple[float, float]
    via_points: tuple[tuple[float, float], ...] = ()
    blocked_edge_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class SnapTask:
    lat: float
    lon: float


@dataclass(frozen=True)
class EdgeExpandTask:
    edge_ids: tuple[str, ...]


@dataclass(frozen=True)
class EdgeGeometryTask:
    edge_ids: tuple[str, ...]


@dataclass(frozen=True)
class SnappedPointInfo:
    kind: PointKind
    via_index: int | None
    edge_id: str
    node_id: int
    edge_distance_m: float
    node_distance_m: float


@dataclass(frozen=True)
class RoutePreviewOutcome:
    polyline: str
    edge_ids: tuple[str, ...]
    distance_m: float
    duration_s: float
    snapped_via: tuple[SnappedPointInfo, ...]


@dataclass(frozen=True)
class SnapOutcome:
    edge_id: str
    reverse_edge_ids: tuple[str, ...]
    node_id: int
    edge_distance_m: float
    node_distance_m: float
    edge_polyline: str


def _snapped_point(
    kind: PointKind, via_index: int | None, snap: SnapResult
) -> SnappedPointInfo:
    return SnappedPointInfo(
        kind=kind,
        via_index=via_index,
        edge_id=snap.edge_id,
        node_id=snap.node_id,
        edge_distance_m=snap.edge_distance_m,
        node_distance_m=snap.node_distance_m,
    )


def execute_route_preview(
    graph: RoadGraph, task: RouteTask, deadline_s: float
) -> RoutePreviewOutcome:
    """Run A* and also report where origin, every via, and destination snapped."""
    result = route(
        graph,
        task.origin,
        task.destination,
        via_points=task.via_points,
        blocked_edge_ids=task.blocked_edge_ids,
        deadline_s=deadline_s,
    )
    snapped: list[SnappedPointInfo] = [
        _snapped_point("origin", None, graph.snap(*task.origin))
    ]
    for index, point in enumerate(task.via_points):
        snapped.append(_snapped_point("via", index, graph.snap(*point)))
    snapped.append(
        _snapped_point("destination", None, graph.snap(*task.destination))
    )
    return RoutePreviewOutcome(
        polyline=result.polyline,
        edge_ids=result.edge_ids,
        distance_m=result.distance_m,
        duration_s=result.duration_s,
        snapped_via=tuple(snapped),
    )


def execute_expand_edges(
    graph: RoadGraph, task: EdgeExpandTask
) -> tuple[str, ...]:
    """Validate edge ids and include both directions of each road segment."""
    expanded: list[str] = []
    seen: set[str] = set()
    for edge_id in task.edge_ids:
        graph.edge_index(edge_id)
        for candidate in (edge_id, *graph.reverse_edge_ids(edge_id)):
            if candidate not in seen:
                seen.add(candidate)
                expanded.append(candidate)
    return tuple(expanded)


# Exact cap on unique edge ids whose geometry is resolved in one call. The
# configurable active-closure maximum is 200 and each closure expands to at
# most its forward and reverse directed edges (2 ids), so 400 covers every
# valid set of active closures. Closures whose edges are unknown to the loaded
# graph or fall beyond this cap receive an empty ``edge_polylines`` list.
MAX_EDGE_GEOMETRY_IDS = 400


def execute_edge_polylines(
    graph: RoadGraph, task: EdgeGeometryTask
) -> dict[str, str]:
    """Encode precision-6 geometry for up to ``MAX_EDGE_GEOMETRY_IDS`` edges.

    Unknown or malformed edge ids are skipped rather than raising, so a stale
    closure from a previous graph build cannot break the whole response.
    """
    unique_ids: list[str] = []
    seen: set[str] = set()
    for edge_id in task.edge_ids:
        if edge_id in seen:
            continue
        seen.add(edge_id)
        unique_ids.append(edge_id)
        if len(unique_ids) >= MAX_EDGE_GEOMETRY_IDS:
            break
    polylines: dict[str, str] = {}
    for edge_id in unique_ids:
        try:
            edge_idx = graph.edge_index(edge_id)
        except UnknownEdgeError:
            continue
        polylines[edge_id] = encode_polyline(
            graph.edge_geometry(edge_idx), precision=6
        )
    return polylines


def execute_snap(graph: RoadGraph, task: SnapTask) -> SnapOutcome:
    snap = graph.snap(task.lat, task.lon)
    edge_idx = graph.edge_index(snap.edge_id)
    reverse_edges = graph.reverse_edge_ids(snap.edge_id)
    edge_polyline = encode_polyline(graph.edge_geometry(edge_idx), precision=6)
    return SnapOutcome(
        edge_id=snap.edge_id,
        reverse_edge_ids=reverse_edges,
        node_id=snap.node_id,
        edge_distance_m=snap.edge_distance_m,
        node_distance_m=snap.node_distance_m,
        edge_polyline=edge_polyline,
    )


# ── Process-pool worker state ───────────────────────────────────────────────

_WORKER_GRAPH: RoadGraph | None = None


def initialize_worker(
    graph_path: str, startup_barrier: Any | None = None
) -> None:
    global _WORKER_GRAPH
    if startup_barrier is not None:
        # Hold every worker until all configured workers have actually been
        # spawned, so the startup warmup below loads the graph once in each.
        startup_barrier.wait(timeout=60.0)
    _WORKER_GRAPH = RoadGraph.from_file(graph_path)


def _require_worker_graph() -> RoadGraph:
    if _WORKER_GRAPH is None:
        raise RuntimeError("Routing worker was not initialized")
    return _WORKER_GRAPH


def worker_ready() -> tuple[int, int]:
    graph = _require_worker_graph()
    return graph.num_nodes, graph.num_edges


def worker_route_preview(
    task: RouteTask, deadline_s: float
) -> RoutePreviewOutcome:
    return execute_route_preview(_require_worker_graph(), task, deadline_s)


def worker_snap(task: SnapTask) -> SnapOutcome:
    return execute_snap(_require_worker_graph(), task)


def worker_expand_edges(task: EdgeExpandTask) -> tuple[str, ...]:
    return execute_expand_edges(_require_worker_graph(), task)


def worker_edge_polylines(task: EdgeGeometryTask) -> dict[str, str]:
    return execute_edge_polylines(_require_worker_graph(), task)


# ── Backends ────────────────────────────────────────────────────────────────


class RoutingBackend(Protocol):
    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def route_preview(
        self, task: RouteTask, deadline_s: float
    ) -> RoutePreviewOutcome: ...

    async def snap(self, task: SnapTask) -> SnapOutcome: ...

    async def expand_edges(self, task: EdgeExpandTask) -> tuple[str, ...]: ...

    async def edge_polylines(
        self, task: EdgeGeometryTask
    ) -> dict[str, str]: ...


class InProcessBackend:
    """Test/local backend: load the graph once, execute CPU work in threads."""

    def __init__(self, graph_path: str) -> None:
        self._graph_path = str(graph_path)
        self._graph: RoadGraph | None = None

    async def start(self) -> None:
        self._graph = await asyncio.to_thread(
            RoadGraph.from_file, self._graph_path
        )

    async def stop(self) -> None:
        self._graph = None

    def _require_graph(self) -> RoadGraph:
        if self._graph is None:
            raise RuntimeError("Routing service is not started")
        return self._graph

    async def route_preview(
        self, task: RouteTask, deadline_s: float
    ) -> RoutePreviewOutcome:
        graph = self._require_graph()
        return await asyncio.to_thread(
            execute_route_preview, graph, task, deadline_s
        )

    async def snap(self, task: SnapTask) -> SnapOutcome:
        graph = self._require_graph()
        return await asyncio.to_thread(execute_snap, graph, task)

    async def expand_edges(self, task: EdgeExpandTask) -> tuple[str, ...]:
        graph = self._require_graph()
        return await asyncio.to_thread(execute_expand_edges, graph, task)

    async def edge_polylines(
        self, task: EdgeGeometryTask
    ) -> dict[str, str]:
        graph = self._require_graph()
        return await asyncio.to_thread(execute_edge_polylines, graph, task)


class ProcessPoolBackend:
    """Production backend: process pool with the graph loaded once per worker."""

    def __init__(self, graph_path: str, *, workers: int) -> None:
        if workers < 1:
            raise ValueError("workers must be at least 1")
        self._graph_path = str(Path(graph_path))
        self._workers = workers
        self._pool: ProcessPoolExecutor | None = None

    async def start(self) -> None:
        if self._pool is not None:
            return
        context = multiprocessing.get_context("spawn")
        startup_barrier = context.Barrier(self._workers) if self._workers > 1 else None
        pool = ProcessPoolExecutor(
            max_workers=self._workers,
            mp_context=context,
            initializer=initialize_worker,
            initargs=(self._graph_path, startup_barrier),
        )
        self._pool = pool
        loop = asyncio.get_running_loop()
        try:
            # Warm every worker so the graph is loaded once per worker during
            # application startup rather than on the first user request.
            warmups = [pool.submit(worker_ready) for _ in range(self._workers)]
            await asyncio.gather(
                *(asyncio.wrap_future(future, loop=loop) for future in warmups)
            )
        except BaseException:
            self._pool = None
            pool.shutdown(wait=True, cancel_futures=True)
            raise

    async def stop(self) -> None:
        pool = self._pool
        self._pool = None
        if pool is not None:
            await asyncio.to_thread(
                pool.shutdown, wait=True, cancel_futures=False
            )

    def _require_pool(self) -> ProcessPoolExecutor:
        if self._pool is None:
            raise RuntimeError("Routing service is not started")
        return self._pool

    async def route_preview(
        self, task: RouteTask, deadline_s: float
    ) -> RoutePreviewOutcome:
        pool = self._require_pool()
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            pool, worker_route_preview, task, deadline_s
        )

    async def snap(self, task: SnapTask) -> SnapOutcome:
        pool = self._require_pool()
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(pool, worker_snap, task)

    async def expand_edges(self, task: EdgeExpandTask) -> tuple[str, ...]:
        pool = self._require_pool()
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(pool, worker_expand_edges, task)

    async def edge_polylines(
        self, task: EdgeGeometryTask
    ) -> dict[str, str]:
        pool = self._require_pool()
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(pool, worker_edge_polylines, task)


class RoutingService:
    """Async facade enforcing the global routing concurrency limit."""

    def __init__(self, backend: RoutingBackend, *, max_concurrency: int) -> None:
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be at least 1")
        self._backend = backend
        self.max_concurrency = max_concurrency
        self._semaphore = asyncio.Semaphore(max_concurrency)

    async def start(self) -> None:
        await self._backend.start()

    async def stop(self) -> None:
        await self._backend.stop()

    async def _acquire_slot(self, deadline_s: float) -> float:
        if not math.isfinite(deadline_s) or deadline_s <= 0:
            raise RouteTimeoutError("Route search exceeded deadline")
        started = time.monotonic()
        if self._semaphore.locked():
            try:
                await asyncio.wait_for(
                    self._semaphore.acquire(), timeout=deadline_s
                )
            except TimeoutError as exc:
                raise RouteTimeoutError("Route search exceeded deadline") from exc
        else:
            await self._semaphore.acquire()
        elapsed = time.monotonic() - started
        return max(0.0, deadline_s - elapsed)

    async def route_preview(
        self,
        origin: tuple[float, float],
        destination: tuple[float, float],
        via_points: Sequence[tuple[float, float]] = (),
        blocked_edge_ids: Sequence[str] = (),
        *,
        deadline_s: float,
    ) -> RoutePreviewOutcome:
        task = RouteTask(
            origin=origin,
            destination=destination,
            via_points=tuple(via_points),
            blocked_edge_ids=tuple(blocked_edge_ids),
        )
        remaining = await self._acquire_slot(deadline_s)
        try:
            return await self._backend.route_preview(task, remaining)
        finally:
            self._semaphore.release()

    async def snap(
        self, lat: float, lon: float, *, deadline_s: float
    ) -> SnapOutcome:
        task = SnapTask(lat=lat, lon=lon)
        await self._acquire_slot(deadline_s)
        try:
            return await self._backend.snap(task)
        finally:
            self._semaphore.release()

    async def expand_edges(
        self, edge_ids: Sequence[str], *, deadline_s: float
    ) -> tuple[str, ...]:
        task = EdgeExpandTask(edge_ids=tuple(edge_ids))
        await self._acquire_slot(deadline_s)
        try:
            return await self._backend.expand_edges(task)
        finally:
            self._semaphore.release()

    async def edge_polylines(
        self, edge_ids: Sequence[str], *, deadline_s: float
    ) -> dict[str, str]:
        task = EdgeGeometryTask(edge_ids=tuple(edge_ids))
        await self._acquire_slot(deadline_s)
        try:
            return await self._backend.edge_polylines(task)
        finally:
            self._semaphore.release()


def create_routing_service() -> RoutingService:
    """Build the configured service without importing settings in workers."""
    from app.core.config import settings

    graph_path = str(settings.graph_path)
    backend: RoutingBackend
    if settings.env == "test" or settings.route_execution == "thread":
        backend = InProcessBackend(graph_path)
    else:
        backend = ProcessPoolBackend(
            graph_path, workers=settings.route_workers
        )
    return RoutingService(
        backend, max_concurrency=settings.route_max_concurrency
    )

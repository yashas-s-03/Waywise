"""Manual real-graph router benchmark (not run in CI).

Run from ``apps/api`` after building a graph into the ignored ``data/`` folder:
    .venv/bin/python -m scripts.bench_router
    .venv/bin/python -m scripts.bench_router --graph data/graph.npz \
        --samples-per-bucket 50 --pool-samples 50

The script reports:
- fresh graph load time and RSS in this process;
- random OD route latency p50/p95/max bucketed by straight-line distance
  (0-2 km, 2-5 km, 5-10 km, 10-20 km, 20+ km), with failure/no-route counts;
- p95 for the 5-10 km bucket using the production process pool with 1, 2, and
  4 workers under 4 concurrent requests, including per-worker RSS after load;
- machine details and, only when the combined 0-10 km p95 exceeds ~150 ms,
  one proposed (not implemented) improvement with expected gain and risk.
"""

from __future__ import annotations

import argparse
import asyncio
import gc
import json
import math
import os
import platform
import random
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

from app.routing.errors import NoRouteError, RoutingError
from app.routing.execution import (
    ProcessPoolBackend,
    RoutingService,
)
from app.routing.geo import EARTH_RADIUS_M, haversine_m
from app.routing.graph import RoadGraph
from app.routing.router import route

API_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_GRAPH_PATH = API_ROOT / "data" / "graph.npz"
P95_THRESHOLD_MS = 150.0

BUCKETS: tuple[tuple[str, float, float], ...] = (
    ("0-2 km", 0.0, 2_000.0),
    ("2-5 km", 2_000.0, 5_000.0),
    ("5-10 km", 5_000.0, 10_000.0),
    ("10-20 km", 10_000.0, 20_000.0),
    ("20+ km", 20_000.0, math.inf),
)


def _rss_kb() -> int:
    try:
        with open("/proc/self/status", encoding="utf-8") as status_file:
            for line in status_file:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
    except OSError:
        pass
    return 0


def _child_rss_mb() -> list[float]:
    """RSS in MiB of direct child processes, sorted by PID (Linux /proc)."""
    parent_pid = os.getpid()
    children: list[tuple[int, float]] = []
    proc = Path("/proc")
    try:
        entries = list(proc.iterdir())
    except OSError:
        return []
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            lines = (entry / "status").read_text(encoding="utf-8").splitlines()
            cmdline = (entry / "cmdline").read_bytes().decode(
                "utf-8", errors="ignore"
            )
        except OSError:
            continue
        if "spawn_main" not in cmdline:
            continue
        ppid = -1
        rss_kb = 0
        for line in lines:
            if line.startswith("PPid:"):
                ppid = int(line.split()[1])
            elif line.startswith("VmRSS:"):
                rss_kb = int(line.split()[1])
        if ppid == parent_pid:
            children.append((int(entry.name), rss_kb / 1024.0))
    children.sort(key=lambda item: item[0])
    return [round(rss, 1) for _, rss in children]


def _machine_info() -> dict[str, Any]:
    cpu_model = ""
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as cpuinfo:
            for line in cpuinfo:
                if line.lower().startswith("model name"):
                    cpu_model = line.split(":", 1)[1].strip()
                    break
    except OSError:
        pass
    mem_total_kb = 0
    try:
        with open("/proc/meminfo", encoding="utf-8") as meminfo:
            for line in meminfo:
                if line.startswith("MemTotal:"):
                    mem_total_kb = int(line.split()[1])
                    break
    except OSError:
        pass
    return {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_model": cpu_model or "unknown",
        "logical_cpus": os.cpu_count(),
        "mem_total_mb": round(mem_total_kb / 1024.0, 1),
        "python": platform.python_version(),
        "numpy": np.__version__,
    }


def _percentile(sorted_values: list[float], fraction: float) -> float:
    index = min(
        len(sorted_values) - 1,
        max(0, math.ceil(len(sorted_values) * fraction) - 1),
    )
    return sorted_values[index]


def _latency_stats(latencies_ms: list[float]) -> dict[str, float | None]:
    if not latencies_ms:
        return {"p50_ms": None, "p95_ms": None, "max_ms": None, "mean_ms": None}
    values = sorted(latencies_ms)
    return {
        "p50_ms": round(_percentile(values, 0.50), 3),
        "p95_ms": round(_percentile(values, 0.95), 3),
        "max_ms": round(values[-1], 3),
        "mean_ms": round(sum(values) / len(values), 3),
    }


def _bucket_bounds(name: str) -> tuple[float, float]:
    for bucket_name, lower, upper in BUCKETS:
        if bucket_name == name:
            return lower, upper
    raise ValueError(f"Unknown bucket: {name}")


def _max_bbox_distance_m(graph: RoadGraph) -> float:
    min_lat, min_lon, max_lat, max_lon = graph.bbox
    corners = (
        (min_lat, min_lon, max_lat, max_lon),
        (min_lat, max_lon, max_lat, min_lon),
    )
    return max(haversine_m(*corner) for corner in corners)


def _haversine_vector_m(
    lat_rad: float,
    lon_rad: float,
    node_lat_rad: np.ndarray,
    node_lon_rad: np.ndarray,
) -> np.ndarray:
    """Vectorized great-circle distance from one point to every graph node."""
    delta_lat = node_lat_rad - lat_rad
    delta_lon = node_lon_rad - lon_rad
    a = (
        np.sin(delta_lat / 2.0) ** 2
        + math.cos(lat_rad)
        * np.cos(node_lat_rad)
        * np.sin(delta_lon / 2.0) ** 2
    )
    return 2.0 * EARTH_RADIUS_M * np.arcsin(
        np.minimum(1.0, np.sqrt(a))
    )


def sample_pairs_by_bucket(
    graph: RoadGraph,
    *,
    samples_per_bucket: int,
    max_attempts: int,
    seed: int,
) -> tuple[dict[str, list[tuple[tuple[float, float], tuple[float, float], float]]], dict[str, Any]]:
    """Sample random node-to-node OD pairs conditioned on distance bucket.

    Each attempt picks a random origin node and a uniformly random destination
    among all nodes whose straight-line distance from that origin falls in the
    bucket. This keeps sparse outer buckets (notably ``20+ km`` near a bounding
    box diagonal) populated without massively increasing rejection attempts.
    """
    rng = random.Random(seed)
    node_lat_rad = np.radians(graph.node_lat)
    node_lon_rad = np.radians(graph.node_lon)
    coords = [graph.node_coords(index) for index in range(graph.num_nodes)]
    max_distance = _max_bbox_distance_m(graph)
    buckets: dict[str, list[tuple[tuple[float, float], tuple[float, float], float]]] = {
        name: [] for name, _, _ in BUCKETS
    }
    attempts_by_bucket: dict[str, int] = {}
    for name, lower, upper in BUCKETS:
        if lower > max_distance:
            attempts_by_bucket[name] = 0
            continue
        sampled = buckets[name]
        seen: set[tuple[int, int]] = set()
        attempts = 0
        while len(sampled) < samples_per_bucket and attempts < max_attempts:
            attempts += 1
            u = rng.randrange(graph.num_nodes)
            distances = _haversine_vector_m(
                float(node_lat_rad[u]),
                float(node_lon_rad[u]),
                node_lat_rad,
                node_lon_rad,
            )
            candidates = np.flatnonzero((distances >= lower) & (distances < upper))
            if candidates.size == 0:
                continue
            v = int(candidates[rng.randrange(int(candidates.size))])
            if u == v or (u, v) in seen:
                continue
            seen.add((u, v))
            sampled.append((coords[u], coords[v], float(distances[v])))
        attempts_by_bucket[name] = attempts
    info = {
        "method": (
            "random origin node; uniform random destination node among "
            "nodes in the straight-line distance bucket"
        ),
        "max_bbox_distance_km": round(max_distance / 1000.0, 2),
        "attempts_by_bucket": attempts_by_bucket,
    }
    return buckets, info


def bench_buckets(
    graph: RoadGraph,
    samples_by_bucket: dict[str, list[tuple[tuple[float, float], tuple[float, float], float]]],
    *,
    deadline_s: float,
) -> tuple[dict[str, Any], dict[str, Any]]:
    bucket_results: dict[str, Any] = {}
    latencies_0_10: list[float] = []
    for name, lower, upper in BUCKETS:
        samples = samples_by_bucket.get(name, [])
        latencies: list[float] = []
        no_route = 0
        failures = 0
        error_codes: Counter[str] = Counter()
        for origin, destination, straight_m in samples:
            started = time.perf_counter()
            try:
                route(graph, origin, destination, deadline_s=deadline_s)
            except NoRouteError:
                no_route += 1
            except RoutingError as exc:
                failures += 1
                error_codes[exc.code] += 1
            else:
                latency_ms = (time.perf_counter() - started) * 1000.0
                latencies.append(latency_ms)
                if upper <= 10_000.0:
                    latencies_0_10.append(latency_ms)
        stats: dict[str, Any] = {
            "sample_count": len(samples),
            "routes_ok": len(latencies),
            "no_route": no_route,
            "failures": failures,
            "error_codes": dict(error_codes),
        }
        if samples:
            distances_km = [sample[2] / 1000.0 for sample in samples]
            stats["straight_line_km"] = {
                "min": round(min(distances_km), 3),
                "mean": round(sum(distances_km) / len(distances_km), 3),
                "max": round(max(distances_km), 3),
            }
        stats.update(_latency_stats(latencies))
        bucket_results[name] = stats

    latencies_0_10.sort()
    p95_0_10 = (
        round(_percentile(latencies_0_10, 0.95), 3)
        if latencies_0_10
        else None
    )
    proposal = None
    if p95_0_10 is not None and p95_0_10 > P95_THRESHOLD_MS:
        proposal = {
            "observed_p95_ms": p95_0_10,
            "threshold_ms": P95_THRESHOLD_MS,
            "suggested_improvement": "bidirectional A*",
            "expected_gain": (
                "Typically expands substantially fewer nodes than unidirectional "
                "A* on long routes by meeting in the middle; measure the actual "
                "gain with this script. Not implemented in Stage 2d."
            ),
            "risk": (
                "Requires reverse adjacency and a correct early-termination/meeting "
                "condition for directed graphs, plus careful handling of blocked "
                "edges, via-point legs, and tie-breaking so routes stay optimal."
            ),
        }
    summary = {
        "p95_0_10km_ms": p95_0_10,
        "threshold_ms": P95_THRESHOLD_MS,
        "threshold_exceeded": (
            p95_0_10 is not None and p95_0_10 > P95_THRESHOLD_MS
        ),
        "sample_count_0_10km": len(latencies_0_10),
        "proposal": proposal,
    }
    return bucket_results, summary


async def _run_pool_config(
    graph_path: Path,
    samples: list[tuple[tuple[float, float], tuple[float, float], float]],
    *,
    workers: int,
    concurrency: int,
    deadline_s: float,
) -> dict[str, Any]:
    backend = ProcessPoolBackend(str(graph_path), workers=workers)
    service = RoutingService(backend, max_concurrency=concurrency)
    start_started = time.perf_counter()
    await service.start()
    pool_start_s = time.perf_counter() - start_started
    rss_per_worker = _child_rss_mb()

    latencies: list[float] = []
    no_route = 0
    failures = 0
    error_codes: Counter[str] = Counter()
    sample_iter = iter(samples)

    async def lane() -> None:
        nonlocal no_route, failures
        while True:
            try:
                origin, destination, _straight_m = next(sample_iter)
            except StopIteration:
                return
            started = time.perf_counter()
            try:
                await service.route_preview(
                    origin, destination, deadline_s=deadline_s
                )
            except NoRouteError:
                no_route += 1
            except RoutingError as exc:
                failures += 1
                error_codes[exc.code] += 1
            else:
                latencies.append((time.perf_counter() - started) * 1000.0)

    try:
        await asyncio.gather(
            *(lane() for _ in range(max(1, concurrency)))
        )
    finally:
        await service.stop()

    result: dict[str, Any] = {
        "workers": workers,
        "concurrency": concurrency,
        "samples": len(samples),
        "routes_ok": len(latencies),
        "no_route": no_route,
        "failures": failures,
        "error_codes": dict(error_codes),
        "pool_start_s": round(pool_start_s, 3),
        "worker_count_observed": len(rss_per_worker),
        "rss_per_worker_mb": rss_per_worker,
        "rss_mean_mb": (
            round(sum(rss_per_worker) / len(rss_per_worker), 1)
            if rss_per_worker
            else None
        ),
        "rss_max_mb": max(rss_per_worker) if rss_per_worker else None,
    }
    result.update(_latency_stats(latencies))
    return result


async def bench_process_pool(
    graph_path: Path,
    samples: list[tuple[tuple[float, float], tuple[float, float], float]],
    *,
    workers_list: list[int],
    concurrency: int,
    deadline_s: float,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for workers in workers_list:
        print(
            f"Running 5-10 km process-pool benchmark: workers={workers}, "
            f"concurrency={concurrency}, samples={len(samples)}",
            file=sys.stderr,
            flush=True,
        )
        result = await _run_pool_config(
            graph_path,
            samples,
            workers=workers,
            concurrency=concurrency,
            deadline_s=deadline_s,
        )
        results.append(result)
        gc.collect()
    return results


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--graph",
        default=str(DEFAULT_GRAPH_PATH),
        help=f"prebuilt .npz graph path (default: {DEFAULT_GRAPH_PATH})",
    )
    parser.add_argument(
        "--samples-per-bucket",
        type=int,
        default=50,
        help="random OD pairs per straight-line distance bucket (default: 50)",
    )
    parser.add_argument(
        "--max-sampling-attempts",
        type=int,
        default=200_000,
        help="rejection-sampling attempts cap per bucket (default: 200000)",
    )
    parser.add_argument(
        "--pool-samples",
        type=int,
        default=50,
        help="5-10 km requests per process-pool worker configuration (default: 50)",
    )
    parser.add_argument(
        "--workers",
        type=int,
        nargs="+",
        default=[1, 2, 4],
        help="process-pool worker counts to benchmark (default: 1 2 4)",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=4,
        help="concurrent route requests during process-pool runs (default: 4)",
    )
    parser.add_argument(
        "--deadline-s",
        type=float,
        default=5.0,
        help="per-route deadline in seconds (default: 5.0)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=20261221,
        help="random seed for OD pair sampling (default: 20261221)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.samples_per_bucket < 0 or args.pool_samples < 0:
        parser.error("sample counts must be non-negative")
    if args.max_sampling_attempts <= 0:
        parser.error("--max-sampling-attempts must be positive")
    if any(workers < 1 for workers in args.workers):
        parser.error("worker counts must be positive")
    if args.concurrency < 1:
        parser.error("--concurrency must be positive")

    graph_path = Path(args.graph)
    if not graph_path.is_absolute():
        graph_path = API_ROOT / graph_path
    if not graph_path.is_file():
        print(f"Graph file not found: {graph_path}", file=sys.stderr)
        return 2

    rss_before_kb = _rss_kb()
    load_started = time.perf_counter()
    graph = RoadGraph.from_file(graph_path)
    load_s = time.perf_counter() - load_started
    rss_after_kb = _rss_kb()
    num_nodes = graph.num_nodes
    num_edges = graph.num_edges

    print(
        f"Loaded {num_nodes} nodes / {num_edges} directed edges "
        f"in {load_s:.3f} s; sampling OD pairs...",
        file=sys.stderr,
        flush=True,
    )
    samples_by_bucket, sampling_info = sample_pairs_by_bucket(
        graph,
        samples_per_bucket=args.samples_per_bucket,
        max_attempts=args.max_sampling_attempts,
        seed=args.seed,
    )
    print("Running random-pair bucket benchmark...", file=sys.stderr, flush=True)
    bucket_results, summary = bench_buckets(
        graph, samples_by_bucket, deadline_s=args.deadline_s
    )
    pool_samples = samples_by_bucket["5-10 km"][: args.pool_samples]

    # Release the parent graph before spawning pool workers so each worker's
    # RSS is clean and the host holds only the worker copies during pool runs.
    del graph
    gc.collect()

    pool_results = asyncio.run(
        bench_process_pool(
            graph_path,
            pool_samples,
            workers_list=list(args.workers),
            concurrency=args.concurrency,
            deadline_s=args.deadline_s,
        )
    )
    pool_p95 = {str(result["workers"]): result.get("p95_ms") for result in pool_results}

    report: dict[str, Any] = {
        "graph_path": str(graph_path),
        "nodes": num_nodes,
        "directed_edges": num_edges,
        "load_s": round(load_s, 4),
        "rss_before_load_mb": round(rss_before_kb / 1024.0, 1),
        "rss_after_load_mb": round(rss_after_kb / 1024.0, 1),
        "rss_delta_mb": round((rss_after_kb - rss_before_kb) / 1024.0, 1),
        "deadline_s": args.deadline_s,
        "seed": args.seed,
        "samples_per_bucket_requested": args.samples_per_bucket,
        "sampling": sampling_info,
        "buckets": bucket_results,
        "p95_0_10km_ms": summary["p95_0_10km_ms"],
        "threshold_ms": summary["threshold_ms"],
        "threshold_exceeded": summary["threshold_exceeded"],
        "improvement_proposal": summary["proposal"],
        "process_pool_5_10km": {
            "p95_ms_by_workers": pool_p95,
            "runs": pool_results,
        },
        "machine": _machine_info(),
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

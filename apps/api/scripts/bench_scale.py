"""Manual scale benchmark for synthetic road grids (not run in CI).

Examples (run from ``apps/api``):
    .venv/bin/python -m scripts.bench_scale all --rows 300 --cols 300 \
        --graph /tmp/opencode/bench_300x300.npz --routes 50
    .venv/bin/python -m scripts.bench_scale all --rows 600 --cols 600 \
        --graph /tmp/opencode/bench_600x600.npz --routes 50

Modes:
- ``generate``: build a deterministic synthetic grid with ``GraphBuilder``
  and save it as a compressed ``.npz``.
- ``bench``: load the saved graph in a fresh process, measure load time/RSS,
  then route random OD pairs and report latency percentiles.
- ``all``: run ``generate`` and ``bench`` as separate subprocesses so load RSS
  is not inflated by graph-building allocations.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import random
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

from app.routing.builder import GraphBuilder
from app.routing.errors import RoutingError
from app.routing.graph import RoadGraph
from app.routing.router import route

SPEEDS_KPH = (20.0, 30.0, 40.0, 50.0, 60.0)


def _rss_kb() -> int:
    try:
        with open("/proc/self/status", encoding="utf-8") as status_file:
            for line in status_file:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
    except OSError:
        pass
    return 0


def _machine_info() -> dict[str, Any]:
    cpu_model = platform.processor() or ""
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
        "cpu_model": cpu_model,
        "logical_cpus": os.cpu_count(),
        "mem_total_mb": round(mem_total_kb / 1024.0, 1),
        "python": platform.python_version(),
        "numpy": np.__version__,
    }


def _speed_for(row: int, col: int, axis: int, seed: int) -> float:
    index = (row * 3 + col * 5 + axis * 2 + seed) % len(SPEEDS_KPH)
    return SPEEDS_KPH[index]


def _is_one_way(row: int, col: int, axis: int, seed: int) -> bool:
    return ((row * 17 + col * 31 + axis * 7 + seed) % 20) < 3


def _one_way_forward(row: int, col: int, axis: int, seed: int) -> bool:
    return ((row + col + axis + seed) & 1) == 0


def build_synthetic_grid(
    rows: int, cols: int, *, seed: int = 1
) -> tuple[GraphBuilder, dict[str, int]]:
    builder = GraphBuilder()
    lat0 = 12.9
    lon0 = 77.59
    step = 0.001

    def node_id(row: int, col: int) -> int:
        return row * cols + col + 1

    def coords(row: int, col: int) -> tuple[float, float]:
        return (lat0 + row * step, lon0 + col * step)

    for row in range(rows):
        for col in range(cols):
            lat, lon = coords(row, col)
            builder.add_node(node_id(row, col), lat, lon)

    way_id = 1_000_000
    one_way_edges = 0
    bidirectional_edges = 0

    for row in range(rows):
        for col in range(cols):
            neighbors: list[tuple[int, int, int]] = []
            if col + 1 < cols:
                neighbors.append((row, col + 1, 0))
            if row + 1 < rows:
                neighbors.append((row + 1, col, 1))
            for nrow, ncol, axis in neighbors:
                u = node_id(row, col)
                v = node_id(nrow, ncol)
                u_coords = coords(row, col)
                v_coords = coords(nrow, ncol)
                geometry = [u_coords, v_coords]
                speed = _speed_for(row, col, axis, seed)
                if _is_one_way(row, col, axis, seed):
                    if _one_way_forward(row, col, axis, seed):
                        builder.add_edge(
                            way_id=way_id,
                            u=u,
                            v=v,
                            key=0,
                            geometry=geometry,
                            speed_kph=speed,
                        )
                    else:
                        builder.add_edge(
                            way_id=way_id,
                            u=v,
                            v=u,
                            key=0,
                            geometry=list(reversed(geometry)),
                            speed_kph=speed,
                        )
                    one_way_edges += 1
                else:
                    builder.add_bidirectional(
                        way_id=way_id,
                        u=u,
                        v=v,
                        key=0,
                        geometry=geometry,
                        speed_kph=speed,
                    )
                    bidirectional_edges += 1
                way_id += 1

    stats = {
        "rows": rows,
        "cols": cols,
        "nodes": rows * cols,
        "way_segments": way_id - 1_000_000,
        "one_way_segments": one_way_edges,
        "bidirectional_segments": bidirectional_edges,
        "directed_edges": builder.edge_count,
    }
    return builder, stats


def generate_graph(
    rows: int, cols: int, graph_path: Path, *, seed: int
) -> dict[str, Any]:
    start = time.perf_counter()
    builder, stats = build_synthetic_grid(rows, cols, seed=seed)
    build_s = time.perf_counter() - start
    arrays = builder.to_arrays()
    del builder
    save_start = time.perf_counter()
    graph_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(graph_path, **arrays)
    save_s = time.perf_counter() - save_start
    stats.update(
        {
            "mode": "generate",
            "graph_path": str(graph_path),
            "build_s": round(build_s, 3),
            "save_s": round(save_s, 3),
            "file_mb": round(graph_path.stat().st_size / (1024 * 1024), 2),
            "peak_rss_mb": round(_rss_kb() / 1024.0, 1),
        }
    )
    return stats


def _percentile(sorted_values: list[float], fraction: float) -> float:
    index = min(len(sorted_values) - 1, max(0, math.ceil(len(sorted_values) * fraction) - 1))
    return sorted_values[index]


def bench_graph(graph_path: Path, *, routes: int, seed: int) -> dict[str, Any]:
    rss_before_kb = _rss_kb()
    load_start = time.perf_counter()
    graph = RoadGraph.from_file(graph_path)
    load_s = time.perf_counter() - load_start
    rss_after_kb = _rss_kb()

    rng = random.Random(seed)
    latencies_ms: list[float] = []
    failures = 0
    total_distance_m = 0.0
    for _ in range(routes):
        origin_idx = rng.randrange(graph.num_nodes)
        destination_idx = rng.randrange(graph.num_nodes)
        origin = graph.node_coords(origin_idx)
        destination = graph.node_coords(destination_idx)
        start = time.perf_counter()
        try:
            result = route(graph, origin, destination)
        except RoutingError:
            failures += 1
            continue
        latencies_ms.append((time.perf_counter() - start) * 1000.0)
        total_distance_m += result.distance_m

    latencies_ms.sort()
    result_stats: dict[str, Any] = {
        "mode": "bench",
        "graph_path": str(graph_path),
        "nodes": graph.num_nodes,
        "edges": graph.num_edges,
        "load_s": round(load_s, 4),
        "rss_before_mb": round(rss_before_kb / 1024.0, 1),
        "rss_after_load_mb": round(rss_after_kb / 1024.0, 1),
        "load_rss_delta_mb": round((rss_after_kb - rss_before_kb) / 1024.0, 1),
        "routes_requested": routes,
        "routes_ok": len(latencies_ms),
        "routes_failed": failures,
        "route_avg_distance_m": round(
            total_distance_m / len(latencies_ms), 1
        )
        if latencies_ms
        else 0.0,
    }
    if latencies_ms:
        result_stats.update(
            {
                "route_mean_ms": round(statistics.fmean(latencies_ms), 3),
                "route_p50_ms": round(_percentile(latencies_ms, 0.50), 3),
                "route_p95_ms": round(_percentile(latencies_ms, 0.95), 3),
                "route_max_ms": round(latencies_ms[-1], 3),
            }
        )
    return result_stats


def _run_mode(args: argparse.Namespace, mode: str) -> int:
    graph_path = Path(args.graph)
    if mode == "generate":
        stats = generate_graph(
            args.rows, args.cols, graph_path, seed=args.graph_seed
        )
    elif mode == "bench":
        stats = bench_graph(graph_path, routes=args.routes, seed=args.route_seed)
    else:
        raise ValueError(mode)
    stats["machine"] = _machine_info()
    print(json.dumps(stats, indent=2, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode",
        choices=("generate", "bench", "all"),
        help="generate graph, benchmark existing graph, or both in subprocesses",
    )
    parser.add_argument("--rows", type=int, default=300)
    parser.add_argument("--cols", type=int, default=300)
    parser.add_argument("--graph", required=True)
    parser.add_argument("--routes", type=int, default=50)
    parser.add_argument("--graph-seed", type=int, default=1)
    parser.add_argument("--route-seed", type=int, default=20261219)
    args = parser.parse_args(argv)

    if args.mode == "all":
        for child_mode in ("generate", "bench"):
            child = [
                sys.executable,
                "-m",
                "scripts.bench_scale",
                child_mode,
                "--rows",
                str(args.rows),
                "--cols",
                str(args.cols),
                "--graph",
                args.graph,
                "--routes",
                str(args.routes),
                "--graph-seed",
                str(args.graph_seed),
                "--route-seed",
                str(args.route_seed),
            ]
            completed = subprocess.run(child, check=False)
            if completed.returncode != 0:
                return completed.returncode
        return 0
    return _run_mode(args, args.mode)


if __name__ == "__main__":
    raise SystemExit(main())

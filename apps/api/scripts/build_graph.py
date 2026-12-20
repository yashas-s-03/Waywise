"""Build a real road graph from OpenStreetMap via OSMnx (optional graph extra).

Run from ``apps/api`` after installing the optional dependency group:
    .venv/bin/pip install -e ".[graph]"
    .venv/bin/python -m scripts.build_graph

By default this downloads the drivable network for a central Bangalore bounding
box sized to stay below ~120k saved nodes. It writes a compressed graph
``data/graph.npz`` (format version 1, loaded by the API with numpy only), a
``data/graph.meta.json`` sidecar with provenance/attribution, and keeps the
downloaded OSMnx GraphML extract at ``data/graph.graphml``.

Other examples:
    .venv/bin/python -m scripts.build_graph --place "Bangalore, Karnataka, India"
    .venv/bin/python -m scripts.build_graph --bbox 12.91 77.54 13.03 77.69
    .venv/bin/python -m scripts.build_graph --extract data/graph.graphml

``--bbox`` order is ``min_lat min_lon max_lat max_lon``. Network access only
happens without ``--extract``; rebuilding from an existing GraphML extract is
offline and deterministic for the same extract bytes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.routing.builder import GraphBuilder
from app.routing.geo import haversine_m
from app.routing.graph import RoadGraph
from app.routing.metadata import (
    OSM_ATTRIBUTION,
    GraphBuildMetadata,
    write_graph_metadata,
)
from app.routing.speeds import HIGHWAY_SPEED_KPH

API_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = API_ROOT / "data" / "graph.npz"
# (min_lat, min_lon, max_lat, max_lon). Sized from a measured OSMnx download
# to stay under ~120k nodes after simplification and the SCC filter.
DEFAULT_BBOX = (12.91, 77.54, 13.03, 77.69)
DEFAULT_NETWORK_TYPE = "drive"
DEFAULT_CACHE_DIR = API_ROOT / "data" / "osm-cache"


@dataclass(frozen=True)
class BuildResult:
    graph_path: Path
    metadata: GraphBuildMetadata
    metadata_path: Path


def _load_osmnx() -> Any:
    try:
        import osmnx as ox
    except ImportError as exc:  # pragma: no cover - requires optional extra
        raise SystemExit(
            "OSMnx is required to build graphs. Install the optional graph "
            'dependencies from apps/api with: .venv/bin/pip install -e ".[graph]"'
        ) from exc
    return ox


def parse_bbox(values: list[float] | tuple[float, ...]) -> tuple[float, float, float, float]:
    if len(values) != 4:
        raise ValueError("bbox needs four values: min_lat min_lon max_lat max_lon")
    min_lat, min_lon, max_lat, max_lon = (float(v) for v in values)
    if not all(math.isfinite(v) for v in (min_lat, min_lon, max_lat, max_lon)):
        raise ValueError("bbox values must be finite")
    if not (-90.0 <= min_lat < max_lat <= 90.0):
        raise ValueError("bbox latitudes must satisfy -90 <= min_lat < max_lat <= 90")
    if not (-180.0 <= min_lon < max_lon <= 180.0):
        raise ValueError("bbox longitudes must satisfy -180 <= min_lon < max_lon <= 180")
    return min_lat, min_lon, max_lat, max_lon


def _display_path(path: Path) -> str:
    resolved = path.resolve()
    try:
        return str(resolved.relative_to(API_ROOT))
    except ValueError:
        return str(resolved)


def resolve_extract_path(extract_path: str | Path) -> Path:
    candidate = Path(extract_path)
    if not candidate.is_absolute():
        candidate = API_ROOT / candidate
    return candidate


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download_graph(
    *,
    ox: Any,
    place: str | None,
    bbox: tuple[float, float, float, float] | None,
    extract_path: Path,
    cache_dir: Path,
) -> Any:
    cache_dir.mkdir(parents=True, exist_ok=True)
    ox.settings.use_cache = True
    ox.settings.cache_folder = str(cache_dir)
    if place is not None:
        graph = ox.graph_from_place(
            place,
            network_type=DEFAULT_NETWORK_TYPE,
            simplify=True,
            retain_all=False,
        )
    else:
        assert bbox is not None
        min_lat, min_lon, max_lat, max_lon = bbox
        # OSMnx bbox order is (left, bottom, right, top) = lon/lat bounds.
        graph = ox.graph_from_bbox(
            bbox=(min_lon, min_lat, max_lon, max_lat),
            network_type=DEFAULT_NETWORK_TYPE,
            simplify=True,
            retain_all=False,
        )
    extract_path.parent.mkdir(parents=True, exist_ok=True)
    ox.save_graphml(graph, extract_path)
    return graph


def _load_extract(*, ox: Any, extract_path: Path) -> Any:
    if not extract_path.is_file():
        raise FileNotFoundError(f"GraphML extract not found: {extract_path}")
    return ox.load_graphml(extract_path)


def _node_coords(graph: Any, node: Any) -> tuple[float, float]:
    attrs = graph.nodes[node]
    if "y" in attrs and "x" in attrs:
        return float(attrs["y"]), float(attrs["x"])
    if "lat" in attrs and "lon" in attrs:
        return float(attrs["lat"]), float(attrs["lon"])
    raise ValueError(f"Node {node!r} has no lat/lon coordinates")


def _way_id(osmid: object) -> int:
    if isinstance(osmid, (list, tuple)):
        ids = [int(value) for value in osmid]
        if not ids:
            raise ValueError("Edge has an empty osmid list")
        # Simplified OSMnx edges can span multiple OSM ways; record the
        # smallest way id deterministically. Parallel edges remain distinct by
        # their OSMnx edge key in the edge id.
        return min(ids)
    if osmid is None:
        raise ValueError("Edge is missing its osmid tag")
    return int(osmid)


def _edge_geometry(
    graph: Any,
    u_coords: tuple[float, float],
    v_coords: tuple[float, float],
    data: dict[str, Any],
) -> list[tuple[float, float]]:
    geometry = data.get("geometry")
    points: list[tuple[float, float]]
    if geometry is not None:
        # Shapely LineString coordinates are (x=lon, y=lat).
        points = [(float(lat), float(lon)) for lon, lat in geometry.coords]
    else:
        points = [u_coords, v_coords]

    # Drop consecutive duplicate shape points but keep at least the endpoints.
    deduped: list[tuple[float, float]] = []
    for point in points:
        if not deduped or deduped[-1] != point:
            deduped.append(point)
    points = deduped
    if len(points) < 2:
        points = [u_coords, v_coords]

    if u_coords != v_coords:
        forward_cost = haversine_m(*u_coords, *points[0]) + haversine_m(
            *v_coords, *points[-1]
        )
        backward_cost = haversine_m(*u_coords, *points[-1]) + haversine_m(
            *v_coords, *points[0]
        )
        if backward_cost < forward_cost:
            points.reverse()
    return points


def build_builder_from_osmnx(
    graph: Any,
    *,
    nodes_dropped: int | None = None,
    edges_dropped: int | None = None,
) -> tuple[GraphBuilder, dict[str, int]]:
    """Convert an OSMnx ``MultiDiGraph`` to a ``GraphBuilder``."""
    builder = GraphBuilder()
    for node in graph.nodes:
        lat, lon = _node_coords(graph, node)
        builder.add_node(int(node), lat, lon)

    for u, v, key, data in graph.edges(keys=True, data=True):
        u_id = int(u)
        v_id = int(v)
        way_id = _way_id(data.get("osmid"))
        u_coords = _node_coords(graph, u)
        v_coords = _node_coords(graph, v)
        points = _edge_geometry(graph, u_coords, v_coords, data)
        try:
            builder.add_edge(
                way_id=way_id,
                u=u_id,
                v=v_id,
                key=int(key),
                geometry=points,
                highway=data.get("highway"),
                maxspeed=data.get("maxspeed"),
            )
        except ValueError as exc:
            raise ValueError(
                f"Failed adding OSM edge {way_id}:{u_id}:{v_id}:{key}: {exc}"
            ) from exc

    stats = {
        "nodes": builder.node_count,
        "directed_edges": builder.edge_count,
        "nodes_dropped": int(nodes_dropped or 0),
        "edges_dropped": int(edges_dropped or 0),
    }
    return builder, stats


def _one_way_stats(graph: RoadGraph) -> tuple[int, float, float]:
    directed = graph.num_edges
    one_way_edges = sum(
        1 for edge_id in graph.edge_ids if not graph.reverse_edge_ids(edge_id)
    )
    one_way_share = one_way_edges / directed if directed else 0.0
    two_way_edges = directed - one_way_edges
    segments = one_way_edges + two_way_edges / 2.0
    segment_share = one_way_edges / segments if segments else 0.0
    return one_way_edges, one_way_share, segment_share


def filter_largest_strong_component(graph: Any, *, ox: Any) -> tuple[Any, int, int]:
    before_nodes = graph.number_of_nodes()
    before_edges = graph.number_of_edges()
    filtered = ox.truncate.largest_component(graph, strongly=True)
    nodes_dropped = before_nodes - filtered.number_of_nodes()
    edges_dropped = before_edges - filtered.number_of_edges()
    return filtered, int(nodes_dropped), int(edges_dropped)


def probe_fresh_load(graph_path: str | Path) -> dict[str, float]:
    """Load the saved graph in a fresh process and report load time/RSS."""
    code = (
        "import json, sys, time\n"
        "from app.routing.graph import RoadGraph\n"
        "def rss_kb():\n"
        "    try:\n"
        "        with open('/proc/self/status', encoding='utf-8') as f:\n"
        "            for line in f:\n"
        "                if line.startswith('VmRSS:'):\n"
        "                    return int(line.split()[1])\n"
        "    except OSError:\n"
        "        pass\n"
        "    return 0\n"
        "before = rss_kb()\n"
        "start = time.perf_counter()\n"
        "graph = RoadGraph.from_file(sys.argv[1])\n"
        "load_s = time.perf_counter() - start\n"
        "after = rss_kb()\n"
        "print(json.dumps({\n"
        "    'load_time_s': load_s,\n"
        "    'rss_before_mb': before / 1024.0,\n"
        "    'rss_after_load_mb': after / 1024.0,\n"
        "    'rss_delta_mb': (after - before) / 1024.0,\n"
        "    'nodes': graph.num_nodes,\n"
        "    'directed_edges': graph.num_edges,\n"
        "}))\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code, str(Path(graph_path).resolve())],
        cwd=str(API_ROOT),
        check=True,
        capture_output=True,
        text=True,
    )
    result = json.loads(completed.stdout.strip().splitlines()[-1])
    return {key: float(value) for key, value in result.items()}


def build_graph(
    *,
    output_path: str | Path = DEFAULT_OUTPUT,
    bbox: tuple[float, float, float, float] | None = None,
    place: str | None = None,
    extract_path: str | Path | None = None,
    extract_output: str | Path | None = None,
    cache_dir: str | Path = DEFAULT_CACHE_DIR,
    probe_load: bool = True,
) -> BuildResult:
    if bbox is not None and place is not None:
        raise ValueError("Specify either bbox or place, not both")
    if extract_path is not None and (bbox is not None or place is not None):
        raise ValueError("extract is mutually exclusive with bbox/place")

    output = Path(output_path)
    if not output.is_absolute():
        output = API_ROOT / output
    ox = _load_osmnx()

    if extract_path is not None:
        source_extract = resolve_extract_path(extract_path)
        graph = _load_extract(ox=ox, extract_path=source_extract)
        request_kind = "extract"
        request_value: str | list[float] = _display_path(source_extract)
        source = (
            f"OpenStreetMap via OSMnx {ox.__version__} "
            f"(cached GraphML extract, network_type={DEFAULT_NETWORK_TYPE})"
        )
    else:
        if place is not None:
            request_kind = "place"
            request_value = place
        else:
            selected_bbox = parse_bbox(bbox if bbox is not None else DEFAULT_BBOX)
            bbox = selected_bbox
            request_kind = "bbox"
            request_value = list(selected_bbox)
        source_extract = (
            Path(extract_output)
            if extract_output is not None
            else output.with_suffix(".graphml")
        )
        if not source_extract.is_absolute():
            source_extract = API_ROOT / source_extract
        graph = _download_graph(
            ox=ox,
            place=place,
            bbox=bbox,
            extract_path=source_extract,
            cache_dir=Path(cache_dir),
        )
        source = (
            f"OpenStreetMap via OSMnx {ox.__version__} "
            f"(Overpass API, network_type={DEFAULT_NETWORK_TYPE})"
        )

    extract_sha = sha256_file(source_extract)
    filtered, nodes_dropped, edges_dropped = filter_largest_strong_component(
        graph, ox=ox
    )
    builder, _ = build_builder_from_osmnx(
        filtered,
        nodes_dropped=nodes_dropped,
        edges_dropped=edges_dropped,
    )
    builder.save(output)
    road_graph = builder.build()
    one_way_edges, one_way_share, one_way_segment_share = _one_way_stats(road_graph)

    load_measurement: dict[str, float] = {}
    if probe_load:
        load_measurement = probe_fresh_load(output)

    built_at = (
        datetime.now(UTC)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )
    metadata = GraphBuildMetadata(
        format_version=1,
        built_at=built_at,
        source=source,
        attribution=OSM_ATTRIBUTION,
        bbox=list(road_graph.bbox),
        nodes=road_graph.num_nodes,
        directed_edges=road_graph.num_edges,
        one_way_share=one_way_share,
        one_way_segment_share=one_way_segment_share,
        one_way_directed_edges=one_way_edges,
        edges_dropped_by_component_filter=edges_dropped,
        nodes_dropped_by_component_filter=nodes_dropped,
        extract_path=_display_path(source_extract),
        extract_sha256=extract_sha,
        request_kind=request_kind,
        request_value=request_value,
        load_time_s=load_measurement.get("load_time_s"),
        rss_after_load_mb=load_measurement.get("rss_after_load_mb"),
        rss_delta_mb=load_measurement.get("rss_delta_mb"),
        file_size_bytes=output.stat().st_size,
    )
    metadata_path = write_graph_metadata(output, metadata)
    return BuildResult(
        graph_path=output,
        metadata=metadata,
        metadata_path=metadata_path,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--place",
        help="place name geocoded by OSMnx (e.g. 'Bangalore, Karnataka, India')",
    )
    source.add_argument(
        "--bbox",
        nargs=4,
        type=float,
        metavar=("MIN_LAT", "MIN_LON", "MAX_LAT", "MAX_LON"),
        help=(
            "download this bounding box instead of the default central "
            f"Bangalore bbox {DEFAULT_BBOX}"
        ),
    )
    source.add_argument(
        "--extract",
        help="existing OSMnx GraphML extract to rebuild from offline (no network)",
    )
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT),
        help=f"output .npz path (default: {_display_path(DEFAULT_OUTPUT)})",
    )
    parser.add_argument(
        "--extract-output",
        help="where to save a newly downloaded GraphML extract "
        "(default: <output>.graphml)",
    )
    parser.add_argument(
        "--cache-dir",
        default=str(DEFAULT_CACHE_DIR),
        help="OSMnx Overpass response cache directory (default: data/osm-cache)",
    )
    return parser


def _print_report(result: BuildResult) -> None:
    meta = result.metadata
    size_mb = (meta.file_size_bytes or 0) / (1024 * 1024)
    print(f"Built graph: {result.graph_path}")
    print(f"  nodes: {meta.nodes}")
    print(f"  directed edges: {meta.directed_edges}")
    print(
        f"  one-way share: {meta.one_way_share:.4%} of directed edges "
        f"({meta.one_way_directed_edges} without a same-way reverse edge)"
    )
    if meta.one_way_segment_share is not None:
        print(f"  one-way share: {meta.one_way_segment_share:.4%} of road segments")
    print(
        f"  strongly-connected filter dropped: "
        f"{meta.nodes_dropped_by_component_filter} nodes, "
        f"{meta.edges_dropped_by_component_filter} directed edges"
    )
    print(f"  file size: {meta.file_size_bytes} bytes ({size_mb:.2f} MiB)")
    if meta.load_time_s is not None:
        print(
            f"  fresh worker-equivalent process load: {meta.load_time_s:.3f} s, "
            f"RSS per worker after load: {meta.rss_after_load_mb:.1f} MiB "
            f"(delta {meta.rss_delta_mb:+.1f} MiB)"
        )
    print(f"  extract: {meta.extract_path} sha256={meta.extract_sha256}")
    print(f"  bbox: {meta.bbox}")
    print(f"  attribution: {meta.attribution}")
    print(f"  metadata: {result.metadata_path}")
    print(
        "  highway speed defaults (km/h): "
        + ", ".join(
            f"{name}={speed:g}" for name, speed in sorted(HIGHWAY_SPEED_KPH.items())
        )
    )


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        result = build_graph(
            output_path=args.output,
            bbox=parse_bbox(args.bbox) if args.bbox is not None else None,
            place=args.place,
            extract_path=args.extract,
            extract_output=args.extract_output,
            cache_dir=args.cache_dir,
        )
    except (ValueError, FileNotFoundError) as exc:
        parser.error(str(exc))
    _print_report(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

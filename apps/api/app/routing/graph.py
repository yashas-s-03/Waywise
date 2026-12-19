"""Compact prebuilt road graph, uniform-grid spatial index, and snapping.

Format (``.npz``, version 1, loaded with ``allow_pickle=False``):

- scalar metadata: ``format_version``, ``max_speed_mps``
- nodes: ``node_ids``, ``node_lat``, ``node_lon``
- edges: ``edge_way_id``, ``edge_key``, ``edge_u_idx``, ``edge_v_idx``,
  ``edge_length_m``, ``edge_travel_time_s``, ``edge_speed_kph``
- geometry: ``geom_offsets`` (E+1), ``geom_lat``, ``geom_lon``
- ``bbox``: ``[min_lat, min_lon, max_lat, max_lon]``

Edge ids are derived as ``"{way_id}:{u_node_id}:{v_node_id}:{key}"`` and are
not stored as strings, keeping the file compact. Parallel edges between the
same nodes are distinguished by ``key``. One-way streets simply have no
reverse edge.
"""

from __future__ import annotations

import math
import zipfile
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.routing.errors import GraphFormatError, SnapError, UnknownEdgeError
from app.routing.geo import EARTH_RADIUS_M, haversine_m

FORMAT_VERSION = 1
DEFAULT_MAX_SNAP_DISTANCE_M = 150.0
_GRID_CELL_SIZE_M = 200.0
_DEG_LAT_M = EARTH_RADIUS_M * math.pi / 180.0
_DEFAULT_MAX_SPEED_MPS = 100.0 / 3.6

ARRAY_KEYS = (
    "format_version",
    "max_speed_mps",
    "node_ids",
    "node_lat",
    "node_lon",
    "edge_way_id",
    "edge_key",
    "edge_u_idx",
    "edge_v_idx",
    "edge_length_m",
    "edge_travel_time_s",
    "edge_speed_kph",
    "geom_offsets",
    "geom_lat",
    "geom_lon",
    "bbox",
)


@dataclass(frozen=True)
class SnapResult:
    edge_id: str
    node_id: int
    edge_distance_m: float
    node_distance_m: float


class RoadGraph:
    """Directed road graph with a uniform-grid spatial index."""

    def __init__(self, arrays: Mapping[str, np.ndarray]) -> None:
        missing = [key for key in ARRAY_KEYS if key not in arrays]
        if missing:
            raise GraphFormatError(f"Graph file is missing arrays: {', '.join(missing)}")
        if int(np.asarray(arrays["format_version"]).item()) != FORMAT_VERSION:
            raise GraphFormatError(
                f"Unsupported graph format version {int(np.asarray(arrays['format_version']).item())}"
            )

        self.node_ids = np.asarray(arrays["node_ids"], dtype=np.int64)
        self.node_lat = np.asarray(arrays["node_lat"], dtype=np.float64)
        self.node_lon = np.asarray(arrays["node_lon"], dtype=np.float64)
        self.edge_way_id = np.asarray(arrays["edge_way_id"], dtype=np.int64)
        self.edge_key = np.asarray(arrays["edge_key"], dtype=np.int32)
        self.edge_u_idx = np.asarray(arrays["edge_u_idx"], dtype=np.int32)
        self.edge_v_idx = np.asarray(arrays["edge_v_idx"], dtype=np.int32)
        self.edge_length_m = np.asarray(arrays["edge_length_m"], dtype=np.float64)
        self.edge_travel_time_s = np.asarray(
            arrays["edge_travel_time_s"], dtype=np.float64
        )
        self.edge_speed_kph = np.asarray(arrays["edge_speed_kph"], dtype=np.float64)
        self.geom_offsets = np.asarray(arrays["geom_offsets"], dtype=np.int64)
        self.geom_lat = np.asarray(arrays["geom_lat"], dtype=np.float64)
        self.geom_lon = np.asarray(arrays["geom_lon"], dtype=np.float64)
        self.bbox_array = np.asarray(arrays["bbox"], dtype=np.float64)
        self.max_speed_mps = float(np.asarray(arrays["max_speed_mps"]).item())

        self._validate()

        # Hot-loop lookup structures: convert once at load so A* never indexes
        # NumPy arrays element by element (or creates NumPy scalars per pop).
        self._node_lat_py: tuple[float, ...] = tuple(self.node_lat.tolist())
        self._node_lon_py: tuple[float, ...] = tuple(self.node_lon.tolist())
        self._edge_target_py: tuple[int, ...] = tuple(self.edge_v_idx.tolist())
        self._edge_travel_time_py: tuple[float, ...] = tuple(
            self.edge_travel_time_s.tolist()
        )
        self._edge_length_py: tuple[float, ...] = tuple(
            self.edge_length_m.tolist()
        )

        self._node_lookup: dict[int, int] = {
            int(nid): idx for idx, nid in enumerate(self.node_ids)
        }
        self._edge_lookup: dict[tuple[int, int, int, int], int] = {}
        self._edge_ids: list[str] = []
        for idx in range(self.num_edges):
            way = int(self.edge_way_id[idx])
            u = int(self.node_ids[self.edge_u_idx[idx]])
            v = int(self.node_ids[self.edge_v_idx[idx]])
            key = int(self.edge_key[idx])
            self._edge_lookup[(way, u, v, key)] = idx
            self._edge_ids.append(f"{way}:{u}:{v}:{key}")
        if len(self._edge_lookup) != self.num_edges:
            raise GraphFormatError("Duplicate edge id detected")

        # CSR-style adjacency converted once to Python tuples for the hot loop:
        # outer tuple indexed by node index, inner tuple of outgoing edge
        # indices in stable order.
        order = np.argsort(self.edge_u_idx, kind="stable")
        ordered_edges = tuple(order.tolist())
        counts = np.bincount(self.edge_u_idx, minlength=self.num_nodes)
        offsets = np.zeros(self.num_nodes + 1, dtype=np.int64)
        np.cumsum(counts, out=offsets[1:])
        offset_values = tuple(offsets.tolist())
        self._outgoing: tuple[tuple[int, ...], ...] = tuple(
            ordered_edges[offset_values[node] : offset_values[node + 1]]
            for node in range(self.num_nodes)
        )

        self._build_grid_index()

    # ── Loading / saving ────────────────────────────────────────────────

    @classmethod
    def from_file(cls, path: str | Path) -> RoadGraph:
        graph_path = Path(path)
        if not graph_path.is_file():
            raise GraphFormatError(f"Graph file not found: {graph_path}")
        try:
            with np.load(graph_path, allow_pickle=False) as data:
                arrays = {key: data[key] for key in data.files}
        except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile) as exc:
            raise GraphFormatError(f"Could not read graph file {graph_path}: {exc}") from exc
        return cls(arrays)

    def to_npz_dict(self) -> dict[str, np.ndarray]:
        return {
            "format_version": np.array(FORMAT_VERSION, dtype=np.int32),
            "max_speed_mps": np.array(self.max_speed_mps, dtype=np.float64),
            "node_ids": self.node_ids,
            "node_lat": self.node_lat,
            "node_lon": self.node_lon,
            "edge_way_id": self.edge_way_id,
            "edge_key": self.edge_key,
            "edge_u_idx": self.edge_u_idx,
            "edge_v_idx": self.edge_v_idx,
            "edge_length_m": self.edge_length_m,
            "edge_travel_time_s": self.edge_travel_time_s,
            "edge_speed_kph": self.edge_speed_kph,
            "geom_offsets": self.geom_offsets,
            "geom_lat": self.geom_lat,
            "geom_lon": self.geom_lon,
            "bbox": self.bbox_array,
        }

    # ── Basic properties ────────────────────────────────────────────────

    @property
    def num_nodes(self) -> int:
        return int(self.node_ids.shape[0])

    @property
    def num_edges(self) -> int:
        return int(self.edge_way_id.shape[0])

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        """``(min_lat, min_lon, max_lat, max_lon)``."""
        return (
            float(self.bbox_array[0]),
            float(self.bbox_array[1]),
            float(self.bbox_array[2]),
            float(self.bbox_array[3]),
        )

    @property
    def edge_ids(self) -> tuple[str, ...]:
        return tuple(self._edge_ids)

    def edge_id(self, edge_index: int) -> str:
        if not 0 <= edge_index < self.num_edges:
            raise UnknownEdgeError(f"Edge index out of range: {edge_index}")
        return self._edge_ids[edge_index]

    def edge_index(self, edge_id: str) -> int:
        way, u, v, key = _parse_edge_id(edge_id)
        idx = self._edge_lookup.get((way, u, v, key))
        if idx is None:
            raise UnknownEdgeError(f"Unknown edge id: {edge_id}")
        return idx

    def reverse_edge_ids(self, edge_id: str) -> tuple[str, ...]:
        """Return the opposite-direction edge id for the same road segment.

        The reverse edge exists only for two-way streets and shares the same
        way id and ``key``. Returns an empty tuple for one-way edges. Raises
        :class:`UnknownEdgeError` if ``edge_id`` itself is not in the graph.
        """
        way, u, v, key = _parse_edge_id(edge_id)
        if (way, u, v, key) not in self._edge_lookup:
            raise UnknownEdgeError(f"Unknown edge id: {edge_id}")
        reverse_idx = self._edge_lookup.get((way, v, u, key))
        if reverse_idx is None or reverse_idx == self._edge_lookup[(way, u, v, key)]:
            return ()
        return (self._edge_ids[reverse_idx],)

    def node_index(self, node_id: int) -> int:
        idx = self._node_lookup.get(int(node_id))
        if idx is None:
            raise UnknownEdgeError(f"Unknown node id: {node_id}")
        return idx

    def node_coords(self, node_index: int) -> tuple[float, float]:
        return self._node_lat_py[node_index], self._node_lon_py[node_index]

    def edge_endpoints(self, edge_index: int) -> tuple[int, int]:
        """Return ``(u_node_id, v_node_id)`` for an edge."""
        return (
            int(self.node_ids[self.edge_u_idx[edge_index]]),
            int(self.node_ids[self.edge_v_idx[edge_index]]),
        )

    def edge_geometry(self, edge_index: int) -> list[tuple[float, float]]:
        """Return the oriented geometry ``(lat, lon)`` points from u to v."""
        start = int(self.geom_offsets[edge_index])
        end = int(self.geom_offsets[edge_index + 1])
        return [
            (float(self.geom_lat[i]), float(self.geom_lon[i]))
            for i in range(start, end)
        ]

    def geometry_slice(self, edge_index: int) -> tuple[np.ndarray, np.ndarray]:
        start = int(self.geom_offsets[edge_index])
        end = int(self.geom_offsets[edge_index + 1])
        return self.geom_lat[start:end], self.geom_lon[start:end]

    def outgoing_edges(self, node_index: int) -> tuple[int, ...]:
        return self._outgoing[node_index]

    def edge_target(self, edge_index: int) -> int:
        return self._edge_target_py[edge_index]

    def edge_travel_time(self, edge_index: int) -> float:
        return self._edge_travel_time_py[edge_index]

    def edge_length(self, edge_index: int) -> float:
        return self._edge_length_py[edge_index]

    def heuristic_seconds(self, from_node: int, to_node: int) -> float:
        """Admissible A* lower bound: great-circle distance / max speed."""
        lat1, lon1 = self.node_coords(from_node)
        lat2, lon2 = self.node_coords(to_node)
        return haversine_m(lat1, lon1, lat2, lon2) / self.max_speed_mps

    # ── Spatial index and snapping ──────────────────────────────────────

    def _build_grid_index(self) -> None:
        min_lat, min_lon, max_lat, max_lon = self.bbox
        max_abs_lat = max(abs(min_lat), abs(max_lat))
        cos_min = max(math.cos(math.radians(max_abs_lat)), 0.01)
        self._grid_lat_deg = _GRID_CELL_SIZE_M / _DEG_LAT_M
        self._grid_lon_deg = _GRID_CELL_SIZE_M / (_DEG_LAT_M * cos_min)
        self._grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        for edge_idx in range(self.num_edges):
            start = int(self.geom_offsets[edge_idx])
            end = int(self.geom_offsets[edge_idx + 1])
            # Only consecutive points belonging to the same edge are segments;
            # geometry arrays are concatenated per edge, so never cross a
            # boundary between edges.
            for segment_start in range(start, end - 1):
                lat1 = float(self.geom_lat[segment_start])
                lat2 = float(self.geom_lat[segment_start + 1])
                lon1 = float(self.geom_lon[segment_start])
                lon2 = float(self.geom_lon[segment_start + 1])
                ix0 = int(math.floor((min(lat1, lat2) - min_lat) / self._grid_lat_deg))
                ix1 = int(math.floor((max(lat1, lat2) - min_lat) / self._grid_lat_deg))
                iy0 = int(math.floor((min(lon1, lon2) - min_lon) / self._grid_lon_deg))
                iy1 = int(math.floor((max(lon1, lon2) - min_lon) / self._grid_lon_deg))
                for ix in range(ix0, ix1 + 1):
                    for iy in range(iy0, iy1 + 1):
                        self._grid[(ix, iy)].append(segment_start)

    def snap(
        self,
        lat: float,
        lon: float,
        max_distance_m: float = DEFAULT_MAX_SNAP_DISTANCE_M,
    ) -> SnapResult:
        """Snap a point to the nearest edge, then to that edge's nearest node.

        Raises :class:`SnapError` with code ``outside_bbox`` for points outside
        the graph bounds and ``off_road`` when no edge lies within
        ``max_distance_m``. Snapping to an edge endpoint can be up to one block
        of positional error by design.
        """
        if not (math.isfinite(lat) and math.isfinite(lon)):
            raise SnapError("Coordinates must be finite", code="invalid_coordinate")
        if max_distance_m <= 0:
            raise SnapError("max_distance_m must be positive")
        min_lat, min_lon, max_lat, max_lon = self.bbox
        if not (min_lat <= lat <= max_lat and min_lon <= lon <= max_lon):
            raise SnapError(
                f"Point ({lat}, {lon}) is outside graph bounds "
                f"[{min_lat}, {min_lon}, {max_lat}, {max_lon}]",
                code="outside_bbox",
            )

        cos_lat = max(math.cos(math.radians(lat)), 0.01)
        dlat = max_distance_m / _DEG_LAT_M
        dlon = max_distance_m / (_DEG_LAT_M * cos_lat)
        ix0 = int(math.floor((lat - dlat - min_lat) / self._grid_lat_deg))
        ix1 = int(math.floor((lat + dlat - min_lat) / self._grid_lat_deg))
        iy0 = int(math.floor((lon - dlon - min_lon) / self._grid_lon_deg))
        iy1 = int(math.floor((lon + dlon - min_lon) / self._grid_lon_deg))

        best_dist = float("inf")
        best_edge_idx: int | None = None
        seen_segments: set[int] = set()
        for ix in range(ix0, ix1 + 1):
            for iy in range(iy0, iy1 + 1):
                for segment_start in self._grid.get((ix, iy), ()):
                    if segment_start in seen_segments:
                        continue
                    seen_segments.add(segment_start)
                    edge_idx = self._edge_for_segment(segment_start)
                    dist = _point_to_segment_m(
                        lat,
                        lon,
                        float(self.geom_lat[segment_start]),
                        float(self.geom_lon[segment_start]),
                        float(self.geom_lat[segment_start + 1]),
                        float(self.geom_lon[segment_start + 1]),
                    )
                    if dist < best_dist:
                        best_dist = dist
                        best_edge_idx = edge_idx

        if best_edge_idx is None or best_dist > max_distance_m:
            raise SnapError(
                f"No road within {max_distance_m:.1f} m of ({lat}, {lon})",
                code="off_road",
            )

        u_idx = int(self.edge_u_idx[best_edge_idx])
        v_idx = int(self.edge_v_idx[best_edge_idx])
        u_lat, u_lon = self.node_coords(u_idx)
        v_lat, v_lon = self.node_coords(v_idx)
        u_dist = haversine_m(lat, lon, u_lat, u_lon)
        v_dist = haversine_m(lat, lon, v_lat, v_lon)
        if u_dist <= v_dist:
            chosen_idx, node_dist = u_idx, u_dist
        else:
            chosen_idx, node_dist = v_idx, v_dist
        return SnapResult(
            edge_id=self._edge_ids[best_edge_idx],
            node_id=int(self.node_ids[chosen_idx]),
            edge_distance_m=best_dist,
            node_distance_m=node_dist,
        )

    def _edge_for_segment(self, segment_start: int) -> int:
        # geom_offsets is sorted; binary search for the edge whose geometry
        # range contains this segment start.
        edge_idx = int(np.searchsorted(self.geom_offsets, segment_start, side="right")) - 1
        return max(0, edge_idx)

    # ── Validation ──────────────────────────────────────────────────────

    def _validate(self) -> None:
        n = self.num_nodes
        e = self.num_edges
        if n == 0:
            raise GraphFormatError("Graph has no nodes")
        if e == 0:
            raise GraphFormatError("Graph has no edges")
        if self.node_lat.shape != (n,) or self.node_lon.shape != (n,):
            raise GraphFormatError("Node arrays have inconsistent shapes")
        for name, arr in (
            ("edge_way_id", self.edge_way_id),
            ("edge_key", self.edge_key),
            ("edge_u_idx", self.edge_u_idx),
            ("edge_v_idx", self.edge_v_idx),
            ("edge_length_m", self.edge_length_m),
            ("edge_travel_time_s", self.edge_travel_time_s),
            ("edge_speed_kph", self.edge_speed_kph),
        ):
            if arr.shape != (e,):
                raise GraphFormatError(f"{name} has shape {arr.shape}, expected {(e,)}")
        if self.geom_offsets.shape != (e + 1,):
            raise GraphFormatError("geom_offsets must have length num_edges + 1")
        if int(self.geom_offsets[0]) != 0:
            raise GraphFormatError("geom_offsets must start at 0")
        if int(self.geom_offsets[-1]) != self.geom_lat.shape[0]:
            raise GraphFormatError("geom_offsets do not match geometry length")
        if self.geom_lon.shape != self.geom_lat.shape:
            raise GraphFormatError("geom_lat and geom_lon shapes differ")
        if np.any(np.diff(self.geom_offsets) < 2):
            raise GraphFormatError("Every edge geometry needs at least two points")
        if np.any(self.edge_u_idx < 0) or np.any(self.edge_u_idx >= n):
            raise GraphFormatError("edge_u_idx out of range")
        if np.any(self.edge_v_idx < 0) or np.any(self.edge_v_idx >= n):
            raise GraphFormatError("edge_v_idx out of range")
        if np.any(self.edge_length_m <= 0) or np.any(self.edge_travel_time_s <= 0):
            raise GraphFormatError("Edge lengths and travel times must be positive")
        if np.any(self.edge_speed_kph <= 0):
            raise GraphFormatError("Edge speeds must be positive")
        for arr in (
            self.node_lat,
            self.node_lon,
            self.geom_lat,
            self.geom_lon,
            self.edge_length_m,
            self.edge_travel_time_s,
        ):
            if not np.all(np.isfinite(arr)):
                raise GraphFormatError("Graph arrays contain non-finite values")
        if self.bbox_array.shape != (4,):
            raise GraphFormatError("bbox must have four elements")
        if self.max_speed_mps <= 0:
            raise GraphFormatError("max_speed_mps must be positive")


def _parse_edge_id(edge_id: str) -> tuple[int, int, int, int]:
    parts = edge_id.split(":")
    if len(parts) != 4:
        raise UnknownEdgeError(f"Malformed edge id: {edge_id}")
    try:
        return int(parts[0]), int(parts[1]), int(parts[2]), int(parts[3])
    except ValueError as exc:
        raise UnknownEdgeError(f"Malformed edge id: {edge_id}") from exc


def _point_to_segment_m(
    qlat: float,
    qlon: float,
    alat: float,
    alon: float,
    blat: float,
    blon: float,
) -> float:
    """Distance from a point to a segment using a local equirectangular frame."""
    cos_q = max(math.cos(math.radians(qlat)), 1e-6)
    ax = math.radians(alon - qlon) * cos_q * EARTH_RADIUS_M
    ay = math.radians(alat - qlat) * EARTH_RADIUS_M
    bx = math.radians(blon - qlon) * cos_q * EARTH_RADIUS_M
    by = math.radians(blat - qlat) * EARTH_RADIUS_M
    dx = bx - ax
    dy = by - ay
    seg_len2 = dx * dx + dy * dy
    if seg_len2 <= 0.0:
        return math.hypot(ax, ay)
    t = -(ax * dx + ay * dy) / seg_len2
    t = min(1.0, max(0.0, t))
    cx = ax + t * dx
    cy = ay + t * dy
    return math.hypot(cx, cy)


def geometry_length_m(points: Sequence[tuple[float, float]]) -> float:
    total = 0.0
    for i in range(len(points) - 1):
        total += haversine_m(points[i][0], points[i][1], points[i + 1][0], points[i + 1][1])
    return total


def default_max_speed_mps() -> float:
    return _DEFAULT_MAX_SPEED_MPS


__all__ = [
    "DEFAULT_MAX_SNAP_DISTANCE_M",
    "FORMAT_VERSION",
    "RoadGraph",
    "SnapResult",
    "geometry_length_m",
]

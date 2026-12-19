"""Build prebuilt graph files from nodes and directed edges.

Only numpy and the standard library are used here; OSMnx lives in
``scripts/build_graph.py``. The checked-in fixture generator and synthetic
test graphs also use this builder.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

from app.routing.errors import GraphFormatError
from app.routing.geo import haversine_m
from app.routing.graph import FORMAT_VERSION, RoadGraph, geometry_length_m
from app.routing.speeds import speed_kph_for


class GraphBuilder:
    def __init__(self) -> None:
        self._nodes: dict[int, tuple[float, float]] = {}
        self._edges: list[tuple[int, int, int, int, int, list[tuple[float, float]], float, float, float]] = []
        self._edge_keys: set[tuple[int, int, int, int]] = set()

    def add_node(self, node_id: int, lat: float, lon: float) -> None:
        if node_id in self._nodes:
            raise ValueError(f"Duplicate node id: {node_id}")
        self._nodes[node_id] = (float(lat), float(lon))

    def add_edge(
        self,
        *,
        way_id: int,
        u: int,
        v: int,
        key: int,
        geometry: Sequence[tuple[float, float]],
        highway: str | None = None,
        maxspeed: object = None,
        speed_kph: float | None = None,
    ) -> str:
        """Add a directed edge. Geometry is ``(lat, lon)`` oriented from u to v.

        The first and last geometry points are snapped exactly to the node
        coordinates so adjacent edge geometries join without gaps. Length and
        travel time are derived from the geometry and speed.
        """
        if u not in self._nodes:
            raise ValueError(f"Unknown u node: {u}")
        if v not in self._nodes:
            raise ValueError(f"Unknown v node: {v}")
        dedup_key = (way_id, u, v, key)
        if dedup_key in self._edge_keys:
            raise ValueError(f"Duplicate edge id component: {dedup_key}")
        points = [(float(lat), float(lon)) for lat, lon in geometry]
        if len(points) < 2:
            raise ValueError("Edge geometry needs at least two points")
        points[0] = self._nodes[u]
        points[-1] = self._nodes[v]
        length_m = geometry_length_m(points)
        if length_m <= 0:
            raise ValueError(f"Edge {dedup_key} has zero length")
        resolved_speed = (
            float(speed_kph)
            if speed_kph is not None
            else speed_kph_for(highway, maxspeed)
        )
        if resolved_speed <= 0:
            raise ValueError("speed_kph must be positive")
        travel_time_s = length_m / (resolved_speed / 3.6)
        self._edge_keys.add(dedup_key)
        self._edges.append(
            (
                way_id,
                key,
                u,
                v,
                len(points),
                points,
                length_m,
                travel_time_s,
                resolved_speed,
            )
        )
        return f"{way_id}:{u}:{v}:{key}"

    def add_bidirectional(
        self,
        *,
        way_id: int,
        u: int,
        v: int,
        key: int,
        geometry: Sequence[tuple[float, float]],
        highway: str | None = None,
        maxspeed: object = None,
        speed_kph: float | None = None,
    ) -> tuple[str, str]:
        forward = self.add_edge(
            way_id=way_id,
            u=u,
            v=v,
            key=key,
            geometry=geometry,
            highway=highway,
            maxspeed=maxspeed,
            speed_kph=speed_kph,
        )
        backward = self.add_edge(
            way_id=way_id,
            u=v,
            v=u,
            key=key,
            geometry=list(reversed(geometry)),
            highway=highway,
            maxspeed=maxspeed,
            speed_kph=speed_kph,
        )
        return forward, backward

    @property
    def node_count(self) -> int:
        return len(self._nodes)

    @property
    def edge_count(self) -> int:
        return len(self._edges)

    def to_arrays(self) -> dict[str, np.ndarray]:
        if not self._nodes or not self._edges:
            raise GraphFormatError("Cannot build a graph without nodes and edges")
        sorted_ids = sorted(self._nodes)
        node_index = {node_id: idx for idx, node_id in enumerate(sorted_ids)}
        node_ids = np.array(sorted_ids, dtype=np.int64)
        node_lat = np.array([self._nodes[nid][0] for nid in sorted_ids], dtype=np.float64)
        node_lon = np.array([self._nodes[nid][1] for nid in sorted_ids], dtype=np.float64)

        edge_way_id = np.empty(len(self._edges), dtype=np.int64)
        edge_key = np.empty(len(self._edges), dtype=np.int32)
        edge_u_idx = np.empty(len(self._edges), dtype=np.int32)
        edge_v_idx = np.empty(len(self._edges), dtype=np.int32)
        edge_length_m = np.empty(len(self._edges), dtype=np.float64)
        edge_travel_time_s = np.empty(len(self._edges), dtype=np.float64)
        edge_speed_kph = np.empty(len(self._edges), dtype=np.float64)

        geom_offsets = np.zeros(len(self._edges) + 1, dtype=np.int64)
        geom_lat_list: list[float] = []
        geom_lon_list: list[float] = []
        min_lat = float(node_lat.min())
        max_lat = float(node_lat.max())
        min_lon = float(node_lon.min())
        max_lon = float(node_lon.max())

        for i, edge in enumerate(self._edges):
            (
                way_id,
                key,
                u,
                v,
                _point_count,
                points,
                length_m,
                travel_time_s,
                resolved_speed,
            ) = edge
            edge_way_id[i] = way_id
            edge_key[i] = key
            edge_u_idx[i] = node_index[u]
            edge_v_idx[i] = node_index[v]
            edge_length_m[i] = length_m
            edge_travel_time_s[i] = travel_time_s
            edge_speed_kph[i] = resolved_speed
            geom_offsets[i] = len(geom_lat_list)
            for lat, lon in points:
                geom_lat_list.append(lat)
                geom_lon_list.append(lon)
                min_lat = min(min_lat, lat)
                max_lat = max(max_lat, lat)
                min_lon = min(min_lon, lon)
                max_lon = max(max_lon, lon)
        geom_offsets[-1] = len(geom_lat_list)

        return {
            "format_version": np.array(FORMAT_VERSION, dtype=np.int32),
            "max_speed_mps": np.array(float(edge_speed_kph.max()) / 3.6, dtype=np.float64),
            "node_ids": node_ids,
            "node_lat": node_lat,
            "node_lon": node_lon,
            "edge_way_id": edge_way_id,
            "edge_key": edge_key,
            "edge_u_idx": edge_u_idx,
            "edge_v_idx": edge_v_idx,
            "edge_length_m": edge_length_m,
            "edge_travel_time_s": edge_travel_time_s,
            "edge_speed_kph": edge_speed_kph,
            "geom_offsets": geom_offsets,
            "geom_lat": np.array(geom_lat_list, dtype=np.float64),
            "geom_lon": np.array(geom_lon_list, dtype=np.float64),
            "bbox": np.array([min_lat, min_lon, max_lat, max_lon], dtype=np.float64),
        }

    def build(self) -> RoadGraph:
        return RoadGraph(self.to_arrays())

    def save(self, path: str | Path) -> Path:
        output = Path(path)
        output.parent.mkdir(parents=True, exist_ok=True)
        graph = self.build()
        arrays: dict[str, Any] = graph.to_npz_dict()
        np.savez_compressed(output, **arrays)
        return output

    def edge_length_between(self, u: int, v: int) -> float:
        lat1, lon1 = self._nodes[u]
        lat2, lon2 = self._nodes[v]
        return haversine_m(lat1, lon1, lat2, lon2)

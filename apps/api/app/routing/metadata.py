"""Sidecar metadata written next to a prebuilt graph file.

The graph ``.npz`` stays array-only (format version 1, ``allow_pickle=False``).
Build provenance, attribution, source bbox, and benchmark facts live in a
small JSON file beside it (``graph.npz`` -> ``graph.meta.json``).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

OSM_ATTRIBUTION = "© OpenStreetMap contributors, ODbL"


class GraphBuildMetadata(BaseModel):
    model_config = ConfigDict(extra="ignore")

    format_version: int = 1
    built_at: str
    source: str
    attribution: str = OSM_ATTRIBUTION
    # [min_lat, min_lon, max_lat, max_lon] of the saved graph arrays.
    bbox: list[float] = Field(min_length=4, max_length=4)
    nodes: int = Field(ge=1)
    directed_edges: int = Field(ge=1)
    one_way_share: float = Field(ge=0.0, le=1.0)
    one_way_segment_share: float | None = Field(default=None, ge=0.0, le=1.0)
    one_way_directed_edges: int | None = Field(default=None, ge=0)
    edges_dropped_by_component_filter: int | None = Field(default=None, ge=0)
    nodes_dropped_by_component_filter: int | None = Field(default=None, ge=0)
    extract_path: str | None = None
    extract_sha256: str | None = None
    request_kind: Literal["place", "bbox", "extract", "fixture", "unknown"] | None = None
    request_value: str | list[float] | None = None
    load_time_s: float | None = Field(default=None, ge=0.0)
    rss_after_load_mb: float | None = Field(default=None, ge=0.0)
    rss_delta_mb: float | None = None
    file_size_bytes: int | None = Field(default=None, gt=0)


def metadata_path_for(graph_path: str | Path) -> Path:
    """Return the sidecar metadata path for a graph file."""
    return Path(graph_path).with_suffix(".meta.json")


def write_graph_metadata(
    graph_path: str | Path, metadata: GraphBuildMetadata
) -> Path:
    target = metadata_path_for(graph_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = metadata.model_dump(mode="json")
    target.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return target


def load_graph_metadata(graph_path: str | Path) -> GraphBuildMetadata | None:
    source = metadata_path_for(graph_path)
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    try:
        return GraphBuildMetadata.model_validate(raw)
    except ValidationError:
        return None

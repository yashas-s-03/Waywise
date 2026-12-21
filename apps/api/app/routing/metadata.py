"""Sidecar metadata written next to a prebuilt graph file.

The graph ``.npz`` stays array-only (format version 1, ``allow_pickle=False``).
Build provenance, attribution, source bbox, and benchmark facts live in a
small JSON file beside it (``graph.npz`` -> ``graph.meta.json``).
"""

from __future__ import annotations

import hashlib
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


class GraphLimits(BaseModel):
    """Public numeric limits exposed by ``GET /graph/info``."""

    model_config = ConfigDict(extra="forbid")

    route_max_via_points: int = Field(ge=0)
    route_max_blocked_edges: int = Field(ge=0)
    proposal_note_max_length: int = Field(ge=1)


class GraphInfoResponse(GraphBuildMetadata):
    """Metadata response plus runtime-configured public limits."""

    limits: GraphLimits


def file_sha256(path: str | Path) -> str:
    """Return the SHA-256 hex digest of a file, read in bounded chunks."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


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


def load_graph_sha(graph_path: str | Path) -> str:
    """Resolve the graph provenance SHA held in memory at app startup.

    Prefer the source extract SHA recorded in ``graph.meta.json`` (the real
    roadmap graph). Synthetic/custom graphs may omit an extract; in that case
    hash the prebuilt ``.npz`` itself so every proposal still records the
    exact graph it was computed on.
    """
    metadata = load_graph_metadata(graph_path)
    if metadata is not None and metadata.extract_sha256:
        return metadata.extract_sha256
    return file_sha256(graph_path)

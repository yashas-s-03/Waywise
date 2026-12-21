"""Graph metadata sidecar, fixture metadata, and ``GET /graph/info`` tests."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import create_app
from app.route_control.schemas import PROPOSAL_NOTE_MAX_LENGTH
from app.routing.metadata import (
    OSM_ATTRIBUTION,
    GraphBuildMetadata,
    file_sha256,
    load_graph_metadata,
    load_graph_sha,
    metadata_path_for,
    write_graph_metadata,
)
from tests.routing_helpers import FIXTURE_PATH, load_fixture_graph


def _sample_metadata() -> GraphBuildMetadata:
    return GraphBuildMetadata(
        format_version=1,
        built_at="2026-12-21T00:00:00Z",
        source="OpenStreetMap via OSMnx test",
        attribution=OSM_ATTRIBUTION,
        bbox=[12.91, 77.54, 13.03, 77.69],
        nodes=10,
        directed_edges=20,
        one_way_share=0.2,
        one_way_segment_share=0.25,
        one_way_directed_edges=4,
        edges_dropped_by_component_filter=3,
        nodes_dropped_by_component_filter=1,
        extract_path="data/graph.graphml",
        extract_sha256="a" * 64,
        request_kind="bbox",
        request_value=[12.91, 77.54, 13.03, 77.69],
        load_time_s=0.5,
        rss_after_load_mb=120.0,
        rss_delta_mb=90.0,
        file_size_bytes=12345,
    )


def test_fixture_metadata_matches_fixture_graph(client) -> None:
    graph = load_fixture_graph()
    response = client.get("/graph/info")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["format_version"] == 1
    assert data["built_at"].endswith("Z")
    assert data["source"].startswith("synthetic 8x8 fixture grid")
    assert data["attribution"] == "synthetic fixture grid; no OpenStreetMap data"
    assert data["bbox"] == pytest.approx(list(graph.bbox))
    assert data["nodes"] == graph.num_nodes == 65
    assert data["directed_edges"] == graph.num_edges == 227
    assert data["one_way_directed_edges"] == 1
    assert data["one_way_share"] == pytest.approx(1 / 227)
    assert data["request_kind"] == "fixture"
    assert data["file_size_bytes"] == FIXTURE_PATH.stat().st_size
    assert set(data["limits"]) == {
        "route_max_via_points",
        "route_max_blocked_edges",
        "proposal_note_max_length",
    }
    assert data["limits"] == {
        "route_max_via_points": settings.route_max_via_points,
        "route_max_blocked_edges": settings.route_max_blocked_edges,
        "proposal_note_max_length": 280,
    }
    assert metadata_path_for(FIXTURE_PATH).is_file()


def test_graph_info_limits_are_read_from_server_config(
    client, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "route_max_via_points", 7)
    monkeypatch.setattr(settings, "route_max_blocked_edges", 42)
    response = client.get("/graph/info")
    assert response.status_code == 200, response.text
    limits = response.json()["limits"]
    assert set(limits) == {
        "route_max_via_points",
        "route_max_blocked_edges",
        "proposal_note_max_length",
    }
    assert limits == {
        "route_max_via_points": 7,
        "route_max_blocked_edges": 42,
        "proposal_note_max_length": PROPOSAL_NOTE_MAX_LENGTH,
    }
    assert PROPOSAL_NOTE_MAX_LENGTH == 280


def test_metadata_roundtrip_and_invalid_sidecar(tmp_path: Path) -> None:
    graph_path = tmp_path / "graph.npz"
    metadata = _sample_metadata()
    written = write_graph_metadata(graph_path, metadata)
    assert written == tmp_path / "graph.meta.json"
    raw = json.loads(written.read_text(encoding="utf-8"))
    assert raw["attribution"] == "© OpenStreetMap contributors, ODbL"
    assert raw["extract_sha256"] == "a" * 64
    assert load_graph_metadata(graph_path) == metadata

    missing = tmp_path / "missing.npz"
    assert load_graph_metadata(missing) is None

    invalid = tmp_path / "invalid.npz"
    invalid.with_suffix(".meta.json").write_text("{not json", encoding="utf-8")
    assert load_graph_metadata(invalid) is None

    malformed = tmp_path / "malformed.npz"
    malformed.with_suffix(".meta.json").write_text(
        json.dumps({"built_at": "2026-12-21T00:00:00Z"}),
        encoding="utf-8",
    )
    assert load_graph_metadata(malformed) is None


def test_graph_info_404_without_sidecar_and_custom_sidecar(
    pg, monkeypatch, tmp_path: Path
) -> None:
    graph_path = tmp_path / "graph.npz"
    shutil.copyfile(FIXTURE_PATH, graph_path)
    monkeypatch.setattr(settings, "graph_path", str(graph_path))

    with TestClient(create_app()) as local_client:
        missing = local_client.get("/graph/info")
        assert missing.status_code == 404, missing.text
        assert missing.json()["detail"]["code"] == "graph_metadata_missing"

        metadata = _sample_metadata()
        write_graph_metadata(graph_path, metadata)
        found = local_client.get("/graph/info")
        assert found.status_code == 200, found.text
        data = found.json()
        assert data["source"] == metadata.source
        assert data["attribution"] == OSM_ATTRIBUTION
        assert data["extract_path"] == "data/graph.graphml"
        assert data["bbox"] == metadata.bbox
        assert data["nodes"] == 10
        assert data["directed_edges"] == 20
        assert data["limits"]["proposal_note_max_length"] == 280


def test_graph_info_openapi_response_model(client) -> None:
    spec = client.get("/openapi.json").json()
    schemas = spec["components"]["schemas"]
    assert "GraphInfoResponse" in schemas
    assert "GraphLimits" in schemas
    info_schema = schemas["GraphInfoResponse"]
    assert "limits" in info_schema["properties"]
    assert "limits" in info_schema["required"]
    limits_schema = schemas["GraphLimits"]
    assert set(limits_schema["properties"]) == {
        "route_max_via_points",
        "route_max_blocked_edges",
        "proposal_note_max_length",
    }
    assert set(limits_schema["required"]) == set(limits_schema["properties"])
    assert limits_schema.get("additionalProperties") is False
    operation = spec["paths"]["/graph/info"]["get"]
    success_schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
    assert success_schema["$ref"] == "#/components/schemas/GraphInfoResponse"
    assert "404" in operation["responses"]
    assert "security" not in operation or not operation["security"]


def test_load_graph_sha_prefers_extract_and_falls_back_to_file(tmp_path: Path) -> None:
    graph_path = tmp_path / "graph.npz"
    shutil.copyfile(FIXTURE_PATH, graph_path)
    assert load_graph_metadata(graph_path) is None
    assert load_graph_sha(graph_path) == file_sha256(graph_path)

    metadata = _sample_metadata()
    write_graph_metadata(graph_path, metadata)
    assert load_graph_sha(graph_path) == metadata.extract_sha256


def test_app_startup_holds_graph_sha_in_memory(client) -> None:
    assert client.app.state.graph_sha == file_sha256(FIXTURE_PATH)

"""Generate the deterministic checked-in routing fixture graph.

Run from ``apps/api``:
    .venv/bin/python scripts/make_fixture_graph.py

The fixture is an 8x8 street grid (~111 m per block) with:
- two-way streets (both directed edges),
- one one-way street (row 1, col 1 -> col 2),
- a dead-end branch on the east edge,
- a parallel edge pair with key 1 between two grid nodes,
- a curved geometry edge (row 5 horizontal segments),
- multiple alternative paths between grid points.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Allow running as ``python scripts/make_fixture_graph.py`` without installing.
API_ROOT = Path(__file__).resolve().parents[1]
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app.routing.builder import GraphBuilder  # noqa: E402

ROWS = 8
COLS = 8
LAT0 = 12.9000
LON0 = 77.5900
STEP = 0.001
DEFAULT_OUTPUT = API_ROOT / "tests" / "fixtures" / "fixture_graph.npz"


def node_id(row: int, col: int) -> int:
    return 1000 + row * 10 + col


def build_fixture() -> GraphBuilder:
    builder = GraphBuilder()
    for row in range(ROWS):
        for col in range(COLS):
            builder.add_node(
                node_id(row, col),
                LAT0 + row * STEP,
                LON0 + col * STEP,
            )

    # Horizontal streets.
    for row in range(ROWS):
        for col in range(COLS - 1):
            u = node_id(row, col)
            v = node_id(row, col + 1)
            way_id = 10000 + row * 100 + col
            geometry: list[tuple[float, float]] = [
                (LAT0 + row * STEP, LON0 + col * STEP),
                (LAT0 + row * STEP, LON0 + (col + 1) * STEP),
            ]
            if row == 5:
                # Curved geometry: an interior shape point off the straight line.
                geometry = [
                    geometry[0],
                    (LAT0 + row * STEP + 0.00025, LON0 + (col + 0.5) * STEP),
                    geometry[1],
                ]
            highway = "primary" if row == 2 else "residential"
            if (row, col) == (1, 1):
                # One-way street: only col 1 -> col 2 exists.
                builder.add_edge(
                    way_id=way_id,
                    u=u,
                    v=v,
                    key=0,
                    geometry=geometry,
                    highway=highway,
                )
            else:
                builder.add_bidirectional(
                    way_id=way_id,
                    u=u,
                    v=v,
                    key=0,
                    geometry=geometry,
                    highway=highway,
                )

    # Vertical streets.
    for row in range(ROWS - 1):
        for col in range(COLS):
            u = node_id(row, col)
            v = node_id(row + 1, col)
            way_id = 20000 + row * 100 + col
            builder.add_bidirectional(
                way_id=way_id,
                u=u,
                v=v,
                key=0,
                geometry=[
                    (LAT0 + row * STEP, LON0 + col * STEP),
                    (LAT0 + (row + 1) * STEP, LON0 + col * STEP),
                ],
                highway="primary" if col == 4 else "residential",
            )

    # Parallel edge pair between (0,0) and (0,1): same nodes, key=1, slower class.
    parallel_way = 10000  # same way id as the base row-0 col-0 segment
    builder.add_bidirectional(
        way_id=parallel_way,
        u=node_id(0, 0),
        v=node_id(0, 1),
        key=1,
        geometry=[
            (LAT0, LON0),
            (LAT0, LON0 + STEP),
        ],
        highway="service",
    )

    # Dead-end branch extending east from grid node (3, 7).
    dead_end_id = 9000
    builder.add_node(
        dead_end_id,
        LAT0 + 3 * STEP,
        LON0 + COLS * STEP,
    )
    builder.add_bidirectional(
        way_id=30000,
        u=node_id(3, 7),
        v=dead_end_id,
        key=0,
        geometry=[
            (LAT0 + 3 * STEP, LON0 + 7 * STEP),
            (LAT0 + 3 * STEP, LON0 + COLS * STEP),
        ],
        highway="living_street",
    )
    return builder


def main() -> None:
    output = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUTPUT
    builder = build_fixture()
    builder.save(output)
    graph = builder.build()
    print(
        f"Wrote {output} ({graph.num_nodes} nodes, {graph.num_edges} edges, "
        f"{output.stat().st_size} bytes)"
    )


if __name__ == "__main__":
    main()

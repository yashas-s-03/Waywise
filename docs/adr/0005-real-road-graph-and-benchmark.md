# ADR 0005: Real road graph source, speed defaults, and budget

- Status: Accepted
- Date: 2026-12-21

## Context

Stages 2a-2c built and tested the router on a synthetic fixture graph. Stage 2d
needed a real drivable road graph, measured memory and latency for that graph,
and documentation of the choices and gaps before Phase 3 starts.

The production API runtime still uses only NumPy and the standard library to
load the prebuilt `.npz` (format version 1, `allow_pickle=False`). Network
access and OSMnx/Shapely belong only to the optional build tooling.

## Decision

### Graph source and build

- `apps/api/scripts/build_graph.py` downloads the drivable OpenStreetMap
  network through OSMnx 2.2.0 (optional `graph` extra; Overpass API) with
  `network_type="drive"` and `simplify=True`.
- The default area is central Bangalore, India, using the bounding box
  `min_lat=12.91, min_lon=77.54, max_lat=13.03, max_lon=77.69` (about 13.4 km
  north-south by 15.3 km east-west). `--place` or `--bbox` can select another
  area. The script reports the resulting size so an operator can keep it under
  the ~120k-node design target.
- After download/simplification, the graph is filtered with
  `osmnx.truncate.largest_component(..., strongly=True)`: only the largest
  strongly connected component is kept. This removed 173 nodes and 314
  directed edges from the measured extract (53,937 nodes / 140,244 directed
  edges before filtering; 53,764 nodes / 139,930 directed edges after).
- Every directed edge in the OSMnx `MultiDiGraph` is converted explicitly;
  direction is never inferred from an `oneway` tag. Edge IDs remain
  `{osm_way_id}:{u_node_id}:{v_node_id}:{key}`. Where simplification merges
  multiple way IDs into a list on one edge, the smallest way ID is recorded
  deterministically; parallel OSMnx edge keys preserve distinct edges.
- The script writes a compact `.npz` (format version 1), a sidecar
  `graph.meta.json`, and keeps the GraphML extract. Metadata records build
  date (UTC), source, actual graph bbox, node/edge counts, one-way share,
  component-filter drop counts, extract path/SHA-256, file size, fresh-process
  load/RSS measurements, and attribution
  `© OpenStreetMap contributors, ODbL`. The API exposes it at
  `GET /graph/info` using a Pydantic response model.
- Generated graph data, extracts, and OSMnx cache live under ignored
  `apps/api/data/` and are not committed. The checked-in fixture graph keeps
  its own small metadata sidecar for tests. Real-graph tests skip cleanly when
  the generated graph is absent.

Measured on the extracted central Bangalore graph (2026-12-21):

| Metric | Value |
|---|---:|
| Nodes | 53,764 |
| Directed edges | 139,930 |
| One-way directed edges / share of directed edges | 9,046 / 6.46% |
| One-way share of road segments | 12.14% |
| Dropped by strongly-connected filter | 173 nodes, 314 directed edges |
| `.npz` file size | 6,275,587 bytes (5.98 MiB) |
| Fresh-process load time | 0.413 s (build probe); 0.426 s (benchmark) |
| Fresh-process RSS after load | 138.0 MiB (delta 108.8) at build; 145.2 MiB in benchmark |

### Speed defaults

Edge travel time is `length_m / (speed_kph / 3.6)`. An OSM `maxspeed` tag that
parses to a positive speed wins (`km/h` assumed, `mph` converted, `walk` =
5 km/h). Otherwise the highway-class fallback table is used. Complex,
conditional, or missing values fall back to the table; anything outside the
table defaults to 30 km/h. The table is:

| highway | fallback km/h |
|---|---:|
| motorway / motorway_link | 100 / 60 |
| trunk / trunk_link | 80 / 50 |
| primary / primary_link | 60 / 40 |
| secondary / secondary_link | 50 / 40 |
| tertiary / tertiary_link | 40 / 30 |
| unclassified / residential / road | 30 |
| living_street | 10 |
| service | 20 |
| track | 15 |
| anything unknown | 30 |

These are urban-India-oriented engineering defaults, not measured traffic
speeds.

### Memory budget, worker count, and benchmark

- `ROUTE_WORKERS` (canonical environment variable, default **2**;
  `ROUTE_POOL_WORKERS` remains accepted as a legacy alias) sets the size of
  the production `ProcessPoolExecutor`. The graph is loaded once per worker at
  startup. Each observed worker held **143.1-145.7 MiB RSS** on this graph, so
  two workers cost roughly 290 MiB of graph RSS plus interpreter overhead;
  `ROUTE_MAX_CONCURRENCY` remains independently bounded (default 2) so tasks
  can also queue in the process pool when concurrency exceeds workers.
- Benchmark script: `apps/api/scripts/bench_router.py` (manual, not in CI),
  seed 20261221, machine Linux 7.3.6 x86_64, Intel Core i5-12450H (12 logical
  CPUs), 15,668.3 MiB RAM, Python 3.14.10, NumPy 2.5.5. Command:
  `.venv/bin/python -m scripts.bench_router --samples-per-bucket 100`.
- Random node-to-node OD pairs were bucketed by straight-line distance (100
  pairs per bucket, 0 failures and 0 no-route results):

| Bucket | p50 ms | p95 ms | max ms |
|---|---:|---:|---:|
| 0-2 km | 3.126 | 6.399 | 10.088 |
| 2-5 km | 9.935 | 21.966 | 26.209 |
| 5-10 km | 35.474 | 62.948 | 77.041 |
| 10-20 km | 76.654 | 130.023 | 190.371 |
| 20+ km | 154.130 | 197.235 | 228.243 |

  Combined p95 for the 0-10 km buckets was **54.052 ms**, below the ~150 ms
  review threshold, so no bidirectional-A* improvement was proposed for this
  stage.
- Process-pool p95 for the 5-10 km bucket under 4 concurrent requests (100
  samples per configuration):

| Workers | p50 ms | p95 ms | max ms | Worker RSS (MiB) | Pool start s |
|---:|---:|---:|---:|---|---:|
| 1 | 149.872 | 237.797 | 296.038 | [145.6] | 0.652 |
| 2 | 92.532 | 245.114 | 273.140 | [145.6, 145.7] | 0.755 |
| 4 | 85.007 | 154.528 | 206.993 | [145.7, 143.1, 145.6, 145.6] | 1.270 |

  All 300 pool requests succeeded. Tail latency is noisy on the shared
  desktop benchmark host; median latency improved with more workers, while
  p95 did not improve monotonically between 2 and 4 workers in this run. The
  default of 2 workers balances the measured ~145 MiB/worker memory cost
  against concurrency without overcommitting a small host.

## What is not modelled

- Turn restrictions (OSM turn relations, U-turn bans, turn penalties).
- Live or historical traffic, congestion, and travel-time prediction.
- Time-dependent speeds or access restrictions (school zones, peak-hour rules).
- Ferries, pedestrian/cycle paths, and other non-drivable modes.
- Elevation, lane counts, turn delays, and construction closures unless
  reflected as missing edges in the downloaded OSM extract.
- Route accuracy against Google Maps or other commercial routers; sanity tests
  only check snapping distance, connectivity, and geometric distance bounds.

## Alternatives considered

- Infer direction from OSMnx edge attributes or `oneway` tags: rejected
  because OSMnx simplification can merge way IDs and directions; iterating the
  directed `MultiDiGraph` preserves the actual directed edges.
- Filter weakly connected components: rejected because directed routing needs
  strong connectivity; weak components can contain directed dead ends.
- Ship the generated graph in git: rejected because it is derived build data
  and the GraphML extract is large; `data/` is ignored and the build is
  reproducible from OSM.
- Use more default workers: rejected for now because each worker costs
  ~145 MiB RSS on the real graph and the measured p95 numbers under 4
  concurrent requests did not justify a higher default.

## Consequences

- `pip install -e ".[dev]"` still installs everything needed to run and test
  the API without network access; building/rebuilding a real graph requires
  `.venv/bin/pip install -e ".[graph]"` and network access unless rebuilding
  from a saved extract with `--extract`.
- Non-test API deployments must supply or build `apps/api/data/graph.npz`;
  `GET /graph/info` returns 404 with `graph_metadata_missing` if its sidecar
  is absent or invalid.
- Real-graph sanity tests skip in CI when the ignored graph file is absent;
  local verification with the built graph covers the checks recorded in
  `PROGRESS.md`.

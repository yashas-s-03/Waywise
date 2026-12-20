# Known limitations

This file records behaviours the project deliberately does not model yet, plus
measured environment caveats. Verified facts are stated as such.

## Routing and graph

### Turn restrictions are not modelled

The router runs A* over a directed graph of nodes and edges. It has no turn
restriction graph and no turn penalties: a prohibited left turn, U-turn ban, or
no-turn-on-red restriction from OSM is ignored. One-way streets and blocked
roads are respected because they are expressed as absent/removed directed
edges, not because turns are evaluated. Turn restrictions are a documented
limitation of this phase.

### Snapping error is up to about one block

`snap(lat, lon)` finds the nearest edge within `max_distance_m` (default
150 m), then snaps to the nearer endpoint node of that edge. The route starts
and ends at those snapped nodes, so positional error can be up to roughly one
edge/block (plus the off-road tolerance). The approach from the raw point to
the snapped node is not part of the route polyline or distance/duration.

Points outside the graph bounding box raise `SnapError` with code
`outside_bbox`; points inside the box with no edge within the threshold raise
`SnapError` with code `off_road`; non-finite coordinates raise
`SnapError` with code `invalid_coordinate`. There is no silent fallback to a
straight line. Routes with no path raise `NoRouteError` (`code="no_route"`),
and unknown blocked edge ids raise `UnknownEdgeError`.

### Road-block expansion

`route(..., blocked_edge_ids=...)` expands each blocked edge with
`RoadGraph.reverse_edge_ids(edge_id)`. For a two-way street this blocks both
directed edges of that road segment (same way id and key). A one-way street
has no reverse edge; its single directed edge is blocked.

### Speeds and travel time

Travel time is derived at build time from the OSM `maxspeed` tag when it parses
as a positive speed (`km/h` assumed, `mph` converted, `walk` = 5 km/h).
Otherwise the highway-class table below is used (all km/h). Complex or
conditional `maxspeed` values (`none`, `signals`, time-dependent tags) fall
back to the highway table. There is no live traffic, congestion, elevation, or
turn-delay modelling.

| highway | km/h |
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

### Graph scale and format

The prebuilt graph is a single compressed `.npz` file (format version 1)
loaded with `numpy` only (`allow_pickle=False`). Strings for edge ids are
derived from integer way/node ids at load. The uniform-grid spatial index uses
roughly 200 m cells, and the pure-Python A* is a prototype design: no
contraction hierarchies, no precomputed turn tables, and no continental-scale
benchmark yet. The checked-in fixture has 65 nodes and 227 directed edges; the
real OSM extract and benchmark are pending (needs network).

### API route preview and snap

- Both endpoints are host-only on an active session. `route/preview` returns
  the merged edge geometry polyline, `edge_ids`, summed `distance_m` and
  estimated `duration_s`, plus `snapped_via` entries for origin, every via,
  and destination. `snap` returns the nearest edge, its reverse edge ids,
  nearest node, distances, and the edge geometry polyline (precision 6).
- `via_points` are capped by `ROUTE_MAX_VIA_POINTS` (default 8) and
  `blocked_edge_ids` by `ROUTE_MAX_BLOCKED_EDGES` (default 50). Coordinates are
  validated to finite WGS84 ranges; unknown blocked edge ids return 422
  `unknown_edge` and no-route returns 409 `no_route`. No straight-line
  fallback exists.
- A route request deadline (`ROUTE_DEADLINE_S`, default 2 s) is shared across
  waypoint legs and queue wait. The A* deadline check is cooperative (first
  pop, then every 1024 pops), so a search may overshoot the deadline by a
  bounded amount of work before returning 504 `route_timeout`. Snap only has
  its slot acquisition bounded by the same deadline; once a slot is acquired
  the snap itself is quick and not interruptible mid-call.
- Execution uses a process pool with the graph loaded once per worker
  (ADR 0004) and a semaphore (`ROUTE_MAX_CONCURRENCY`, default 2). Each worker
  holds the graph in memory (about 265 MB RSS per 90k-node graph and 958 MB
  per 360k-node graph); pool workers and concurrency must be sized to host
  memory. If `ROUTE_MAX_CONCURRENCY` exceeds `ROUTE_POOL_WORKERS`, tasks can
  also queue inside the process pool after acquiring a slot, adding latency.
- `ENV=test` (or `ROUTE_EXECUTION=thread`) uses the in-process thread backend
  instead of the process pool; production defaults to `process`.
- `off_road` is only reachable on graphs with interior areas farther than
  150 m from any edge; a 120x120 sample of the checked-in fixture grid found a
  maximum snap distance of ~108 m (no interior errors), so API tests cover
  `off_road` with a sparse custom graph.

### Still to arrive in Phase 2d

The real OSM extract build, real-graph benchmark, and production docs are
pending (they need network access). The API image does not include a built
`data/graph.npz`; non-test starts need `GRAPH_PATH` supplied or mounted.

## Application / operations

- Rate limiters are in-memory and single-process: counters reset on restart
  and are not shared between workers. Route preview (60/min) and snap
  (120/min) are keyed by host user id; auth/invite/join use their existing
  keys.
- The WebSocket `ConnectionHub` is the in-memory default from ADR 0002; no
  Redis pub/sub implementation is shipped.
- Local tests require PostgreSQL on port 5433 (`waywise_test`); Docker CLI is
  not installed in this environment, so `docker compose config/up` is
  unverified. However, the API image builds and imports the app under
  `python:3.14-slim` using podman.
- Python 3.14 is used throughout (3.14.10 local, 3.14.11 in the rebuilt
  image), because 3.12 is unavailable locally. This deviates from the earlier
  3.12 recommendation.
- CI workflow YAML has not been executed on GitHub Actions from this
  environment.

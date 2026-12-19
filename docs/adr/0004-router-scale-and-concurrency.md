# ADR 0004: Routing scale, hot-loop representation, and process pool

- Status: Accepted
- Date: 2026-12-19

## Context

WayWise's host-only route preview will run A* on a prebuilt road graph. Route
search is CPU-bound pure Python, and a request must not block the FastAPI event
loop. Before adding the API we benchmarked synthetic grids of about 90k and
360k nodes generated with the existing `GraphBuilder` (the manual benchmark is
`apps/api/scripts/bench_scale.py`; it is not part of pytest/CI).

Machine: Linux 7.3.6 x86_64, Intel Core i5-12450H (12 logical CPUs),
15,668.3 MB RAM, Python 3.14.10, NumPy 2.5.5. Graphs were deterministic
0.001-degree grids (~111 m spacing) with ~15% one-way segments and speeds
cycling through 20/30/40/50/60 km/h; each benchmark loaded the saved `.npz`
in a fresh process and routed 50 random OD pairs (`--routes 50`, seed
20261219).

| Graph | Nodes | Directed edges | File | Load time | RSS after load (delta) | Route p50 | p95 | max |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 300x300 | 90,000 | 331,890 | 2.03 MB | 0.74 s | 198.8 MB (+165.1) | 57.74 ms | 173.65 ms | 326.74 ms |
| 600x600 | 360,000 | 1,329,780 | 9.59 MB | 3.11 s | 693.7 MB (+660.0) | 198.94 ms | 980.09 ms | 1487.67 ms |

These "before" numbers used NumPy arrays element-by-element in the A* hot
loop (`outgoing_edges`, `edge_target`, `edge_travel_time_s`, `node_coords`).

## Hot-loop change

At load time `RoadGraph` now converts the hot fields once to Python tuples:
node lat/lon, edge target indices, edge travel times/lengths, and CSR
adjacency (outer tuple indexed by node with inner tuples of outgoing edge
indices). The A* loop uses these native Python values; NumPy arrays remain for
geometry, validation, serialization, and snap indexing.

| Graph | Load time | RSS after load (delta) | Route p50 | p95 | max |
|---|---:|---:|---:|---:|---:|
| 300x300 (90k) | 0.76 s | 264.8 MB (+231.1) | 35.73 ms | 105.95 ms | 221.03 ms |
| 600x600 (360k) | 3.06 s | 957.5 MB (+923.9) | 135.63 ms | 628.56 ms | 955.02 ms |

("After" includes the cooperative deadline hook below; measurements were
taken after both changes. Latency improved substantially, while load time and
RSS rose because the Python tuple tables are kept alongside the arrays.)

## Cooperative deadline

`route(..., deadline_s=..., max_expansions=...)` now shares a search budget
across all legs. `max_expansions` is enforced on every heap pop.
`deadline_s` is checked once on the first pop and then every 1024 heap pops
using `time.monotonic()`; exceeding either raises the typed
`RouteTimeoutError` (`code="route_timeout"`). The check is cooperative and
granular (one check per ~1024 pops), so requests may overshoot a deadline by a
small bounded amount of work.

## Decision

**Use a process pool with the graph loaded once per worker for API routing
work.**

Rationale:

- After the hot-loop optimization, the 90k-node graph still has route latency
  p95 = **105.95 ms**, above the ~100 ms rule-of-thumb threshold, and the
  360k-node p95 is **628.56 ms**. Running even a 100 ms CPU-bound search on the
  event loop would visibly stall `/health` and other requests.
- A* is pure Python, so a thread pool does not give parallel CPU execution
  under the GIL; worker threads would still contend on the event loop's GIL
  slices and damage tail latency.
- A process pool runs searches off the event loop and in parallel across
  workers. The graph is loaded once in each worker at startup (via worker
  initializer), not on every request.

Consequences:

- Each worker holds the graph in memory: about 265 MB RSS for the 90k graph
  and 958 MB for the 360k graph (plus interpreter overhead), so pool size must
  be configured with the host memory budget in mind.
- The API bounds concurrent searches with a semaphore and passes
  `deadline_s` into the router; a search that times out returns a typed 504
  response rather than blocking the event loop.
- The graph file path is configured via settings; tests use the checked-in
  fixture graph.

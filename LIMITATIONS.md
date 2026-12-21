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
turn-delay modelling. Turn restrictions, time-dependent speeds/access, and
ferries are not modelled either.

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
benchmark yet. The checked-in fixture has 65 nodes and 227 directed edges.

### Real OpenStreetMap graph (measured)

- Build script `apps/api/scripts/build_graph.py` uses OSMnx 2.2.0 (optional
  `graph` extra only; runtime never imports OSMnx/Shapely) with
  `network_type="drive"`, simplification, and the largest strongly connected
  component. Default bbox is central Bangalore
  `min_lat=12.91, min_lon=77.54, max_lat=13.03, max_lon=77.69`; actual saved
  graph bbox is `[12.9100028, 77.5399927, 13.0299995, 77.6899996]`.
- Before component filtering: 53,937 nodes / 140,244 directed edges. After
  largest strongly connected component: **53,764 nodes / 139,930 directed
  edges**; filter dropped 173 nodes and 314 directed edges.
- One-way share: 9,046 directed edges without a same-way reverse = 6.46% of
  directed edges, or 12.14% of road segments. Edge IDs are
  `{osm_way_id}:{u}:{v}:{key}`; merged multi-way edges record the smallest way
  id deterministically.
- Saved file size: **6,275,587 bytes (5.98 MiB)**. Fresh-process load measured
  0.413 s at build (RSS 138.0 MiB, delta 108.8 MiB) and 0.426 s in the
  benchmark (RSS 145.2 MiB). Pool worker RSS observed **143.1-145.7 MiB** per
  worker.
- Metadata sidecar `graph.meta.json` records build date, source, bbox,
  counts, one-way shares, filter drops, extract path/SHA-256, file size, and
  attribution `© OpenStreetMap contributors, ODbL`; exposed at
  `GET /graph/info` (404 `graph_metadata_missing` if sidecar absent/invalid).
  Generated `data/` files (`.npz`, `.meta.json`, `.graphml`, `osm-cache/`) are
  ignored by git; real-graph tests skip when `data/graph.npz` is absent.
- The real extract is central Bangalore only; areas outside the bbox return
  `outside_bbox` on snap. Ferries, turn restrictions, traffic, time-dependent
  speeds, and other non-drivable modes are not modelled.
- Manual benchmark `scripts/bench_router.py` on this graph (100 random OD pairs
  per distance bucket, seed 20261221, Intel i5-12450H, 12 logical CPUs,
  15,668.3 MiB RAM, Python 3.14.10, NumPy 2.5.5):

| straight-line bucket | p50 ms | p95 ms | max ms |
|---|---:|---:|---:|
| 0-2 km | 3.126 | 6.399 | 10.088 |
| 2-5 km | 9.935 | 21.966 | 26.209 |
| 5-10 km | 35.474 | 62.948 | 77.041 |
| 10-20 km | 76.654 | 130.023 | 190.371 |
| 20+ km | 154.130 | 197.235 | 228.243 |

  All 500 bucket routes succeeded (0 failures, 0 no-route). Combined 0-10 km
  p95 was 54.052 ms, below the ~150 ms threshold, so no bidirectional A*
  change was proposed/implemented. Process-pool 5-10 km p95 under 4
  concurrent requests (100 samples per worker config): 1 worker 237.797 ms
  (p50 149.872), 2 workers 245.114 ms (p50 92.532), 4 workers 154.528 ms
  (p50 85.007), with 0 failures and worker RSS 145.6 / 145.6-145.7 /
  143.1-145.7 MiB respectively. Tail latency is noisy on the shared desktop
  host; p50 improved with more workers while p95 varied.
- Sanity tests (`tests/test_real_graph.py`, local with graph built): 10
  landmarks snapped with max edge distance 128.3 m (all <=150 m); 5 landmark
  routes existed, connected as directed edge chains/polylines, and had route
  distances between the straight-line distance and 3x it (ratios 1.076-1.611);
  one real one-way edge (`157571649:26529606:1446114501:0`, 136.6 m) detoured
  to 973.7 m in reverse; rebuilding from the same extract reproduced identical
  edge IDs/arrays and matching extract SHA-256. These are geometric bounds,
  not Google Maps accuracy claims.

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
  (ADR 0004) and a semaphore (`ROUTE_MAX_CONCURRENCY`, default 2). The canonical
  worker env var is `ROUTE_WORKERS` (default 2); `ROUTE_POOL_WORKERS` is
  accepted as a legacy alias. Each worker holds the graph in memory (about
  145 MiB RSS on the real 53,764-node Bangalore graph, and about 265 MB /
  958 MB on the synthetic 90k / 360k-node graphs from ADR 0004); pool workers
  and concurrency must be sized to host memory. If `ROUTE_MAX_CONCURRENCY`
  exceeds `ROUTE_WORKERS`, tasks can also queue inside the process pool after
  acquiring a slot, adding latency.
- `ENV=test` (or `ROUTE_EXECUTION=thread`) uses the in-process thread backend
  instead of the process pool; production defaults to `process`.
- `off_road` is only reachable on graphs with interior areas farther than
  150 m from any edge; a 120x120 sample of the checked-in fixture grid found a
  maximum snap distance of ~108 m (no interior errors), so API tests cover
  `off_road` with a sparse custom graph.

- `GET /graph/info` is public like `/health` and `/ready`; it returns the
  configured graph's metadata sidecar or 404 `graph_metadata_missing`.

### Phase 3a route control (closures, proposals, auto-accept)

- Closures are host-created, session-scoped road blocks over a snapped edge
  plus server-expanded reverse directed edges; they can carry no expiry or a
  future `expires_at`, and are only ever removed, never edited. Only active
  (unremoved and unexpired) closures are listed or applied to new proposals.
  At most `CLOSURE_MAX_ACTIVE` (default 20) active closures may exist per
  session; creating one beyond the cap returns 409 `closure_limit_reached`.
- Proposals store a server-recomputed route snapshot from host-supplied
  origin/destination/via points, blocked edge IDs, and active closures. The
  client cannot supply result geometry, edge IDs, or status. Effective blocked
  edge IDs are deduplicated and capped by `ROUTE_MAX_BLOCKED_EDGES` (default
  50); a proposal is limited to `ROUTE_MAX_VIA_POINTS` (default 8) via points
  and a 280-character note. Pending proposals expire after `PROPOSAL_TTL_S`
  (default 300 s). Expiry is evaluated lazily on every relevant read and
  transition (there is no background expiry job or timer); a proposal list is
  newest-first and capped by `PROPOSAL_LIST_LIMIT` (default 20), and the
  `current` endpoint returns the pending proposal plus the last accepted
  proposal (`active_proposal_id`).
- Proposal state changes run in one service module through conditional SQL
  updates serialized by a per-session row lock: at most one `pending` proposal
  exists per session (enforced by the partial unique index
  `uq_proposals_one_pending_per_session`), and creating a new one supersedes
  the prior pending one in the same transaction. Accept/decline repeats are
  idempotent 200; conflicting post-decision transitions return 409. Withdraw is
  host-only while pending. Accepted proposals pin `active_proposal_id`; expired
  pending proposals can never be accepted. Stored `graph_sha` is checked on
  accept: a pending proposal computed on a different graph fails 409
  `graph_changed`.
- `graph_sha` comes from `graph.meta.json`'s `extract_sha256` (the real extract
  digest) or, for fixture/custom graphs without an extract digest, the
  SHA-256 of the loaded `.npz` file, held in `app.state.graph_sha` at startup.
  There is no live graph hot-swap or migration of old proposals/closures when
  operators change graph files; old proposals simply fail accept with
  `graph_changed`.
- **Safety-relevant setting:** `auto_accept_host_proposals` is **false by
  default** and can be toggled only by the session guest (host/outsider get
  403). When enabled, every new host proposal is stored with `status:
  "accepted"`, `auto_accepted: true`, `decided_by` equal to the guest's user
  ID, and immediately becomes the guest's current route without per-proposal
  confirmation. The guest can turn it off at any time; the host cannot enable
  or disable it. This setting bypasses individual guest review, so it should
  only be enabled for a trusted host/session.
- Realtime state events (`closure.created`, `closure.removed`,
  `proposal.created`, `proposal.updated`, `settings.updated`) are published
  only after the database transaction commits, contain session-scoped state,
  and fan out only to connected host/guest sockets of that session. There is
  no scheduler-generated expiry event: a `proposal.updated` with
  `status: "expired"` is emitted only when a read, transition, or connect
  observes the expiry. Reconnecting clients get a full snapshot; see
  `docs/realtime.md`. The WebSocket hub and rate limiters remain in-memory
  single-process concerns.
- Anonymous auth is rate-limited per client IP: `POST /auth/anonymous`
  defaults to 20 requests/minute (`AUTH_ANON_RATE_LIMIT_PER_MIN`, configurable)
  and `/auth/refresh` defaults to 20 requests/minute. On shared Wi-Fi/NAT many
  users share one public IP and can exhaust the bucket; raise
  `AUTH_ANON_RATE_LIMIT_PER_MIN` for that deployment. Behind a reverse proxy,
  `TRUSTED_PROXIES` must list the proxy addresses or every request is
  attributed to the proxy IP (and `X-Forwarded-For` is ignored).

The API image does not include a built `data/graph.npz`; non-test starts need
`GRAPH_PATH` supplied/mounted or the graph built locally with
`python -m scripts.build_graph` (optional `graph` extra and network, or saved
`--extract` offline).

### Phase 3b web foundation and Phase 3c host map

- Pages `/`, `/host/new`, `/join/[token]`, and `/s/[id]` cover the session
  flow. Phase 3c adds a host-only interactive map editor on `/s/[id]` (see
  below). Distance/duration are server-computed estimates, not live
  traffic-aware navigation promises.
- Anonymous auth tokens are held in memory with a `localStorage` reload/restart
  fallback capped at 24 hours from `auth_time` (ADR 0006). Same-origin XSS can
  still read them, and there is no server-side logout/revocation list beyond
  the backend JWT expiry/refresh grace caps; "Sign out on this device" clears
  local storage only. **Two tabs or windows in one browser profile share one
  anonymous identity** (and the same stored token and last-session pointer), so
  host/guest demos and manual tests must use separate browser profiles or a
  private window. Opening a host role and a guest invite in one profile
  collides. Re-opening a claimed invite as an existing member redirects to
  `/s/{id}` without calling join, and the landing page offers a "Return to
  your session" link for the last valid session.
- The client refreshes proactively ~5 minutes before expiry and retries once
  after a 401. Realtime updates use the in-memory single-process WebSocket hub;
  the client reconnects with backoff+jitter and resyncs via REST after gaps or
  disconnects, marking state non-live while reconnecting.
- CSP allows `'unsafe-inline'` for scripts/styles because Next.js hydration
  needs it; `'unsafe-eval'` is development-only. There is no nonce/strict CSP.
  Phase 3c derives `img-src`/`connect-src` entries from the configured tile
  origin (never a broad `https:`), rejects non-HTTPS tile templates in
  production builds, and allows only same-origin workers (`worker-src 'self'`,
  no `blob:` worker or `child-src`).
- The join screen relies on `router.replace` to strip the invite token after
  joining and `Referrer-Policy: no-referrer` while the token is in the URL.
  Other routes send `Referrer-Policy: strict-origin-when-cross-origin`, so
  normal map pages provide an origin Referer to the tile host.
- `NEXT_PUBLIC_API_URL` must be set at build time; there is no fallback URL.
  `NEXT_PUBLIC_TILE_URL` is also required for production builds and must be an
  `https://` template with `{z}/{x}/{y}`; `NEXT_PUBLIC_TILE_ATTRIBUTION` is
  optional and defaults to `© OpenStreetMap contributors, ODbL`.
- Local Playwright e2e is documented and not in CI. It was verified with
  Chromium installed locally, the Podman `waywise-pg` test database, the API
  fixture graph, and a built web server. Phase 3c e2e also starts a local
  HTTPS blank-PNG stub tile server (`e2e/stub-tiles.mjs`, throwaway self-signed,
  `ignoreHTTPSErrors` in test contexts only) and runs four tests (three
  session-flow plus host-map flow). CI covers lint, typecheck, Vitest,
  contracts drift, and build only; the CI web build passes a placeholder
  `https://tiles.example.test/...` template and never fetches tiles.
- The web Dockerfile builds the standalone server and copies `public` and
  `.next/static` into the runtime stage. Verified locally with Podman from the
  repo-root build context: the image built, and the running container served
  `/` (200), `/robots.txt` (200), and a hashed `/_next/static/...css` asset
  (200). `docker compose up` remains unverified because the Docker CLI is
  absent. Phase 3c added required `NEXT_PUBLIC_TILE_URL` (and optional
  `NEXT_PUBLIC_TILE_ATTRIBUTION`) build args to the Dockerfile/compose; the
  local production build, `next start` headers, and standalone `server.js`
  were verified, but the Docker image was not rebuilt for this change.
- The session UI shows a declined proposal from a live `proposal.updated`
  event and preserves it across REST resync, but declined proposals are not
  included in WebSocket snapshots or `/proposals/current`, so the panel clears
  on a fresh reconnect snapshot.

### Phase 3c host map editor (host-only)

- The interactive map is **host-only**. Guests currently see text/list views
  of closures and proposals and can accept/decline; there is no guest map,
  route geometry display, or turn-by-turn navigation yet (later phases).
- The map uses MapLibre GL JS (`6.23.0`, pinned) loaded dynamically in a
  client-only wrapper and requires WebGL. When WebGL is unavailable MapLibre
  reports an error; the keyboard-accessible "Enter coordinates" disclosure
  still sets origin/destination/stops without clicking the map. Headless e2e
  used Chromium ANGLE/SwiftShader software rendering.
- Host map tiles are fetched at runtime as third-party raster tiles from the
  configured `NEXT_PUBLIC_TILE_URL`. The tile provider can see client IP
  address, viewport tile coordinates, and the page origin Referer. No offline
  cache, tile prefetching, or proxy is implemented. `.env.example` points at
  `tile.openstreetmap.org`, which is suitable only for light interactive use
  under the OSM Tile Usage Policy; no bulk/offline use is permitted. Before a
  public launch or meaningful traffic, self-host tiles or contract a provider
  and rebuild with its URL/attribution (ADR 0007).
- Map tools: origin/destination markers (draggable), up to
  `limits.route_max_via_points` stops read from `GET /graph/info`, and road
  blocking via `POST /sessions/{id}/snap`. Snap results closer than the UI's
  60 m display threshold still show the highlighted server edge polyline;
  farther snaps show a warning and require an explicit confirmation checkbox
  before `POST /closures`. Closures are session-scoped and applied by the
  server to future previews/proposals; there is no undo beyond Remove.
- Route preview is a debounced (about 400 ms) `POST /sessions/{id}/route/preview`
  with a latest-response/AbortController guard; geometry comes from decoded
  server polyline6, and distance/duration are labelled estimates. Proposal
  sends call `POST /sessions/{id}/proposals` with origin, destination, stops,
  `use_closures: true`, and an optional note capped by the server-provided
  `proposal_note_max_length` (default 280). The server recomputes the route;
  the client never sends geometry, edge IDs, or status.
- Map editor draft state (points, stops, note) is local component state and is
  lost on reload; only closures and proposals are persisted on the server.
  Expired/withdrawn/superseded proposals are cleared from pending state by
  live realtime events, with a one-line outcome note in the pending area
  (e.g. "The last pending proposal expired."). There is no proposal history
  list, and a fresh reconnect snapshot clears the outcome note because
  snapshots only carry pending and accepted proposals.
- The active closure geometry and accepted proposal route use server-provided
  polylines; accepted proposals render in a distinct style with a "Current
  agreed route" legend. Pending proposals are drawn dashed. Map rendering is
  not a safety guarantee of road accessibility or turn legality (see routing
  limitations above).
- Send/Block/Withdraw/Add closure controls are disabled while the realtime
  connection is not live, with a visible reason; Send is also disabled and
  explained when no guest has joined yet.

## Application / operations

- Rate limiters are in-memory and single-process: counters reset on restart
  and are not shared between workers. Route preview (60/min) and snap
  (120/min) are keyed by host user id; Phase 3a limits are closure requests
  60/min per session, proposal creation 60/min per session, and proposal
  actions/settings 120/min per (session, actor); auth/invite/join use their
  existing keys.
- The WebSocket `ConnectionHub` is the in-memory default from ADR 0002; no
  Redis pub/sub implementation is shipped.
- Local tests require PostgreSQL on port 5433 (`waywise_test`); run
  `scripts/test_db.sh` to start or reuse the `waywise-pg` container. Docker
  CLI is not installed in this environment, so the script uses podman and
  `docker compose config/up` remains unverified. The API image builds and
  imports the app under `python:3.14-slim` using podman.
- Bearer tokens can be used (or refreshed) for up to 24 hours from the
  original anonymous authentication via `JWT_AUTH_MAX_MINUTES`, with a 24-hour
  grace after the 30-minute access-token expiry. There is no server-side
  revocation/logout list, so a stolen token stays usable until the absolute
  cap; shorter caps shrink that window.
- Python 3.14 is used throughout (3.14.10 local, 3.14.11 in the rebuilt
  image), because 3.12 is unavailable locally. This deviates from the earlier
  3.12 recommendation.
- CI workflow YAML has not been executed on GitHub Actions from this
  environment.

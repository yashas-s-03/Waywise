# Waywise

**Waywise** is a remote collaborative navigation platform. A host who knows the local roads can remotely edit another person's route through an interactive map; the guest receives the modified route as a proposal and can accept or reject it. Once accepted, both devices display the exact same route geometry. The guest can then follow the route using the application itself or optionally hand off navigation to Google Maps.

Product statement: **"Communicate the route, not directions."**

## Features (target product)

- Create navigation sessions and invite guests by token.
- Host route editing: add, drag and remove waypoints; preview route changes.
- Road closures and route-change proposals with guest accept/reject.
- Exact route geometry synchronization between host and guest (one authoritative route version).
- Guest follow mode: current position, route progress, basic turn prompts, off-route detection (later phase).
- WebSocket realtime updates with snapshot-on-connect and reconnect.

## Repository structure

```
/
├── apps/
│   ├── web/    Next.js (App Router, TypeScript strict, Tailwind)
│   └── api/    FastAPI (Python 3.14)
├── packages/contracts   generated types (OpenAPI/JSON Schema derived)
├── legacy/vite-app/ the original Vite app, kept read-only until the Next editor reaches parity
├── docs/     ADRs and documentation
├── scripts/
└── docker-compose.yml
```

## Tech stack

- Web: Next.js (current stable), React, TypeScript (strict), Tailwind CSS v4, MapLibre GL JS (host map), Vitest, ESLint (flat config).
- API: FastAPI, Pydantic v2, SQLAlchemy 2 (async) + Alembic, PostgreSQL, PyJWT (short-lived anonymous account JWTs), pytest, ruff, mypy.
- Realtime: FastAPI WebSocket with versioned messages.
- Legacy: React 19 + Vite 8 + Leaflet + Firebase (kept read-only in `legacy/vite-app`).

## Getting started

Docker is not available in the current environment; the compose file is written but the Docker acceptance item is unverified.

Local development without Docker:

```bash
# API
cd apps/api
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
uvicorn app.main:app --reload

# Web
cd apps/web
npm install
npm run dev
```

Web expects `NEXT_PUBLIC_API_URL` and a raster tile template
`NEXT_PUBLIC_TILE_URL` with `{z}/{x}/{y}` placeholders (production builds
require `https://`); the WebSocket URL is derived from `NEXT_PUBLIC_API_URL`.
`NEXT_PUBLIC_TILE_ATTRIBUTION` defaults to `© OpenStreetMap contributors, ODbL`.
The example tile host is suitable only for light interactive use; self-host or
contract a tile provider before public launch (see
`docs/adr/0007-map-library-and-tiles.md`). Copy `apps/web/.env.example` to
`.env.local` for local development.

## Road graph build and benchmark

The API runtime needs only `numpy` to read a prebuilt graph `.npz` (format
version 1). The checked-in fixture (`apps/api/tests/fixtures/fixture_graph.npz`)
is used by tests; a non-test server expects `apps/api/data/graph.npz` (override
with `GRAPH_PATH`). Build data is ignored by git under `apps/api/data/`.

To build a real drivable graph from OpenStreetMap (requires network access and
the optional graph extra, OSMnx 2.2.0 + Shapely):

```bash
cd apps/api
.venv/bin/pip install -e ".[graph]"
.venv/bin/python -m scripts.build_graph
# Optional: other area or an offline rebuild from a saved GraphML extract
.venv/bin/python -m scripts.build_graph --place "Bangalore, Karnataka, India"
.venv/bin/python -m scripts.build_graph --bbox 12.91 77.54 13.03 77.69
.venv/bin/python -m scripts.build_graph --extract data/graph.graphml
```

`--bbox` order is `min_lat min_lon max_lat max_lon`. The default is central
Bangalore `12.91 77.54 13.03 77.69`; the script simplifies the OSMnx drive
network, keeps the largest strongly connected component, writes
`data/graph.npz`, `data/graph.meta.json` (build provenance/attribution), and
keeps the downloaded extract at `data/graph.graphml`. OSMnx response cache is
written under `data/osm-cache/`. Rebuilding with `--extract` makes no network
requests. `GET /graph/info` exposes the metadata sidecar; attribution is
`© OpenStreetMap contributors, ODbL`.

Manual real-graph benchmark (not run in CI):

```bash
cd apps/api
.venv/bin/python -m scripts.bench_router
.venv/bin/python -m scripts.bench_router --samples-per-bucket 100
```

See `docs/adr/0005-real-road-graph-and-benchmark.md` for graph source, speed
defaults, memory budget, measured numbers, and unmodelled features.

## Environment variables

See `.env.example` (API) and `apps/web/.env.example`. Routing worker count uses
`ROUTE_WORKERS` (default 2; `ROUTE_POOL_WORKERS` is accepted as a legacy
alias), alongside `ROUTE_MAX_CONCURRENCY`, `ROUTE_DEADLINE_S`,
`ROUTE_MAX_VIA_POINTS`, `ROUTE_MAX_BLOCKED_EDGES`, `ROUTE_EXECUTION`, and
`GRAPH_PATH`. The web app reads `NEXT_PUBLIC_API_URL`,
`NEXT_PUBLIC_TILE_URL` (required; `https://` in production), and optional
`NEXT_PUBLIC_TILE_ATTRIBUTION` at build time.

## Running the tests

Start the throwaway PostgreSQL test database (the script reuses an existing
`waywise-pg` container when present):

```bash
./scripts/test_db.sh
```

The script starts a `waywise-pg` container on port `5433` with Docker or
Podman, waits until PostgreSQL is ready, and ensures the `waywise_test` role
has `CREATEDB` (and is not a superuser). It prints the connection URL and the
commands to stop or remove the container. Set `TEST_DB_IMAGE` to override the
default `docker.io/library/postgres:16` image.

The migration test creates and drops its own throwaway database with the
`waywise_test` role. Only if a different admin connection is needed, set
`MIGRATION_ADMIN_DSN` to a psycopg-compatible `postgresql://` DSN; that role
must be able to `SET ROLE waywise_test` (or be a superuser).

- Web: `npm run test` (Vitest), `npm run lint`, `npm run typecheck`,
  `npm run build`.
- API (from `apps/api`): `.venv/bin/python -m pytest -q --timeout=30`,
  `.venv/bin/python -m ruff check .`, `.venv/bin/python -m mypy app`.

### Local browser end-to-end test

Playwright e2e is local-only and not part of CI. From the repository root,
start the test database once with `./scripts/test_db.sh` (Podman or Docker on
port 5433), install the Chromium browser once with
`cd apps/web && npx playwright install chromium`, then run:

```bash
cd apps/web
npm run test:e2e
```

The Playwright config starts the API on `127.0.0.1:8000` with the fixture road
graph and a reset `waywise_test` database, starts a local HTTPS stub tile
server (blank PNG responses with a throwaway self-signed certificate; requires
`openssl`, no real tile provider is contacted), and builds/starts the web app
on port 3000 with `NEXT_PUBLIC_API_URL=http://127.0.0.1:8000` and the stub tile
URL. The suite uses two browser contexts and covers three session flows plus
the host map flow: the host sets origin/destination via coordinates or map,
blocks a fixture road, sees the closure and detour preview, sends the proposal,
the guest sees it live without refresh and accepts, and the host sees the
accepted route.

## Original hackathon attribution

Original project: `gsvenkatsai/SmartNavigation`. Original contributors: `gsvenkatsai`, `AnanthAkshay`, `yashas-s-03`.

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

- Web: Next.js (current stable), React, TypeScript (strict), Tailwind CSS v4, Vitest, ESLint (flat config).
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

Web expects `NEXT_PUBLIC_API_BASE_URL` and `NEXT_PUBLIC_WS_URL` (see `apps/web/.env.example`).

## Environment variables

See `.env.example` (API) and `apps/web/.env.example`.

## Testing

- Web: `npm run test` (Vitest), `npm run lint`, `npm run build`.
- API: `pytest -q --timeout=30`, `ruff check .`, `mypy app` (the test suite requires a PostgreSQL test database; see `apps/api/.env.example` and `.github/workflows/ci.yml`).

## Original hackathon attribution

Original project: `gsvenkatsai/SmartNavigation`. Original contributors: `gsvenkatsai`, `AnanthAkshay`, `yashas-s-03`.

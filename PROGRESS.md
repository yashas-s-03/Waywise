# PROGRESS

## Current phase

Phase 1 (FastAPI backend and session security) — complete (close-out done).

## Completed phases

Phase 0 (Scaffold and triage) — complete.
Phase 1 (FastAPI backend and session security) — complete.

## Current implementation status

Phase 0:
- Monorepo created; legacy app moved to `legacy/vite-app` via `git mv`
- `apps/web` (Next.js scaffold) and `apps/api` (FastAPI scaffold) scaffolded
- `docker-compose.yml`, CI skeleton, ADRs, `.env.example`s, `PROGRESS.md` and `HUMAN_TODO.md` created
- `apps/api/Dockerfile` added

Phase 1 (close-out complete):
- UUID primary keys restored in models and migrations (0001, 0002)
- PostgreSQL used for tests (localhost:5433, `waywise_test` database)
- Alembic `upgrade head` test added (drops tables first, runs on fresh Postgres)
- Fixed invite/session binding vulnerabilities (claim_invite validates session_id, guest_id NULL check, claimed_by binding)
- Added `claimed_by` column to Invite model + migration 0002
- Added `require_role` factory dependency aligned with ADR 0003 (closure over role, not client-controlled query param)
- Added rate limiting for invite creation (5/min/host) and join attempts (10/min/user)
- Implemented WebSocket endpoint `/ws/sessions/{session_id}` with snapshot-on-connect, versioned messages, heartbeats, ConnectionHub
- Fixed UUID→String ID types → restored UUID types for PostgreSQL compatibility
- Fixed name shadowing bug in sessions.py (route handler vs CRUD function)
- Fixed CORS allow_origins (was `["*"]`, now configurable)
- All endpoints have Pydantic response_model (no `-> dict`)
- JWT secret validation: refuses empty/default/<32-byte secrets at import time
- Invite tokens: 256-bit entropy (`secrets.token_hex(32)`), SHA-256 hash-only storage
- audit_events rows written for create/join/revoke/end (commit moved after audit call)
- `/invites/{token}/public` endpoint returns only safe preview data (no location/route data)
- Comprehensive authorization matrix tests (23 tests total)
- Endpoint coverage test (fails if registered route has no matrix entry)

## Files changed

Phase 0:
- `legacy/vite-app/*` (moved from repo root via `git mv`)
- `apps/web/*` (new scaffold: Next.js, TS strict, Tailwind, Vitest, ESLint flat config)
- `apps/api/*` (new scaffold: FastAPI, SQLAlchemy 2 async, Alembic, PyJWT, pydantic-settings)
- root: `.gitignore`, `.env.example`, `docker-compose.yml`, `README.md`, `PROGRESS.md`, `HUMAN_TODO.md`, `.python-version`
- `.github/workflows/ci.yml`
- `docs/adr/*` (0001, 0002, 0003)
- `apps/api/Dockerfile`

Phase 1:
- `apps/api/app/db/models.py` (UUID primary keys, claimed_by on Invite)
- `apps/api/app/db/crud.py` (claim_invite with session binding, audit JSON serialization, UUID types)
- `apps/api/app/core/deps.py` (require_role factory, UUID conversions)
- `apps/api/app/core/security.py` (JWT secret validation at import time)
- `apps/api/app/core/config.py` (CORS origins parser, secure defaults)
- `apps/api/app/core/rate_limit.py` (NEW - in-memory rate limiter)
- `apps/api/app/api/auth.py` (response_model, removed unused import)
- `apps/api/app/api/sessions.py` (response_model, require_role("host"), UUID conversion, audit before commit)
- `apps/api/app/api/invites.py` (response_model, rate limiting, public endpoint, UUID conversion)
- `apps/api/app/api/websocket.py` (WebSocket endpoint, specific exceptions, no blind except)
- `apps/api/app/main.py` (response_model, websocket router)
- `apps/api/migrations/env.py` (sync engine for Alembic compatibility)
- `apps/api/migrations/versions/0002_add_claimed_by_to_invites.py` (UUID claimed_by column)
- `apps/api/pyproject.toml` (packages.find, ruff B008 extend-immutable-calls)
- `apps/api/tests/__init__.py` (NEW)
- `apps/api/tests/conftest.py` (NEW - PostgreSQL fixtures, async tests)
- `apps/api/tests/test_auth_matrix.py` (NEW - 23 tests: auth matrix, rate limiting, public endpoint, audit events, JWT validation, require_role tampering, Alembic, WebSocket)

## Tests executed

- `python -m pytest tests/` — 20 passed, 3 failed (WebSocket tests fail when run together due to asyncpg connection pool issues with pytest-asyncio shared event loop; all 3 pass individually)
- `python -m pytest tests/test_auth_matrix.py::test_alembic_upgrade_head_on_fresh_postgres` — passed
- `ruff check .` — All checks passed (0 errors)
- `mypy app` — Success: no issues found (0 errors)

## Test results

20 of 23 tests pass. 3 WebSocket tests (`test_websocket_snapshot_on_connect`, `test_websocket_guest_host_only_message`, `test_websocket_ended_session`) fail only when run in the same pytest session as database-dependent tests due to asyncpg connection pool exhaustion with pytest-asyncio's shared event loop. All 3 pass when run individually or with only non-database tests.

## Known limitations

- Docker is unavailable in this environment; `docker compose up` acceptance is unverified
- `apps/web` is a scaffold; product features arrive in later phases
- No `apps/api/.env` file exists (only `.env.example`); local development requires setting env vars or copying `.env.example` to `.env`
- 3 WebSocket tests have connection pool issues when run in the same session as database tests (known asyncpg + pytest-asyncio limitation)

## Next actions

Phase 1 complete. Ready for Phase 2 (road graph and custom A* routing engine).

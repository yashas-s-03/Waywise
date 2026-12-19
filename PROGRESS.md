# PROGRESS

## Current phase

Phase 1 (FastAPI backend and session security) — complete (close-out verified).

## Completed phases

Phase 0 (Scaffold and triage) — complete.
Phase 1 (FastAPI backend and session security) — complete.

## Current implementation status

Phase 0:
- Monorepo created; legacy app moved to `legacy/vite-app` via `git mv`
- `apps/web` (Next.js scaffold) and `apps/api` (FastAPI scaffold) scaffolded
- `docker-compose.yml`, CI skeleton, ADRs, `.env.example`s, `PROGRESS.md` and `HUMAN_TODO.md` created
- `apps/api/Dockerfile` added

Phase 1 (close-out verified):
- UUID primary keys restored in models and migrations (0001, 0002)
- PostgreSQL used for tests (localhost:5433, `waywise_test` database)
- Alembic `upgrade head` test runs against a throwaway database, then terminates connections and drops it; shared test DB is never migrated
- Fixed invite/session binding vulnerabilities (claim_invite validates session_id, guest_id NULL check, claimed_by binding)
- Added `claimed_by` column to Invite model + migration 0002
- Added `require_role` factory dependency aligned with ADR 0003 (closure over role, never client-controlled)
- Rate limiting: `/auth/anonymous` 20/min per client IP, invite creation 5/min/host, join attempts 10/min/user
- Trusted-proxy client IP resolution: `X-Forwarded-For` honored only when the TCP peer is in `TRUSTED_PROXIES`; `X-Real-IP` ignored
- Implemented WebSocket endpoint `/ws/sessions/{session_id}` with snapshot-on-connect, versioned messages, heartbeats, ConnectionHub, 64 KiB frame limit, and session-status/membership/guest-position authorization
- Fixed UUID types for PostgreSQL compatibility
- Fixed name shadowing bug in sessions.py (route handler vs CRUD function)
- Fixed CORS allow_origins (configurable, no wildcard default); list env vars accept CSV or JSON
- All endpoints have Pydantic response_model (no `-> dict`)
- JWT secret validation: refuses empty/default/<32-byte secrets at import time; default secret removed from config
- Invite tokens: 256-bit entropy (`secrets.token_hex(32)`), SHA-256 hash-only storage
- Invalid invite UUIDs return 404 instead of potentially raising 500
- audit_events rows written for create/join/revoke/end (commit moved after audit call)
- `/invites/{token}/public` endpoint returns only safe preview data (no location/route data)
- Test suite rewritten as plain sync `TestClient` tests split across six files (no async test framework, no dependency overrides, no engine patching)
- `ENV=test` selects `NullPool` for the app engine; conftest sets env before importing app and truncates all tables/resets rate limiters before each test
- Authorization matrix tests plus endpoint-coverage tests (fail if registered route or matrix drifts)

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
- `apps/api/app/db/engine.py` (NullPool when `ENV=test`)
- `apps/api/app/core/deps.py` (require_role factory, membership/host dependencies)
- `apps/api/app/core/security.py` (JWT secret validation at import time)
- `apps/api/app/core/config.py` (CSV/JSON list env parsing, secure defaults, trusted_proxies)
- `apps/api/app/core/rate_limit.py` (in-memory sliding-window rate limiter, client IP resolution)
- `apps/api/app/api/auth.py` (response_model, removed unused import)
- `apps/api/app/api/sessions.py` (response_model, require_role("host"), UUID conversion, audit before commit, join rate limit)
- `apps/api/app/api/invites.py` (response_model, rate limiting, public endpoint, UUID conversion)
- `apps/api/app/api/websocket.py` (WebSocket endpoint, 64 KiB limit, SessionLocal, authorization)
- `apps/api/app/main.py` (response_model, websocket router, auth rate-limit middleware)
- `apps/api/migrations/env.py` (sync engine for Alembic compatibility)
- `apps/api/migrations/versions/0002_add_claimed_by_to_invites.py` (UUID claimed_by column)
- `apps/api/pyproject.toml` (dev deps incl. pytest-timeout, pytest config, ruff config)
- `apps/api/tests/conftest.py` (sync fixtures, env setup, truncation, limiter reset)
- `apps/api/tests/helpers.py` (user/session/invite seeding helpers)
- `apps/api/tests/test_auth.py` (14 tests)
- `apps/api/tests/test_sessions.py` (11 tests)
- `apps/api/tests/test_invites.py` (7 tests)
- `apps/api/tests/test_ratelimit.py` (8 tests)
- `apps/api/tests/test_ws.py` (15 tests)
- `apps/api/tests/test_migrations.py` (3 tests)
- `.github/workflows/ci.yml` (Postgres port mapping and timeout command)
- `.env.example`, `apps/api/.env.example` (ENV, TRUSTED_PROXIES)
- `README.md` (Python 3.14, test command)

## Verification (2026-12-19)

Environment: Linux, Python 3.14.10, PostgreSQL 18.6 on port 5433 (`waywise_test` role/database; migration test uses the `postgres` admin connection to create/drop a throwaway database).

- `pytest -q --timeout=30` (run from `apps/api`): 58 passed, repeated 3 consecutive times with pytest-randomly ordering. The only warnings are third-party deprecation notices from installed `anyio`/Starlette plugins.
- `ruff check .`: All checks passed.
- `mypy app`: Success: no issues found in 17 source files.
- Mutation checks (each protection temporarily removed, target test observed failing, code restored):
  - WebSocket active-session check removed -> `test_ws_rejects_revoked_guest` and `test_ws_rejects_ended_session` failed (got snapshot instead of `session_not_found` error).
  - `require_role` host/guest enforcement removed -> `test_role_query_param_tampering_does_not_bypass` failed (guest got 200 on `/sessions/{id}/revoke?role=host`, expected 403).
  - `revoke_invite` host check removed -> `test_revoke_invite_requires_host_and_revokes` failed (outsider got 200, expected 403).
  - Auth rate-limit check removed -> `test_auth_rate_limit_per_client_ip` failed (expected 429).
  - Invite rate-limit check removed -> `test_invite_rate_limit` failed (got 200, expected 429).
  - Join rate-limit check removed -> `test_join_rate_limit` failed (got 400, expected 429).
  All protections restored; full suite green afterward.

## Security and test notes

- Test `client` fixture uses `with TestClient(app) as client`; all tests are plain sync functions.
- `tests/conftest.py` sets `ENV=test`, `JWT_SECRET`, and `TRUSTED_PROXIES=testclient` before importing app modules, and refuses to run if the database name does not end in `_test`.
- Every test truncates `audit_events, invites, sessions, users` and resets all three rate limiter instances.
- `/openapi.json` is asserted to contain no parameter named `role` (`test_openapi_has_no_parameter_named_role`).
- `require_role` is used for: `POST /sessions/{session_id}/revoke` (host), `POST /sessions/{session_id}/end` (host), `POST /sessions/{session_id}/invites` (host).
- No `noqa` comments, no skip/xfail markers in project code; two ruff per-file-ignores: `app/api/websocket.py` BLE001 (intentional broad exception handling in auth/heartbeat safety path) and `tests/*` S101 (assert is the test mechanism).

## Known limitations / unverified

- Docker CLI is unavailable in this environment; `docker compose config`/`up` remains unverified (CI workflow YAML changes also not executed in GitHub Actions here).
- Python 3.12 is unavailable; Python 3.14.10 is used everywhere (`.python-version`, Dockerfiles, CI, ruff, mypy), deviating from the earlier 3.12 recommendation.
- Rate limiters are in-memory and single-process: counters reset on restart and are not shared between workers.
- `apps/web` is a scaffold; product UI features arrive in later phases.
- No `apps/api/.env` file exists (only `.env.example`); local runs need env vars or a copied `.env`.

## Next actions

Phase 1 complete. Phase 2 (road graph and custom A* routing engine) has not been started; awaiting explicit confirmation.

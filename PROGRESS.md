# PROGRESS

## Current phase

Phase 1 (FastAPI backend and session security) — complete.

## Completed phases

Phase 0 (Scaffold and triage) — complete.

## Current implementation status

Phase 0:
- Monorepo created; legacy app moved to `legacy/vite-app` via `git mv`
- `apps/web` (Next.js scaffold) and `apps/api` (FastAPI scaffold) scaffolded
- `docker-compose.yml`, CI skeleton, ADRs, `.env.example`s, `PROGRESS.md` and `HUMAN_TODO.md` created
- `apps/api/Dockerfile` added

Phase 1:
- Fixed invite/session binding vulnerabilities (claim_invite validates session_id, guest_id NULL check, claimed_by binding)
- Added `claimed_by` column to Invite model + migration 0002
- Added `require_role` dependency aligned with ADR 0003
- Added rate limiting for invite creation and join attempts
- Implemented WebSocket endpoint `/ws/sessions/{session_id}` with snapshot-on-connect, versioned messages, heartbeats, ConnectionHub
- Fixed UUID→String ID types for SQLite compatibility
- Fixed name shadowing bug in sessions.py (route handler vs CRUD function)
- Implemented authorization matrix tests (7 tests passing) covering every endpoint × role
- Added endpoint coverage test (fails if registered route has no matrix entry)
- Fixed datetime handling for SQLite compatibility

## Files changed

Phase 0:
- `legacy/vite-app/*` (moved from repo root via `git mv`)
- `apps/web/*` (new scaffold: Next.js, TS strict, Tailwind, Vitest, ESLint flat config)
- `apps/api/*` (new scaffold: FastAPI, SQLAlchemy 2 async, Alembic, PyJWT, pydantic-settings)
- root: `.gitignore`, `.env.example`, `docker-compose.yml`, `README.md`, `PROGRESS.md`, `HUMAN_TODO.md`
- `.github/workflows/ci.yml`
- `docs/adr/*` (0001, 0002, 0003)
- `apps/api/Dockerfile`

Phase 1:
- `apps/api/app/db/models.py` (String IDs, claimed_by on Invite)
- `apps/api/app/db/crud.py` (claim_invite with session binding, audit JSON serialization)
- `apps/api/app/core/deps.py` (require_role, removed UUID conversion)
- `apps/api/app/core/rate_limit.py` (NEW)
- `apps/api/app/api/sessions.py` (fixed name shadowing, rate limiting on join)
- `apps/api/app/api/invites.py` (rate limiting on invite creation, removed UUID conversion)
- `apps/api/app/api/websocket.py` (NEW - WebSocket endpoint)
- `apps/api/app/main.py` (added websocket router)
- `apps/api/migrations/versions/0002_add_claimed_by_to_invites.py` (NEW)
- `apps/api/pyproject.toml` (packages.find config)
- `apps/api/tests/__init__.py` (NEW)
- `apps/api/tests/conftest.py` (NEW - sync fixtures with anyio.run)
- `apps/api/tests/test_auth_matrix.py` (NEW - authorization matrix tests)

## Tests executed

- `python -m pytest tests/` — 7 passed, 0 failed
- `ruff check .` — 40 remaining (mostly B008 FastAPI pattern, BLE001, S110 — acceptable)
- `mypy app` — Success: no issues found

## Test results

All 7 authorization matrix tests pass:
- test_authorization_matrix (50+ endpoint×role assertions)
- test_join_guest_takeover_prevention
- test_invite_bound_to_session
- test_expired_invite_rejected
- test_revoked_invite_rejected
- test_every_registered_endpoint_has_matrix_entry
- test_matrix_has_no_undefined_endpoints

## Known limitations

- Docker is unavailable in this environment; `docker compose up` acceptance is unverified
- `apps/web` is a scaffold; product features arrive in later phases
- No `apps/api/.env` file exists (only `.env.example`); local development requires copying `.env.example` to `.env`
- WebSocket endpoint is implemented but not yet tested (requires client-side testing)

## Next actions

Phase 1 complete. Ready for Phase 2 (road graph and custom A* routing engine).

# PROGRESS

## Current phase

Phase 0 (Scaffold and triage) — complete.

## Completed phases

None.

## Current implementation status

Monorepo created; legacy app moved to `legacy/vite-app` via `git mv`; `apps/web` (Next.js scaffold) and `apps/api` (FastAPI scaffold) scaffolded; `docker-compose.yml`, CI skeleton, ADRs, `.env.example`s, `PROGRESS.md` and `HUMAN_TODO.md` created; `apps/api/Dockerfile` added.

## Files changed

Phase 0:
- `legacy/vite-app/*` (moved from repo root via `git mv`)
- `apps/web/*` (new scaffold: Next.js, TS strict, Tailwind, Vitest, ESLint flat config)
- `apps/api/*` (new scaffold: FastAPI, SQLAlchemy 2 async, Alembic, PyJWT, pydantic-settings)
- root: `.gitignore`, `.env.example`, `docker-compose.yml`, `README.md`, `PROGRESS.md`, `HUMAN_TODO.md`
- `.github/workflows/ci.yml`
- `docs/adr/*` (0001, 0002, 0003)

## Tests executed

None yet (no tests written for Phase 0 scaffold).

## Test results

Not executed.

## Remaining work

Phase 1: Implement authorization matrix, fix invite/session binding, add rate limiting, implement WebSocket endpoint, add comprehensive security tests, update PROGRESS.md, commit Phase 1 changes.

## Known limitations

- Docker is unavailable in this environment; `docker compose up` acceptance is unverified (Dockerfile written statically, docker-compose.yml verified statically).
- `apps/web` is a scaffold; product features arrive in later phases.
- No `apps/api/.env` file exists (only `.env.example`); local development requires copying `.env.example` to `.env`.

## Next actions

Start Phase 1 implementation.

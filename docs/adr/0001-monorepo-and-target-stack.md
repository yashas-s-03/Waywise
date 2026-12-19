# ADR 0001: Monorepo and target stack

- Status: Accepted
- Date: 2026-12-18

## Context

The master prompt (SmartNavigation_Agent_Prompt_v2) plus the stack override require the legacy Vite/React/Firebase app to be transformed into a serious engineering project. The stack override states: Frontend = Next.js (current stable, App Router) + TypeScript strict + Tailwind; Backend = FastAPI (the only backend); Database = PostgreSQL (SQLAlchemy 2 + Alembic); no Firebase.

## Decision

- Monorepo layout: `apps/web` (Next.js), `apps/api` (FastAPI), `packages/contracts` (generated types), `legacy/vite-app` (original app, read-only until Next editor parity).
- Web stack: Next.js 16.5.3, React 19.3.1, TypeScript 7.1.2 (strict), Tailwind CSS 4.3.5 (via `@tailwindcss/postcss`), Vitest 5.1.2, ESLint 10.17.0 (flat config, typescript-eslint 8.76.0).
- API stack: FastAPI 0.168.3, uvicorn 0.58.0, Pydantic 2.14.4, pydantic-settings 2.16.4, SQLAlchemy 2.1.10, Alembic 1.20.1, PyJWT 2.15.1, pytest 9.2.0, ruff 0.17.8, mypy 2.5.0.
- Node >= 20.9.0 is required by Next.js 16 (Node v24.22.1 used in this environment). Python 3.14.10 is available in this environment.

## Alternatives considered

- Keep the Vite SPA: rejected — the stack override explicitly changes the frontend target.
- Single-package repo: rejected — the override requires a monorepo.

## Consequences

- The legacy app is preserved at `legacy/vite-app` via `git mv` (history preserved).
- All web tooling uses the flat ESLint config (the old `--ext` flag is not used).

#!/usr/bin/env bash
# Local-only Playwright API server: reset the throwaway test database, create
# the schema from migrations, and run the API against the fixture road graph.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"

cd "$ROOT"
./scripts/test_db.sh

export ENV="test"
export DATABASE_URL="postgresql+asyncpg://waywise_test:waywise_test@localhost:5433/waywise_test"
export GRAPH_PATH="$ROOT/apps/api/tests/fixtures/fixture_graph.npz"
export JWT_SECRET="waywise-local-e2e-secret-key-that-is-thirty-two-bytes!!"
export JWT_EXPIRE_MINUTES="30"
export INVITE_EXPIRE_MINUTES="1440"
export CORS_ORIGINS="http://localhost:3000"
export ROUTE_EXECUTION="thread"
export ROUTE_WORKERS="1"
export ROUTE_MAX_CONCURRENCY="1"
export TRUSTED_PROXIES=""

cd "$ROOT/apps/api"
.venv/bin/python - <<'PY'
import os
from sqlalchemy import create_engine, text

url = os.environ["DATABASE_URL"].replace("+asyncpg", "+psycopg")
engine = create_engine(url)
with engine.begin() as connection:
    tables = connection.execute(
        text(
            "SELECT tablename FROM pg_tables "
            "WHERE schemaname = 'public'"
        )
    ).scalars().all()
    for table in tables:
        connection.execute(text(f'DROP TABLE IF EXISTS "{table}" CASCADE'))
engine.dispose()
PY

.venv/bin/alembic upgrade head
exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000

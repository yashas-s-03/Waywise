#!/usr/bin/env bash
# Start or reuse the throwaway PostgreSQL database used by the API tests.
#
# The container is named waywise-pg, publishes PostgreSQL on localhost:5433,
# and uses the same throwaway credentials as apps/api/tests/conftest.py:
# role/password/database waywise_test. The test role is deliberately reduced
# to CREATEDB (not superuser) so the migration test can create and drop its
# own throwaway database without relying on an admin role.
set -euo pipefail

CONTAINER_NAME="waywise-pg"
HOST_PORT="5433"
DB_USER="waywise_test"
DB_PASSWORD="waywise_test"
DB_NAME="waywise_test"
BOOTSTRAP_USER="bootstrap"
IMAGE="${TEST_DB_IMAGE:-docker.io/library/postgres:16}"

die() {
  echo "error: $*" >&2
  exit 1
}

# Prefer a runtime that already has the container (docker and podman have
# separate container namespaces), then fall back to whichever is available.
RUNTIME=""
for candidate in docker podman; do
  if command -v "$candidate" >/dev/null 2>&1 && "$candidate" info >/dev/null 2>&1; then
    if "$candidate" container inspect "$CONTAINER_NAME" >/dev/null 2>&1; then
      RUNTIME="$candidate"
      break
    fi
  fi
done
if [ -z "$RUNTIME" ]; then
  for candidate in docker podman; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" info >/dev/null 2>&1; then
      RUNTIME="$candidate"
      break
    fi
  done
fi
[ -n "$RUNTIME" ] || die "neither docker nor podman is available"

if "$RUNTIME" container inspect "$CONTAINER_NAME" >/dev/null 2>&1; then
  echo "Reusing existing container '$CONTAINER_NAME' ($RUNTIME)."
  if [ "$("$RUNTIME" inspect --format '{{.State.Running}}' "$CONTAINER_NAME")" != "true" ]; then
    echo "Starting stopped container..."
    "$RUNTIME" start "$CONTAINER_NAME" >/dev/null \
      || die "failed to start '$CONTAINER_NAME' (is port $HOST_PORT already in use?)"
  fi
else
  echo "Creating container '$CONTAINER_NAME' from $IMAGE..."
  # The bootstrap role is only used to initialize the cluster. Its password
  # is random, cleared after setup, and the role is disabled for login below.
  BOOTSTRAP_PASSWORD="$(od -An -tx1 -N16 /dev/urandom | tr -d ' \n')"
  "$RUNTIME" run -d --name "$CONTAINER_NAME" \
    -e POSTGRES_USER="$BOOTSTRAP_USER" \
    -e POSTGRES_PASSWORD="$BOOTSTRAP_PASSWORD" \
    -e POSTGRES_DB="$DB_NAME" \
    -p "${HOST_PORT}:5432" \
    "$IMAGE" >/dev/null \
    || die "failed to start '$CONTAINER_NAME' (is port $HOST_PORT already in use?)"
fi

# A reused container must publish the port the tests connect to.
port_mapping=$("$RUNTIME" port "$CONTAINER_NAME" 5432/tcp 2>/dev/null || true)
if ! grep -q ":${HOST_PORT}\$" <<<"$port_mapping"; then
  die "container '$CONTAINER_NAME' does not publish port $HOST_PORT (found: ${port_mapping:-none}); remove it with '$RUNTIME rm -f -v $CONTAINER_NAME' and rerun"
fi

echo "Waiting for PostgreSQL to accept connections..."
ready="false"
for _ in $(seq 1 60); do
  if [ "$("$RUNTIME" inspect --format '{{.State.Running}}' "$CONTAINER_NAME")" != "true" ]; then
    "$RUNTIME" logs --tail 30 "$CONTAINER_NAME" >&2 || true
    die "container '$CONTAINER_NAME' exited during startup"
  fi
  # Check TCP so the entrypoint's temporary Unix-socket-only init server is
  # not mistaken for the final server.
  if "$RUNTIME" exec "$CONTAINER_NAME" pg_isready -h 127.0.0.1 -p 5432 \
      -U "$BOOTSTRAP_USER" -d postgres >/dev/null 2>&1; then
    ready="true"
    break
  fi
  sleep 1
done
if [ "$ready" != "true" ]; then
  "$RUNTIME" logs --tail 30 "$CONTAINER_NAME" >&2 || true
  die "PostgreSQL did not become ready within 60 seconds"
fi

# A fresh container has a login-capable bootstrap superuser. After setup the
# bootstrap role is NOLOGIN, so subsequent runs use the test role instead.
if "$RUNTIME" exec "$CONTAINER_NAME" psql -U "$BOOTSTRAP_USER" -d postgres \
    -tAc 'SELECT 1' >/dev/null 2>&1; then
  ADMIN_USER="$BOOTSTRAP_USER"
elif "$RUNTIME" exec "$CONTAINER_NAME" psql -U "$DB_USER" -d postgres \
    -tAc 'SELECT 1' >/dev/null 2>&1; then
  ADMIN_USER="$DB_USER"
else
  die "cannot connect as '$BOOTSTRAP_USER' or '$DB_USER'; remove the container with '$RUNTIME rm -f -v $CONTAINER_NAME' and rerun"
fi

admin_psql() {
  "$RUNTIME" exec "$CONTAINER_NAME" psql -U "$ADMIN_USER" -d postgres "$@"
}

if [ "$ADMIN_USER" = "$BOOTSTRAP_USER" ]; then
  # First run (or a run that previously stopped before locking the bootstrap
  # role): create the test role and give it exactly CREATEDB.
  "$RUNTIME" exec -i "$CONTAINER_NAME" psql -v ON_ERROR_STOP=1 -U "$ADMIN_USER" -d postgres >/dev/null <<'SQL'
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'waywise_test') THEN
    CREATE ROLE waywise_test LOGIN PASSWORD 'waywise_test' CREATEDB;
  END IF;
END
$$;
ALTER ROLE waywise_test LOGIN PASSWORD 'waywise_test' CREATEDB NOSUPERUSER NOCREATEROLE NOREPLICATION NOBYPASSRLS;
SQL

  db_owner="$(admin_psql -tAc "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = '$DB_NAME'" | tr -d '[:space:]')"
  if [ -z "$db_owner" ]; then
    admin_psql -v ON_ERROR_STOP=1 -c "CREATE DATABASE $DB_NAME OWNER $DB_USER" >/dev/null
  elif [ "$db_owner" != "$DB_USER" ]; then
    admin_psql -v ON_ERROR_STOP=1 -c "ALTER DATABASE $DB_NAME OWNER TO $DB_USER" >/dev/null
  fi
else
  # Reused container: the bootstrap role is already locked. Verify that the
  # test role is still the CREATEDB-only login role the suite expects.
  role_state="$(admin_psql -tAc "SELECT rolsuper::int || ':' || rolcreatedb::int || ':' || rolcanlogin::int || ':' || rolcreaterole::int || ':' || rolreplication::int || ':' || rolbypassrls::int FROM pg_roles WHERE rolname = '$DB_USER'" | tr -d '[:space:]')"
  if [ "$role_state" != "0:1:1:0:0:0" ]; then
    die "role '$DB_USER' has unexpected attributes (expected only CREATEDB with login; found '${role_state:-missing}'); remove the container with '$RUNTIME rm -f -v $CONTAINER_NAME' and rerun"
  fi
  # Local socket access is trusted, so a stale password can be repaired
  # without needing the bootstrap superuser.
  admin_psql -v ON_ERROR_STOP=1 -c "ALTER ROLE $DB_USER PASSWORD '$DB_PASSWORD'" >/dev/null

  db_owner="$(admin_psql -tAc "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = '$DB_NAME'" | tr -d '[:space:]')"
  if [ -z "$db_owner" ]; then
    admin_psql -v ON_ERROR_STOP=1 -c "CREATE DATABASE $DB_NAME OWNER $DB_USER" >/dev/null
  elif [ "$db_owner" != "$DB_USER" ]; then
    die "database '$DB_NAME' is owned by '$db_owner', expected '$DB_USER'; remove the container with '$RUNTIME rm -f -v $CONTAINER_NAME' and rerun"
  fi
fi

# Verify the same TCP/password path the tests use.
if ! "$RUNTIME" exec -e PGPASSWORD="$DB_PASSWORD" "$CONTAINER_NAME" \
    psql -h 127.0.0.1 -U "$DB_USER" -d "$DB_NAME" -tAc 'SELECT 1' >/dev/null; then
  die "could not connect to '$DB_NAME' as '$DB_USER' over TCP; remove the container with '$RUNTIME rm -f -v $CONTAINER_NAME' and rerun"
fi

if [ "$ADMIN_USER" = "$BOOTSTRAP_USER" ]; then
  # Lock the initialization role: no password and no login. The test role is
  # now the only login role in the container.
  admin_psql -v ON_ERROR_STOP=1 -c "ALTER ROLE $BOOTSTRAP_USER PASSWORD NULL" >/dev/null
  admin_psql -v ON_ERROR_STOP=1 -c "ALTER ROLE $BOOTSTRAP_USER NOLOGIN" >/dev/null
  ADMIN_USER="$DB_USER"
fi

login_roles="$(admin_psql -tAc "SELECT rolname FROM pg_roles WHERE rolcanlogin AND rolname !~ '^pg_' ORDER BY rolname" | tr -d '[:space:]')"
if [ "$login_roles" != "$DB_USER" ]; then
  die "expected '$DB_USER' to be the only login role, found '${login_roles:-none}'; remove the container with '$RUNTIME rm -f -v $CONTAINER_NAME' and rerun"
fi

echo
echo "PostgreSQL test database is ready."
echo "  URL: postgresql+asyncpg://${DB_USER}:${DB_PASSWORD}@localhost:${HOST_PORT}/${DB_NAME}"
echo "  Role: ${DB_USER} (CREATEDB, not superuser)"
echo
echo "Run the API tests from apps/api:"
echo "  .venv/bin/python -m pytest -q --timeout=30"
echo
echo "Stop the container:"
echo "  $RUNTIME stop $CONTAINER_NAME"
echo "Remove it and its data:"
echo "  $RUNTIME rm -f -v $CONTAINER_NAME"

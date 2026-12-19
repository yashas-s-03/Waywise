"""Alembic migration test on a throwaway database.

The test creates its own database, runs ``alembic upgrade head`` against it,
verifies the resulting schema, then terminates connections and drops it. The
shared ``waywise_test`` database is never migrated or modified.
"""

import os
import subprocess
import sys
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.rows import dict_row
from sqlalchemy.engine import make_url

TEST_DATABASE_URL = os.environ["DATABASE_URL"]
API_ROOT = Path(__file__).resolve().parents[1]

EXPECTED_TABLES = {"users", "sessions", "invites", "audit_events", "alembic_version"}
EXPECTED_HEAD = "0002"


def _admin_dsn() -> str:
    configured = os.environ.get("TEST_ADMIN_DATABASE_URL")
    if configured:
        return configured
    base = make_url(TEST_DATABASE_URL)
    return f"postgresql://postgres:postgres@{base.host}:{base.port}/postgres"


def test_alembic_upgrade_head_on_fresh_database() -> None:
    base = make_url(TEST_DATABASE_URL)
    database_name = f"waywise_mig_{uuid.uuid4().hex[:10]}"
    assert database_name != base.database, "refusing to migrate the shared test database"

    temp_asyncpg_url = base.set(database=database_name).render_as_string(
        hide_password=False
    )
    temp_psycopg_url = base.set(database=database_name, drivername="postgresql")
    temp_psycopg_dsn = temp_psycopg_url.render_as_string(hide_password=False)

    # The test credentials connect to the temp database, so grant them
    # ownership of it (the admin role may be a different superuser).
    owner = base.username or "postgres"

    with psycopg.connect(_admin_dsn(), autocommit=True) as admin:
        admin.execute(
            sql.SQL("CREATE DATABASE {} OWNER {}").format(
                sql.Identifier(database_name), sql.Identifier(owner)
            )
        )
        try:
            result = subprocess.run(
                [sys.executable, "-m", "alembic", "upgrade", "head"],
                cwd=API_ROOT,
                env={**os.environ, "DATABASE_URL": temp_asyncpg_url, "ENV": "test"},
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            assert result.returncode == 0, (
                f"alembic upgrade head failed\n"
                f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
            )

            with psycopg.connect(temp_psycopg_dsn, row_factory=dict_row) as conn:
                tables = {
                    row["tablename"]
                    for row in conn.execute(
                        "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
                    )
                }
                assert EXPECTED_TABLES <= tables, f"missing tables: {EXPECTED_TABLES - tables}"

                version = conn.execute(
                    "SELECT version_num FROM alembic_version"
                ).fetchone()["version_num"]
                assert version == EXPECTED_HEAD

                invite_columns = {
                    row["column_name"]
                    for row in conn.execute(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_name = 'invites'"
                    )
                }
                assert "claimed_by" in invite_columns
        finally:
            admin.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = %s AND pid <> pg_backend_pid()",
                (database_name,),
            )
            admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {}").format(
                    sql.Identifier(database_name)
                )
            )


@pytest.mark.parametrize("revision", ["0001", "0002"])
def test_each_migration_is_reachable(revision: str) -> None:
    """The expected revisions exist on disk (guards against a deleted migration)."""
    versions_dir = API_ROOT / "migrations" / "versions"
    contents = "\n".join(
        path.read_text(encoding="utf-8") for path in versions_dir.glob("*.py")
    )
    assert f'revision = "{revision}"' in contents

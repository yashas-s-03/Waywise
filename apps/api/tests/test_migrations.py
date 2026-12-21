"""Alembic migration test on a throwaway database.

The test creates its own database, runs ``alembic upgrade head`` against it,
verifies the resulting schema, then terminates connections and drops it. The
shared ``waywise_test`` database is never migrated or modified.

The throwaway database is created with the credentials from ``DATABASE_URL``;
that role only needs CREATEDB. Set ``MIGRATION_ADMIN_DSN`` to a
psycopg-compatible ``postgresql://`` DSN to use a different admin connection.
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

EXPECTED_TABLES = {
    "users",
    "sessions",
    "invites",
    "audit_events",
    "closures",
    "proposals",
    "alembic_version",
}
EXPECTED_HEAD = "0003"


def _admin_dsn() -> str:
    """Connection used only to create and drop the throwaway database.

    The default is the test role from ``TEST_DATABASE_URL`` (which needs
    CREATEDB). ``MIGRATION_ADMIN_DSN`` overrides it when a separate admin
    connection is required; that role must be able to ``SET ROLE`` to the
    test role, or be a superuser.
    """
    configured = os.environ.get("MIGRATION_ADMIN_DSN")
    if configured:
        return configured
    base = make_url(TEST_DATABASE_URL)
    return base.set(drivername="postgresql", database="postgres").render_as_string(
        hide_password=False
    )


def test_alembic_upgrade_head_on_fresh_database() -> None:
    base = make_url(TEST_DATABASE_URL)
    database_name = f"waywise_mig_{uuid.uuid4().hex[:10]}"
    assert database_name != base.database, "refusing to migrate the shared test database"

    temp_asyncpg_url = base.set(database=database_name).render_as_string(
        hide_password=False
    )
    temp_psycopg_url = base.set(database=database_name, drivername="postgresql")
    temp_psycopg_dsn = temp_psycopg_url.render_as_string(hide_password=False)

    # The test credentials connect to the temp database, so make that role
    # its owner. The admin connection only needs CREATEDB (or must be able to
    # SET ROLE to the test role when MIGRATION_ADMIN_DSN is used).
    owner = base.username
    if owner is None:
        raise RuntimeError("TEST_DATABASE_URL must include a username")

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

                session_columns = {
                    row["column_name"]
                    for row in conn.execute(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_name = 'sessions'"
                    )
                }
                assert {
                    "auto_accept_host_proposals",
                    "proposal_seq",
                    "active_proposal_id",
                } <= session_columns

                proposal_indexes = {
                    row["indexname"]: row["indexdef"]
                    for row in conn.execute(
                        "SELECT indexname, indexdef FROM pg_indexes "
                        "WHERE schemaname = 'public' AND tablename = 'proposals'"
                    )
                }
                pending_index = proposal_indexes.get(
                    "uq_proposals_one_pending_per_session"
                )
                assert pending_index is not None
                assert "UNIQUE" in pending_index
                assert "WHERE" in pending_index and "pending" in pending_index
                assert "uq_proposals_session_seq" in proposal_indexes
                closure_indexes = {
                    row["indexname"]
                    for row in conn.execute(
                        "SELECT indexname FROM pg_indexes "
                        "WHERE schemaname = 'public' AND tablename = 'closures'"
                    )
                }
                assert "ix_closures_session_id" in closure_indexes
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


@pytest.mark.parametrize("revision", ["0001", "0002", "0003"])
def test_each_migration_is_reachable(revision: str) -> None:
    """The expected revisions exist on disk (guards against a deleted migration)."""
    versions_dir = API_ROOT / "migrations" / "versions"
    contents = "\n".join(
        path.read_text(encoding="utf-8") for path in versions_dir.glob("*.py")
    )
    assert f'revision = "{revision}"' in contents

"""Shared fixtures for the PostgreSQL tests. No network beyond the local database server.

The tests need a PostgreSQL server they may create a database on. ``CEI_TEST_DATABASE_URL``
names an administrative connection (default ``postgresql://cei@127.0.0.1:55432/postgres``,
the cluster started by ``scripts/pg_local.sh start``). If ``psycopg`` is not installed or no
server answers, every test that asks for a database fixture is SKIPPED with the reason.

Fixtures:

``pg_database_url`` (session)
    Creates a uniquely named database, applies ``db/migrations``, yields its URL and drops
    the database afterwards. Never the development database.
``pg_url`` (function)
    The same URL after emptying the data tables. Reference rows that the migrations seed
    (``variable``, ``season``, the seeded ``source`` rows) are kept.
``pg_conn`` (function)
    An open psycopg connection to the clean database, ``TIME ZONE 'UTC'``, not autocommit.
``pg_store`` (function)
    A ``PgStore`` (``data_origin='real'``) on the clean database.
"""
from __future__ import annotations

import os
from pathlib import Path
import uuid

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TEST_DATABASE_URL_ENV = "CEI_TEST_DATABASE_URL"
DEFAULT_ADMIN_URL = "postgresql://cei@127.0.0.1:55432/postgres"
# Emptied before each test; CASCADE also empties scene_check/_feature/_condition/_tide_change.
DATA_TABLES = ("cei.scene", "cei.observation", "cei.raw_file", "cei.station", "cei.ingest_run")


def _where(url: str) -> str:
    """host:port of a connection string, for messages. Never the string itself."""
    from psycopg.conninfo import conninfo_to_dict
    try:
        info = conninfo_to_dict(url)
    except Exception:
        return "the configured server"
    return f"{info.get('host', 'localhost')}:{info.get('port', 5432)}"


def _with_database(url: str, name: str) -> str:
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    return make_conninfo(**{**conninfo_to_dict(url), "dbname": name})


@pytest.fixture(scope="session")
def _pg_test_database():
    """(url, seeded source ids) of the temporary database; use ``pg_database_url`` / ``pg_url``."""
    psycopg = pytest.importorskip("psycopg", reason="psycopg is not installed (pip install '.[pg]')")
    from psycopg import sql
    from estuary_intelligence.pg.migrate import migrate

    admin_url = os.environ.get(TEST_DATABASE_URL_ENV) or DEFAULT_ADMIN_URL
    try:
        admin = psycopg.connect(admin_url, autocommit=True, connect_timeout=5)
    except psycopg.Error as exc:
        pytest.skip(f"no PostgreSQL server reachable at {_where(admin_url)} ({type(exc).__name__}); "
                    f"start one with scripts/pg_local.sh start or set {TEST_DATABASE_URL_ENV}")
    name = f"cei_test_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    try:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    except psycopg.Error as exc:
        admin.close()
        pytest.skip(f"cannot create a test database on {_where(admin_url)} ({type(exc).__name__})")
    url = _with_database(admin_url, name)
    try:
        migrate(url, out=lambda text: None)
        with psycopg.connect(url, autocommit=True) as conn:
            seeded = [row[0] for row in conn.execute("SELECT source_id FROM cei.source")]
        yield url, seeded
    finally:
        admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
        admin.close()


@pytest.fixture(scope="session")
def pg_database_url(_pg_test_database) -> str:
    """URL of the migrated temporary database. Not cleaned between tests; prefer ``pg_url``."""
    return _pg_test_database[0]


@pytest.fixture
def pg_url(_pg_test_database) -> str:
    """URL of the test database with the data tables emptied (seeded reference rows kept)."""
    import psycopg

    url, seeded_sources = _pg_test_database
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(f"TRUNCATE {', '.join(DATA_TABLES)} RESTART IDENTITY CASCADE")
        conn.execute("DELETE FROM cei.source WHERE NOT (source_id = ANY(%s))", (seeded_sources,))
    return url


@pytest.fixture
def pg_conn(pg_url):
    from estuary_intelligence.pg.store import connect

    conn = connect(pg_url, application_name="cei-tests")
    yield conn
    conn.close()


@pytest.fixture
def pg_store(pg_url):
    from estuary_intelligence.pg.store import PgStore

    store = PgStore(pg_url)
    yield store
    store.close()


def counts(conn, *tables: str) -> dict[str, int]:
    """Row counts of ``cei`` tables, for before/after comparisons."""
    out = {}
    for table in tables:
        out[table] = conn.execute(f"SELECT count(*) FROM cei.{table}").fetchone()[0]
    conn.rollback()
    return out

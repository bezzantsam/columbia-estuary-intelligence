"""Fixtures for the read-layer tests (query, API contract, validation).

A helper module imported explicitly by the three test modules; it is deliberately not a
second ``conftest.py``. It creates uniquely named temporary databases on the server named
by ``CEI_TEST_DATABASE_URL`` (default: the local development cluster started by
``scripts/pg_local.sh``, trust authentication, no password), applies the migrations with
``migrate()``, loads ``db/seeds/synthetic_seed.sql`` and drops the database afterwards.

Every row the tests read is SYNTHETIC seed data. If no server is reachable the tests are
skipped with the reason.
"""
from __future__ import annotations

import io
import json
import os
import uuid
from urllib.parse import urlsplit, urlunsplit

import pytest

DEFAULT_ADMIN_URL = "postgresql://cei@127.0.0.1:55432/postgres"
ADMIN_URL_ENV = "CEI_TEST_DATABASE_URL"

SCENE_A = "SYNTHETIC_SEED_PS_20260701_A"
SCENE_B = "SYNTHETIC_SEED_PS_20260702_B"
SCENE_C = "SYNTHETIC_SEED_PS_20261130_C"
SCENE_D = "SYNTHETIC_SEED_S2_20260703_D"
ACQUISITION_ORDER = [SCENE_A, SCENE_B, SCENE_D, SCENE_C]


def _admin_url() -> str:
    return os.environ.get(ADMIN_URL_ENV) or DEFAULT_ADMIN_URL


def _with_database(url: str, name: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, "/" + name, parts.query, parts.fragment))


def _admin_connection():
    psycopg = pytest.importorskip("psycopg")
    try:
        return psycopg.connect(_admin_url(), autocommit=True, connect_timeout=5)
    except psycopg.Error as exc:
        pytest.skip(f"no PostgreSQL server reachable through {ADMIN_URL_ENV} or the local default "
                    f"({type(exc).__name__}); start one with scripts/pg_local.sh start")


def create_seeded_database() -> str:
    """Create a temporary database with migrations and the synthetic seed; return its URL."""
    from psycopg import sql

    from estuary_intelligence.pg.migrate import DEFAULT_SEED, connect, migrate, run_sql_file

    name = f"cei_test_read_{uuid.uuid4().hex[:12]}"
    admin = _admin_connection()
    try:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    finally:
        admin.close()
    url = _with_database(_admin_url(), name)
    migrate(url, out=lambda text: None)
    conn = connect(url)
    try:
        run_sql_file(conn, DEFAULT_SEED)
    finally:
        conn.close()
    return url


def drop_database(url: str) -> None:
    from psycopg import sql

    name = urlsplit(url).path.lstrip("/")
    assert name.startswith("cei_test_read_"), "refusing to drop a database this module did not create"
    admin = _admin_connection()
    try:
        admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
    finally:
        admin.close()


@pytest.fixture(scope="module")
def seeded_url():
    """URL of a migrated, seeded temporary database shared by one test module (read-only use)."""
    url = create_seeded_database()
    yield url
    drop_database(url)


@pytest.fixture
def scratch_url():
    """URL of a migrated, seeded temporary database for one test that changes data."""
    url = create_seeded_database()
    yield url
    drop_database(url)


@pytest.fixture
def ro_conn(seeded_url):
    """Read-only connection as the query layer opens it."""
    from estuary_intelligence.pg.query import connect_readonly

    conn = connect_readonly(seeded_url)
    yield conn
    conn.rollback()
    conn.close()


@pytest.fixture
def sql_conn(seeded_url):
    """Plain connection for independent SQL in assertions; always rolled back."""
    import psycopg

    conn = psycopg.connect(seeded_url)
    yield conn
    conn.rollback()
    conn.close()


def table_counts(url: str) -> dict[str, int]:
    """Row count of every table in schema cei (to prove a request changed nothing)."""
    import psycopg
    from psycopg import sql

    with psycopg.connect(url) as conn:
        names = [row[0] for row in conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'cei' ORDER BY tablename")]
        return {name: conn.execute(sql.SQL("SELECT count(*) FROM cei.{}").format(sql.Identifier(name))).fetchone()[0]
                for name in names}


class Response:
    def __init__(self, status: str, headers: list[tuple[str, str]], body: bytes):
        self.status_line = status
        self.status = int(status.split(" ", 1)[0])
        self.headers = {key.lower(): value for key, value in headers}
        self.body = body

    @property
    def text(self) -> str:                       # only when asked for: a picture is not text
        return self.body.decode("utf-8")

    def json(self):
        return json.loads(self.text)


def call(app, path: str, query: str = "", method: str = "GET") -> Response:
    """Call a WSGI application directly; no socket is opened."""
    captured = {}

    def start_response(status, headers, exc_info=None):
        captured["status"], captured["headers"] = status, headers

    environ = {
        "REQUEST_METHOD": method, "SCRIPT_NAME": "", "PATH_INFO": path, "QUERY_STRING": query,
        "SERVER_NAME": "testserver", "SERVER_PORT": "80", "SERVER_PROTOCOL": "HTTP/1.1",
        "wsgi.version": (1, 0), "wsgi.url_scheme": "http", "wsgi.input": io.BytesIO(b""),
        "wsgi.errors": io.StringIO(), "wsgi.multithread": False, "wsgi.multiprocess": False,
        "wsgi.run_once": False, "CONTENT_LENGTH": "0",
    }
    body = b"".join(app(environ, start_response))
    response = Response(captured["status"], captured["headers"], body)
    response.errors = environ["wsgi.errors"].getvalue()
    return response

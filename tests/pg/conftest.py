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
``seeded_pg_url`` (function)
    The clean database with ``db/seeds/synthetic_seed.sql`` loaded (SYNTHETIC rows only).
``database_factory`` (function)
    ``database_factory(migrated=False)`` creates one more uniquely named database (empty, or
    with the migrations applied) and returns its URL; all of them are dropped after the test.
    For tests that must start from nothing or that would disturb the shared database.

``reviews_file`` (function, used by every test here)
    Where ``review`` writes and ``load-scenes`` reads in this test. Never ``results/scene_reviews.jsonl``,
    which holds the work of a person. A test that starts a process passes ``--reviews-file``.

Helpers (plain functions): ``counts``, ``load_seed``, ``run_fixture_ingest``.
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


@pytest.fixture(scope="session", autouse=True)
def _no_test_sees_the_real_reviews(tmp_path_factory):
    """For what runs before ``reviews_file``: fixtures of a module load scenes too."""
    from estuary_intelligence.pg import scenes

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(scenes, "REVIEWS_FILE", tmp_path_factory.mktemp("reviews") / "scene_reviews.jsonl")
        yield


@pytest.fixture(autouse=True)
def reviews_file(monkeypatch, tmp_path) -> Path:
    from estuary_intelligence.pg import scenes

    path = tmp_path / "scene_reviews.jsonl"
    monkeypatch.setattr(scenes, "REVIEWS_FILE", path)
    return path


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


# --- added for the schema, seed and end-to-end tests ---------------------------------------

def _admin_connection():
    """Autocommit connection to the administrative database, or SKIP with the reason."""
    psycopg = pytest.importorskip("psycopg", reason="psycopg is not installed (pip install '.[pg]')")
    admin_url = os.environ.get(TEST_DATABASE_URL_ENV) or DEFAULT_ADMIN_URL
    try:
        return admin_url, psycopg.connect(admin_url, autocommit=True, connect_timeout=5)
    except psycopg.Error as exc:
        pytest.skip(f"no PostgreSQL server reachable at {_where(admin_url)} ({type(exc).__name__}); "
                    f"start one with scripts/pg_local.sh start or set {TEST_DATABASE_URL_ENV}")


@pytest.fixture
def database_factory():
    """``make(migrated=False) -> url`` of a new temporary database; every one is dropped afterwards."""
    admin_url, admin = _admin_connection()         # first: skips when the driver or server is missing
    import psycopg
    from psycopg import sql
    from estuary_intelligence.pg.migrate import migrate

    names: list[str] = []

    def make(migrated: bool = False) -> str:
        name = f"cei_test_{os.getpid()}_{uuid.uuid4().hex[:8]}"
        try:
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        except psycopg.Error as exc:
            pytest.skip(f"cannot create a test database on {_where(admin_url)} ({type(exc).__name__})")
        names.append(name)
        url = _with_database(admin_url, name)
        if migrated:
            migrate(url, out=lambda text: None)
        return url

    try:
        yield make
    finally:
        for name in names:
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
        admin.close()


def load_seed(url: str) -> None:
    """Run ``db/seeds/synthetic_seed.sql`` (SYNTHETIC rows only) the way ``migrate --seed`` does."""
    from estuary_intelligence.pg.migrate import DEFAULT_SEED, connect, run_sql_file

    conn = connect(url)
    try:
        run_sql_file(conn, DEFAULT_SEED)
    finally:
        conn.close()


@pytest.fixture
def seeded_pg_url(pg_url) -> str:
    """The clean test database with the synthetic seed loaded."""
    load_seed(pg_url)
    return pg_url


# SYNTHETIC stub: an empty last page so the USGS cursor in the captured first page ends. No values.
_USGS_EMPTY_LAST_PAGE = b'{"type": "FeatureCollection", "features": [], "links": []}'
FIXTURE_INGEST_DAY = (2026, 11, 1)
FIXTURE_INGEST_CASES = ("water_level", "wind", "predictions", "usgs_continuous", "usgs_daily")


def run_fixture_ingest(store) -> dict:
    """Run the recorded NOAA CO-OPS and USGS fixtures through ``run_source`` into ``store``.

    Offline: every response is a captured file in ``tests/ingest/fixtures`` served by a fake
    session (the approach of ``tests/pg/test_store.py``). Returns ``{case: RunReport}``.
    """
    from datetime import date

    from estuary_intelligence.ingest.core import Fetcher, run_source
    from estuary_intelligence.ingest.sources.noaa_coops import NoaaCoops
    from estuary_intelligence.ingest.sources.usgs_waterdata import UsgsWaterData
    from ingest.conftest import FakeResponse, FakeSession, fixture_bytes

    station = "9439040"
    sources = {
        "water_level": lambda: NoaaCoops({(station, "water_level"): [("water_level", "v")]}),
        "wind": lambda: NoaaCoops({(station, "wind"): [("wind_speed", "s"), ("wind_direction", "d"),
                                                       ("wind_gust", "g")]}),
        "predictions": lambda: NoaaCoops({(station, "predictions"): [("water_level_predicted", "v")]}),
        "usgs_continuous": lambda: UsgsWaterData([("continuous", "USGS-14246900", "00060", None)]),
        "usgs_daily": lambda: UsgsWaterData([("daily", "USGS-14105700", "00060", "00003")]),
    }
    routes = {
        "water_level": [("product=water_level", FakeResponse(fixture_bytes("coops_water_level_9439040_20261101.json")))],
        "wind": [("product=wind", FakeResponse(fixture_bytes("coops_wind_9439040_20261101.json")))],
        "predictions": [("product=predictions",
                         FakeResponse(fixture_bytes("coops_predictions_9439040_20261101.json")))],
        "usgs_continuous": [("cursor=", FakeResponse(_USGS_EMPTY_LAST_PAGE)),
                            ("continuous/items",
                             FakeResponse(fixture_bytes("usgs_continuous_14246900_00060_page1.json")))],
        "usgs_daily": [("daily/items", FakeResponse(fixture_bytes("usgs_daily_14105700_00060.json")))],
    }
    day = date(*FIXTURE_INGEST_DAY)
    reports = {}
    for case in FIXTURE_INGEST_CASES:
        reports[case] = run_source(sources[case](), day, day, store,
                                   Fetcher(None, session=FakeSession(routes[case])))
    return reports

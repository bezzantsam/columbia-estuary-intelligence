"""Schema, migration and constraint tests for the PostgreSQL schema ``cei``.

Covers AC-01, AC-02, AC-04, AC-28 and FR-01, FR-02, FR-08, FR-09, FR-10, NFR-05, and turns the
manual checks of 2026-12-22 (``docs/iee505/working-papers/COLUMN_DICTIONARY.md`` section 10) into
automated ones.

Offline apart from the local database server. Every row these tests write is SYNTHETIC: ids
start with ``SYNTHETIC_TEST_``, ``data_origin`` is ``synthetic`` and ``quality_flag`` is
``SYNTHETIC``. The only rows labelled ``real`` are rows the database is expected to REFUSE.
Nothing is written to the development databases; see ``conftest.py``.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path
import re
import shutil
import threading
import time
import uuid

import pytest

from .conftest import REPO_ROOT

MIGRATIONS_DIR = REPO_ROOT / "db" / "migrations"
MIGRATION_FILES = sorted(path.name for path in MIGRATIONS_DIR.glob("*.sql"))

# FR-01: the nine tables it names, then the supporting tables it allows.
FR01_TABLES = {"source", "station", "variable", "ingest_run", "raw_file", "observation",
               "scene", "scene_feature", "scene_condition"}
SUPPORTING_TABLES = {"scene_check", "scene_tide_change", "season", "schema_migrations", "dataset_range",
                     "sqlite_copy"}
EXPECTED_VIEWS = {"observations_screened", "v_scene_conditions", "v_scene_nearest_observation",
                  "nwfsc_dungeness_per_tow"}
EXPECTED_FUNCTIONS = {"local_date", "season_of", "season_start_year", "nearest_observation"}

SRC = "SYNTHETIC_TEST_source"
RUN = "SYNTHETIC_TEST_run"
STATION = "SYNTHETIC_TEST_STATION_A"
SCENE = "SYNTHETIC_TEST_SCENE_1"
T0 = datetime(2026, 7, 1, 19, 0, tzinfo=timezone.utc)
SHA = hashlib.sha256(b"SYNTHETIC test label, not a file").hexdigest()


# --------------------------------------------------------------------------- helpers

def _insert(conn, table: str, row: dict, returning: str | None = None):
    from psycopg.types.json import Jsonb

    values = [Jsonb(v) if isinstance(v, (dict, list)) else v for v in row.values()]
    sql = (f"INSERT INTO cei.{table} ({', '.join(row)}) VALUES ({', '.join(['%s'] * len(row))})"
           + (f" RETURNING {returning}" if returning else ""))
    cur = conn.execute(sql, values)
    return cur.fetchone()[0] if returning else None


def _source(**over) -> dict:
    return {"source_id": SRC, "title": "SYNTHETIC test source (not a provider)", "data_origin": "synthetic", **over}


def _run(**over) -> dict:
    return {"run_id": RUN, "source_id": SRC, "mode": "backfill", "window_start": "2026-07-01",
            "window_end": "2026-07-01", "started_at_utc": T0, "finished_at_utc": T0 + timedelta(seconds=1),
            "status": "succeeded", "schema_version": "1.3", "data_origin": "synthetic", **over}


def _station(**over) -> dict:
    return {"source_id": SRC, "station_id": STATION, "name": "SYNTHETIC test station (not a real station)",
            "latitude": 46.2, "longitude": -123.8, "data_origin": "synthetic", **over}


def _observation(**over) -> dict:
    return {"source_id": SRC, "dataset": "synthetic_test", "station_id": STATION, "timestamp_utc": T0,
            "time_basis": "instant_utc", "variable": "water_level", "aggregation": "instantaneous",
            "value": 1.0, "unit": "m", "quality_flag": "SYNTHETIC", "run_id": RUN,
            "data_origin": "synthetic", **over}


def _scene(**over) -> dict:
    return {"provider": "planetscope", "provider_scene_id": SCENE, "acquired_utc": T0,
            "data_origin": "synthetic", "record_mode": "dry_run_synthetic",
            "aoi_geojson": {"type": "Polygon", "coordinates": []},
            "aoi_min_lon": -124.2, "aoi_min_lat": 46.1, "aoi_max_lon": -123.8, "aoi_max_lat": 46.4,
            "record_schema_version": "1.0", "load_run_id": RUN, **over}


def _condition(scene_id, **over) -> dict:
    return {"scene_id": scene_id, "variable": "water_level", "unit": "m", "source_id": SRC,
            "station_id": STATION, "record_key": "synthetic_test", "matched": True,
            "tolerance_minutes": 30.0, "matched_timestamp_utc": T0 + timedelta(minutes=3),
            "offset_minutes": 3.0, "value": 1.0, **over}


def _tide_change(scene_id, **over) -> dict:
    return {"scene_id": scene_id, "source_id": SRC, "station_id": STATION, "record_key": "synthetic_test",
            "lookback_hours": 3.0, "tolerance_minutes": 30.0, "at_timestamp_utc": T0, "at_value_m": 1.0,
            "before_timestamp_utc": T0 - timedelta(hours=3), "before_value_m": 1.5, "change_m": -0.5,
            "direction": "falling", **over}


def _feature(scene_id, **over) -> dict:
    return {"scene_id": scene_id, "feature_extent": "aoi", "pixel_count": 100, "water_pixel_count": 40, **over}


def _raw_file(**over) -> dict:
    return {"sha256": SHA, "source_id": SRC, "dataset": "synthetic_test", "request_url": "https://example.invalid/",
            "http_status": 200, "retrieved_at_utc": T0, "bytes": 10, "run_id": RUN, "observations": 0, **over}


def _copy_record(**over) -> dict:
    return {"run_id": RUN, "sqlite_run_ids": "{SYNTHETIC_TEST_sqlite_run}", **over}


@pytest.fixture
def base(pg_conn):
    """Committed SYNTHETIC parents (source, run, station, scene); returns ``(conn, scene_id)``."""
    _insert(pg_conn, "source", _source())
    _insert(pg_conn, "ingest_run", _run())
    _insert(pg_conn, "station", _station())
    scene_id = _insert(pg_conn, "scene", _scene(), returning="scene_id")
    pg_conn.commit()
    return pg_conn, scene_id


def _refused(conn, table: str, row: dict, *, at_commit: bool = False):
    """Run one INSERT that must fail; return the psycopg error. The transaction is rolled back."""
    import psycopg

    try:
        with pytest.raises(psycopg.Error) as caught:
            _insert(conn, table, row)
            if at_commit:
                conn.commit()
            else:
                # Deferred keys would otherwise hide a failure until COMMIT.
                conn.execute("SET CONSTRAINTS ALL IMMEDIATE")
    finally:
        conn.rollback()
    return caught.value


def _count(conn, table: str, where: str = "true", params=()) -> int:
    n = conn.execute(f"SELECT count(*) FROM cei.{table} WHERE {where}", params).fetchone()[0]
    conn.rollback()
    return n


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --------------------------------------------------------------------------- AC-01, AC-02, FR-10

def test_migrations_on_an_empty_database_create_the_schema_and_record_each_file_once(database_factory):
    """AC-01: nine FR-01 tables (and the supporting ones), views, functions, one bookkeeping row each."""
    import psycopg
    from estuary_intelligence.pg.migrate import migrate

    url = database_factory()
    with psycopg.connect(url) as conn:
        assert conn.execute("SELECT count(*) FROM pg_namespace WHERE nspname = 'cei'").fetchone()[0] == 0
    lines: list[str] = []
    applied = migrate(url, out=lines.append)
    assert applied == MIGRATION_FILES and len(MIGRATION_FILES) >= 5
    with psycopg.connect(url) as conn:
        tables = {r[0] for r in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'cei'")}
        views = {r[0] for r in conn.execute("SELECT viewname FROM pg_views WHERE schemaname = 'cei'")}
        functions = {r[0] for r in conn.execute(
            "SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'cei'")}
        recorded = conn.execute("SELECT filename, sha256 FROM cei.schema_migrations ORDER BY filename").fetchall()
    assert FR01_TABLES <= tables
    assert tables == FR01_TABLES | SUPPORTING_TABLES
    assert views == EXPECTED_VIEWS
    assert functions == EXPECTED_FUNCTIONS
    assert [name for name, _ in recorded] == MIGRATION_FILES          # every file, each once (primary key)
    assert dict(recorded) == {name: _sha256(MIGRATIONS_DIR / name) for name in MIGRATION_FILES}
    assert not any(url in line for line in lines)                    # the runner never prints the URL


def test_applying_the_migrations_again_is_a_no_op(database_factory):
    """AC-02: no error, nothing applied, nothing recorded twice, bookkeeping rows untouched."""
    import psycopg
    from estuary_intelligence.pg.migrate import migrate

    url = database_factory(migrated=True)
    with psycopg.connect(url) as conn:
        before = conn.execute("SELECT filename, sha256, applied_at FROM cei.schema_migrations ORDER BY 1").fetchall()
    lines: list[str] = []
    assert migrate(url, out=lines.append) == []
    assert any(f"nothing to do: all {len(MIGRATION_FILES)} migration(s) already applied" in line for line in lines)
    with psycopg.connect(url) as conn:
        after = conn.execute("SELECT filename, sha256, applied_at FROM cei.schema_migrations ORDER BY 1").fetchall()
    assert after == before and len(after) == len(MIGRATION_FILES)


def test_status_on_an_empty_database_lists_every_migration_as_pending_and_creates_nothing(database_factory):
    import psycopg
    from estuary_intelligence.pg.migrate import migrate

    url = database_factory()
    lines: list[str] = []
    assert migrate(url, status_only=True, out=lines.append) == []
    assert [line.split()[:2] for line in lines[1:-1]] == [["pending", name] for name in MIGRATION_FILES]
    assert lines[-1] == f"0 applied, {len(MIGRATION_FILES)} pending"
    with psycopg.connect(url) as conn:
        assert conn.execute("SELECT to_regnamespace('cei')").fetchone()[0] is None


def test_status_needs_no_right_to_write(database_factory):
    """The server refuses every write of these connections, so a status that writes fails here."""
    import psycopg
    from psycopg import sql
    from estuary_intelligence.pg.migrate import migrate

    url = database_factory(migrated=True)
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("DELETE FROM cei.schema_migrations WHERE filename = %s", (MIGRATION_FILES[-1],))
        conn.execute(sql.SQL("ALTER DATABASE {} SET default_transaction_read_only = on").format(
            sql.Identifier(conn.info.dbname)))
    lines: list[str] = []
    assert migrate(url, status_only=True, out=lines.append) == []
    assert [line.split()[0] for line in lines[1:-1]] == ["applied"] * (len(MIGRATION_FILES) - 1) + ["pending"]
    assert lines[-1] == f"{len(MIGRATION_FILES) - 1} applied, 1 pending"


@pytest.fixture
def migrations_copy(tmp_path) -> Path:
    """A copy of ``db/migrations`` to change; the real files are never edited."""
    target = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS_DIR, target)
    return target


def test_a_changed_applied_migration_file_is_refused(database_factory, migrations_copy):
    """FR-10: forward-only. The edit is made in a temporary copy of the directory."""
    import psycopg
    from estuary_intelligence.pg.migrate import MigrationError, migrate

    url = database_factory()
    assert migrate(url, migrations_copy, out=lambda text: None) == MIGRATION_FILES
    changed = migrations_copy / MIGRATION_FILES[2]
    changed.write_text(changed.read_text(encoding="utf-8") + "\n-- SYNTHETIC edit made by a test\n", encoding="utf-8")
    with pytest.raises(MigrationError, match=re.escape(MIGRATION_FILES[2]) + " changed after it was applied") as caught:
        migrate(url, migrations_copy, out=lambda text: None)
    assert url not in str(caught.value)
    with psycopg.connect(url) as conn:
        recorded = dict(conn.execute("SELECT filename, sha256 FROM cei.schema_migrations").fetchall())
    assert recorded == {name: _sha256(MIGRATIONS_DIR / name) for name in MIGRATION_FILES}   # unchanged


def test_a_missing_applied_migration_file_is_refused(database_factory, migrations_copy):
    from estuary_intelligence.pg.migrate import MigrationError, migrate

    url = database_factory()
    migrate(url, migrations_copy, out=lambda text: None)
    (migrations_copy / MIGRATION_FILES[-1]).unlink()
    with pytest.raises(MigrationError, match="recorded as applied but the file is missing"):
        migrate(url, migrations_copy, out=lambda text: None)


def test_a_failing_new_migration_is_rolled_back_and_not_recorded(database_factory, migrations_copy):
    import psycopg
    from estuary_intelligence.pg.migrate import MigrationError, migrate

    url = database_factory()
    migrate(url, migrations_copy, out=lambda text: None)
    (migrations_copy / "9999_synthetic_failing_test.sql").write_text(
        "CREATE TABLE cei.synthetic_test_leftover (id integer);\n"
        "INSERT INTO cei.no_such_table_synthetic_test VALUES (1);\n", encoding="utf-8")
    with pytest.raises(MigrationError, match="9999_synthetic_failing_test.sql failed and was rolled back"):
        migrate(url, migrations_copy, out=lambda text: None)
    with psycopg.connect(url) as conn:
        assert conn.execute("SELECT count(*) FROM cei.schema_migrations").fetchone()[0] == len(MIGRATION_FILES)
        assert conn.execute("SELECT to_regclass('cei.synthetic_test_leftover')").fetchone()[0] is None


def test_a_new_migration_with_a_lower_number_than_an_applied_one_is_refused(database_factory, migrations_copy):
    from estuary_intelligence.pg.migrate import MigrationError, migrate

    url = database_factory()
    migrate(url, migrations_copy, out=lambda text: None)
    (migrations_copy / "0000_synthetic_test_late.sql").write_text("SELECT 1;\n", encoding="utf-8")
    with pytest.raises(MigrationError, match="new migrations must use a higher number"):
        migrate(url, migrations_copy, out=lambda text: None)


def test_migration_runner_does_not_echo_a_password_when_the_server_is_unreachable():
    """NFR-03. The password is a SYNTHETIC test value; port 1 has no server."""
    pytest.importorskip("psycopg")
    from estuary_intelligence.pg.migrate import MigrationError, migrate

    password = "SYNTHETIC-not-a-password-" + uuid.uuid4().hex[:8]
    url = f"postgresql://cei:{password}@127.0.0.1:1/cei?connect_timeout=2"
    with pytest.raises(MigrationError) as caught:
        migrate(url, out=lambda text: None)
    assert password not in str(caught.value) and "CEI_DATABASE_URL" in str(caught.value)


# --------------------------------------------------------------------------- AC-28, NFR-05 (portability)

def _sql_without_comments(text: str, *, keep_literals: bool = False) -> str:
    """SQL with ``--`` comments removed and string literals blanked (or kept, for dynamic SQL)."""
    out, i, n = [], 0, len(text)
    while i < n:
        two = text[i:i + 2]
        if two == "--":
            i = text.find("\n", i)
            i = n if i < 0 else i
        elif two == "$$":                       # dollar-quoted body: keep it, it is executable SQL
            out.append("  ")
            i += 2
        elif text[i] == "'":
            j = i + 1
            while j < n:
                if text[j] == "'" and text[j + 1:j + 2] == "'":
                    j += 2
                elif text[j] == "'":
                    break
                else:
                    j += 1
            out.append(text[i:j + 1] if keep_literals else "''")
            i = j + 1
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


SUPERUSER_ONLY = [
    r"\bCREATE\s+(OR\s+REPLACE\s+)?(TRUSTED\s+)?(PROCEDURAL\s+)?LANGUAGE\b", r"\bALTER\s+SYSTEM\b",
    r"\bCREATE\s+ROLE\b", r"\bALTER\s+ROLE\b", r"\bCREATE\s+USER\b", r"\bALTER\s+USER\b",
    r"\bCREATE\s+DATABASE\b", r"\bALTER\s+DATABASE\b", r"\bCREATE\s+TABLESPACE\b",
    r"\bCREATE\s+EVENT\s+TRIGGER\b", r"\bCREATE\s+(FOREIGN\s+DATA\s+WRAPPER|SERVER|SUBSCRIPTION|PUBLICATION)\b",
    r"\bCOPY\b[^;]*\b(FROM|TO)\s+(PROGRAM\b|'')", r"\bSUPERUSER\b", r"\bBYPASSRLS\b", r"\bREPLICATION\b",
    r"\bSET\s+SESSION\s+AUTHORIZATION\b", r"\bLOAD\s+''", r"\bpg_read_(binary_)?file\b", r"\bpg_ls_dir\b",
    r"\blo_(import|export)\b", r"\bsession_replication_role\b", r"\bFORCE\s+ROW\s+LEVEL\s+SECURITY\b",
    r"\bSECURITY\s+DEFINER\b", r"\bLANGUAGE\s+(c|internal|plpython\w*|plperl\w*)\b",
]
# Statements that name the object they create or change; each must be qualified with cei.
OBJECT_STATEMENTS = re.compile(
    r"\b(?:CREATE\s+(?:OR\s+REPLACE\s+)?(?:UNLOGGED\s+|TEMP(?:ORARY)?\s+)?(?:TABLE|VIEW|MATERIALIZED\s+VIEW|FUNCTION|"
    r"PROCEDURE|SEQUENCE|TYPE|DOMAIN)(?:\s+IF\s+NOT\s+EXISTS)?"
    r"|ALTER\s+(?:TABLE|VIEW|FUNCTION|SEQUENCE)(?:\s+IF\s+EXISTS)?(?:\s+ONLY)?"
    r"|DROP\s+(?:TABLE|VIEW|FUNCTION|SEQUENCE|INDEX)(?:\s+IF\s+EXISTS)?"
    r"|INSERT\s+INTO|DELETE\s+FROM|TRUNCATE(?:\s+TABLE)?|UPDATE"
    r"|COMMENT\s+ON\s+(?:TABLE|VIEW|COLUMN|FUNCTION)"
    r"|CREATE\s+(?:UNIQUE\s+)?INDEX(?:\s+IF\s+NOT\s+EXISTS)?\s+\w+\s+ON"
    r"|REFERENCES)\s+([A-Za-z_\"%][\w.\"%]*)", re.IGNORECASE)
# Dynamic SQL built with format() inside DO blocks (0005): the statement text is in string literals.
DYNAMIC_STATEMENTS = re.compile(
    r"'\s*(?:ALTER\s+TABLE\s+([\w.%]+)"
    r"|(?:CREATE|DROP)\s+POLICY\s+(?:IF\s+EXISTS\s+)?%I\s+ON\s+([\w.%]+)"
    r"|(?:GRANT|REVOKE)\b[^']*?\b(?:IN\s+SCHEMA|ON\s+SCHEMA)\s+(\w+)"
    r"|(?:GRANT|REVOKE)\b[^']*?\bON\s+(?:TABLE\s+)?(?!ALL\b|SCHEMA\b|TABLE\b)([\w.%]+))", re.IGNORECASE)      # one table (0007)


@pytest.mark.parametrize("filename", MIGRATION_FILES)
def test_migration_text_uses_no_extension_no_superuser_statement_and_only_schema_cei(filename):
    """AC-28 as a text scan of each migration file (comments and string literals removed)."""
    sql = _sql_without_comments((MIGRATIONS_DIR / filename).read_text(encoding="utf-8"))
    assert not re.search(r"\bCREATE\s+EXTENSION\b", sql, re.IGNORECASE)
    assert not re.search(r"\bpostgis\b|\bgeometry\s*\(|\bgeography\s*\(", sql, re.IGNORECASE)
    for pattern in SUPERUSER_ONLY:
        assert not re.search(pattern, sql, re.IGNORECASE), f"{filename}: {pattern}"
    assert not re.search(r"\b(BEGIN|COMMIT|ROLLBACK)\s*;", sql, re.IGNORECASE)     # the runner owns the transaction
    schemas = set(re.findall(r"\bCREATE\s+SCHEMA\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)", sql, re.IGNORECASE))
    assert schemas <= {"cei"}
    assert not re.search(r"\bSET\s+search_path\b", sql, re.IGNORECASE)
    with_literals = _sql_without_comments((MIGRATIONS_DIR / filename).read_text(encoding="utf-8"), keep_literals=True)
    dynamic = [next(g for g in groups if g) for groups in DYNAMIC_STATEMENTS.findall(with_literals)]
    assert len(dynamic) == len(re.findall(r"\bEXECUTE\s+format\s*\(", sql, re.IGNORECASE)), \
        "an EXECUTE format(...) statement is not recognized by the scan"
    for pattern in SUPERUSER_ONLY[:12]:            # the same statements, written as dynamic SQL
        assert not re.search(pattern.replace("''", "'"), with_literals, re.IGNORECASE), f"{filename}: {pattern}"
    targets = OBJECT_STATEMENTS.findall(sql) + dynamic
    assert targets, "the scan found no object statement; the pattern no longer matches the file"
    outside = sorted({t for t in targets if not (t.lower().startswith("cei.") or t.lower() == "cei")})
    assert outside == [], f"{filename} names objects outside schema cei: {outside}"


def test_the_scan_helpers_catch_what_they_are_meant_to():
    """The scanner itself: a comment is ignored, a statement is caught. SYNTHETIC SQL."""
    sql = _sql_without_comments("-- CREATE EXTENSION postgis;\nCREATE TABLE public.t (a text DEFAULT 'CREATE ROLE x');\n"
                                "CREATE EXTENSION pgcrypto;\nALTER SYSTEM SET x = 1;")
    assert re.findall(r"\bCREATE\s+EXTENSION\s+(\w+)", sql) == ["pgcrypto"]
    assert OBJECT_STATEMENTS.findall(sql) == ["public.t"]
    assert not re.search(r"CREATE\s+ROLE", sql)
    grants = "'GRANT SELECT ON public.t TO %I' 'REVOKE ALL ON cei.t FROM %I' 'GRANT SELECT ON ALL TABLES IN SCHEMA x TO %I'"
    assert [next(g for g in found if g) for found in DYNAMIC_STATEMENTS.findall(grants)] == ["public.t", "cei.t", "x"]
    assert [p for p in SUPERUSER_ONLY if re.search(p, sql, re.IGNORECASE)] == [r"\bALTER\s+SYSTEM\b"]


def test_a_migrated_database_has_no_added_extension_and_nothing_outside_schema_cei(database_factory):
    """AC-28 on the result: what the migrations actually created, read from the catalogs."""
    import psycopg

    empty, migrated = database_factory(), database_factory(migrated=True)

    def snapshot(url):
        with psycopg.connect(url) as conn:
            extensions = {r[0] for r in conn.execute("SELECT extname FROM pg_extension")}
            schemas = {r[0] for r in conn.execute(
                "SELECT nspname FROM pg_namespace WHERE nspname !~ '^pg_' AND nspname <> 'information_schema'")}
            relations = {tuple(r) for r in conn.execute(
                "SELECT n.nspname, c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname !~ '^pg_' AND n.nspname NOT IN ('information_schema', 'cei')")}
            routines = {tuple(r) for r in conn.execute(
                "SELECT n.nspname, p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname !~ '^pg_' AND n.nspname NOT IN ('information_schema', 'cei')")}
            roles = {r[0] for r in conn.execute("SELECT rolname FROM pg_roles")}
        return extensions, schemas, relations, routines, roles

    before, after = snapshot(empty), snapshot(migrated)
    assert after[0] == before[0]                    # no extension added
    assert after[1] - before[1] == {"cei"}          # one schema added
    assert after[2] == before[2] and after[3] == before[3]      # nothing created outside cei
    with psycopg.connect(migrated) as conn:
        definer = conn.execute("SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                               "WHERE n.nspname = 'cei' AND p.prosecdef").fetchone()[0]
        languages = {r[0] for r in conn.execute(
            "SELECT l.lanname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "JOIN pg_language l ON l.oid = p.prolang WHERE n.nspname = 'cei'")}
        column_types = {r[0] for r in conn.execute(
            "SELECT DISTINCT udt_name FROM information_schema.columns WHERE table_schema = 'cei'")}
    assert definer == 0 and languages == {"sql"}
    assert column_types <= {"text", "float8", "int4", "int8", "int2", "_int2", "bool", "date", "timestamptz",
                            "jsonb", "_text"}


def test_migrations_and_seed_apply_as_a_role_that_is_not_a_superuser():
    """NFR-05 by execution: an ordinary role that owns an empty database can apply everything.

    A throwaway role (no SUPERUSER, no CREATEROLE, no CREATEDB, no BYPASSRLS) and a throwaway
    database it owns are created, the migrations and the synthetic seed are applied while
    connected AS that role, and both are dropped. Skipped with the reason if the test
    connection may not create a role or the server does not let the new role log in.
    """
    from .conftest import _admin_connection, _where, _with_database, load_seed

    admin_url, admin = _admin_connection()         # first: skips when the driver or server is missing
    import psycopg
    from psycopg import sql
    from estuary_intelligence.pg.migrate import migrate

    suffix = f"{os.getpid()}_{uuid.uuid4().hex[:8]}"
    role, database = f"cei_test_role_{suffix}", f"cei_test_{suffix}"
    try:
        try:
            admin.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEROLE NOCREATEDB NOBYPASSRLS")
                          .format(sql.Identifier(role)))
        except psycopg.Error as exc:
            pytest.skip(f"the test connection may not create a role ({type(exc).__name__})")
        admin.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(sql.Identifier(database), sql.Identifier(role)))
        from psycopg.conninfo import conninfo_to_dict, make_conninfo
        parts = {k: v for k, v in conninfo_to_dict(_with_database(admin_url, database)).items() if k != "password"}
        url = make_conninfo(**{**parts, "user": role})
        try:
            with psycopg.connect(url, connect_timeout=5) as conn:
                who = conn.execute("SELECT current_user, (SELECT rolsuper OR rolbypassrls OR rolcreaterole "
                                   "FROM pg_roles WHERE rolname = current_user)").fetchone()
        except psycopg.Error as exc:
            pytest.skip(f"the server at {_where(admin_url)} does not let a new role log in without a password "
                        f"({type(exc).__name__}); the non-superuser run needs trust or a configured login")
        assert who == (role, False)
        assert migrate(url, out=lambda text: None) == MIGRATION_FILES
        assert migrate(url, out=lambda text: None) == []
        load_seed(url)
        with psycopg.connect(url) as conn:
            owners = {r[0] for r in conn.execute("SELECT tableowner FROM pg_tables WHERE schemaname = 'cei'")}
            scenes = conn.execute("SELECT count(*) FROM cei.scene WHERE data_origin = 'synthetic'").fetchone()[0]
            policies = conn.execute("SELECT count(*) FROM pg_policies WHERE schemaname = 'cei'").fetchone()[0]
        assert owners == {role} and scenes == 4 and policies == 15
    finally:
        admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(database)))
        admin.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))
        left = admin.execute("SELECT count(*) FROM pg_roles WHERE rolname = %s", (role,)).fetchone()[0]
        admin.close()
    assert left == 0


def test_views_run_with_the_callers_rights(pg_conn):
    """security_invoker on every view, so row-level security applies to the caller (0004)."""
    rows = pg_conn.execute(
        "SELECT c.relname, coalesce(c.reloptions::text, '') FROM pg_class c JOIN pg_namespace n "
        "ON n.oid = c.relnamespace WHERE n.nspname = 'cei' AND c.relkind = 'v'").fetchall()
    assert {name for name, _ in rows} == EXPECTED_VIEWS
    assert all("security_invoker=true" in options for _, options in rows)


# --------------------------------------------------------------------------- FR-02, FR-09 structure

def test_observation_primary_key_is_the_six_part_key_of_the_sqlite_store(pg_conn):
    """FR-02: source, dataset, station, variable, aggregation, timestamp (ingest.core KEY_COLUMNS)."""
    from estuary_intelligence.ingest.core import KEY_COLUMNS

    columns = [r[0] for r in pg_conn.execute(
        "SELECT a.attname FROM pg_constraint c JOIN unnest(c.conkey) WITH ORDINALITY k(attnum, pos) ON true "
        "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum "
        "WHERE c.conrelid = 'cei.observation'::regclass AND c.contype = 'p' ORDER BY k.pos")]
    assert columns == list(KEY_COLUMNS) and len(columns) == 6


EXPECTED_FOREIGN_KEYS = {
    ("ingest_run", "source"), ("station", "source"), ("raw_file", "source"), ("raw_file", "ingest_run"),
    ("observation", "source"), ("observation", "variable"), ("observation", "station"),
    ("observation", "ingest_run"), ("scene", "season"), ("scene", "ingest_run"),
    ("scene_check", "scene"), ("scene_feature", "scene"), ("scene_condition", "scene"),
    ("scene_condition", "variable"), ("scene_condition", "station"),
    ("scene_tide_change", "scene"), ("scene_tide_change", "station"),
    ("dataset_range", "source"), ("dataset_range", "variable"), ("sqlite_copy", "ingest_run"),
}


def test_foreign_keys_connect_all_related_tables(pg_conn):
    """FR-09: the foreign keys documented in DATA_MODEL.md section 2, read from the catalog."""
    found = {tuple(r) for r in pg_conn.execute(
        "SELECT c.conrelid::regclass::text, c.confrelid::regclass::text FROM pg_constraint c "
        "JOIN pg_namespace n ON n.oid = c.connamespace WHERE n.nspname = 'cei' AND c.contype = 'f'")}
    found = {(a.removeprefix("cei."), b.removeprefix("cei.")) for a, b in found}
    assert found == EXPECTED_FOREIGN_KEYS
    deferred = {r[0] for r in pg_conn.execute(
        "SELECT conname FROM pg_constraint WHERE connamespace = 'cei'::regnamespace AND contype = 'f' "
        "AND condeferrable AND condeferred")}
    assert deferred == {"observation_station_fk", "scene_condition_station_fk", "scene_tide_change_station_fk"}


@pytest.mark.parametrize("table, columns", [
    ("source", ["source_id", "data_origin"]),
    ("variable", ["variable", "canonical_unit"]),
    ("ingest_run", ["run_id", "source_id", "mode", "window_start", "window_end", "started_at_utc", "status",
                    "schema_version", "data_origin"]),
    ("station", ["source_id", "station_id", "data_origin"]),
    ("raw_file", ["sha256", "source_id", "request_url", "http_status", "retrieved_at_utc", "bytes", "run_id"]),
    ("observation", ["source_id", "dataset", "station_id", "timestamp_utc", "time_basis", "variable",
                     "aggregation", "unit", "run_id", "data_origin"]),
    ("scene", ["provider", "provider_scene_id", "acquired_utc", "data_origin", "record_mode",
               "manual_review_status", "record_schema_version", "load_run_id"]),
    ("scene_feature", ["scene_id", "feature_extent", "validation_status"]),
    ("scene_condition", ["scene_id", "variable", "unit", "source_id", "station_id", "matched",
                         "tolerance_minutes"]),
    ("scene_tide_change", ["scene_id", "source_id", "station_id", "lookback_hours", "tolerance_minutes"]),
])
def test_identifying_columns_are_not_null(pg_conn, table, columns):
    """FR-09: NOT NULL on identifying columns. FR-03: ``observation.value`` stays nullable."""
    nullable = dict(pg_conn.execute(
        "SELECT column_name, is_nullable FROM information_schema.columns "
        "WHERE table_schema = 'cei' AND table_name = %s", (table,)).fetchall())
    assert {c: nullable[c] for c in columns} == {c: "NO" for c in columns}
    if table == "observation":
        assert nullable["value"] == "YES"


def test_timestamps_are_timezone_aware(pg_conn):
    """NFR-12: every instant column is ``timestamptz``; there is no naive timestamp in the schema."""
    types = {r[0] for r in pg_conn.execute(
        "SELECT DISTINCT data_type FROM information_schema.columns WHERE table_schema = 'cei' "
        "AND data_type LIKE 'timestamp%%'")}
    assert types == {"timestamp with time zone"}


# --------------------------------------------------------------------------- AC-04, FR-09 rejections

def test_the_baseline_rows_used_by_the_rejection_tests_are_accepted(base):
    """Positive control: each default row is valid, so a refusal below is caused by the one change made."""
    conn, scene_id = base
    _insert(conn, "observation", _observation())
    _insert(conn, "raw_file", _raw_file())
    _insert(conn, "scene_feature", _feature(scene_id))
    _insert(conn, "scene_condition", _condition(scene_id))
    _insert(conn, "scene_condition", _condition(scene_id, variable="wind_speed", unit="m/s", matched=False,
                                                value=None, matched_timestamp_utc=None, offset_minutes=None))
    _insert(conn, "scene_tide_change", _tide_change(scene_id))
    _insert(conn, "scene_check", {"scene_id": scene_id, "check_name": "synthetic_test_check", "passed": True})
    _insert(conn, "sqlite_copy", _copy_record())
    conn.execute("SET CONSTRAINTS ALL IMMEDIATE")
    conn.commit()
    assert _count(conn, "scene_condition") == 2 and _count(conn, "observation") == 1


@pytest.mark.parametrize("table, builder, changes", [
    ("scene", _scene, {"manual_review_note": None}),                                           # never reviewed
    ("scene", _scene, {"manual_reviewed_at_utc": T0}),                                         # a review taken back
    ("scene", _scene, {"manual_reviewed_at_utc": T0, "manual_review_note": "SYNTHETIC: the record changed"}),
    ("scene", _scene, {"manual_review_status": "accepted", "manual_reviewed_at_utc": T0, "manual_review_note": "x"}),
    ("ingest_run", _run, {"status": "failed", "error": "SYNTHETIC test error"}),
    ("ingest_run", _run, {"status": "running", "finished_at_utc": None}),                      # also a killed one
    ("observation", _observation, {"latitude": 46.2, "longitude": -123.8}),
], ids=["pending", "taken_back", "outdated", "decided", "failed", "running", "position"])
def test_a_row_that_keeps_the_rules_of_0012_is_accepted(base, table, builder, changes):
    conn, _ = base
    key = {"scene": {"provider_scene_id": SCENE + "_X"}, "ingest_run": {"run_id": RUN + "_X"}}.get(table, {})
    before = _count(conn, table)
    _insert(conn, table, builder(**key, **changes))
    conn.commit()
    assert _count(conn, table) == before + 1


REAL_SCENE = {"data_origin": "real", "record_mode": "live", "provider": "sentinel-2-l2a",
              "provider_scene_id": "TEST_REFUSED_SCENE", "record_path": "refused/first_scene_record.json",
              "record_sha256": SHA}

# (case id, table, builder, changes, constraint that must refuse it)
REJECTED_ROWS = [
    # --- AC-04 ---
    ("scene_unknown_provider_landsat", "scene", _scene, {"provider": "landsat", "provider_scene_id": SCENE + "_X"},
     "scene_provider_check"),
    ("scene_cloud_cover_fraction_1_5", "scene", _scene,
     {"provider_scene_id": SCENE + "_X", "cloud_cover_fraction": 1.5, "cloud_cover_source_value": 1.5,
      "cloud_cover_source_unit": "fraction"}, "scene_cloud_cover_fraction_check"),
    ("scene_cloud_cover_fraction_negative", "scene", _scene,
     {"provider_scene_id": SCENE + "_X", "cloud_cover_fraction": -0.1, "cloud_cover_source_value": -0.1,
      "cloud_cover_source_unit": "fraction"}, "scene_cloud_cover_fraction_check"),
    ("tide_direction_outside_the_allowed_set", "scene_tide_change", _tide_change, {"direction": "ebbing"},
     "scene_tide_change_direction_check"),
    ("feature_for_a_scene_that_does_not_exist", "scene_feature", _feature, {"scene_id": -1},
     "scene_feature_scene_id_fkey"),
    # --- COLUMN_DICTIONARY.md section 10, scene ---
    ("scene_cloud_percent_stored_unconverted", "scene", _scene,
     {"provider_scene_id": SCENE + "_X", "cloud_cover_fraction": 0.42, "cloud_cover_source_value": 0.42,
      "cloud_cover_source_unit": "percent"}, "scene_cloud_cover_conversion"),
    ("scene_duplicate_provider_and_id", "scene", _scene, {}, "scene_provider_scene_uq"),
    ("scene_real_with_synthetic_id", "scene", _scene, {**REAL_SCENE, "provider_scene_id": SCENE + "_X"},
     "scene_synthetic_iff_prefixed"),
    ("scene_synthetic_without_the_prefix", "scene", _scene, {"provider_scene_id": "TEST_REFUSED_SCENE"},
     "scene_synthetic_iff_prefixed"),
    ("scene_real_without_record_hash", "scene", _scene, {**REAL_SCENE, "record_sha256": None},
     "scene_real_has_record_hash"),
    ("scene_dry_run_labelled_real", "scene", _scene, {**REAL_SCENE, "record_mode": "dry_run_synthetic"},
     "scene_dry_run_is_synthetic"),
    ("scene_latitude_96_4", "scene", _scene, {"provider_scene_id": SCENE + "_X", "aoi_max_lat": 96.4},
     "scene_aoi_max_lat_check"),
    ("scene_bbox_reversed", "scene", _scene, {"provider_scene_id": SCENE + "_X", "aoi_min_lon": -123.0},
     "scene_aoi_bbox_ordered"),
    ("scene_record_mode_unknown", "scene", _scene, {"provider_scene_id": SCENE + "_X", "record_mode": "replay"},
     "scene_record_mode_check"),
    ("scene_manual_review_status_unknown", "scene", _scene,
     {"provider_scene_id": SCENE + "_X", "manual_review_status": "approved"}, "scene_manual_review_status_check"),
    ("scene_data_origin_unknown", "scene", _scene, {"provider_scene_id": SCENE + "_X", "data_origin": "simulated"},
     "scene_data_origin_check"),
    ("scene_clear_water_fraction_above_1", "scene", _scene,
     {"provider_scene_id": SCENE + "_X", "clear_water_fraction": 1.2}, "scene_clear_water_fraction_check"),
    ("scene_record_sha_not_a_sha256", "scene", _scene, {"provider_scene_id": SCENE + "_X", "record_sha256": "abc"},
     "scene_record_sha256_check"),
    ("scene_accepted_without_a_note", "scene", _scene,
     {"provider_scene_id": SCENE + "_X", "manual_review_status": "accepted", "manual_reviewed_at_utc": T0},
     "scene_decision_has_note_and_time"),
    ("scene_rejected_with_a_blank_note", "scene", _scene,
     {"provider_scene_id": SCENE + "_X", "manual_review_status": "rejected", "manual_reviewed_at_utc": T0,
      "manual_review_note": " \t\n"}, "scene_decision_has_note_and_time"),
    ("scene_accepted_without_a_time", "scene", _scene,
     {"provider_scene_id": SCENE + "_X", "manual_review_status": "accepted", "manual_review_note": "SYNTHETIC test note"},
     "scene_decision_has_note_and_time"),
    ("scene_load_run_unknown", "scene", _scene, {"provider_scene_id": SCENE + "_X", "load_run_id": "SYNTHETIC_none"},
     "scene_load_run_id_fkey"),
    # --- scene_feature ---
    ("feature_validation_status_validated", "scene_feature", _feature, {"validation_status": "validated"},
     "scene_feature_validation_status_check"),
    ("feature_fraction_above_1", "scene_feature", _feature, {"clear_valid_fraction": 1.01},
     "scene_feature_clear_valid_fraction_check"),
    ("feature_ndwi_outside_minus1_1", "scene_feature", _feature, {"median_ndwi_water": 1.5},
     "scene_feature_median_ndwi_water_check"),
    ("feature_more_water_pixels_than_pixels", "scene_feature", _feature, {"water_pixel_count": 101},
     "scene_feature_water_within_pixels"),
    ("feature_extent_unknown", "scene_feature", _feature, {"feature_extent": "tile"},
     "scene_feature_feature_extent_check"),
    ("feature_sentinel_red_at_the_lowest_storable_value", "scene_feature", _feature,
     {"median_red_reflectance_water": -0.1}, "scene_feature_median_red_reflectance_water_check"),
    ("feature_sentinel_red_above_1_5", "scene_feature", _feature, {"median_red_reflectance_water": 1.51}, "scene_feature_median_red_reflectance_water_check"),
    ("feature_planet_red_zero", "scene_feature", _feature,
     {"feature_extent": "full_raster", "median_red_reflectance_water": 0.0}, "scene_feature_median_red_reflectance_water_check"),
    ("feature_planet_ratio_negative", "scene_feature", _feature,
     {"feature_extent": "full_raster", "median_red_green_ratio_water": -0.01}, "scene_feature_median_red_green_ratio_water_check"),
    ("feature_ratio_not_a_number", "scene_feature", _feature, {"median_red_green_ratio_water": "NaN"}, "scene_feature_median_red_green_ratio_water_check"),
    ("feature_ratio_infinite", "scene_feature", _feature, {"median_red_green_ratio_water": "-Infinity"}, "scene_feature_median_red_green_ratio_water_check"),
    ("feature_sentinel_green_zero", "scene_feature", _feature, {"median_green_reflectance_water": 0.0},
     "scene_feature_median_green_reflectance_water_check"),
    # --- scene_condition ---
    ("condition_matched_with_no_value", "scene_condition", _condition, {"value": None},
     "scene_condition_matched_has_value"),
    ("condition_matched_beyond_tolerance", "scene_condition", _condition, {"offset_minutes": 31.0},
     "scene_condition_matched_has_value"),
    ("condition_unmatched_with_a_value", "scene_condition", _condition,
     {"matched": False, "matched_timestamp_utc": None}, "scene_condition_unmatched_is_empty"),
    ("condition_unknown_variable", "scene_condition", _condition, {"variable": "synthetic_test_unknown"},
     "scene_condition_variable_unit_fk"),
    ("condition_non_canonical_unit", "scene_condition", _condition, {"unit": "ft"},
     "scene_condition_variable_unit_fk"),
    ("condition_wind_direction_400", "scene_condition", _condition,
     {"variable": "wind_direction", "unit": "deg_true", "value": 400.0}, "scene_condition_wind_direction_range"),
    ("condition_negative_wind_speed", "scene_condition", _condition,
     {"variable": "wind_speed", "unit": "m/s", "value": -1.0}, "scene_condition_non_negative"),
    ("condition_discharge_unconverted", "scene_condition", _condition,
     {"variable": "discharge", "unit": "m3/s", "value": 250000.0, "original_value": 250000.0,
      "original_unit": "ft^3/s"}, "scene_condition_conversion"),
    ("condition_unit_pair_without_a_rule", "scene_condition", _condition,
     {"variable": "wind_speed", "unit": "m/s", "value": 5.0, "original_value": 5.0, "original_unit": "knots"},
     "scene_condition_conversion"),
    ("condition_feet_stored_unconverted", "scene_condition", _condition,
     {"value": 1.0, "original_value": 1.0, "original_unit": "ft"}, "scene_condition_conversion"),
    ("condition_original_value_without_its_unit", "scene_condition", _condition,
     {"value": 1.0, "original_value": 3.0}, "scene_condition_conversion"),
    ("condition_unit_without_an_original_value", "scene_condition", _condition,
     {"value": 1.0, "original_unit": "m"}, "scene_condition_conversion"),
    ("condition_unmatched_with_an_original_unit", "scene_condition", _condition,
     {"matched": False, "value": None, "matched_timestamp_utc": None, "offset_minutes": None, "original_unit": "m"},
     "scene_condition_conversion"),
    ("condition_unknown_station", "scene_condition", _condition, {"station_id": "SYNTHETIC_TEST_NO_STATION"},
     "scene_condition_station_fk"),
    ("condition_for_a_scene_that_does_not_exist", "scene_condition", _condition, {"scene_id": -1},
     "scene_condition_scene_id_fkey"),
    ("condition_tolerance_zero", "scene_condition", _condition, {"tolerance_minutes": 0.0, "offset_minutes": 0.0},
     "scene_condition_tolerance_minutes_check"),
    ("condition_direction_changed_by_the_conversion", "scene_condition", _condition,
     {"variable": "wind_direction", "unit": "deg_true", "value": 200.0, "original_value": 20.0,
      "original_unit": "degrees true"}, "scene_condition_conversion"),
    # --- scene_tide_change ---
    ("tide_direction_against_the_sign", "scene_tide_change", _tide_change, {"direction": "rising"},
     "scene_tide_change_direction_matches"),
    ("tide_change_not_the_difference", "scene_tide_change", _tide_change, {"change_m": -0.1},
     "scene_tide_change_is_difference"),
    ("tide_change_without_both_readings", "scene_tide_change", _tide_change,
     {"before_timestamp_utc": None, "before_value_m": None}, "scene_tide_change_needs_both"),
    ("tide_before_after_the_overpass_reading", "scene_tide_change", _tide_change,
     {"before_timestamp_utc": T0 + timedelta(hours=1)}, "scene_tide_change_before_precedes"),
    ("tide_unknown_station", "scene_tide_change", _tide_change, {"station_id": "SYNTHETIC_TEST_NO_STATION"},
     "scene_tide_change_station_fk"),
    # --- observation ---
    ("observation_unknown_variable", "observation", _observation, {"variable": "synthetic_test_unknown"},
     "observation_variable_unit_fk"),
    ("observation_non_canonical_unit", "observation", _observation, {"unit": "ft"},
     "observation_variable_unit_fk"),
    ("observation_unknown_time_basis", "observation", _observation, {"time_basis": "local_fortnight"},
     "observation_time_basis_known"),
    ("observation_labelled_real_from_a_synthetic_run", "observation", _observation, {"data_origin": "real"},
     "observation_run_fk"),
    ("observation_unknown_run", "observation", _observation, {"run_id": "SYNTHETIC_TEST_no_run"},
     "observation_run_fk"),
    ("observation_from_a_run_of_another_source", "observation", _observation, {"source_id": "noaa_coops"},
     "observation_run_fk"),
    ("observation_latitude_without_longitude", "observation", _observation, {"latitude": 46.2},
     "observation_lat_lon_both_or_neither"),
    ("observation_longitude_without_latitude", "observation", _observation, {"longitude": -123.8},
     "observation_lat_lon_both_or_neither"),
    ("observation_unknown_source", "observation", _observation, {"source_id": "SYNTHETIC_TEST_no_source"},
     "observation_source_id_fkey"),
    ("observation_unknown_station", "observation", _observation, {"station_id": "SYNTHETIC_TEST_NO_STATION"},
     "observation_station_fk"),
    ("observation_value_nan", "observation", _observation, {"value": float("nan")}, "observation_value_finite"),
    ("observation_depth_nan", "observation", _observation, {"depth_m": float("nan")}, "observation_depth_finite"),
    ("observation_depth_infinite", "observation", _observation, {"depth_m": float("inf")}, "observation_depth_finite"),
    ("observation_latitude_out_of_range", "observation", _observation, {"latitude": 91.0, "longitude": 0.0},
     "observation_latitude_check"),
    ("observation_raw_sha_not_a_sha256", "observation", _observation, {"raw_sha256": "not-a-hash"},
     "observation_raw_sha256_check"),
    # --- sqlite_copy ---
    ("copy_record_of_an_unknown_run", "sqlite_copy", _copy_record, {"run_id": "SYNTHETIC_TEST_no_run"},
     "sqlite_copy_run_id_fkey"),
    ("copy_record_without_a_sqlite_run", "sqlite_copy", _copy_record, {"sqlite_run_ids": "{}"},
     "sqlite_copy_sqlite_run_ids_check"),
    ("copy_record_with_reversed_days", "sqlite_copy", _copy_record,
     {"first_day": "2026-07-02", "last_day": "2026-07-01"}, "sqlite_copy_days_ordered"),
    # --- station, run, raw file, source ---
    ("station_latitude_95", "station", _station, {"station_id": STATION + "_X", "latitude": 95.0},
     "station_latitude_check"),
    ("station_latitude_without_longitude", "station", _station, {"station_id": STATION + "_X", "longitude": None},
     "station_lat_lon_both_or_neither"),
    ("station_synthetic_id_labelled_real", "station", _station, {"station_id": STATION + "_X", "data_origin": "real"},
     "station_synthetic_prefix_labeled"),
    ("station_unknown_source", "station", _station, {"source_id": "SYNTHETIC_TEST_no_source"},
     "station_source_id_fkey"),
    ("run_running_with_a_finish_time", "ingest_run", _run, {"run_id": RUN + "_X", "status": "running"},
     "ingest_run_running_iff_unfinished"),
    ("run_finished_without_a_finish_time", "ingest_run", _run, {"run_id": RUN + "_X", "finished_at_utc": None},
     "ingest_run_running_iff_unfinished"),
    ("run_status_unknown", "ingest_run", _run, {"run_id": RUN + "_X", "status": "done"},
     "ingest_run_status_check"),
    ("run_mode_unknown", "ingest_run", _run, {"run_id": RUN + "_X", "mode": "replay"}, "ingest_run_mode_check"),
    ("run_failed_without_an_error", "ingest_run", _run, {"run_id": RUN + "_X", "status": "failed"},
     "ingest_run_failed_has_error"),
    ("run_failed_with_a_blank_error", "ingest_run", _run, {"run_id": RUN + "_X", "status": "failed", "error": " \n"},
     "ingest_run_failed_has_error"),
    ("run_window_reversed", "ingest_run", _run, {"run_id": RUN + "_X", "window_end": "2026-06-30"},
     "ingest_run_window_ordered"),
    ("run_finished_before_it_started", "ingest_run", _run,
     {"run_id": RUN + "_X", "finished_at_utc": T0 - timedelta(seconds=1)}, "ingest_run_finished_after_start"),
    ("run_synthetic_id_labelled_real", "ingest_run", _run, {"run_id": RUN + "_X", "data_origin": "real"},
     "ingest_run_synthetic_prefix_labeled"),
    ("run_unknown_source", "ingest_run", _run, {"run_id": RUN + "_X", "source_id": "SYNTHETIC_TEST_no_source"},
     "ingest_run_source_id_fkey"),
    ("raw_file_http_status_out_of_range", "raw_file", _raw_file, {"http_status": 99}, "raw_file_http_status_check"),
    ("raw_file_unknown_run", "raw_file", _raw_file, {"run_id": "SYNTHETIC_TEST_no_run"}, "raw_file_run_fk"),
    ("raw_file_from_a_run_of_another_source", "raw_file", _raw_file, {"source_id": "noaa_coops"}, "raw_file_run_fk"),
    ("raw_file_sha_not_a_sha256", "raw_file", _raw_file, {"sha256": "xyz"}, "raw_file_sha256_check"),
    ("source_synthetic_id_labelled_real", "source", _source, {"source_id": SRC + "_X", "data_origin": "real"},
     "source_synthetic_prefix_labeled"),
]


def test_every_documented_rejection_case_is_parametrized():
    """Guard: the list above keeps the cases of COLUMN_DICTIONARY.md section 10 and of AC-04."""
    ids = {case[0] for case in REJECTED_ROWS}
    assert len(ids) == len(REJECTED_ROWS)
    documented = {
        "scene_cloud_cover_fraction_1_5", "scene_cloud_percent_stored_unconverted", "scene_unknown_provider_landsat",
        "scene_duplicate_provider_and_id", "scene_real_with_synthetic_id", "scene_real_without_record_hash",
        "scene_latitude_96_4", "condition_matched_with_no_value", "condition_matched_beyond_tolerance",
        "condition_unknown_variable", "observation_unknown_variable", "condition_wind_direction_400",
        "condition_discharge_unconverted", "tide_direction_against_the_sign", "feature_validation_status_validated",
        "observation_non_canonical_unit", "observation_unknown_time_basis",
        "observation_labelled_real_from_a_synthetic_run", "station_latitude_95", "run_running_with_a_finish_time",
        # AC-04
        "tide_direction_outside_the_allowed_set", "feature_for_a_scene_that_does_not_exist",
    }
    assert documented <= ids


@pytest.mark.parametrize("case, table, builder, changes, constraint", REJECTED_ROWS,
                         ids=[case[0] for case in REJECTED_ROWS])
def test_invalid_row_is_refused_by_the_named_constraint(base, case, table, builder, changes, constraint):
    """AC-04 / FR-09: one change to a valid row; the database refuses it through the intended constraint."""
    conn, scene_id = base
    takes_scene = builder in (_condition, _tide_change, _feature)
    row = {**builder(scene_id), **changes} if takes_scene else builder(**changes)
    before = _count(conn, table)
    error = _refused(conn, table, row)
    assert error.diag.constraint_name == constraint, f"{case}: refused by {error.diag.constraint_name!r}"
    assert error.sqlstate[:2] == "23"               # integrity constraint violation
    assert _count(conn, table) == before


@pytest.mark.parametrize("table, builder, column", [
    ("scene", _scene, "acquired_utc"), ("scene", _scene, "provider"), ("scene", _scene, "load_run_id"),
    ("observation", _observation, "unit"), ("observation", _observation, "run_id"),
    ("scene_condition", _condition, "tolerance_minutes"), ("scene_condition", _condition, "station_id"),
    ("ingest_run", _run, "status"), ("raw_file", _raw_file, "sha256"),
])
def test_null_in_an_identifying_column_is_refused(base, table, builder, column):
    """FR-09: NOT NULL, exercised (not only read from the catalog)."""
    conn, scene_id = base
    changes = {column: None}
    if table == "scene":
        changes.setdefault("provider_scene_id", SCENE + "_X")
    if table == "ingest_run":
        changes["run_id"] = RUN + "_X"
    row = builder(scene_id, **changes) if builder is _condition else builder(**changes)
    error = _refused(conn, table, row)
    assert error.sqlstate == "23502" and error.diag.column_name == column


def test_second_write_to_an_observation_key_needs_an_upsert_and_leaves_one_row(base):
    """FR-02: a plain second INSERT on the six-part key is refused by the primary key."""
    conn, _ = base
    _insert(conn, "observation", _observation())
    conn.commit()
    error = _refused(conn, "observation", _observation(value=2.0))
    assert error.diag.constraint_name == "observation_pkey"
    assert _count(conn, "observation") == 1


def test_deleting_a_scene_removes_its_child_rows_and_nothing_else(base):
    conn, scene_id = base
    _insert(conn, "scene_feature", _feature(scene_id))
    _insert(conn, "scene_condition", _condition(scene_id))
    _insert(conn, "scene_tide_change", _tide_change(scene_id))
    _insert(conn, "scene_check", {"scene_id": scene_id, "check_name": "synthetic_test_check", "passed": False})
    conn.commit()
    conn.execute("DELETE FROM cei.scene WHERE scene_id = %s", (scene_id,))
    conn.commit()
    for table in ("scene_feature", "scene_condition", "scene_tide_change", "scene_check", "scene"):
        assert _count(conn, table) == 0
    assert _count(conn, "station") == 1 and _count(conn, "ingest_run") == 1


def test_a_station_or_run_that_is_still_referenced_cannot_be_deleted(base):
    import psycopg

    conn, scene_id = base
    _insert(conn, "observation", _observation())
    conn.commit()
    for statement, constraint in (
            ("DELETE FROM cei.station WHERE station_id = %s", "observation_station_fk"),
            ("DELETE FROM cei.ingest_run WHERE run_id = %s", None)):
        with pytest.raises(psycopg.errors.ForeignKeyViolation) as caught:
            conn.execute(statement, (STATION if "station" in statement else RUN,))
            conn.commit()
        conn.rollback()
        if constraint:
            assert caught.value.diag.constraint_name == constraint
    assert _count(conn, "station") == 1 and _count(conn, "ingest_run") == 1


# --------------------------------------------------------------------------- deferred station key

def test_observation_inserted_before_its_station_commits(pg_conn):
    """The order ``run_source`` uses: observations first, station later, one transaction."""
    _insert(pg_conn, "source", _source())
    _insert(pg_conn, "ingest_run", _run())
    pg_conn.commit()
    _insert(pg_conn, "observation", _observation())          # no station row yet
    _insert(pg_conn, "station", _station())
    pg_conn.commit()
    assert _count(pg_conn, "observation") == 1 and _count(pg_conn, "station") == 1


def test_observation_without_a_station_fails_at_commit_and_stores_nothing(pg_conn):
    import psycopg

    _insert(pg_conn, "source", _source())
    _insert(pg_conn, "ingest_run", _run())
    pg_conn.commit()
    _insert(pg_conn, "observation", _observation())          # accepted for now: the key is deferred
    assert pg_conn.execute("SELECT count(*) FROM cei.observation").fetchone()[0] == 1
    with pytest.raises(psycopg.errors.ForeignKeyViolation) as caught:
        pg_conn.commit()
    pg_conn.rollback()
    assert caught.value.diag.constraint_name == "observation_station_fk"
    assert _count(pg_conn, "observation") == 0


def test_scene_condition_inserted_before_its_station_commits_and_a_missing_one_fails(pg_conn):
    import psycopg

    _insert(pg_conn, "source", _source())
    _insert(pg_conn, "ingest_run", _run())
    scene_id = _insert(pg_conn, "scene", _scene(), returning="scene_id")
    _insert(pg_conn, "scene_condition", _condition(scene_id))
    _insert(pg_conn, "scene_tide_change", _tide_change(scene_id))
    _insert(pg_conn, "station", _station())
    pg_conn.commit()
    assert _count(pg_conn, "scene_condition") == 1
    _insert(pg_conn, "scene_condition", _condition(scene_id, variable="wind_speed", unit="m/s",
                                                   station_id="SYNTHETIC_TEST_NO_STATION"))
    with pytest.raises(psycopg.errors.ForeignKeyViolation) as caught:
        pg_conn.commit()
    pg_conn.rollback()
    assert caught.value.diag.constraint_name == "scene_condition_station_fk"
    assert _count(pg_conn, "scene_condition") == 1


# --------------------------------------------------------------------------- finite numbers (migration 0010)

NOT_FINITE = (float("nan"), float("inf"), float("-inf"))


def test_no_number_column_of_any_table_takes_nan_or_infinity(seeded_pg_url):
    """PostgreSQL counts NaN and Infinity as > 0, and NaN as <= NaN; JSON has no word for either.

    The columns come from the catalog, so one added later is covered too. Each is tried on every kind
    of row the seed has, and on the kinds it lacks: a tide change with one reading only, a cloud cover
    without its fraction, and an original value without its unit.
    """
    import psycopg

    accepted = set()
    with psycopg.connect(seeded_pg_url) as conn:
        conn.execute("INSERT INTO cei.scene_tide_change (scene_id, source_id, station_id, record_key, lookback_hours,"
                     " tolerance_minutes) SELECT s.scene_id, 'SYNTHETIC_SEED_tide_met', st, 'synthetic_test', 3, 10"
                     " FROM cei.scene s, unnest(ARRAY['SYNTHETIC_SEED_TIDE_A', 'SYNTHETIC_SEED_TIDE_B']) st"
                     " ON CONFLICT DO NOTHING")
        columns = conn.execute(
            "SELECT c.table_name, c.column_name FROM information_schema.columns c JOIN information_schema.tables t "
            "USING (table_schema, table_name) WHERE c.table_schema = 'cei' AND t.table_type = 'BASE TABLE' "
            "AND c.data_type IN ('double precision', 'real', 'numeric') ORDER BY 1, 2").fetchall()
        assert ("scene_condition", "tolerance_minutes") in columns and ("observation", "value") in columns
        with_it = {"at_value_m": "at_timestamp_utc = '2026-07-01T00:00:00Z'",
                   "before_value_m": "before_timestamp_utc = '2026-07-01T00:00:00Z'",
                   "cloud_cover_source_value": "cloud_cover_fraction = NULL", "original_value": "original_unit = NULL"}
        for table, column in columns:
            rows = conn.execute(f"SELECT ctid::text FROM cei.{table} ORDER BY ctid LIMIT 25").fetchall()
            assert rows, f"the seed has no {table} row to try"
            extra = f", {with_it[column]}" if column in with_it else ""
            for value in NOT_FINITE:
                for (row,) in rows:
                    try:
                        with conn.transaction():
                            conn.execute(f"UPDATE cei.{table} SET {column} = %s{extra} WHERE ctid = %s::tid", (value, row))
                            accepted.add(f"{table}.{column} takes {value}")
                            raise psycopg.Rollback
                    except psycopg.errors.CheckViolation:
                        pass
        conn.rollback()
    assert not accepted, "\n".join(sorted(accepted))


def test_the_data_model_states_the_real_number_of_columns(base):
    """The sentence under the diagrams: "`scene` (11 of 48 columns), ..."."""
    text = (REPO_ROOT / "docs" / "iee505" / "DATA_MODEL.md").read_text(encoding="utf-8")
    stated = {table: int(total) for table, total in re.findall(r"`(\w+)`\s+\(\d+ of (\d+)", text)}
    assert set(stated) == {"scene", "scene_feature", "scene_condition", "scene_tide_change"}
    conn, _ = base
    assert stated == dict(conn.execute("SELECT table_name, count(*) FROM information_schema.columns WHERE table_schema"
                                       " = 'cei' AND table_name = ANY(%s) GROUP BY 1", (list(stated),)).fetchall())


def test_migration_0010_applies_to_the_real_records_and_the_seed_and_names_rows_that_break_it(
        database_factory, migrations_copy):
    """The upgrade path: 0001-0009 with the 30 real scene records and the seed, then 0010 alone."""
    import psycopg
    from estuary_intelligence.pg.migrate import DEFAULT_SEED, MigrationError, connect, migrate, run_sql_file
    from estuary_intelligence.pg.scenes import load_scene_records
    from estuary_intelligence.pg.store import PgStore

    name_0010 = MIGRATION_FILES[9]
    assert name_0010.startswith("0010_")
    held_back = (migrations_copy / name_0010).read_text(encoding="utf-8")
    (migrations_copy / name_0010).write_text(          # today's loader needs the new column to write a scene
        "ALTER TABLE cei.scene ADD COLUMN manual_reviewed_at_utc timestamptz;\n", encoding="utf-8")
    for later in MIGRATION_FILES[10:]:
        (migrations_copy / later).unlink()
    url = database_factory()
    migrate(url, migrations_copy, out=lambda text: None)
    with PgStore(url) as store:
        report = load_scene_records(REPO_ROOT / "results" / "first_scenes", store)
    assert report.ok and len(report.loaded) == 30
    conn = connect(url)
    run_sql_file(conn, DEFAULT_SEED)
    conn.close()
    with psycopg.connect(url) as conn:                 # back to what 0009 left
        conn.execute("ALTER TABLE cei.scene DROP COLUMN manual_reviewed_at_utc")
        conn.execute("DELETE FROM cei.schema_migrations WHERE filename = %s", (name_0010,))
        stored = ("SELECT s.provider_scene_id, to_jsonb(c) - 'scene_id' FROM cei.scene_condition c"
                  " JOIN cei.scene s USING (scene_id) ORDER BY 1, c.variable")
        before = conn.execute(stored).fetchall()
        one = "scene_id = (SELECT scene_id FROM cei.scene WHERE provider_scene_id = 'SYNTHETIC_SEED_S2_20260703_D')"
        conn.execute(f"CREATE TABLE public.kept AS SELECT * FROM cei.scene_condition WHERE {one}")
        conn.execute(f"UPDATE cei.scene_condition SET tolerance_minutes = 'Infinity' WHERE {one} AND variable = 'water_level'")
        conn.execute(f"UPDATE cei.scene_condition SET original_value = value + 1, original_unit = 'degrees true'"
                     f" WHERE {one} AND variable = 'wind_direction' AND matched")
        conn.execute("UPDATE cei.scene_tide_change SET lookback_hours = 'NaN'"
                     " WHERE source_id = 'SYNTHETIC_SEED_tide_met' AND station_id = 'SYNTHETIC_SEED_TIDE_A'")
        broken = conn.execute(f"SELECT count(*) FROM cei.scene_condition WHERE {one} AND (tolerance_minutes = 'Infinity'"
                              " OR original_unit = 'degrees true')").fetchone()[0]
        broken += conn.execute("SELECT count(*) FROM cei.scene_tide_change WHERE lookback_hours = 'NaN'").fetchone()[0]
        real = report.loaded[0]
        broken += conn.execute("UPDATE cei.scene_condition SET tolerance_minutes = 'Infinity' WHERE scene_id = %s"
                               " AND variable = 'water_level'", (real.scene_id,)).rowcount
    (migrations_copy / name_0010).write_text(held_back, encoding="utf-8")
    with pytest.raises(MigrationError) as refused:
        migrate(url, migrations_copy, out=lambda text: None)
    message = str(refused.value)
    assert broken >= 3 and f"{broken} stored value(s)" in message and "SYNTHETIC_SEED_S2_20260703_D" in message
    for part in ("water_level", "tolerance_minutes", "Infinity", "wind_direction", "degrees true",
                 "SYNTHETIC_SEED_TIDE_A", "lookback_hours", "NaN", real.provider_scene_id):
        assert part in message, message
    # The advice has to work in the order it is given: load-scenes refuses a database without 0010.
    steps = [message.index(words) for words in ("UPDATE", "DELETE FROM cei.scene ", "migrate again", "load-scenes")]
    assert steps == sorted(steps), message
    with psycopg.connect(url) as conn:                 # nothing of the refused migration stayed behind
        assert conn.execute("SELECT count(*) FROM cei.schema_migrations").fetchone()[0] == 9
        conn.execute("UPDATE cei.scene_condition c SET tolerance_minutes = k.tolerance_minutes, original_value ="
                     " k.original_value, original_unit = k.original_unit FROM public.kept k"
                     " WHERE (c.scene_id, c.variable) = (k.scene_id, k.variable)")
        conn.execute("UPDATE cei.scene_tide_change SET lookback_hours = 3 WHERE lookback_hours = 'NaN'")
        conn.execute("DELETE FROM cei.scene WHERE provider_scene_id = %s", (real.provider_scene_id,))
    assert migrate(url, migrations_copy, out=lambda text: None) == [name_0010]
    with PgStore(url) as store:
        assert load_scene_records(REPO_ROOT / real.path, store).ok
    with psycopg.connect(url) as conn:
        assert conn.execute(stored).fetchall() == before


def _hold_back_0012(migrations_copy: Path) -> Path:
    """Leave 0001-0011 in the copy; the file that is returned puts 0012 there when it is renamed to ``.sql``."""
    for later in MIGRATION_FILES[12:]:
        (migrations_copy / later).unlink()
    assert MIGRATION_FILES[11].startswith("0012_")
    return (migrations_copy / MIGRATION_FILES[11]).rename(migrations_copy / f"{MIGRATION_FILES[11]}.later")


def test_migration_0012_applies_to_the_real_records_and_the_seed_and_names_rows_that_break_it(
        database_factory, migrations_copy, tmp_path):
    """The upgrade path: 0001-0011 with the 30 real scene records and the seed, one row against each rule, then 0012."""
    import psycopg
    from estuary_intelligence.pg.migrate import DEFAULT_SEED, MigrationError, connect, migrate, run_sql_file
    from estuary_intelligence.pg.scenes import load_scene_records, review_scene
    from estuary_intelligence.pg.store import PgStore

    held_back = _hold_back_0012(migrations_copy)
    url = database_factory()
    migrate(url, migrations_copy, out=lambda text: None)
    with PgStore(url) as store:
        report = load_scene_records(REPO_ROOT / "results" / "first_scenes", store)
        assert report.ok and len(report.loaded) == 30
    conn = connect(url)
    run_sql_file(conn, DEFAULT_SEED)
    conn.close()
    view = "SELECT to_jsonb(v) - 'manual_reviewed_at_utc' FROM cei.v_scene_conditions v ORDER BY provider_scene_id"
    river, tide = "SYNTHETIC_SEED_RUN_river", "SYNTHETIC_SEED_RUN_tide_met"
    real = report.loaded[0]
    with PgStore(url) as store:
        before = store.db.execute(view).fetchall()
    with psycopg.connect(url) as conn:
        decided = "UPDATE cei.scene SET manual_review_status = 'accepted' WHERE provider_scene_id = %s"
        for scene in (real.provider_scene_id, "SYNTHETIC_SEED_PS_20260701_A"):
            assert conn.execute(decided, (scene,)).rowcount == 1
        moved = conn.execute("UPDATE cei.observation SET run_id = %s WHERE source_id = 'SYNTHETIC_SEED_river'",
                             (tide,)).rowcount
        assert moved > 100 and conn.execute("UPDATE cei.raw_file SET run_id = %s WHERE source_id ="
                                            " 'SYNTHETIC_SEED_river'", (tide,)).rowcount == 1
        half = conn.execute("UPDATE cei.observation SET longitude = NULL WHERE source_id = 'SYNTHETIC_SEED_tide_met'"
                            " AND variable = 'wind_gust'").rowcount
        conn.execute("UPDATE cei.ingest_run SET status = 'failed' WHERE run_id = %s", (river,))
        unit = ("UPDATE cei.scene_condition SET original_unit = %s WHERE variable = 'wind_speed' AND matched AND scene_id ="
                " (SELECT scene_id FROM cei.scene WHERE provider_scene_id = 'SYNTHETIC_SEED_PS_20260701_A')")
        assert conn.execute(unit, ("knots",)).rowcount == 1
        alone = ("UPDATE cei.scene_condition SET original_value = %s WHERE variable = 'discharge' AND matched AND scene_id ="
                 " (SELECT scene_id FROM cei.scene WHERE provider_scene_id = %s) RETURNING original_unit")
        flow = conn.execute("SELECT c.original_value FROM cei.scene_condition c JOIN cei.scene USING (scene_id) WHERE variable"
                            " = 'discharge' AND provider_scene_id = %s", (real.provider_scene_id,)).fetchone()[0]
        assert conn.execute(alone, (None, real.provider_scene_id)).fetchone() == ("ft^3/s",)
    held_back.rename(migrations_copy / MIGRATION_FILES[11])
    with pytest.raises(MigrationError) as refused:
        migrate(url, migrations_copy, out=lambda text: None)
    message = str(refused.value)
    for part in (real.provider_scene_id, "SYNTHETIC_SEED_PS_20260701_A", "pg review", "manual_review_status = 'pending'",
                 f"{moved} observation(s) of SYNTHETIC_SEED_river name run {tide} of SYNTHETIC_SEED_tide_met",
                 f"1 raw file(s) of SYNTHETIC_SEED_river name run {tide} of SYNTHETIC_SEED_tide_met",
                 f"{half} observation(s) of SYNTHETIC_SEED_tide_met", "only one of latitude and longitude",
                 f"run {river} failed", "knots", "wind_speed", "migrate again",
                 f"{real.provider_scene_id} discharge: (no original value) ft^3/s became"):
        assert part in message, message
    with psycopg.connect(url) as conn:                 # nothing of the refused migration stayed behind
        assert conn.execute("SELECT count(*) FROM cei.schema_migrations").fetchone()[0] == 11
    # What the message advises, in a database that is still at 0011.
    with PgStore(url) as store:
        review_scene(store, real.provider, real.provider_scene_id, "accepted", "TEST note", reviews_file=tmp_path / "r")
    with psycopg.connect(url) as conn:
        conn.execute("UPDATE cei.scene SET manual_review_status = 'pending' WHERE provider_scene_id ="
                     " 'SYNTHETIC_SEED_PS_20260701_A'")
        for table in ("observation", "raw_file"):
            conn.execute(f"UPDATE cei.{table} SET run_id = %s WHERE source_id = 'SYNTHETIC_SEED_river'", (river,))
        conn.execute("UPDATE cei.observation SET longitude = -123.8 WHERE longitude IS NULL AND latitude IS NOT NULL")
        conn.execute("UPDATE cei.ingest_run SET error = 'SYNTHETIC: the reason is not known' WHERE run_id = %s", (river,))
        conn.execute(unit, ("m/s",))
        conn.execute(alone, (flow, real.provider_scene_id))
    assert migrate(url, migrations_copy, out=lambda text: None) == [MIGRATION_FILES[11]]
    with PgStore(url) as store:
        assert store.db.execute(
            "SELECT provider_scene_id, manual_review_note FROM cei.v_scene_conditions"
            " WHERE manual_reviewed_at_utc IS NOT NULL").fetchall() == [(real.provider_scene_id, "TEST note")]
        review_scene(store, real.provider, real.provider_scene_id, "pending",
                     "pending: inspect the preview for cloud, haze, glint and footprint before using this scene",
                     reviews_file=tmp_path / "r")
        assert store.db.execute(view).fetchall() == before


def test_migration_0012_takes_all_its_locks_at_once(database_factory, migrations_copy):
    """While it works it asks for no lock it lacks. A request of the page holds the view and waits for its tables;
    if the migration then asked for the view, PostgreSQL would end one of the two."""
    import psycopg
    from estuary_intelligence.pg.migrate import migrate

    text = _hold_back_0012(migrations_copy).read_text(encoding="utf-8")
    first = text.index("$$;") + 3
    url = database_factory()
    migrate(url, migrations_copy, out=lambda text: None)
    held = ("SELECT c.relname, l.mode FROM pg_locks l JOIN pg_class c ON c.oid = l.relation WHERE pid ="
            " pg_backend_pid() AND relnamespace = 'cei'::regnamespace AND relkind IN ('r', 'v') AND l.mode NOT IN"
            " ('AccessShareLock', 'RowShareLock', 'RowExclusiveLock')")
    with psycopg.connect(url) as conn:
        conn.execute(text[:first])
        at_once = set(conn.execute(held))
        conn.execute(text[first:])
        exclusive = {name for name, mode in at_once if mode == "AccessExclusiveLock"}
        assert {name for name, _ in conn.execute(held)} == exclusive, "asked for later"
        assert {"observation", "raw_file", "ingest_run", "scene", "scene_condition", "v_scene_conditions"} <= exclusive
        conn.rollback()


@pytest.mark.parametrize("first, then", [
    ("raw_file", "observation"), ("observation", "raw_file"), ("ingest_run", "observation"), ("scene", "ingest_run")],
    ids=["ingest_after_an_empty_answer", "ingest", "copy_reads_its_runs", "load_scenes"])
def test_migration_0012_and_a_running_writer_do_not_block_each_other(base, database_factory, migrations_copy, first, then):
    """The migration starts between two statements of a writer. The writer goes on, and the migration follows."""
    import psycopg
    from estuary_intelligence.pg.migrate import MigrationError, migrate

    held_back = _hold_back_0012(migrations_copy)
    url = database_factory()
    migrate(url, migrations_copy, out=lambda text: None)
    held_back.rename(migrations_copy / MIGRATION_FILES[11])
    result = []

    def upgrade():
        try:
            result.append(migrate(url, migrations_copy, out=lambda text: None))
        except MigrationError as exc:
            result.append(str(exc))

    migration = threading.Thread(target=upgrade)
    with psycopg.connect(url) as writer, psycopg.connect(url, autocommit=True) as watcher:
        writer.execute(f"UPDATE cei.{first} SET data_origin = data_origin" if first != "raw_file"
                       else "UPDATE cei.raw_file SET note = note")
        migration.start()
        deadline = time.monotonic() + 10
        while not watcher.execute("SELECT 1 FROM pg_stat_activity WHERE datname = current_database() AND application_name ="
                                  " 'cei-migrate' AND (wait_event_type = 'Lock' OR wait_event = 'PgSleep')").fetchone():
            assert time.monotonic() < deadline, "the migration does not wait for the writer"
            time.sleep(0.01)
        writer.execute(f"SELECT count(*) FROM cei.{then}")
        writer.commit()
    migration.join(timeout=30)
    assert result == [[MIGRATION_FILES[11]]]


# --------------------------------------------------------------------------- nearest_observation

def _nearest(conn, at: datetime, minutes: float, *, variable="water_level", station=STATION, source=None):
    rows = conn.execute(
        "SELECT timestamp_utc, value, offset_minutes, unit, dataset, data_origin FROM cei.nearest_observation("
        "%s, %s, %s, make_interval(secs => %s), %s)", (variable, station, at, minutes * 60.0, source)).fetchall()
    conn.rollback()
    return rows


@pytest.fixture
def series(base):
    """SYNTHETIC water levels at T0-12, T0-6 (NULL), T0+6, T0+10 minutes, plus a date-labelled row at T0."""
    conn, _ = base
    for minutes, value in ((-12, 1.2), (-6, None), (6, 0.6), (10, 1.0)):
        _insert(conn, "observation", _observation(timestamp_utc=T0 + timedelta(minutes=minutes), value=value))
    # A daily mean stored at the same instant as a date label: not an instant.
    _insert(conn, "observation", _observation(dataset="synthetic_test_daily", time_basis="utc_day",
                                              aggregation="daily_mean", value=9.9))
    conn.commit()
    return conn


def test_nearest_observation_skips_null_readings(series):
    """T0-7 min: the NULL at T0-6 is nearest but is skipped; the reading at T0-12 is returned."""
    rows = _nearest(series, T0 - timedelta(minutes=7), 30)
    assert len(rows) == 1
    stamp, value, offset, unit, dataset, origin = rows[0]
    assert (stamp, value, offset) == (T0 - timedelta(minutes=12), 1.2, 5.0)
    assert (unit, dataset, origin) == ("m", "synthetic_test", "synthetic")


def test_nearest_observation_tie_goes_to_the_earlier_reading(series):
    """T0-3 min is 9 minutes from both T0-12 and T0+6."""
    rows = _nearest(series, T0 - timedelta(minutes=3), 30)
    assert [(r[0], r[1], r[2]) for r in rows] == [(T0 - timedelta(minutes=12), 1.2, 9.0)]


def test_nearest_observation_respects_the_tolerance_inclusive(series):
    at = T0 + timedelta(minutes=20)                       # nearest non-null reading is T0+10
    assert _nearest(series, at, 9.99) == []               # nothing within tolerance: zero rows
    assert [(r[0], r[2]) for r in _nearest(series, at, 10)] == [(T0 + timedelta(minutes=10), 10.0)]
    assert _nearest(series, T0 + timedelta(hours=5), 30) == []


def test_nearest_observation_ignores_rows_that_are_not_instants(series):
    """The date-labelled row sits exactly at T0 with value 9.9 and must never be returned."""
    rows = _nearest(series, T0, 30)
    assert [(r[0], r[1], r[4]) for r in rows] == [(T0 + timedelta(minutes=6), 0.6, "synthetic_test")]
    assert _count(series, "observation", "timestamp_utc = %s AND time_basis = 'utc_day'", (T0,)) == 1


def test_nearest_observation_filters_by_variable_station_and_source_and_never_interpolates(series):
    assert _nearest(series, T0, 30, variable="wind_speed") == []
    assert _nearest(series, T0, 30, station="SYNTHETIC_TEST_NO_STATION") == []
    assert _nearest(series, T0, 30, source="SYNTHETIC_TEST_no_source") == []
    assert len(_nearest(series, T0, 30, source=SRC)) == 1
    stored = {1.2, 0.6, 1.0}
    for minutes in range(-15, 16):
        rows = _nearest(series, T0 + timedelta(minutes=minutes), 30)
        assert len(rows) == 1 and rows[0][1] in stored       # always a stored reading, never a blend


def test_a_synthetic_reading_is_never_matched_to_a_real_scene(pg_url, pg_store):
    """A SYNTHETIC reading put at the station and instant of a real scene, where no real one is stored."""
    from estuary_intelligence.pg.scenes import load_scene_records

    records = REPO_ROOT / "results" / "first_scenes"
    assert load_scene_records(records / "S2B_T10TDS_20261021T191431_L2A" / "first_scene_record.json", pg_store).ok
    conn = pg_store.db
    source, station, at = conn.execute(
        "SELECT c.source_id, c.station_id, s.acquired_utc FROM cei.scene s JOIN cei.scene_condition c USING (scene_id)"
        " WHERE c.variable = 'water_level'").fetchone()
    _insert(conn, "source", _source())
    _insert(conn, "ingest_run", _run(source_id=source))
    _insert(conn, "observation", _observation(source_id=source, station_id=station, timestamp_utc=at, value=1.23))
    conn.commit()
    live = conn.execute("SELECT live_matched, live_value, live_data_origin FROM cei.v_scene_nearest_observation"
                        " WHERE variable = 'water_level'").fetchall()
    assert live == [(False, None, None)]
    assert _nearest(conn, at, 30, station=station) == []            # the function on its own: real unless asked
    asked = conn.execute("SELECT value, data_origin FROM cei.nearest_observation('water_level', %s, %s,"
                         " interval '30 minutes', NULL, 'synthetic')", (station, at)).fetchall()
    assert asked == [(1.23, "synthetic")]


def test_a_synthetic_scene_still_matches_the_synthetic_readings_of_the_seed(seeded_pg_url):
    import psycopg

    with psycopg.connect(seeded_pg_url) as conn:
        found = conn.execute("SELECT live_data_origin, count(*) FROM cei.v_scene_nearest_observation"
                             " WHERE data_origin = 'synthetic' AND recorded_matched GROUP BY 1").fetchall()
    assert [origin for origin, _ in found] == ["synthetic"]


def test_nearest_observation_offset_is_rounded_to_two_decimals_but_tolerance_is_not(series):
    at = T0 + timedelta(minutes=10, seconds=20, milliseconds=100)     # 20.1 s after the reading at T0+10
    rows = _nearest(series, at, 30)
    assert rows[0][2] == 0.34                                         # 0.335 min -> 0.34
    assert _nearest(series, T0 + timedelta(minutes=40, milliseconds=200), 30) == []    # 30.0033 min: outside


def test_observations_screened_flags_without_changing_values(series):
    """View port of the SQLite screen: null_value / pass / out_of_plausible_range; rows are all kept."""
    _insert(series, "observation", _observation(timestamp_utc=T0 + timedelta(hours=1), value=99.0))
    _insert(series, "observation", _observation(timestamp_utc=T0 + timedelta(hours=2), variable="boats_sampled",
                                                unit="count", value=3.0))
    series.commit()
    rows = series.execute("SELECT variable, value, screen_flag FROM cei.observations_screened "
                          "ORDER BY timestamp_utc, dataset").fetchall()
    series.rollback()
    flags = [flag for _, _, flag in rows]
    assert flags.count("null_value") == 1 and flags.count("out_of_plausible_range") == 2    # 9.9 and 99.0 m
    assert flags.count("no_range_defined") == 1 and flags.count("pass") == 3
    assert len(rows) == _count(series, "observation") == 7


def _site_range_cases() -> list[tuple[str, float | None]]:
    """(dataset, SYNTHETIC salinity) at, just inside and just outside both ends of every site range."""
    import math
    from estuary_intelligence.ingest.units import SITE_RANGES

    cases: list[tuple[str, float | None]] = []
    for (_, dataset, _), (lo, hi) in sorted(SITE_RANGES.items()):
        cases += [(dataset, v) for v in (0.0, math.nextafter(lo, -1), lo, 33.6, hi, math.nextafter(hi, 99), None)]
    return cases + [("saturn04_30_B_CT", 0.0), ("saturn04_30_B_CT", 43.0)]      # river: general range only


def test_observations_screened_gives_the_flags_of_the_sqlite_view(pg_url, tmp_path):
    """The same rows in both stores get the same flag, SATURN-02 out-of-water salinity included."""
    from datetime import date
    from estuary_intelligence.ingest.core import Observation, Store
    from estuary_intelligence.pg.store import PgStore

    rows = [Observation("cmop_saturn", dataset, dataset.split("_")[0],
                        (T0 + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M:%SZ"), "instant_utc", "salinity",
                        "instantaneous", value, "PSU", None, None)
            for i, (dataset, value) in enumerate(_site_range_cases())]
    sqlite, pg = Store(tmp_path / "cei.sqlite"), PgStore(pg_url, data_origin="synthetic")
    try:
        for store in (sqlite, pg):
            store.upsert_observations(rows, store.start_run("cmop_saturn", "backfill", date(2026, 7, 1), date(2026, 7, 3)))
        expected = sqlite.db.execute(
            "SELECT dataset, value, screen_flag FROM observations_screened ORDER BY timestamp_utc").fetchall()
        stored = pg.db.execute(
            "SELECT dataset, value, screen_flag FROM cei.observations_screened ORDER BY timestamp_utc").fetchall()
    finally:
        sqlite.close()
        pg.close()
    assert ("saturn02_3500_P_CT", 0.0, "out_of_plausible_range") in expected
    assert ("saturn04_30_B_CT", 0.0, "pass") in expected
    assert [tuple(row) for row in stored] == expected and len(stored) == len(rows)


# --------------------------------------------------------------------------- season (FR-08)

def _utc(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


@pytest.mark.parametrize("instant, season, start_year, local_date", [
    # Pacific Standard Time is UTC-8: local midnight on 1 December is 08:00:00Z.
    ("2026-12-01T07:59:59Z", "autumn", 2026, "2026-11-30"),
    ("2026-12-01T08:00:00Z", "winter", 2026, "2026-12-01"),
    ("2026-01-15T12:00:00Z", "winter", 2025, "2026-01-15"),
    ("2026-03-01T07:59:59Z", "winter", 2025, "2026-02-28"),
    ("2026-03-01T08:00:00Z", "spring", 2026, "2026-03-01"),
    # Pacific Daylight Time is UTC-7: local midnight on 1 June and 1 September is 07:00:00Z.
    ("2026-06-01T06:59:59Z", "spring", 2026, "2026-05-31"),
    ("2026-06-01T07:00:00Z", "summer", 2026, "2026-06-01"),
    ("2026-09-01T06:59:59Z", "summer", 2026, "2026-08-31"),
    ("2026-09-01T07:00:00Z", "autumn", 2026, "2026-09-01"),
    ("2027-01-01T07:59:59Z", "winter", 2026, "2026-12-31"),
    ("2027-01-01T08:00:00Z", "winter", 2026, "2027-01-01"),
])
def test_season_functions_use_the_america_los_angeles_calendar_month(pg_conn, instant, season, start_year,
                                                                      local_date):
    row = pg_conn.execute("SELECT cei.season_of(%s), cei.season_start_year(%s), cei.local_date(%s)::text",
                          [_utc(instant)] * 3).fetchone()
    assert row == (season, start_year, local_date)


def test_season_does_not_depend_on_the_session_time_zone(pg_conn):
    instant = _utc("2026-12-01T07:59:59Z")
    seen = set()
    for zone in ("UTC", "Asia/Tokyo", "America/New_York"):
        pg_conn.execute("SELECT set_config('TimeZone', %s, true)", (zone,))
        seen.add(pg_conn.execute("SELECT cei.season_of(%s), cei.local_date(%s)::text", (instant, instant)).fetchone())
    pg_conn.rollback()
    assert seen == {("autumn", "2026-11-30")}


def test_scene_season_columns_are_generated_from_the_acquisition_time(base):
    conn, scene_id = base
    import psycopg

    row = conn.execute("SELECT season, season_start_year, acquired_local_date::text FROM cei.scene "
                       "WHERE scene_id = %s", (scene_id,)).fetchone()
    assert row == ("summer", 2026, "2026-07-01")
    conn.execute("UPDATE cei.scene SET acquired_utc = %s WHERE scene_id = %s", (_utc("2026-12-01T07:59:59Z"), scene_id))
    assert conn.execute("SELECT season, acquired_local_date::text FROM cei.scene WHERE scene_id = %s",
                        (scene_id,)).fetchone() == ("autumn", "2026-11-30")
    with pytest.raises(psycopg.Error) as caught:              # a generated column cannot be written
        conn.execute("UPDATE cei.scene SET season = 'winter' WHERE scene_id = %s", (scene_id,))
    conn.rollback()
    assert caught.value.sqlstate == "428C9"


def test_season_lookup_holds_the_four_meteorological_seasons(pg_conn):
    rows = pg_conn.execute("SELECT season, months FROM cei.season ORDER BY sort_order").fetchall()
    assert rows == [("winter", [12, 1, 2]), ("spring", [3, 4, 5]), ("summer", [6, 7, 8]), ("autumn", [9, 10, 11])]
    by_month = {m: s for s, months in rows for m in months}
    for month in range(1, 13):                                 # the function and the lookup table agree
        assert pg_conn.execute("SELECT cei.season_of(make_timestamptz(2026, %s, 15, 20, 0, 0, 'UTC'))",
                               (month,)).fetchone()[0] == by_month[month]


# --------------------------------------------------------------------------- row-level security

def test_row_level_security_is_on_with_exactly_one_select_policy_per_table(pg_conn):
    tables = pg_conn.execute(
        "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity FROM pg_class c JOIN pg_namespace n "
        "ON n.oid = c.relnamespace WHERE n.nspname = 'cei' AND c.relkind = 'r' ORDER BY 1").fetchall()
    policies = pg_conn.execute(
        "SELECT tablename, policyname, cmd, roles::text, qual, permissive FROM pg_policies "
        "WHERE schemaname = 'cei' ORDER BY 1").fetchall()
    names = [t[0] for t in tables]
    assert set(names) == FR01_TABLES | SUPPORTING_TABLES and len(names) == 15
    assert all(enabled and not forced for _, enabled, forced in tables)
    assert [p[0] for p in policies] == names                   # exactly one policy per table
    for table, policy, command, roles, qual, permissive in policies:
        assert (policy, command, roles, qual, permissive) == (f"{table}_read_all", "SELECT", "{public}", "true",
                                                              "PERMISSIVE")


def test_a_non_owner_role_can_read_but_cannot_write_even_with_write_privileges(database_factory):
    """A throwaway role is granted INSERT/UPDATE/DELETE by mistake; RLS still refuses every write."""
    import psycopg
    from psycopg import sql

    url = database_factory(migrated=True)
    role = f"cei_test_role_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    ident = sql.Identifier(role)
    with psycopg.connect(url, autocommit=True) as owner:
        try:
            owner.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(ident))
        except psycopg.Error as exc:
            pytest.skip(f"the test connection may not create a role ({type(exc).__name__}); "
                        "the non-owner write check needs CREATEROLE")
        try:
            _insert(owner, "source", _source())
            _insert(owner, "ingest_run", _run())
            _insert(owner, "station", _station())
            _insert(owner, "scene", _scene())
            owner.execute(sql.SQL("GRANT USAGE ON SCHEMA cei TO {}").format(ident))
            owner.execute(sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA cei TO {}").format(ident))
            with psycopg.connect(url) as conn:
                conn.execute(sql.SQL("SET ROLE {}").format(ident))
                assert conn.execute("SELECT current_user").fetchone()[0] == role
                assert conn.execute("SELECT count(*) FROM cei.scene").fetchone()[0] == 1          # reads
                assert conn.execute("SELECT count(*) FROM cei.v_scene_conditions").fetchone()[0] == 1
                assert conn.execute("SELECT count(*) FROM cei.variable").fetchone()[0] > 0
                conn.commit()
                for table, row in (("station", _station(station_id=STATION + "_B")),
                                   ("scene", _scene(provider_scene_id=SCENE + "_B")),
                                   ("source", _source(source_id=SRC + "_B"))):
                    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"):
                        _insert(conn, table, row)
                    conn.rollback()
                    conn.execute(sql.SQL("SET ROLE {}").format(ident))
                assert conn.execute("UPDATE cei.scene SET manual_review_status = 'accepted'").rowcount == 0
                assert conn.execute("DELETE FROM cei.scene").rowcount == 0
                assert conn.execute("DELETE FROM cei.variable").rowcount == 0
                assert conn.execute("DELETE FROM cei.schema_migrations").rowcount == 0
                conn.commit()
            assert owner.execute("SELECT count(*), min(manual_review_status) FROM cei.scene").fetchone() == (1, "pending")
            assert owner.execute("SELECT count(*) FROM cei.station").fetchone()[0] == 1
            assert owner.execute("SELECT count(*) FROM cei.schema_migrations").fetchone()[0] == len(MIGRATION_FILES)
        finally:
            owner.execute(sql.SQL("DROP OWNED BY {}").format(ident))
            owner.execute(sql.SQL("DROP ROLE {}").format(ident))
        assert owner.execute("SELECT count(*) FROM pg_roles WHERE rolname = %s", (role,)).fetchone()[0] == 0


def _throwaway_role(owner):
    """Create a NOLOGIN role for one test, or SKIP when the test connection may not. Returns its name."""
    import psycopg
    from psycopg import sql

    role = f"cei_test_role_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    try:
        owner.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(role)))
    except psycopg.Error as exc:
        pytest.skip(f"the test connection may not create a role ({type(exc).__name__}); "
                    "the non-owner privilege check needs CREATEROLE")
    return role


def test_a_role_with_only_what_the_migrations_grant_cannot_truncate_or_write(database_factory):
    """S-4: row-level security does not apply to TRUNCATE; it is prevented by not granting it (0006).

    The role gets schema USAGE and exactly the table privilege the migrations give the Supabase
    API roles (SELECT), plus whatever PUBLIC holds. TRUNCATE on every cei table is refused for
    lack of the privilege, and the rows are still there.
    """
    import psycopg
    from psycopg import sql

    url = database_factory(migrated=True)
    with psycopg.connect(url, autocommit=True) as owner:
        role = _throwaway_role(owner)
        ident = sql.Identifier(role)
        try:
            _insert(owner, "source", _source())
            _insert(owner, "ingest_run", _run())
            _insert(owner, "station", _station())
            scene_id = _insert(owner, "scene", _scene(), returning="scene_id")
            owner.execute("INSERT INTO cei.scene_check (scene_id, check_name, passed) VALUES (%s, %s, true)",
                          (scene_id, "synthetic_test_check"))
            owner.execute(sql.SQL("GRANT USAGE ON SCHEMA cei TO {}").format(ident))
            owner.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA cei TO {}").format(ident))
            tables = [r[0] for r in owner.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'cei' ORDER BY 1")]
            assert len(tables) == 15
            before = {t: owner.execute(sql.SQL("SELECT count(*) FROM cei.{}").format(sql.Identifier(t))).fetchone()[0]
                      for t in tables}
            assert before["scene_check"] == 1 and before["scene"] == 1
            held = owner.execute(
                "SELECT t.tablename, p.privilege FROM pg_tables t, "
                "unnest(ARRAY['INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) AS p(privilege) "
                "WHERE t.schemaname = 'cei' AND has_table_privilege(%s, format('cei.%%I', t.tablename), p.privilege)",
                (role,)).fetchall()
            assert held == []                                # nothing but SELECT, directly or through PUBLIC
            with psycopg.connect(url) as conn:
                conn.execute(sql.SQL("SET ROLE {}").format(ident))
                assert conn.execute("SELECT count(*) FROM cei.scene_check").fetchone()[0] == 1      # it can read
                conn.commit()
                for table in tables:
                    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="permission denied"):
                        conn.execute(sql.SQL("TRUNCATE cei.{} CASCADE").format(sql.Identifier(table)))
                    conn.rollback()
                    conn.execute(sql.SQL("SET ROLE {}").format(ident))
                for statement in ("DELETE FROM cei.scene_check", "UPDATE cei.scene SET manual_review_status = 'accepted'",
                                  "INSERT INTO cei.season (season, sort_order, months, description) VALUES ('SYNTHETIC_TEST_season', 4, '{1}', 'SYNTHETIC')"):
                    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="permission denied"):
                        conn.execute(statement)
                    conn.rollback()
                    conn.execute(sql.SQL("SET ROLE {}").format(ident))
            after = {t: owner.execute(sql.SQL("SELECT count(*) FROM cei.{}").format(sql.Identifier(t))).fetchone()[0]
                     for t in tables}
            assert after == before
        finally:
            owner.execute(sql.SQL("DROP OWNED BY {}").format(ident))
            owner.execute(sql.SQL("DROP ROLE {}").format(ident))


def test_truncate_is_outside_row_level_security_so_it_must_never_be_granted(database_factory):
    """The limit of the guarantee, pinned: a mistaken TRUNCATE grant empties a table despite the policies.

    INSERT and DELETE granted by the same mistake are still stopped by row-level security. This is why
    0006 corrects the header comment of 0005 and why DATA_MODEL.md says read-only access depends on
    not granting TRUNCATE. SYNTHETIC rows in a temporary database.
    """
    import psycopg
    from psycopg import sql

    url = database_factory(migrated=True)
    with psycopg.connect(url, autocommit=True) as owner:
        role = _throwaway_role(owner)
        ident = sql.Identifier(role)
        try:
            _insert(owner, "source", _source())
            _insert(owner, "ingest_run", _run())
            _insert(owner, "station", _station())
            scene_id = _insert(owner, "scene", _scene(), returning="scene_id")
            owner.execute("INSERT INTO cei.scene_check (scene_id, check_name, passed) VALUES (%s, %s, true)",
                          (scene_id, "synthetic_test_check"))
            owner.execute(sql.SQL("GRANT USAGE ON SCHEMA cei TO {}").format(ident))
            owner.execute(sql.SQL("GRANT SELECT, INSERT, DELETE, TRUNCATE ON cei.scene_check TO {}").format(ident))
            with psycopg.connect(url) as conn:
                conn.execute(sql.SQL("SET ROLE {}").format(ident))
                with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"):
                    conn.execute("INSERT INTO cei.scene_check (scene_id, check_name, passed) VALUES (%s, %s, true)",
                                 (scene_id, "synthetic_test_check_2"))
                conn.rollback()
                conn.execute(sql.SQL("SET ROLE {}").format(ident))
                assert conn.execute("DELETE FROM cei.scene_check").rowcount == 0        # RLS: no row visible to DELETE
                conn.commit()
                assert owner.execute("SELECT count(*) FROM cei.scene_check").fetchone()[0] == 1
                conn.execute("TRUNCATE cei.scene_check")                                 # not covered by RLS
                conn.commit()
            assert owner.execute("SELECT count(*) FROM cei.scene_check").fetchone()[0] == 0
        finally:
            owner.execute(sql.SQL("DROP OWNED BY {}").format(ident))
            owner.execute(sql.SQL("DROP ROLE {}").format(ident))


def test_migration_0006_on_a_database_at_0005_revokes_a_mistaken_public_grant_and_adds_the_copy_mode(
        database_factory, migrations_copy):
    """The upgrade path: 0001-0005 applied earlier, a mistaken grant to PUBLIC, then 0006 alone."""
    import psycopg
    from psycopg import sql
    from estuary_intelligence.pg.migrate import migrate

    name_0006 = "0006_revoke_truncate_and_sqlite_copy_mode.sql"
    assert MIGRATION_FILES[5] == name_0006
    held_back = (migrations_copy / name_0006).read_text(encoding="utf-8")
    for later in MIGRATION_FILES[5:]:
        (migrations_copy / later).unlink()
    url = database_factory()
    assert migrate(url, migrations_copy, out=lambda text: None) == MIGRATION_FILES[:5]
    with psycopg.connect(url, autocommit=True) as owner:
        role = _throwaway_role(owner)
        ident = sql.Identifier(role)
        try:
            _insert(owner, "source", _source())
            _insert(owner, "ingest_run", _run())                          # mode backfill, written before 0006
            with pytest.raises(psycopg.errors.CheckViolation, match="ingest_run_mode_check"):
                _insert(owner, "ingest_run", _run(run_id=RUN + "_COPY", mode="sqlite_copy"))
            owner.execute("GRANT TRUNCATE, INSERT, REFERENCES, TRIGGER ON ALL TABLES IN SCHEMA cei TO PUBLIC")
            owner.execute(sql.SQL("GRANT USAGE ON SCHEMA cei TO {}").format(ident))
            assert owner.execute("SELECT has_table_privilege(%s, 'cei.ingest_run', 'TRUNCATE')", (role,)).fetchone()[0]

            (migrations_copy / name_0006).write_text(held_back, encoding="utf-8")
            assert migrate(url, migrations_copy, out=lambda text: None) == [name_0006]

            left = owner.execute(
                "SELECT table_name, privilege_type FROM information_schema.role_table_grants "
                "WHERE table_schema = 'cei' AND grantee = 'PUBLIC'").fetchall()
            assert left == []
            with psycopg.connect(url) as conn:
                conn.execute(sql.SQL("SET ROLE {}").format(ident))
                with pytest.raises(psycopg.errors.InsufficientPrivilege, match="permission denied"):
                    conn.execute("TRUNCATE cei.ingest_run CASCADE")
            _insert(owner, "ingest_run", _run(run_id=RUN + "_COPY", mode="sqlite_copy"))
            assert owner.execute("SELECT run_id, mode FROM cei.ingest_run ORDER BY 1").fetchall() == [
                (RUN, "backfill"), (RUN + "_COPY", "sqlite_copy")]       # the earlier run is not rewritten
            with pytest.raises(psycopg.errors.CheckViolation, match="ingest_run_mode_check"):
                _insert(owner, "ingest_run", _run(run_id=RUN + "_X", mode="replay"))
        finally:
            owner.execute(sql.SQL("DROP OWNED BY {}").format(ident))
            owner.execute(sql.SQL("DROP ROLE {}").format(ident))


def test_migration_0007_on_a_database_at_0006_reflags_stored_rows_and_keeps_readers_working(
        database_factory, migrations_copy):
    """The upgrade path: rows and a read-only role exist, then 0007 alone.

    The view runs with the caller's rights, so a role that could read it before must be able to
    read the table 0007 adds; a role that could not read ``cei.variable`` gains nothing.
    """
    import psycopg
    from psycopg import sql
    from estuary_intelligence.pg.migrate import migrate

    name_0007 = "0007_dataset_screening_ranges.sql"
    assert MIGRATION_FILES[6] == name_0007
    held_back = (migrations_copy / name_0007).read_text(encoding="utf-8")
    for later in MIGRATION_FILES[6:]:
        (migrations_copy / later).unlink()
    url = database_factory()
    assert migrate(url, migrations_copy, out=lambda text: None) == MIGRATION_FILES[:6]
    query = "SELECT value, screen_flag FROM cei.observations_screened"
    with psycopg.connect(url, autocommit=True) as owner:
        reader, stranger = _throwaway_role(owner), _throwaway_role(owner)
        try:
            _insert(owner, "ingest_run", _run(source_id="cmop_saturn"))
            _insert(owner, "station", _station(source_id="cmop_saturn"))
            _insert(owner, "observation", _observation(source_id="cmop_saturn", dataset="saturn02_3500_P_CT",
                                                       variable="salinity", unit="PSU", value=0.5))
            owner.execute(sql.SQL("GRANT USAGE ON SCHEMA cei TO {}, {}").format(
                sql.Identifier(reader), sql.Identifier(stranger)))
            owner.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA cei TO {}").format(sql.Identifier(reader)))
            assert owner.execute(query).fetchall() == [(0.5, "pass")]                  # the gap 0007 closes

            (migrations_copy / name_0007).write_text(held_back, encoding="utf-8")
            assert migrate(url, migrations_copy, out=lambda text: None) == [name_0007]

            with psycopg.connect(url) as conn:
                conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(reader)))
                assert conn.execute(query).fetchall() == [(0.5, "out_of_plausible_range")]   # value unchanged
            privileges = "SELECT p, has_table_privilege(%s, 'cei.dataset_range', p) FROM unnest(ARRAY[" \
                         "'SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) AS p"
            assert {p for p, held in owner.execute(privileges, (reader,)).fetchall() if held} == {"SELECT"}
            assert {p for p, held in owner.execute(privileges, (stranger,)).fetchall() if held} == set()
        finally:
            for role in (reader, stranger):
                owner.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
                owner.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


def test_migration_0008_on_a_database_at_0007_keeps_rows_and_gives_readers_the_new_objects(
        database_factory, migrations_copy):
    """The upgrade path: a stored haul and a read-only role exist, then 0008 alone.

    A role that could read ``cei.observation`` can read the per-tow view, and one that could read
    ``cei.ingest_run`` can read ``cei.sqlite_copy``. Nobody gains a write privilege, and a role that
    could read neither gains nothing.
    """
    import psycopg
    from psycopg import sql
    from estuary_intelligence.pg.migrate import migrate

    name_0008 = "0008_crab_per_tow_and_copy_record.sql"
    assert MIGRATION_FILES[7] == name_0008
    held_back = (migrations_copy / name_0008).read_text(encoding="utf-8")
    for later in MIGRATION_FILES[7:]:
        (migrations_copy / later).unlink()
    url = database_factory()
    assert migrate(url, migrations_copy, out=lambda text: None) == MIGRATION_FILES[:7]
    with psycopg.connect(url, autocommit=True) as owner:
        reader, stranger = _throwaway_role(owner), _throwaway_role(owner)
        try:
            _insert(owner, "ingest_run", _run(source_id="nwfsc_trawl"))
            _insert(owner, "station", _station(source_id="nwfsc_trawl"))
            _insert(owner, "observation", _observation(source_id="nwfsc_trawl", dataset="haul", depth_m=66.9,
                                                       variable="bottom_salinity", unit="PSU", value=33.0))
            before = owner.execute("SELECT * FROM cei.observation").fetchall()
            owner.execute(sql.SQL("GRANT USAGE ON SCHEMA cei TO {}, {}").format(
                sql.Identifier(reader), sql.Identifier(stranger)))
            owner.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA cei TO {}").format(sql.Identifier(reader)))

            (migrations_copy / name_0008).write_text(held_back, encoding="utf-8")
            assert migrate(url, migrations_copy, out=lambda text: None) == [name_0008]

            assert owner.execute("SELECT * FROM cei.observation").fetchall() == before
            with psycopg.connect(url) as conn:
                conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(reader)))
                assert conn.execute("SELECT catch_status, crab_count_filled, depth_m "
                                    "FROM cei.nwfsc_dungeness_per_tow").fetchall() == [("unknown", None, 66.9)]
                assert conn.execute("SELECT count(*) FROM cei.sqlite_copy").fetchone()[0] == 0
            privileges = "SELECT p, has_table_privilege(%s, %s, p) FROM unnest(ARRAY[" \
                         "'SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) AS p"
            for name in ("cei.nwfsc_dungeness_per_tow", "cei.sqlite_copy"):
                assert {p for p, held in owner.execute(privileges, (reader, name)).fetchall() if held} == {"SELECT"}
                assert {p for p, held in owner.execute(privileges, (stranger, name)).fetchall() if held} == set()
        finally:
            for role in (reader, stranger):
                owner.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
                owner.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


def test_migration_0008_takes_back_what_default_privileges_give_on_its_new_objects(database_factory, migrations_copy):
    """Supabase gives ``anon`` and ``authenticated`` every privilege on a new table by default privileges.

    RLS does not cover TRUNCATE, and a view has no RLS, so 0008 must revoke them. The two roles are
    made here if the server lacks them. This is plain PostgreSQL, not a Supabase test.
    """
    import psycopg
    from psycopg import sql
    from estuary_intelligence.pg.migrate import migrate

    held_back = (migrations_copy / MIGRATION_FILES[7]).read_text(encoding="utf-8")
    for later in MIGRATION_FILES[7:]:
        (migrations_copy / later).unlink()
    url = database_factory()
    with psycopg.connect(url, autocommit=True) as owner:
        stranger = _throwaway_role(owner)
        missing = [r for r in ("anon", "authenticated")
                   if not owner.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (r,)).fetchone()]
        for role in missing:
            owner.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(role)))
        try:
            migrate(url, migrations_copy, out=lambda text: None)
            owner.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA cei GRANT ALL ON TABLES TO anon, authenticated, PUBLIC")
            (migrations_copy / MIGRATION_FILES[7]).write_text(held_back, encoding="utf-8")
            assert migrate(url, migrations_copy, out=lambda text: None) == [MIGRATION_FILES[7]]
            for name in ("cei.nwfsc_dungeness_per_tow", "cei.sqlite_copy"):
                for role, expected in (("anon", {"SELECT"}), ("authenticated", {"SELECT"}), (stranger, set())):
                    held = owner.execute(
                        "SELECT p FROM unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES',"
                        "'TRIGGER']) AS p WHERE has_table_privilege(%s, %s, p)", (role, name)).fetchall()
                    assert {p for p, in held} == expected, (name, role)
        finally:
            for role in (stranger, *missing):
                owner.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
                owner.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


def test_migration_0006_corrects_the_0005_comment_and_revokes_what_rls_does_not_cover():
    """The correction is in the migration text itself, and 0005 is byte-for-byte what was applied."""
    text = (MIGRATIONS_DIR / "0006_revoke_truncate_and_sqlite_copy_mode.sql").read_text(encoding="utf-8")
    header = " ".join(line[2:].strip() for line in text.splitlines() if line.startswith("--"))
    assert "CORRECTION to the header comment of 0005_row_level_security.sql" in header
    assert "does not apply row-level security to TRUNCATE" in header
    assert "prevented only by NOT GRANTING the privilege" in header
    sql_text = _sql_without_comments(text, keep_literals=True)
    revokes = re.findall(r"REVOKE\s+([A-Z, ]+?)\s+ON ALL TABLES IN SCHEMA cei FROM (PUBLIC|%I)", sql_text)
    assert [target for _, target in revokes] == ["PUBLIC", "%I"]
    for privileges, _ in revokes:
        assert {p.strip() for p in privileges.split(",")} == {"TRUNCATE", "INSERT", "UPDATE", "DELETE",
                                                              "REFERENCES", "TRIGGER"}
    assert not re.search(r"\bGRANT\b", sql_text)
    # 0005 is unchanged: the runner refuses an applied file whose bytes differ.
    assert _sha256(MIGRATIONS_DIR / "0005_row_level_security.sql").startswith("8eb310d3")


def test_no_write_privilege_is_granted_to_public_or_the_supabase_api_roles(database_factory):
    """0005 grants SELECT to ``anon``/``authenticated`` only where those roles exist, and never a write.

    On plain PostgreSQL the roles are absent, so this checks the guard and the absence of write
    grants. It is not a Supabase test: no hosted project has been connected.
    """
    import psycopg

    url = database_factory(migrated=True)
    with psycopg.connect(url) as conn:
        writers = conn.execute(
            "SELECT grantee, table_name, privilege_type FROM information_schema.role_table_grants "
            "WHERE table_schema = 'cei' AND grantee IN ('anon', 'authenticated', 'PUBLIC') "
            "AND privilege_type <> 'SELECT'").fetchall()
    assert writers == []


# --------------------------------------------------------------------------- vocabulary drift

def test_variable_table_equals_the_canonical_units_and_plausible_ranges_in_code(pg_conn):
    """``cei.variable`` is generated from ``ingest/units.py``; a change there needs a new migration."""
    from estuary_intelligence.ingest import units

    rows = pg_conn.execute("SELECT variable, canonical_unit, plausible_min, plausible_max FROM cei.variable").fetchall()
    assert {v: u for v, u, _, _ in rows} == dict(units.CANONICAL_UNITS)
    stored_ranges = {v: (lo, hi) for v, _, lo, hi in rows if lo is not None}
    assert stored_ranges == {v: (float(lo), float(hi)) for v, (lo, hi) in units.PLAUSIBLE_RANGES.items()}
    assert all((lo is None) == (hi is None) for _, _, lo, hi in rows)
    assert len(rows) == len(units.CANONICAL_UNITS)


def test_dataset_range_table_equals_the_site_ranges_in_code(pg_conn):
    """``cei.dataset_range`` is ``units.SITE_RANGES``; a change there needs a new migration."""
    from estuary_intelligence.ingest import units

    rows = pg_conn.execute("SELECT source_id, dataset, variable, plausible_min, plausible_max "
                           "FROM cei.dataset_range").fetchall()
    assert len(units.SITE_RANGES) > 0
    assert {(s, d, v): (lo, hi) for s, d, v, lo, hi in rows} == units.SITE_RANGES


@pytest.mark.parametrize("over, error", [
    ({"plausible_min": 43.0}, "CheckViolation"),                   # min above max
    ({"plausible_max": None}, "NotNullViolation"),
    ({"variable": "not_a_variable"}, "ForeignKeyViolation"),
    ({"source_id": "not_a_source"}, "ForeignKeyViolation"),
    ({"dataset": "saturn02_100_P_CT"}, "UniqueViolation"),         # one range per dataset and variable
])
def test_dataset_range_rejects_rows_that_cannot_be_a_range(pg_conn, over, error):
    import psycopg

    row = {"source_id": "cmop_saturn", "dataset": "SYNTHETIC_TEST_dataset", "variable": "salinity",
           "plausible_min": 5.0, "plausible_max": 42.0, "reason": "SYNTHETIC test row", **over}
    with pytest.raises(getattr(psycopg.errors, error)):
        _insert(pg_conn, "dataset_range", row)
    pg_conn.rollback()


def test_source_table_contains_every_registered_ingestion_source(pg_database_url):
    """Read from a database nothing else has written to (the session database is shared)."""
    import psycopg
    from estuary_intelligence.ingest.sources import REGISTRY

    with psycopg.connect(pg_database_url) as conn:
        rows = dict(conn.execute("SELECT source_id, data_origin FROM cei.source "
                                 "WHERE left(source_id, 10) <> 'SYNTHETIC_'").fetchall())
    assert set(REGISTRY) <= set(rows)
    assert set(rows) - set(REGISTRY) <= {"scene_records"}          # the scene-load lineage source (0003)
    assert set(rows.values()) == {"real"}


def test_scene_condition_conversion_factor_is_the_one_in_units_py(base):
    """NFR-12: a unit added to ``units.py`` needs a rule in the schema too, or the loader's rows are refused."""
    import psycopg
    from estuary_intelligence.ingest import units
    from estuary_intelligence.pg.scenes import CONDITION_KEYS

    conn, scene_id = base
    assert units.FT3S_TO_M3S == 0.028316846592
    tried = set()
    for variable in {v for _, v, _, _ in CONDITION_KEYS.values()} | {"wind_gust"}:
        unit = units.CANONICAL_UNITS[variable]
        written = [w for w, u in units._ALIASES.items() if u == unit] + [w for w, u in units._CONVERTERS if u == unit]
        for original_unit in written:
            for original in (250000.0, 1.7, 0.0):
                value, _ = units.to_canonical(variable, original, original_unit)
                row = _condition(scene_id, variable=variable, unit=unit, value=value, original_value=original,
                                 original_unit=original_unit)
                _insert(conn, "scene_condition", row)
                conn.rollback()
                with pytest.raises(psycopg.errors.CheckViolation) as refused:
                    _insert(conn, "scene_condition", {**row, "value": value * 1.000001 + 1e-6})
                conn.rollback()
                assert refused.value.diag.constraint_name == "scene_condition_conversion", (variable, original_unit)
            tried.add((original_unit, unit))
    assert tried >= {("ft^3/s", "m3/s"), ("ft3/s", "m3/s"), ("m3/s", "m3/s"), ("m", "m"), ("m/s", "m/s")}

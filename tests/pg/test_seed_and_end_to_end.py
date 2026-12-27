"""Seed labelling, lineage, and the complete load run twice from an empty database.

Covers AC-10 (FR-17), AC-21 (FR-30..FR-33) and AC-22 (NFR-01), then runs the validation
command's checks and the read API on the result.

The "complete load" is: migrations, the synthetic seed, the recorded NOAA CO-OPS and USGS
fixtures through ``run_source`` + ``PgStore``, and the scene loader on ``results/first_scenes``.
It is offline: provider responses are files in ``tests/ingest/fixtures`` served by a fake
session. Live ingest from the providers into PostgreSQL has not been run and is not run here.

What the rows are: the seed is SYNTHETIC; the fixture observations are trimmed captures of
real provider responses; the scene records are real Sentinel-2 L2A records whose features
are unvalidated reflectance proxies (manual review pending on all). No test here states or
checks anything about what those values mean.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

import pytest

from .conftest import (FIXTURE_INGEST_CASES, REPO_ROOT, _admin_connection, _where, _with_database, load_seed,
                       run_fixture_ingest)
from ._readlayer_fixtures import call

RECORDS_DIR = REPO_ROOT / "results" / "first_scenes"
RECORD_FILES = sorted(RECORDS_DIR.glob("*/first_scene_record.json"))
N_REAL = len(RECORD_FILES)
SEED_PREFIX = "SYNTHETIC_SEED_"

# Columns left out of the content digest (AC-22: "excluding ingest timestamps and run rows").
#   timestamps of the write itself, and the id of the run that (last) wrote the row.
VOLATILE_COLUMNS = {"ingested_at_utc", "loaded_at_utc", "updated_at_utc", "created_at", "run_id", "load_run_id"}
# Surrogate keys: the seed deletes and re-inserts its own scenes, so their identity numbers
# change. Child rows are compared by the scene's natural key instead.
SURROGATE_COLUMNS = {"scene_id", "raw_file_id"}
# Run rows: one more per load, by design. ``raw_file`` is the fetch log of a run ("re-fetches
# append", DATA_MODEL.md 3.5), so it is compared as a set of fetched bodies, not row by row.
RUN_TABLES = {"ingest_run", "raw_file"}


def _rows(conn, table: str) -> list[dict]:
    from psycopg.rows import dict_row

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(f"SELECT * FROM cei.{table}")
        return cur.fetchall()


def snapshot(url: str) -> dict[str, tuple[int, str]]:
    """``{table: (row count, SHA-256 of the sorted row contents)}`` for every table in ``cei``."""
    import psycopg

    out = {}
    with psycopg.connect(url) as conn:
        conn.execute("SET TIME ZONE 'UTC'")
        tables = [r[0] for r in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'cei' ORDER BY 1")]
        scene_key = {r[0]: f"{r[1]}/{r[2]}" for r in
                     conn.execute("SELECT scene_id, provider, provider_scene_id FROM cei.scene")}
        for table in tables:
            lines = []
            for row in _rows(conn, table):
                if "scene_id" in row:
                    row["scene_key"] = scene_key[row["scene_id"]]
                kept = {k: v for k, v in row.items() if k not in VOLATILE_COLUMNS | SURROGATE_COLUMNS}
                lines.append(json.dumps(kept, sort_keys=True, default=str, allow_nan=True))
            digest = hashlib.sha256("\n".join(sorted(lines)).encode("utf-8")).hexdigest()
            out[table] = (len(lines), digest)
    return out


def complete_load(url: str) -> dict:
    """Migrations, seed, fixture ingest, scene load. Returns what each step reported."""
    from estuary_intelligence.pg.migrate import migrate
    from estuary_intelligence.pg.scenes import load_scene_records
    from estuary_intelligence.pg.store import PgStore

    applied = migrate(url, out=lambda text: None)
    load_seed(url)
    with PgStore(url) as store:
        ingest = run_fixture_ingest(store)
        scenes = load_scene_records(RECORDS_DIR, store)
    return {"migrations_applied": applied, "ingest": ingest, "scenes": scenes}


@dataclass
class TwoLoads:
    url: str
    empty_tables: int
    first: dict
    second: dict
    after_first: dict[str, tuple[int, str]]
    after_second: dict[str, tuple[int, str]]


@pytest.fixture(scope="module")
def loaded():
    """One temporary database, empty at the start, with the complete load run twice."""
    admin_url, admin = _admin_connection()         # first: skips when the driver or server is missing
    import psycopg
    from psycopg import sql
    import os
    import uuid

    name = f"cei_test_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    try:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    except psycopg.Error as exc:
        admin.close()
        pytest.skip(f"cannot create a test database on {_where(admin_url)} ({type(exc).__name__})")
    url = _with_database(admin_url, name)
    try:
        with psycopg.connect(url) as conn:
            empty_tables = conn.execute("SELECT count(*) FROM pg_tables WHERE schemaname = 'cei'").fetchone()[0]
        first = complete_load(url)
        after_first = snapshot(url)
        second = complete_load(url)
        after_second = snapshot(url)
        yield TwoLoads(url, empty_tables, first, second, after_first, after_second)
    finally:
        admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
        admin.close()


@pytest.fixture
def conn(loaded):
    import psycopg

    connection = psycopg.connect(loaded.url)
    connection.execute("SET TIME ZONE 'UTC'")
    yield connection
    connection.rollback()
    connection.close()


def _one(conn, sql: str, params=()):
    return conn.execute(sql, params).fetchone()[0]


# --------------------------------------------------------------------------- the load itself

def test_the_inputs_of_the_complete_load_are_present():
    assert N_REAL >= 30        # 30 on 2026-12-22; more may be added
    assert (REPO_ROOT / "db" / "seeds" / "synthetic_seed.sql").is_file()


def test_first_load_starts_from_an_empty_database_and_every_step_succeeds(loaded):
    assert loaded.empty_tables == 0
    assert len(loaded.first["migrations_applied"]) >= 5
    assert {case: r.status for case, r in loaded.first["ingest"].items()} == \
        {case: "succeeded" for case in FIXTURE_INGEST_CASES}
    assert all(r.observations > 0 for r in loaded.first["ingest"].values())
    scenes = loaded.first["scenes"]
    assert (scenes.status, scenes.files_read, len(scenes.loaded), scenes.rejected) == ("succeeded", N_REAL, N_REAL, [])


def test_second_load_applies_no_migration_and_every_step_succeeds_again(loaded):
    assert loaded.second["migrations_applied"] == []
    assert all(r.status == "succeeded" for r in loaded.second["ingest"].values())
    assert {c: r.observations for c, r in loaded.second["ingest"].items()} == \
        {c: r.observations for c, r in loaded.first["ingest"].items()}
    scenes = loaded.second["scenes"]
    assert (scenes.status, len(scenes.loaded), scenes.rejected) == ("succeeded", N_REAL, [])


# --------------------------------------------------------------------------- AC-22 / NFR-01

def test_every_table_has_the_same_row_count_and_content_digest_after_the_second_load(loaded):
    """AC-22. Run tables are compared in the next test; every other table must be identical."""
    tables = set(loaded.after_first)
    assert tables == set(loaded.after_second) and len(tables) == 15
    compared = sorted(tables - RUN_TABLES)
    assert len(compared) == 13
    different = {t: (loaded.after_first[t], loaded.after_second[t]) for t in compared
                 if loaded.after_first[t] != loaded.after_second[t]}
    assert different == {}
    # The digest is of real content: the loaded tables are not empty.
    for table in ("observation", "station", "scene", "scene_feature", "scene_condition", "scene_tide_change",
                  "scene_check", "variable", "dataset_range", "source", "season", "schema_migrations"):
        assert loaded.after_first[table][0] > 0, table


def test_a_second_load_adds_only_run_rows(loaded, conn):
    """NFR-01 "apart from run rows": one more run per step, the seed's own runs replaced in place."""
    runs_first, runs_second = loaded.after_first["ingest_run"][0], loaded.after_second["ingest_run"][0]
    seed_runs = _one(conn, "SELECT count(*) FROM cei.ingest_run WHERE left(run_id, 15) = %s", (SEED_PREFIX,))
    per_load = len(FIXTURE_INGEST_CASES) + 1                       # five fixture sources and one scene load
    assert (runs_first, runs_second) == (seed_runs + per_load, seed_runs + 2 * per_load)
    assert _one(conn, "SELECT count(*) FROM cei.ingest_run WHERE status <> 'succeeded'") == 0
    # raw_file is the fetch log: the same bodies were fetched again, nothing new and nothing altered.
    raw_first, raw_second = loaded.after_first["raw_file"][0], loaded.after_second["raw_file"][0]
    seed_raw = _one(conn, "SELECT count(*) FROM cei.raw_file WHERE left(source_id, 15) = %s", (SEED_PREFIX,))
    assert raw_second - seed_raw == 2 * (raw_first - seed_raw) and raw_first > seed_raw
    repeats = conn.execute(
        "SELECT count(*) FROM (SELECT sha256, source_id, dataset, station_id, request_url, http_status, bytes, "
        "observations FROM cei.raw_file WHERE left(source_id, 15) <> %s "
        "GROUP BY 1, 2, 3, 4, 5, 6, 7, 8 HAVING count(*) <> 2) odd", (SEED_PREFIX,)).fetchone()[0]
    assert repeats == 0


def test_the_digest_notices_a_changed_value(loaded):
    """The comparison is not vacuous: one changed number changes that table's digest, then it is put back."""
    import psycopg

    before = snapshot(loaded.url)
    with psycopg.connect(loaded.url) as conn:
        conn.execute("UPDATE cei.scene_feature SET pixel_count = pixel_count + 1 WHERE scene_id = "
                     "(SELECT min(scene_id) FROM cei.scene_feature)")
        conn.commit()
        changed = snapshot(loaded.url)
        conn.execute("UPDATE cei.scene_feature SET pixel_count = pixel_count - 1 WHERE scene_id = "
                     "(SELECT min(scene_id) FROM cei.scene_feature)")
        conn.commit()
    assert [t for t in before if before[t] != changed[t]] == ["scene_feature"]
    assert snapshot(loaded.url) == before == loaded.after_second


def test_loaded_row_counts_match_what_the_steps_reported(loaded, conn):
    reported = sum(r.observations for r in loaded.first["ingest"].values())
    stored = _one(conn, "SELECT count(*) FROM cei.observation WHERE left(source_id, 15) <> %s", (SEED_PREFIX,))
    assert stored == reported > 0
    assert _one(conn, "SELECT count(*) FROM cei.scene WHERE record_sha256 IS NOT NULL") == N_REAL
    assert _one(conn, "SELECT count(*) FROM cei.scene_feature f JOIN cei.scene s USING (scene_id) "
                      "WHERE s.record_sha256 IS NOT NULL") == N_REAL
    assert _one(conn, "SELECT count(*) FROM cei.scene_condition c JOIN cei.scene s USING (scene_id) "
                      "WHERE s.record_sha256 IS NOT NULL") == sum(s.conditions for s in loaded.first["scenes"].loaded)


# --------------------------------------------------------------------------- AC-10 / FR-17

ORIGIN_TABLES = ("source", "station", "ingest_run", "observation", "scene")


def test_every_seed_row_is_labelled_synthetic(seeded_pg_url):
    """AC-10, first half, on a database holding the seed and nothing else."""
    import psycopg

    with psycopg.connect(seeded_pg_url) as conn:
        migration_sources = _one(conn, "SELECT count(*) FROM cei.source WHERE left(source_id, 10) <> 'SYNTHETIC_'")
        counts = {t: conn.execute(f"SELECT count(*), count(*) FILTER (WHERE data_origin = 'synthetic') "
                                  f"FROM cei.{t}").fetchone() for t in ORIGIN_TABLES}
        for table in ("station", "ingest_run", "observation", "scene"):
            total, synthetic = counts[table]
            assert total == synthetic > 0, table                  # every data row the seed wrote
        assert counts["source"][0] - migration_sources == counts["source"][1] == 3
        # Ids say so as well, and nothing pretends to come from a file.
        assert _one(conn, "SELECT count(*) FROM cei.scene WHERE left(provider_scene_id, 15) <> %s", (SEED_PREFIX,)) == 0
        assert _one(conn, "SELECT count(*) FROM cei.station WHERE left(station_id, 15) <> %s", (SEED_PREFIX,)) == 0
        assert _one(conn, "SELECT count(*) FROM cei.ingest_run WHERE left(run_id, 15) <> %s", (SEED_PREFIX,)) == 0
        assert _one(conn, "SELECT count(*) FROM cei.observation WHERE left(source_id, 15) <> %s "
                          "OR quality_flag IS DISTINCT FROM 'SYNTHETIC'", (SEED_PREFIX,)) == 0
        assert _one(conn, "SELECT count(*) FROM cei.scene WHERE record_path IS NOT NULL OR record_sha256 IS NOT NULL "
                          "OR record_mode <> 'dry_run_synthetic'") == 0
        assert _one(conn, "SELECT count(*) FROM cei.raw_file r JOIN cei.ingest_run g USING (run_id) "
                          "WHERE g.data_origin <> 'synthetic' OR r.archive_path IS NOT NULL") == 0
        for child in ("scene_feature", "scene_condition", "scene_tide_change", "scene_check"):
            assert _one(conn, f"SELECT count(*) FROM cei.{child}") > 0
        assert _one(conn, "SELECT count(*) FROM cei.scene_condition c JOIN cei.station s USING (source_id, station_id) "
                          "WHERE s.data_origin <> 'synthetic'") == 0
        assert _one(conn, "SELECT count(*) FROM cei.scene_feature WHERE validation_status <> 'unvalidated'") == 0


def test_seed_loaded_twice_leaves_the_same_rows(seeded_pg_url):
    before = snapshot(seeded_pg_url)
    load_seed(seeded_pg_url)
    assert snapshot(seeded_pg_url) == before
    assert before["scene"][0] == 4 and before["ingest_run"][0] == 3


def test_seed_file_says_it_is_synthetic_on_every_inserted_id():
    """The file itself: no INSERT writes a 'real' origin, and its header says SYNTHETIC."""
    import re

    text = (REPO_ROOT / "db" / "seeds" / "synthetic_seed.sql").read_text(encoding="utf-8")
    assert "SYNTHETIC DATA. EVERY ROW IN THIS FILE IS FABRICATED." in text
    statements = "\n".join(line.split("--", 1)[0] for line in text.splitlines())
    assert "'synthetic'" in statements and not re.search(r"'real'", statements)
    assert not re.search(r"'live'", statements)


def test_nothing_loaded_from_first_scenes_is_labelled_synthetic(loaded, conn):
    """AC-10, second half: the real records, next to the seed in the same database."""
    rows = conn.execute("SELECT provider, provider_scene_id, data_origin, record_mode, record_path FROM cei.scene "
                        "WHERE record_path LIKE 'results/first_scenes/%%' ORDER BY 2").fetchall()
    assert len(rows) == N_REAL
    assert {(provider, origin, mode) for provider, _, origin, mode, _ in rows} == {("sentinel-2-l2a", "real", "live")}
    assert not any(scene_id.startswith("SYNTHETIC_") for _, scene_id, *_ in rows)
    assert {scene_id for _, scene_id, *_ in rows} == {path.parent.name for path in RECORD_FILES}
    # ... and the synthetic rows in the same database are exactly the seed's.
    synthetic = [r[0] for r in conn.execute("SELECT provider_scene_id FROM cei.scene WHERE data_origin = 'synthetic'")]
    assert len(synthetic) == 4 and all(s.startswith(SEED_PREFIX) for s in synthetic)
    assert _one(conn, "SELECT count(*) FROM cei.scene") == N_REAL + 4
    # The run that loaded the real records, and the stations it referenced, are not synthetic either.
    assert {r[0] for r in conn.execute(
        "SELECT g.data_origin FROM cei.scene s JOIN cei.ingest_run g ON g.run_id = s.load_run_id "
        "WHERE s.data_origin = 'real'")} == {"real"}
    assert {r[0] for r in conn.execute(
        "SELECT st.data_origin FROM cei.scene_condition c JOIN cei.scene s USING (scene_id) "
        "JOIN cei.station st USING (source_id, station_id) WHERE s.data_origin = 'real'")} == {"real"}


def test_fixture_observations_are_not_labelled_synthetic_and_seed_observations_are(loaded, conn):
    by_origin = dict(conn.execute("SELECT data_origin, count(*) FROM cei.observation GROUP BY 1").fetchall())
    seed = _one(conn, "SELECT count(*) FROM cei.observation WHERE left(source_id, 15) = %s", (SEED_PREFIX,))
    assert by_origin["synthetic"] == seed > 0
    assert by_origin["real"] == sum(r.observations for r in loaded.first["ingest"].values())
    assert _one(conn, "SELECT count(*) FROM cei.observation o JOIN cei.ingest_run g USING (run_id) "
                      "WHERE o.data_origin <> g.data_origin") == 0


# --------------------------------------------------------------------------- AC-21 / FR-30..FR-33

def test_every_observation_resolves_to_its_run(loaded, conn):
    total = _one(conn, "SELECT count(*) FROM cei.observation")
    joined = conn.execute(
        "SELECT count(*), count(*) FILTER (WHERE g.source_id = o.source_id), "
        "count(*) FILTER (WHERE g.status = 'succeeded' AND g.finished_at_utc >= g.started_at_utc "
        "AND g.schema_version <> '' AND g.window_end >= g.window_start) "
        "FROM cei.observation o JOIN cei.ingest_run g ON g.run_id = o.run_id").fetchone()
    assert joined == (total, total, total) and total > 0


def test_every_raw_hash_resolves_to_a_raw_file_row_with_url_status_and_time(loaded, conn):
    """AC-21: where a raw hash is present, the raw-file row exists (the fixture rows all carry one)."""
    with_hash = _one(conn, "SELECT count(*) FROM cei.observation WHERE raw_sha256 IS NOT NULL")
    fixture_rows = _one(conn, "SELECT count(*) FROM cei.observation WHERE left(source_id, 15) <> %s", (SEED_PREFIX,))
    fixture_with_hash = _one(conn, "SELECT count(*) FROM cei.observation WHERE left(source_id, 15) <> %s "
                                   "AND raw_sha256 IS NOT NULL", (SEED_PREFIX,))
    assert fixture_with_hash == fixture_rows > 0
    unresolved = _one(conn, "SELECT count(*) FROM cei.observation o WHERE o.raw_sha256 IS NOT NULL AND NOT EXISTS ("
                            "SELECT 1 FROM cei.raw_file r WHERE r.sha256 = o.raw_sha256 AND r.source_id = o.source_id "
                            "AND r.request_url <> '' AND r.http_status BETWEEN 100 AND 599 "
                            "AND r.retrieved_at_utc IS NOT NULL AND r.bytes >= 0)")
    assert unresolved == 0 and with_hash >= fixture_with_hash
    # The run that wrote the row is the run that logged the file (latest load).
    assert _one(conn, "SELECT count(*) FROM cei.observation o WHERE left(o.source_id, 15) <> %s AND NOT EXISTS ("
                      "SELECT 1 FROM cei.raw_file r WHERE r.sha256 = o.raw_sha256 AND r.run_id = o.run_id)",
                (SEED_PREFIX,)) == 0


def test_fixture_raw_file_hash_is_the_hash_of_the_recorded_fixture_file(loaded, conn):
    """The stored SHA-256 can be checked against the original: the fixture bytes on disk."""
    fixtures = REPO_ROOT / "tests" / "ingest" / "fixtures"
    expected = {hashlib.sha256((fixtures / name).read_bytes()).hexdigest() for name in (
        "coops_water_level_9439040_20261101.json", "coops_wind_9439040_20261101.json",
        "coops_predictions_9439040_20261101.json", "usgs_continuous_14246900_00060_page1.json",
        "usgs_daily_14105700_00060.json")}
    stored = {r[0] for r in conn.execute("SELECT DISTINCT raw_sha256 FROM cei.observation "
                                         "WHERE left(source_id, 15) <> %s", (SEED_PREFIX,))}
    assert stored == expected
    logged = {r[0] for r in conn.execute("SELECT sha256 FROM cei.raw_file WHERE left(source_id, 15) <> %s",
                                         (SEED_PREFIX,))}
    assert expected <= logged


def test_no_stored_request_url_or_parameter_carries_a_credential(loaded, conn):
    rows = conn.execute("SELECT request_url, coalesce(request_params::text, '') FROM cei.raw_file").fetchall()
    assert rows
    for url, params in rows:
        assert "@" not in url.split("//", 1)[-1].split("/", 1)[0]
        for word in ("api_key=", "apikey=", "token=", "password=", "signature="):
            assert word not in url.lower()
        assert "api_key" not in params.lower() or "REDACTED" in params


def test_every_scene_record_hash_equals_the_file_and_the_path_is_relative(loaded, conn):
    """AC-21 / FR-33: path, SHA-256, record schema version and the run that loaded it."""
    rows = conn.execute(
        "SELECT s.provider_scene_id, s.record_path, s.record_sha256, s.record_schema_version, g.mode, g.source_id, "
        "g.status, g.requests, g.observations FROM cei.scene s JOIN cei.ingest_run g ON g.run_id = s.load_run_id "
        "WHERE s.data_origin = 'real' ORDER BY 1").fetchall()
    assert len(rows) == N_REAL
    for scene_id, record_path, record_sha, version, mode, source, status, requests, written in rows:
        path = Path(record_path)
        assert not path.is_absolute() and ".." not in path.parts and not record_path.startswith(("/", "~"))
        assert record_path == f"results/first_scenes/{scene_id}/first_scene_record.json"
        assert hashlib.sha256((REPO_ROOT / path).read_bytes()).hexdigest() == record_sha
        assert version == json.loads((REPO_ROOT / path).read_text(encoding="utf-8"))["schema_version"] == "1.2"
        assert (mode, source, status, requests, written) == ("scene_load", "scene_records", "succeeded", N_REAL, N_REAL)
    # All point at the run of the latest load, which exists once.
    assert _one(conn, "SELECT count(DISTINCT load_run_id) FROM cei.scene WHERE data_origin = 'real'") == 1
    assert _one(conn, "SELECT load_run_id FROM cei.scene WHERE data_origin = 'real' LIMIT 1") == \
        loaded.second["scenes"].run_id


def test_no_absolute_path_is_stored_anywhere(loaded, conn):
    home = str(Path.home())
    for table, column in (("scene", "record_path"), ("raw_file", "archive_path"), ("ingest_run", "error")):
        assert _one(conn, f"SELECT count(*) FROM cei.{table} WHERE {column} LIKE '/%%' OR {column} LIKE %s",
                    (f"%{home}%",)) == 0


def test_every_run_records_its_source_mode_window_times_status_counts_and_schema_version(loaded, conn):
    """FR-31 on the runs of the complete load."""
    rows = conn.execute("SELECT run_id, source_id, mode, window_start, window_end, started_at_utc, finished_at_utc, "
                        "status, requests, observations, error, schema_version FROM cei.ingest_run").fetchall()
    assert len(rows) == loaded.after_second["ingest_run"][0]
    for run_id, source, mode, start, end, started, finished, status, requests, observations, error, version in rows:
        assert source and mode in ("backfill", "update", "scene_load") and start <= end
        assert started.tzinfo is not None and finished is not None and finished >= started
        assert status == "succeeded" and error is None and version
        assert requests >= 0 and observations >= 0
    real_ingest = [r for r in rows if r[2] != "scene_load" and not r[0].startswith(SEED_PREFIX)]
    assert len(real_ingest) == 2 * len(FIXTURE_INGEST_CASES) and all(r[8] >= 1 and r[9] > 0 for r in real_ingest)


# --------------------------------------------------------------------------- validation and API on the result

def test_validation_checks_report_no_failure_on_the_loaded_database(loaded):
    """FR-27 / FR-28 on the complete load, with the database compared against the record files."""
    from estuary_intelligence.pg.query import connect_readonly
    from estuary_intelligence.pg.validate import run_checks

    conn = connect_readonly(loaded.url)
    try:
        results = run_checks(conn, RECORDS_DIR)
    finally:
        conn.rollback()
        conn.close()
    failed = [(r.name, r.offending, r.examples[:3]) for r in results if r.failed]
    assert failed == []
    by_name = {r.name: r for r in results}
    for name in ("record_files_vs_scenes", "record_scene_fields", "record_feature_values", "record_condition_values"):
        assert by_name[name].offending == 0
    assert f"{N_REAL} record file(s) read, {N_REAL} scene row(s) loaded from a record" in by_name["record_files_vs_scenes"].description


def test_validation_command_exits_zero_on_the_loaded_database(loaded, capsys):
    from estuary_intelligence.pg import validate

    code = validate.main(["--database-url", loaded.url, "--records-dir", str(RECORDS_DIR)])
    out = capsys.readouterr()
    assert code == 0, out.out
    assert "0 failed" in out.out and "FAILED" not in out.out
    assert loaded.url not in out.out and loaded.url not in out.err


def test_validation_changes_nothing(loaded):
    assert snapshot(loaded.url) == loaded.after_second


def test_api_lists_the_real_scenes_by_default_and_more_with_include_synthetic(loaded):
    from estuary_intelligence.pg.api import create_app

    app = create_app(loaded.url)
    default = call(app, "/scenes", "limit=200")
    assert default.status == 200 and default.headers["content-type"].startswith("application/json")
    body = default.json()
    assert body["total"] == N_REAL and len(body["items"]) == N_REAL
    assert {item["provider_scene_id"] for item in body["items"]} == {path.parent.name for path in RECORD_FILES}
    assert {item["data_origin"] for item in body["items"]} == {"real"}
    stamps = [(item["acquired_utc"], item["provider_scene_id"]) for item in body["items"]]
    assert stamps == sorted(stamps)

    everything = call(app, "/scenes", "limit=200&include_synthetic=true").json()
    assert everything["total"] == N_REAL + 4
    synthetic = [item for item in everything["items"] if item["data_origin"] == "synthetic"]
    assert len(synthetic) == 4 and all(item["provider_scene_id"].startswith(SEED_PREFIX) for item in synthetic)


def test_the_filters_of_the_demonstration_give_its_numbers_on_the_real_records(loaded):
    """docs/iee505/DEMO.md step 3. When a scene is added, these numbers and that table change together."""
    from estuary_intelligence.pg.api import create_app

    app, chosen, totals = create_app(loaded.url), [], []
    for filter_ in ("", "tide_direction=falling", "discharge_tidally_filtered_min=5000", "usable=true"):
        chosen.append(filter_)                                                         # one more each time
        totals.append(call(app, "/scenes", "&".join(filter(None, chosen))).json()["total"])
    assert totals == [30, 9, 5, 2]


def test_api_scenes_carry_review_status_caveat_attribution_and_units(loaded):
    """FR-25 / FR-29 on the real records: nothing is presented as reviewed or as more than a proxy."""
    from estuary_intelligence.pg.api import create_app

    app = create_app(loaded.url)
    items = call(app, "/scenes", "limit=200").json()["items"]
    for item in items:
        assert item["manual_review_status"] == "pending"
        assert item["scientific_caveat"] and item["attribution"]
        assert isinstance(item["usable_by_automated_criteria"], bool) and isinstance(item["failed_checks"], list)
    first = items[0]
    detail = call(app, f"/scenes/{first['provider']}/{first['provider_scene_id']}")
    assert detail.status == 200
    scene = detail.json()
    assert scene["features"]["validation_status"] == "unvalidated"
    assert scene["conditions"] and all("unit" in json.dumps(c) for c in scene["conditions"])
    assert loaded.url not in detail.text


def test_api_health_reports_the_migrations_of_the_loaded_database(loaded):
    from estuary_intelligence.pg.api import create_app

    body = call(create_app(loaded.url), "/health").json()
    assert body["status"] == "ok" and body["read_only"] is True
    assert body["database"]["reachable"] is True and body["database"]["migrations_applied"] >= 5


# --------------------------------------------------------------------------- AC-05 / FR-03

def test_a_blank_provider_value_is_stored_as_null_with_its_original_text(pg_url):
    """AC-05 through the real NOAA CO-OPS parser and ``PgStore``.

    The response is the recorded water-level fixture with one value blanked by this test, so it
    is a SYNTHETIC input and is written through a store labelled ``data_origin='synthetic'``.
    """
    from datetime import date

    from estuary_intelligence.ingest.core import Fetcher, run_source
    from estuary_intelligence.ingest.sources.noaa_coops import NoaaCoops
    from estuary_intelligence.pg.store import PgStore
    from ingest.conftest import FakeResponse, FakeSession, fixture_bytes

    payload = json.loads(fixture_bytes("coops_water_level_9439040_20261101.json"))
    readings = payload["data"]
    assert len(readings) >= 2 and all(str(r["v"]).strip() for r in readings)
    blank_time = readings[1]["t"]
    readings[1]["v"] = ""                                            # the provider's way of saying "missing"
    session = FakeSession([("product=water_level", FakeResponse(json.dumps(payload).encode("utf-8")))])
    source = NoaaCoops({("9439040", "water_level"): [("water_level", "v")]})
    with PgStore(pg_url, data_origin="synthetic") as store:
        report = run_source(source, date(2026, 11, 1), date(2026, 11, 1), store, Fetcher(None, session=session))
        rows = store.db.execute(
            "SELECT to_char(timestamp_utc, 'YYYY-MM-DD HH24:MI'), value, original_value, unit, original_unit, "
            "data_origin FROM cei.observation ORDER BY timestamp_utc").fetchall()
        screened = store.db.execute("SELECT screen_flag FROM cei.observations_screened WHERE value IS NULL").fetchall()
        store.db.rollback()
    assert report.status == "succeeded" and report.observations == len(readings) == len(rows)
    blank = [r for r in rows if r[0] == blank_time]
    assert len(blank) == 1
    assert blank[0][1] is None and blank[0][2] == ""                  # NULL value, original text kept as received
    assert blank[0][3] == "m" and blank[0][5] == "synthetic"
    others = [r for r in rows if r[0] != blank_time]
    assert all(r[1] is not None and float(r[2]) == pytest.approx(r[1]) for r in others)   # nothing filled or shifted
    assert screened == [("null_value",)]


# --------------------------------------------------------------------------- NFR-04, NFR-06 on the loaded database

def test_loaded_database_holds_no_signed_url_planet_link_or_raster_reference(loaded, conn):
    """AC-25, database half: every text and JSON value of the scene tables and the fetch log."""
    import re

    signed = re.compile(r"X-Amz-(Signature|Credential)|[?&](sig|signature|token|Expires|AWSAccessKeyId)=", re.IGNORECASE)
    planet_host = "api." + "planet" + ".com"
    checked = 0
    for table in ("scene", "scene_feature", "scene_condition", "scene_tide_change", "raw_file", "station", "source"):
        for row in _rows(conn, table):
            text = json.dumps(row, default=str)
            checked += 1
            assert not signed.search(text), table
            assert planet_host not in text.lower(), table
            assert not re.search(r"\.(tif|tiff|jp2|zip)\b", text, re.IGNORECASE) or row.get("data_origin") == "synthetic", table
    assert checked > 100
    # Real scenes come from the open Sentinel-2 catalog only; every PlanetScope row is synthetic.
    assert {tuple(r) for r in conn.execute("SELECT provider, data_origin FROM cei.scene")} == \
        {("sentinel-2-l2a", "real"), ("sentinel-2-l2a", "synthetic"), ("planetscope", "synthetic")}
    assert _one(conn, "SELECT count(*) FROM cei.scene WHERE attribution IS NULL OR attribution = ''") == 0


def test_filtered_scene_list_on_the_loaded_database_completes_within_one_second(loaded):
    """AC-26 on the 34-scene database of the complete load. A regression guard, not a capacity claim."""
    import time

    from estuary_intelligence.pg.query import connect_readonly, list_scenes

    conn = connect_readonly(loaded.url)
    try:
        list_scenes(conn, limit=1)                                  # connection warm-up is not what is timed
        started = time.perf_counter()
        result = list_scenes(conn, start="2025-01-01", end="2026-12-31", provider="sentinel-2-l2a",
                             tide_direction="falling", discharge_tidally_filtered_min=0.0, limit=200)
        elapsed = time.perf_counter() - started
    finally:
        conn.rollback()
        conn.close()
    assert elapsed < 1.0
    assert result["total"] == len(result["items"]) <= N_REAL
    for item in result["items"]:
        assert item["provider"] == "sentinel-2-l2a" and item["data_origin"] == "real"
